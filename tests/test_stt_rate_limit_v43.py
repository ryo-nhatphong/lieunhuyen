"""Mandatory 6+1 unit tests for CineWeave v4.3.0 CapCut STT Rate-Limit resilience."""

import json
import threading
import time
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from backend import cancellation, capcut_service as capcut, capcut_tts_native as native
from backend import main, subtitle_engine as engine
from capcut_tts_api.models import SubtitleResult, Utterance


def _reset_gate(monkeypatch, state_path):
    monkeypatch.setattr(engine, "GATE_STATE_FILE", state_path)
    for k, v in (
        ("next_start", 0.0),
        ("interval", 2.2),
        ("epoch", 0),
        ("recovering", False),
        ("successes", 0),
        ("probing", False),
        ("consecutive_429", 0),
    ):
        monkeypatch.setattr(engine.SttGate, k, v)


def test_adaptive_chunk_sizing_for_long_video(tmp_path, monkeypatch):
    _reset_gate(monkeypatch, tmp_path / ".stt_gate_state.json")
    # 7 hours = 25200s -> 600s chunks (~42 chunks) and default 1 worker
    target, pad, workers = engine.adaptive_chunk_params(25200)
    assert target == 600
    assert workers == 1
    chunks = engine.plan(25200, target, pad, [])
    assert 41 <= len(chunks) <= 43

    # <= 30 min -> 300s, 2 workers; 30-120 min -> 480s, 2 workers
    assert engine.adaptive_chunk_params(1500)[:3:2] == (300, 2)
    assert engine.adaptive_chunk_params(5400)[:3:2] == (480, 2)


def test_always_on_checkpoint_and_manifest_resume(tmp_path, monkeypatch):
    _reset_gate(monkeypatch, tmp_path / ".stt_gate_state.json")
    monkeypatch.setattr(engine.SttGate, "interval", 0.0)
    monkeypatch.setattr(engine.random, "uniform", lambda a, b: 0.0)
    monkeypatch.setattr(engine, "_STT_BACKOFF", (0, 0))

    media = tmp_path / "long_film.mp4"
    media.write_bytes(b"fake-media")
    # 5 chunks (each 100s, total 500s)
    called_chunks = []
    fail_chunk_3 = {"active": True}

    class FakeClient:
        def transcribe_file(self, path, **kwargs):
            return str(path)

        def extract_subtitles(self, token):
            # Identify chunk from temp mp3 filename `_stt_chunk_0003_...`
            import re
            m = re.search(r"_stt_chunk_(\d{4})_", token)
            c_idx = int(m.group(1)) if m else 0
            called_chunks.append(c_idx)
            if c_idx == 3 and fail_chunk_3["active"]:
                raise RuntimeError("HTTP 429 rate_limit exceeded")
            return SubtitleResult([Utterance(f"Câu đoạn {c_idx}", 100, 900)])

    with patch.object(capcut, "get_media_duration_ms", return_value=500_000), patch.object(
        capcut, "extract_audio_for_stt", side_effect=lambda src, out, **kw: out.write_bytes(b"mp3") or out
    ), patch.object(native, "make_fresh_capcut_client", side_effect=lambda **kw: FakeClient()), patch.object(
        engine, "_sleep_interruptible", lambda s: None
    ):
        def _fake_ff_run(cmd, **kw):
            out_arg = cmd[-1]
            if isinstance(out_arg, str) and out_arg.endswith(".wav"):
                from pathlib import Path
                Path(out_arg).write_bytes(b"RIFF")
            return Mock(stderr=b"", returncode=0)

        with patch.object(engine.cancellation, "run", side_effect=_fake_ff_run):
            svc = capcut.CapCutService()
            with pytest.raises(engine.SttRateLimitPaused) as exc_info:
                svc.fast_transcribe_to_cues(
                    media,
                    smart_merge=False,
                    chunk_duration_sec=100,
                    workers=1,
                    studio=None,  # Always-on checkpoint even when studio=None!
                )

            paused = exc_info.value
            assert paused.saved_chunks == 3
            assert paused.total_chunks == 5
            assert paused.chunk_index == 3

            # Verify manifest.json persisted and locks chunk list
            sid = engine.source_id(media)
            manifest_file = tmp_path / ".stt" / sid / "manifest.json"
            assert manifest_file.exists()
            mdata = json.loads(manifest_file.read_text(encoding="utf-8"))
            assert mdata["total_chunks"] == 5
            assert mdata["completed"] == [0, 1, 2]

            # Second run (Resume): chunk 3 succeeds now -> only chunks 3 & 4 called!
            called_chunks.clear()
            fail_chunk_3["active"] = False
            res = svc.fast_transcribe_to_cues(
                media,
                smart_merge=False,
                chunk_duration_sec=100,
                workers=1,
                resume=True,
                studio=None,
            )
            assert called_chunks == [3, 4]
            assert len(res["cues"]) == 5
            assert res["quality"]["cached"] == 3


def test_aimd_downgrades_workers_to_1_on_first_429(tmp_path, monkeypatch):
    _reset_gate(monkeypatch, tmp_path / ".stt_gate_state.json")
    monkeypatch.setattr(engine, "_STT_BACKOFF", (1, 1, 1))
    monkeypatch.setattr(engine, "_sleep_interruptible", lambda s: None)

    gate = engine.SttGate(initial_workers=2)
    assert gate.active_limit == 2

    clock = Mock()
    clock.monotonic.side_effect = range(0, 20000, 100)
    clock.time.return_value = 1_700_000_000.0
    monkeypatch.setattr(engine, "time", clock)

    hit = {"done": False}

    def recognize(chunk):
        if not hit["done"]:
            hit["done"] = True
            raise RuntimeError("429 rate limit")
        return chunk[0]

    assert gate.run((0,), recognize) == 0
    # Immediately downgraded to 1 worker and interval >= 6.0s on first 429
    assert gate.active_limit == 1
    assert engine.SttGate.interval >= 6.0
    assert engine.SttGate.recovering is True


def test_persistent_cooldown_survives_restart(tmp_path, monkeypatch):
    state_file = tmp_path / ".stt_gate_state.json"
    _reset_gate(monkeypatch, state_file)

    now_wall = time.time()
    state_file.write_text(
        json.dumps({"cooldown_until": now_wall + 12.0, "interval": 9.5, "consecutive_429": 2}),
        encoding="utf-8",
    )

    waits = []
    gate = engine.SttGate(initial_workers=2)
    gate.on_wait = waits.append
    assert gate.active_limit == 1
    assert engine.SttGate.interval >= 9.5

    # Advance monotonic clock past cooldown after the first waiting check
    real_mono = time.monotonic()
    ticks = iter([real_mono, real_mono, real_mono + 20.0, real_mono + 40.0])
    monkeypatch.setattr(engine.time, "monotonic", lambda: next(ticks))
    monkeypatch.setattr(engine, "_sleep_interruptible", lambda s: None)

    assert gate.run((0,), lambda ch: "ok") == "ok"
    assert waits and waits[0] >= 10


def test_cancel_interrupts_backoff_immediately(tmp_path, monkeypatch):
    _reset_gate(monkeypatch, tmp_path / ".stt_gate_state.json")
    monkeypatch.setattr(engine, "_STT_BACKOFF", (120,))

    gate = engine.SttGate(initial_workers=1)
    cancel_flag = {"cancelled": False}
    token = cancellation.CHECK.set(lambda: cancel_flag["cancelled"])

    def trigger_cancel():
        time.sleep(0.15)
        cancel_flag["cancelled"] = True

    def recognize(_chunk):
        threading.Thread(target=trigger_cancel, daemon=True).start()
        raise RuntimeError("HTTP 429")

    t0 = time.monotonic()
    try:
        with pytest.raises(cancellation.TaskCancelled):
            gate.run((0,), recognize)
    finally:
        cancellation.CHECK.reset(token)
    elapsed = time.monotonic() - t0
    assert elapsed < 1.0


def test_verified_empty_chunk_cached_no_double_call(tmp_path, monkeypatch):
    _reset_gate(monkeypatch, tmp_path / ".stt_gate_state.json")

    session = engine.Session.__new__(engine.Session)
    session.root = tmp_path
    session.language = "zh-CN"
    session.forced = None
    session.silences = [(0, 12)]  # 3s non-silent inside 10..15s
    session.report = {"cached": 0, "issues": []}
    session.lock = threading.Lock()
    session.manifest_path = tmp_path / "manifest.json"
    session.source_id = "abc"
    session.chunks = [(0, 10.0, 5.0)]
    session.completed_chunks = set()
    # Gate is in recovering mode -> must NOT double-call empty chunk
    session.gate = Mock(recovering=True, run=lambda chunk, fn: fn(chunk))

    recognize = Mock(return_value=(0, []))
    _, rows = session.run((0, 10.0, 5.0), recognize)
    assert rows == []
    assert recognize.call_count == 1

    # Verify verified_empty saved on disk
    cpath = session._chunk_path((0, 10.0, 5.0))
    saved_obj = json.loads(cpath.read_text(encoding="utf-8"))
    assert saved_obj.get("verified_empty") is True

    # On Resume, must load directly from cache without calling recognize again
    _, rows2 = session.run((0, 10.0, 5.0), recognize)
    assert rows2 == []
    assert recognize.call_count == 1
    assert session.report["cached"] == 1


def test_api_returns_429_json_on_rate_limit_paused(tmp_path, monkeypatch):
    proj_id = "test-429-proj"
    proj_dir = tmp_path / proj_id
    proj_dir.mkdir(parents=True)
    vid = proj_dir / "source.mp4"
    vid.write_bytes(b"mp4")

    monkeypatch.setattr(main, "PROJECTS_DIR", tmp_path)
    monkeypatch.setattr(main, "load_project", lambda pid: {"id": pid, "video_file": "source.mp4", "cues": []})
    monkeypatch.setattr(main, "_start_job", lambda *a, **kw: None)
    monkeypatch.setattr(main, "_update_job", lambda *a, **kw: None)
    monkeypatch.setattr(main, "_finish_job", lambda *a, **kw: None)

    def _boom(*args, **kwargs):
        raise engine.SttRateLimitPaused(
            "CapCut đang giới hạn tách SRT ở đoạn 9.",
            chunk_index=8,
            saved_chunks=12,
            total_chunks=28,
            retry_after_sec=600,
        )

    monkeypatch.setattr(main.capcut_svc, "fast_transcribe_to_cues", _boom)

    client = TestClient(main.app)
    resp = client.post(
        f"/api/projects/{proj_id}/capcut-stt",
        json={"mode": "audio", "workers": 1, "resume": True},
        headers={"Origin": "http://testserver"},
    )
    assert resp.status_code == 429
    body = resp.json()
    assert body["code"] == "STT_RATE_LIMIT_PAUSED"
    assert body["saved_chunks"] == 12
    assert body["total_chunks"] == 28
    assert body["failed_chunk"] == 9
    assert body["retry_after_sec"] == 600
    assert body["resumable"] is True

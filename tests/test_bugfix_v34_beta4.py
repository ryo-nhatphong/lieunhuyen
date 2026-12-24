import json
from unittest.mock import Mock, patch

import pytest
from fastapi.testclient import TestClient

from backend import capcut_service as capcut, capcut_tts_native as native
from backend import film_names, main, sami, subtitle_engine as engine
from backend.gemini_service import GeminiService
from backend.knowledge_tm import KnowledgeTM
from capcut_tts_api.models import SubtitleResult, Utterance


@pytest.mark.parametrize("detail", [None, "✅ Đã tách xong 68 câu phụ đề."])
def test_progress(detail, monkeypatch):
    monkeypatch.setattr(main, "PROJECT_JOBS", {})
    main._start_job("p", "stt", "test")
    main._update_job("p", 90, 100, "Đang phân tích")
    main._finish_job("p", {"detail": detail} if detail else None)
    job = main.get_project_progress("p")
    assert not job["active"] and job["status"] == "completed"
    assert job["percent"] == 100 and job["eta_sec"] == 0
    assert job["completed_items"] == job["total_items"]
    assert job["detail"] == (detail or "✅ Hoàn tất.")


def test_fresh_client_and_normalized_srt(tmp_path):
    rows = [Utterance("C", 250, 260), Utterance("B", 140, 450), Utterance("A", 0, 10)]
    with patch.object(capcut, "get_media_duration_ms", return_value=5000), patch.object(
        capcut, "extract_audio_for_stt"
    ), patch.object(native, "make_fresh_capcut_client") as factory:
        factory.return_value.extract_subtitles.return_value = SubtitleResult(rows)
        result = capcut.CapCutService().fast_transcribe_to_cues(
            tmp_path / "x", smart_merge=False
        )
        factory.assert_called_once_with(timeout=90.0)
    cues = result["cues"]
    assert [c["source_text"] for c in cues] == ["A", "B", "C"]
    assert all(c["end_ms"] >= c["start_ms"] + 120 for c in cues)
    assert all(a["end_ms"] <= b["start_ms"] for a, b in zip(cues, cues[1:]))
    assert "00:00:00,140" in result["srt_content"]
    assert (
        native.make_fresh_capcut_client().device.device_id
        != native.DEFAULT_DEVICE["device_id"]
    )


@pytest.mark.parametrize("quiet, calls", [([(0, 12)], 2), ([(0, 13)], 1)])
def test_empty_chunk(tmp_path, quiet, calls):
    session = engine.Session.__new__(engine.Session)
    session.root, session.language, session.forced = tmp_path, "zh-CN", None
    session.silences, session.report = quiet, {"issues": []}
    session.gate = Mock(run=lambda chunk, fn: fn(chunk))
    recognize = Mock(side_effect=[(0, []), (0, [Utterance("OK", 12000, 12600)])])
    _, rows = session.run((0, 10, 5), recognize)
    assert recognize.call_count == calls
    assert bool(rows) == (calls == 2)
    assert bool(session.report["issues"]) == (calls == 1)


def test_recover_25_chunks(monkeypatch):
    gate = engine.SttGate()
    for k, v in (
        ("next_start", 0.0),
        ("interval", 2.2),
        ("epoch", 0),
        ("recovering", False),
        ("successes", 0),
        ("probing", False),
    ):
        monkeypatch.setattr(engine.SttGate, k, v)
    waits = []
    gate.on_wait = waits.append

    def recognize(chunk):
        if chunk[0] == 2 and len(waits) < 5:
            raise RuntimeError("429")
        return chunk[0]

    clock = Mock()
    clock.monotonic.side_effect = range(0, 10000, 200)
    monkeypatch.setattr(engine, "time", clock)
    assert [gate.run((i,), recognize) for i in range(25)] == list(range(25))
    assert waits == [30, 60, 120, 240, 420] and not gate.blocked
    assert engine._stt_delay(Mock(retry_after="150"), 0) == 150


def test_parser_does_not_cross_objects():
    broken = '[{"index":32}, {"index":33,"translated_text":"Đến rồi."},'
    assert GeminiService._parse_gemini_json_output(broken, []) == {33: "Đến rồi."}


def test_two_batches_agree(tmp_path):
    tm = KnowledgeTM(tmp_path / "names.db")
    cues = [
        dict(
            index=i,
            id=str(i),
            source_text=f"李明在北京{i}",
            start_ms=i * 1000,
            end_ms=i * 1000 + 900,
        )
        for i in range(1, 40)
    ]
    bible = dict(
        source="user",
        bucket="auto:co_trang",
        pronoun_rules={},
        key_locations=[dict(zh="北京", vi="Bắc Kinh")],
    )
    prompts = []

    def translate(prompt, **kwargs):
        prompts.append(prompt)
        start = 37 if '"index": 37' in prompt else 1
        name = "Lý Minh" if start == 37 else "Lí Minh"
        return json.dumps(
            [
                dict(
                    index=i,
                    translated_text=name + " ở Bắc Kinh.",
                    names=[dict(zh="李明", vi=name)] if i in (1, 37, 38, 39) else [],
                )
                for i in range(start, 40 if start == 37 else 37)
            ]
        )

    svc = GeminiService()
    with patch("backend.knowledge_tm.knowledge_tm", tm), patch.object(
        svc, "_call_gemini", side_effect=translate
    ):
        svc.translate_cues(
            cues,
            [],
            ["fixture"],
            mode="gemini",
            classic_cloud=True,
            name_scope="film",
            auto_context_bible=bible,
        )
    assert len(prompts) >= 2 and all("Bắc Kinh" in p for p in prompts)
    rules = tm.name_rules("film")
    assert rules and all(c["translated_text"] == "Lý Minh ở Bắc Kinh." for c in cues)
    assert all(not film_names.pending(c, rules)[0] for c in cues)


def test_ambiguous_spelling_needs_review():
    cue = dict(source_text="李明", translated_text="Lí Minh!")
    rules = [dict(zh="李明", vi="Lý Minh")]
    film_names.reconcile_names(
        [cue], rules, [dict(zh=z, vi="Lí Minh") for z in ("李明", "林明")]
    )
    assert cue["translated_text"] == "Lí Minh!" and film_names.pending(cue, rules)[0]


def test_sami_config(monkeypatch, tmp_path):
    from backend import config as cfg
    monkeypatch.setattr(cfg, "DATA_DIR", tmp_path)
    monkeypatch.delenv("CW_SAMI_DISABLE", raising=False)
    monkeypatch.delenv("CW_SAMI_TOKENS", raising=False)
    monkeypatch.delenv("CW_SAMI_URL", raising=False)
    monkeypatch.delenv("CW_SAMI_TOKEN", raising=False)
    monkeypatch.delenv("CW_SAMI_APP_KEY", raising=False)
    monkeypatch.delenv("CW_SAMI_SECRET_KEY", raising=False)
    assert not sami.is_configured()
    client = TestClient(main.app)
    assert client.get("/api/studio/config").json() == {"sami_configured": False, "default_tts_engine": "capcut_only"}
    monkeypatch.setenv("CW_SAMI_URL", "https://example.test")
    monkeypatch.setenv("CW_SAMI_TOKEN", "fixture")
    assert client.get("/api/studio/config").json() == {"sami_configured": True, "default_tts_engine": "auto_sami"}


def test_submission_spacing(monkeypatch):
    now = [100.0]
    monkeypatch.setattr(native, "_next_submit", 0.0)
    monkeypatch.setattr(native, "_resume", 0.0)
    monkeypatch.setattr(native, "time", Mock(monotonic=lambda: now[0]))
    monkeypatch.setattr(
        native, "_sleep_cancelable", lambda delay, _: now.append(now.pop() + delay)
    )
    native._wait_for_submit(None)
    native._wait_for_submit(None)
    assert now == [101.0]


def test_quota_pause_preserves_progress(monkeypatch):
    monkeypatch.setattr(main, "PROJECT_JOBS", {})
    main._start_job("p", "translate", "Dịch")
    main._update_job("p", 25, 100, "Chờ hạn mức")
    main._finish_job("p", {"quota_paused": True})
    job = main.get_project_progress("p")
    assert job["percent"] == 25 and job["completed_items"] == 25
    assert job["detail"] == "Chờ hạn mức"


def test_missing_url_logs_original_index(caplog):
    items = [dict(index=i, clean_text=str(i)) for i in [32, 33, 37]]

    def submit(texts, *args, **kwargs):
        return [
            {"text": t, "speech_url": t} if t != "33" or len(texts) == 1 else {}
            for t in texts
        ]

    pairs = native.fetch_batch_recursive(items, "voice", submit_fn=submit)
    assert [item for item, _ in pairs] == items
    assert "[33]" in caplog.text


def test_local_secret_windows_branch(tmp_path, monkeypatch):
    from backend import key_vault, publishing_service

    path = tmp_path / "settings.json"
    monkeypatch.setattr(key_vault, "sys", Mock(platform="win32"))
    with patch.object(
        publishing_service, "protect", side_effect=[b"protected", b"value"]
    ) as dpapi:
        key_vault.save_local_secret(path, "value")
        assert path.read_bytes().startswith(b"dpapi:")
        assert key_vault.read_local_secret(path) == "value"
        dpapi.assert_called_with(b"protected", True)


def test_boundary_hints_follow_source_not_line_numbers():
    from backend.gemini_service import _boundary_hints

    lines = [
        "没错那天这封信",
        "就被烧了",
        "把院子里的人都给我",
        "赶出去",
        "这是最后的机",
        "会你别走",
    ]
    cues = [dict(index=i, source_text=text) for i, text in enumerate(lines, 70)]
    hints = _boundary_hints(cues)
    assert "那天这封信" in hints[70] and "就被烧了" in hints[71]
    assert "赶出去" not in hints[72] and "赶出去" in hints[73]
    assert "cơ hội" in hints[74] and "你别走" in hints[75]

import base64
import hashlib
import hmac
import threading
import time
from collections import Counter
from urllib.parse import parse_qs, urlsplit
from unittest.mock import Mock

import pytest
import requests

from backend import cancellation, capcut_tts_native as native, sami
from backend.studio_api import Settings

AUDIO = b"\xff\xf3" + bytes(500)


@pytest.fixture(autouse=True)
def configured(monkeypatch):
    monkeypatch.delenv("CW_SAMI_DISABLE", raising=False)
    monkeypatch.delenv("CW_SAMI_URL", raising=False)
    monkeypatch.delenv("CW_SAMI_TOKENS", raising=False)
    monkeypatch.setenv("CW_SAMI_TOKEN", "fixture")
    monkeypatch.setenv("CW_SAMI_APP_KEY", "app")
    monkeypatch.setenv("CW_SAMI_SECRET_KEY", "secret")
    monkeypatch.setattr(native, "_sami_resume", 0)
    monkeypatch.setattr(native, "_resume", 0)


def response(status=200, **body):
    result = Mock(status_code=status)
    result.json.return_value = body
    return result


def test_sign_and_decode(monkeypatch):
    post = Mock(
        return_value=response(
            status_code=20000000, data=base64.b64encode(AUDIO).decode()
        )
    )
    monkeypatch.setattr(sami._session, "post", post)
    monkeypatch.setenv("CW_SAMI_TOKENS", "a,b")
    tokens = set()
    for voice, expected in [
        ("BV074_streaming", "vi-VN"),
        ("en_voice", "en-US"),
        ("ja-JP-1", "ja-JP"),
    ]:
        assert sami.synthesize("abc", voice) == {"speech_url": "sami", "mp3": AUDIO}
        url = post.call_args.args[0]
        assert url.startswith(sami.HOST_URL + "?")
        query = urlsplit(url).query
        plain = query.split("&signature=")[0]
        assert plain.split("&") == sorted(plain.split("&"))
        params = parse_qs(query)
        tokens.add(params["access_token"][0])
        assert (
            params["signature"]
            == params["sign"]
            == [hmac.new(b"secret", plain.encode(), hashlib.sha256).hexdigest()]
        )
        body = post.call_args.kwargs["json"]
        assert body["speaker"] == voice
        assert body["audio_config"] == dict(
            format="mp3", sample_rate=24000, language=expected
        )
    assert tokens == {"a", "b", "fixture"}


@pytest.mark.parametrize(
    "status,message,kind",
    [
        (429, "", sami.SamiRateLimitError),
        (503, "", sami.SamiRateLimitError),
        (401, "", sami.SamiAuthError),
        (403, "", sami.SamiAuthError),
        (200, "invalid token", sami.SamiAuthError),
        (200, "unsupported speaker", sami.SamiUnsupportedVoiceError),
        (200, "rate limit", sami.SamiRateLimitError),
        (200, "", sami.SamiTransientError),
    ],
)
def test_errors(monkeypatch, status, message, kind):
    monkeypatch.setattr(
        sami._session, "post", Mock(return_value=response(status, status_text=message))
    )
    with pytest.raises(kind):
        sami.synthesize("x", "v")


def test_proxy_and_disabled(monkeypatch):
    monkeypatch.setenv("CW_SAMI_URL", "https://example.test/tts")
    post = Mock(
        return_value=Mock(
            status_code=200, headers={"Content-Type": "audio/mpeg"}, content=AUDIO
        )
    )
    monkeypatch.setattr(sami._session, "post", post)
    assert sami.synthesize("x", "v")["mp3"] == AUDIO
    assert post.call_args.kwargs["headers"]["Authorization"] == "Bearer fixture"
    assert post.call_args.args[0] == "https://example.test/tts"
    monkeypatch.setenv("CW_SAMI_DISABLE", "yes")
    assert not sami.is_configured()


def test_timeout_redacted(monkeypatch):
    monkeypatch.setattr(
        sami._session, "post", Mock(side_effect=requests.Timeout("sensitive URL"))
    )
    with pytest.raises(sami.SamiTransientError) as err:
        sami.synthesize("x", "v")
    assert "sensitive" not in str(err.value)


def test_window(monkeypatch):
    window = native.SamiWindow()
    for width in (8, 10, 12, 14, 16, 16):
        assert window.workers == width
        for _ in range(20):
            window.success()
    monkeypatch.setattr(native, "time", Mock(monotonic=lambda: 100))
    for delay in (0.5, 1, 2, 4, 4):
        window.rate_limit()
        assert window.workers == 4 and native._sami_resume == 100 + delay


def batches(n, mode="auto_sami", check=None, size=20):
    items = [dict(clean_text=str(i), index=i) for i in range(n)]
    return native.batches(
        items, size, None, "BV074_streaming", "rid", check, tts_mode=mode
    )


def rescue(items, voice, resource_id, **kwargs):
    assert (voice, resource_id) == ("BV074_streaming", "rid")
    return [(item, {"speech_url": "capcut"}) for item in items]


def test_rescue_in_order(monkeypatch):
    calls = Counter()

    def synth(text, voice):
        assert voice == "BV074_streaming"
        calls[text] += 1
        if text in ("2", "7"):
            raise sami.SamiTransientError()
        return {"speech_url": "sami"}

    monkeypatch.setattr(sami, "synthesize", synth)
    fallback = Mock(side_effect=rescue)
    monkeypatch.setattr(native, "fetch_batch_recursive", fallback)
    part, pairs = next(batches(10))
    assert [item for item, _ in pairs] == part
    assert [item["index"] for item, art in pairs if art["speech_url"] == "capcut"] == [
        2,
        7,
    ]
    assert calls["2"] == calls["7"] == 3 and sum(calls.values()) == 14
    fallback.assert_called_once()


@pytest.mark.parametrize("error", [sami.SamiAuthError, sami.SamiUnsupportedVoiceError])
def test_break_and_probe(monkeypatch, error):
    clock = Mock(monotonic=Mock(return_value=100))
    monkeypatch.setattr(native, "time", clock)
    synth = Mock(side_effect=error)
    monkeypatch.setattr(sami, "synthesize", synth)
    monkeypatch.setattr(native, "fetch_batch_recursive", rescue)
    stream = batches(48)
    assert len(next(stream)[1]) == 16
    n = synth.call_count
    assert len(next(stream)[1]) == 16 and synth.call_count == n
    clock.monotonic.return_value = 161
    synth.side_effect = None
    synth.return_value = {"speech_url": "sami"}
    _, pairs = next(stream)
    expected = "sami" if error == sami.SamiAuthError else "capcut"
    assert [art["speech_url"] for _, art in pairs] == [expected] * 16


def test_strict_modes(monkeypatch):
    synth = Mock(side_effect=sami.SamiTransientError())
    monkeypatch.setattr(sami, "synthesize", synth)
    fallback = Mock(side_effect=rescue)
    monkeypatch.setattr(native, "fetch_batch_recursive", fallback)
    assert next(batches(1, "sami_only"))[1] == []
    assert synth.call_count == 5
    fallback.assert_not_called()
    assert len(next(batches(10, "capcut_only"))[1]) == 10
    assert synth.call_count == 5
    fallback.assert_called_once()


def test_cancel_during_request(monkeypatch):
    stop = threading.Event()
    release = threading.Event()

    def slow(*args):
        stop.set()
        release.wait(3)

    monkeypatch.setattr(sami, "synthesize", slow)
    try:
        start = time.monotonic()
        with pytest.raises(cancellation.TaskCancelled):
            next(batches(1, check=stop.is_set))
        assert time.monotonic() - start < 0.3
    finally:
        release.set()


def test_settings():
    assert Settings().tts_engine == Settings(sami=True).tts_engine == "auto_sami"
    assert Settings(sami=False).tts_engine == "capcut_only"
    assert Settings(sami=False, tts_engine="sami_only").tts_engine == "sami_only"


def test_legacy_and_long_film(monkeypatch):
    monkeypatch.setattr(sami, "synthesize", lambda text, voice: {"mp3": AUDIO})
    monkeypatch.setattr(
        native, "fetch_batch_recursive", Mock(side_effect=AssertionError)
    )
    items = [dict(clean_text=str(i)) for i in range(10233)]
    count = 0
    for part, pairs in native.batches(items, 20, None, "v", None, None, sami=True):
        assert 0 < len(part) <= 16
        assert [item for item, _ in pairs] == items[count : count + len(part)]
        count += len(part)
    assert count == len(items)


def test_transient_breaker(monkeypatch):
    synth = Mock(side_effect=sami.SamiTransientError())
    monkeypatch.setattr(sami, "synthesize", synth)
    monkeypatch.setattr(native, "fetch_batch_recursive", rescue)
    stream = batches(32)
    assert len(next(stream)[1]) == 16
    n = synth.call_count
    assert n >= 5 and len(next(stream)[1]) == 16 and synth.call_count == n


def test_mp3_fast_path(tmp_path, monkeypatch):
    import subprocess
    from backend.capcut_service import CapCutService
    from backend.config import FFMPEG_EXE

    svc = CapCutService()
    monkeypatch.setattr(
        svc, "_normalize_and_resample_audio", Mock(side_effect=AssertionError)
    )
    data = subprocess.check_output(
        [
            FFMPEG_EXE,
            "-v",
            "error",
            "-f",
            "lavfi",
            "-i",
            "sine=d=1:r=24000",
            "-f",
            "mp3",
            "-",
        ]
    )
    path = tmp_path / "test.mp3"
    result = svc.process_multicue_artifact(
        dict(speech_url="sami", mp3=data),
        path,
        auto_speed_fit=False,
        trim_silence=False,
    )
    assert path.read_bytes() == data and result["duration_ms"] > 0


def test_project_default_hybrid_reports_counts(tmp_path, monkeypatch):
    from backend import main
    from backend.knowledge_tm import KnowledgeTM
    from backend.tab_context import ProjectRoots

    monkeypatch.setattr(main, "PROJECTS_DIR", ProjectRoots(tmp_path / "projects"))
    monkeypatch.setattr(main, "knowledge_tm", KnowledgeTM(tmp_path / "fixture.db"))
    monkeypatch.setattr(main, "PROJECT_JOBS", {})
    cues = [
        dict(
            id=str(i),
            index=i,
            start_ms=i * 2000,
            end_ms=i * 2000 + 1500,
            source_text=t,
            translated_text=t,
        )
        for i, t in enumerate(["Xin chào", "Tạm biệt"], 1)
    ]
    main.save_project("hybrid", dict(id="hybrid", name="Test", cues=cues))

    def synth(text, voice):
        if "biệt" in text:
            raise sami.SamiTransientError()
        return {"mp3": AUDIO, "speech_url": "sami"}

    def save(artifact, path, **kwargs):
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(AUDIO)
        return dict(engine=artifact["speech_url"], duration_ms=500, applied_speed=1.0)

    monkeypatch.setattr(
        main.capcut_svc, "_resolve_voice_cached", lambda voice: (voice, "rid")
    )
    monkeypatch.setattr(main.capcut_svc, "process_multicue_artifact", save)
    monkeypatch.setattr(native, "fetch_batch_recursive", rescue)
    monkeypatch.setattr(sami, "synthesize", synth)
    result = main.synthesize_batch_cues(
        "hybrid", main.BatchTTSPayload(auto_speed_fit=False)
    )
    assert result["sami_count"] == result["capcut_count"] == 1
    assert result["generated_count"] == 2 and result["failed_count"] == 0
    assert "SAMI: 1 · CapCut: 1" in main.get_project_progress("hybrid")["detail"]


def test_sami_credentials_via_vault(tmp_path, monkeypatch):
    import json
    from backend import config, key_vault

    for k in ("CW_SAMI_TOKEN", "CW_SAMI_TOKENS", "CW_SAMI_APP_KEY", "CW_SAMI_SECRET_KEY", "CW_SAMI_DISABLE"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setattr(config, "DATA_DIR", tmp_path)

    vault_file = tmp_path / "api_keys.vault"
    status = key_vault.lock_keys_to_vault(
        [],
        "1234",
        vault_path=vault_file,
        bilibili_cookie="",
        sami_app_key="app_key_test",
        sami_secret_key="secret_key_test",
        sami_tokens=["tok_1", "tok_2"],
    )
    assert status["has_sami"] is True
    assert key_vault.get_vault_status(vault_file)["has_sami"] is True
    assert sami.is_configured() is False

    restored = key_vault.unlock_keys_from_vault("1234", vault_path=vault_file)
    assert restored["sami_app_key"] == "app_key_test"
    assert restored["sami_secret_key"] == "secret_key_test"
    assert restored["sami_tokens"] == ["tok_1", "tok_2"]

    key_vault.save_local_secret(tmp_path / "settings.json", json.dumps(restored))
    assert sami.is_configured() is True
    _, tokens, key, secret = sami._config()
    assert key == "app_key_test" and secret == "secret_key_test" and tokens == ["tok_1", "tok_2"]


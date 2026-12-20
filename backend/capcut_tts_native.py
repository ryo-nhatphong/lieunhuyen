"""CapCut Native Multi-Cue SSML Batch TTS with device_id rotation and 3100/429 recovery."""

from __future__ import annotations

import logging
import random
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

from backend import cancellation, config as _config  # noqa: F401
from capcut_tts_api import CapCutClient
from capcut_tts_api.config import DEFAULT_DEVICE
from capcut_tts_api.models import DeviceConfig

logger = logging.getLogger(__name__)

QUERY_OK = {"success", "succeed", "succeeded", "completed", "done"}
DEFAULT_BATCH_SIZE = 20
_gate = threading.Lock()
_resume = 0.0
_epoch = 0
_next_submit = 0.0
AUTO_BATCH_LIMIT = 3
_api_slots = threading.BoundedSemaphore(AUTO_BATCH_LIMIT)


def defer_requests(exc, attempt):
    """Honor the provider's cooldown, including a Retry-After HTTP date."""
    global _resume, _epoch
    delay = min(65, 12 * (attempt + 1))
    header = getattr(exc, "retry_after", None) or getattr(
        getattr(exc, "response", None), "headers", {}
    ).get("Retry-After")
    if header:
        from email.utils import parsedate_to_datetime

        try:
            seconds = (
                int(header)
                if str(header).isdigit()
                else parsedate_to_datetime(header).timestamp() - time.time()
            )
            delay = max(delay, seconds)
        except (ValueError, TypeError, OverflowError):
            pass
    with _gate:
        _resume = max(_resume, time.monotonic() + delay)
        _epoch += 1
    return delay


def wait_ready(cancel_check=None):
    while True:
        cancellation.check_cancelled(cancel_check)
        with _gate:
            delay = _resume - time.monotonic()
        if delay <= 0:
            return
        _sleep_cancelable(delay, cancel_check)


def _wait_for_submit(cancel_check):
    global _next_submit
    while True:
        cancellation.check_cancelled(cancel_check)
        with _gate:
            now = time.monotonic()
            delay = max(_resume, _next_submit) - now
            if delay <= 0:
                _next_submit = now + 1.0
                return
        _sleep_cancelable(delay, cancel_check)


class BatchWindow:
    """Increase after two clean waves. Any throttle resets the window."""

    def __init__(self, total):
        self.limit = AUTO_BATCH_LIMIT if total > 100 else 1
        self.width = 1
        self.streak = 0

    def finish(self, clean):
        if not clean:
            self.width, self.streak = 1, 0
        else:
            self.streak += 1
            if self.streak >= 2:
                self.width = min(self.limit, self.width + 1)
                self.streak = 0


def make_fresh_capcut_client(timeout: float = 60.0) -> CapCutClient:
    """Create a CapCutClient with a fresh 20-digit device_id/iid/tdid and clean HTTP session."""
    dev_dict = dict(DEFAULT_DEVICE)
    dev_id = str(random.randint(10**19, 10**20 - 1))
    dev_dict["device_id"] = dev_id
    dev_dict["iid"] = dev_id
    dev_dict["tdid"] = dev_id
    return CapCutClient(device=DeviceConfig(**dev_dict), timeout=timeout)


def is_rate_limit_error(exc: Exception) -> bool:
    resp = getattr(exc, "response_data", None)
    txt = str(exc).lower()
    return (
        getattr(exc, "status_code", None) == 429
        or getattr(getattr(exc, "response", None), "status_code", None) == 429
        or (isinstance(resp, dict) and str(resp.get("ret", "")) in {"3100", "-6"})
        or "3100" in txt
        or "shark block" in txt
        or "rate limit" in txt
        or "too many requests" in txt
    )


def _sleep_cancelable(
    seconds: float, cancel_check: Optional[Callable[[], bool]] = None
) -> None:
    if seconds <= 0:
        return
    end = time.monotonic() + seconds
    while (left := end - time.monotonic()) > 0:
        cancellation.check_cancelled(cancel_check)
        time.sleep(min(0.25, left))


def submit_and_query_multicue(
    texts: List[str],
    voice: str,
    resource_id: Optional[str] = None,
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    client_factory: Callable[[], CapCutClient] = make_fresh_capcut_client,
    sleep_fn: Optional[Callable[[float], None]] = None,
    max_attempts: int = 6,
) -> List[Dict[str, Any]]:
    """Submit multiple cues in 1 CapCut SSML task (need_merge_voice=False) and return per-cue artifacts."""
    waiter = sleep_fn or (lambda sec: _sleep_cancelable(sec, cancel_check))
    job = None
    client = None
    for attempt in range(max_attempts):
        cancellation.check_cancelled(cancel_check)
        if not sleep_fn:
            wait_ready(cancel_check)
        try:
            if job is None:
                client = client_factory()
                if sleep_fn is None:
                    _wait_for_submit(cancel_check)
                create_res = client.create_tts_task(
                    texts[0] if len(texts) == 1 else texts,
                    voice=voice,
                    resource_id=resource_id,
                )
                tasks = (create_res.get("data") or {}).get("tasks") or []
                if not tasks or not tasks[0].get("id") or not tasks[0].get("token"):
                    raise RuntimeError("CapCut không trả mã tác vụ TTS")
                job = tasks[0]
                bind = (
                    job.get("bind_id")
                    or (create_res.get("data") or {}).get("bind_id")
                    or ""
                )
                waiter(4.5 if len(texts) <= 5 else 6.0)
            for _ in range(30):
                cancellation.check_cancelled(cancel_check)
                if not sleep_fn:
                    wait_ready(cancel_check)
                q = client.query_tts_task(job["id"], job["token"], bind_id=bind)
                entries = (q.get("data") or {}).get("tasks") or []
                if entries:
                    st = str(entries[0].get("status") or "").lower()
                    if st in QUERY_OK:
                        return client.extract_tts_artifacts(q)
                    if st in {"failed", "cancelled", "canceled"}:
                        job = None
                        raise RuntimeError(f"Tác vụ TTS CapCut thất bại (status={st}).")
                waiter(2.5)
            raise RuntimeError("Tác vụ TTS CapCut quá thời gian chờ.")
        except cancellation.TaskCancelled:
            raise
        except Exception as exc:
            if is_rate_limit_error(exc):
                wait_s = (
                    defer_requests(exc, attempt)
                    if not sleep_fn
                    else min(65, 12 * (attempt + 1))
                )
                if attempt + 1 >= max_attempts:
                    raise
                logger.warning(
                    "[CapCut Multi-Cue] Rate limit 3100/429 trên batch(%d), tạm dừng và chờ %ds...",
                    len(texts),
                    wait_s,
                )
                waiter(wait_s)
                continue
            if getattr(exc, "status_code", None) in (401, 403):
                raise
            if attempt < min(2, max_attempts - 1):
                waiter(3 * (attempt + 1))
                continue
            raise
    raise RuntimeError(
        "Vượt quá số lần thử lại CapCut Multi-Cue TTS do giới hạn tần suất."
    )


def fetch_batch_recursive(
    items: List[Dict[str, Any]],
    voice: str,
    resource_id: Optional[str] = None,
    *,
    cancel_check: Optional[Callable[[], bool]] = None,
    submit_fn: Optional[Callable[..., List[Dict[str, Any]]]] = None,
) -> List[Tuple[Dict[str, Any], Dict[str, Any]]]:
    """Fetch artifacts for a batch of items; recursively splits batch on count mismatch or transient error."""
    if not items:
        return []
    cancellation.check_cancelled(cancel_check)
    caller = submit_fn or submit_and_query_multicue
    texts = [it["clean_text"] for it in items]
    try:
        arts = caller(texts, voice, resource_id, cancel_check=cancel_check)
        # A shortened, unlabelled list is ambiguous. Never shift speech to
        # another cue by assuming all omissions were at the end.
        valid = [
            a
            for a in arts
            if isinstance(a, dict)
            and any(a.get(k) for k in ("speech_url", "audio_url", "url"))
        ]
        if len(arts) == len(items) and all(
            not isinstance(a, dict) or not a.get("text") or a["text"] == t
            for a, t in zip(arts, texts)
        ):
            ordered = arts
        elif (
            valid
            and len(set(texts)) == len(texts)
            and all(
                isinstance(a.get("text"), str) and a["text"] in texts for a in valid
            )
            and len({a["text"] for a in valid}) == len(valid)
        ):
            by_text = {a["text"]: a for a in valid}
            ordered = [by_text.get(t) for t in texts]
        else:
            ordered = []
        good = {id(a) for a in valid}
        missing = [item.get("index", "?") for i, item in enumerate(items)
                   if not ordered or id(ordered[i]) not in good]
        if missing:
            logger.warning("[CapCut Multi-Cue] Thiếu hoặc không xác định được link cho câu %s", missing)
        if valid and ordered:
            result = []
            for item, art in zip(items, ordered):
                if id(art) in good:
                    result.append((item, art))
                else:
                    result.extend(
                        fetch_batch_recursive(
                            [item],
                            voice,
                            resource_id,
                            cancel_check=cancel_check,
                            submit_fn=caller,
                        )
                    )
            return result
        logger.warning(
            "[CapCut Multi-Cue] Lệch số artifact (%d != %d), tự chia đôi batch...",
            len(arts),
            len(items),
        )
    except cancellation.TaskCancelled:
        raise
    except Exception as exc:
        if is_rate_limit_error(exc) or getattr(exc, "status_code", None) in (401, 403):
            raise
        if len(items) == 1:
            logger.error("[CapCut Multi-Cue] Câu đơn lỗi: %s", exc)
            return []
        logger.warning(
            "[CapCut Multi-Cue] Lỗi %s, chia đôi lô câu %s",
            type(exc).__name__, [item.get("index", "?") for item in items]
        )

    if len(items) == 1:
        return []
    mid = len(items) // 2
    left = fetch_batch_recursive(
        items[:mid], voice, resource_id, cancel_check=cancel_check, submit_fn=caller
    )
    right = fetch_batch_recursive(
        items[mid:], voice, resource_id, cancel_check=cancel_check, submit_fn=caller
    )
    return left + right


def batches(
    items, size, workers, voice, resource_id, cancel_check, sami=False, on_wave=None
):
    """workers=None selects automatic scheduling. Preserve source order."""
    from backend.tab_context import ContextPool
    from backend.sami import is_configured, synthesize

    sami = sami and is_configured()
    from threading import Event

    offline = Event()

    def fetch(chunk):
        while not _api_slots.acquire(timeout=0.2):
            cancellation.check_cancelled(cancel_check)
        try:
            return fetch_locked(chunk)
        finally:
            _api_slots.release()

    def fetch_locked(chunk):
        wait_ready(cancel_check)
        if sami and not offline.is_set():
            try:
                return [(item, synthesize(item["clean_text"], voice)) for item in chunk]
            except cancellation.TaskCancelled:
                raise
            except Exception:
                offline.set()
                logger.warning("SAMI không khả dụng, dùng lại CapCut cùng giọng.")
        return fetch_batch_recursive(
            chunk, voice, resource_id, cancel_check=cancel_check
        )

    auto = workers is None
    window = BatchWindow(len(items))
    if size < 1:
        raise ValueError("Số câu mỗi lượt phải lớn hơn 0")
    if auto and len(items) <= 5:
        size = 1
    capacity = window.limit if auto else max(1, min(3, workers))
    offset = 0
    with ContextPool(max_workers=capacity) as pool:
        while offset < len(items):
            cancellation.check_cancelled(cancel_check)
            before = _epoch
            width = window.width if auto else capacity
            wave = [
                items[i : i + size]
                for i in range(offset, min(len(items), offset + width * size), size)
            ]
            if on_wave:
                on_wave(len(wave), len(wave[0]))
            futures = [pool.submit(fetch, part) for part in wave]
            clean = True
            for part, future in zip(wave, futures):
                pairs = future.result()
                clean = clean and len(pairs) == len(part)
                yield part, pairs
                offset += len(part)
            window.finish(clean and before == _epoch)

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
    global _resume
    waiter = sleep_fn or (lambda sec: _sleep_cancelable(sec, cancel_check))
    for attempt in range(max_attempts):
        cancellation.check_cancelled(cancel_check)
        while not sleep_fn:
            with _gate:
                delay = _resume - time.monotonic()
            if delay <= 0:
                break
            waiter(delay)
        client = client_factory()
        try:
            create_res = client.create_tts_task(
                texts, voice=voice, resource_id=resource_id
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
                q = client.query_tts_task(job["id"], job["token"], bind_id=bind)
                entries = (q.get("data") or {}).get("tasks") or []
                if entries:
                    st = str(entries[0].get("status") or "").lower()
                    if st in QUERY_OK:
                        return client.extract_tts_artifacts(q)
                    if st in {"failed", "cancelled", "canceled"}:
                        raise RuntimeError(f"Tác vụ TTS CapCut thất bại (status={st}).")
                waiter(2.5)
            raise RuntimeError("Tác vụ TTS CapCut quá thời gian chờ.")
        except cancellation.TaskCancelled:
            raise
        except Exception as exc:
            if is_rate_limit_error(exc):
                wait_s = min(65, 12 * (attempt + 1))
                header = getattr(getattr(exc, "response", None), "headers", {}).get(
                    "Retry-After", ""
                )
                if str(header).isdigit():
                    wait_s = max(wait_s, int(header))
                if not sleep_fn:
                    with _gate:
                        _resume = max(_resume, time.monotonic() + wait_s)
                if attempt + 1 >= max_attempts:
                    raise
                logger.warning(
                    "[CapCut Multi-Cue] Rate limit 3100/429 trên batch(%d), tạm dừng và chờ %ds...",
                    len(texts),
                    wait_s,
                )
                waiter(wait_s)
                continue
            if attempt < 2:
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
        if len(arts) == len(items) and all(
            (a.get("speech_url") or a.get("audio_url") or a.get("url")) for a in arts
        ):
            return list(zip(items, arts))
        logger.warning(
            "[CapCut Multi-Cue] Lệch số artifact (%d != %d), tự chia đôi batch...",
            len(arts),
            len(items),
        )
    except cancellation.TaskCancelled:
        raise
    except Exception as exc:
        if is_rate_limit_error(exc):
            raise
        if len(items) == 1:
            logger.error("[CapCut Multi-Cue] Câu đơn lỗi: %s", exc)
            return []
        logger.warning(
            "[CapCut Multi-Cue] Lỗi batch(%d): %s — tự chia đôi...", len(items), exc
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


def batches(items, size, workers, voice, resource_id, cancel_check, sami=False):
    """Keep at most workers outstanding. Publish in source order."""
    from collections import deque
    from backend.tab_context import ContextPool
    from backend.sami import synthesize
    from threading import Event

    offline = Event()

    def fetch(chunk):
        cancellation.check_cancelled(cancel_check)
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

    queue = deque()
    with ContextPool(max_workers=workers) as pool:
        for i in range(0, len(items), size):
            if len(queue) == workers:
                chunk, future = queue.popleft()
                yield chunk, future.result()
            part = items[i : i + size]
            queue.append((part, pool.submit(fetch, part)))
        for chunk, future in queue:
            yield chunk, future.result()

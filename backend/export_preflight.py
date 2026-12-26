"""Read-only checks shared by the export dialog and the render endpoint."""
import math
import os
import shutil
from pathlib import Path

from backend import tts_freshness
from backend.render_service import _resolve_custom_export_dest


def inspect(
    project,
    folder: Path,
    *,
    start=None,
    end=None,
    fast=False,
    custom_path=None,
    auto_fit=None,
    tts_batch_view=False,
    require_full_tts: bool = False,
):
    errors, warnings = [], []
    cue_issues = []
    duration = (project.get("duration_ms") or 0) / 1000
    start = 0.0 if start is None else start
    valid_range = math.isfinite(start) and start >= 0 and (
        end is None or math.isfinite(end) and end > start
    ) and (not duration or start < duration)
    if not valid_range:
        errors.append("Khoảng thời gian xuất không hợp lệ.")
    stop = min(end, duration) if end is not None and duration else end
    if stop is None and duration:
        stop = duration
    raw_vfile = str(project.get("video_file") or "").strip()
    source = (folder / raw_vfile).resolve() if raw_vfile else folder.resolve()
    source_ok = tts_freshness.audio_present(folder, raw_vfile)
    # Also accept a valid symlink directly inside project folder (no ".." traversal)
    if not source_ok and raw_vfile and ".." not in Path(raw_vfile).parts:
        cand = folder / raw_vfile
        try:
            if cand.is_file() and cand.stat().st_size > 0:
                source_ok = True
                source = cand.resolve()
        except OSError:
            pass
    if not source_ok:
        errors.append("Không tìm thấy video nguồn hoặc file nguồn đang trống.")

    try:
        output = (_resolve_custom_export_dest(custom_path, "cineweave.mp4") if custom_path
                  else folder / "exports" / "cineweave.mp4").resolve()
        if output == source:
            errors.append("Nơi lưu trùng video nguồn. Hãy chọn tên khác.")
        volumes = {}
        for label, ancestor in (("thư mục dự án", folder.resolve()), ("nơi lưu", output.parent)):
            while not ancestor.exists() and ancestor != ancestor.parent:
                ancestor = ancestor.parent
            if not ancestor.is_dir() or not os.access(ancestor, os.W_OK):
                errors.append(f"Không thể ghi vào {label}.")
                continue
            free = shutil.disk_usage(ancestor).free
            volumes[label] = free
            if free <= 0:
                errors.append(f"Hết chỗ trống tại {label}.")
        if source_ok and duration > 0 and valid_range and stop is not None:
            src_estimate = source.stat().st_size * (stop - start) / duration
            # A comparison against source size, not an encoder bitrate prediction.
            for label, free in volumes.items():
                if free < max(64 * 1024**2, src_estimate * (2 if label == "thư mục dự án" or not custom_path else 1)):
                    warnings.append(f"Có thể thiếu chỗ trống ở {label}. Kiểm tra bằng một đoạn xuất thử.")
    except (OSError, RuntimeError, ValueError):
        errors.append("Không đọc được thông tin đường dẫn hoặc ổ đĩa xuất.")

    tracks = project.get("tracks_state") or {}
    if fast and not tracks.get("blur_muted") and any(b.get("enabled", True) for b in project.get("blur_regions") or []):
        warnings.append("Xuất nhanh giữ luồng hình gốc, không áp vùng mờ. Chọn xuất đầy đủ để che phụ đề gốc.")
    cues = project.get("cues") or []
    translated_in_range = 0
    missing_voice_in_range = 0
    if valid_range and (tts_batch_view or not tracks.get("tts_muted")):
        for cue, following in zip(cues, tts_freshness.next_active_starts(cues)):
            if (not cue.get("translated_text") or cue.get("is_merged_duplicate") or
                cue.get("end_ms", 0) <= start * 1000 or
                stop is not None and cue.get("start_ms", 0) >= stop * 1000):
                continue
            translated_in_range += 1
            voice = ((None if tts_batch_view else cue.get("voice_type"))
                     or project.get("default_voice") or "BV074_streaming")
            timing = tts_freshness.timing_key(cue, following, project.get("auto_speed_fit", True)
                                            if auto_fit is None else auto_fit)
            from backend.text_normalizer import normalize
            original = tts_freshness.cue_text(cue)
            spoken = normalize(original, project, cue)
            status = tts_freshness.status(
                cue, folder, spoken, voice, timing=timing,
                allow_edge=not tts_batch_view and not (project.get("studio") or {}).get("lockVoice", True),
            )
            if status == "unverified" and spoken != original:
                status = "stale"
            if status == "missing":
                missing_voice_in_range += 1
            if status != "current":
                cue_issues.append({"id": cue.get("id"), "index": cue.get("index"), "status": status})
            if cue.get("over_speed"):
                cue_issues.append({"id": cue.get("id"), "index": cue.get("index"), "status": "over_speed"})
    if (
        require_full_tts
        and not tts_batch_view
        and not tracks.get("tts_muted")
        and translated_in_range > 0
        and missing_voice_in_range > 0
    ):
        voiced = translated_in_range - missing_voice_in_range
        errors.append(
            f"Thiếu giọng đọc TTS: mới có {voiced}/{translated_in_range} câu có giọng "
            f"(thiếu {missing_voice_in_range} câu). Hãy tạo đủ 100% giọng đọc trước khi xuất phim "
            f"hoặc bật allow_partial_tts=true nếu muốn bỏ qua."
        )
    return {
        "errors": errors,
        "warnings": warnings,
        "cue_issues": cue_issues,
        "voiced_count": max(0, translated_in_range - missing_voice_in_range),
        "translated_count": translated_in_range,
    }

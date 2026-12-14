"""Keep points before retranslation; recovery always creates a separate project."""
import json
import os
import re
import shutil
import tempfile
import time
import uuid
from pathlib import Path


def _asset(folder, rel):
    path = (folder / rel).resolve()
    if not path.is_relative_to(folder.resolve()) or not path.is_file():
        raise FileNotFoundError("Thiếu hoặc không hợp lệ: " + str(rel))
    return path


def _media(project):
    refs = [project.get("video_file"), project.get("bgm_file")]
    refs.extend(cue.get("tts_file") for cue in project.get("cues") or [])
    return list(dict.fromkeys(rel for rel in refs if rel))


def snapshot(folder: Path, project):
    root = folder / "_recovery"
    root.mkdir(parents=True, exist_ok=True)
    ident = f"{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex}"
    with tempfile.TemporaryDirectory(prefix="pending-", dir=root) as temp:
        stage = Path(temp) / "point"
        stage.mkdir()
        # References only: translations do not delete media. No duplicate video/audio bytes on save.
        (stage / "project.json").write_text(json.dumps(project, ensure_ascii=False), encoding="utf-8")
        os.replace(stage, root / ident)
    return ident


def list_points(folder: Path):
    return sorted(
        (p.parent.name for p in (folder / "_recovery").glob("*/project.json")
         if re.fullmatch(r"\d{8}-\d{6}-[0-9a-f]{32}", p.parent.name)), reverse=True)


def restore_copy(folder: Path, ident, dest_root: Path, write_project):
    if ident not in list_points(folder):
        raise FileNotFoundError("Không tìm thấy điểm khôi phục.")
    state = json.loads((folder / "_recovery" / ident / "project.json").read_text(encoding="utf-8"))
    if not state.get("video_file"):
        raise FileNotFoundError("Điểm khôi phục không có video nguồn.")
    files = {rel: _asset(folder, rel) for rel in _media(state)}
    if shutil.disk_usage(dest_root).free < sum(p.stat().st_size for p in files.values()):
        raise OSError("Không đủ chỗ để khôi phục thành dự án riêng.")
    restored_id = "recovered-" + uuid.uuid4().hex
    scope = state.get("name_scope") or state.get("id")
    state["id"] = restored_id
    state["name_scope"] = scope
    state["name"] = (state.get("name") or "Dự án") + " (bản khôi phục)"
    state["exports"] = []
    state.pop("episode_of", None)
    prefix = f"/api/projects/{restored_id}/media/"
    state["video_url"] = prefix + state["video_file"]
    state["bgm_url"] = prefix + state["bgm_file"] if state.get("bgm_file") else None
    for cue in state.get("cues") or []:
        cue["tts_audio_url"] = prefix + cue["tts_file"] if cue.get("tts_file") else None
    target = dest_root / restored_id
    with tempfile.TemporaryDirectory(prefix="restore-", dir=dest_root) as temp:
        stage = Path(temp) / "copy"
        stage.mkdir()
        for rel, source in files.items():
            dest = (stage / rel).resolve()
            if not dest.is_relative_to(stage.resolve()):
                raise ValueError("Đường dẫn khôi phục không hợp lệ.")
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(source, dest)
        write_project(stage, state)
        os.replace(stage, target)
    return state

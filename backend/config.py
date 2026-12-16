import os
import sys
from pathlib import Path
import imageio_ffmpeg

os.environ["PYTHONUTF8"] = "1"

BASE_DIR = Path(__file__).resolve().parent.parent
VENDOR_CAPCUT_DIR = BASE_DIR / "vendor" / "capcut-tts-api-main"
if str(VENDOR_CAPCUT_DIR) not in sys.path:
    sys.path.insert(0, str(VENDOR_CAPCUT_DIR))

DATA_DIR = BASE_DIR / "data"
# Keep Temp (working files) and Exports as two separate folders by default:
# - On machines with E:\Trash (AI Local convention): E:\Trash\CineWeave_Temp\<app> & E:\Trash\CineWeave_Exports
# - On standalone GitHub clones (no E:\Trash): <repo>\temp & <repo>\exports (auto-created inside the cloned folder)
# Both can be overridden via CINEWEAVE_WORK_DIR / CINEWEAVE_EXPORT_DIR; Exports can also be picked per-render in UI.
_HAS_E_TRASH = Path("E:/Trash").is_dir()
WORK_DIR = Path(
    os.environ.get("CINEWEAVE_WORK_DIR")
    or (f"E:/Trash/CineWeave_Temp/{BASE_DIR.name}" if _HAS_E_TRASH else str(BASE_DIR / "temp"))
)
EXPORT_DIR = Path(
    os.environ.get("CINEWEAVE_EXPORT_DIR")
    or ("E:/Trash/CineWeave_Exports" if _HAS_E_TRASH else str(BASE_DIR / "exports"))
)
PROJECTS_DIR = WORK_DIR / "projects"
WORKSPACE_DIR = WORK_DIR / "workspace"
TEMP_DIR = WORK_DIR / "tmp"
VOICE_PREVIEW_DIR = DATA_DIR / "voice_previews"
FONTS_DIR = BASE_DIR / "assets" / "fonts"

for d in (DATA_DIR, EXPORT_DIR, PROJECTS_DIR, WORKSPACE_DIR, TEMP_DIR, VOICE_PREVIEW_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)
# tempfile.* and child processes (ffmpeg, OCR) write scratch here, never to C:.
os.environ["TEMP"] = os.environ["TMP"] = str(TEMP_DIR)

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

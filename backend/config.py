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
# Heavy working files (downloads, SRT, TTS, per-tab copies, OS temp) live off drive D/C:
# E:\Trash\CineWeave_Temp\<app folder> when E:\Trash exists, override with CINEWEAVE_WORK_DIR.
WORK_DIR = Path(
    os.environ.get("CINEWEAVE_WORK_DIR")
    or (f"E:/Trash/CineWeave_Temp/{BASE_DIR.name}" if Path("E:/Trash").is_dir() else str(DATA_DIR))
)
PROJECTS_DIR = WORK_DIR / "projects"
WORKSPACE_DIR = WORK_DIR / "workspace"
TEMP_DIR = WORK_DIR / "tmp"
VOICE_PREVIEW_DIR = DATA_DIR / "voice_previews"
FONTS_DIR = BASE_DIR / "assets" / "fonts"

for d in (DATA_DIR, PROJECTS_DIR, WORKSPACE_DIR, TEMP_DIR, VOICE_PREVIEW_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)
# tempfile.* and child processes (ffmpeg, OCR) write scratch here, never to C:.
os.environ["TEMP"] = os.environ["TMP"] = str(TEMP_DIR)

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

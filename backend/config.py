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
PROJECTS_DIR = DATA_DIR / "projects"
VOICE_PREVIEW_DIR = DATA_DIR / "voice_previews"
FONTS_DIR = BASE_DIR / "assets" / "fonts"

for d in (DATA_DIR, PROJECTS_DIR, VOICE_PREVIEW_DIR, FONTS_DIR):
    d.mkdir(parents=True, exist_ok=True)

FFMPEG_EXE = imageio_ffmpeg.get_ffmpeg_exe()

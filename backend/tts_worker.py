"""Disposable or persistent TTS worker process. Parent owns and can terminate this process tree."""
import json
import sys
from pathlib import Path


def _handle_request(svc, values: dict) -> dict:
    values = dict(values)
    values["output_path"] = Path(values["output_path"])
    return svc.generate_tts_file(**values)


def main():
    from backend.capcut_service import CapCutService

    svc = CapCutService()
    if "--daemon" in sys.argv:
        for raw_line in sys.stdin:
            line = raw_line.strip()
            if not line:
                continue
            try:
                values = json.loads(line)
                result = _handle_request(svc, values)
                print("CINEWEAVE_TTS_RESULT=" + json.dumps({"ok": True, "data": result}, ensure_ascii=True), flush=True)
            except Exception as exc:
                print("CINEWEAVE_TTS_RESULT=" + json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=True), flush=True)
        return

    values = json.load(sys.stdin)
    result = _handle_request(svc, values)
    print("CINEWEAVE_TTS_RESULT=" + json.dumps(result, ensure_ascii=True), flush=True)


if __name__ == "__main__":
    main()

"""One disposable TTS request. Parent owns and can terminate this process tree."""
import json
import sys
from pathlib import Path

def main():
    from backend.capcut_service import CapCutService
    values=json.load(sys.stdin)
    values['output_path']=Path(values['output_path'])
    result=CapCutService().generate_tts_file(**values)
    print('CINEWEAVE_TTS_RESULT='+json.dumps(result,ensure_ascii=True),flush=True)

if __name__=='__main__': main()

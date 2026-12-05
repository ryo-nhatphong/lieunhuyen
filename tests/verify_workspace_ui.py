"""Render real Qt WebEngine pages and exercise editor against isolated fixture data."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu'
import base64
import json
from pathlib import Path
import socket
import sys
import tempfile
import threading
import time
import subprocess
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from PIL import Image, ImageDraw, ImageFont
from PyQt6.QtCore import QEventLoop, QTimer, QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEnginePage
import uvicorn
from backend import main, workspace_api as api, workspace_store as store, publishing_service as pub
from backend.config import FFMPEG_EXE

OUTPUT = Path(__file__).resolve().parents[1] / 'data/maintenance/ui_verification'
OUTPUT.mkdir(parents=True, exist_ok=True)

def wait(ms):
    loop=QEventLoop();QTimer.singleShot(ms,loop.quit);loop.exec()

def js(view, script):
    loop=QEventLoop();result=[]
    view.page().runJavaScript(script,lambda x:(result.append(x),loop.quit()))
    QTimer.singleShot(10000,loop.quit);loop.exec()
    if not result: raise AssertionError('JavaScript callback timed out')
    return result[0]

def eventually(view, expression, timeout=15):
    deadline=time.time()+timeout
    while time.time()<deadline:
        if js(view,expression):return
        wait(100)
    raise AssertionError('UI condition timed out: '+expression)

def run():
    with tempfile.TemporaryDirectory(prefix='cineweave-ui-', dir=OUTPUT.parent) as temp:
        root=Path(temp);projects=root/'projects';folder=projects/'test-ui';folder.mkdir(parents=True)
        store.write_json(folder/'project.json',{'id':'test-ui','name':'Tập mẫu — Kiểm tra giao diện','video_file':'', 'source_url':'','exports':[],'updated_at':time.time()})
        im=Image.new('RGB',(1280,720),'#203251');d=ImageDraw.Draw(im)
        font=ImageFont.truetype('C:/Windows/Fonts/arial.ttf',72)
        d.text((90,270),'CINEWEAVE STUDIO',font=font,fill='#ffffff')
        im.save(folder/'thumbnail_original_12345678.png')
        subprocess.run([FFMPEG_EXE, '-hide_banner', '-loglevel', 'error', '-y', '-loop', '1',
            '-i', str(folder/'thumbnail_original_12345678.png'), '-t', '2', '-vf', 'scale=640:360',
            '-c:v', 'libvpx-vp9', '-pix_fmt', 'yuv420p', str(folder/'sample.webm')], check=True)
        subprocess.run([FFMPEG_EXE, '-hide_banner', '-loglevel', 'error', '-y',
            '-i', str(folder/'sample.webm'), '-c:v', 'libx264', '-pix_fmt', 'yuv420p', str(folder/'sample.mp4')], check=True)
        fixture = main._build_project_dict('test-ui', 'Tập mẫu — Kiểm tra giao diện', 'sample.webm',
            {'width':640,'height':360,'fps':25,'duration_ms':2000}, [
                {'id':'cue-0001','index':1,'start_ms':0,'end_ms':2000,'source_text':'新的旅程开始了',
                 'translated_text':'Một hành trình mới bắt đầu.','speaker':'','voice_type':'BV074_streaming',
                 'tts_file':None,'tts_audio_url':None,'tts_duration_ms':0,'tts_speed':1.0,'volume':1.0}])
        fixture['updated_at']=time.time()
        store.write_json(folder/'project.json',fixture)
        store.write_json(folder/'editorial.json',{'project_id':'test-ui','revision':0,'approved_revision':None,
             'source':{'title':'Original title','description':'Original description'},'title':'Hành trình mới',
             'description':'Một câu chuyện được biên tập tại CineWeave Studio.','hashtags':'#phim #thuyetminh',
             'layers':[],'width':1280,'height':720,'original_image':'thumbnail_original_12345678.png','thumbnail':''})
        patches=[patch.object(main,'PROJECTS_DIR',projects),patch.object(api,'PROJECTS_DIR',projects),patch.object(store,'PROJECTS_DIR',projects),patch.object(store,'ROOT',root/'workspace'),patch.object(pub,'ROOT',root/'publishing'),patch.object(main.knowledge_tm,'get_stats',return_value={'total_entries':1})]
        for p in patches:p.start()
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        server=uvicorn.Server(uvicorn.Config(main.app,log_level='error',lifespan='off'))
        worker=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);worker.start()
        for _ in range(100):
            if server.started:break
            time.sleep(.05)
        # Exercise real downloader + FFmpeg using a tiny loopback fixture, no public video.
        job=store.create_task('download',{'urls':[f'http://127.0.0.1:{port}/api/projects/test-ui/media/sample.mp4'],
            'quality':'360','fetch_subs':False,'metadata_only':False,'auto_handoff':False})
        api.run_download(job['id'],job['payload'])
        downloaded=store.get_task(job['id'])
        assert downloaded['status']=='completed',downloaded
        assert downloaded['project_ids'],downloaded
        for pid in downloaded['project_ids']:
            assert (projects/pid/'source_video.mp4').stat().st_size>0
        print('Download PASS: real loopback media -> project -> editorial metadata.')
        app=QApplication(sys.argv)
        errors=[]
        class Page(QWebEnginePage):
            def javaScriptConsoleMessage(self,level,message,line,source):
                if level==QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                    errors.append(message)
        view=QWebEngineView();view.setPage(Page(view));view.resize(1500,1100);view.show()
        try:
            for mode in ('download','translate','editor','publish'):
                view.resize(1500,1100)
                route = '/?project=test-ui' if mode=='translate' else f'/workspace.html?view={mode}&project=test-ui'
                route += ('&' if '?' in route else '?') + 'embedded=1'
                view.setUrl(QUrl(f'http://127.0.0.1:{port}'+route))
                if mode=='translate':
                    eventually(view,"Boolean(typeof state!=='undefined' && state.project?.id==='test-ui')")
                    eventually(view,"document.getElementById('mainVideo')?.readyState>=2")
                    print('Tab 2 state:', js(view,"JSON.stringify({toast:document.getElementById('toastBanner')?.textContent,cues:state.project.cues?.length,count:document.getElementById('cueCountBadge')?.textContent,duration:state.project.duration_ms})"))
                    eventually(view,"document.getElementById('cueCountBadge')?.textContent==='1/1 câu'")
                else:
                    eventually(view,"document.getElementById('connection')?.textContent==='Máy chủ đang hoạt động'")
                if mode=='editor':
                    eventually(view,"Boolean(typeof draft!=='undefined' && draft && image)")
                    js(view,"document.getElementById('addText').click(); document.getElementById('layerText').value='BẢN DỊCH MỚI'; document.getElementById('layerText').dispatchEvent(new Event('input')); document.getElementById('saveDraft').click();")
                    eventually(view,"!dirty && !saving && draft.revision>0")
                    js(view,"document.getElementById('approve').click()")
                    eventually(view,"draft.approved_revision===draft.revision")
                    saved=store.editorial('test-ui');assert saved['layers'][0]['text']=='BẢN DỊCH MỚI'
                    assert (folder/saved['thumbnail']).exists()
                if mode=='publish':
                    eventually(view,"document.getElementById('publishTitle').value==='Hành trình mới'")
                    assert js(view,"document.getElementById('readiness').textContent.includes('Nội dung đã duyệt')")
                if mode!='translate':
                    height=js(view,'document.documentElement.scrollHeight')
                    view.resize(1500,min(2400,int(height)+10))
                else:
                    view.resize(1500,1102)
                wait(1000)
                assert view.grab().save(str(OUTPUT/(mode+'.png')))
                chrome=Path('C:/Program Files/Google/Chrome/Application/chrome.exe')
                if chrome.exists():
                    height={'download':1250,'translate':1100,'editor':1800,'publish':1850}[mode]
                    # Chromium headless screenshot flushes its compositor reliably; Qt offscreen
                    # QWidget.grab can retain a stale surface after an asynchronous page update.
                    shot=subprocess.run([str(chrome),'--headless=new','--disable-gpu','--no-first-run',
                        '--no-default-browser-check',f'--user-data-dir={root / "chrome-profile"}',
                        '--force-device-scale-factor=1',f'--window-size=1500,{height}',
                        '--virtual-time-budget=5000',f'--screenshot={OUTPUT / (mode + ".png")}',
                        f'http://127.0.0.1:{port}'+route],capture_output=True,timeout=45)
                    assert shot.returncode==0,shot.stderr.decode(errors='replace')[-500:]
                assert not js(view,"document.documentElement.scrollWidth>window.innerWidth"), 'Horizontal overflow'
                print(mode,'rendered and verified')
            assert not errors,errors
            print('UI PASS: editor save/approve, publish handoff, four layouts; no JS errors.')
            # Actual offline OCR test, no downloaded assets or GPU.
            result=api.ocr('test-ui')
            text=' '.join(x['text'] for x in result['items'])
            assert 'CINEWEAVE' in text.upper(),text
            print('OCR PASS:',text)
        finally:
            view.close();server.should_exit=True;worker.join(10)
            for p in reversed(patches):p.stop()

if __name__=='__main__':run()

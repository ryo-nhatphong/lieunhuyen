"""Real Qt single-window shell: retained tab documents and scoped close."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS']='--disable-gpu'
import json
import socket
import sys
import tempfile
import threading
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import uvicorn
from PyQt6.QtCore import QTimer
from PyQt6.QtWidgets import QMainWindow
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtNetwork import QLocalSocket
from backend import main,tab_context as tabs,workspace_api as api,workspace_store as store
import desktop_app
from verify_workspace_ui import js,eventually,wait,OUTPUT

errors=[]
with tempfile.TemporaryDirectory(prefix='tabs-ui-') as temp:
    root=Path(temp);projects=root/'projects';projects.mkdir()
    folder=projects/'fixture';folder.mkdir()
    (folder/'project.json').write_text(json.dumps({'id':'fixture','name':'Original','video_file':'','cues':[],'exports':[]}))
    patches=[patch.object(tabs,'DATA_DIR',root),patch.object(store,'ROOT',root/'workspace'),
        patch.object(main.knowledge_tm,'get_stats',return_value={'total_entries':1})]
    patches += [patch.object(m,'PROJECTS_DIR',tabs.ProjectRoots(projects)) for m in (main,api,store)]
    for p in patches:p.start()
    sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
    server=uvicorn.Server(uvicorn.Config(main.app,log_level='error',lifespan='off'))
    worker=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);worker.start()
    for _ in range(100):
        if server.started:break
        time.sleep(.05)
    desktop_app.APP_URL=f'http://127.0.0.1:{port}'
    def ready(app,window,windows):
        def verify():
            try:
                view=window.findChild(QWebEngineView)
                eventually(view,"window.workspaces && Object.keys(workspaces.tabs).length===1")
                eventually(view,"Boolean(document.querySelector('iframe')?.contentDocument?.getElementById('urls'))")
                js(view,"window.a=workspaces.activeTabId;window.frameA=document.querySelector('iframe');frameA.contentDocument.getElementById('urls').value='TAB A';frameA.contentWindow.setTimeout(()=>{workspaces.complete(a,'delayed',42)},800);document.getElementById('addTab').click()")
                eventually(view,"Object.keys(workspaces.tabs).length===2")
                eventually(view,"Boolean(document.querySelector('iframe:not([hidden])')?.contentDocument?.getElementById('urls'))")
                js(view,"window.b=workspaces.activeTabId;document.querySelector('iframe:not([hidden])').contentDocument.getElementById('urls').value='TAB B'")
                eventually(view,"workspaces.tabs[a].tasks.get('delayed')?.result===42")
                assert js(view,"workspaces.activeTabId===b && frameA.contentDocument.getElementById('urls').value==='TAB A'")
                js(view,"cineShell.activate(a)")
                assert js(view,"document.querySelector('iframe:not([hidden])')===frameA"),'Switch remounted document'
                js(view,"cineShell.activate(b)")
                # Actual durable backend jobs owned by different tabs.
                a,b=js(view,'[a,b]');jobs=[]
                for id in (a,b):
                    token=tabs.CURRENT.set(tabs.TABS[id])
                    try:jobs.append(store.create_task('download',{'urls':[]}))
                    finally:tabs.CURRENT.reset(token)
                js(view,"cineShell.closeTab(a).catch(e=>window.closeError=e.message)")
                eventually(view,"!workspaces.tabs[a]")
                assert store.get_task(jobs[0]['id'])['cancel']
                assert not store.get_task(jobs[1]['id'])['cancel']
                assert js(view,"document.querySelector('iframe:not([hidden])').contentDocument.getElementById('urls').value==='TAB B'")
                js(view,"window.open('/workspace.html?view=editor','_blank')")
                wait(300)
                assert len(windows)==1
                assert len([w for w in app.topLevelWidgets() if isinstance(w,QMainWindow)])==1
                # Second launch intent must reach this existing window.
                name='CineWeave-'+__import__('hashlib').sha256((str(desktop_app.BASE_DIR)+desktop_app.APP_URL).encode()).hexdigest()[:16]
                peer=QLocalSocket();peer.connectToServer(name);assert peer.waitForConnected(1000)
                peer.write(b'editor');peer.waitForBytesWritten(1000)
                eventually(view,"workspaces.tabs[b].activeView.startsWith('editor:')")
                eventually(view,"Boolean(document.querySelector('iframe:not([hidden])')?.contentDocument?.getElementById('editTitle'))")
                eventually(view,"workspaces.tabs[b].views.get(workspaces.tabs[b].activeView)?.state?.draft?.title==='Original'")
                js(view,"window.frameB=document.querySelector('iframe:not([hidden])');frameB.contentDocument.getElementById('editTitle').value='Only B';frameB.contentDocument.getElementById('editTitle').dispatchEvent(new frameB.contentWindow.Event('input'));frameB.contentDocument.getElementById('saveDraft').click()")
                eventually(view,"workspaces.tabs[b].views.get(workspaces.tabs[b].activeView).state.draft.revision>0")
                assert len(windows)==1
                js(view,"cineShell.createTab('editor','fixture').then(id=>window.c=id)")
                eventually(view,"Boolean(window.c && workspaces.tabs[c].views.get(workspaces.tabs[c].activeView)?.state?.draft?.title==='Original')")
                assert js(view,"frameB.contentDocument.getElementById('editTitle').value==='Only B'")
                assert json.loads((root/'workspace'/'tabs'/b/'projects'/'fixture'/'editorial.json').read_text(encoding='utf-8'))['title']=='Only B'
                assert not (folder/'editorial.json').exists()
                wait(1000)
                OUTPUT.mkdir(parents=True,exist_ok=True)
                assert view.grab().save(str(OUTPUT/'single-window-tabs.png'))
                print('PASS one QMainWindow, +/switch/x, retained DOM, background completion, scoped cancellation, IPC reuse')
            except Exception as exc:
                print('SHELL',js(view,"JSON.stringify({error:document.getElementById('tabError')?.textContent,frames:[...document.querySelectorAll('iframe')].map(f=>({src:f.src,html:f.contentDocument?.body?.innerHTML.slice(0,1500)}))})"))
                import traceback;traceback.print_exc();errors.append(str(exc))
            finally:window.close();app.quit()
        QTimer.singleShot(500,verify)
    try:desktop_app.launch_qt_desktop(ready)
    finally:
        server.should_exit=True;worker.join(10)
        for p in reversed(patches):p.stop()
if errors:raise AssertionError(errors)

"""Verify the real desktop wrapper keeps sibling windows and backend alive."""
import os
os.environ['QT_QPA_PLATFORM']='offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS']='--disable-gpu'
import socket
import sys
import threading
import time
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import requests
import uvicorn
from PyQt6.QtCore import QTimer
from PyQt6.QtWebEngineWidgets import QWebEngineView
from fastapi import FastAPI
from fastapi.responses import HTMLResponse
import desktop_app

server_app=FastAPI()
@server_app.get('/workspace.html')
def fixture():return HTMLResponse('<title>Window test</title><h1>Window lifecycle fixture</h1>')
sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
server=uvicorn.Server(uvicorn.Config(server_app,log_level='error'))
thread=threading.Thread(target=server.run,kwargs={'sockets':[sock]},daemon=True);thread.start()
for _ in range(100):
    if server.started:break
    time.sleep(.05)
desktop_app.APP_URL=f'http://127.0.0.1:{port}'
errors=[]
def ready(app,root,windows):
    def open_children():
        view=root.findChild(QWebEngineView)
        view.page().runJavaScript("['translate','editor','publish'].forEach(v=>window.open('/workspace.html?view='+v,'_blank'))")
        QTimer.singleShot(1500,check)
    def check():
        try:
            assert len(windows)==4,f'Expected 4 windows, got {len(windows)}'
            assert all(w.isVisible() for w in windows)
            root.close()
            assert all(w.isVisible() for w in windows[1:]),'Closing first window closed siblings'
            assert requests.get(desktop_app.APP_URL+'/workspace.html',timeout=5).status_code==200
            print('PASS: four actual QMainWindows; closing first preserves siblings and server.')
        except Exception as exc:
            errors.append(str(exc))
        finally:
            for w in windows:w.close()
            app.quit()
    QTimer.singleShot(1500,open_children)
try:
    desktop_app.launch_qt_desktop(ready)
finally:
    server.should_exit=True;thread.join(10)
if errors:raise AssertionError(errors)

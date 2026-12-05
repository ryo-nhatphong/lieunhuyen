"""Exercise merge selection, order and real FFmpeg queue through Qt WebEngine."""
import os
os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QTWEBENGINE_CHROMIUM_FLAGS'] = '--disable-gpu'
from pathlib import Path
import socket
import sys
import threading
import time
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import uvicorn
from PyQt6.QtCore import QUrl
from PyQt6.QtWidgets import QApplication
from PyQt6.QtWebEngineWidgets import QWebEngineView
from PyQt6.QtWebEngineCore import QWebEnginePage
from test_video_merge import MergeTests
from verify_workspace_ui import js, wait, eventually
from backend import main, workspace_store as store


def run():
    fixture = MergeTests()
    fixture.setUp()
    sock = socket.socket()
    sock.bind(('127.0.0.1', 0))
    port = sock.getsockname()[1]
    server = uvicorn.Server(uvicorn.Config(main.app, log_level='error', lifespan='off'))
    worker = threading.Thread(target=server.run, kwargs={'sockets': [sock]}, daemon=True)
    worker.start()
    for _ in range(100):
        if server.started:
            break
        time.sleep(.05)
    app = QApplication(sys.argv)
    errors = []
    class Page(QWebEnginePage):
        def javaScriptConsoleMessage(self, level, message, line, source):
            if level == QWebEnginePage.JavaScriptConsoleMessageLevel.ErrorMessageLevel:
                errors.append(message)
    view = QWebEngineView()
    view.setPage(Page(view))
    view.resize(1500, 1300)
    view.show()
    try:
        assert server.started
        view.setUrl(QUrl(f'http://127.0.0.1:{port}/workspace.html?view=download&embedded=1'))
        eventually(view, "document.querySelectorAll('[data-merge-id]').length===2")
        assert js(view, "document.getElementById('mergeSelected').disabled")
        js(view, "document.getElementById('metadataOnly').click()")
        assert js(view, "document.getElementById('mergeEpisodes').disabled")
        js(view, "document.getElementById('metadataOnly').click();document.getElementById('autoHandoff').checked=false;document.querySelector('[data-merge-id=one]').click();document.querySelector('[data-merge-id=two]').click();")
        assert js(view, 'JSON.stringify(mergeSelection)') == '["one","two"]'
        js(view, "document.querySelector('#mergeOrder button[aria-label=\"Đưa video xuống\"]').click()")
        assert js(view, 'JSON.stringify(mergeSelection)') == '["two","one"]'
        js(view, "document.getElementById('mergeName').value='UI combined';document.getElementById('mergeSelected').click()")
        eventually(view, "document.getElementById('jobs').textContent.includes('completed')")
        assert js(view, "document.getElementById('jobs').textContent.includes('Gộp video')")
        jobs = store.task_list()
        assert len(jobs) == 1 and jobs[0]['status'] == 'completed', jobs
        assert jobs[0]['source_project_ids'] == ['two', 'one']
        assert all(p.exists() for p in fixture.paths)
        assert not js(view, 'document.documentElement.scrollWidth>window.innerWidth')
        output = Path('data/maintenance/ui_verification')
        output.mkdir(parents=True, exist_ok=True)
        wait(800)
        assert view.grab().save(str(output/'merge-download.png'))
        assert not errors, errors
        print('UI PASS: selection, reorder, metadata-only guard, queued merge, MP4 and original preservation; no JS errors.')
    finally:
        view.close()
        server.should_exit = True
        worker.join(10)
        fixture.tearDown()


if __name__ == '__main__':
    run()

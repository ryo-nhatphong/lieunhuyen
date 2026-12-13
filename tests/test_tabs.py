"""Real HTTP ownership, private project copies and cooperative close tests."""
import json
import sys
import tempfile
import threading
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
import socket
import time
import uvicorn
from backend import main, tab_context as tabs, workspace_api as api, workspace_store as store


class TabTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name);self.projects=self.root/'projects';self.projects.mkdir()
        p=self.projects/'fixture';p.mkdir()
        (p/'project.json').write_text(json.dumps({'id':'fixture','name':'Original','video_file':'video.mp4','cues':[],'exports':[]}))
        (p/'video.mp4').write_bytes(b'input video')
        self.patches=[patch.object(tabs,'DATA_DIR',self.root),patch.object(main,'SETTINGS_FILE',self.root/'settings.json'),
            patch.object(store,'ROOT',self.root/'workspace'),patch.object(main.knowledge_tm,'get_stats',return_value={'total_entries':1})]
        self.patches += [patch.object(m,'PROJECTS_DIR',tabs.ProjectRoots(self.projects)) for m in (main,api,store)]
        for p in self.patches:p.start()
        sock=socket.socket();sock.bind(('127.0.0.1',0));port=sock.getsockname()[1]
        self.server=uvicorn.Server(uvicorn.Config(main.app,log_level='error',lifespan='off'))
        self.worker=threading.Thread(target=self.server.run,kwargs={'sockets':[sock]},daemon=True);self.worker.start()
        for _ in range(100):
            if self.server.started:break
            time.sleep(.05)
        class Client(requests.Session):
            def request(client,method,url,**kw):return super().request(method,f'http://127.0.0.1:{port}'+url,timeout=15,**kw)
        self.client=Client()
        self.ids=[str(uuid.uuid4()),str(uuid.uuid4())]
        for id in self.ids:self.assertEqual(self.client.post('/api/tabs/'+id,headers={'X-Cineweave':'workspace'}).status_code,200)
    def tearDown(self):
        self.client.close()
        self.server.should_exit=True;self.worker.join(10)
        for id in self.ids:tabs.TABS.pop(id,None)
        for p in reversed(self.patches):p.stop()
        self.temp.cleanup()
    def headers(self,id):return {'X-Cineweave':'workspace','X-Workspace-Tab':id}
    def test_private_projects_settings_and_media(self):
        a,b=self.ids
        for id,name in [(a,'A'),(b,'B')]:
            data=self.client.get('/api/projects/fixture',headers=self.headers(id)).json();data['name']=name
            self.assertEqual(self.client.put('/api/projects/fixture',headers=self.headers(id),json=data).status_code,200)
            self.assertEqual(self.client.post('/api/settings',headers=self.headers(id),json={'default_model':name}).status_code,200)
        for id,name in [(a,'A'),(b,'B')]:
            # v3.3.2: projects live in the shared persistent hub (last write 'B' persists across tabs),
            # while per-tab settings remain isolated per tab.
            self.assertEqual(self.client.get('/api/projects/fixture',headers=self.headers(id)).json()['name'],'B')
            self.assertEqual(self.client.get('/api/settings',headers=self.headers(id)).json()['default_model'],name)
            self.assertEqual(self.client.get('/api/projects/fixture/media/video.mp4?tab_id='+id).content,b'input video')
        self.assertEqual(json.loads((self.projects/'fixture/project.json').read_text())['name'],'B')
    def test_jobs_owned_close_only_owner_and_reject_late_request(self):
        a,b=self.ids;jobs=[]
        for id in (a,b):
            token=tabs.CURRENT.set(tabs.TABS[id])
            try:
                jobs.append(store.create_task('download',{'urls':['https://example.test/video']}))
                main._start_job('global_import','download','test')
            finally:tabs.CURRENT.reset(token)
        r=self.client.get('/api/workspace/jobs',headers=self.headers(a))
        self.assertEqual([j['id'] for j in r.json()],[jobs[0]['id']])
        self.assertEqual(self.client.post('/api/workspace/jobs/'+jobs[1]['id']+'/cancel',headers=self.headers(a)).status_code,404)
        self.assertEqual(self.client.delete('/api/tabs/'+a,headers={'X-Cineweave':'workspace'}).status_code,200)
        self.assertTrue(store.get_task(jobs[0]['id'])['cancel']);self.assertFalse(store.get_task(jobs[1]['id'])['cancel'])
        self.assertFalse(tabs.TABS[b]['jobs']['global_import']['cancel_requested'])
        self.assertEqual(self.client.get('/api/workspace/jobs',headers=self.headers(a)).status_code,410)
    def test_pool_keeps_context_when_active_ui_changes(self):
        a,b=self.ids;release=threading.Event()
        token=tabs.CURRENT.set(tabs.TABS[a])
        with tabs.ContextPool(max_workers=1) as pool:
            future=pool.submit(lambda:(release.wait(3),main._start_job('p','render','A'),tabs.current_id())[-1])
            tabs.CURRENT.reset(token)
            token=tabs.CURRENT.set(tabs.TABS[b]);release.set()
            try:self.assertEqual(future.result(5),a)
            finally:tabs.CURRENT.reset(token)
        self.assertIn('p',tabs.TABS[a]['jobs']);self.assertNotIn('p',tabs.TABS[b]['jobs'])
    def test_lifecycle_requires_local_origin_and_header(self):
        self.assertEqual(self.client.delete('/api/tabs/'+self.ids[0]).status_code,403)
        self.assertEqual(self.client.delete('/api/tabs/'+self.ids[0],headers={'X-Cineweave':'workspace','Origin':'https://evil.test'}).status_code,403)

if __name__=='__main__':unittest.main()

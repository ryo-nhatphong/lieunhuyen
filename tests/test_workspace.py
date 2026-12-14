"""Isolated regression tests. No real downloads, credentials or social posts."""
import base64
import io
import json
from pathlib import Path
import sys
import tempfile
import threading
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import requests
import uvicorn
from PIL import Image
from backend import main, workspace_store as store, workspace_api as api, publishing_service as pub

class WorkspaceTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        maint_dir = Path(__file__).resolve().parents[1] / 'data' / 'maintenance'
        maint_dir.mkdir(parents=True, exist_ok=True)
        cls.temp = tempfile.TemporaryDirectory(prefix='cineweave-tests-', dir=maint_dir)
        cls.root = Path(cls.temp.name)
        cls.patchers = [patch.object(store, 'PROJECTS_DIR', cls.root/'projects'),
                        patch.object(api, 'PROJECTS_DIR', cls.root/'projects'),
                        patch.object(main, 'PROJECTS_DIR', cls.root/'projects'),
                        patch.object(store, 'ROOT', cls.root/'workspace'), patch.object(pub, 'ROOT', cls.root/'publishing')]
        for p in cls.patchers: p.start()
        (cls.root/'projects').mkdir()
        import socket
        cls.sock = socket.socket()
        cls.sock.bind(('127.0.0.1', 0))
        cls.port = cls.sock.getsockname()[1]
        cls.server = uvicorn.Server(uvicorn.Config(main.app, log_level='error', lifespan='off'))
        cls.thread = threading.Thread(target=cls.server.run, kwargs={'sockets':[cls.sock]}, daemon=True)
        cls.thread.start()
        for _ in range(100):
            if cls.server.started: break
            time.sleep(.05)
        assert cls.server.started
        cls.base = f'http://127.0.0.1:{cls.port}'

    @classmethod
    def tearDownClass(cls):
        cls.server.should_exit=True; cls.thread.join(10)
        for p in reversed(cls.patchers): p.stop()
        cls.temp.cleanup()

    def setUp(self):
        self.pid = 'test-' + __import__('uuid').uuid4().hex[:8]
        self.folder = store.PROJECTS_DIR/self.pid
        self.folder.mkdir()
        store.write_json(self.folder/'project.json', {'id':self.pid,'name':'Original','video_file':'source.mp4','exports':[]})
        (self.folder/'source.mp4').write_bytes(b'video-fixture')

    def request(self, method, url, **kwargs):
        return requests.request(method,self.base+url,headers={'X-Cineweave':'workspace'},timeout=10,**kwargs)

    def test_revision_conflict_preserves_translation_project(self):
        before=(self.folder/'project.json').read_bytes()
        e=store.save_editorial(self.pid,{'title':'Edited'},0)
        self.assertEqual(e['revision'],1)
        with self.assertRaises(Exception) as err: store.save_editorial(self.pid,{'title':'Stale'},0)
        self.assertEqual(err.exception.status_code,409)
        self.assertEqual((self.folder/'project.json').read_bytes(),before)

    def test_traversal_rejected(self):
        with self.assertRaises(Exception): store.project_dir('../outside')

    def test_csrf_and_origin_block(self):
        path=self.base+'/api/workspace/download'
        self.assertEqual(requests.post(path,json={'urls':['https://example.com']},timeout=10).status_code,403)
        self.assertEqual(requests.get(self.base+'/api/workspace/connections',headers={'Origin':'https://evil.example'},timeout=10).status_code,403)

    def test_empty_knowledge_does_not_block_workspace_edits(self):
        with patch.object(main.knowledge_tm,'get_stats',return_value={'total_entries':0}):
            r=self.request('PUT',f'/api/workspace/editorial/{self.pid}',json={
                'revision':0,'title':'Không cần tải kho để sửa tiêu đề','description':'','hashtags':''})
            self.assertEqual(r.status_code,200,r.text)
            self.assertEqual(r.json()['revision'],1)

    def test_editor_save_and_approve(self):
        payload={'revision':0,'title':'Tiêu đề','description':'Mô tả','hashtags':'#test','layers':[],'width':1280,'height':720}
        with patch.object(main.knowledge_tm,'get_stats',return_value={'total_entries':1}):
            r=self.request('PUT',f'/api/workspace/editorial/{self.pid}',json=payload)
            self.assertEqual(r.status_code,200,r.text)
            b=io.BytesIO();Image.new('RGB',(1280,720),'navy').save(b,format='JPEG')
            approved=self.request('POST',f'/api/workspace/editorial/{self.pid}/approve',json={'revision':1,'image':'data:image/jpeg;base64,'+base64.b64encode(b.getvalue()).decode()})
            self.assertEqual(approved.status_code,200,approved.text)
            e=approved.json();self.assertEqual(e['approved_revision'],1)
            path=e['thumbnail'];self.assertTrue((self.folder/path).exists())
            r=self.request('PUT',f'/api/workspace/editorial/{self.pid}',json={**payload,'revision':1,'title':'Changed'})
            self.assertIsNone(r.json()['approved_revision'])
            self.assertTrue((self.folder/path).exists(),'Approved snapshot must remain immutable')

    def test_publish_requires_approval(self):
        p=api.PublishInput(project_id=self.pid,revision=0,export_id='source',platform='youtube',title='Test',description='')
        with self.assertRaises(Exception) as err: api.validate_publish(p)
        self.assertEqual(err.exception.status_code,409)

    def test_download_dedup_pending(self):
        with patch.object(api,'enqueue'):
            first=api.download(api.DownloadInput(urls=['https://example.com/pending']))
            with self.assertRaises(Exception) as err:api.download(api.DownloadInput(urls=['https://example.com/pending']))
            self.assertEqual(err.exception.status_code,409)
            store.update_task(first['id'],status='cancelled')

    def test_partial_download_retry_skips_completed(self):
        j=store.create_task('download',{'urls':['https://example.com/done','https://example.com/new'],'quality':'720','fetch_subs':False})
        store.update_task(j['id'],completed_urls=['https://example.com/done'],project_ids=[])
        project=store.read_json(self.folder/'project.json')
        with patch.object(main,'import_media_batch',return_value={'projects':[project]}) as download, patch.object(api,'metadata',return_value={'title':'x'}),patch.object(api,'import_metadata'):
            api.run_download(j['id'],j['payload'])
            self.assertEqual(download.call_count,1)
            self.assertEqual(download.call_args.args[0].urls,['https://example.com/new'])

    def test_recovery_does_not_auto_publish(self):
        j=store.create_task('publish',{'project_id':self.pid})
        store.update_task(j['id'],status='running')
        store.recover_tasks()
        self.assertEqual(store.get_task(j['id'])['status'],'interrupted')

    @unittest.skipUnless(sys.platform == 'win32', 'Windows DPAPI only')
    def test_dpapi_roundtrip(self):
        pub.save_secret('test',{'token':'secret-test-token'})
        self.assertNotIn(b'secret-test-token',(pub.ROOT/'test.bin').read_bytes())
        self.assertEqual(pub.read_secret('test')['token'],'secret-test-token')

    def test_changed_video_cannot_resume(self):
        with self.assertRaisesRegex(ValueError,'Video đã thay đổi'):
            api.run_publish('fake',{'path':str(self.folder/'source.mp4'),'thumbnail':'unused','size':1,'mtime':1})

    def test_public_jobs_do_not_expose_payload(self):
        j=store.create_task('publish',{'path':'private-path','meta':{'title':'private'},'platform':'youtube'})
        out=api.public_job(j)
        self.assertNotIn('payload',out)
        self.assertNotIn('private-path',json.dumps(out))

    def test_youtube_resume_uses_server_offset(self):
        from unittest.mock import Mock
        path=self.folder/'source.mp4';path.write_bytes(b'0123456789ABCDEF')
        session={'url':'https://www.googleapis.com/upload/test-session'}
        probe=Mock(status_code=308,headers={'Range':'bytes=0-7'})
        complete=Mock(status_code=200,ok=True,content=b'json');complete.json.return_value={'id':'yt-test'}
        with patch.object(pub,'read_secret',return_value=session),patch.object(pub,'save_secret'),patch.object(pub,'youtube_token',return_value='fake'),patch.object(pub.requests,'put',side_effect=[probe,complete]) as put:
            result=pub.upload_youtube('test',path,None,{},lambda *a:None,lambda:False)
            self.assertEqual(put.call_args.kwargs['data'],b'89ABCDEF')
            self.assertEqual(put.call_args.kwargs['headers']['Content-Range'],'bytes 8-15/16')
            self.assertEqual(result['video_id'],'yt-test')

    def test_youtube_thumbnail_retry_does_not_reupload_video(self):
        from unittest.mock import Mock
        image=self.folder/'thumb.jpg';image.write_bytes(b'image')
        response=Mock(ok=True,content=b'json');response.json.return_value={}
        with patch.object(pub,'read_secret',return_value={'video_id':'already-uploaded'}),patch.object(pub,'save_secret'),patch.object(pub,'youtube_token',return_value='fake'),patch.object(pub.requests,'post',return_value=response) as post,patch.object(pub.requests,'put') as put:
            result=pub.upload_youtube('test',self.folder/'source.mp4',image,{},lambda *a:None,lambda:False)
            self.assertFalse(put.called)
            self.assertIn('/thumbnails/set',post.call_args.args[0])
            self.assertEqual(result['video_id'],'already-uploaded')

    def test_facebook_uncertain_finish_not_republished(self):
        cfg={'page_id':'123','version':'v27.0','access_token':'fake'}
        session={'finishing':True,'video_id':'456'}
        with patch.object(pub,'read_secret',side_effect=[cfg,session]),patch.object(pub.requests,'post') as post:
            with self.assertRaisesRegex(RuntimeError,'Kiểm tra video ID'):
                pub.upload_facebook('test',self.folder/'source.mp4',None,{},lambda *a:None,lambda:False)
            self.assertFalse(post.called)

    def test_static_pages(self):
        for url in ['/workspace.html?view=download','/workspace.html?view=editor','/workspace.html?view=publish','/workspace.js','/workspace.css','/']:
            self.assertEqual(requests.get(self.base+url,timeout=10).status_code,200,url)

    def test_translation_chunking_and_cache(self):
        from unittest.mock import Mock
        models=Mock();models.json.return_value={'models':[{'name':'qwen2.5:7b','size':4_000_000_000}]}
        response=Mock();response.json.return_value={'response':'Bản dịch mẫu','done_reason':'stop'}
        text=('Example paragraph. '*130)+'\n'+('Next paragraph. '*120)
        with patch.object(api.requests,'get',return_value=models),patch.object(api.requests,'post',return_value=response) as generate:
            first=api.translate(api.TranslateInput(text=text))
            count=generate.call_count
            self.assertGreater(count,1)
            prompts=[call.kwargs['json']['prompt'] for call in generate.call_args_list]
            self.assertEqual(''.join(prompts),text)
            self.assertTrue(all(len(part)<=1800 for part in prompts))
            self.assertTrue(all(call.kwargs['json']['options']['num_gpu']==0 for call in generate.call_args_list))
            second=api.translate(api.TranslateInput(text=text))
            self.assertEqual(generate.call_count,count)
            self.assertTrue(second['cached'])
            self.assertEqual(first['text'],second['text'])

if __name__=='__main__':unittest.main(verbosity=2)

"""Real process/HTTP cancellation; no provider calls or user media."""
import json
import subprocess
import sys
import threading
import time
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import sys
from pathlib import Path
if str(Path(__file__).resolve().parent) not in sys.path:
    sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_tabs import TabTests
from backend import main, cancellation, render_service, tab_context as tabs
from backend.config import FFMPEG_EXE


class CancellationTests(TabTests):
    def test_audio_ffmpeg_is_terminated_before_completion(self):
        stop=threading.Event();processes=[];errors=[];original=subprocess.Popen
        def spawn(*a,**kw):
            p=original(*a,**kw);processes.append(p);return p
        def work():
            try:
                cancellation.run([FFMPEG_EXE,'-v','error','-re','-f','lavfi','-i','sine=frequency=440','-t','60','-f','null','-'],capture_output=True,cancel_check=stop.is_set)
            except cancellation.TaskCancelled:errors.append('cancelled')
        with patch.object(cancellation.subprocess,'Popen',side_effect=spawn):
            worker=threading.Thread(target=work);worker.start()
            deadline=time.time()+4
            while not processes and time.time()<deadline:time.sleep(.02)
            self.assertTrue(processes);time.sleep(.3);started=time.monotonic();stop.set();worker.join(6)
        self.assertFalse(worker.is_alive());self.assertLess(time.monotonic()-started,6)
        self.assertEqual(errors,['cancelled']);self.assertIsNotNone(processes[0].poll())

    def test_silent_progress_process_can_be_cancelled(self):
        a=self.ids[0];token=tabs.CURRENT.set(tabs.TABS[a]);main._start_job('fixture','render','test')
        processes=[];errors=[];original=subprocess.Popen
        def spawn(cmd,**kw):
            if '-progress' in cmd:
                cmd=[sys.executable,'-c','import time;time.sleep(60)']
            p=original(cmd,**kw);processes.append(p);return p
        def work():
            try:render_service._run_ffmpeg_with_progress([FFMPEG_EXE],self.root,60,None,cancel_check=lambda:main._is_job_cancelled('fixture'))
            except cancellation.TaskCancelled:errors.append('cancelled')
        try:
            with patch.object(cancellation.subprocess,'Popen',side_effect=spawn),tabs.ContextPool(max_workers=1) as pool:
                future=pool.submit(work)
                deadline=time.time()+4
                while not processes and time.time()<deadline:time.sleep(.02)
                self.client.post('/api/projects/fixture/cancel-job',headers=self.headers(a)).raise_for_status()
                future.result(6)
        finally:
            main._finish_job('fixture')
            tabs.CURRENT.reset(token)
        self.assertEqual(errors,['cancelled']);self.assertIsNotNone(processes[0].poll())

    def test_tts_http_cancel_kills_running_workers_and_does_not_start_remaining_cues(self):
        a=self.ids[0];folder=self.projects/'fixture'
        project=json.loads((folder/'project.json').read_text())
        project['cues']=[{'id':f'c{i}','index':i+1,'start_ms':i*2000,'end_ms':i*2000+1000,'source_text':str(i),'translated_text':f'Đọc câu số {i}'} for i in range(30)]
        (folder/'project.json').write_text(json.dumps(project),encoding='utf-8')
        original=subprocess.Popen;processes=[];responses=[]
        def spawn(cmd,**kw):
            if 'backend.tts_worker' in cmd:
                # Simulate a provider hanging indefinitely after receiving a request.
                cmd=[sys.executable,'-c','import json,sys,time;v=json.load(sys.stdin);time.sleep(60)']
                p=original(cmd,**kw);processes.append(p);return p
            return original(cmd,**kw)
        with patch.object(cancellation.subprocess,'Popen',side_effect=spawn):
            request=threading.Thread(target=lambda:responses.append(self.client.post('/api/projects/fixture/tts-batch',headers=self.headers(a),json={'auto_speed_fit':False,'skip_existing':False})))
            request.start();deadline=time.time()+5
            while len(processes)<2 and time.time()<deadline:time.sleep(.02)
            self.assertGreaterEqual(len(processes),2)
            started=time.monotonic()
            self.client.post('/api/projects/fixture/cancel-job',headers=self.headers(a)).raise_for_status()
            request.join(8)
        self.assertFalse(request.is_alive());self.assertLess(time.monotonic()-started,8)
        self.assertEqual(responses[0].status_code,200,responses[0].text)
        self.assertTrue(responses[0].json()['cancelled']);self.assertLessEqual(len(processes),6)
        self.assertTrue(all(p.poll() is not None for p in processes))
        self.assertFalse(list((self.root/'workspace'/'tabs'/a/'projects'/'fixture').glob('tts/**/*.mp3')))
        progress=self.client.get('/api/projects/fixture/progress',headers=self.headers(a)).json()
        self.assertFalse(progress['active']);self.assertTrue(progress['cancelled']);self.assertLess(progress['percent'],100)

    def test_render_http_cancel_during_audio_mix_does_not_register_export(self):
        a=self.ids[0];processes=[];responses=[];original=subprocess.Popen
        def spawn(cmd,**kw):
            p=original(cmd,**kw);processes.append(p);return p
        def render(**kw):
            cancellation.run([FFMPEG_EXE,'-v','error','-re','-f','lavfi','-i','sine=frequency=440','-t','60','-f','null','-'],capture_output=True,cancel_check=kw['cancel_check'])
            raise AssertionError('Cancelled export reached completion')
        with patch.object(main,'export_project_video',side_effect=render),patch.object(cancellation.subprocess,'Popen',side_effect=spawn):
            request=threading.Thread(target=lambda:responses.append(self.client.post('/api/projects/fixture/render',headers=self.headers(a),json={})))
            request.start();deadline=time.time()+5
            while not processes and time.time()<deadline:time.sleep(.02)
            self.assertTrue(processes)
            self.client.post('/api/projects/fixture/cancel-job',headers=self.headers(a)).raise_for_status()
            request.join(8)
        self.assertFalse(request.is_alive());self.assertEqual(responses[0].status_code,200,responses[0].text)
        self.assertTrue(responses[0].json()['cancelled']);self.assertNotIn('export',responses[0].json())
        self.assertIsNotNone(processes[0].poll())

if __name__=='__main__':
    import unittest
    unittest.main()

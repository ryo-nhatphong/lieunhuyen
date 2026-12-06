"""Checks for v3.2 film-name memory, grouped downloads and direct concatenation."""
import json
import shutil
import sqlite3
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from backend import main, workspace_api as api, workspace_store as store
from backend.config import FFMPEG_EXE
from backend.gemini_service import GeminiService
from backend.knowledge_tm import KnowledgeTM
from backend.video_merge import merge_videos, presentation_lengths


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.projects = self.root / 'projects'
        self.projects.mkdir()
        self.tm = KnowledgeTM(self.root / 'knowledge.db')
        for module, key, value in [(main, 'PROJECTS_DIR', self.projects),
                                   (api, 'PROJECTS_DIR', self.projects),
                                   (store, 'PROJECTS_DIR', self.projects),
                                   (store, 'ROOT', self.root / 'workspace'),
                                   (main, 'knowledge_tm', self.tm)]:
            mock = patch.object(module, key, value)
            mock.start()
            self.addCleanup(mock.stop)

    def test_learning_and_portable_lock(self):
        pair = ('韩贝塔', 'Hàn Bối Tháp')
        for n in range(3):
            item = (*pair, f'韩贝塔看了第{n}集', 'Hàn Bối Tháp nhìn quanh.')
            self.tm.learn_names('film', [item, item])
        self.assertEqual(self.tm.name_evidence('film')[0]['count'], 3)
        self.assertEqual(self.tm.name_rules('film')[0]['vi'], pair[1])
        self.assertFalse(self.tm.name_rules('another'))
        self.tm.lock_name('film', pair[0], 'Tên đã duyệt')
        self.tm.export_clean_snapshot(self.root / 'snapshot.db')
        other = KnowledgeTM(self.root / 'other.db')
        other.merge_from_sqlite(self.root / 'snapshot.db')
        other.merge_from_sqlite(self.root / 'snapshot.db')
        self.assertEqual(other.name_rules('film'), self.tm.name_rules('film'))
        self.assertEqual(other.name_evidence('film'), self.tm.name_evidence('film'))

    def test_old_pack_recovered_only_with_matching_evidence(self):
        items = [dict(source_text=f'韩贝塔看了第{n}集', translated_text='Hàn Bối Tháp nhìn quanh.') for n in range(4)]
        self.tm.save_batch(items, 'style', 'user')
        self.tm.export_clean_snapshot(self.root / 'old.db')
        with sqlite3.connect(self.root / 'old.db') as db:
            db.execute('DROP TABLE film_names')
            db.execute('DROP TABLE name_evidence')
        other = KnowledgeTM(self.root / 'other.db')
        other.merge_from_sqlite(self.root / 'old.db')
        other.learn_from_archive('film', [dict(zh='韩贝塔', vi='Hàn Bối Tháp')],
                                 [i['source_text'] for i in items[:3]], 'style')
        self.assertEqual(other.name_evidence('film')[0]['count'], 3)
        self.assertEqual(other.historical_names('韩贝塔')[0]['vi'], 'Hàn Bối Tháp')

    def test_wrong_tm_hit_routes_to_selected_provider_and_retries_one_cue(self):
        cue = dict(id='c1', index=1, start_ms=0, end_ms=1500, source_text='韩贝塔走过来了')
        wrong = 'Hàn Beta đi tới.'
        correct = 'Hàn Bối Tháp đi tới.'
        self.tm.save_batch([{**cue,'translated_text':wrong}], 'auto:co_trang', 'user')
        self.tm.lock_name('film', '韩贝塔', 'Hàn Bối Tháp')
        service = GeminiService()
        bible = dict(bucket='auto:co_trang', key_characters=[dict(zh='韩贝塔',vi='Hàn Beta')],
                     pronoun_rules={},source='user')
        for mode, method, unused in [('deepseek','_call_openai_compat','_call_gemini'),
                                     ('gemini','_call_gemini','_call_openai_compat')]:
            self.tm.save_batch([{**cue,'translated_text':wrong}], 'auto:co_trang', 'user')
            responses = [json.dumps([dict(index=1,translated_text=t)]) for t in [wrong,correct]]
            with patch('backend.knowledge_tm.knowledge_tm',self.tm), patch(
                    'backend.auto_context_service.build_auto_story_bible',return_value=bible), patch.object(
                    service,method,side_effect=responses) as cloud, patch.object(service,unused) as other:
                result = service.translate_cues([cue.copy()],[],['test'],mode=mode,deepseek_api_keys=['test'],
                                                name_scope='film')
                self.assertEqual(result['cues'][0]['translated_text'],correct)
                self.assertEqual(cloud.call_count,2)
                other.assert_not_called()

    def test_review_preserves_approved_pronoun_and_invalidates_changed_voice(self):
        cue = dict(id='c',index=1,source_text='韩贝塔来了',translated_text='Hàn Beta đã đến.',tts_file='old.mp3')
        main.save_project('a',dict(id='a',name_scope='film',cues=[cue]))
        self.tm.lock_name('film','韩贝塔','Hàn Bối Tháp')
        self.assertEqual(len(main.review_names('a')['affected']),1)
        data=main.approve_name_review('a',main.NameReviewInput(cue_id='c',previous=cue['translated_text'],text='Anh ấy đã đến.'))
        self.assertNotIn('tts_file',data['cues'][0])
        self.assertEqual(main.review_names('a')['affected'],[])

    def test_stopped_download_retains_only_its_unfinished_data(self):
        urls = ['https://example.test/one','https://example.test/two']
        payload = dict(urls=urls,quality='720',fetch_subs=False,merge_episodes=True)
        job=store.create_task('download',payload)
        def download(raw_url,output_mp4,**kwargs):
            if raw_url==urls[1]:
                output_mp4.with_suffix('.part').write_bytes(b'partial')
                raise InterruptedError('stopped')
            output_mp4.write_bytes(b'complete')
            return dict(title='Clip',platform='Test',source_url=raw_url)
        with patch.object(main.downloader_svc,'download_media',side_effect=download), patch.object(
                main,'get_video_dimensions',return_value={'width':100,'height':100,'duration_ms':1000,'fps':25}), patch.object(
                api,'metadata',return_value={}),patch.object(api,'import_metadata'):
            api.execute(job['id'])
        saved=store.get_task(job['id'])
        self.assertEqual(saved.get('completed_urls'),urls[:1],saved)
        public=api.public_job(saved)
        self.assertEqual(public['partial_bytes'],7)
        self.assertEqual(public['project_ids'],[])
        self.assertEqual(api.projects(),[])
        other=store.create_task('download',payload)
        folder=store.partial_dir(other['id'])
        folder.mkdir(parents=True)
        (folder/'other.part').write_bytes(b'other')
        with patch.object(api,'ACTIVE',{job['id']}),self.assertRaises(HTTPException):
            api.clear_partial(job['id'])
        api.clear_partial(job['id'])
        api.clear_partial(job['id'])
        self.assertEqual((folder/'other.part').read_bytes(),b'other')
        self.assertEqual((self.projects/saved['project_ids'][0]/'source_video.mp4').read_bytes(),b'complete')

    def test_fast_merge_copies_packets_and_handles_quotes(self):
        a=self.root/"a'b.mp4"
        subprocess.run([FFMPEG_EXE,'-y','-f','lavfi','-i','color=s=160x120:r=25:d=1',
                        '-f','lavfi','-i','sine=duration=1','-c:v','libx264','-c:a','aac',str(a)],check=True,capture_output=True)
        b=self.root/'b.mp4'
        shutil.copy(a,b)
        messages=[]
        out=self.root/'result.mp4'
        merge_videos([a,b],out,lambda:False,messages.append)
        self.assertTrue(any('nối nhanh' in s for s in messages))
        self.assertFalse(any('chuẩn hóa' in s for s in messages))
        self.assertTrue(all(abs(t-2)<.1 for t in presentation_lengths(out)))

    def test_new_names_are_linked_to_actual_cues(self):
        names = [dict(zh='韩贝塔',vi='Hàn Bối Tháp'),dict(zh='路人甲',vi='Người khác')]
        cues = [dict(id=str(n), index=n, start_ms=1000*n, end_ms=1000*(n+1),
                     source_text=f'韩贝塔看了第{n}集') for n in range(1,4)]
        response = json.dumps([dict(index=c['index'],translated_text='Hàn Bối Tháp nhìn quanh.',names=names) for c in cues])
        bible = dict(bucket='auto:co_trang',key_characters=[],pronoun_rules={},source='user')
        service = GeminiService()
        with patch('backend.knowledge_tm.knowledge_tm',self.tm),patch(
                'backend.auto_context_service.build_auto_story_bible',return_value=bible),patch.object(
                service,'_call_openai_compat',return_value=response) as cloud:
            service.translate_cues(cues,[],[],mode='deepseek',deepseek_api_keys=['test'],name_scope='film')
        self.assertEqual(cloud.call_count,1)
        self.assertEqual(self.tm.name_rules('film'),[dict(zh='韩贝塔',vi='Hàn Bối Tháp',locked=False)])
        self.assertEqual([e['zh'] for e in self.tm.name_evidence('film')],['韩贝塔'])

    def test_group_retry_can_target_one_episode_and_keep_order(self):
        urls=['https://example.test/a','https://example.test/b','https://example.test/c']
        payload=dict(urls=urls,quality='720',fetch_subs=False,merge_episodes=True)
        job=store.create_task('download',payload)
        jid=job['id']
        store.update_task(jid,status='partial',completed_urls=urls[:1],project_ids=['a'],url_projects={urls[0]:['a']})
        api.episode_order(jid,api.EpisodeOrder(urls=urls[::-1]))
        with patch.object(api,'enqueue'):
            api.retry(jid,episode=urls[2])
        with patch.object(main,'import_media_batch',return_value={'projects':[{'id':'c'}]}) as dl,patch.object(
                api,'metadata',return_value={}),patch.object(api,'import_metadata'),patch.object(api,'run_merge') as merge:
            api.execute(jid)
            self.assertEqual(dl.call_count,1)
            self.assertEqual(dl.call_args.args[0].urls,[urls[2]])
            merge.assert_not_called()
        self.assertEqual(store.get_task(jid)['completed_urls'],[urls[0],urls[2]])
        self.assertEqual([e['url'] for e in api.public_job(store.get_task(jid))['episodes']],urls[::-1])

"""Regression checks for shared Bilibili links, lists and Gemini config fallback."""
import copy
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from backend import media_downloader as media
from backend.bilibili_service import BilibiliService
from backend.gemini_service import GeminiService, QuotaExhaustedError


def response(code=0, rows=None, total=1):
    return Mock(json=lambda: {'code': code, 'data': {'archives': rows or [], 'page': {'total': total}, 'meta': {'name': 'Collection'}}})


def row(n):
    return {'bvid': f'BV{n:010d}', 'title': str(n), 'duration': n}


class BilibiliTests(unittest.TestCase):
    def test_share_and_page(self):
        self.assertEqual(media.normalize_input_url('【标题】 https://www.bilibili.com/zh-Hans/video/BV1JZ7p6CE6K/?p=2&share=1'),
                         'https://www.bilibili.com/video/BV1JZ7p6CE6K?p=2')
        self.assertEqual(media.normalize_input_url('BV1JZ7p6CE6K'), 'https://www.bilibili.com/video/BV1JZ7p6CE6K')
        self.assertEqual(media.normalize_input_url('https://evilbilibili.com/video/BV1JZ7p6CE6K'),
                         'https://evilbilibili.com/video/BV1JZ7p6CE6K')
        self.assertEqual(media.normalize_input_url('标题 https://b23.tv/abc'), 'https://b23.tv/abc')

    def test_parse_variants(self):
        for path, kind in [('lists?sid=12', ''), ('lists/12?type=series', 'series'),
                           ('channel/collectiondetail?sid=12', 'season'), ('channel/seriesdetail?sid=12', 'series')]:
            for prefix in ['', 'zh-Hans/']:
                with self.subTest(path=path, prefix=prefix):
                    self.assertEqual(BilibiliService.parse_space_list_url(f'https://space.bilibili.com/{prefix}123/{path}'),
                                     {'mid': '123', 'sid': '12', 'kind': kind})
        self.assertEqual(BilibiliService.parse_space_list_url('https://www.bilibili.com/list/123?sid=12')['sid'], '12')
        for url in ['https://space.bilibili.com.evil/123/lists?sid=12', 'https://space.bilibili.com/123/lists?sid=no']:
            self.assertIsNone(BilibiliService.parse_space_list_url(url))

    def probe(self, responses, url='https://space.bilibili.com/123/lists?sid=12', limit=200):
        svc = BilibiliService()
        with patch.object(svc, '_load_user_cookie_header', return_value='test=fixture'), patch.object(svc, 'get_buvid_cookie', return_value='buvid3=fixture'), patch('backend.bilibili_service.requests.get', side_effect=responses) as get:
            result = svc.probe_space_list(url, limit)
            return result, get.call_args_list

    def test_pagination_dedup_and_cap(self):
        result, calls = self.probe([response(rows=[row(n) for n in range(30)], total=57),
                                    response(rows=[row(n) for n in range(29, 57)], total=57)])
        self.assertEqual(len(result), 57)
        self.assertEqual(calls[1].kwargs['params']['page_num'], 2)
        self.assertEqual(result[-1]['url'], 'https://www.bilibili.com/video/BV0000000056')
        result, calls = self.probe([response(rows=[row(n) for n in range(30)], total=57)], limit=2)
        self.assertEqual(len(result), 2)
        self.assertEqual(len(calls), 1)

    def test_series_fallback(self):
        for first in [response(code=-404), response()]:
            result, calls = self.probe([first, response(rows=[row(1)])])
            self.assertEqual(len(result), 1)
            self.assertIn('/x/series/archives', calls[1].args[0])

    def test_auth_and_mid_pagination_errors_are_not_hidden(self):
        for replies in [[response(code=-101)], [response(rows=[row(n) for n in range(30)], total=60), response(code=-412)]]:
            with self.assertRaises(RuntimeError):
                self.probe(replies)

    def test_probe_bypasses_ytdlp(self):
        with patch.object(media.bili_svc, 'probe_space_list', return_value=[row(1)]) as probe, patch.object(media, '_ensure_yt_dlp', side_effect=AssertionError('yt-dlp called')):
            result = media.MediaDownloaderService().probe_urls('https://space.bilibili.com/123/lists?sid=12')
            self.assertEqual(result['total'], 1)
            probe.assert_called_once()

    def test_download_passes_part_number(self):
        with patch.object(media.bili_svc, 'download_bilibili_video', return_value={'title': 'part'}) as download:
            media.MediaDownloaderService().download_media('https://www.bilibili.com/zh-Hans/video/BV1JZ7p6CE6K?p=3', Path('unused.mp4'))
            self.assertEqual(download.call_args.kwargs['page'], 3)


class GeminiTests(unittest.TestCase):
    def service(self):
        svc = GeminiService()
        svc._dead_models.update({'gemini-3.5-flash', 'gemini-3-flash-preview'})
        return svc

    def run_responses(self, svc, statuses):
        configs = []
        def post(*args, **kwargs):
            self.assertNotIn('params', kwargs)
            configs.append(copy.deepcopy(kwargs['json']['generationConfig']))
            status = statuses.pop(0)
            return Mock(status_code=status, text='INVALID_ARGUMENT', json=lambda: {'candidates': [{'content': {'parts': [{'text': 'ok'}]}}]})
        with patch('backend.gemini_service.requests.post', side_effect=post), patch('backend.gemini_service.time.sleep'):
            result = svc._call_gemini('test', ['fixture-key'], model='gemini-3.5-flash-lite', json_mode=True)
        return result, configs

    def test_minimal_fallback_and_cache(self):
        svc = self.service()
        result, configs = self.run_responses(svc, [400, 200])
        self.assertEqual(result, 'ok')
        self.assertEqual(configs[1]['thinkingConfig'], {'thinkingLevel': 'minimal'})
        _, cached = self.run_responses(svc, [200])
        self.assertEqual(cached[0]['thinkingConfig'], {'thinkingLevel': 'minimal'})

    def test_omit_fallback_with_transient_retry(self):
        svc = self.service()
        _, configs = self.run_responses(svc, [400, 503, 400, 200])
        self.assertNotIn('thinkingConfig', configs[-1])
        self.assertEqual(configs[-1]['responseMimeType'], 'application/json')
        self.assertEqual(svc._thinking_stage['gemini-3.5-flash-lite'], 2)

    def test_bad_request_does_not_poison_cache(self):
        svc = self.service()
        with self.assertRaises(RuntimeError):
            self.run_responses(svc, [400, 400, 400])
        self.assertEqual(svc._thinking_stage, {})

    def test_quota_still_reported(self):
        with self.assertRaises(QuotaExhaustedError):
            self.run_responses(self.service(), [429])


class ImportIntegrationTests(unittest.TestCase):
    def test_workspace_expands_before_queue(self):
        from backend import workspace_api as api
        from backend.bilibili_service import bili_svc
        urls = [{'url': 'https://www.bilibili.com/video/BV0000000001'}]
        with patch.object(bili_svc, 'probe_space_list', return_value=urls), patch.object(api.store, 'create_task', return_value={'id': 'fixture'}) as create, patch.object(api, 'enqueue'), patch.object(api, 'public_job', side_effect=lambda j: j):
            api.download(api.DownloadInput(urls=['https://space.bilibili.com/123/lists?sid=12'], allow_duplicate=True))
            self.assertEqual(create.call_args.args[1]['urls'], [urls[0]['url']])

    def test_workspace_empty_list_never_queued(self):
        from backend import workspace_api as api
        from backend.bilibili_service import bili_svc
        from fastapi import HTTPException
        with patch.object(bili_svc, 'probe_space_list', return_value=[]), patch.object(api.store, 'create_task') as create:
            with self.assertRaises(HTTPException):
                api.download(api.DownloadInput(urls=['https://space.bilibili.com/123/lists?sid=12']))
            create.assert_not_called()

    def test_legacy_import_surfaces_list_error(self):
        from backend import main
        from fastapi import HTTPException
        with patch.object(main.downloader_svc, 'probe_urls', side_effect=RuntimeError('API code -412')), patch.object(main, '_start_job') as start:
            with self.assertRaises(HTTPException) as raised:
                main.import_media_batch(main.UnifiedMediaImportPayload(urls=['https://space.bilibili.com/123/lists?sid=12']))
            self.assertEqual(raised.exception.status_code, 400)
            start.assert_not_called()


if __name__ == '__main__':
    unittest.main()

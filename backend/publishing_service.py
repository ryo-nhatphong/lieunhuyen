"""Official YouTube resumable uploads and Facebook Page video uploads.
Credentials and resumable session URLs are DPAPI protected, never served as static files.
"""
import base64
import ctypes
from ctypes import wintypes
import hashlib
from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import mimetypes
import os
import secrets
import threading
import time
from urllib.parse import urlencode, urlparse, parse_qs
import requests
from backend.config import DATA_DIR
from backend import tab_context
from contextvars import copy_context

ROOT = DATA_DIR / 'publishing'
LOCK = threading.RLock()
AUTH_STATUS = tab_context.AuthMap()

class Blob(ctypes.Structure):
    _fields_ = [('size', wintypes.DWORD), ('data', ctypes.POINTER(ctypes.c_ubyte))]

def protect(data, decrypt=False):
    if os.name != 'nt':
        raise RuntimeError('Kho token yêu cầu Windows DPAPI.')
    buf = ctypes.create_string_buffer(data)
    src = Blob(len(data), ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte)))
    dst = Blob()
    api = ctypes.windll.crypt32.CryptUnprotectData if decrypt else ctypes.windll.crypt32.CryptProtectData
    if not api(ctypes.byref(src), None, None, None, None, 1, ctypes.byref(dst)):
        raise ctypes.WinError()
    try:
        return ctypes.string_at(dst.data, dst.size)
    finally:
        ctypes.windll.kernel32.LocalFree(dst.data)

def read_secret(name):
    with LOCK:
        p = tab_context.storage_dir(ROOT) / (name + '.bin')
        return json.loads(protect(p.read_bytes(), True)) if p.exists() else {}

def save_secret(name, value):
    with LOCK:
        tab_context.storage_dir(ROOT).mkdir(parents=True, exist_ok=True)
        p = tab_context.storage_dir(ROOT) / (name + '.bin')
        tmp = p.with_suffix('.tmp')
        tmp.write_bytes(protect(json.dumps(value).encode()))
        os.replace(tmp, p)

def checked(response):
    if not response.ok:
        try:
            e = response.json().get('error', {})
            message = e.get('message', str(e)) if isinstance(e, dict) else str(e)
        except Exception:
            message = response.reason
        raise RuntimeError(f'API {response.status_code}: {message[:500]}')
    return response.json() if response.content else {}

def settings_status():
    cfg, token, fb = read_secret('youtube_config'), read_secret('youtube_token'), read_secret('facebook')
    return {'youtube_configured': bool(cfg.get('client_id')), 'youtube_connected': bool(token.get('refresh_token')),
            'facebook_connected': bool(fb.get('access_token')), 'facebook_page': fb.get('page_name', ''),
            'auth': AUTH_STATUS.copy()}

def configure_youtube(document):
    cfg = document.get('installed', {})
    if not cfg.get('client_id') or not cfg.get('client_secret'):
        raise ValueError('Chọn JSON OAuth client loại Desktop app tải từ Google Cloud.')
    previous = read_secret('youtube_config')
    save_secret('youtube_config', {'client_id': cfg['client_id'], 'client_secret': cfg['client_secret']})
    if previous.get('client_id') != cfg['client_id']:
        save_secret('youtube_token', {})

def begin_youtube_auth():
    with LOCK:
        if AUTH_STATUS.get('status') == 'waiting':
            raise ValueError('Đang chờ đăng nhập trong trình duyệt.')
        cfg = read_secret('youtube_config')
        if not cfg:
            raise ValueError('Nhập JSON OAuth Desktop app trước.')
        state, verifier = secrets.token_urlsafe(32), secrets.token_urlsafe(64)
        challenge = base64.urlsafe_b64encode(hashlib.sha256(verifier.encode()).digest()).decode().rstrip('=')
        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):
                pass
            def do_GET(self):
                q = parse_qs(urlparse(self.path).query)
                if not secrets.compare_digest(q.get('state', [''])[0], state):
                    self.send_error(400, 'Invalid OAuth state')
                    return
                try:
                    if 'error' in q:
                        raise ValueError('Đăng nhập bị từ chối.')
                    token = checked(requests.post('https://oauth2.googleapis.com/token', data={
                        **cfg, 'code': q['code'][0], 'code_verifier': verifier,
                        'redirect_uri': redirect, 'grant_type': 'authorization_code'}, timeout=30))
                    token['expires_at'] = time.time() + token.get('expires_in', 3600)
                    save_secret('youtube_token', token)
                    AUTH_STATUS.update(status='connected', error='')
                    message = 'Connected. Close this tab and return to CineWeave.'
                except Exception:
                    AUTH_STATUS.update(status='error', error='Không kết nối được YouTube. Kiểm tra OAuth/test user rồi thử lại.')
                    message = 'Connection failed. Return to CineWeave and try again.'
                self.send_response(200)
                self.send_header('Content-Type', 'text/plain; charset=utf-8')
                self.end_headers()
                self.wfile.write(message.encode())
        server = HTTPServer(('127.0.0.1', 0), Handler)
        redirect = f'http://127.0.0.1:{server.server_port}/'
        server.timeout = 1
        AUTH_STATUS.update(status='waiting', error='')
        def wait():
            deadline = time.time() + 300
            try:
                while AUTH_STATUS['status'] == 'waiting' and time.time() < deadline and not (tab_context.CURRENT.get() or {}).get('closed'):
                    server.handle_request()
                if AUTH_STATUS['status'] == 'waiting':
                    AUTH_STATUS.update(status='error', error='Đăng nhập hết thời gian chờ.')
            finally:
                server.server_close()
        ctx = copy_context()
        threading.Thread(target=lambda: ctx.run(wait), daemon=True).start()
        return 'https://accounts.google.com/o/oauth2/v2/auth?' + urlencode({
            'client_id': cfg['client_id'], 'redirect_uri': redirect, 'response_type': 'code',
            'scope': 'https://www.googleapis.com/auth/youtube.upload', 'state': state,
            'code_challenge': challenge, 'code_challenge_method': 'S256',
            'access_type': 'offline', 'prompt': 'consent'})

def youtube_token():
    with LOCK:
        token = read_secret('youtube_token')
        if not token:
            raise ValueError('Chưa kết nối YouTube.')
        if token.get('expires_at', 0) < time.time() + 120:
            cfg = read_secret('youtube_config')
            fresh = checked(requests.post('https://oauth2.googleapis.com/token', data={
                **cfg, 'refresh_token': token.get('refresh_token'), 'grant_type': 'refresh_token'}, timeout=30))
            token.update(fresh, expires_at=time.time() + fresh.get('expires_in', 3600))
            save_secret('youtube_token', token)
        return token['access_token']

def configure_facebook(page_id, token, version):
    if not page_id.isdigit() or not __import__('re').fullmatch(r'v\d+\.\d+', version):
        raise ValueError('Page ID hoặc phiên bản Graph API không hợp lệ.')
    page = checked(requests.get(f'https://graph.facebook.com/{version}/{page_id}',
                               params={'fields': 'id,name'}, headers={'Authorization': 'Bearer ' + token}, timeout=30))
    save_secret('facebook', {'page_id': page_id, 'access_token': token, 'version': version, 'page_name': page['name']})

def upload_youtube(jid, path, thumbnail, meta, progress, cancelled):
    secret_name = 'session_' + jid
    session = read_secret(secret_name)
    total = path.stat().st_size
    mime = mimetypes.guess_type(path.name)[0] or 'application/octet-stream'
    def headers():
        return {'Authorization': 'Bearer ' + youtube_token()}
    if not session.get('url') and not session.get('video_id'):
        status = {'privacyStatus': meta.get('privacy', 'private'), 'selfDeclaredMadeForKids': meta.get('made_for_kids', False)}
        if meta.get('publish_at'):
            status.update(privacyStatus='private', publishAt=meta['publish_at'])
        response = requests.post('https://www.googleapis.com/upload/youtube/v3/videos',
            params={'uploadType': 'resumable', 'part': 'snippet,status'}, headers={**headers(),
            'X-Upload-Content-Length': str(total), 'X-Upload-Content-Type': mime},
            json={'snippet': {'title': meta['title'], 'description': meta['description'],
                  'tags': meta.get('tags', []), 'categoryId': '22'}, 'status': status}, timeout=45)
        checked(response)
        session = {'url': response.headers['Location']}
        save_secret(secret_name, session)
    if not session.get('video_id'):
        probe = requests.put(session['url'], headers={**headers(), 'Content-Length': '0', 'Content-Range': f'bytes */{total}'}, timeout=45)
        if probe.status_code in (200, 201):
            session['video_id'] = checked(probe)['id']
        elif probe.status_code == 308:
            offset = int(probe.headers.get('Range', 'bytes=0--1').split('-')[-1]) + 1 if probe.headers.get('Range') else 0
            with path.open('rb') as source:
                source.seek(offset)
                while offset < total:
                    if cancelled():
                        raise InterruptedError('Đã tạm dừng upload. Có thể tiếp tục.')
                    chunk = source.read(8 * 1024 * 1024)
                    response = requests.put(session['url'], headers={**headers(), 'Content-Type': mime,
                        'Content-Range': f'bytes {offset}-{offset + len(chunk) - 1}/{total}'}, data=chunk, timeout=180)
                    if response.status_code in (200, 201):
                        session['video_id'] = checked(response)['id']
                        break
                    if response.status_code != 308:
                        checked(response)
                        raise RuntimeError('Phản hồi upload không hợp lệ')
                    new_offset = int(response.headers['Range'].split('-')[-1]) + 1
                    if new_offset <= offset:
                        raise RuntimeError('Upload không tiến triển. Thử tiếp tục sau.')
                    offset = new_offset
                    source.seek(offset)
                    progress(min(95, offset * 95 / total), 'Đang tải lên YouTube')
        else:
            checked(probe)
            raise RuntimeError('Phiên upload không khả dụng; kiểm tra YouTube trước khi tạo lượt mới.')
        if not session.get('video_id'):
            raise RuntimeError('Chưa nhận được ID video; thử tiếp tục để kiểm tra phiên upload.')
        save_secret(secret_name, session)
    if thumbnail and not session.get('thumbnail_done'):
        with thumbnail.open('rb') as image:
            checked(requests.post('https://www.googleapis.com/upload/youtube/v3/thumbnails/set',
                params={'videoId': session['video_id']}, headers={**headers(), 'Content-Type': 'image/jpeg'}, data=image, timeout=60))
        session['thumbnail_done'] = True
        save_secret(secret_name, session)
    return {'video_id': session['video_id'], 'url': 'https://www.youtube.com/watch?v=' + session['video_id']}

def upload_facebook(jid, path, thumbnail, meta, progress, cancelled):
    cfg = read_secret('facebook')
    if not cfg:
        raise ValueError('Chưa kết nối Facebook Page.')
    url = f"https://graph-video.facebook.com/{cfg['version']}/{cfg['page_id']}/videos"
    headers = {'Authorization': 'Bearer ' + cfg['access_token']}
    name = 'session_' + jid
    session = read_secret(name)
    if not session:
        session = checked(requests.post(url, headers=headers,
            data={'upload_phase': 'start', 'file_size': path.stat().st_size}, timeout=45))
        save_secret(name, session)
    if session.get('finishing') and not session.get('done'):
        raise RuntimeError('Lần trước mất kết nối khi đăng. Kiểm tra video ID ' + session['video_id'] + ' trên Page trước khi thao tác tiếp.')
    with path.open('rb') as source:
        while int(session['start_offset']) < int(session['end_offset']):
            if cancelled():
                raise InterruptedError('Đã tạm dừng upload.')
            start, end = int(session['start_offset']), int(session['end_offset'])
            if end - start > 64 * 1024 * 1024:
                raise RuntimeError('Chunk Meta vượt giới hạn bộ nhớ an toàn.')
            source.seek(start)
            result = checked(requests.post(url, headers=headers,
                data={'upload_phase': 'transfer', 'upload_session_id': session['upload_session_id'], 'start_offset': start},
                files={'video_file_chunk': ('chunk.mp4', source.read(end - start), 'application/octet-stream')}, timeout=180))
            if int(result['start_offset']) <= start:
                raise RuntimeError('Upload không tiến triển.')
            session.update(result)
            save_secret(name, session)
            progress(min(95, int(session['start_offset']) * 95 / path.stat().st_size), 'Đang tải lên Facebook Page')
    if not session.get('done'):
        session['finishing'] = True
        save_secret(name, session)
        fields = {'upload_phase': 'finish', 'upload_session_id': session['upload_session_id'],
                  'title': meta['title'], 'description': meta['description'], 'published': 'true'}
        if meta.get('publish_at'):
            from datetime import datetime
            fields.update(published='false', scheduled_publish_time=int(datetime.fromisoformat(meta['publish_at'].replace('Z', '+00:00')).timestamp()))
        if thumbnail:
            with thumbnail.open('rb') as image:
                result = checked(requests.post(url, headers=headers, data=fields, files={'thumb': ('thumbnail.jpg', image, 'image/jpeg')}, timeout=90))
        else:
            result = checked(requests.post(url, headers=headers, data=fields, timeout=90))
        if not result.get('success'):
            raise RuntimeError('Facebook chưa xác nhận hoàn tất. Kiểm tra Page trước khi thử lại.')
        session['done'] = True
        save_secret(name, session)
    return {'video_id': session['video_id'], 'url': 'https://www.facebook.com/' + session['video_id']}

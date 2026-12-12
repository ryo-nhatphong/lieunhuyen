"""Independent editorial records and durable tasks; never rewrite translation projects."""
from contextvars import ContextVar
import copy
import json
import os
import re
import threading
import time
import uuid
from pathlib import Path
from fastapi import HTTPException
from backend.config import DATA_DIR, PROJECTS_DIR, WORKSPACE_DIR
from backend import tab_context
PROJECTS_DIR = tab_context.ProjectRoots(PROJECTS_DIR)

ROOT = WORKSPACE_DIR
LOCK = threading.RLock()

DOWNLOAD_CONTEXT = ContextVar('download_context', default=None)


def partial_dir(jid):
    if not re.fullmatch(r'[a-f0-9]{32}', jid):
        raise HTTPException(400, 'Mã tác vụ không hợp lệ')
    return ROOT / 'partials' / jid


def partial_size(jid):
    folder = partial_dir(jid)
    return sum(p.stat().st_size for p in folder.rglob('*') if p.is_file() and not p.is_symlink())


def project_dir(pid):
    if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', pid):
        raise HTTPException(400, 'Mã dự án không hợp lệ')
    p = PROJECTS_DIR / pid
    if not (p / 'project.json').is_file():
        raise HTTPException(404, 'Không tìm thấy dự án')
    return p

def read_json(p, default=None):
    return json.loads(p.read_text(encoding='utf-8')) if p.exists() else copy.deepcopy(default)

def write_json(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix('.' + uuid.uuid4().hex + '.tmp')
    try:
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding='utf-8')
        for attempt in range(4):
            try:
                os.replace(tmp, p)
                break
            except PermissionError:
                if attempt == 3:
                    raise
                time.sleep(0.03)
    finally:
        tmp.unlink(missing_ok=True)

def editorial(pid):
    p = project_dir(pid)
    project = read_json(p / 'project.json')
    return read_json(p / 'editorial.json', {
        'project_id': pid, 'revision': 0, 'approved_revision': None,
        'source': {'title': project.get('name', ''), 'description': '', 'tags': []},
        'title': project.get('name', ''), 'description': '', 'hashtags': '',
        'layers': [], 'width': 1280, 'height': 720, 'original_image': '', 'thumbnail': '',
    })

def save_editorial(pid, values, revision):
    tab_context.check_open()
    with LOCK:
        old = editorial(pid)
        if old['revision'] != revision:
            raise HTTPException(409, 'Nội dung đã đổi ở cửa sổ khác. Tải lại trước khi lưu.')
        old.update(values)
        old.update(revision=revision + 1, approved_revision=None, updated_at=time.time())
        write_json(project_dir(pid) / 'editorial.json', old)
        return old

def task_list():
    with LOCK:
        folder = ROOT / 'jobs'
        return sorted([read_json(p) for p in folder.glob('*.json')], key=lambda j: j['created_at'], reverse=True)[:200]

def legacy_grouped_episodes():
    # v3.1 episode records did not have an episode_of field.
    hidden = set()
    for job in task_list():
        if job.get('tab_id') != tab_context.current_id() or not job['payload'].get('merge_episodes'):
            continue
        hidden.update(job.get('source_project_ids', []))
        for ids in job.get('url_projects', {}).values():
            hidden.update(ids)
    return hidden


def get_task(jid):
    if not re.fullmatch(r'[a-f0-9]{32}', jid):
        raise HTTPException(404, 'Không tìm thấy tác vụ')
    with LOCK:
        j = read_json(ROOT / 'jobs' / (jid + '.json'))
    if j is None:
        raise HTTPException(404, 'Không tìm thấy tác vụ')
    return j

def update_task(jid, **values):
    with LOCK:
        j = get_task(jid)
        j.update(values, updated_at=time.time())
        write_json(ROOT / 'jobs' / (jid + '.json'), j)
        return j

def create_task(kind, payload):
    with LOCK:
        tab_context.check_open()
        jid = uuid.uuid4().hex
        j = dict(id=jid, tab_id=tab_context.current_id(), kind=kind, status='queued', percent=0, payload=payload,
                 created_at=time.time(), updated_at=time.time(), error='', cancel=False)
        write_json(ROOT / 'jobs' / (jid + '.json'), j)
        return j

def recover_tasks():
    for j in task_list():
        if j['status'] in ('running', 'queued'):
            update_task(j['id'], status='interrupted', error='Ứng dụng đã dừng. Chọn tiếp tục; kiểm tra bài đăng nếu lần trước đang hoàn tất.')

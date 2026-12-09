"""Workspace-owned runtime state; no active-tab global on the server."""
import copy
import re
import shutil
import threading
from collections.abc import MutableMapping
from concurrent.futures import ThreadPoolExecutor
from contextvars import ContextVar, copy_context
from pathlib import Path

from fastapi import HTTPException
from backend.config import DATA_DIR

CURRENT = ContextVar('workspace_tab', default=None)
TABS = {}
LOCK = threading.RLock()


def register(tab_id):
    if not re.fullmatch(r'[a-f0-9-]{36}', tab_id):
        raise HTTPException(400, 'tabId không hợp lệ')
    with LOCK:
        if tab_id in TABS:
            if TABS[tab_id]['closed']: raise HTTPException(410, 'Tab đã đóng')
            return TABS[tab_id]
        TABS[tab_id] = dict(tab_id=tab_id, closed=False, jobs={}, settings=None,
                            requests=0, workers=0, lock=threading.RLock())
    return TABS[tab_id]


def current_id():
    tab = CURRENT.get()
    return tab['tab_id'] if tab else None


def check_open():
    tab = CURRENT.get()
    if tab and tab['closed']:
        raise HTTPException(410, 'Workspace đã đóng')


def release(tab):
    with LOCK:
        if tab['closed'] and not tab['requests'] and not tab['workers']:
            tab['jobs'].clear()
            tab['settings'] = None
            # Keep a small tombstone so late requests cannot resurrect a closed tab.


class ContextPool(ThreadPoolExecutor):
    def submit(self, fn, /, *args, **kwargs):
        ctx, tab = copy_context(), CURRENT.get()
        if tab:
            with LOCK:
                check_open()
                tab['workers'] += 1
        def run():
            try:
                return ctx.run(fn, *args, **kwargs)
            finally:
                if tab:
                    with LOCK:
                        tab['workers'] -= 1
                        release(tab)
        try:
            future = super().submit(run)
        except BaseException:
            if tab:
                with LOCK:
                    tab['workers'] -= 1
                    release(tab)
            raise
        def cancelled(future):
            if tab and future.cancelled():
                with LOCK:
                    tab['workers'] -= 1
                    release(tab)
        future.add_done_callback(cancelled)
        return future


class JobMap(MutableMapping):
    def __init__(self):
        self.legacy = {}
    def mapping(self):
        tab = CURRENT.get()
        return tab['jobs'] if tab else self.legacy
    def __getitem__(self, key): return self.mapping()[key]
    def __setitem__(self, key, value):
        check_open()
        value['tab_id'] = current_id()
        self.mapping()[key] = value
    def __delitem__(self, key): del self.mapping()[key]
    def __iter__(self): return iter(self.mapping())
    def __len__(self): return len(self.mapping())


class ProjectRoots:
    """Lazy private working copies; only immutable input video uses a hard link."""
    def __init__(self, base): self.base = Path(base)
    def root(self):
        tab = CURRENT.get()
        return DATA_DIR / 'workspace' / 'tabs' / tab['tab_id'] / 'projects' if tab else self.base
    def __truediv__(self, pid):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', str(pid)):
            raise HTTPException(400, 'Mã dự án không hợp lệ')
        tab = CURRENT.get()
        if not tab: return self.base / pid
        check_open()
        target, source = self.root() / pid, self.base / pid
        with tab['lock']:
            if not target.exists() and source.is_dir():
                import json, os
                info = source / 'project.json'
                video = json.loads(info.read_text(encoding='utf-8')).get('video_file') if info.exists() else None
                immutable = (source / video).resolve() if video else None
                def duplicate(src, dst):
                    if immutable and Path(src).resolve() == immutable:
                        try:
                            os.link(src, dst)
                            return dst
                        except OSError:
                            pass
                    return shutil.copy2(src, dst)
                target.parent.mkdir(parents=True, exist_ok=True)
                try:
                    shutil.copytree(source, target, copy_function=duplicate)
                    # Export records must never point at another workspace's output.
                    record = target / 'project.json'
                    if record.exists():
                        value = json.loads(record.read_text(encoding='utf-8'))
                        value['exports'] = []
                        record.write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
                except Exception:
                    shutil.rmtree(target, ignore_errors=True)
                    raise
        return target
    def iterdir(self):
        entries = {p.name: p for p in self.base.iterdir()} if self.base.exists() else {}
        root = self.root()
        if root != self.base and root.exists(): entries.update({p.name: p for p in root.iterdir()})
        return iter(entries.values())
    def glob(self, pattern):
        if pattern != '*/project.json': raise ValueError(pattern)
        return (p / 'project.json' for p in self.iterdir() if (p / 'project.json').is_file())


def settings(defaults):
    tab = CURRENT.get()
    if not tab: return defaults
    with tab['lock']:
        if tab['settings'] is None: tab['settings'] = copy.deepcopy(defaults)
        return copy.deepcopy(tab['settings'])


def save_settings(value):
    check_open()
    tab = CURRENT.get()
    if tab:
        with tab['lock']: tab['settings'] = copy.deepcopy(value)
        return True
    return False


def storage_dir(base):
    """Copy account/cookie configuration on first use; writes stay in this tab."""
    base = Path(base)
    tab = CURRENT.get()
    if not tab: return base
    check_open()
    target = DATA_DIR / 'workspace' / 'tabs' / tab['tab_id'] / base.name
    with tab['lock']:
        if not target.exists():
            if base.exists(): shutil.copytree(base, target)
            else: target.mkdir(parents=True, exist_ok=True)
    return target


class AuthMap(MutableMapping):
    def __init__(self): self.legacy = {'status': 'idle'}
    def mapping(self):
        tab = CURRENT.get()
        return tab.setdefault('auth', {'status': 'idle'}) if tab else self.legacy
    def __getitem__(self, key): return self.mapping()[key]
    def __setitem__(self, key, value): self.mapping()[key] = value
    def __delitem__(self, key): del self.mapping()[key]
    def __iter__(self): return iter(self.mapping())
    def __len__(self): return len(self.mapping())
    def copy(self): return self.mapping().copy()


def all_active_jobs():
    """Return active project jobs across all open tabs (for global GPU/VRAM contention checks)."""
    out = []
    with LOCK:
        for tab in TABS.values():
            if not tab.get('closed'):
                for j in tab.get('jobs', {}).values():
                    if j.get('active'):
                        out.append(j)
    return out


def install(app):
    from fastapi import Request
    from fastapi.responses import JSONResponse

    @app.middleware('http')
    async def bind_workspace(request: Request, call_next):
        tab_id = request.headers.get('x-workspace-tab') or request.query_params.get('tab_id')
        if not tab_id or not request.url.path.startswith('/api/'):
            return await call_next(request)
        with LOCK:
            tab = TABS.get(tab_id)
            if not tab or tab['closed']:
                return JSONResponse(status_code=410, content={'detail': 'Workspace đã đóng hoặc không tồn tại'})
            tab['requests'] += 1
        token = CURRENT.set(tab)
        try:
            return await call_next(request)
        finally:
            CURRENT.reset(token)
            with LOCK:
                tab['requests'] -= 1
                release(tab)

    @app.post('/api/tabs/{tab_id}')
    def create_workspace(tab_id: str):
        register(tab_id)
        return {'tab_id': tab_id}

    @app.delete('/api/tabs/{tab_id}')
    def close_workspace(tab_id: str):
        from backend import workspace_store as store
        with LOCK:
            tab = TABS.get(tab_id)
            if not tab: return {'closed': True}
            tab['closed'] = True
            for job in tab['jobs'].values(): job['cancel_requested'] = True
            release(tab)
        with store.LOCK:
            for path in (store.ROOT / 'jobs').glob('*.json'):
                job = store.read_json(path)
                if job.get('tab_id') == tab_id and job['status'] in ('queued', 'running'):
                    store.update_task(job['id'], cancel=True,
                        **({'status': 'cancelled'} if job['status'] == 'queued' else {}))
        tab_disk = DATA_DIR / 'workspace' / 'tabs' / tab_id
        if tab_disk.exists():
            shutil.rmtree(tab_disk, ignore_errors=True)
        return {'closed': True}

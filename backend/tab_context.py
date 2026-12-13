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
    """
    Persistent Shared Project Hub (CapCut Desktop / Adobe Premiere Pro model):
    - All projects live durably in a single canonical directory (`data/projects/<pid>/`).
    - Tabs remain isolated for runtime jobs/cancellation/settings, while closing a tab or
      restarting the app NEVER hides or loses any downloaded, merged, or edited project.
    - Lists projects sorted by most recently updated (`project.json` mtime descending).
    """
    def __init__(self, base):
        self.base = Path(base)
        self.base.mkdir(parents=True, exist_ok=True)

    def root(self):
        return self.base

    def __truediv__(self, pid):
        if not re.fullmatch(r'[A-Za-z0-9_-]{1,100}', str(pid)):
            raise HTTPException(400, 'Mã dự án không hợp lệ')
        return self.base / pid

    def iterdir(self):
        if not self.base.exists():
            return iter(())
        dirs = [p for p in self.base.iterdir() if p.is_dir()]
        def _sort_key(p: Path) -> float:
            pj = p / 'project.json'
            try:
                return pj.stat().st_mtime if pj.is_file() else p.stat().st_mtime
            except OSError:
                return 0.0
        dirs.sort(key=_sort_key, reverse=True)
        return iter(dirs)

    def glob(self, pattern):
        if pattern != '*/project.json':
            raise ValueError(pattern)
        return (p / 'project.json' for p in self.iterdir() if (p / 'project.json').is_file())


def migrate_legacy_tab_projects() -> dict:
    """
    One-time startup rescue: move any projects previously trapped inside
    `data/workspace/tabs/<tab_id>/projects/<pid>/` into the canonical `data/projects/` hub
    so previously downloaded/merged projects immediately reappear and never get lost again.
    """
    tabs_root = DATA_DIR / 'workspace' / 'tabs'
    canonical = DATA_DIR / 'projects'
    canonical.mkdir(parents=True, exist_ok=True)
    migrated = 0
    if not tabs_root.is_dir():
        return {'migrated': 0}
    for tab_dir in tabs_root.iterdir():
        proj_root = tab_dir / 'projects'
        if not proj_root.is_dir():
            continue
        for pdir in list(proj_root.iterdir()):
            pj = pdir / 'project.json'
            if not pdir.is_dir() or not pj.is_file():
                continue
            dst = canonical / pdir.name
            try:
                if not dst.exists():
                    shutil.move(str(pdir), str(dst))
                    migrated += 1
                elif pdir.name != 'demo-cdrama-01':
                    dst_pj = dst / 'project.json'
                    src_mtime = pj.stat().st_mtime
                    dst_mtime = dst_pj.stat().st_mtime if dst_pj.is_file() else 0.0
                    if src_mtime > dst_mtime + 1.0:
                        shutil.rmtree(dst, ignore_errors=True)
                        shutil.move(str(pdir), str(dst))
                        migrated += 1
            except Exception:
                pass
    return {'migrated': migrated}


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

    session_file = DATA_DIR / 'workspace' / 'tabs_session.json'

    def _discover_disk_tabs():
        tabs_dir = DATA_DIR / 'workspace' / 'tabs'
        if not tabs_dir.is_dir():
            return []
        found = []
        for entry in tabs_dir.iterdir():
            if not entry.is_dir() or not re.fullmatch(r'[a-f0-9-]{36}', entry.name):
                continue
            proj_dir = entry / 'projects'
            if not proj_dir.is_dir():
                continue
            user_projs = [p for p in proj_dir.iterdir() if p.is_dir() and p.name != 'demo-cdrama-01' and (p / 'project.json').is_file()]
            if not user_projs:
                continue
            user_projs.sort(key=lambda p: (p / 'project.json').stat().st_mtime, reverse=True)
            latest = user_projs[0]
            try:
                import json
                meta = json.loads((latest / 'project.json').read_text(encoding='utf-8'))
                title = str(meta.get('name') or latest.name)[:48]
            except Exception:
                title = latest.name
            found.append((
                (latest / 'project.json').stat().st_mtime,
                {'tabId': entry.name, 'title': title, 'project': latest.name, 'mode': 'translate'},
            ))
        found.sort(key=lambda x: x[0], reverse=True)
        return [item for _, item in found[:8]]

    @app.get('/api/tabs/session')
    def get_tabs_session():
        import json
        with LOCK:
            if session_file.is_file():
                try:
                    data = json.loads(session_file.read_text(encoding='utf-8'))
                    tabs = [
                        t for t in (data.get('tabs') or [])
                        if isinstance(t, dict) and re.fullmatch(r'[a-f0-9-]{36}', str(t.get('tabId') or ''))
                    ]
                    if tabs:
                        return {'activeTabId': data.get('activeTabId'), 'tabs': tabs}
                except Exception:
                    pass
            discovered = _discover_disk_tabs()
            if discovered:
                return {'activeTabId': discovered[0]['tabId'], 'tabs': discovered}
            return {'activeTabId': None, 'tabs': []}

    @app.put('/api/tabs/session')
    async def save_tabs_session(request: Request):
        import json
        try:
            body = await request.json()
        except Exception:
            raise HTTPException(400, 'Dữ liệu phiên tab không hợp lệ')
        raw_tabs = body.get('tabs') if isinstance(body, dict) else None
        if not isinstance(raw_tabs, list):
            raise HTTPException(400, 'Thiếu danh sách tab')
        clean_tabs = []
        for t in raw_tabs[:24]:
            if not isinstance(t, dict):
                continue
            tid = str(t.get('tabId') or '')
            if not re.fullmatch(r'[a-f0-9-]{36}', tid):
                continue
            mode = str(t.get('mode') or 'download')
            if mode not in ('download', 'translate', 'editor', 'publish'):
                mode = 'download'
            clean_tabs.append({
                'tabId': tid,
                'title': str(t.get('title') or 'Tab')[:64],
                'project': str(t.get('project') or '')[:100],
                'mode': mode,
            })
        active_id = str(body.get('activeTabId') or '')
        if not any(t['tabId'] == active_id for t in clean_tabs):
            active_id = clean_tabs[0]['tabId'] if clean_tabs else None
        payload = {'activeTabId': active_id, 'tabs': clean_tabs}
        with LOCK:
            session_file.parent.mkdir(parents=True, exist_ok=True)
            tmp = session_file.with_suffix('.tmp')
            tmp.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding='utf-8')
            tmp.replace(session_file)
        return payload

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

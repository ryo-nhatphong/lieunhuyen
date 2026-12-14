import hashlib
import os
import sqlite3
import time
import uuid
import re
import shutil
import subprocess
import tempfile
import zipfile
from contextlib import closing
from pathlib import Path
from typing import Any, Dict, Optional, Tuple

import requests
from backend.config import BASE_DIR
from backend.knowledge_tm import knowledge_tm

KNOWLEDGE_TAG = "knowledge-latest"
ASSET_FILENAME = "knowledge_pack.zip"
DEFAULT_REPO = "ryo-nhatphong/lieunhuyen"


def _detect_repo_and_token() -> Tuple[str, Optional[str]]:
    repo = DEFAULT_REPO
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN") or None
    try:
        res = subprocess.run(
            ["git", "-C", str(BASE_DIR), "remote", "get-url", "origin"],
            capture_output=True,
            text=True,
            timeout=5,
        )
        url = (res.stdout or "").strip()
        if url:
            m = re.search(r"github\.com[:/]([^/]+/[^/.]+?)(?:\.git)?$", url)
            if m:
                repo = m.group(1)
        # Token is never read from the remote URL (RELEASE_RULES 12.4):
        # env GITHUB_TOKEN/GH_TOKEN first, then Git Credential Manager below.
    except Exception:
        pass
    if not token:
        try:
            cred = subprocess.run(
                ["git", "credential", "fill"],
                input="protocol=https\nhost=github.com\n\n",
                capture_output=True,
                text=True,
                timeout=10,
            )
            if cred.returncode == 0:
                for line in (cred.stdout or "").splitlines():
                    if line.startswith("password="):
                        pw = line.split("=", 1)[1].strip()
                        if pw:
                            token = pw
                            break
        except Exception:
            pass
    return repo, token


class KnowledgeSyncService:
    """
    Implements Rule 13 (MASTER_SYSTEM_RULES.md):
    Syncs the local SQLite Translation Memory (`translation_memory.db`)
    as verified versioned assets on GitHub Releases tag `knowledge-latest`.
    """

    @staticmethod
    def _gh_headers(token: Optional[str]) -> Dict[str, str]:
        h = {
            "Accept": "application/vnd.github+json",
            "User-Agent": "CineWeave-Studio-KnowledgeSync",
        }
        if token:
            h["Authorization"] = f"Bearer {token}"
        return h

    _versioned_pack = re.compile(r"knowledge_pack-(\d{20})-[a-f0-9]{32}\.zip")

    @classmethod
    def _latest_asset(cls, release):
        assets = [a for a in release.get("assets") or [] if a.get("state", "uploaded") == "uploaded"]
        versioned = [a for a in assets if cls._versioned_pack.fullmatch(a.get("name") or "")]
        return max(versioned, key=lambda a: a["name"]) if versioned else next(
            (a for a in assets if a.get("name") == ASSET_FILENAME), None
        )

    @staticmethod
    def _download(repo, asset, headers, path, expected_digest=None, expected_size=None):
        asset_id = int(asset["id"])
        dl_headers = {**headers, "Accept": "application/octet-stream"}
        sha = hashlib.sha256()
        size = 0
        with requests.get(f"https://api.github.com/repos/{repo}/releases/assets/{asset_id}",
                          headers=dl_headers, stream=True, timeout=120) as response:
            response.raise_for_status()
            with path.open("wb") as f:
                for chunk in response.iter_content(chunk_size=131072):
                    if chunk:
                        sha.update(chunk)
                        size += len(chunk)
                        f.write(chunk)
        if expected_size is None:
            expected_size = asset.get("size")
        if expected_digest is None:
            expected_digest = asset.get("digest")
        if (expected_size is not None and size != expected_size) or (
            expected_digest and f"sha256:{sha.hexdigest()}" != expected_digest
        ):
            raise RuntimeError("Gói Kho Tri Thức không khớp dung lượng hoặc SHA-256.")

    @staticmethod
    def _check_db(path):
        with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            if db.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
                raise RuntimeError("Bản sao Kho Tri Thức không vượt qua kiểm tra SQLite.")
            db.execute("SELECT 1 FROM tm_entries LIMIT 1").fetchone()

    @staticmethod
    def _sha256(path):
        sha = hashlib.sha256()
        with path.open("rb") as f:
            for chunk in iter(lambda: f.read(131072), b""):
                sha.update(chunk)
        return sha.hexdigest()

    def _backup_local(self):
        folder = Path(knowledge_tm.db_path).parent / "snapshots"
        folder.mkdir(parents=True, exist_ok=True)
        name = f"knowledge-before-merge-{time.strftime('%Y%m%d-%H%M%S')}-{uuid.uuid4().hex}.db"
        dest = folder / name
        pending = folder / (name + ".pending")
        pending_sum = folder / (name + ".sha256.pending")
        try:
            knowledge_tm.export_clean_snapshot(pending)
            self._check_db(pending)
            with pending_sum.open("w", encoding="ascii") as f:
                f.write(f"{self._sha256(pending)}  {name}\n")
            os.replace(pending, dest)
            os.replace(pending_sum, folder / (name + ".sha256"))
            return dest
        finally:
            pending.unlink(missing_ok=True)
            pending_sum.unlink(missing_ok=True)

    def _merge_release(self, repo, release, headers):
        asset = self._latest_asset(release)
        if not asset:
            return {"ok": True, "status": "no_asset", "message": "Chưa có gói Kho Tri Thức.",
                    **knowledge_tm.get_stats()}
        with tempfile.TemporaryDirectory(prefix="cw_tm_pull_") as d:
            zip_path = Path(d) / ASSET_FILENAME
            self._download(repo, asset, headers, zip_path)
            with zipfile.ZipFile(zip_path) as zf:
                members = [m for m in zf.infolist() if not m.is_dir() and "/" not in m.filename
                           and "\\" not in m.filename and m.filename.lower().endswith(".db")]
                if len(members) != 1:
                    raise RuntimeError("Gói Kho Tri Thức phải chứa đúng một tệp SQLite ở thư mục gốc.")
                db_path = Path(d) / "incoming.db"
                with zf.open(members[0]) as source, db_path.open("wb") as dest:
                    shutil.copyfileobj(source, dest)
            self._check_db(db_path)
            backup = self._backup_local()
            merged = knowledge_tm.merge_from_sqlite(db_path)
            return {"ok": True, "status": "merged", "backup_name": backup.name,
                    "downloaded_mb": round(zip_path.stat().st_size / (1024 * 1024), 2),
                    **merged, **knowledge_tm.get_stats()}

    def pull_and_merge(self, token: Optional[str] = None) -> Dict[str, Any]:
        repo, detected_token = _detect_repo_and_token()
        headers = self._gh_headers(token or detected_token)
        url = f"https://api.github.com/repos/{repo}/releases/tags/{KNOWLEDGE_TAG}"
        response = requests.get(url, headers=headers, timeout=20)
        if response.status_code == 404:
            return {"ok": True, "status": "empty_remote", "message": "Chưa có Kho Tri Thức trên GitHub.",
                    **knowledge_tm.get_stats()}
        response.raise_for_status()
        return self._merge_release(repo, response.json(), headers)

    def sync_push(self, token: Optional[str] = None) -> Dict[str, Any]:
        """Merge first; verify staged upload byte-for-byte before naming it as a usable version."""
        repo, detected_token = _detect_repo_and_token()
        tok = (token or detected_token or "").strip()
        if not tok:
            raise RuntimeError("Thiếu GitHub Token có quyền ghi Releases.")
        headers = self._gh_headers(tok)
        base = f"https://api.github.com/repos/{repo}"
        info = requests.get(base, headers=headers, timeout=20)
        info.raise_for_status()
        if info.json().get("private") is not True:
            raise RuntimeError("Chỉ được đẩy kho cá nhân lên repo riêng tư. Chọn repo riêng tư rồi thử lại.")

        release_url = f"{base}/releases/tags/{KNOWLEDGE_TAG}"
        rel = requests.get(release_url, headers=headers, timeout=20)
        if rel.status_code == 404:
            rel = requests.post(f"{base}/releases", headers=headers,
                                json={"tag_name": KNOWLEDGE_TAG, "name": "CineWeave Knowledge Pack"}, timeout=20)
        rel.raise_for_status()
        release = rel.json()
        previous = self._latest_asset(release)
        merged = self._merge_release(repo, release, headers)
        with tempfile.TemporaryDirectory(prefix="cw_tm_push_") as d:
            tmp_dir = Path(d)
            snap_db = knowledge_tm.export_clean_snapshot(tmp_dir / "translation_memory.db")
            self._check_db(snap_db)
            zip_path = tmp_dir / ASSET_FILENAME
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.write(snap_db, arcname="translation_memory.db")
            size = zip_path.stat().st_size
            digest = "sha256:" + self._sha256(zip_path)
            uid = uuid.uuid4().hex
            stage = f"knowledge_pending-{uid}.zip"
            upload_url = f"https://uploads.github.com/repos/{repo}/releases/{int(release['id'])}/assets"
            with zip_path.open("rb") as f:
                uploaded = requests.post(upload_url, params={"name": stage},
                                         headers={**headers, "Content-Type": "application/zip"},
                                         data=f, timeout=300)
            uploaded.raise_for_status()
            asset = uploaded.json()
            self._download(repo, asset, headers, tmp_dir / "verified.zip", digest, size)

            # Recheck the base version before promoting so changed remote data is not knowingly missed.
            rel = requests.get(release_url, headers=headers, timeout=20)
            rel.raise_for_status()
            current = self._latest_asset(rel.json())
            if (current or {}).get("id") != (previous or {}).get("id"):
                raise RuntimeError("Kho trên GitHub đã đổi khi đang đẩy. Hãy đồng bộ lại.")
            m = self._versioned_pack.fullmatch((current or {}).get("name") or "")
            version = max(time.time_ns(), int(m[1]) + 1 if m else 0)
            name = f"knowledge_pack-{version:020d}-{uid}.zip"
            promoted = requests.patch(f"{base}/releases/assets/{int(asset['id'])}", headers=headers,
                                      json={"name": name}, timeout=20)
            promoted.raise_for_status()
            result = promoted.json()
            if result.get("name") != name:
                raise RuntimeError("Không xác nhận được tên gói mới trên GitHub.")
            return {"ok": True, "repo": repo, "tag": KNOWLEDGE_TAG, "asset": name,
                    "asset_size_mb": round(size / (1024 * 1024), 2),
                    "backup_name": merged.get("backup_name"),
                    "download_url": result.get("browser_download_url"), **knowledge_tm.get_stats()}


knowledge_sync = KnowledgeSyncService()


def _cli_main() -> int:
    import sys

    cmd = (sys.argv[1] if len(sys.argv) > 1 else "check").strip().lower()
    stats = knowledge_tm.get_stats()
    entries = int(stats.get("total_entries") or 0)
    db_path = stats.get("db_path") or ""

    if cmd == "check":
        if entries > 0:
            print(f"[OK] Kho Tri Thuc san sang: {entries} cau ({stats.get('size_mb', 0)} MB) tai {db_path}")
            return 0
        print("[LOI NGHIEM TRONG] KHONG CO KHO TRI THUC (translation_memory.db trong 0 cau)!")
        print("Yeu cau tai gap knowledge_pack.zip tu GitHub Releases (knowledge-latest) truoc khi chay!")
        return 2

    if cmd == "pull":
        print("[CineWeave] Dang tai gap Kho Tri Thuc (knowledge_pack.zip) tu GitHub Releases...")
        try:
            res = knowledge_sync.pull_and_merge()
            new_entries = int(res.get("total_entries") or 0)
            if new_entries > 0:
                print(f"[OK] Da tai xong Kho Tri Thuc: {new_entries} cau ({res.get('size_mb', 0)} MB).")
                return 0
            print(f"[LOI] Khong tai duoc du lieu Kho Tri Thuc: {res.get('message', 'Kho tren mang dang trong')}")
            return 1
        except Exception as exc:
            print(f"[LOI] Khong the tai Kho Tri Thuc tu GitHub Releases: {exc}")
            return 1

    if cmd == "ensure":
        if entries > 0:
            print(f"[OK] Kho Tri Thuc da co san: {entries} cau ({stats.get('size_mb', 0)} MB).")
            return 0
        print("[CANH BAO] Chua co Kho Tri Thuc (translation_memory.db trong 0 cau) -> Tu dong tai gap...")
        try:
            res = knowledge_sync.pull_and_merge()
            new_entries = int(res.get("total_entries") or 0)
            if new_entries > 0:
                print(f"[OK] Da tai & gop Kho Tri Thuc thanh cong: {new_entries} cau ({res.get('size_mb', 0)} MB).")
                return 0
            print(f"[LOI NGHIEM TRONG] Kho Tri Thuc van trong sau khi tai: {res.get('message', '')}")
            return 1
        except Exception as exc:
            print(f"[LOI NGHIEM TRONG] Khong the tai Kho Tri Thuc: {exc}")
            return 1

    print(f"Usage: python -m backend.knowledge_sync [check|pull|ensure] (got: {cmd})")
    return 1


if __name__ == "__main__":
    raise SystemExit(_cli_main())

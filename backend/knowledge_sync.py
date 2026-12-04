import os
import re
import shutil
import subprocess
import tempfile
import zipfile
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
            tok_m = re.search(r"https://([^:@]+):?[^@]*@github\.com", url)
            if tok_m and not token and tok_m.group(1).startswith(("ghp_", "github_pat_")):
                token = tok_m.group(1)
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
    as a single `knowledge_pack.zip` asset on GitHub Releases tag `knowledge-latest`.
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

    def pull_and_merge(self, token: Optional[str] = None) -> Dict[str, Any]:
        repo, detected_tok = _detect_repo_and_token()
        tok = token or detected_tok
        headers = self._gh_headers(tok)

        api_url = f"https://api.github.com/repos/{repo}/releases/tags/{KNOWLEDGE_TAG}"
        resp = requests.get(api_url, headers=headers, timeout=20)
        if resp.status_code == 404:
            return {
                "ok": True,
                "status": "empty_remote",
                "message": f"Chưa có bản {ASSET_FILENAME} nào trên Release '{KNOWLEDGE_TAG}'.",
                **knowledge_tm.get_stats(),
            }
        resp.raise_for_status()
        rel = resp.json()
        asset = next((a for a in (rel.get("assets") or []) if a.get("name") == ASSET_FILENAME), None)
        if not asset:
            return {
                "ok": True,
                "status": "no_asset",
                "message": f"Release '{KNOWLEDGE_TAG}' chưa có file {ASSET_FILENAME}.",
                **knowledge_tm.get_stats(),
            }

        dl_headers = dict(headers)
        dl_headers["Accept"] = "application/octet-stream"
        dl_url = asset.get("url") or asset.get("browser_download_url")
        tmp_dir = Path(tempfile.mkdtemp(prefix="cw_tm_pull_"))
        try:
            zip_path = tmp_dir / ASSET_FILENAME
            with requests.get(dl_url, headers=dl_headers, stream=True, timeout=120) as r:
                r.raise_for_status()
                with zip_path.open("wb") as f:
                    for chunk in r.iter_content(chunk_size=131072):
                        if chunk:
                            f.write(chunk)

            with zipfile.ZipFile(zip_path, "r") as zf:
                zf.extractall(tmp_dir)

            db_cand = next(tmp_dir.glob("*.db"), None)
            if not db_cand:
                raise RuntimeError(f"Không tìm thấy file .db bên trong {ASSET_FILENAME}")
            merged = knowledge_tm.merge_from_sqlite(db_cand)
            return {
                "ok": True,
                "status": "merged",
                "downloaded_mb": round(zip_path.stat().st_size / (1024 * 1024), 2),
                **merged,
                **knowledge_tm.get_stats(),
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)

    def sync_push(self, token: Optional[str] = None) -> Dict[str, Any]:
        """
        Rule 13 flow:
        1. Pull & Merge existing `knowledge_pack.zip` from `knowledge-latest` (prevent multi-machine data loss).
        2. Compact & zip local `translation_memory.db` into `knowledge_pack.zip`.
        3. Delete old asset on `knowledge-latest` and upload the new `.zip`.
        """
        repo, detected_tok = _detect_repo_and_token()
        tok = (token or detected_tok or "").strip()
        if not tok:
            raise RuntimeError(
                "Thiếu GitHub Token (GITHUB_TOKEN) có quyền ghi Releases để đẩy Kho Tri Thức."
            )

        headers = self._gh_headers(tok)

        # 1. Pull & Merge first if remote exists
        # Never replace the remote pack if its latest contents could not be merged.
        self.pull_and_merge(token=tok)

        tmp_dir = Path(tempfile.mkdtemp(prefix="cw_tm_push_"))
        try:
            snap_db = tmp_dir / "translation_memory.db"
            knowledge_tm.export_clean_snapshot(snap_db)

            zip_path = tmp_dir / ASSET_FILENAME
            with zipfile.ZipFile(zip_path, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
                zf.write(snap_db, arcname="translation_memory.db")

            # 2. Ensure Release `knowledge-latest` exists
            rel_api = f"https://api.github.com/repos/{repo}/releases/tags/{KNOWLEDGE_TAG}"
            r_rel = requests.get(rel_api, headers=headers, timeout=20)
            if r_rel.status_code == 404:
                r_create = requests.post(
                    f"https://api.github.com/repos/{repo}/releases",
                    headers=headers,
                    json={
                        "tag_name": KNOWLEDGE_TAG,
                        "name": "CineWeave Knowledge Pack (Latest)",
                        "body": "Kho Tri Thức Dịch Thuật tự động đồng bộ theo Điều 13 (knowledge_pack.zip).",
                        "prerelease": False,
                    },
                    timeout=20,
                )
                r_create.raise_for_status()
                rel_data = r_create.json()
            else:
                r_rel.raise_for_status()
                rel_data = r_rel.json()

            rel_id = rel_data["id"]

            # 3. Delete old `knowledge_pack.zip` asset(s)
            for asset in rel_data.get("assets") or []:
                if asset.get("name") == ASSET_FILENAME:
                    deleted = requests.delete(
                        f"https://api.github.com/repos/{repo}/releases/assets/{asset['id']}",
                        headers=headers,
                        timeout=20,
                    )
                    deleted.raise_for_status()

            # 4. Upload latest `knowledge_pack.zip`
            upload_url = f"https://uploads.github.com/repos/{repo}/releases/{rel_id}/assets?name={ASSET_FILENAME}"
            up_headers = {
                **headers,
                "Content-Type": "application/zip",
            }
            with zip_path.open("rb") as f:
                r_up = requests.post(upload_url, headers=up_headers, data=f, timeout=300)
                r_up.raise_for_status()
                up_info = r_up.json()

            return {
                "ok": True,
                "repo": repo,
                "tag": KNOWLEDGE_TAG,
                "asset_size_mb": round(zip_path.stat().st_size / (1024 * 1024), 2),
                "download_url": up_info.get("browser_download_url"),
                **knowledge_tm.get_stats(),
            }
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)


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

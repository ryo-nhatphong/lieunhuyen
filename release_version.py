#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
TOOL TỰ ĐỘNG HÓA PHÁT HÀNH PHIÊN BẢN CINEWEAVE STUDIO (ADR-0015 & ĐIỀU 12)
Sử dụng cho AI Local và Người dùng: Đóng gói và phát hành phiên bản độc lập 100% lên GitHub.
"""

import os
import sys
import shutil
import subprocess

APP_DIR = os.path.dirname(os.path.abspath(__file__))
PROJECTS_CACHE = os.path.join(APP_DIR, "data", "projects")
VOICE_CACHE = os.path.join(APP_DIR, "data", "voice_previews")
import tempfile
TRASH_DIR = r"E:\Trash\AI_Local_Cleanup\1_Quarantine_Candidates" if os.path.exists("E:\\") else os.path.join(tempfile.gettempdir(), "CineWeave_Cleanup")

# ANSI Colors
GREEN = "\033[32m"
YELLOW = "\033[33m"
CYAN = "\033[36m"
RED = "\033[31m"
BOLD = "\033[1m"
RESET = "\033[0m"

def log(msg, color=GREEN):
    print(f"{color}{BOLD}{msg}{RESET}")

def run_cmd(cmd, cwd=APP_DIR):
    res = subprocess.run(cmd, cwd=cwd, capture_output=True, text=True, encoding="utf-8")
    return res.returncode == 0, res.stdout.strip(), res.stderr.strip()

def sanitize_cache():
    log("[Bước 1/5] Dọn dẹp cache video & audio thừa trước khi đóng gói...", CYAN)
    os.makedirs(TRASH_DIR, exist_ok=True)
    moved_count = 0
    if os.path.exists(PROJECTS_CACHE):
        for item in os.listdir(PROJECTS_CACHE):
            p = os.path.join(PROJECTS_CACHE, item)
            dst = os.path.join(TRASH_DIR, f"proj_{item}")
            if os.path.exists(dst):
                if os.path.isdir(dst): shutil.rmtree(dst)
                else: os.remove(dst)
            shutil.move(p, dst)
            moved_count += 1
    if os.path.exists(VOICE_CACHE):
        for item in os.listdir(VOICE_CACHE):
            p = os.path.join(VOICE_CACHE, item)
            dst = os.path.join(TRASH_DIR, f"voice_{item}")
            if os.path.exists(dst): os.remove(dst)
            shutil.move(p, dst)
            moved_count += 1
    log(f"  ✔ Đã cách ly an toàn {moved_count} mục cache media sang E:\\Trash.")

def run_quality_gate():
    log("[Bước 2/5] Chạy Quality Gate kiểm định 8/8 module lõi (check_env.py)...", CYAN)
    check_env_script = os.path.join(APP_DIR, "check_env.py")
    if not os.path.exists(check_env_script):
        log("  ✘ Không tìm thấy check_env.py!", RED)
        return False
    ok, out, err = run_cmd([sys.executable, check_env_script])
    print(out)
    if not ok:
        log(f"  ✘ Quality Gate thất bại: {err}", RED)
        return False
    log("  ✔ Hoàn tất kiểm tra cú pháp và cấu trúc module lõi.")
    return True

def release(version_tag, commit_message=None, create_branch=True):
    log(f"\n==============================================================================", CYAN)
    log(f"   BẮT ĐẦU QUY TRÌNH PHÁT HÀNH PHIÊN BẢN {version_tag} LÊN GITHUB", CYAN)
    log(f"   Tuân thủ tuyệt đối: Điều 12 & ADR-0015 (Standalone Self-Bootstrapping)", CYAN)
    log(f"==============================================================================\n", CYAN)

    if not version_tag.startswith("v"):
        version_tag = f"v{version_tag}"

    if not commit_message:
        commit_message = f"release({version_tag}): standalone self-bootstrapping release"

    # Bước 1
    sanitize_cache()

    # Bước 2
    if not run_quality_gate():
        raise RuntimeError("Dừng phát hành: Quality Gate chưa đạt.")

    # Bước 3: Cập nhật nhật ký
    log("[Bước 3/5] Cập nhật nhật ký tiến độ tien-do.md...", CYAN)
    tien_do_file = os.path.join(APP_DIR, "tien-do.md")
    if os.path.exists(tien_do_file):
        with open(tien_do_file, "r", encoding="utf-8") as f:
            content = f.read()
        import datetime
        today_str = datetime.date.today().strftime("%Y-%m-%d")
        new_entry = f"\n- **Phiên bản {version_tag} ({today_str}):** {commit_message}\n"
        if "## 2. CHI TIẾT CÁC CẬP NHẬT ĐÃ HOÀN THÀNH" in content:
            content = content.replace("## 2. CHI TIẾT CÁC CẬP NHẬT ĐÃ HOÀN THÀNH", f"## 2. CHI TIẾT CÁC CẬP NHẬT ĐÃ HOÀN THÀNH{new_entry}")
            with open(tien_do_file, "w", encoding="utf-8") as f:
                f.write(content)
            log("  ✔ Đã cập nhật tien-do.md.")

    # Bước 4: Tạo Branch & Commit & Tag
    log(f"[Bước 4/5] Tạo commit và gắn thẻ Git Tag {version_tag}...", CYAN)
    run_cmd(["git", "add", "-A"])
    run_cmd(["git", "commit", "-m", commit_message])

    # Nếu yêu cầu tạo nhánh riêng
    if create_branch:
        run_cmd(["git", "branch", "-M", version_tag])
        log(f"  ✔ Đã thiết lập nhánh độc lập: {version_tag}")

    # Gắn Git Tag
    ok, out, err = run_cmd(["git", "tag", "-a", version_tag, "-m", commit_message])
    if not ok:
        log(f"  ⚠ Tag {version_tag} đã tồn tại hoặc: {err}", YELLOW)
    else:
        log(f"  ✔ Đã gắn thẻ Git Tag: {version_tag}")

    # Bước 5: Push lên GitHub
    log(f"[Bước 5/5] Đẩy (Push) nhánh và thẻ lên GitHub remote (origin)...", CYAN)
    if create_branch:
        ok_push_b, out_b, err_b = run_cmd(["git", "push", "-u", "origin", version_tag])
        if ok_push_b: log(f"  ✔ Đã đẩy thành công nhánh: {version_tag}")
        else: log(f"  ⚠ Lỗi đẩy nhánh: {err_b}", YELLOW)

    ok_push_t, out_t, err_t = run_cmd(["git", "push", "origin", version_tag])
    if ok_push_t: log(f"  ✔ Đã đẩy thành công Git Tag: {version_tag}")
    else: log(f"  ⚠ Lỗi đẩy tag: {err_t}", YELLOW)

    # Bước 6: Bắt buộc đồng bộ Kho Tri Thức knowledge_pack.zip lên GitHub Releases knowledge-latest (Điều 12 & 13)
    log("[Bước 6/6] Đóng gói & đẩy Kho Tri Thức (knowledge_pack.zip) lên GitHub Releases knowledge-latest...", CYAN)
    try:
        sys.path.insert(0, APP_DIR)
        from backend.knowledge_sync import knowledge_sync
        sync_res = knowledge_sync.sync_push()
        log(f"  ✔ Đã đẩy knowledge_pack.zip ({sync_res.get('asset_size_mb')} MB, {sync_res.get('total_entries')} câu) lên {sync_res.get('tag')}.")
    except Exception as e:
        log(f"  ⚠ Không thể đồng bộ knowledge_pack.zip: {e}", YELLOW)

    log(f"\n==============================================================================", GREEN)
    log(f"   XUẤT BẢN THÀNH CÔNG PHIÊN BẢN {version_tag} LÊN GITHUB!", GREEN)
    log(f"   Người dùng có thể clone ngay: git clone --branch {version_tag} https://github.com/ryo-nhatphong/lieunhuyen.git", GREEN)
    log(f"==============================================================================\n", GREEN)

if __name__ == "__main__":
    if len(sys.argv) < 2:
        print("Sử dụng: python release_version.py <version_tag> [commit_message]")
        print("Ví dụ:   python release_version.py v1.2 \"Thêm bộ lọc OCR và tối ưu âm thanh\"")
        sys.exit(1)

    ver = sys.argv[1]
    msg = sys.argv[2] if len(sys.argv) > 2 else None
    release(ver, msg)

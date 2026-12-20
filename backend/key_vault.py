"""
CineWeave Studio - Encrypted Cross-Machine API Key Vault (data/api_keys.vault)
Pure Python stdlib (PBKDF2-HMAC-SHA256 + SHA-256 CTR keystream + HMAC-SHA256 MAC).
Allows safely carrying Gemini API keys across machines (even via GitHub) without
exposing raw plaintext keys or triggering Google/GitHub key revocation.
"""
from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

from backend.config import DATA_DIR

VAULT_FILE = DATA_DIR / "api_keys.vault"
BILIBILI_COOKIE_FILE = DATA_DIR / "cookies" / "bilibili.txt"
_PBKDF2_ITERS = 200_000


def save_local_secret(path: Path, value: str) -> None:
    """Use DPAPI on Windows and owner-only file permissions on POSIX."""
    from tempfile import NamedTemporaryFile

    encoded = value.encode("utf-8")
    if sys.platform == "win32":
        from backend.publishing_service import protect
        encoded = b"dpapi:" + base64.b64encode(protect(encoded))
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = NamedTemporaryFile(dir=path.parent, delete=False)
    try:
        with tmp:
            if sys.platform != "win32":
                os.chmod(tmp.name, 0o600)
            tmp.write(encoded)
        os.replace(tmp.name, path)
    finally:
        Path(tmp.name).unlink(missing_ok=True)


def read_local_secret(path: Path) -> str:
    raw = path.read_text(encoding="utf-8")
    if not raw.startswith("dpapi:"):
        return raw  # Legacy local files
    from backend.publishing_service import protect
    return protect(base64.b64decode(raw[6:], validate=True), True).decode("utf-8")


def _derive_keys(passphrase: str, salt: bytes) -> tuple[bytes, bytes]:
    master = hashlib.pbkdf2_hmac(
        "sha256", passphrase.encode("utf-8"), salt, _PBKDF2_ITERS, dklen=64
    )
    return master[:32], master[32:]


def _keystream_xor(data: bytes, enc_key: bytes, nonce: bytes) -> bytes:
    out = bytearray(len(data))
    counter = 0
    pos = 0
    n = len(data)
    while pos < n:
        block = hashlib.sha256(enc_key + nonce + counter.to_bytes(8, "big")).digest()
        chunk = min(32, n - pos)
        for i in range(chunk):
            out[pos + i] = data[pos + i] ^ block[i]
        pos += chunk
        counter += 1
    return bytes(out)


def get_vault_status(vault_path: Path = VAULT_FILE) -> Dict[str, Any]:
    if not vault_path.exists():
        return {
            "exists": False,
            "key_count": 0,
            "deepseek_key_count": 0,
            "has_bilibili_cookie": False,
            "has_sami": False,
            "updated_at": 0,
        }
    try:
        meta = json.loads(vault_path.read_text(encoding="utf-8"))
        return {
            "exists": True,
            "key_count": int(meta.get("key_count") or 0),
            "deepseek_key_count": int(meta.get("deepseek_key_count") or 0),
            "has_bilibili_cookie": bool(meta.get("has_bilibili_cookie")),
            "has_sami": bool(meta.get("has_sami")),
            "updated_at": int(meta.get("updated_at") or 0),
        }
    except Exception:
        return {
            "exists": True,
            "key_count": 0,
            "deepseek_key_count": 0,
            "has_bilibili_cookie": False,
            "has_sami": False,
            "updated_at": 0,
        }


def lock_keys_to_vault(
    api_keys: List[str],
    passphrase: str,
    default_model: str = "gemini-3.5-flash",
    vault_path: Path = VAULT_FILE,
    bilibili_cookie: Optional[str] = None,
    deepseek_api_keys: Optional[List[str]] = None,
    deepseek_base_url: str = "https://api.deepseek.com/v1",
    deepseek_model: str = "deepseek-flash",
    sami_app_key: str = "",
    sami_secret_key: str = "",
    sami_tokens: Optional[List[str]] = None,
) -> Dict[str, Any]:
    clean_keys = [k.strip() for k in (api_keys or []) if k and k.strip()]
    clean_ds_keys = [k.strip() for k in (deepseek_api_keys or []) if k and k.strip()]
    clean_sami_tokens = [k.strip() for k in (sami_tokens or []) if k and k.strip()]
    sami_key_clean = (sami_app_key or "").strip()
    sami_secret_clean = (sami_secret_key or "").strip()
    has_sami = bool(sami_key_clean and sami_secret_clean and clean_sami_tokens)
    if bilibili_cookie is None:
        from backend.tab_context import storage_dir
        cookie = storage_dir(BILIBILI_COOKIE_FILE.parent) / BILIBILI_COOKIE_FILE.name
        if cookie.exists():
            bilibili_cookie = read_local_secret(cookie).strip()
    bili_cookie_clean = (bilibili_cookie or "").strip()

    if not clean_keys and not clean_ds_keys and not bili_cookie_clean and not has_sami:
        raise ValueError("Chưa có API Key hoặc Cookie Bilibili nào để khóa vào Vault.")
    pwd = (passphrase or "").strip()
    if len(pwd) < 4:
        raise ValueError("Mật khẩu khóa Vault cần tối thiểu 4 ký tự.")

    plaintext = json.dumps(
        {
            "gemini_api_keys": clean_keys,
            "default_model": default_model,
            "deepseek_api_keys": clean_ds_keys,
            "deepseek_base_url": (deepseek_base_url or "https://api.deepseek.com/v1").strip(),
            "deepseek_model": (deepseek_model or "deepseek-flash").strip(),
            "bilibili_cookie": bili_cookie_clean,
            "sami_app_key": sami_key_clean,
            "sami_secret_key": sami_secret_clean,
            "sami_tokens": clean_sami_tokens,
        },
        ensure_ascii=False,
    ).encode("utf-8")

    salt = os.urandom(16)
    nonce = os.urandom(16)
    enc_key, mac_key = _derive_keys(pwd, salt)
    ciphertext = _keystream_xor(plaintext, enc_key, nonce)
    mac = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()

    payload = {
        "v": 1,
        "kdf": "pbkdf2-sha256",
        "iters": _PBKDF2_ITERS,
        "key_count": len(clean_keys),
        "deepseek_key_count": len(clean_ds_keys),
        "has_bilibili_cookie": bool(bili_cookie_clean),
        "has_sami": has_sami,
        "updated_at": int(time.time()),
        "salt": base64.b64encode(salt).decode("ascii"),
        "nonce": base64.b64encode(nonce).decode("ascii"),
        "ct": base64.b64encode(ciphertext).decode("ascii"),
        "mac": base64.b64encode(mac).decode("ascii"),
    }
    vault_path.parent.mkdir(parents=True, exist_ok=True)
    vault_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return {
        "exists": True,
        "key_count": len(clean_keys),
        "deepseek_key_count": len(clean_ds_keys),
        "has_bilibili_cookie": bool(bili_cookie_clean),
        "has_sami": has_sami,
        "updated_at": payload["updated_at"],
    }


def unlock_keys_from_vault(
    passphrase: str,
    vault_path: Optional[Path] = None,
) -> Dict[str, Any]:
    vault_path = vault_path or VAULT_FILE
    if not vault_path.exists():
        raise FileNotFoundError("Chưa có file data/api_keys.vault trong phần mềm.")
    pwd = (passphrase or "").strip()
    if not pwd:
        raise ValueError("Vui lòng nhập mật khẩu mở khóa Vault.")

    payload = json.loads(vault_path.read_text(encoding="utf-8"))
    salt = base64.b64decode(payload["salt"])
    nonce = base64.b64decode(payload["nonce"])
    ciphertext = base64.b64decode(payload["ct"])
    expected_mac = base64.b64decode(payload["mac"])

    enc_key, mac_key = _derive_keys(pwd, salt)
    actual_mac = hmac.new(mac_key, salt + nonce + ciphertext, hashlib.sha256).digest()
    if not hmac.compare_digest(actual_mac, expected_mac):
        raise ValueError("Sai mật khẩu mở khóa Vault!")

    plaintext = _keystream_xor(ciphertext, enc_key, nonce)
    data = json.loads(plaintext.decode("utf-8"))
    bili_cookie = (data.get("bilibili_cookie") or "").strip()

    return {
        "gemini_api_keys": [k.strip() for k in (data.get("gemini_api_keys") or []) if k and k.strip()],
        "default_model": data.get("default_model") or "gemini-3.5-flash",
        "deepseek_api_keys": [k.strip() for k in (data.get("deepseek_api_keys") or []) if k and k.strip()],
        "deepseek_base_url": (data.get("deepseek_base_url") or "https://api.deepseek.com/v1").strip(),
        "deepseek_model": (data.get("deepseek_model") or "deepseek-flash").strip(),
        "bilibili_cookie": bili_cookie,
        "sami_app_key": (data.get("sami_app_key") or "").strip(),
        "sami_secret_key": (data.get("sami_secret_key") or "").strip(),
        "sami_tokens": [k.strip() for k in (data.get("sami_tokens") or []) if k and k.strip()],
    }

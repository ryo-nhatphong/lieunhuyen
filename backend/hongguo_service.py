import hashlib
import json
import os
import random
import re
import shutil
import struct
import subprocess
import time
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, quote, unquote, urlencode, urlparse

import requests

from backend.bilibili_service import parallel_range_download
from backend.config import DATA_DIR, FFMPEG_EXE

try:
    from Crypto.Cipher import AES
except ImportError:  # pragma: no cover - installed via requirements.txt
    AES = None  # type: ignore


API_BASE = "https://api5-normal-sinfonlineb.fqnovel.com"
APP_UA = (
    "com.phoenix.read/73532 (Linux; U; Android 16; zh_CN; 25053RT47C; "
    "Build/BP2A.250605.031.A3; Cronet/TTNetVersion:04657795 2026-01-23 "
    "QuicVersion:c67e9834 2025-09-08)"
)
WEB_UA = (
    "Mozilla/5.0 (Linux; Android 16; 25053RT47C) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/126.0.0.0 Mobile Safari/537.36"
)

API_HEADERS = {
    "User-Agent": APP_UA,
    "Accept-Encoding": "gzip",
    "Accept": "application/json",
    "Content-Type": "application/json; charset=utf-8",
    "X-XS-From-Web": "0",
    "Sdk-Version": "2",
    "Host": "api5-normal-sinfonlineb.fqnovel.com",
}

_GORGON_KEY = bytes([
    0x44, 0xB9, 0xB9, 0xD9, 0xA4, 0xAE, 0xF9, 0xFC,
    0xA4, 0x93, 0xAA, 0x75, 0x7C, 0xA3, 0xC2, 0xC4,
    0xA4, 0x96, 0x93, 0x8F,
])

_HONGGUO_DOMAINS = (
    "novelquickapp.com",
    "fqnovel.com",
    "hongguoduanju",
    "fanqienovel.com",
)


def _new_device_id() -> str:
    return str(1_000_000_000_000_000_000 + random.getrandbits(63) % 8_000_000_000_000_000_000)


def _rotl8(b: int, n: int) -> int:
    return ((b << n) | (b >> (8 - n))) & 0xFF


def _rev8(b: int) -> int:
    return int(f"{b:08b}"[::-1], 2)


def _sign_request(query_str: str, body: bytes, now: float) -> Dict[str, Optional[str]]:
    """Generate X-Gorgon / X-Khronos request headers for Hongguo API."""
    ts = int(now)
    query_hash = hashlib.md5(query_str.encode("utf-8")).digest()
    payload = bytearray(20)
    payload[0:4] = query_hash[0:4]
    stub: Optional[str] = None
    if body:
        body_hash = hashlib.md5(body).digest()
        payload[4:8] = body_hash[0:4]
        stub = body_hash.hex().upper()
    payload[12:16] = bytes([0, 6, 11, 28])
    struct.pack_into(">I", payload, 16, ts)
    for i in range(len(payload)):
        payload[i] ^= _GORGON_KEY[i]
    for i in range(len(payload)):
        payload[i] = _rev8(_rotl8(payload[i], 4) ^ payload[(i + 1) % len(payload)]) ^ 0xFF ^ len(payload)
    signature = bytes([0x84, 0x04, 0x40, 0x1C, 0, 0]) + bytes(payload)
    return {
        "X-Khronos": str(ts),
        "X-Gorgon": signature.hex().upper(),
        "X-SS-Req-Ticket": str(int(now * 1000)),
        "X-SS-STUB": stub,
    }


def _av_base64_decode(s: str) -> bytes:
    chars = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
    table = {ord(c): i for i, c in enumerate(chars)}
    dst = bytearray()
    i = 0
    n = len(s)
    while i + 4 <= n:
        vals: List[int] = []
        ok = True
        for j in range(4):
            c = ord(s[i + j])
            if c in table:
                vals.append(table[c])
            else:
                ok = False
                break
        if not ok:
            v = 0
            for j2 in vals:
                v = (v << 6) | j2
            if len(vals) == 3:
                dst.append((v >> 10) & 0xFF)
                dst.append((v >> 2) & 0xFF)
            elif len(vals) == 2:
                dst.append((v >> 4) & 0xFF)
            break
        v = (vals[0] << 18) | (vals[1] << 12) | (vals[2] << 6) | vals[3]
        dst.append((v >> 16) & 0xFF)
        dst.append((v >> 8) & 0xFF)
        dst.append(v & 0xFF)
        i += 4
    return bytes(dst)


def derive_key(spade_a: str) -> Optional[bytes]:
    """Derive 16-byte AES-128 content key from Hongguo spade_a token."""
    if not spade_a:
        return None
    buf = _av_base64_decode(spade_a)
    total_len = len(buf)
    if total_len < 3:
        return None
    key0 = buf[0] ^ buf[1] ^ buf[2]
    x27 = key0 - 0x30
    w22 = total_len - key0 + 0x2F
    if x27 < 2 or w22 < 2 or w22 > total_len - 1:
        return None
    x21 = bytearray(buf[1 : 1 + w22])
    w11, w12, w10 = 0x55, 0xFA, 0xEB
    for i in range(len(x21)):
        w13 = x21[i]
        pc = bin(i).count("1")
        w14 = w12 if (i & 1) == 0 else w11
        if (i & 1) == 1:
            w11 = w13
        else:
            w12 = w13
        w13_xor = w14 ^ x21[i]
        w14_sub = w10 - pc
        x21[i] = (w14_sub + w13_xor) & 0xFF
    c0 = x21[0]
    if 0x30 <= c0 <= 0x39:
        hval = c0 - 0x30
    elif 0x61 <= c0 <= 0x7A:
        hval = c0 - 0x57
    else:
        return None
    w9 = w22 - hval
    if w9 < 2:
        return None
    try:
        str_a = x21[1 : 1 + w9 - 1].decode("ascii")
        if len(str_a) != 32:
            return None
        return bytes.fromhex(str_a)
    except Exception:
        return None


def decrypt_sample(key: bytes, nonce: bytes, cipher: bytes) -> bytes:
    """Fast AES-128-CTR decryption using 8-byte nonce + 64-bit big-endian counter."""
    if AES is None:
        raise RuntimeError(
            "Thiếu thư viện giải mã pycryptodome. Hãy chạy 'pip install pycryptodome' hoặc Cai_Dat_Tat_Ca.bat."
        )
    if not cipher:
        return b""
    ctr = AES.new(bytes(key), AES.MODE_CTR, nonce=bytes(nonce[:8]), initial_value=0)
    return ctr.decrypt(cipher)


def _parse_boxes(data: bytearray, start: int, end: int) -> List[Dict[str, Any]]:
    boxes: List[Dict[str, Any]] = []
    off = start
    container_types = {"moov", "trak", "mdia", "minf", "stbl", "edts", "dinf", "udta", "meta"}
    while off + 8 <= end:
        size = struct.unpack(">I", data[off : off + 4])[0]
        typ = data[off + 4 : off + 8].decode("latin1")
        hdr = 8
        if size == 1:
            if off + 16 > end:
                break
            size = struct.unpack(">Q", data[off + 8 : off + 16])[0]
            hdr = 16
        elif size == 0:
            size = end - off
        if size < hdr or off + size > end:
            break
        children = None
        if typ in container_types:
            children = _parse_boxes(data, off + hdr, off + size)
        boxes.append({"typ": typ, "off": off, "size": size, "hdr": hdr, "children": children})
        off += size
    return boxes


def decrypt_mp4_file(src_path: Path, dst_path: Path, key: bytes) -> None:
    """Decrypt CENC-AES-CTR MP4 in place and rebuild moov/stsd/stco boxes."""
    data = bytearray(Path(src_path).read_bytes())
    total = len(data)
    top = _parse_boxes(data, 0, total)
    moov = next((b for b in top if b["typ"] == "moov"), None)
    if not moov:
        raise RuntimeError("File MP4 tải về không hợp lệ (thiếu moov box).")

    stbls: List[Dict[str, Any]] = []

    def _walk_stbl(boxes: List[Dict[str, Any]]) -> None:
        for b in boxes:
            if b["typ"] == "stbl":
                stbls.append(b)
            if b["children"]:
                _walk_stbl(b["children"])

    _walk_stbl(top)

    track_info: List[Dict[str, Any]] = []
    for stbl in stbls:
        children = {c["typ"]: c for c in (stbl["children"] or [])}
        stsz = children.get("stsz")
        stco = children.get("stco") or children.get("co64")
        stsc = children.get("stsc")
        senc = children.get("senc")
        if not stsz or not stco or not stsc:
            continue

        ss = struct.unpack(">I", data[stsz["off"] + 12 : stsz["off"] + 16])[0]
        n = struct.unpack(">I", data[stsz["off"] + 16 : stsz["off"] + 20])[0]
        if ss == 0:
            sizes = [
                struct.unpack(">I", data[stsz["off"] + 20 + i * 4 : stsz["off"] + 24 + i * 4])[0]
                for i in range(n)
            ]
        else:
            sizes = [ss] * n

        is_co64 = stco["typ"] == "co64"
        nc = struct.unpack(">I", data[stco["off"] + 12 : stco["off"] + 16])[0]
        if is_co64:
            chunk_offs = [
                struct.unpack(">Q", data[stco["off"] + 16 + i * 8 : stco["off"] + 24 + i * 8])[0]
                for i in range(nc)
            ]
        else:
            chunk_offs = [
                struct.unpack(">I", data[stco["off"] + 16 + i * 4 : stco["off"] + 20 + i * 4])[0]
                for i in range(nc)
            ]

        ns = struct.unpack(">I", data[stsc["off"] + 12 : stsc["off"] + 16])[0]
        stsc_tab: List[Tuple[int, int]] = []
        for i in range(ns):
            fc = struct.unpack(">I", data[stsc["off"] + 16 + i * 12 : stsc["off"] + 20 + i * 12])[0]
            spc = struct.unpack(">I", data[stsc["off"] + 20 + i * 12 : stsc["off"] + 24 + i * 12])[0]
            stsc_tab.append((fc, spc))

        ivs: List[bytes] = []
        if senc:
            sc = struct.unpack(">I", data[senc["off"] + 12 : senc["off"] + 16])[0]
            senc_flags = struct.unpack(">I", data[senc["off"] + 8 : senc["off"] + 12])[0]
            iv_size = 8
            if senc_flags & 0x000002:
                iv_size = data[senc["off"] + 16]
                iv_data_start = senc["off"] + 17
            else:
                iv_data_start = senc["off"] + 16
            for i in range(sc):
                ivs.append(bytes(data[iv_data_start + i * iv_size : iv_data_start + (i + 1) * iv_size]))

        chunk_spc: Dict[int, int] = {}
        for i, (fc, spc) in enumerate(stsc_tab):
            nxt = stsc_tab[i + 1][0] if i + 1 < len(stsc_tab) else nc + 1
            for ci in range(fc - 1, nxt - 1):
                chunk_spc[ci] = spc

        sample_offs: List[int] = []
        si = 0
        for ci in range(nc):
            off = chunk_offs[ci]
            spc = chunk_spc.get(ci, 1)
            for _ in range(spc):
                if si >= n:
                    break
                sample_offs.append(off)
                off += sizes[si]
                si += 1
        track_info.append({"sizes": sizes, "offs": sample_offs, "ivs": ivs})

    for ti in track_info:
        for i, off in enumerate(ti["offs"]):
            sz = ti["sizes"][i]
            if off + sz > total or i >= len(ti["ivs"]):
                continue
            nonce = ti["ivs"][i][:8]
            plain = decrypt_sample(key, nonce, bytes(data[off : off + sz]))
            data[off : off + sz] = plain

    patches: Dict[int, bytes] = {}

    def _find_stsd(boxes: List[Dict[str, Any]]) -> None:
        for b in boxes:
            if b["typ"] == "stsd":
                content = b["off"] + 8
                count = struct.unpack(">I", data[content + 4 : content + 8])[0]
                p = content + 8
                entries: List[bytes] = []
                for _ in range(count):
                    esize = struct.unpack(">I", data[p : p + 4])[0]
                    etyp = data[p + 4 : p + 8].decode("latin1")
                    if etyp in ("encv", "enca"):
                        hdr_size = 78 if etyp == "encv" else 28
                        if etyp == "encv":
                            is_h265 = False
                            q2 = p + 8 + hdr_size
                            while q2 + 8 <= p + esize:
                                s3 = struct.unpack(">I", data[q2 : q2 + 4])[0]
                                t3 = data[q2 + 4 : q2 + 8].decode("latin1")
                                if t3 == "hvcC":
                                    is_h265 = True
                                    break
                                if t3 == "avcC":
                                    break
                                if s3 <= 0:
                                    break
                                q2 += s3
                            new_type = "hvc1" if is_h265 else "avc1"
                        else:
                            new_type = "mp4a"
                        entry = bytearray(8 + hdr_size)
                        entry[4:8] = new_type.encode("latin1")
                        entry[8 : 8 + hdr_size] = data[p + 8 : p + 8 + hdr_size]
                        extra = bytearray()
                        q = p + 8 + hdr_size
                        while q + 8 <= p + esize:
                            s2 = struct.unpack(">I", data[q : q + 4])[0]
                            t2 = data[q + 4 : q + 8].decode("latin1")
                            if s2 == 1:
                                s2 = struct.unpack(">Q", data[q + 8 : q + 16])[0]
                            elif s2 == 0:
                                s2 = p + esize - q
                            if s2 <= 0:
                                break
                            if t2 != "sinf":
                                extra += data[q : q + s2]
                            q += s2
                        full_entry = entry + extra
                        struct.pack_into(">I", full_entry, 0, len(full_entry))
                        entries.append(bytes(full_entry))
                    else:
                        entries.append(bytes(data[p : p + esize]))
                    p += esize
                stsd_hdr = bytearray(data[b["off"] : content + 8])
                struct.pack_into(">I", stsd_hdr, 12, len(entries))
                result = bytearray(bytes(stsd_hdr) + b"".join(entries))
                struct.pack_into(">I", result, 0, len(result))
                patches[b["off"]] = bytes(result)
            if b["children"]:
                _find_stsd(b["children"])

    _find_stsd(top)

    strip_boxes = {"senc", "saio", "saiz", "sgpd", "sbgp"}

    def _rebuild_box(box: Dict[str, Any]) -> bytes:
        children = box["children"]
        if not children:
            return patches.get(box["off"], bytes(data[box["off"] : box["off"] + box["size"]]))
        new_children: List[bytes] = []
        for c in children:
            if c["typ"] in strip_boxes:
                continue
            new_children.append(_rebuild_box(c))
        body = b"".join(new_children)
        hdr = bytearray(data[box["off"] : box["off"] + box["hdr"]])
        if box["hdr"] == 8:
            struct.pack_into(">I", hdr, 0, box["hdr"] + len(body))
        else:
            struct.pack_into(">I", hdr, 0, 1)
            struct.pack_into(">Q", hdr, 8, 16 + len(body))
        return bytes(hdr) + body

    first_moov = _rebuild_box(moov)
    delta = moov["size"] - len(first_moov)
    moov_off = moov["off"]

    if delta != 0:
        def _adjust_stco(boxes: List[Dict[str, Any]]) -> None:
            for b in boxes:
                if b["typ"] in ("stco", "co64"):
                    nc = struct.unpack(">I", data[b["off"] + 12 : b["off"] + 16])[0]
                    if b["typ"] == "stco":
                        for i in range(nc):
                            v = struct.unpack(">I", data[b["off"] + 16 + i * 4 : b["off"] + 20 + i * 4])[0]
                            if v > moov_off and v >= delta:
                                struct.pack_into(">I", data, b["off"] + 16 + i * 4, v - delta)
                    else:
                        for i in range(nc):
                            v = struct.unpack(">Q", data[b["off"] + 16 + i * 8 : b["off"] + 24 + i * 8])[0]
                            if v > moov_off and v >= delta:
                                struct.pack_into(">Q", data, b["off"] + 16 + i * 8, v - delta)
                if b["children"]:
                    _adjust_stco(b["children"])

        _adjust_stco(top)

    new_moov = _rebuild_box(moov)
    dst_path = Path(dst_path)
    dst_path.parent.mkdir(parents=True, exist_ok=True)
    with open(dst_path, "wb") as f:
        off = 0
        while off < total:
            size = struct.unpack(">I", data[off : off + 4])[0]
            typ = data[off + 4 : off + 8].decode("latin1")
            if size == 1:
                size = struct.unpack(">Q", data[off + 8 : off + 16])[0]
            elif size == 0:
                size = total - off
            if size <= 0:
                break
            if typ == "moov":
                f.write(new_moov)
            else:
                f.write(data[off : off + size])
            off += size


def merge_mp4_files(mp4_paths: List[Path], output_mp4: Path) -> Path:
    """Losslessly concatenate multiple MP4 episodes into a single MP4 via FFmpeg concat."""
    valid_paths = [Path(p) for p in mp4_paths if Path(p).exists() and Path(p).stat().st_size > 0]
    if not valid_paths:
        raise RuntimeError("Không có tập video hợp lệ để ghép.")
    output_mp4 = Path(output_mp4)
    output_mp4.parent.mkdir(parents=True, exist_ok=True)
    if len(valid_paths) == 1:
        shutil.move(str(valid_paths[0]), str(output_mp4))
        return output_mp4

    list_file = output_mp4.parent / "_hg_concat_list.txt"
    lines = []
    for p in valid_paths:
        escaped = str(p.resolve()).replace("'", "'\\''")
        lines.append(f"file '{escaped}'")
    list_file.write_text("\n".join(lines) + "\n", encoding="utf-8")

    try:
        cmd = [
            FFMPEG_EXE,
            "-y",
            "-f",
            "concat",
            "-safe",
            "0",
            "-i",
            str(list_file),
            "-c",
            "copy",
            "-movflags",
            "+faststart",
            str(output_mp4),
        ]
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0 or not output_mp4.exists() or output_mp4.stat().st_size == 0:
            raise RuntimeError(f"FFmpeg ghép tập thất bại: {(res.stderr or '')[-400:]}")
        return output_mp4
    finally:
        list_file.unlink(missing_ok=True)


class HongguoService:
    """Native Python Hongguo Short Drama (红果免费短剧) HD downloader & CENC-AES-CTR decryptor."""

    def __init__(self) -> None:
        self._device_id = _new_device_id()
        self._install_id = _new_device_id()

    @property
    def _cookie_dir(self) -> Path:
        from backend import tab_context
        return tab_context.storage_dir(DATA_DIR / "cookies")

    @property
    def cookie_file(self) -> Path:
        return self._cookie_dir / "hongguo.txt"

    def _load_user_auth(self) -> Dict[str, str]:
        """
        Load optional user auth/config from data/cookies/hongguo.txt or hongguo.json (tab-isolated).
        Supports:
          - JSON: {"cookie": "...", "device_id": "...", "iid": "...", "proxy": "..."}
          - Key=Value lines: cookie=..., device_id=..., iid=..., proxy=..., user_agent=...
          - Netscape cookies.txt (7 tab-separated columns)
          - Raw Cookie header string: sessionid=...; ttwid=...
        """
        out = {"cookie": "", "device_id": "", "iid": "", "proxy": "", "user_agent": ""}
        cookie_dir = self._cookie_dir
        json_path = cookie_dir / "hongguo.json"
        txt_path = cookie_dir / "hongguo.txt"

        if json_path.exists() and json_path.is_file():
            try:
                raw_j = json.loads(json_path.read_text(encoding="utf-8", errors="ignore"))
                if isinstance(raw_j, dict):
                    for k in out:
                        if raw_j.get(k):
                            out[k] = str(raw_j[k]).strip()
            except Exception:
                pass

        if txt_path.exists() and txt_path.is_file():
            try:
                raw_text = txt_path.read_text(encoding="utf-8", errors="ignore").strip()
            except Exception:
                raw_text = ""
            if raw_text:
                netscape_pairs: List[str] = []
                raw_cookie_lines: List[str] = []
                for line in raw_text.splitlines():
                    ln = line.strip()
                    if not ln or ln.startswith("#"):
                        continue
                    parts = ln.split("\t")
                    if len(parts) >= 7:
                        name = parts[5].strip()
                        val = parts[6].strip()
                        if name and val:
                            netscape_pairs.append(f"{name}={val}")
                        continue
                    low = ln.lower()
                    matched_kv = False
                    for key_name in ("cookie", "device_id", "iid", "proxy", "user_agent"):
                        if low.startswith(f"{key_name}=") or low.startswith(f"{key_name}:"):
                            sep = "=" if low.startswith(f"{key_name}=") else ":"
                            out[key_name] = ln.split(sep, 1)[1].strip()
                            matched_kv = True
                            break
                    if not matched_kv and "=" in ln:
                        raw_cookie_lines.append(ln)

                if netscape_pairs and not out["cookie"]:
                    out["cookie"] = "; ".join(netscape_pairs)
                elif raw_cookie_lines and not out["cookie"]:
                    out["cookie"] = "; ".join(raw_cookie_lines)

        return out

    def get_auth_status(self) -> Dict[str, Any]:
        auth = self._load_user_auth()
        return {
            "has_cookie": bool(auth["cookie"]),
            "has_device_id": bool(auth["device_id"]),
            "has_iid": bool(auth["iid"]),
            "has_proxy": bool(auth["proxy"]),
            "device_id": auth["device_id"],
            "iid": auth["iid"],
            "proxy": auth["proxy"],
            "cookie_path": str(self.cookie_file),
        }

    def save_user_auth(
        self,
        cookie: str = "",
        device_id: str = "",
        iid: str = "",
        proxy: str = "",
    ) -> Dict[str, Any]:
        self.cookie_file.parent.mkdir(parents=True, exist_ok=True)
        lines: List[str] = ["# Hongguo Short Drama Auth Config (CineWeave Studio)"]
        if (cookie or "").strip():
            lines.append(f"cookie={cookie.strip()}")
        if (device_id or "").strip():
            lines.append(f"device_id={device_id.strip()}")
        if (iid or "").strip():
            lines.append(f"iid={iid.strip()}")
        if (proxy or "").strip():
            lines.append(f"proxy={proxy.strip()}")
        self.cookie_file.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return self.get_auth_status()

    def _get_proxies(self, auth: Dict[str, str]) -> Optional[Dict[str, str]]:
        px = (auth.get("proxy") or "").strip()
        if not px:
            return None
        return {"http": px, "https": px}

    def _rotate_device(self) -> None:
        self._device_id = _new_device_id()
        self._install_id = _new_device_id()

    def _common_query(self, auth: Optional[Dict[str, str]] = None) -> Dict[str, str]:
        a = auth or {}
        dev_id = (a.get("device_id") or "").strip() or self._device_id
        ins_id = (a.get("iid") or "").strip() or self._install_id
        return {
            "aid": "8662",
            "app_name": "novelread",
            "version_code": "73532",
            "version_name": "7.3.5.32",
            "manifest_version_code": "73532",
            "update_version_code": "73532",
            "channel": "update_64",
            "device_platform": "android",
            "os": "android",
            "ssmix": "a",
            "device_type": "25053RT47C",
            "device_brand": "Redmi",
            "language": "zh",
            "os_api": "36",
            "os_version": "16",
            "resolution": "1280*2772",
            "dpi": "520",
            "ac": "wifi",
            "device_id": dev_id,
            "iid": ins_id,
        }

    def is_hongguo_input(self, raw_token: str) -> bool:
        t = (raw_token or "").strip()
        if not t:
            return False
        low = t.lower()
        if low.startswith(("hongguo://", "hongguo:", "hg:")):
            return True
        if any(dom in low for dom in _HONGGUO_DOMAINS):
            return True
        if "红果" in t and ("http://" in low or "https://" in low):
            return True
        return False

    def extract_canonical_token(self, raw_token: str) -> str:
        t = (raw_token or "").strip()
        if not t:
            return ""
        low = t.lower()
        if low.startswith("hongguo://"):
            return t
        if low.startswith(("hongguo:", "hg:")):
            sid = re.sub(r"^(?:hongguo|hg):", "", t, flags=re.IGNORECASE).strip()
            if sid.isdigit():
                return f"hongguo://{sid}"
            t = sid
        m = re.search(r'https?://[^\s<>"\'，。]+', t)
        if m:
            return m.group(0).rstrip(".,;:!?，。；：！？")
        return t

    def _api_call(self, path: str, body: Dict[str, Any], retries: int = 3) -> Dict[str, Any]:
        auth = self._load_user_auth()
        proxies = self._get_proxies(auth)
        has_custom_dev = bool(auth.get("device_id"))
        last_err: Optional[Exception] = None
        for attempt in range(retries):
            q = self._common_query(auth)
            q["_rticket"] = str(int(time.time() * 1000))
            qs = urlencode(q)
            body_bytes = json.dumps(body, separators=(",", ":")).encode("utf-8") if body else b""
            headers = dict(API_HEADERS)
            if auth.get("user_agent"):
                headers["User-Agent"] = auth["user_agent"]
            if auth.get("cookie"):
                headers["Cookie"] = auth["cookie"]
            sig = _sign_request(qs, body_bytes, time.time())
            for k, v in sig.items():
                if v:
                    headers[k] = v
            try:
                resp = requests.post(
                    API_BASE + path,
                    data=body_bytes,
                    params=q,
                    headers=headers,
                    proxies=proxies,
                    timeout=30,
                )
                if not resp.content:
                    if not auth.get("cookie") and not has_custom_dev:
                        last_err = RuntimeError(
                            f"Hongguo API bị giới hạn ẩn danh ({path}). "
                            "Hãy dán Cookie / device_id thật vào mục '🔑 Cookie Hồng Quả' (hoặc data/cookies/hongguo.txt)."
                        )
                    else:
                        last_err = RuntimeError(
                            f"Hongguo API trả về rỗng ({path}). Kiểm tra lại Cookie / device_id hoặc thử cập nhật phiên mới."
                        )
                    if not has_custom_dev:
                        self._rotate_device()
                else:
                    data = resp.json()
                    if data.get("code") not in (0, None) and data.get("Code") not in (0, None):
                        msg = data.get("message") or data.get("Message") or str(data)
                        last_err = RuntimeError(f"Hongguo API lỗi: {msg}")
                        if not has_custom_dev and ("ANONYMOUS" in str(msg).upper() or "LIMIT" in str(msg).upper()):
                            self._rotate_device()
                    else:
                        return data
            except Exception as exc:
                last_err = exc
            if attempt < retries - 1:
                time.sleep(1.5 * (attempt + 1))
        raise last_err or RuntimeError(f"Hongguo API thất bại: {path}")

    def parse_episode_url(self, url: str) -> Optional[Dict[str, Any]]:
        """Parse internal hongguo://{series_id}/{vid}?index=N&series=... or player URL."""
        t = self.extract_canonical_token(url)
        if t.lower().startswith("hongguo://"):
            parsed = urlparse(t)
            series_id = parsed.netloc.strip()
            vid = parsed.path.strip("/")
            qs = parse_qs(parsed.query)
            idx = int(qs.get("index", ["1"])[0]) if qs.get("index") else 1
            series_title = unquote(qs.get("series", [""])[0]) if qs.get("series") else ""
            ep_title = unquote(qs.get("title", [""])[0]) if qs.get("title") else ""
            if series_id.isdigit() and vid.isdigit():
                return {
                    "series_id": series_id,
                    "vid": vid,
                    "vid_index": idx,
                    "series_title": series_title,
                    "ep_title": ep_title,
                }
            return None

        m = re.search(r"novelquickapp\.com/player/(\d+)/(\d+)", t)
        if m:
            return {
                "series_id": m.group(1),
                "vid": m.group(2),
                "vid_index": 1,
                "series_title": "",
                "ep_title": "",
            }
        return None

    def resolve_series_id(self, share_url: str) -> str:
        t = self.extract_canonical_token(share_url)
        if t.isdigit():
            return t
        if t.lower().startswith("hongguo://"):
            sid = urlparse(t).netloc.strip()
            if sid.isdigit():
                return sid

        m = re.search(r"novelquickapp\.com/player/(\d+)", t)
        if m:
            return m.group(1)

        m = re.search(r"(?:video_series_id|series_id)=(\d+)", t)
        if m:
            return m.group(1)

        resp = requests.get(
            t,
            headers={"User-Agent": "Mozilla/5.0 (Linux; Android 12; SM-N9860)"},
            timeout=30,
            allow_redirects=True,
        )
        final_url = resp.url
        m = re.search(r"(?:video_series_id|series_id)=(\d+)", final_url)
        if m:
            return m.group(1)

        m = re.search(r"schemeParams[^&]*", final_url)
        if m:
            raw = unquote(unquote(m.group(0)))
            jm = re.search(r'"(?:video_id|series_id|video_series_id)"\s*:\s*"(\d+)"', raw)
            if jm:
                return jm.group(1)

        text = resp.text
        m = (
            re.search(r"video_series_id=(\d+)", text)
            or re.search(r'"series_id"\s*:\s*"(\d+)"', text)
            or re.search(r'"video_id"\s*:\s*"(\d+)"', text)
        )
        if m:
            return m.group(1)
        raise RuntimeError("Không thể trích xuất series_id từ đường link Hồng Quả.")

    def fetch_episode_list(self, series_id: str) -> Dict[str, Any]:
        j = self._api_call("/novel/player/video_detail/v1/", {"series_id": str(series_id)})
        data = j.get("data", {}) or {}
        vd = data.get("video_data", {}) or {}
        vl = vd.get("video_list", []) or []
        eps: List[Dict[str, Any]] = []
        for item in vl:
            vid = str(item.get("vid") or "").strip()
            if not vid:
                continue
            eps.append(
                {
                    "vid": vid,
                    "vid_index": int(item.get("vid_index", len(eps) + 1)),
                    "title": str(item.get("title") or "").strip(),
                    "duration_sec": int(item.get("duration") or 0),
                }
            )
        eps.sort(key=lambda x: x["vid_index"])
        return {
            "series_id": str(series_id),
            "series_title": str(vd.get("series_title") or f"Hongguo_{series_id}").strip(),
            "cover": str(vd.get("series_cover") or ""),
            "episodes": eps,
        }

    def probe_series(self, raw_input: str, max_items: int = 200) -> List[Dict[str, Any]]:
        ep_direct = self.parse_episode_url(raw_input)
        if ep_direct and raw_input.strip().lower().startswith("hongguo://"):
            title = ep_direct["ep_title"] or f"{ep_direct['series_title'] or 'Hongguo'} - Tập {ep_direct['vid_index']:02d}"
            return [
                {
                    "title": title,
                    "url": raw_input.strip(),
                    "duration_sec": 0,
                    "extractor": "Hongguo",
                    "playlist_title": ep_direct["series_title"] or f"Hongguo {ep_direct['series_id']}",
                    "selected": True,
                }
            ]

        series_id = ep_direct["series_id"] if ep_direct else self.resolve_series_id(raw_input)
        info = self.fetch_episode_list(series_id)
        series_title = info["series_title"]
        items: List[Dict[str, Any]] = []
        for ep in info["episodes"][: max(1, int(max_items))]:
            ep_idx = ep["vid_index"]
            ep_sub = f" - {ep['title']}" if ep["title"] else ""
            display_title = f"{series_title} - Tập {ep_idx:02d}{ep_sub}"
            ep_url = (
                f"hongguo://{series_id}/{ep['vid']}"
                f"?index={ep_idx}&series={quote(series_title)}"
            )
            if ep["title"]:
                ep_url += f"&title={quote(ep['title'])}"
            items.append(
                {
                    "title": display_title,
                    "url": ep_url,
                    "duration_sec": ep.get("duration_sec", 0),
                    "extractor": "Hongguo",
                    "playlist_title": series_title,
                    "selected": True,
                }
            )
        if not items:
            raise RuntimeError("Không tìm thấy tập phim nào trong bộ Hồng Quả này.")
        return items

    def _fetch_web_play_url(self, series_id: str, vid: str) -> Optional[str]:
        page_url = f"https://novelquickapp.com/player/{series_id}/{vid}"
        auth = self._load_user_auth()
        headers = {"User-Agent": WEB_UA, "Referer": "https://novelquickapp.com/"}
        if auth.get("cookie"):
            headers["Cookie"] = auth["cookie"]
        try:
            resp = requests.get(
                page_url,
                headers=headers,
                proxies=self._get_proxies(auth),
                timeout=25,
            )
            text = resp.text
            idx = text.find("video_player_info")
            if idx < 0:
                return None
            seg = text[idx : idx + 8000]
            m = re.search(r'"main_url"\s*:\s*"([^"]+)"', seg)
            if not m:
                return None
            main_url = (
                m.group(1)
                .replace("\\u002f", "/")
                .replace("\\u002F", "/")
                .replace("\\/", "/")
            )
            return main_url if main_url.startswith("http") else None
        except Exception:
            return None

    def _quality_cap(self, quality: str) -> int:
        q = (quality or "1080").strip().lower()
        if q in ("best", "2160", "4k"):
            return 2160
        if q in ("1080", "80", "hd"):
            return 1080
        if q in ("720", "64"):
            return 720
        if q in ("480", "32"):
            return 480
        if q in ("360", "16"):
            return 360
        return 1080

    def _fetch_app_play_url(
        self, series_id: str, vid: str, quality: str = "1080"
    ) -> Optional[Tuple[str, str, str]]:
        """Query signed video_model/v1/ and pick best compatible stream within quality cap."""
        cap = self._quality_cap(quality)
        body = {
            "video_id": str(vid),
            "content_type": 1,
            "biz_param": {"need_all_video_definition": True, "video_platform": 3},
        }
        try:
            j = self._api_call("/novel/player/video_model/v1/", body)
            data = j.get("data", {}) or {}
            vm = data.get("video_model", {})
            if isinstance(vm, str):
                vm = json.loads(vm) if vm else {}
            vl = vm.get("video_list", []) or []

            candidates: List[Tuple[int, int, str, str, str]] = []
            for v in vl:
                meta = v.get("video_meta", {}) or {}
                codec = str(meta.get("codec_type", "")).lower()
                if codec == "bytevc2":
                    continue
                main_url = str(v.get("main_url") or "").strip()
                if not main_url:
                    continue
                defn = str(meta.get("definition") or "")
                dm = re.search(r"(\d+)", defn)
                p = int(dm.group(1)) if dm else 0
                w = int(meta.get("vwidth") or 0)
                h = int(meta.get("vheight") or 0)
                short_side = min(w, h) if (w and h) else p
                eff_p = p or short_side
                enc = v.get("encrypt_info", {}) or {}
                spade_a = str(enc.get("spade_a") or "")
                # Prefer streams <= cap; highest resolution first; slight bonus for H.264/avc compatibility
                within_cap = 1 if (eff_p <= cap or cap >= 2160) else 0
                codec_bonus = 1 if codec in ("h264", "avc", "avc1") else 0
                score = eff_p * 1_000_000 + (w * h) + codec_bonus * 10
                candidates.append((within_cap, score, main_url, spade_a, defn or f"{eff_p}p"))

            if not candidates:
                return None
            candidates.sort(key=lambda x: (x[0], x[1]), reverse=True)
            best = candidates[0]
            return best[2], best[3], best[4]
        except Exception:
            return None

    def fetch_play_url(
        self, series_id: str, vid: str, quality: str = "1080"
    ) -> Tuple[Optional[str], Optional[str], bool, str]:
        """
        Resolve best playback URL for an episode.
        Prefers signed App API (full HD/1080p definitions) when pycryptodome is available,
        and falls back seamlessly to Web player direct unencrypted stream.
        """
        if AES is not None:
            app_res = self._fetch_app_play_url(series_id, vid, quality=quality)
            if app_res and app_res[0]:
                main_url, spade_a, defn = app_res
                return main_url, (spade_a or None), bool(spade_a), defn

        web_url = self._fetch_web_play_url(series_id, vid)
        if web_url:
            return web_url, None, False, "web"

        if AES is None:
            app_res = self._fetch_app_play_url(series_id, vid, quality=quality)
            if app_res and app_res[0]:
                main_url, spade_a, defn = app_res
                if spade_a:
                    raise RuntimeError(
                        "Luồng HD Hồng Quả được mã hóa CENC-AES-CTR nhưng thiếu pycryptodome. "
                        "Hãy chạy 'pip install pycryptodome'."
                    )
                return main_url, None, False, defn

        return None, None, False, ""

    def download_episode(
        self,
        raw_url: str,
        output_mp4: Path,
        quality: str = "1080",
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
    ) -> Dict[str, Any]:
        output_mp4 = Path(output_mp4)
        output_mp4.parent.mkdir(parents=True, exist_ok=True)

        if progress_callback:
            progress_callback(4, 100, "🔍 Đang phân tích link Hồng Quả...")

        ep_info = self.parse_episode_url(raw_url)
        if ep_info:
            series_id = ep_info["series_id"]
            vid = ep_info["vid"]
            ep_idx = ep_info["vid_index"]
            series_title = ep_info["series_title"] or f"Hongguo_{series_id}"
            ep_title = ep_info["ep_title"]
        else:
            series_id = self.resolve_series_id(raw_url)
            s_info = self.fetch_episode_list(series_id)
            if not s_info["episodes"]:
                raise RuntimeError("Không tìm thấy tập phim nào trong bộ Hồng Quả.")
            first_ep = s_info["episodes"][0]
            vid = first_ep["vid"]
            ep_idx = first_ep["vid_index"]
            series_title = s_info["series_title"]
            ep_title = first_ep["title"]

        title = f"{series_title} - Tập {ep_idx:02d}" + (f" - {ep_title}" if ep_title else "")

        if progress_callback:
            progress_callback(10, 100, f"📡 Đang lấy luồng chất lượng cao ({quality})...")

        play_url, spade_a, is_encrypted, defn = self.fetch_play_url(series_id, vid, quality=quality)
        if not play_url:
            raise RuntimeError(f"Không lấy được link phát cho {title} (có thể đang bị giới hạn tạm thời).")

        raw_dl_path = output_mp4.with_suffix(".enc.mp4") if is_encrypted else output_mp4
        # IMPORTANT: omit Referer header on ByteDance CDN to avoid HTTP 403
        cdn_headers = {"User-Agent": WEB_UA}

        try:
            def _dl_cb(cur: int, tot: int, msg: str) -> None:
                if progress_callback:
                    pct = 12 + int((cur / max(1, tot)) * (68 if is_encrypted else 84))
                    progress_callback(min(96, pct), 100, msg)

            try:
                parallel_range_download(
                    url=play_url,
                    out_path=raw_dl_path,
                    headers=cdn_headers,
                    num_threads=8,
                    chunk_size=2 * 1024 * 1024,
                    progress_cb=_dl_cb,
                )
            except Exception:
                # Fallback to single-stream download if CDN rejects Range requests
                with requests.get(play_url, headers=cdn_headers, stream=True, timeout=60) as r:
                    r.raise_for_status()
                    total_bytes = int(r.headers.get("content-length") or 0)
                    done_bytes = 0
                    with open(raw_dl_path, "wb") as f:
                        for chunk in r.iter_content(chunk_size=512 * 1024):
                            if not chunk:
                                continue
                            f.write(chunk)
                            done_bytes += len(chunk)
                            if total_bytes > 0:
                                _dl_cb(done_bytes, total_bytes, f"⚡ Đang tải Hồng Quả ({defn})...")

            if is_encrypted and spade_a:
                if progress_callback:
                    progress_callback(84, 100, f"🔓 Đang giải mã CENC-AES-CTR ({defn})...")
                key = derive_key(spade_a)
                if not key:
                    raise RuntimeError("Không dẫn xuất được khóa AES-128 từ spade_a.")
                decrypt_mp4_file(raw_dl_path, output_mp4, key)
                raw_dl_path.unlink(missing_ok=True)

            if not output_mp4.exists() or output_mp4.stat().st_size == 0:
                raise RuntimeError("File video đầu ra bị rỗng sau khi tải/giải mã.")

            if progress_callback:
                progress_callback(100, 100, f"✅ Đã tải xong {title} ({defn})")

            return {
                "title": title,
                "series_title": series_title,
                "series_id": series_id,
                "vid": vid,
                "vid_index": ep_idx,
                "definition": defn,
                "platform": "Hongguo",
                "source_url": raw_url,
                "cues": [],
                "sub_source": "none",
            }
        except Exception:
            if is_encrypted:
                raw_dl_path.unlink(missing_ok=True)
            raise


hongguo_svc = HongguoService()

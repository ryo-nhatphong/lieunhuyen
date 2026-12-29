from concurrent.futures import as_completed
from backend.tab_context import ContextPool as ThreadPoolExecutor
from backend import cancellation,font_manager
import hashlib
import json
import os
import re
import shutil
import subprocess
import textwrap
import threading
import time
import uuid
from pathlib import Path
from typing import Any, Callable, Dict, List, Optional, Tuple
import numpy as np
from PIL import Image, ImageDraw, ImageFont

from backend.config import FFMPEG_EXE, FONTS_DIR
from backend.capcut_service import get_video_dimensions
from backend.hardware_profile import get_active_hardware_profile

_NVENC_AVAILABLE: Optional[bool] = None
_BEST_ENCODER: Optional[str] = None
_ENCODER_CHAIN: Optional[List[str]] = None
_VERIFIED_PROFILES: Dict[str, Dict[str, Any]] = {}
_HWACCEL_MAP: Optional[Dict[str, Optional[str]]] = None
_ENCODER_LOCK = threading.Lock()

# Multi-card & multi-driver H.264 compatibility profiles (tested with their REAL flags).
# Within each GPU vendor family, profiles are ordered from modern/highest-quality -> legacy/universal driver.
_VENDOR_PROFILES: Dict[str, List[Dict[str, Any]]] = {
    "h264_nvenc": [
        {
            "tier": "modern",
            "label": "🚀 Đang kết xuất Video GPU NVIDIA NVENC (p4 · Spatial AQ)",
            "pix_fmt": "yuv420p",
            "max_workers": 3,
            "vbr_flags": ["-preset", "p4", "-rc", "vbr", "-spatial-aq", "1"],
            "cq_flags": ["-preset", "p4", "-rc", "vbr", "-cq", "19", "-b:v", "0", "-spatial-aq", "1"],
        },
        {
            "tier": "compat",
            "label": "🚀 Đang kết xuất Video GPU NVIDIA NVENC (Compat Driver)",
            "pix_fmt": "yuv420p",
            "max_workers": 2,
            "vbr_flags": ["-preset", "fast", "-rc", "vbr"],
            "cq_flags": ["-preset", "fast", "-cq", "20", "-b:v", "0"],
        },
        {
            "tier": "legacy",
            "label": "🚀 Đang kết xuất Video GPU NVIDIA NVENC (Legacy Driver)",
            "pix_fmt": "nv12",
            "max_workers": 1,
            "vbr_flags": [],
            "cq_flags": [],
        },
    ],
    "h264_qsv": [
        {
            "tier": "standard",
            "label": "🚀 Đang kết xuất Video GPU Intel Quick Sync (QSV)",
            "pix_fmt": "nv12",
            "max_workers": 2,
            "vbr_flags": ["-preset", "medium"],
            "cq_flags": ["-preset", "medium", "-global_quality", "20"],
        },
        {
            "tier": "compat",
            "label": "🚀 Đang kết xuất Video GPU Intel Quick Sync (QSV Compat)",
            "pix_fmt": "nv12",
            "max_workers": 1,
            "vbr_flags": [],
            "cq_flags": [],
        },
    ],
    "h264_amf": [
        {
            "tier": "standard",
            "label": "🚀 Đang kết xuất Video GPU AMD AMF",
            "pix_fmt": "nv12",
            "max_workers": 2,
            "vbr_flags": ["-quality", "balanced", "-rc", "vbr_peak"],
            "cq_flags": ["-quality", "balanced", "-rc", "cqp", "-qp_i", "19", "-qp_p", "19"],
        },
        {
            "tier": "compat",
            "label": "🚀 Đang kết xuất Video GPU AMD AMF (Compat Driver)",
            "pix_fmt": "nv12",
            "max_workers": 1,
            "vbr_flags": [],
            "cq_flags": [],
        },
    ],
    "h264_mf": [
        {
            "tier": "standard",
            "label": "🚀 Đang kết xuất Video GPU Windows Media Foundation (MF)",
            "pix_fmt": "nv12",
            "max_workers": 2,
            "vbr_flags": ["-rate_control", "vbr"],
            "cq_flags": ["-rate_control", "quality", "-quality", "80"],
        },
        {
            "tier": "compat",
            "label": "🚀 Đang kết xuất Video GPU Windows Media Foundation (MF Compat)",
            "pix_fmt": "nv12",
            "max_workers": 1,
            "vbr_flags": [],
            "cq_flags": [],
        },
    ],
}

_ENCODER_PRIORITY: Tuple[str, ...] = ("h264_nvenc", "h264_qsv", "h264_amf", "h264_mf")


def _probe_encoder_profile(encoder: str, profile: Dict[str, Any]) -> bool:
    """Verify a hardware encoder + exact driver flags initialize on this machine with a 1-frame null encode."""
    pix_fmt = str(profile.get("pix_fmt") or "nv12")
    extra_flags = list(profile.get("vbr_flags") or [])
    cmd = [
        FFMPEG_EXE, "-y", "-nostdin", "-hide_banner", "-loglevel", "error",
        "-f", "lavfi", "-i", "color=c=black:s=256x144:d=0.04:r=25",
        "-frames:v", "1", "-c:v", encoder,
        *extra_flags,
        "-b:v", "1500k",
        "-pix_fmt", pix_fmt,
        "-f", "null", "-",
    ]
    try:
        proc = cancellation.run(
            cmd,
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=8,
        )
        return proc.returncode == 0
    except cancellation.TaskCancelled:
        raise
    except Exception:
        return False


def _probe_encoder_works(encoder: str) -> bool:
    """Verify whether any compatibility tier of `encoder` initializes cleanly on this machine."""
    profiles = _VENDOR_PROFILES.get(encoder)
    if not profiles:
        return encoder == "libx264"
    for prof in profiles:
        if _probe_encoder_profile(encoder, prof):
            return True
    return False


def _ensure_encoder_discovery() -> List[str]:
    """Probe all compiled GPU encoders & driver tiers once and cache the ranked fallback chain."""
    global _BEST_ENCODER, _NVENC_AVAILABLE, _ENCODER_CHAIN
    if _ENCODER_CHAIN is not None:
        return _ENCODER_CHAIN
    with _ENCODER_LOCK:
        if _ENCODER_CHAIN is not None:
            return _ENCODER_CHAIN
        compiled = ""
        try:
            proc = cancellation.run(
                [FFMPEG_EXE, "-hide_banner", "-encoders"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=10,
            )
            if proc.returncode == 0:
                compiled = proc.stdout or ""
        except cancellation.TaskCancelled:
            raise
        except Exception:
            compiled = ""

        chain: List[str] = []
        for candidate in _ENCODER_PRIORITY:
            if candidate not in compiled:
                continue
            for prof in _VENDOR_PROFILES.get(candidate, []):
                if _probe_encoder_profile(candidate, prof):
                    _VERIFIED_PROFILES[candidate] = prof
                    chain.append(candidate)
                    break

        chain.append("libx264")
        _ENCODER_CHAIN = chain
        _BEST_ENCODER = chain[0]
        _NVENC_AVAILABLE = "h264_nvenc" in _VERIFIED_PROFILES
        return _ENCODER_CHAIN


def detect_best_encoder() -> str:
    """Detect the fastest working H.264 encoder: nvenc > qsv > amf > mf > libx264 (cached)."""
    return _ensure_encoder_discovery()[0]


def get_encoder_fallback_chain(preferred: Optional[str] = None) -> List[str]:
    """Return ordered list of all verified working encoders on this machine, ending in libx264."""
    if preferred == "libx264":
        return ["libx264"]
    chain = list(_ensure_encoder_discovery())
    if preferred and preferred in chain:
        chain.remove(preferred)
        chain.insert(0, preferred)
    return chain


def get_gpu_capabilities() -> Dict[str, Any]:
    """Return diagnostic summary of detected GPU encoders, hwaccel decode, and driver tiers."""
    chain = _ensure_encoder_discovery()
    hw_map = _ensure_hwaccel_discovery()
    return {
        "best_encoder": chain[0],
        "fallback_chain": list(chain),
        "verified_tiers": {k: v.get("tier", "standard") for k, v in _VERIFIED_PROFILES.items()},
        "hwaccel_decode": dict(hw_map),
    }


def _ensure_hwaccel_discovery() -> Dict[str, Optional[str]]:
    """Detect supported FFmpeg hardware decoders (cuda, d3d11va, qsv, dxva2) per encoder family."""
    global _HWACCEL_MAP
    if _HWACCEL_MAP is not None:
        return _HWACCEL_MAP
    with _ENCODER_LOCK:
        if _HWACCEL_MAP is not None:
            return _HWACCEL_MAP
        avail: set = set()
        try:
            proc = cancellation.run(
                [FFMPEG_EXE, "-hide_banner", "-hwaccels"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=8,
            )
            if proc.returncode == 0:
                for ln in (proc.stdout or "").splitlines():
                    tok = ln.strip().lower()
                    if tok and not tok.startswith("hardware"):
                        avail.add(tok)
        except cancellation.TaskCancelled:
            raise
        except Exception:
            pass

        def _pick(prefs: Tuple[str, ...]) -> Optional[str]:
            for p in prefs:
                if p in avail:
                    return p
            return None

        _HWACCEL_MAP = {
            "h264_nvenc": _pick(("cuda", "d3d11va", "dxva2")),
            "h264_qsv": _pick(("qsv", "d3d11va", "dxva2")),
            "h264_amf": _pick(("d3d11va", "dxva2")),
            "h264_mf": _pick(("d3d11va", "dxva2")),
            "libx264": None,
        }
        return _HWACCEL_MAP


def get_hwaccel_decode_args(encoder: str) -> List[str]:
    """Return safe `-hwaccel <acc>` input args for GPU decoding (auto-downloads to CPU filtergraph)."""
    acc = _ensure_hwaccel_discovery().get(encoder)
    if not acc:
        return []
    return ["-hwaccel", acc]


def _compute_adaptive_bitrate(src_kbps: int, vw: int, vh: int, quality_mode: str) -> Tuple[int, int, str]:
    """Compute anti-bloat adaptive (target_kbps, maxrate_kbps, crf_val) scaled to source bitrate."""
    is_hd1080 = max(vw, vh) >= 1080
    custom=re.fullmatch(r'custom_(\d{3,5})_([12]\d)',quality_mode)
    if custom:
        kbps=max(500,min(30000,int(custom[1])))
        return kbps,int(kbps*1.35),str(max(14,min(29,int(custom[2]))))
    if quality_mode == "original_crf16":
        target_kbps = min(8500 if is_hd1080 else 5000, max(2800 if is_hd1080 else 1800, int(src_kbps * 1.25)))
        crf_val = "19"
    elif quality_mode == "fast_long_film":
        target_kbps = min(7500 if is_hd1080 else 4500, max(2500 if is_hd1080 else 1600, int(src_kbps * 1.15)))
        crf_val = "18"
    else:
        target_kbps = min(6000 if is_hd1080 else 3800, max(2200 if is_hd1080 else 1400, int(src_kbps * 1.15)))
        crf_val = "21"
    return target_kbps, int(target_kbps * 1.35), crf_val


def has_nvenc() -> bool:
    """Detect whether ffmpeg has a working h264_nvenc GPU encoder (cached)."""
    _ensure_encoder_discovery()
    return bool(_NVENC_AVAILABLE)


def build_video_encoder_args(
    encoder: str,
    target_kbps: int = 5000,
    maxrate_kbps: int = 6750,
    crf_val: str = "19",
    gop: int = 60,
    cq_mode: bool = False,
    cpu_preset: str = "veryfast",
) -> Tuple[List[str], str]:
    """Return (ffmpeg_video_codec_args, human_label) using the verified driver-compatible profile."""
    g = str(max(24, int(gop)))
    if encoder in _VENDOR_PROFILES:
        prof = _VERIFIED_PROFILES.get(encoder) or _VENDOR_PROFILES[encoder][-1]
        pix_fmt = str(prof.get("pix_fmt") or "nv12")
        label = str(prof.get("label") or f"🚀 Đang kết xuất Video GPU ({encoder})")
        if cq_mode and prof.get("cq_flags"):
            args = ["-c:v", encoder, *prof["cq_flags"], "-g", g, "-pix_fmt", pix_fmt]
        else:
            args = [
                "-c:v", encoder,
                *prof.get("vbr_flags", []),
                "-b:v", f"{target_kbps}k",
                "-maxrate", f"{maxrate_kbps}k",
                "-bufsize", f"{maxrate_kbps * 2}k",
                "-g", g,
                "-pix_fmt", pix_fmt,
            ]
        return args, label

    eff_preset = cpu_preset if cpu_preset in ("ultrafast", "superfast", "veryfast", "faster", "fast", "medium") else "veryfast"
    args = [
        "-c:v", "libx264", "-preset", eff_preset, "-crf", crf_val,
        "-maxrate", f"{maxrate_kbps}k", "-bufsize", f"{maxrate_kbps * 2}k",
        "-g", g, "-pix_fmt", "yuv420p",
    ]
    return args, f"🎬 Đang kết xuất Video CPU (CRF {crf_val} {eff_preset})"


def _probe_video_fps(video_path: Path) -> str:
    """Read source video FPS via FFmpeg probe (clamped to 15..60fps, fallback '30')."""
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-hide_banner", "-i", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=10,
        )
        m = re.search(r"(\d+(?:\.\d+)?)\s*fps\b", proc.stderr or "")
        if m:
            val = float(m.group(1))
            if 15.0 <= val <= 60.0:
                return f"{val:.3f}".rstrip("0").rstrip(".")
    except cancellation.TaskCancelled:
        raise
    except Exception:
        pass
    return "30"

WINDOWS_FONT_CANDIDATES: Dict[str, List[str]] = {
    "Arial": ["C:/Windows/Fonts/arialbd.ttf", "C:/Windows/Fonts/arial.ttf"],
    "Segoe UI": ["C:/Windows/Fonts/segoeuib.ttf", "C:/Windows/Fonts/segoeui.ttf"],
    "Tahoma": ["C:/Windows/Fonts/tahomabd.ttf", "C:/Windows/Fonts/tahoma.ttf"],
    "Times New Roman": ["C:/Windows/Fonts/timesbd.ttf", "C:/Windows/Fonts/times.ttf"],
    "Verdana": ["C:/Windows/Fonts/verdanab.ttf", "C:/Windows/Fonts/verdana.ttf"],
    "Trebuchet MS": ["C:/Windows/Fonts/trebucbd.ttf", "C:/Windows/Fonts/trebuc.ttf"],
    "Impact": ["C:/Windows/Fonts/impact.ttf", "C:/Windows/Fonts/arialbd.ttf"],
    "Microsoft YaHei": ["C:/Windows/Fonts/msyhbd.ttc", "C:/Windows/Fonts/msyh.ttc", "C:/Windows/Fonts/arialbd.ttf"],
}


_FONT_CACHE: Dict[Tuple[str, int, int, bool], Any] = {}


def _ass_filter_arg(ass_filename: str) -> str:
    has_custom_fonts = FONTS_DIR.exists() and (any(FONTS_DIR.glob("*.ttf")) or any(FONTS_DIR.glob("*.otf")))
    if has_custom_fonts:
        fdir = FONTS_DIR.resolve().as_posix().replace(":", r"\:").replace("'", r"\'")
        return f"ass={ass_filename}:fontsdir='{fdir}'"
    return f"ass={ass_filename}"


def resolve_font(font_family: str, size: int, weight=400, italic=False) -> ImageFont.FreeTypeFont:
    cache_key = (font_family or "Segoe UI", int(size),weight,italic)
    cached = _FONT_CACHE.get(cache_key)
    if cached is not None:
        return cached
    fam = (font_family or "Segoe UI").strip()
    match = font_manager.pick(fam,weight=weight,italic=italic)
    matched_custom = [match] if match else []
    paths = [str(p) for p in matched_custom] + WINDOWS_FONT_CANDIDATES.get(
        fam, WINDOWS_FONT_CANDIDATES["Segoe UI"]
    )
    if FONTS_DIR.exists():
        paths.append(str(FONTS_DIR/"BeVietnamPro-Regular.ttf"))
    for p in paths:
        if Path(p).exists():
            try:
                fnt = ImageFont.truetype(p, size=size)
                _FONT_CACHE[cache_key] = fnt
                return fnt
            except cancellation.TaskCancelled:
                raise
            except Exception:
                continue
    fnt = ImageFont.load_default()
    _FONT_CACHE[cache_key] = fnt
    return fnt


def hex_to_rgba(hex_color: str, alpha: float = 1.0) -> Tuple[int, int, int, int]:
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        return (255, 255, 255, int(alpha * 255))
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    return (r, g, b, max(0, min(255, int(round(alpha * 255)))))


def hex_to_ass_color(hex_color: str, opacity: float = 1.0) -> str:
    """Convert #RRGGBB + opacity (1.0=opaque, 0.0=transparent) to ASS &HAABBGGRR format."""
    h = (hex_color or "#FFFFFF").lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    if len(h) != 6:
        h = "FFFFFF"
    r, g, b = int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)
    ass_alpha = max(0, min(255, int(round((1.0 - max(0.0, min(1.0, opacity))) * 255))))
    return f"&H{ass_alpha:02X}{b:02X}{g:02X}{r:02X}"


def hex_to_ass_bgr_and_alpha(hex_color: str, opacity: float = 1.0) -> Tuple[str, str]:
    """Return separate inline ASS tags: (&HBBGGRR&, &HAA&) for \\1c/\\1a, \\3c/\\3a, \\4c/\\4a."""
    full = hex_to_ass_color(hex_color, opacity)
    return f"&H{full[4:]}&", f"&H{full[2:4]}&"


def _escape_ass_text(text: str) -> str:
    return (text or "").replace("{", "\\{").replace("}", "\\}").replace("\n", "\\N")


def _wrap_ass_lines(
    text: str,
    font_family: str,
    px_size: int,
    max_width_px: float,
    letter_spacing: float = 0.0,
    weight=400, italic=False,
) -> List[str]:
    """Wrap long subtitle lines (including unspaced CJK) using real Pillow font metrics."""
    pil_font = resolve_font(font_family, px_size,weight,italic)

    def _measure(s: str) -> float:
        try:
            bbox = pil_font.getbbox(s)
            w = float(bbox[2] - bbox[0])
        except cancellation.TaskCancelled:
            raise
        except Exception:
            w = float(len(s)) * px_size * 0.56
        if letter_spacing and len(s) > 1:
            w += letter_spacing * (len(s) - 1)
        return w

    out_lines: List[str] = []
    for raw_line in (text or "").splitlines():
        raw_line = raw_line.strip()
        if not raw_line:
            continue
        words = raw_line.split(" ")
        cur = ""
        for w in words:
            cand = f"{cur} {w}".strip() if cur else w
            if _measure(cand) <= max_width_px:
                cur = cand
            else:
                if cur:
                    out_lines.append(cur)
                    cur = ""
                if _measure(w) > max_width_px:
                    seg = ""
                    for ch in w:
                        if seg and _measure(seg + ch) > max_width_px:
                            out_lines.append(seg)
                            seg = ch
                        else:
                            seg += ch
                    cur = seg
                else:
                    cur = w
        if cur:
            out_lines.append(cur)
    return out_lines or [text.strip()]


def ms_to_ass_time(ms: int) -> str:
    total_cs = max(0, int(round(ms / 10.0)))
    cs = total_cs % 100
    total_s = total_cs // 100
    s = total_s % 60
    total_m = total_s // 60
    m = total_m % 60
    h = total_m // 60
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def _ass_rounded_rect_path(w: float, h: float, r: float) -> str:
    """Build an ASS \\p1 Bezier path for a rounded rectangle of size w x h."""
    r = max(0.0, min(r, w / 2.0, h / 2.0))
    if r <= 0.5:
        return f"m 0 0 l {w:.1f} 0 {w:.1f} {h:.1f} 0 {h:.1f}"
    k = 0.55228475 * r
    return (
        f"m {r:.1f} 0 "
        f"l {w - r:.1f} 0 "
        f"b {w - r + k:.1f} 0 {w:.1f} {r - k:.1f} {w:.1f} {r:.1f} "
        f"l {w:.1f} {h - r:.1f} "
        f"b {w:.1f} {h - r + k:.1f} {w - r + k:.1f} {h:.1f} {w - r:.1f} {h:.1f} "
        f"l {r:.1f} {h:.1f} "
        f"b {r - k:.1f} {h:.1f} 0 {h - r + k:.1f} 0 {h - r:.1f} "
        f"l 0 {r:.1f} "
        f"b 0 {r - k:.1f} {r - k:.1f} 0 {r:.1f} 0"
    )


def _estimate_ass_text_box(
    lines: List[str],
    font_family: str,
    px_size: int,
    letter_spacing: float,
    line_height: float,
    sec_lines: Optional[List[str]] = None,
    sec_px_size: int = 16,
    weight=400, italic=False,
) -> Tuple[float, float]:
    """Estimate rendered text block width and height in PlayRes pixels using real Pillow metrics."""
    pil_font = resolve_font(font_family, px_size,weight,italic)
    max_w = 0.0
    for ln in lines:
        try:
            bbox = pil_font.getbbox(ln)
            w = float(bbox[2] - bbox[0])
        except cancellation.TaskCancelled:
            raise
        except Exception:
            w = float(len(ln)) * px_size * 0.56
        if letter_spacing and len(ln) > 1:
            w += letter_spacing * (len(ln) - 1)
        max_w = max(max_w, w)

    total_h = len(lines) * (px_size * line_height)
    if sec_lines:
        sec_font = resolve_font(font_family, sec_px_size,weight,italic)
        for ln in sec_lines:
            try:
                bbox = sec_font.getbbox(ln)
                w = float(bbox[2] - bbox[0])
            except cancellation.TaskCancelled:
                raise
            except Exception:
                w = float(len(ln)) * sec_px_size * 0.56
            if letter_spacing and len(ln) > 1:
                w += letter_spacing * (len(ln) - 1)
            max_w = max(max_w, w)
        total_h += len(sec_lines) * (sec_px_size * line_height) + px_size * 0.15

    return max(20.0, max_w), max(16.0, total_h)


def write_ass_subtitles_for_long_video(
    ass_path: Path,
    cues: List[Dict[str, Any]],
    style: Dict[str, Any],
    vw: int,
    vh: int,
    offset_ms: int = 0,
) -> Path:
    """
    Generate a SubStation Alpha (.ass) file supporting CapCut-style typography,
    per-cue style_override, Hex->ABGR color conversion, and \\p1 rounded-corner boxes.
    """
    scale_factor = max(0.45, vh / 1080.0) if vw >= vh else max(0.5, vw / 1080.0)

    def _normalize_style_dict(raw: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        if not raw:
            return {}
        d = dict(raw)
        alias_map = {
            "displayMode": "display_mode",
            "fontFamily": "font_family",
            "fontSize": "font_size_pct",
            "fontWeight": "font_weight",
            "textTransform": "text_transform",
            "letterSpacing": "letter_spacing",
            "lineHeight": "line_height",
            "textAlign": "text_align",
            "color": "text_color",
            "secondaryColor": "secondary_color",
            "strokeEnabled": "stroke_enabled",
            "strokeColor": "stroke_color",
            "strokeWidth": "stroke_width",
            "bgEnabled": "bg_enabled",
            "bgColor": "bg_color",
            "bgOpacity": "bg_opacity",
            "bgPaddingX": "bg_padding_x",
            "bgPaddingY": "bg_padding_y",
            "bgBorderRadius": "bg_border_radius",
            "shadowEnabled": "shadow_enabled",
            "shadowColor": "shadow_color",
            "shadowOpacity": "shadow_opacity",
            "shadowBlur": "shadow_blur",
            "shadowOffsetX": "shadow_offset_x",
            "shadowOffsetY": "shadow_offset_y",
            "posX": "pos_x_pct",
            "posY": "pos_y_pct",
        }
        for camel, snake in alias_map.items():
            if camel in d and d[camel] is not None:
                d[snake] = d[camel]
        for op_key in ("opacity", "bg_opacity", "shadow_opacity"):
            if op_key in d and d[op_key] is not None:
                val = float(d[op_key])
                d[op_key] = val / 100.0 if val > 1.0 else val
        return d

    def _resolve_style(base: Dict[str, Any], override: Optional[Dict[str, Any]]) -> Dict[str, Any]:
        norm_base = _normalize_style_dict(base)
        if not override:
            return norm_base
        norm_ov = _normalize_style_dict(override)
        merged = dict(norm_base)
        for k, v in norm_ov.items():
            if v is not None:
                merged[k] = v
        return merged

    style = _resolve_style(style, None)

    def _px_font_for(st: Dict[str, Any]) -> int:
        if "font_size_pct" in st and st["font_size_pct"] is not None:
            raw = (float(st["font_size_pct"]) / 100.0) * vh
        else:
            raw = float(st.get("font_size", 44)) * scale_factor
        return max(14, int(round(raw * float(st.get("scale", 1.0)))))

    def_font = style.get("font_family", "Segoe UI")
    def_px = _px_font_for(style)
    def_prim = hex_to_ass_color(style.get("text_color", "#FFFFFF"), float(style.get("opacity", 1.0)))
    def_out = hex_to_ass_color(style.get("stroke_color", "#000000"), float(style.get("opacity", 1.0)))
    def_shad = hex_to_ass_color(style.get("shadow_color", "#000000"), float(style.get("shadow_opacity", 0.65)))
    def_bold = -1 if style.get("font_weight", "bold") == "bold" else 0
    def_italic = -1 if style.get("italic") else 0
    def_under = -1 if style.get("underline") else 0
    def_bord = max(0.0, float(style.get("stroke_width", 3)) * scale_factor) if style.get("stroke_enabled", True) else 0.0
    def_shad_d = max(0.0, float(style.get("shadow_blur", 4)) * 0.35 * scale_factor) if style.get("shadow_enabled", True) else 0.0

    header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {vw}
PlayResY: {vh}
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{def_font},{def_px},{def_prim},{def_prim},{def_out},{def_shad},{def_bold},{def_italic},{def_under},0,100,100,0,0,1,{def_bord:.1f},{def_shad_d:.1f},5,30,30,30,1
Style: BgBox,Arial,20,&H00000000,&H00000000,&H00000000,&H00000000,0,0,0,0,100,100,0,0,1,0,0,7,0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events: List[str] = []
    for c in cues:
        s_ms = max(0, int(c.get("start_ms", 0)) - offset_ms)
        e_ms = max(s_ms + 100, int(c.get("end_ms", 0)) - offset_ms)
        st = _resolve_style(style, c.get("style_override"))
        display_mode = st.get("display_mode", "vi")
        if display_mode == "hidden":
            continue

        vi_txt = (c.get("translated_text") or "").strip()
        zh_txt = (c.get("source_text") or "").strip()
        if display_mode == "vi":
            main_t, sec_t = (vi_txt or zh_txt), ""
        elif display_mode == "bilingual":
            main_t, sec_t = (vi_txt or zh_txt), (zh_txt if vi_txt else "")
        else:
            main_t, sec_t = (zh_txt or vi_txt), ""

        if not main_t:
            continue

        if st.get("text_transform") == "uppercase":
            main_t = main_t.upper()
            if sec_t:
                sec_t = sec_t.upper()

        font_family = st.get("font_family", "Segoe UI")
        px_size = _px_font_for(st)
        sec_px_size = max(12, int(round(px_size * 0.78)))
        text_op = float(st.get("opacity", 1.0))
        prim_bgr, prim_a = hex_to_ass_bgr_and_alpha(st.get("text_color", "#FFFFFF"), text_op)
        sec_bgr, _ = hex_to_ass_bgr_and_alpha(st.get("secondary_color", "#FFD54F"), text_op)
        out_bgr, out_a = hex_to_ass_bgr_and_alpha(st.get("stroke_color", "#000000"), text_op)
        shad_bgr, shad_a = hex_to_ass_bgr_and_alpha(
            st.get("shadow_color", "#000000"), float(st.get("shadow_opacity", 0.65)) * text_op
        )

        raw_weight = str(st.get("font_weight","bold"))
        weight = int(raw_weight) if re.fullmatch("[1-9]00",raw_weight) else (700 if raw_weight=="bold" else 400)
        bold_tag = {400:0,700:1}.get(weight,weight)
        italic_tag = 1 if st.get("italic") else 0
        under_tag = 1 if st.get("underline") else 0
        spacing = float(st.get("letter_spacing", 0.0)) * scale_factor
        line_h = float(st.get("line_height", 1.25))
        cue_scale = float(st.get("scale", 1.0))
        stroke_w = (
            max(0.0, float(st.get("stroke_width", 3)) * scale_factor * cue_scale)
            if st.get("stroke_enabled", True)
            else 0.0
        )
        sec_stroke_w = stroke_w * 0.78
        shadow_enabled = bool(st.get("shadow_enabled", True))
        if shadow_enabled:
            shad_x = float(st.get("shadow_offset_x", 2.0)) * scale_factor * cue_scale
            shad_y = float(st.get("shadow_offset_y", 2.0)) * scale_factor * cue_scale
            shad_blur = max(0.0, min(3.0, float(st.get("shadow_blur", 4.0)) * 0.15 * scale_factor))
            shad_tags = f"\\xshad{shad_x:.1f}\\yshad{shad_y:.1f}" + (f"\\blur{shad_blur:.1f}" if shad_blur > 0.1 else "")
        else:
            shad_tags = "\\xshad0\\yshad0\\shad0"

        align_mode = st.get("text_align", "center")
        an_code = 4 if align_mode == "left" else (6 if align_mode == "right" else 5)
        pos_x = int(round((float(st.get("pos_x_pct", 50.0)) / 100.0) * vw))
        pos_y = int(round((float(st.get("pos_y_pct", 84.0)) / 100.0) * vh))

        start_str = ms_to_ass_time(s_ms)
        end_str = ms_to_ass_time(e_ms)

        max_text_w = max(120.0, vw * 0.88)
        main_lines = _wrap_ass_lines(main_t, font_family, px_size, max_text_w, spacing, weight, bool(italic_tag))
        sec_lines = _wrap_ass_lines(sec_t, font_family, sec_px_size, max_text_w, spacing, weight, bool(italic_tag)) if sec_t else []

        # Layer 0: Optional rounded-corner background box via ASS \p1 vector drawing (OFF by default)
        bg_enabled = bool(st.get("bg_enabled", False))
        bg_opacity = float(st.get("bg_opacity", 0.0))
        if bg_enabled and bg_opacity > 0.01:
            text_w, text_h = _estimate_ass_text_box(
                main_lines, font_family, px_size, spacing, line_h, sec_lines, sec_px_size, weight, bool(italic_tag)
            )
            pad_x = float(st.get("bg_padding_x", 16)) * scale_factor * float(st.get("scale", 1.0))
            pad_y = float(st.get("bg_padding_y", 8)) * scale_factor * float(st.get("scale", 1.0))
            radius = float(st.get("bg_border_radius", 10)) * scale_factor * float(st.get("scale", 1.0))
            box_w = min(float(vw - 8), text_w + pad_x * 2.0)
            box_h = text_h + pad_y * 2.0
            if align_mode == "left":
                box_left = float(pos_x) - pad_x
            elif align_mode == "right":
                box_left = float(pos_x) - box_w + pad_x
            else:
                box_left = float(pos_x) - box_w / 2.0
            box_left = max(4.0, min(float(vw) - box_w - 4.0, box_left))
            box_top = float(pos_y) - box_h / 2.0

            bg_bgr, bg_alpha = hex_to_ass_bgr_and_alpha(st.get("bg_color", "#090D16"), bg_opacity)
            path_cmd = _ass_rounded_rect_path(box_w, box_h, radius)
            events.append(
                f"Dialogue: 0,{start_str},{end_str},BgBox,,0,0,0,,"
                f"{{\\an7\\pos({box_left:.1f},{box_top:.1f})\\1c{bg_bgr}\\1a{bg_alpha}\\bord0\\shad0\\p1}}{path_cmd}{{\\p0}}"
            )

        # Layer 1: Styled Subtitle Text (per-line positioned to honor exact line_height/Leading)
        line_step = px_size * line_h
        sec_line_step = sec_px_size * line_h
        total_block_h = len(main_lines) * line_step + (
            len(sec_lines) * sec_line_step + px_size * 0.15 if sec_lines else 0.0
        )
        cur_y = float(pos_y) - total_block_h / 2.0 + line_step / 2.0
        base_tags_tpl = (
            f"\\an{an_code}"
            f"\\fn{font_family}\\b{bold_tag}\\i{italic_tag}\\u{under_tag}"
            f"\\fsp{spacing:.1f}\\3c{out_bgr}\\3a{out_a}\\4c{shad_bgr}\\4a{shad_a}"
            f"{shad_tags}"
        )
        for ln in main_lines:
            ly = int(round(cur_y))
            tags = f"{base_tags_tpl}\\pos({pos_x},{ly})\\fs{px_size}\\bord{stroke_w:.1f}\\1c{prim_bgr}\\1a{prim_a}"
            events.append(
                f"Dialogue: 1,{start_str},{end_str},Default,,0,0,0,,{{{tags}}}{_escape_ass_text(ln)}"
            )
            cur_y += line_step
        if sec_lines:
            cur_y = cur_y - line_step / 2.0 + px_size * 0.15 + sec_line_step / 2.0
            for ln in sec_lines:
                ly = int(round(cur_y))
                tags = f"{base_tags_tpl}\\pos({pos_x},{ly})\\fs{sec_px_size}\\bord{sec_stroke_w:.1f}\\1c{sec_bgr}\\1a{prim_a}"
                events.append(
                    f"Dialogue: 1,{start_str},{end_str},Default,,0,0,0,,{{{tags}}}{_escape_ass_text(ln)}"
                )
                cur_y += sec_line_step

    ass_path.write_text(header + "\n".join(events) + "\n", encoding="utf-8-sig")
    return ass_path


def render_subtitle_card_png(
    out_png: Path,
    video_w: int,
    video_h: int,
    main_text: str,
    secondary_text: str,
    style: Dict[str, Any],
) -> Tuple[int, int]:
    """Render a transparent PNG subtitle banner for short clips (< 30 cues)."""
    font_family = style.get("font_family", "Segoe UI")
    base_size = int(style.get("font_size", 46))
    scale_factor = max(0.45, video_h / 1080.0) if video_w >= video_h else max(0.5, video_w / 1080.0)
    px_size = max(18, int(round(base_size * scale_factor)))
    sec_px_size = max(14, int(round(px_size * 0.68)))

    font_main = resolve_font(font_family, px_size)
    font_sec = resolve_font("Microsoft YaHei", sec_px_size)

    text_color = hex_to_rgba(style.get("text_color", "#FFFFFF"), 1.0)
    sec_color = hex_to_rgba(style.get("secondary_color", "#FFD54F"), 0.95)
    stroke_color = hex_to_rgba(style.get("stroke_color", "#000000"), 1.0)
    stroke_width = max(0, int(round(float(style.get("stroke_width", 3)) * scale_factor)))
    shadow_opacity = float(style.get("shadow_opacity", 0.65))
    bg_enabled = bool(style.get("bg_enabled", style.get("bgEnabled", False)))
    bg_opacity = float(style.get("bg_opacity", 0.0)) if bg_enabled else 0.0
    bg_color = hex_to_rgba(style.get("bg_color", "#000000"), bg_opacity)

    max_box_w = int(video_w * 0.88)
    avg_char_w = max(8, int(px_size * 0.52))
    max_chars_per_line = max(14, int(max_box_w / avg_char_w))
    wrapped_main = []
    for raw_line in (main_text or "").splitlines():
        wrapped_main.extend(textwrap.wrap(raw_line, width=max_chars_per_line) or [""])

    dummy = Image.new("RGBA", (10, 10), (0, 0, 0, 0))
    d_draw = ImageDraw.Draw(dummy)

    line_bboxes = []
    max_w = 0
    total_h = 0
    line_gap = max(4, int(px_size * 0.18))

    for line in wrapped_main:
        bbox = d_draw.textbbox((0, 0), line, font=font_main, stroke_width=stroke_width)
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        line_bboxes.append((line, w, h, font_main, text_color))
        max_w = max(max_w, w)
        total_h += h + line_gap

    if secondary_text:
        bbox = d_draw.textbbox((0, 0), secondary_text, font=font_sec, stroke_width=max(1, stroke_width - 1))
        w = bbox[2] - bbox[0]
        h = bbox[3] - bbox[1]
        line_bboxes.append((secondary_text, w, h, font_sec, sec_color))
        max_w = max(max_w, w)
        total_h += h + line_gap

    pad_x = max(16, int(px_size * 0.55))
    pad_y = max(10, int(px_size * 0.35))
    card_w = min(video_w, max_w + pad_x * 2 + stroke_width * 2 + 8)
    card_h = min(video_h, total_h + pad_y * 2 + stroke_width * 2 + 4)

    card = Image.new("RGBA", (card_w, card_h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(card)

    if bg_opacity > 0.02:
        radius = max(8, int(px_size * 0.28))
        draw.rounded_rectangle([(2, 2), (card_w - 3, card_h - 3)], radius=radius, fill=bg_color)

    cur_y = pad_y
    shadow_offset = max(2, int(px_size * 0.06))
    for text_str, w, h, fnt, col in line_bboxes:
        cur_x = (card_w - w) // 2
        sw = stroke_width if fnt == font_main else max(1, stroke_width - 1)
        if shadow_opacity > 0.05:
            draw.text(
                (cur_x + shadow_offset, cur_y + shadow_offset),
                text_str,
                font=fnt,
                fill=(0, 0, 0, int(shadow_opacity * 255)),
                stroke_width=sw,
                stroke_fill=(0, 0, 0, int(shadow_opacity * 255)),
            )
        draw.text(
            (cur_x, cur_y),
            text_str,
            font=fnt,
            fill=col,
            stroke_width=sw,
            stroke_fill=stroke_color if sw > 0 else None,
        )
        cur_y += h + line_gap

    out_png.parent.mkdir(parents=True, exist_ok=True)
    card.save(out_png, "PNG")

    x_pct = float(style.get("pos_x_pct", 50.0))
    y_pct = float(style.get("pos_y_pct", 84.0))
    center_x = int(round((x_pct / 100.0) * video_w))
    center_y = int(round((y_pct / 100.0) * video_h))
    top_left_x = max(0, min(video_w - card_w, center_x - card_w // 2))
    top_left_y = max(0, min(video_h - card_h, center_y - card_h // 2))
    return top_left_x, top_left_y


def _video_has_audio_stream(video_path: Path) -> bool:
    """Return True if the source video container has at least one audio stream."""
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-i", str(video_path)],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=15,
        )
        return "Audio:" in (proc.stderr or "")
    except cancellation.TaskCancelled:
        raise
    except Exception:
        return True


def _run_ffmpeg_with_progress(
    cmd: List[str],
    cwd: Path,
    total_dur_sec: float,
    progress_callback: Optional[Callable[[int, int, str], None]],
    stage_label: str = "Đang kết xuất video chất lượng gốc...",
    base_pct: int = 20,
    span_pct: int = 78,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> None:
    full_cmd = [cmd[0], "-nostdin", "-progress", "pipe:1", "-nostats", *cmd[1:]]
    popen_kw: Dict[str, Any] = {
        "cwd": str(cwd),
        "stdin": subprocess.DEVNULL,
        "stdout": subprocess.PIPE,
        "stderr": subprocess.PIPE,
        "text": True,
        "encoding": "utf-8",
        "errors": "replace",
    }
    if os.name == "nt":
        popen_kw["creationflags"] = subprocess.CREATE_NO_WINDOW
    proc = subprocess.Popen(full_cmd, **popen_kw)
    stderr_chunks: List[str] = []

    def _drain_stderr() -> None:
        if proc.stderr:
            try:
                for err_line in proc.stderr:
                    stderr_chunks.append(err_line)
                    if len(stderr_chunks) > 80:
                        stderr_chunks.pop(0)
            except cancellation.TaskCancelled:
                raise
            except Exception:
                pass

    err_thread = threading.Thread(target=_drain_stderr, daemon=True)
    err_thread.start()

    assert proc.stdout is not None
    effective_check = cancel_check or cancellation.CHECK.get()
    stopped, cancelled, monitor = cancellation.watchdog(proc, effective_check)
    try:
        for line in proc.stdout:
            cancellation.check_cancelled(effective_check)
            line = line.strip()
            if line.startswith(('out_time_us=', 'out_time_ms=')):
                try:
                    cur_s = max(0.0, int(line.split('=', 1)[1]) / 1_000_000.0)
                except ValueError:
                    continue
                ratio = min(1.0, cur_s / max(.5, total_dur_sec))
                pct = min(99, base_pct + int(round(ratio * span_pct)))
                if progress_callback:
                    progress_callback(pct, 100, f'{stage_label} ({cur_s:.1f}s / {total_dur_sec:.1f}s - {pct}%)')
        ret = proc.wait()
        if cancelled.is_set(): raise cancellation.TaskCancelled('Đã hủy xuất video.')
        cancellation.check_cancelled(effective_check)
        if ret: raise RuntimeError('Lỗi xuất video FFmpeg: ' + ''.join(stderr_chunks)[-600:])
    finally:
        stopped.set()
        cancellation.terminate_tree(proc)
        monitor.join(timeout=6)
        err_thread.join(timeout=2)
        proc.stdout.close()
        if proc.stderr: proc.stderr.close()


def _merge_ducking_intervals(
    intervals: List[Tuple[float, float]], gap_tolerance: float = 0.35
) -> List[Tuple[float, float]]:
    """Merge contiguous or overlapping dialogue intervals so auto-ducking is smooth and compact."""
    if not intervals:
        return []
    sorted_int = sorted(intervals, key=lambda x: x[0])
    merged = [sorted_int[0]]
    for cur_s, cur_e in sorted_int[1:]:
        prev_s, prev_e = merged[-1]
        if cur_s <= prev_e + gap_tolerance:
            merged[-1] = (prev_s, max(prev_e, cur_e))
        else:
            merged.append((cur_s, cur_e))
    return merged


def _decode_tts_pcm(tts_abs: Path, volume: float, playback_rate: float = 1.0) -> np.ndarray:
    # Fast zero-subprocess path for 24kHz mono s16le WAV files at 1.0x playback rate
    if tts_abs.suffix.lower() == ".wav" and abs(playback_rate - 1.0) <= 0.01:
        try:
            import wave
            with wave.open(str(tts_abs), "rb") as wf:
                if wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 24000:
                    raw = wf.readframes(wf.getnframes())
                    if raw:
                        samples = np.frombuffer(raw, dtype=np.int16).astype(np.float32)
                        if abs(volume - 1.0) > 0.01:
                            samples *= volume
                        return np.rint(samples).astype(np.int32)
        except Exception:
            pass

    cmd = [
        FFMPEG_EXE,
        "-nostdin",
        "-v",
        "error",
        "-threads",
        "1",
        "-i",
        str(tts_abs),
        "-vn",
        "-sn",
        "-dn",
    ]
    if abs(playback_rate - 1.0) > 0.01:
        r = max(0.5, min(2.0, float(playback_rate)))
        cmd.extend(["-filter:a", f"atempo={r:.3f}"])
    cmd.extend(
        [
            "-f",
            "s16le",
            "-acodec",
            "pcm_s16le",
            "-ar",
            "24000",
            "-ac",
            "1",
            "pipe:1",
        ]
    )
    res = cancellation.run(cmd, capture_output=True, timeout=30)
    if res.returncode != 0 or not res.stdout:
        return np.empty(0, dtype=np.int32)
    samples = np.frombuffer(res.stdout, dtype=np.int16).astype(np.float32)
    if abs(volume - 1.0) > 0.01:
        samples *= volume
    return np.rint(samples).astype(np.int32)


def _probe_video_bitrate_kbps(video_path: Path) -> int:
    """Read source video bitrate (kbps) via FFmpeg probe to avoid NVENC file-size bloat."""
    try:
        proc = cancellation.run(
            [FFMPEG_EXE, "-i", str(video_path)],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=15,
        )
        m = re.search(r"bitrate:\s*(\d+)\s*kb/s", proc.stderr or "")
        if m:
            return max(800, int(m.group(1)))
    except Exception:
        pass
    return 4000


def _stretch_pcm_pitch_preserving(sl: np.ndarray, spd: float, target_len: int, sample_rate: int) -> np.ndarray:
    """Stretch a mono s16le PCM slice using FFmpeg atempo (pitch-preserving), with safe fallback."""
    if sl.size == 0 or target_len <= 0:
        return np.zeros(max(0, target_len), dtype=np.int16)
    s_clamped = max(0.5, min(2.0, float(spd)))
    try:
        proc = cancellation.run(
            [
                FFMPEG_EXE, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "-i", "pipe:0",
                "-af", f"atempo={s_clamped:.4f}",
                "-f", "s16le", "-ar", str(sample_rate), "-ac", "1", "pipe:1",
            ],
            input=sl.tobytes(),
            capture_output=True,
            timeout=30,
        )
        if proc.returncode == 0 and proc.stdout:
            out_arr = np.frombuffer(proc.stdout, dtype=np.int16)
            if out_arr.size >= target_len:
                return out_arr[:target_len].copy()
            if out_arr.size > 0:
                padded = np.zeros(target_len, dtype=np.int16)
                padded[: out_arr.size] = out_arr
                return padded
    except cancellation.TaskCancelled:
        raise
    except Exception:
        pass
    xp = np.linspace(0.0, 1.0, sl.size, dtype=np.float32)
    xnew = np.linspace(0.0, 1.0, target_len, dtype=np.float32)
    return np.clip(np.interp(xnew, xp, sl.astype(np.float32)), -32768, 32767).astype(np.int16)


def _build_paced_orig_audio_pcm(
    video_path: Path,
    segments: List[Dict[str, Any]],
    total_render_sec: float,
    temp_dir: Path,
    sample_rate: int = 24000,
    clip_start_s: float = 0.0,
    clip_end_s: Optional[float] = None,
) -> Optional[Path]:
    """
    Build sample-accurate, pitch-preserving paced original audio as 24kHz mono PCM.
    Preserves exact segment sample count (zero cumulative drift) with 3ms edge de-clicking.
    """
    raw_pcm = temp_dir / "orig_raw_s16.pcm"
    paced_pcm = temp_dir / "orig_paced_s16.pcm"
    dec_cmd = [FFMPEG_EXE, "-y", "-nostdin"]
    base_orig_ms = int(round(max(0.0, clip_start_s) * 1000))
    if clip_start_s > 0:
        dec_cmd.extend(["-ss", f"{clip_start_s:.3f}"])
    if clip_end_s is not None and clip_end_s > clip_start_s:
        dec_cmd.extend(["-t", f"{(clip_end_s - clip_start_s) + 0.5:.3f}"])
    dec_cmd.extend([
        "-i", str(video_path),
        "-vn", "-ac", "1", "-ar", str(sample_rate), "-f", "s16le", str(raw_pcm),
    ])
    dec = cancellation.run(dec_cmd, capture_output=True, timeout=900)
    if dec.returncode != 0 or not raw_pcm.exists() or raw_pcm.stat().st_size == 0:
        return None
    edge_fade = int(round(0.003 * sample_rate))  # 3ms micro-fade without dropping samples
    try:
        src = np.memmap(raw_pcm, dtype=np.int16, mode="r")
        n_src = src.size
        with paced_pcm.open("wb") as out_f:
            for idx_seg, seg in enumerate(segments):
                cancellation.check_cancelled()
                rel_os_ms = max(0, int(seg["orig_start_ms"]) - base_orig_ms)
                rel_oe_ms = max(rel_os_ms, int(seg["orig_end_ms"]) - base_orig_ms)
                os_idx = max(0, min(n_src, int(round((rel_os_ms / 1000.0) * sample_rate))))
                oe_idx = max(os_idx, min(n_src, int(round((rel_oe_ms / 1000.0) * sample_rate))))
                r_len = max(0, int(round(((int(seg["render_end_ms"]) - int(seg["render_start_ms"])) / 1000.0) * sample_rate)))
                if r_len == 0:
                    continue
                if oe_idx <= os_idx:
                    seg_arr = np.zeros(r_len, dtype=np.int16)
                else:
                    spd = float(seg.get("video_speed", 1.0))
                    sl = src[os_idx:oe_idx]
                    if abs(spd - 1.0) <= 0.005:
                        if sl.size >= r_len:
                            seg_arr = sl[:r_len].copy()
                        else:
                            seg_arr = np.zeros(r_len, dtype=np.int16)
                            seg_arr[: sl.size] = sl
                    else:
                        seg_arr = _stretch_pcm_pitch_preserving(sl, spd, r_len, sample_rate)

                if edge_fade > 1 and seg_arr.size > edge_fade * 2:
                    ramp = np.linspace(0.0, 1.0, edge_fade, dtype=np.float32)
                    if idx_seg > 0:
                        seg_arr[:edge_fade] = np.clip(seg_arr[:edge_fade].astype(np.float32) * ramp, -32768, 32767).astype(np.int16)
                    if idx_seg < len(segments) - 1:
                        seg_arr[-edge_fade:] = np.clip(seg_arr[-edge_fade:].astype(np.float32) * (1.0 - ramp), -32768, 32767).astype(np.int16)

                out_f.write(seg_arr.tobytes())

        if getattr(src, "_mmap", None) is not None:
            src._mmap.close()
        del src
        return paced_pcm if paced_pcm.exists() else None
    finally:
        try:
            raw_pcm.unlink(missing_ok=True)
        except Exception:
            pass


def _build_pacing_video_filter(
    segments: List[Dict[str, Any]],
    in_label: str,
    out_label: str,
    base_orig_ms: int = 0,
) -> str:
    """Build FFmpeg trim+setpts+concat filtergraph for selective slow-down segments."""
    parts = []
    concat_inputs = []
    for idx, seg in enumerate(segments):
        s_sec = max(0.0, (int(seg["orig_start_ms"]) - base_orig_ms) / 1000.0)
        e_sec = max(s_sec, (int(seg["orig_end_ms"]) - base_orig_ms) / 1000.0)
        if e_sec <= s_sec + 0.005:
            continue
        spd = float(seg.get("video_speed", 1.0))
        lbl = f"[vpseg_{idx}]"
        if abs(spd - 1.0) > 0.005:
            pts_factor = 1.0 / max(0.5, spd)
            parts.append(f"{in_label}trim=start={s_sec:.3f}:end={e_sec:.3f},setpts=(PTS-STARTPTS)*{pts_factor:.5f}{lbl}")
        else:
            parts.append(f"{in_label}trim=start={s_sec:.3f}:end={e_sec:.3f},setpts=PTS-STARTPTS{lbl}")
        concat_inputs.append(lbl)
    if not concat_inputs:
        return f"{in_label}null{out_label}"
    parts.append(f"{''.join(concat_inputs)}concat=n={len(concat_inputs)}:v=1:a=0{out_label}")
    return ";".join(parts)


def _build_pacing_audio_filter(
    segments: List[Dict[str, Any]],
    in_label: str,
    out_label: str,
    base_orig_ms: int = 0,
) -> str:
    """Build FFmpeg atrim+atempo+concat filtergraph keeping original audio synced with slow segments."""
    parts = []
    concat_inputs = []
    for idx, seg in enumerate(segments):
        s_sec = max(0.0, (int(seg["orig_start_ms"]) - base_orig_ms) / 1000.0)
        e_sec = max(s_sec, (int(seg["orig_end_ms"]) - base_orig_ms) / 1000.0)
        if e_sec <= s_sec + 0.005:
            continue
        spd = float(seg.get("video_speed", 1.0))
        lbl = f"[apseg_{idx}]"
        if abs(spd - 1.0) > 0.005:
            s_clamped = max(0.5, min(2.0, spd))
            parts.append(f"{in_label}atrim=start={s_sec:.3f}:end={e_sec:.3f},asetpts=PTS-STARTPTS,atempo={s_clamped:.4f}{lbl}")
        else:
            parts.append(f"{in_label}atrim=start={s_sec:.3f}:end={e_sec:.3f},asetpts=PTS-STARTPTS{lbl}")
        concat_inputs.append(lbl)
    if not concat_inputs:
        return f"{in_label}acopy{out_label}"
    parts.append(f"{''.join(concat_inputs)}concat=n={len(concat_inputs)}:v=0:a=1{out_label}")
    return ";".join(parts)


def _compute_narration_schedule_with_rates(
    valid_cues: List[Dict[str, Any]],
    offset_ms: int,
    max_drift_ms: int = 350,
    min_gap_ms: int = 20,
    max_overflow_rate: float = 1.55,
) -> List[Tuple[Dict[str, Any], int, int, float]]:
    """
    Single source of truth for Anchor-Leash Ripple Scheduling (MAX_DRIFT_MS = 350, +20ms gap)
    with a second anti-overflow pass for ceiling-capped cues:
      - If a cue's TTS still bleeds past (next_start - min_gap_ms), bump its effective
        playback rate (up to max_overflow_rate, default 1.55x) so it finishes cleanly
        before the next cue starts without overlapping voices or cutting subtitles early.
    Returns list of (cue_dict, sched_start_ms_rel, sched_end_ms_rel, eff_playback_rate).
    """
    cur_playhead_ms = 0
    raw_items: List[Tuple[Dict[str, Any], int, int, int, float]] = []
    for c in valid_cues:
        orig_start = max(0, int(c.get("start_ms", 0)) - offset_ms)
        if orig_start >= cur_playhead_ms:
            sched_start = orig_start
        else:
            sched_start = min(orig_start + max_drift_ms, cur_playhead_ms + min_gap_ms)
        rel_rate = max(0.25, float(c.get("tts_playback_rate") or 1.0))
        raw_c_dur = int(c.get("tts_duration_ms") or max(0, int(c.get("end_ms", 0)) - int(c.get("start_ms", 0))))
        c_dur = max(0, int(round(raw_c_dur / rel_rate)))
        sched_end = sched_start + c_dur
        cur_playhead_ms = sched_end
        raw_items.append((c, sched_start, sched_end, raw_c_dur, rel_rate))

    scheduled: List[Tuple[Dict[str, Any], int, int, float]] = []
    n = len(raw_items)
    for i in range(n):
        c, sched_start, sched_end, raw_c_dur, rel_rate = raw_items[i]
        eff_rate = rel_rate
        if i + 1 < n and raw_c_dur > 0:
            next_start = raw_items[i + 1][1]
            deadline = next_start - min_gap_ms
            if sched_end > deadline and deadline > sched_start + 80:
                avail_ms = deadline - sched_start
                needed_rate = raw_c_dur / float(avail_ms)
                bumped = min(max_overflow_rate, max(rel_rate, needed_rate))
                eff_rate = round(bumped, 4)
                eff_dur = max(0, int(round(raw_c_dur / eff_rate)))
                sched_end = min(sched_start + eff_dur, deadline) if bumped < max_overflow_rate else (sched_start + eff_dur)
        scheduled.append((c, sched_start, sched_end, eff_rate))
    return scheduled


def _compute_narration_schedule(
    valid_cues: List[Dict[str, Any]],
    offset_ms: int,
    max_drift_ms: int = 350,
    min_gap_ms: int = 20,
    max_overflow_rate: float = 1.55,
) -> List[Tuple[Dict[str, Any], int, int]]:
    """
    Single source of truth for Anchor-Leash Ripple Scheduling (MAX_DRIFT_MS = 350, +20ms gap).
    Returns list of (cue_dict, sched_start_ms_rel, sched_end_ms_rel) relative to offset_ms so
    TTS PCM mixing and burned-in ASS subtitles stay locked to the exact same millisecond.
    """
    return [
        (c, s_rel, e_rel)
        for c, s_rel, e_rel, _rate in _compute_narration_schedule_with_rates(
            valid_cues,
            offset_ms=offset_ms,
            max_drift_ms=max_drift_ms,
            min_gap_ms=min_gap_ms,
            max_overflow_rate=max_overflow_rate,
        )
    ]


def _sync_render_cues_with_narration(
    render_cues: List[Dict[str, Any]],
    valid_tts_cues: List[Dict[str, Any]],
    offset_ms: int,
) -> List[Dict[str, Any]]:
    """
    Align burned-in subtitle timings with the exact TTS narration schedule so Video, Subtitles,
    and Dubbed Audio stay 3-way synchronized:
      - Subtitle appears at the exact millisecond the voice begins (0ms offset).
      - Subtitle stays on screen until the voice finishes (clamped before the next cue).
    """
    if not valid_tts_cues:
        return render_cues

    schedule = _compute_narration_schedule(valid_tts_cues, offset_ms=offset_ms)
    by_id: Dict[int, Tuple[int, int]] = {}
    for c, s_rel, e_rel in schedule:
        by_id[id(c)] = (s_rel + offset_ms, e_rel + offset_ms)

    synced: List[Dict[str, Any]] = []
    for c in render_cues:
        mc = dict(c)
        timing = by_id.get(id(c))
        if timing is not None:
            s_abs, e_abs = timing
            mc["start_ms"] = s_abs
            mc["end_ms"] = max(s_abs + 200, int(mc.get("end_ms", 0)), e_abs)
        synced.append(mc)

    # Clamp end_ms so adjacent subtitle lines never overlap on screen
    for i in range(len(synced) - 1):
        nxt_start = int(synced[i + 1].get("start_ms", 0))
        cur_start = int(synced[i].get("start_ms", 0))
        if nxt_start > cur_start + 80:
            synced[i]["end_ms"] = min(int(synced[i].get("end_ms", 0)), nxt_start - 20)
            if synced[i]["end_ms"] <= cur_start:
                synced[i]["end_ms"] = cur_start + 80
    return synced


def _build_timeline_narration_track(
    project_dir: Path,
    cues: List[Dict[str, Any]],
    total_dur_sec: float,
    offset_ms: int,
    temp_dir: Path,
    return_pcm: bool = True,
) -> Optional[Path]:
    """
    Assemble all dialogue cues on a unified timeline narration track with consistent volume.
    Decodes each TTS file in parallel to 24kHz mono PCM and mixes directly into a disk-backed
    int32 memmap buffer so 3,000+ cues / multi-hour movies finish in seconds without OOM or CLI limits.
    """
    valid = [
        c
        for c in cues
        if not c.get("is_merged_duplicate")
        and c.get("tts_file")
        and (project_dir / c["tts_file"]).exists()
    ]
    if not valid:
        return None

    # Anchor-Leash Ripple Scheduling (shared single source of truth with burned subtitles)
    schedule = _compute_narration_schedule_with_rates(valid, offset_ms=offset_ms)
    scheduled_items: List[Tuple[Path, int, Optional[int], float, float]] = []
    for i, (c, sched_start, _sched_end, eff_rate) in enumerate(schedule):
        max_end_ms: Optional[int] = None
        if i + 1 < len(schedule):
            nxt_start = schedule[i + 1][1]
            if nxt_start > sched_start + 80:
                max_end_ms = nxt_start - 20
        scheduled_items.append((project_dir / c["tts_file"], sched_start, max_end_ms, float(c.get("volume", 1.0)), eff_rate))

    sample_rate = 24000
    total_samples = max(sample_rate, int(round(total_dur_sec * sample_rate)))
    mix_pcm = temp_dir / "tts_mix_i32.pcm"
    s16_pcm = temp_dir / "tts_master_s16.pcm"
    out_master = temp_dir / "tts_narration_master.m4a"

    mix_buf = np.memmap(mix_pcm, dtype=np.int32, mode="w+", shape=(total_samples,))
    try:
        hw_cfg = get_active_hardware_profile()["config"]
        decode_workers = max(1, min(int(hw_cfg.get("pcm_workers") or 6), max(2, os.cpu_count() or 6)))
        with ThreadPoolExecutor(max_workers=decode_workers) as pool:
            fut_map = {
                pool.submit(_decode_tts_pcm, tts_abs, vol, eff_rate): (sched_ms, max_end_ms)
                for tts_abs, sched_ms, max_end_ms, vol, eff_rate in scheduled_items
            }
            for fut in as_completed(fut_map):
                cancellation.check_cancelled()
                sched_ms, max_end_ms = fut_map[fut]
                pcm = fut.result()
                if pcm.size == 0:
                    continue
                start_idx = max(0, int(round((sched_ms / 1000.0) * sample_rate)))
                if start_idx >= total_samples:
                    continue
                if max_end_ms is not None:
                    max_samples = max(0, int(round(((max_end_ms - sched_ms) / 1000.0) * sample_rate)))
                    if max_samples > 0 and pcm.size > max_samples:
                        pcm = pcm[:max_samples].copy()
                        fade_len = min(360, pcm.size // 4)  # 15ms smooth linear fade-out @ 24kHz
                        if fade_len > 1:
                            ramp = np.linspace(1.0, 0.0, fade_len, dtype=np.float32)
                            pcm[-fade_len:] = np.rint(pcm[-fade_len:].astype(np.float32) * ramp).astype(np.int32)
                end_idx = min(total_samples, start_idx + pcm.size)
                mix_buf[start_idx:end_idx] += pcm[: end_idx - start_idx]

        mix_buf.flush()
        chunk_samples = 4_000_000
        with s16_pcm.open("wb") as out_f:
            for pos in range(0, total_samples, chunk_samples):
                cancellation.check_cancelled()
                sl = mix_buf[pos : min(total_samples, pos + chunk_samples)]
                out_f.write(np.clip(sl, -32768, 32767).astype(np.int16).tobytes())
    finally:
        try:
            if getattr(mix_buf, "_mmap", None) is not None:
                mix_buf._mmap.close()
        except cancellation.TaskCancelled:
            raise
        except Exception:
            pass
        del mix_buf
        try:
            mix_pcm.unlink(missing_ok=True)
        except cancellation.TaskCancelled:
            raise
        except Exception:
            pass

    if return_pcm and s16_pcm.exists():
        return s16_pcm

    enc_cmd = [
        FFMPEG_EXE,
        "-y",
        "-nostdin",
        "-f",
        "s16le",
        "-ar",
        str(sample_rate),
        "-ac",
        "1",
        "-i",
        str(s16_pcm),
        "-t",
        f"{total_dur_sec:.3f}",
        "-c:a",
        "aac",
        "-b:a",
        "192k",
        str(out_master),
    ]
    res = cancellation.run(enc_cmd, capture_output=True, text=True, timeout=300)
    s16_pcm.unlink(missing_ok=True)
    if res.returncode == 0 and out_master.exists():
        return out_master
    return None


def _resolve_custom_export_dest(custom_output_path: str, default_filename: str) -> Path:
    """Normalize user-supplied export path (supports folder path, missing .mp4 ext, or full file path)."""
    raw = (custom_output_path or "").strip()
    dest = Path(raw)
    if raw.endswith(("/", "\\")) or (dest.exists() and dest.is_dir()):
        return dest / default_filename
    if dest.suffix.lower() not in (".mp4", ".mkv", ".mov", ".avi"):
        return dest.with_suffix(".mp4")
    return dest


_VIDEO_CACHE_META_REL = Path("_render_cache") / "last_video_meta.json"
_CHAPTER_CACHE_REL = Path("_render_cache") / "chapters"
_CHAPTER_CACHE_MAX_FILES = 80
_PARALLEL_CHAPTER_MIN_SEC = 600.0  # Auto-chunk non-paced videos >= 10 minutes
_CHAPTER_DURATION_SEC = 180.0      # 3-minute chapters for long non-paced videos
_GLOBAL_RENDER_MAX_WORKERS = 8
_GLOBAL_RENDER_SEMAPHORE = threading.BoundedSemaphore(_GLOBAL_RENDER_MAX_WORKERS)


def _compute_video_signature(
    video_path: Path,
    clip_start_s: float,
    clip_end_s: float,
    quality_mode: str,
    use_pacing_slowdown: bool,
    pacing_segments: List[Dict[str, Any]],
    vid_settings: Dict[str, Any],
    show_blur: bool,
    blur_regions: List[Dict[str, Any]],
    show_subs: bool,
    sub_style: Dict[str, Any],
    render_cues: List[Dict[str, Any]],
    encoder: str = "",
) -> str:
    """Hash only video-affecting inputs so audio-only tweaks can reuse the encoded video stream."""
    st = video_path.stat()
    visual_cues = [
        {
            "s": int(c.get("start_ms", 0)),
            "e": int(c.get("end_ms", 0)),
            "src": c.get("source_text") or "",
            "tr": c.get("translated_text") or "",
            "ov": c.get("style_override") or None,
        }
        for c in (render_cues if show_subs else [])
    ]
    payload = {
        "v": 3,
        "src_name": video_path.name,
        "src_size": st.st_size,
        "src_mtime_ns": st.st_mtime_ns,
        "clip": [round(clip_start_s, 3), round(clip_end_s, 3)],
        "quality_mode": quality_mode,
        "encoder": encoder,
        "pacing": pacing_segments if use_pacing_slowdown else [],
        "color": {
            "b": round(float(vid_settings.get("brightness", 1.0)), 3),
            "c": round(float(vid_settings.get("contrast", 1.0)), 3),
            "s": round(float(vid_settings.get("saturation", 1.0)), 3),
        },
        "blur": blur_regions if show_blur else [],
        "sub_style": sub_style if show_subs or sub_style.get("_layers") else {},
        "cues": visual_cues,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _save_video_cache_meta(project_dir: Path, signature: str, rendered_mp4: Path) -> None:
    """Record signature and stat of the rendered MP4 without duplicating video bytes on disk."""
    try:
        if not rendered_mp4.exists():
            return
        st = rendered_mp4.stat()
        meta_path = project_dir / _VIDEO_CACHE_META_REL
        meta_path.parent.mkdir(parents=True, exist_ok=True)
        meta_path.write_text(
            json.dumps(
                {
                    "signature": signature,
                    "video_file": str(rendered_mp4.resolve()),
                    "size": st.st_size,
                    "mtime_ns": st.st_mtime_ns,
                },
                ensure_ascii=False,
            ),
            encoding="utf-8",
        )
    except OSError:
        pass


def _try_audio_only_remux(
    project_dir: Path,
    signature: str,
    final_render_target: Path,
    mixed_audio_path: Path,
    has_mixed_audio: bool,
    video_path: Path,
    temp_dir: Path,
    total_dur_sec: float,
    progress_callback: Optional[Callable[[int, int, str], None]],
    cancel_check: Optional[Callable[[], bool]],
    clip_start_s: float = 0.0,
) -> bool:
    """If an identical rendered video stream already exists on disk, remux with new audio via -c:v copy."""
    meta_path = project_dir / _VIDEO_CACHE_META_REL
    if not meta_path.exists():
        return False
    try:
        meta = json.loads(meta_path.read_text(encoding="utf-8"))
        if meta.get("signature") != signature:
            return False
        cached_mp4 = Path(meta.get("video_file", ""))
        if not cached_mp4.is_file():
            return False
        st = cached_mp4.stat()
        if st.st_size != meta.get("size") or st.st_mtime_ns != meta.get("mtime_ns"):
            return False
    except Exception:
        return False

    remux_tmp = temp_dir / "audio_remux.mp4"
    remux_cmd = [FFMPEG_EXE, "-y", "-nostdin", "-i", str(cached_mp4)]
    if has_mixed_audio:
        remux_cmd.extend(["-i", str(mixed_audio_path), "-map", "0:v:0", "-map", "1:a:0", "-c:v", "copy", "-c:a", "copy", "-shortest"])
    else:
        if clip_start_s > 0:
            remux_cmd.extend(["-ss", f"{clip_start_s:.3f}"])
        remux_cmd.extend(["-t", f"{total_dur_sec:.3f}", "-i", str(video_path), "-map", "0:v:0", "-map", "1:a?", "-c:v", "copy", "-c:a", "aac", "-shortest"])
    remux_cmd.extend(["-movflags", "+faststart", str(remux_tmp)])
    try:
        _run_ffmpeg_with_progress(
            remux_cmd,
            temp_dir,
            total_dur_sec,
            progress_callback,
            stage_label="⚡ Video không đổi — đang ghép nhanh âm thanh mới (-c:v copy)...",
            base_pct=35,
            span_pct=60,
            cancel_check=cancel_check,
        )
        if not remux_tmp.exists() or remux_tmp.stat().st_size == 0:
            return False
        final_render_target.parent.mkdir(parents=True, exist_ok=True)
        try:
            os.replace(remux_tmp, final_render_target)
        except OSError:
            shutil.move(str(remux_tmp), str(final_render_target))
        _save_video_cache_meta(project_dir, signature, final_render_target)
        return True
    except cancellation.TaskCancelled:
        raise
    except Exception:
        remux_tmp.unlink(missing_ok=True)
        return False


def _compute_chapter_hash(
    video_path: Path,
    orig_start_ms: int,
    orig_end_ms: int,
    render_start_ms: int,
    render_end_ms: int,
    pacing_segs: Optional[List[Dict[str, Any]]],
    encoder: str,
    src_fps_str: str,
    vw: int,
    vh: int,
    target_kbps: int,
    target_gop: int,
    quality_mode: str,
    vid_settings: Dict[str, Any],
    ch_blur_specs: List[Dict[str, Any]],
    ch_cues: List[Dict[str, Any]],
    sub_style: Dict[str, Any],
    target_frames: int = 0,
) -> str:
    """Compute a deterministic hash for one chapter so unchanged chapters are reused across exports."""
    st = video_path.stat()
    visual_cues = [
        {
            "s": int(c.get("start_ms", 0)),
            "e": int(c.get("end_ms", 0)),
            "src": c.get("source_text") or "",
            "tr": c.get("translated_text") or "",
            "ov": c.get("style_override") or None,
        }
        for c in ch_cues
    ]
    payload = {
        "v": 4,
        "src": [video_path.name, st.st_size, st.st_mtime_ns],
        "bounds": [orig_start_ms, orig_end_ms, render_start_ms, render_end_ms],
        "target_frames": int(target_frames),
        "pacing": pacing_segs or [],
        "enc": [encoder, src_fps_str, vw, vh, target_kbps, target_gop, quality_mode],
        "color": [
            round(float(vid_settings.get("brightness", 1.0)), 3),
            round(float(vid_settings.get("contrast", 1.0)), 3),
            round(float(vid_settings.get("saturation", 1.0)), 3),
        ],
        "blur": ch_blur_specs,
        "sub_style": sub_style if visual_cues or sub_style.get("_layers") else {},
        "cues": visual_cues,
    }
    raw = json.dumps(payload, sort_keys=True, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _prune_chapter_cache(cache_dir: Path, keep_names: set) -> None:
    """Evict oldest chapter cache files when cache exceeds dynamic limit."""
    try:
        if not cache_dir.exists():
            return
        files = [p for p in cache_dir.iterdir() if p.is_file() and p.suffix == ".mp4"]
        eff_max = max(_CHAPTER_CACHE_MAX_FILES, len(keep_names) + 50)
        if len(files) <= eff_max:
            return
        evictable = sorted(
            (p for p in files if p.name not in keep_names),
            key=lambda p: p.stat().st_mtime,
        )
        excess = len(files) - eff_max
        for p in evictable[:excess]:
            p.unlink(missing_ok=True)
    except OSError:
        pass


def _paced_chapters(segments: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Bound FFmpeg trim/concat work on both source and output timelines."""
    max_ms = 360_000
    chapters = []
    batch = []
    for seg in segments:
        o0, o1 = int(seg["orig_start_ms"]), int(seg["orig_end_ms"])
        r0, r1 = int(seg["render_start_ms"]), int(seg["render_end_ms"])
        # Split long stretches evenly, keeping the exact endpoints after rounding.
        parts = max(1, (max(o1 - o0, r1 - r0) + max_ms - 1) // max_ms)
        for i in range(parts):
            piece = seg if parts == 1 else dict(
                seg,
                orig_start_ms=o0 + (o1 - o0) * i // parts,
                orig_end_ms=o0 + (o1 - o0) * (i + 1) // parts,
                render_start_ms=r0 + (r1 - r0) * i // parts,
                render_end_ms=r0 + (r1 - r0) * (i + 1) // parts,
            )
            if (not batch or len(batch) >= 8
                    or piece["orig_end_ms"] - batch[0]["orig_start_ms"] > max_ms
                    or piece["render_end_ms"] - batch[0]["render_start_ms"] > max_ms):
                batch = []
                chapters.append({
                    "orig_start_ms": piece["orig_start_ms"],
                    "render_start_ms": piece["render_start_ms"],
                    "pacing_segs": batch,
                })
            batch.append(piece)
            chapters[-1]["orig_end_ms"] = piece["orig_end_ms"]
            chapters[-1]["render_end_ms"] = piece["render_end_ms"]
    return chapters


def _compute_chapter_frame_budgets(chapters_spec: List[Dict[str, Any]], fps: float) -> List[int]:
    """
    Compute exact per-chapter frame counts anchored to the cumulative render timeline so
    multi-chapter renders (200-500+ chapters) accumulate zero rounding drift (<= 0.5 frame).
    """
    if not chapters_spec:
        return []
    fps_val = max(1.0, float(fps))
    base_render_ms = int(chapters_spec[0]["render_start_ms"])
    emitted = 0
    budgets: List[int] = []
    for spec in chapters_spec:
        rel_end_s = max(0.0, (int(spec["render_end_ms"]) - base_render_ms) / 1000.0)
        cum_end_frame = int(round(rel_end_s * fps_val))
        ch_frames = max(1, cum_end_frame - emitted)
        budgets.append(ch_frames)
        emitted += ch_frames
    return budgets


def _render_chapters_parallel(
    chapters_spec: List[Dict[str, Any]],
    video_path: Path,
    project_dir: Path,
    temp_dir: Path,
    final_render_target: Path,
    mixed_audio_path: Path,
    has_mixed_audio: bool,
    vw: int,
    vh: int,
    src_fps_str: str,
    target_gop: int,
    target_kbps: int,
    maxrate_kbps: int,
    crf_val: str,
    quality_mode: str,
    active_encoder: str,
    vid_settings: Dict[str, Any],
    show_blur: bool,
    blur_regions: List[Dict[str, Any]],
    limit_ms: int,
    show_subs: bool,
    render_cues: List[Dict[str, Any]],
    sub_style: Dict[str, Any],
    pacing_segments: Optional[List[Dict[str, Any]]],
    progress_callback: Optional[Callable[[int, int, str], None]],
) -> Dict[str, Any]:
    """Render video chapters with disk chapter-cache and controlled GPU parallelism + global tab semaphore."""
    from backend.pacing_engine import map_time_ms

    chapter_cache_dir = project_dir / _CHAPTER_CACHE_REL
    chapter_cache_dir.mkdir(parents=True, exist_ok=True)

    b_val = float(vid_settings.get("brightness", 1.0))
    c_val = float(vid_settings.get("contrast", 1.0))
    s_val = float(vid_settings.get("saturation", 1.0))
    use_pacing = bool(pacing_segments)

    def _prepare_jobs(encoder_name: str) -> List[Dict[str, Any]]:
        frame_budgets = _compute_chapter_frame_budgets(chapters_spec, float(src_fps_str))
        jobs = []
        for idx, spec in enumerate(chapters_spec):
            ch_orig_start_ms = int(spec["orig_start_ms"])
            ch_orig_end_ms = int(spec["orig_end_ms"])
            ch_render_start_ms = int(spec["render_start_ms"])
            ch_render_end_ms = int(spec["render_end_ms"])
            ch_render_dur_s = max(0.05, (ch_render_end_ms - ch_render_start_ms) / 1000.0)
            ch_target_frames = frame_budgets[idx]
            ch_segs = spec.get("pacing_segs")

            ch_blur_specs: List[Dict[str, Any]] = []
            if show_blur and blur_regions:
                for b in blur_regions:
                    if not b.get("enabled", True):
                        continue
                    raw_b_start = float(b.get("start_ms", 0))
                    raw_b_end = float(b.get("end_ms") or limit_ms)
                    if use_pacing and pacing_segments:
                        mapped_b_start = map_time_ms(pacing_segments, int(raw_b_start))
                        mapped_b_end = map_time_ms(pacing_segments, int(min(raw_b_end, float(limit_ms))))
                    else:
                        mapped_b_start = int(raw_b_start)
                        mapped_b_end = int(min(raw_b_end, float(limit_ms)))
                    if mapped_b_end <= ch_render_start_ms or mapped_b_start >= ch_render_end_ms:
                        continue
                    ch_b_start = max(0.0, (mapped_b_start - ch_render_start_ms) / 1000.0)
                    ch_b_end = min(ch_render_dur_s, max(ch_b_start + 0.05, (mapped_b_end - ch_render_start_ms) / 1000.0))
                    ch_blur_specs.append({
                        "start_s": round(ch_b_start, 3),
                        "end_s": round(ch_b_end, 3),
                        "x_pct": float(b.get("x_pct", 8.0)),
                        "y_pct": float(b.get("y_pct", 80.0)),
                        "w_pct": float(b.get("w_pct", 84.0)),
                        "h_pct": float(b.get("h_pct", 12.0)),
                        "sigma": int(b.get("sigma", 22)),
                        "mode": b.get("mode", "gaussian"),
                    })

            ch_cues = (
                [
                    c for c in render_cues
                    if int(c.get("end_ms", 0)) > ch_render_start_ms and int(c.get("start_ms", 0)) < ch_render_end_ms
                ]
                if (show_subs and render_cues)
                else []
            )
            ch_hash = _compute_chapter_hash(
                video_path=video_path,
                orig_start_ms=ch_orig_start_ms,
                orig_end_ms=ch_orig_end_ms,
                render_start_ms=ch_render_start_ms,
                render_end_ms=ch_render_end_ms,
                pacing_segs=ch_segs,
                encoder=encoder_name,
                src_fps_str=src_fps_str,
                vw=vw,
                vh=vh,
                target_kbps=target_kbps,
                target_gop=target_gop,
                quality_mode=quality_mode,
                vid_settings=vid_settings,
                ch_blur_specs=ch_blur_specs,
                ch_cues=ch_cues,
                sub_style=sub_style,
                target_frames=ch_target_frames,
            )
            cache_file = chapter_cache_dir / f"{ch_hash[:20]}.mp4"
            jobs.append({
                "idx": idx,
                "orig_start_ms": ch_orig_start_ms,
                "orig_end_ms": ch_orig_end_ms,
                "render_start_ms": ch_render_start_ms,
                "render_end_ms": ch_render_end_ms,
                "orig_dur_s": max(0.05, (ch_orig_end_ms - ch_orig_start_ms) / 1000.0),
                "render_dur_s": ch_render_dur_s,
                "target_frames": ch_target_frames,
                "pacing_segs": ch_segs,
                "blur_specs": ch_blur_specs,
                "cues": ch_cues,
                "cache_file": cache_file,
            })
        return jobs

    def _run_one_chapter(
        job: Dict[str, Any],
        encoder_name: str,
        per_worker_threads: int,
        use_hwaccel: bool = True,
    ) -> Path:
        cancellation.check_cancelled()
        cache_file: Path = job["cache_file"]
        if cache_file.is_file() and cache_file.stat().st_size > 0:
            return cache_file

        idx = job["idx"]
        ch_mp4 = temp_dir / f"ch_{idx:04d}.mp4"
        ch_filters: List[str] = []
        cur_v = "[0:v]"

        if job["pacing_segs"]:
            ch_filters.append(_build_pacing_video_filter(job["pacing_segs"], cur_v, "[v_paced]", base_orig_ms=job["orig_start_ms"]))
            cur_v = "[v_paced]"

        # Guarantee clean t=0 CFR timeline and tail clone padding so trim upper-bound rounding
        # never drops frames short of the cumulative chapter frame budget.
        ch_filters.append(
            f"{cur_v}setpts=PTS-STARTPTS,fps={src_fps_str},tpad=stop_mode=clone:stop_duration=2.0[v_sync]"
        )
        cur_v = "[v_sync]"

        if abs(b_val - 1.0) > 0.02 or abs(c_val - 1.0) > 0.02 or abs(s_val - 1.0) > 0.02:
            ff_b = round(b_val - 1.0, 3)
            ch_filters.append(f"{cur_v}eq=brightness={ff_b}:contrast={c_val:.2f}:saturation={s_val:.2f}[v_col]")
            cur_v = "[v_col]"

        for b_idx, b in enumerate(job["blur_specs"]):
            bx = max(0, min(vw - 16, int(round((b["x_pct"] / 100.0) * vw))))
            by = max(0, min(vh - 16, int(round((b["y_pct"] / 100.0) * vh))))
            bw = (max(16, min(vw - bx, int(round((b["w_pct"] / 100.0) * vw)))) // 2) * 2
            bh = (max(16, min(vh - by, int(round((b["h_pct"] / 100.0) * vh)))) // 2) * 2
            sigma = max(2, min(60, b["sigma"]))
            mode = b["mode"]
            nxt = f"[v_bl_{b_idx}]"
            en_expr = f"enable='between(t,{b['start_s']:.2f},{b['end_s']:.2f})'"
            if mode == "delogo":
                dbx = max(2, min(vw - 6, bx))
                dby = max(2, min(vh - 6, by))
                dbw = max(4, min(vw - 2 - dbx, bw))
                dbh = max(4, min(vh - 2 - dby, bh))
                ch_filters.append(f"{cur_v}delogo=x={dbx}:y={dby}:w={dbw}:h={dbh}:show=0:{en_expr}{nxt}")
            elif mode == "dark_bar":
                ch_filters.append(f"{cur_v}drawbox=x={bx}:y={by}:w={bw}:h={bh}:color=black@0.72:t=fill:{en_expr}{nxt}")
            else:
                avg_r = max(2, min(min(bw, bh) // 2 - 1, sigma))
                ch_filters.append(
                    f"{cur_v}split=2[vm_{b_idx}][vc_{b_idx}];"
                    f"[vc_{b_idx}]crop={bw}:{bh}:{bx}:{by},avgblur=sizeX={avg_r}:sizeY={avg_r}:{en_expr}[vb_{b_idx}];"
                    f"[vm_{b_idx}][vb_{b_idx}]overlay={bx}:{by}:{en_expr}{nxt}"
                )
            cur_v = nxt

        if job["cues"]:
            ch_ass = temp_dir / f"sub_{idx:04d}.ass"
            write_ass_subtitles_for_long_video(ch_ass, job["cues"], sub_style, vw, vh, offset_ms=job["render_start_ms"])
            ch_filters.append(f"{cur_v}{_ass_filter_arg(ch_ass.name)}[v_sub]")
            cur_v = "[v_sub]"

        if sub_style.get("_layers"):
            ch_filters.append(f"movie=layers.png[art];{cur_v}[art]overlay=0:0[v_layers]")
            cur_v="[v_layers]"
        if vw % 2 != 0 or vh % 2 != 0:
            ch_filters.append(f"{cur_v}pad=ceil(iw/2)*2:ceil(ih/2)*2[v_even]")
            cur_v = "[v_even]"

        def _build_ch_cmd(hw_dec: bool) -> List[str]:
            c = [FFMPEG_EXE, "-y", "-nostdin"]
            if per_worker_threads > 0:
                c.extend(["-filter_threads", "2"])
            if hw_dec:
                c.extend(get_hwaccel_decode_args(encoder_name))
            # Input seek rebases timestamps before chapter-local filters run.
            orig_s = job["orig_start_ms"] / 1000.0
            c.extend(["-ss", f"{orig_s:.3f}", "-t", f"{job['orig_dur_s'] + 1.0:.3f}", "-i", str(video_path)])
            if ch_filters:
                c.extend(["-filter_complex", ";".join(ch_filters), "-map", cur_v])
            else:
                c.extend(["-map", "0:v"])
            ch_frames = int(job.get("target_frames") or max(1, int(round(job["render_dur_s"] * float(src_fps_str)))))
            c.extend(["-an", "-r", src_fps_str, "-frames:v", str(ch_frames)])
            if per_worker_threads > 0:
                c.extend(["-threads", str(per_worker_threads)])
            return c

        enc_args, _ = build_video_encoder_args(
            encoder_name,
            target_kbps,
            maxrate_kbps,
            crf_val,
            gop=target_gop,
            cpu_preset=("faster" if quality_mode == "fast_long_film" else "veryfast"),
        )
        hw_attempts = [True, False] if (use_hwaccel and bool(get_hwaccel_decode_args(encoder_name))) else [False]
        ch_proc = None
        for hw_flag in hw_attempts:
            ch_cmd = _build_ch_cmd(hw_flag)
            with _GLOBAL_RENDER_SEMAPHORE:
                cancellation.check_cancelled()
                ch_proc = cancellation.run(
                    ch_cmd + enc_args + [str(ch_mp4)],
                    cwd=str(temp_dir),
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=900,
                )
            if ch_proc.returncode == 0 and ch_mp4.exists() and ch_mp4.stat().st_size > 0:
                break
            ch_mp4.unlink(missing_ok=True)
        if ch_proc is None or ch_proc.returncode != 0 or not ch_mp4.exists() or ch_mp4.stat().st_size == 0:
            raise RuntimeError(f"Lỗi xuất chương {idx + 1}/{len(chapters_spec)}: {((ch_proc.stderr if ch_proc else '') or '')[-500:]}")

        # Atomically promote rendered chapter into persistent chapter cache
        cache_tmp = chapter_cache_dir / f"{cache_file.stem}_{os.getpid()}_{idx}.tmp"
        try:
            shutil.copy2(ch_mp4, cache_tmp)
            os.replace(cache_tmp, cache_file)
            return cache_file
        except OSError:
            cache_tmp.unlink(missing_ok=True)
            return ch_mp4

    def _execute_all(encoder_name: str, force_single_worker: bool = False) -> Tuple[List[Path], int, int]:
        jobs = _prepare_jobs(encoder_name)
        total = len(jobs)
        cached_count = sum(1 for j in jobs if j["cache_file"].is_file() and j["cache_file"].stat().st_size > 0)
        pending = [j for j in jobs if not (j["cache_file"].is_file() and j["cache_file"].stat().st_size > 0)]

        # Respect 5-tier Hardware Profile (low/mid/mid_high/high/ultra) & per-driver concurrency.
        hw_prof = get_active_hardware_profile()
        hw_tier = hw_prof["effective_tier"]
        hw_cfg = hw_prof["config"]
        hw_max_w = max(1, int(hw_cfg.get("render_workers") or 2))
        hw_threads = int(hw_cfg.get("ffmpeg_threads") or 0)

        prof_max_w = int((_VERIFIED_PROFILES.get(encoder_name) or {}).get("max_workers", 2))
        cpu_cnt = os.cpu_count() or 4
        if len(pending) > 1 and not force_single_worker and hw_max_w > 1:
            if hw_tier in ("high", "ultra"):
                workers = min(_GLOBAL_RENDER_MAX_WORKERS, hw_max_w, len(pending))
                per_worker_threads = hw_threads  # 0 = unbounded full CPU threads
            elif encoder_name != "libx264" and prof_max_w > 1:
                workers = min(hw_max_w, prof_max_w, len(pending))
                per_worker_threads = hw_threads if hw_threads > 0 else max(2, cpu_cnt // workers)
            elif encoder_name == "libx264" and cpu_cnt >= 4:
                workers = min(hw_max_w, len(pending))
                per_worker_threads = hw_threads if hw_threads > 0 else max(1, cpu_cnt // workers)
            else:
                workers = 1
                per_worker_threads = hw_threads
        else:
            workers = 1
            per_worker_threads = hw_threads

        results: Dict[int, Path] = {
            j["idx"]: j["cache_file"] for j in jobs if j["cache_file"].is_file() and j["cache_file"].stat().st_size > 0
        }
        completed = len(results)
        if progress_callback and cached_count > 0:
            pct = 22 + int(round((completed / max(1, total)) * 72))
            progress_callback(pct, 100, f"⚡ Tái sử dụng {cached_count}/{total} chương từ Chapter Cache...")

        if pending:
            if workers == 1:
                for j in pending:
                    results[j["idx"]] = _run_one_chapter(j, encoder_name, per_worker_threads)
                    completed += 1
                    if progress_callback:
                        pct = 22 + int(round((completed / total) * 72))
                        progress_callback(pct, 100, f"🚀 Đang kết xuất chương {completed}/{total}...")
            else:
                with ThreadPoolExecutor(max_workers=workers) as pool:
                    fut_map = {pool.submit(_run_one_chapter, j, encoder_name, per_worker_threads): j["idx"] for j in pending}
                    try:
                        for fut in as_completed(fut_map):
                            ch_idx = fut_map[fut]
                            results[ch_idx] = fut.result()
                            completed += 1
                            if progress_callback:
                                pct = 22 + int(round((completed / total) * 72))
                                progress_callback(pct, 100, f"⚡ Song song {workers} luồng · xong chương {completed}/{total}...")
                    except BaseException:
                        for f in fut_map:
                            f.cancel()
                        raise

        ordered_files = [results[i] for i in range(total)]
        keep_names = {j["cache_file"].name for j in jobs}
        _prune_chapter_cache(chapter_cache_dir, keep_names)
        return ordered_files, cached_count, workers

    # Walk full verified multi-GPU fallback chain; if parallel GPU sessions fail (e.g. NVENC session limit),
    # step down to 1 worker on the SAME GPU first before falling back to the next GPU or CPU.
    fallback_chain = get_encoder_fallback_chain(active_encoder)
    chapter_files: List[Path] = []
    cached_count = 0
    workers_used = 1
    last_err: Optional[Exception] = None
    for enc_cand in fallback_chain:
        try:
            chapter_files, cached_count, workers_used = _execute_all(enc_cand, force_single_worker=False)
            last_err = None
            break
        except cancellation.TaskCancelled:
            raise
        except Exception as exc:
            last_err = exc
            if enc_cand != "libx264":
                try:
                    chapter_files, cached_count, workers_used = _execute_all(enc_cand, force_single_worker=True)
                    last_err = None
                    break
                except cancellation.TaskCancelled:
                    raise
                except Exception as exc2:
                    last_err = exc2
                    continue
    if last_err is not None:
        raise last_err

    def _ff_quote(p: Path) -> str:
        return "'" + p.resolve().as_posix().replace("'", "'\\''") + "'"

    list_txt = temp_dir / "chapters.txt"
    list_txt.write_text("".join(f"file {_ff_quote(p)}\n" for p in chapter_files), encoding="utf-8")
    stage_mux = final_render_target.with_name(f"{final_render_target.stem}.{uuid.uuid4().hex[:6]}.part.mp4")
    mux_cmd = [
        FFMPEG_EXE, "-y", "-nostdin",
        "-f", "concat", "-safe", "0", "-i", str(list_txt),
    ]
    if has_mixed_audio:
        mux_cmd.extend(["-i", str(mixed_audio_path), "-map", "0:v", "-map", "1:a", "-c:v", "copy", "-c:a", "copy"])
    else:
        first_orig_s = max(0.0, chapters_spec[0]["orig_start_ms"] / 1000.0) if chapters_spec else 0.0
        total_render_s = max(0.05, (chapters_spec[-1]["render_end_ms"] - chapters_spec[0]["render_start_ms"]) / 1000.0) if chapters_spec else 1.0
        if first_orig_s > 0:
            mux_cmd.extend(["-ss", f"{first_orig_s:.3f}"])
        mux_cmd.extend(["-t", f"{total_render_s:.3f}", "-i", str(video_path), "-map", "0:v", "-map", "1:a?", "-c:v", "copy", "-c:a", "aac", "-shortest"])
    mux_cmd.extend(["-movflags", "+faststart", str(stage_mux)])
    try:
        mux_proc = cancellation.run(mux_cmd, cwd=str(temp_dir), capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=1200)
        if mux_proc.returncode != 0 or not stage_mux.exists():
            raise RuntimeError(f"Lỗi ghép các chương xuất video: {(mux_proc.stderr or '')[-500:]}")
        cancellation.check_cancelled()
        final_render_target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage_mux, final_render_target)
    finally:
        stage_mux.unlink(missing_ok=True)

    return {
        "chapters_total": len(chapters_spec),
        "chapters_cached": cached_count,
        "workers_used": workers_used,
        "video_method": "cache" if cached_count == len(chapters_spec) else "encode_chapters",
        "encoder": None if cached_count == len(chapters_spec) else enc_cand,
        "encoder_fallback": enc_cand != active_encoder,
    }


def export_project_video(
    project: Dict[str, Any],
    project_dir: Path,
    output_mp4: Path,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    fast_softsub: bool = False,
    quality_mode: str = "original_crf16",
    custom_output_path: Optional[str] = None,
    use_gpu: bool = True,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """Assemble MP4 and always clean up temporary render artifacts."""
    existed_before = output_mp4.exists()
    temp_dir = project_dir / f"_render_tmp_{int(time.time()*1000)}_{uuid.uuid4().hex[:6]}"
    temp_dir.mkdir(parents=True, exist_ok=True)
    cancel_token = cancellation.CHECK.set(cancel_check)
    try:
        result = _export_project_video_impl(
            project=project,
            project_dir=project_dir,
            output_mp4=output_mp4,
            temp_dir=temp_dir,
            start_sec=start_sec,
            end_sec=end_sec,
            fast_softsub=fast_softsub,
            quality_mode=quality_mode,
            custom_output_path=custom_output_path,
            use_gpu=use_gpu,
            progress_callback=progress_callback,
            cancel_check=cancel_check,
        )
        from backend.studio_clip import verify
        verify(Path(result['output_path']))
        return result
    except cancellation.TaskCancelled:
        if not existed_before: output_mp4.unlink(missing_ok=True)
        raise
    finally:
        cancellation.CHECK.reset(cancel_token)
        shutil.rmtree(temp_dir, ignore_errors=True)


def _export_project_video_impl(
    project: Dict[str, Any],
    project_dir: Path,
    output_mp4: Path,
    temp_dir: Path,
    start_sec: Optional[float] = None,
    end_sec: Optional[float] = None,
    fast_softsub: bool = False,
    quality_mode: str = "original_crf16",
    custom_output_path: Optional[str] = None,
    use_gpu: bool = True,
    progress_callback: Optional[Callable[[int, int, str], None]] = None,
    cancel_check: Optional[Callable[[], bool]] = None,
) -> Dict[str, Any]:
    """
    Assemble MP4 optimized for both short clips and 60+ hour marathon videos.
    """
    from capcut_tts_api.models import SubtitleResult, Utterance

    video_rel = project.get("video_file")
    if not video_rel:
        raise ValueError("Dự án chưa có file video gốc")
    video_path = project_dir / video_rel
    if not video_path.exists():
        raise FileNotFoundError(f"Không tìm thấy video gốc: {video_path}")

    if progress_callback:
        progress_callback(4, 100, "Đang phân tích thông số video gốc & chuẩn bị luồng âm thanh...")

    dims = get_video_dimensions(video_path)
    vw, vh = dims["width"], dims["height"]
    full_dur_sec = (dims["duration_ms"] or 10000) / 1000.0

    clip_start_s = max(0.0, float(start_sec or 0.0))
    if clip_start_s >= full_dur_sec:
        raise ValueError(
            f"Thời gian bắt đầu ({clip_start_s / 60:.1f}p) vượt quá thời lượng video ({full_dur_sec / 60:.1f}p)."
        )
    if end_sec is not None:
        if float(end_sec) <= clip_start_s:
            raise ValueError("Thời gian kết thúc (Đến phút) phải lớn hơn thời gian bắt đầu (Từ phút).")
        clip_end_s = min(full_dur_sec, float(end_sec))
    else:
        clip_end_s = full_dur_sec

    total_dur_sec = max(0.05, clip_end_s - clip_start_s)
    offset_ms = int(round(clip_start_s * 1000))
    limit_ms = int(round(clip_end_s * 1000))

    all_cues: List[Dict[str, Any]] = sorted(
        project.get("cues") or [], key=lambda c: int(c.get("start_ms", 0))
    )
    cues = [
        c
        for c in all_cues
        if int(c.get("end_ms", 0)) > offset_ms and int(c.get("start_ms", 0)) < limit_ms
    ]

    output_mp4.parent.mkdir(parents=True, exist_ok=True)

    blur_regions: List[Dict[str, Any]] = [
        b for b in (project.get("blur_regions") or []) if b.get("enabled", True)
    ]
    from backend.subtitle_engine import source_id
    cfg=project.get('studio') or {}
    layers=cfg.get('layers') or []
    sub_style=dict(project.get('subtitle_style') or {})
    sub_style['_font_signature']=hashlib.sha256(''.join(d['id'] for d in font_manager.catalog()).encode()).hexdigest()
    if layers:
        if fast_softsub or quality_mode=='original_stream_copy':
            raise ValueError('Chọn xuất đầy đủ để ghép lớp phủ.')
        from backend.studio_api import Layer
        layers=[Layer.model_validate(layer).model_dump() for layer in layers]
        sub_style['_layers']=layers
        font_manager.draw_layers(layers,project_dir,vw,vh,temp_dir/'layers.png')
    audio_settings: Dict[str, Any] = project.get("audio_settings") or {}
    tracks_state: Dict[str, Any] = project.get("tracks_state") or {}

    show_blur = not tracks_state.get("blur_muted", False)
    display_mode = sub_style.get("displayMode") or sub_style.get("display_mode") or "vi"
    show_subs = not tracks_state.get("sub_muted", False) and display_mode != "hidden"
    play_tts = not tracks_state.get("tts_muted", False)

    # -------------------------------------------------------------------------
    # STEP 1: Build mixed audio file (`mixed_audio.m4a`)
    # -------------------------------------------------------------------------
    if progress_callback:
        progress_callback(10, 100, "Đang trộn đa kênh âm thanh (Âm gốc + Giọng CapCut TTS + Nhạc nền BGM)...")

    orig_vol = 0.0 if tracks_state.get("video_muted", False) else float(audio_settings.get("original_volume", 0.25))
    tts_master_vol = float(audio_settings.get("tts_volume", 1.25))
    bgm_vol = float(audio_settings.get("bgm_volume", 0.20))
    auto_ducking = bool(audio_settings.get("auto_ducking", True))
    ducking_ratio = float(audio_settings.get("ducking_ratio", 0.20))
    vocal_reduction = bool(audio_settings.get("vocal_reduction", False))

    from backend.pacing_engine import map_time_ms, slice_pacing_segments

    pacing_plan = project.get("pacing_plan") or {}
    raw_pacing_segments = pacing_plan.get("segments") or []
    has_raw_slow = any(abs(float(s.get("video_speed", 1.0)) - 1.0) > 0.005 for s in raw_pacing_segments)
    pacing_segments = (
        slice_pacing_segments(raw_pacing_segments, offset_ms, limit_ms)
        if (pacing_plan.get("enabled") and has_raw_slow)
        else []
    )
    has_slow_segs = any(abs(float(s.get("video_speed", 1.0)) - 1.0) > 0.005 for s in pacing_segments)
    is_stream_copy_mode = bool(fast_softsub or quality_mode == "original_stream_copy")
    use_pacing_slowdown = bool(
        pacing_plan.get("enabled")
        and has_slow_segs
        and not is_stream_copy_mode
    )
    pacing_warning = (
        "Chế độ Nối nhanh (-c:v copy) không làm chậm được video cục bộ; nếu bị lệch tiếng, hãy chọn 'Chất lượng gốc'."
        if (is_stream_copy_mode and pacing_plan.get("enabled") and has_slow_segs)
        else None
    )

    render_cues = cues
    if use_pacing_slowdown:
        mapped_cues = []
        for c in cues:
            mc = dict(c)
            mc["start_ms"] = map_time_ms(pacing_segments, max(offset_ms, int(c.get("start_ms", 0))))
            mc["end_ms"] = max(mc["start_ms"] + 200, map_time_ms(pacing_segments, min(limit_ms, int(c.get("end_ms", 0)))))
            mapped_cues.append(mc)
        render_cues = mapped_cues
        if pacing_segments:
            total_dur_sec = max(1.0, float(pacing_segments[-1]["render_end_ms"]) / 1000.0)

    eff_offset_ms = 0 if use_pacing_slowdown else offset_ms

    valid_tts_cues = []
    if play_tts:
        for c in render_cues:
            if c.get("is_merged_duplicate"):
                continue
            tts_file = c.get("tts_file")
            if tts_file and (project_dir / tts_file).exists():
                valid_tts_cues.append(c)
    if valid_tts_cues:
        # Lock burned-in subtitle start/end to the exact TTS narration schedule (0ms voice-sub offset)
        # while preserving valid_tts_cues unmodified so narration scheduling never double-shifts.
        render_cues = _sync_render_cues_with_narration(render_cues, valid_tts_cues, eff_offset_ms)

    mixed_audio_path = temp_dir / "mixed_audio.m4a"
    audio_cache_dir = project_dir / "_render_cache" / "audio"
    audio_cache_dir.mkdir(parents=True, exist_ok=True)
    bgm_rel = project.get("bgm_file")
    try:
        vid_stat = video_path.stat()
        audio_sig = {
            "v": 1,
            "video": [video_path.name, vid_stat.st_size, vid_stat.st_mtime_ns],
            "clip": [round(clip_start_s, 3), round(clip_end_s, 3), round(total_dur_sec, 3)],
            "vols": [
                round(orig_vol, 3),
                round(tts_master_vol, 3),
                round(bgm_vol, 3),
                bool(play_tts),
                bool(use_pacing_slowdown),
                bool(vocal_reduction),
                bool(auto_ducking),
                round(ducking_ratio, 3),
            ],
            "bgm": str(bgm_rel or ""),
            "pacing": len(pacing_segments),
            "tts": [
                (
                    c.get("tts_file"),
                    int(c.get("start_ms", 0)),
                    int(c.get("end_ms", 0)),
                    round(float(c.get("tts_speed", 1.0)), 3),
                    round(float(c.get("volume", 1.0)), 3),
                )
                for c in valid_tts_cues
            ],
        }
        audio_cache_key = hashlib.sha256(
            json.dumps(audio_sig, sort_keys=True, ensure_ascii=False).encode("utf-8")
        ).hexdigest()[:24]
    except Exception:
        audio_cache_key = ""
    audio_cache_file = audio_cache_dir / f"mixed_{audio_cache_key}.m4a" if audio_cache_key else None
    has_mixed_audio = False

    if audio_cache_file and audio_cache_file.is_file() and audio_cache_file.stat().st_size > 1024:
        shutil.copy2(audio_cache_file, mixed_audio_path)
        has_mixed_audio = True
        if progress_callback:
            progress_callback(18, 100, "⚡ Tái sử dụng Master Audio (mixed_audio.m4a) từ cache...")
    else:
        # Assemble timeline narration track directly as lossless 24kHz PCM (eliminates double AAC encode!)
        narration_track_path = None
        if valid_tts_cues:
            narration_track_path = _build_timeline_narration_track(
                project_dir=project_dir,
                cues=valid_tts_cues,
                total_dur_sec=total_dur_sec,
                offset_ms=eff_offset_ms,
                temp_dir=temp_dir,
                return_pcm=True,
            )

        bed = video_path
        source_has_audio = _video_has_audio_stream(bed)
        paced_orig_pcm = None
        audio_inputs = []
        use_silent_bed = (not source_has_audio) or (use_pacing_slowdown and orig_vol <= 0.01)
        if not use_silent_bed:
            if use_pacing_slowdown and orig_vol > 0.01 and len(pacing_segments) > 25:
                paced_orig_pcm = _build_paced_orig_audio_pcm(
                    bed,
                    pacing_segments,
                    total_dur_sec,
                    temp_dir,
                    clip_start_s=clip_start_s,
                    clip_end_s=clip_end_s,
                )
            if paced_orig_pcm and paced_orig_pcm.exists():
                audio_inputs.extend(["-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(paced_orig_pcm)])
            else:
                if clip_start_s > 0:
                    audio_inputs.extend(["-ss", f"{clip_start_s:.2f}"])
                if not use_pacing_slowdown:
                    audio_inputs.extend(["-t", f"{total_dur_sec:.3f}"])
                audio_inputs.extend(["-i", str(bed)])
        else:
            # Silent or muted-with-pacing base bed matching exact total_dur_sec so amix never truncates TTS/BGM
            audio_inputs.extend(["-f", "lavfi", "-t", f"{total_dur_sec:.3f}", "-i", "anullsrc=r=24000:cl=mono"])
            orig_vol = 0.0

        filter_parts = []
        orig_chain = "[0:a]"
        if use_pacing_slowdown and not use_silent_bed and orig_vol > 0.01 and not paced_orig_pcm:
            filter_parts.append(_build_pacing_audio_filter(pacing_segments, "[0:a]", "[a_orig_paced]", base_orig_ms=offset_ms))
            orig_chain = "[a_orig_paced]"
        orig_filters = [f"volume={orig_vol:.3f}"]
        if vocal_reduction and orig_vol > 0.01:
            orig_filters.append("equalizer=f=1000:width_type=h:width=1800:g=-9")
        orig_filters.append(f"apad=whole_dur={total_dur_sec:.3f}")
        filter_parts.append(f"{orig_chain}{','.join(orig_filters)}[a_orig_raw]")

        has_tts = bool(narration_track_path and narration_track_path.exists())
        if has_tts:
            tts_idx = audio_inputs.count("-i")
            if narration_track_path.suffix.lower() == ".pcm":
                audio_inputs.extend(["-f", "s16le", "-ar", "24000", "-ac", "1", "-i", str(narration_track_path)])
            else:
                audio_inputs.extend(["-i", str(narration_track_path)])
            if auto_ducking and orig_vol > 0.01 and ducking_ratio > 0.01:
                sc_ratio = max(1.0, min(20.0, 1.0 + ducking_ratio * 24.0))
                filter_parts.append(f"[{tts_idx}:a]volume={tts_master_vol:.3f},asplit=2[a_tts_sc][a_tts]")
                filter_parts.append(
                    f"[a_orig_raw][a_tts_sc]sidechaincompress=threshold=0.015:ratio={sc_ratio:.1f}:attack=40:release=250:makeup=1[a_orig]"
                )
            else:
                filter_parts.append("[a_orig_raw]acopy[a_orig]")
                filter_parts.append(f"[{tts_idx}:a]volume={tts_master_vol:.3f}[a_tts]")
            mix_labels = ["[a_orig]", "[a_tts]"]
        else:
            filter_parts.append("[a_orig_raw]acopy[a_orig]")
            mix_labels = ["[a_orig]"]

        has_bgm = bool(bgm_rel and (project_dir / bgm_rel).exists() and bgm_vol > 0.01)
        if has_bgm:
            bgm_idx = audio_inputs.count("-i")
            audio_inputs.extend(["-stream_loop", "-1", "-i", str(project_dir / bgm_rel)])
            lbl = "[a_bgm]"
            filter_parts.append(f"[{bgm_idx}:a]volume={bgm_vol:.3f},atrim=0:{total_dur_sec:.2f}{lbl}")
            mix_labels.append(lbl)

        if len(mix_labels) > 1:
            filter_parts.append(
                f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=0:normalize=0,alimiter=limit=0.97:attack=5:release=50[a_out]"
            )
        else:
            filter_parts.append("[a_orig]alimiter=limit=0.97:attack=5:release=50[a_out]")

        audio_filter_str = ";".join(filter_parts)
        audio_cmd = [FFMPEG_EXE, "-y", *audio_inputs]
        if len(audio_filter_str) >= 6000:
            audio_filter_script = temp_dir / "audio_filter.txt"
            audio_filter_script.write_text(audio_filter_str, encoding="utf-8")
            audio_cmd.extend(["-/filter_complex", str(audio_filter_script)])
        else:
            audio_cmd.extend(["-filter_complex", audio_filter_str])
        audio_cmd.extend([
            "-map",
            "[a_out]",
            "-t",
            f"{total_dur_sec:.3f}",
            "-ar",
            "48000",
            "-ac",
            "2",
            "-c:a",
            "aac",
            "-b:a",
            "192k",
            str(mixed_audio_path),
        ])
        audio_proc = cancellation.run(audio_cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=max(900, int(total_dur_sec * 0.25)))
        if narration_track_path and narration_track_path.suffix.lower() == ".pcm":
            narration_track_path.unlink(missing_ok=True)
        if paced_orig_pcm and paced_orig_pcm.exists():
            paced_orig_pcm.unlink(missing_ok=True)
        has_mixed_audio = audio_proc.returncode == 0 and mixed_audio_path.exists()
        if not has_mixed_audio and (has_tts or has_bgm or bed != video_path):
            raise RuntimeError(f"Lỗi trộn âm thanh FFmpeg (TTS/BGM): {(audio_proc.stderr or '')[-500:]}")
        if has_mixed_audio and audio_cache_file:
            try:
                tmp_ac = audio_cache_dir / f"{audio_cache_file.stem}_{os.getpid()}.tmp"
                shutil.copy2(mixed_audio_path, tmp_ac)
                os.replace(tmp_ac, audio_cache_file)
                cached_audios = sorted(audio_cache_dir.glob("mixed_*.m4a"), key=lambda p: p.stat().st_mtime)
                for old_a in cached_audios[:-3]:
                    old_a.unlink(missing_ok=True)
            except OSError:
                pass

    # -------------------------------------------------------------------------
    # FAST SOFTSUB / ORIGINAL STREAM-COPY MODE (500x speed, 100% original video stream!)
    # -------------------------------------------------------------------------
    if fast_softsub or quality_mode == "original_stream_copy":
        if progress_callback:
            progress_callback(45, 100, "⚡ Đang đóng gói luồng Video Gốc 100% (-c:v copy) siêu tốc...")
        srt_path = temp_dir / "softsub.srt"
        utts: List[Utterance] = []
        if show_subs:
            for c in cues:
                zh = (c.get("source_text") or "").strip()
                vi = (c.get("translated_text") or "").strip()
                if display_mode == "zh":
                    txt = zh or vi
                elif display_mode == "bilingual":
                    txt = f"{vi}\n{zh}" if (vi and zh) else (vi or zh)
                else:
                    txt = vi or zh
                if txt:
                    s_ms = max(0, int(c["start_ms"]) - offset_ms)
                    e_ms = max(s_ms + 100, int(c["end_ms"]) - offset_ms)
                    utts.append(Utterance(text=txt, start_time=s_ms, end_time=e_ms))
            if utts:
                SubtitleResult(utterances=utts).write_srt(srt_path)
        stage_fast = output_mp4.with_name(f"{output_mp4.stem}.{uuid.uuid4().hex[:6]}.part.mp4")
        cmd = [FFMPEG_EXE, "-y"]
        if clip_start_s > 0:
            cmd.extend(["-ss", f"{clip_start_s:.2f}"])
        cmd.extend(["-i", str(video_path)])
        if has_mixed_audio:
            cmd.extend(["-i", str(mixed_audio_path)])
        if utts:
            cmd.extend(["-i", str(srt_path)])

        cmd.extend(["-t", f"{total_dur_sec:.3f}", "-map", "0:v"])
        if has_mixed_audio:
            cmd.extend(["-map", "1:a", "-c:a", "copy"])
        else:
            cmd.extend(["-map", "0:a?", "-c:a", "copy"])

        if utts:
            srt_in_idx = 2 if has_mixed_audio else 1
            cmd.extend(["-map", f"{srt_in_idx}:0", "-c:s", "mov_text", "-metadata:s:s:0", "language=vie"])

        cmd.extend(["-c:v", "copy", "-movflags", "+faststart", str(stage_fast)])
        try:
            _run_ffmpeg_with_progress(
                cmd,
                temp_dir,
                total_dur_sec,
                progress_callback,
                stage_label="⚡ Đang xuất Siêu Tốc Chất Lượng Gốc (-c:v copy)",
                base_pct=45,
                span_pct=53,
                cancel_check=cancel_check,
            )
            cancellation.check_cancelled()
            os.replace(stage_fast, output_mp4)
        finally:
            stage_fast.unlink(missing_ok=True)
        saved_custom_path = None
        cancellation.check_cancelled()
        if custom_output_path:
            dest = _resolve_custom_export_dest(custom_output_path, output_mp4.name)
            dest.parent.mkdir(parents=True, exist_ok=True)
            if output_mp4.resolve() != dest.resolve():
                cancellation.copy_file(output_mp4, dest)
            saved_custom_path = str(dest)
        if progress_callback:
            progress_callback(100, 100, "✅ Đã xuất xong video chất lượng gốc!")
        return {
            "output_path": saved_custom_path or str(output_mp4),
            "custom_output_path": saved_custom_path,
            "size_bytes": output_mp4.stat().st_size,
            "duration_sec": round(total_dur_sec, 2),
            "pacing_warning": pacing_warning,
            "video_method": "copy",
        }

    # -------------------------------------------------------------------------
    # SMART VIDEO CACHE: Audio-Only Re-mux when visual inputs are unchanged
    # -------------------------------------------------------------------------
    final_render_target = output_mp4
    saved_custom_path = None
    if custom_output_path:
        dest = _resolve_custom_export_dest(custom_output_path, output_mp4.name)
        dest.parent.mkdir(parents=True, exist_ok=True)
        final_render_target = dest
        saved_custom_path = str(dest)

    src_fps_str = _probe_video_fps(video_path)
    target_gop = max(24, int(round(float(src_fps_str) * 2)))
    best_encoder = detect_best_encoder() if use_gpu else "libx264"

    vid_settings = project.get("video_settings") or audio_settings.get("video_settings") or {}
    video_signature = _compute_video_signature(
        video_path=video_path,
        clip_start_s=clip_start_s,
        clip_end_s=clip_end_s,
        quality_mode=quality_mode,
        use_pacing_slowdown=use_pacing_slowdown,
        pacing_segments=pacing_segments,
        vid_settings=vid_settings,
        show_blur=show_blur,
        blur_regions=blur_regions,
        show_subs=show_subs,
        sub_style=sub_style,
        render_cues=render_cues,
        encoder=best_encoder,
    )
    if _try_audio_only_remux(
        project_dir=project_dir,
        signature=video_signature,
        final_render_target=final_render_target,
        mixed_audio_path=mixed_audio_path,
        has_mixed_audio=has_mixed_audio,
        video_path=video_path,
        temp_dir=temp_dir,
        total_dur_sec=total_dur_sec,
        progress_callback=progress_callback,
        cancel_check=cancel_check,
        clip_start_s=clip_start_s,
    ):
        if progress_callback:
            progress_callback(100, 100, "⚡ Đã ghép xong âm thanh mới từ Video Cache!")
        return {
            "output_path": saved_custom_path or str(final_render_target),
            "custom_output_path": saved_custom_path,
            "size_bytes": final_render_target.stat().st_size,
            "duration_sec": round(total_dur_sec, 2),
            "pacing_applied": use_pacing_slowdown,
            "video_cache_hit": True,
            "video_method": "cache",
        }

    # -------------------------------------------------------------------------
    # STEP 2A / 2B: PARALLEL CHAPTER RENDER + CHAPTER CACHE
    #   - 2A: Paced video with many segments or a long timeline
    #   - 2B: Non-paced long video (>= _PARALLEL_CHAPTER_MIN_SEC) with visual filters
    # -------------------------------------------------------------------------
    b_val = float(vid_settings.get("brightness", 1.0))
    c_val = float(vid_settings.get("contrast", 1.0))
    s_val = float(vid_settings.get("saturation", 1.0))
    has_color_fx = abs(b_val - 1.0) > 0.02 or abs(c_val - 1.0) > 0.02 or abs(s_val - 1.0) > 0.02
    has_blur_fx = bool(
        show_blur
        and any(
            float(b.get("end_ms") or limit_ms) > offset_ms and float(b.get("start_ms", 0)) < limit_ms
            for b in blur_regions
        )
    )
    has_sub_fx = bool(show_subs and render_cues)
    has_visual_filters = has_color_fx or has_blur_fx or has_sub_fx or bool(layers)

    chapters_spec: List[Dict[str, Any]] = []
    if use_pacing_slowdown and (len(pacing_segments) > 35 or total_dur_sec > 360):
        chapters_spec = _paced_chapters(pacing_segments)
    elif not use_pacing_slowdown and has_visual_filters and total_dur_sec >= _PARALLEL_CHAPTER_MIN_SEC:
        fps_f = max(15.0, float(src_fps_str))
        ch_step_ms = max(1000, int(round(round(_CHAPTER_DURATION_SEC * fps_f) / fps_f * 1000)))
        cur_ms = offset_ms
        while cur_ms < limit_ms:
            nxt_ms = min(limit_ms, cur_ms + ch_step_ms)
            # Avoid tiny trailing sliver (< 15% of chapter duration)
            if limit_ms - nxt_ms < int(ch_step_ms * 0.15):
                nxt_ms = limit_ms
            chapters_spec.append({
                "orig_start_ms": cur_ms,
                "orig_end_ms": nxt_ms,
                "render_start_ms": cur_ms,
                "render_end_ms": nxt_ms,
                "pacing_segs": None,
            })
            cur_ms = nxt_ms

    if chapters_spec:
        src_kbps = _probe_video_bitrate_kbps(video_path)
        target_kbps, maxrate_kbps, crf_val = _compute_adaptive_bitrate(src_kbps, vw, vh, quality_mode)

        ch_stats = _render_chapters_parallel(
            chapters_spec=chapters_spec,
            video_path=video_path,
            project_dir=project_dir,
            temp_dir=temp_dir,
            final_render_target=final_render_target,
            mixed_audio_path=mixed_audio_path,
            has_mixed_audio=has_mixed_audio,
            vw=vw,
            vh=vh,
            src_fps_str=src_fps_str,
            target_gop=target_gop,
            target_kbps=target_kbps,
            maxrate_kbps=maxrate_kbps,
            crf_val=crf_val,
            quality_mode=quality_mode,
            active_encoder=best_encoder,
            vid_settings=vid_settings,
            show_blur=show_blur,
            blur_regions=blur_regions,
            limit_ms=limit_ms,
            show_subs=show_subs,
            render_cues=render_cues,
            sub_style=sub_style,
            pacing_segments=pacing_segments if use_pacing_slowdown else None,
            progress_callback=progress_callback,
        )
        _save_video_cache_meta(project_dir, video_signature, final_render_target)
        if progress_callback:
            progress_callback(100, 100, "✅ Đã xuất xong video hoàn chỉnh!")
        return {
            "output_path": saved_custom_path or str(final_render_target),
            "custom_output_path": saved_custom_path,
            "size_bytes": final_render_target.stat().st_size,
            "duration_sec": round(total_dur_sec, 2),
            "pacing_applied": use_pacing_slowdown,
            **ch_stats,
        }

    # -------------------------------------------------------------------------
    # STEP 2: Video Filter Complex (Pacing Slow-down + Blur + Subtitles + Smart Bitrate)
    # -------------------------------------------------------------------------
    video_inputs = []
    if clip_start_s > 0:
        video_inputs.extend(["-ss", f"{clip_start_s:.2f}"])
    if not use_pacing_slowdown:
        video_inputs.extend(["-t", f"{total_dur_sec:.3f}"])
    video_inputs.extend(["-i", str(video_path)])
    if has_mixed_audio:
        video_inputs.extend(["-i", str(mixed_audio_path)])

    v_filters = []
    cur_v = "[0:v]"
    step_counter = 0

    if use_pacing_slowdown:
        step_counter += 1
        next_v = f"[v_paced_{step_counter}]"
        v_filters.append(_build_pacing_video_filter(pacing_segments, cur_v, next_v, base_orig_ms=offset_ms))
        cur_v = next_v

    # Apply Color Adjustments (Brightness, Contrast, Saturation) & Video FX
    vid_settings = project.get("video_settings") or audio_settings.get("video_settings") or {}
    b_val = float(vid_settings.get("brightness", 1.0))
    c_val = float(vid_settings.get("contrast", 1.0))
    s_val = float(vid_settings.get("saturation", 1.0))
    if abs(b_val - 1.0) > 0.02 or abs(c_val - 1.0) > 0.02 or abs(s_val - 1.0) > 0.02:
        step_counter += 1
        next_v = f"[v_color_{step_counter}]"
        ff_b = round(b_val - 1.0, 3)
        v_filters.append(f"{cur_v}eq=brightness={ff_b}:contrast={c_val:.2f}:saturation={s_val:.2f}{next_v}")
        cur_v = next_v

    if show_blur and blur_regions:
        for b_idx, b in enumerate(blur_regions):
            raw_b_start = float(b.get("start_ms", 0))
            raw_b_end = float(b.get("end_ms") or limit_ms)
            if raw_b_end <= offset_ms or raw_b_start >= limit_ms:
                continue
            bx = max(0, min(vw - 16, int(round((float(b.get("x_pct", 8.0)) / 100.0) * vw))))
            by = max(0, min(vh - 16, int(round((float(b.get("y_pct", 80.0)) / 100.0) * vh))))
            bw = max(16, min(vw - bx, int(round((float(b.get("w_pct", 84.0)) / 100.0) * vw))))
            bh = max(16, min(vh - by, int(round((float(b.get("h_pct", 12.0)) / 100.0) * vh))))
            bw = (bw // 2) * 2
            bh = (bh // 2) * 2
            sigma = max(2, min(60, int(b.get("sigma", 22))))
            mode = b.get("mode", "gaussian")
            if use_pacing_slowdown:
                b_start = map_time_ms(pacing_segments, int(raw_b_start)) / 1000.0
                b_end = max(b_start + 0.1, map_time_ms(pacing_segments, int(min(raw_b_end, float(limit_ms)))) / 1000.0)
            else:
                b_start = max(0.0, (raw_b_start - offset_ms) / 1000.0)
                b_end = max(b_start + 0.1, (min(raw_b_end, float(limit_ms)) - offset_ms) / 1000.0)

            step_counter += 1
            next_v = f"[v_blur_{step_counter}]"
            if mode == "delogo":
                dbx = max(2, min(vw - 6, bx))
                dby = max(2, min(vh - 6, by))
                dbw = max(4, min(vw - 2 - dbx, bw))
                dbh = max(4, min(vh - 2 - dby, bh))
                v_filters.append(
                    f"{cur_v}delogo=x={dbx}:y={dby}:w={dbw}:h={dbh}:show=0:enable='between(t,{b_start:.2f},{b_end:.2f})'{next_v}"
                )
            elif mode == "dark_bar":
                v_filters.append(
                    f"{cur_v}drawbox=x={bx}:y={by}:w={bw}:h={bh}:color=black@0.72:t=fill:enable='between(t,{b_start:.2f},{b_end:.2f})'{next_v}"
                )
            else:
                avg_r = max(2, min(min(bw, bh) // 2 - 1, sigma))
                en_expr = f"enable='between(t,{b_start:.2f},{b_end:.2f})'"
                v_filters.append(
                    f"{cur_v}split=2[v_main_{b_idx}][v_crop_{b_idx}];"
                    f"[v_crop_{b_idx}]crop={bw}:{bh}:{bx}:{by},avgblur=sizeX={avg_r}:sizeY={avg_r}:{en_expr}[v_blurred_{b_idx}];"
                    f"[v_main_{b_idx}][v_blurred_{b_idx}]overlay={bx}:{by}:{en_expr}{next_v}"
                )
            cur_v = next_v

    if show_subs and render_cues:
        ass_file = temp_dir / "subtitles_render.ass"
        write_ass_subtitles_for_long_video(ass_file, render_cues, sub_style, vw, vh, offset_ms=eff_offset_ms)
        step_counter += 1
        next_v = f"[v_sub_{step_counter}]"
        v_filters.append(f"{cur_v}{_ass_filter_arg('subtitles_render.ass')}{next_v}")
        cur_v = next_v

    if layers:
        v_filters.append(f"movie=layers.png[art];{cur_v}[art]overlay=0:0[v_layers]")
        cur_v="[v_layers]"
    # Ensure even dimensions for libx264 (yuv420p) when filters are active
    if v_filters and (vw % 2 != 0 or vh % 2 != 0):
        step_counter += 1
        next_v = f"[v_even_{step_counter}]"
        v_filters.append(f"{cur_v}pad=ceil(iw/2)*2:ceil(ih/2)*2{next_v}")
        cur_v = next_v

    cmd = [FFMPEG_EXE, "-y", *video_inputs]
    if v_filters:
        video_filter_str = ";".join(v_filters)
        if len(video_filter_str) >= 6000:
            video_filter_script = temp_dir / "video_filter.txt"
            video_filter_script.write_text(video_filter_str, encoding="utf-8")
            cmd.extend(["-/filter_complex", str(video_filter_script), "-map", cur_v])
        else:
            cmd.extend(["-filter_complex", video_filter_str, "-map", cur_v])
    else:
        cmd.extend(["-map", "0:v"])

    if has_mixed_audio:
        cmd.extend(["-map", "1:a", "-c:a", "copy"])
    else:
        cmd.extend(["-map", "0:a?", "-c:a", "aac"])

    # Atomic staging path on the same filesystem so cancelling mid-render never corrupts an existing destination MP4
    stage_target = final_render_target.with_name(f"{final_render_target.stem}.{uuid.uuid4().hex[:6]}.part.mp4")
    actual_encoder = None
    try:
        # If no visual filters are active at all, we can even copy video stream 100% losslessly!
        if not v_filters:
            cmd.extend(["-t", f"{total_dur_sec:.3f}", "-c:v", "copy", "-movflags", "+faststart", str(stage_target)])
            _run_ffmpeg_with_progress(
                cmd,
                temp_dir,
                total_dur_sec,
                progress_callback,
                stage_label="⚡ Đang xuất Video Luồng Gốc (-c:v copy)",
                base_pct=22,
                span_pct=76,
                cancel_check=cancel_check,
            )
        else:
            src_kbps = _probe_video_bitrate_kbps(video_path)
            target_kbps, maxrate_kbps, crf_val = _compute_adaptive_bitrate(src_kbps, vw, vh, quality_mode)

            fallback_chain = get_encoder_fallback_chain(best_encoder)
            last_render_err: Optional[Exception] = None
            for enc_cand in fallback_chain:
                enc_args, enc_label = build_video_encoder_args(
                    enc_cand,
                    target_kbps,
                    maxrate_kbps,
                    crf_val,
                    gop=target_gop,
                    cpu_preset=("faster" if quality_mode == "fast_long_film" else "veryfast"),
                )
                hw_dec_args = get_hwaccel_decode_args(enc_cand)
                decode_modes = [hw_dec_args, []] if hw_dec_args else [[]]
                succeeded = False
                for dec_prefix in decode_modes:
                    # Insert `-hwaccel <acc>` right before the video input (`cmd[2:]`)
                    run_cmd = cmd[:2] + dec_prefix + cmd[2:] + [
                        "-t",
                        f"{total_dur_sec:.3f}",
                        *enc_args,
                        "-movflags",
                        "+faststart",
                        str(stage_target),
                    ]
                    try:
                        _run_ffmpeg_with_progress(
                            run_cmd,
                            temp_dir,
                            total_dur_sec,
                            progress_callback,
                            stage_label=enc_label,
                            base_pct=22,
                            span_pct=76,
                            cancel_check=cancel_check,
                        )
                        actual_encoder = enc_cand
                        last_render_err = None
                        succeeded = True
                        break
                    except cancellation.TaskCancelled:
                        raise
                    except Exception as exc:
                        if cancel_check and cancel_check():
                            raise
                        stage_target.unlink(missing_ok=True)
                        last_render_err = exc
                if succeeded:
                    break
            if last_render_err is not None:
                raise last_render_err

        cancellation.check_cancelled()
        final_render_target.parent.mkdir(parents=True, exist_ok=True)
        os.replace(stage_target, final_render_target)
    finally:
        stage_target.unlink(missing_ok=True)
    _save_video_cache_meta(project_dir, video_signature, final_render_target)
    if progress_callback:
        progress_callback(100, 100, "✅ Đã xuất xong video hoàn chỉnh!")

    return {
        "output_path": saved_custom_path or str(final_render_target),
        "custom_output_path": saved_custom_path,
        "size_bytes": final_render_target.stat().st_size,
        "duration_sec": round(total_dur_sec, 2),
        "pacing_applied": use_pacing_slowdown,
        "video_method": "encode" if actual_encoder else "copy",
        "encoder": actual_encoder,
        "encoder_fallback": bool(actual_encoder and actual_encoder != best_encoder),
    }

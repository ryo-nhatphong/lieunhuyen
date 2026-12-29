"""
CineWeave Studio — 5-Tier Hardware Profile & Auto-Detection Engine (v3.4.3).

Tiers (ordered low -> ultra):
  - low      : <= GTX 1660S / GTX 1650 / iGPU / <= 8 threads / < 16 GB RAM (anti-freeze)
  - mid      : RTX 2060 / 2060S .. RTX 4060 / 4060 Ti (balanced)
  - mid_high : RTX 4070 / 4070S / 4070 Ti / 3080 (fast & stable, ~v3.4.2 default)
  - high     : RTX 5070 Ti / 5080 / 4080 / 4090 (high performance)
  - ultra    : RTX 5090 / >= 28 GB VRAM flagship (unbounded max speed)
"""

from __future__ import annotations

import ctypes
import os
import re
import subprocess
import threading
from typing import Any, Dict, List, Optional, Tuple

_CREATE_NO_WINDOW = 0x08000000 if os.name == "nt" else 0
_BELOW_NORMAL_PRIORITY_CLASS = 0x00004000
_NORMAL_PRIORITY_CLASS = 0x00000020
_ABOVE_NORMAL_PRIORITY_CLASS = 0x00008000

TIER_ORDER: Tuple[str, ...] = ("low", "mid", "mid_high", "high", "ultra")
TIER_RANK: Dict[str, int] = {name: idx for idx, name in enumerate(TIER_ORDER)}

TIER_DEFINITIONS: Dict[str, Dict[str, Any]] = {
    "low": {
        "id": "low",
        "label_vi": "Thấp (Chống đơ)",
        "label_en": "Low (Anti-Freeze)",
        "badge": "🛡️ Thấp",
        "target_vi": "GTX 1660S trở xuống (i3-12100F + 1650, i5-12400F + 1660S, không GPU)",
        "target_en": "GTX 1660S and below (GTX 1650, iGPU, <= 8 threads)",
        "description_vi": "Ưu tiên chống đơ máy, hạ ưu tiên tiến trình, giới hạn luồng CPU/VRAM. Chậm hơn nhưng luôn mượt.",
        "description_en": "Prioritizes system stability with low process priority and conservative CPU/VRAM limits.",
        "process_priority": "below_normal",
        "use_gpu": True,
        "render_workers": 1,
        "ffmpeg_threads": 2,
        "default_quality_mode": "fast_long_film",
        "ocr_allow_gpu": False,  # dynamically upgraded to True only when VRAM >= 5.5 GB
        "ocr_hwaccel_decode": False,
        "ocr_ffmpeg_threads": 1,
        "ocr_cpu_engines": 1,
        "ocr_intra_threads": 2,
        "ocr_chunk_workers": 1,
        "ocr_batch_size": 4,
        "ocr_fps": 3.5,
        "ocr_target_w": 960,
        "pcm_workers": 2,
        "download_threads": 4,
    },
    "mid": {
        "id": "mid",
        "label_vi": "Trung (Cân bằng)",
        "label_en": "Medium (Balanced)",
        "badge": "⚖️ Trung",
        "target_vi": "RTX 2060 / 2060S → RTX 4060 / 4060 Ti (i5-12400F + 2060S / 4060)",
        "target_en": "RTX 2060/2060S through RTX 4060/4060 Ti",
        "description_vi": "Cân bằng tốc độ và độ ổn định cho phim dài 2–4 tiếng, vẫn dùng máy nhẹ nhàng được.",
        "description_en": "Balances rendering/OCR speed and desktop responsiveness for 2-4h projects.",
        "process_priority": "below_normal",
        "use_gpu": True,
        "render_workers": 2,
        "ffmpeg_threads": 4,
        "default_quality_mode": "original_crf16",
        "ocr_allow_gpu": True,
        "ocr_hwaccel_decode": True,
        "ocr_ffmpeg_threads": 2,
        "ocr_cpu_engines": 2,
        "ocr_intra_threads": 4,
        "ocr_chunk_workers": 2,
        "ocr_batch_size": 8,
        "ocr_fps": 4.0,
        "ocr_target_w": 1024,
        "pcm_workers": 4,
        "download_threads": 8,
    },
    "mid_high": {
        "id": "mid_high",
        "label_vi": "Trung Cao (Nhanh ổn định)",
        "label_en": "Mid-High (Fast & Stable)",
        "badge": "🚀 Trung Cao",
        "target_vi": "i5-14600KF + RTX 4070 / 4070S / 4070 Ti / 3080",
        "target_en": "RTX 4070 / 4070S / 4070 Ti / 3080 class",
        "description_vi": "Chạy nhanh tương đương chuẩn v3.4.2, giữ mát và ổn định cho phim dài nhiều tập.",
        "description_en": "Fast multi-worker pipeline matching v3.4.2 defaults with smooth sustained throughput.",
        "process_priority": "normal",
        "use_gpu": True,
        "render_workers": 3,
        "ffmpeg_threads": 6,
        "default_quality_mode": "original_crf16",
        "ocr_allow_gpu": True,
        "ocr_hwaccel_decode": True,
        "ocr_ffmpeg_threads": 2,
        "ocr_cpu_engines": 2,
        "ocr_intra_threads": 6,
        "ocr_chunk_workers": 3,
        "ocr_batch_size": 8,
        "ocr_fps": 4.0,
        "ocr_target_w": 1024,
        "pcm_workers": 6,
        "download_threads": 12,
    },
    "high": {
        "id": "high",
        "label_vi": "Cao (Hiệu năng mạnh)",
        "label_en": "High (Performance)",
        "badge": "⚡ Cao",
        "target_vi": "Từ RTX 5070 Ti trở lên (RTX 5070 Ti / 5080 / 4080 / 4090)",
        "target_en": "RTX 5070 Ti / 5080 / 4080 / 4090 (16-24 GB VRAM)",
        "description_vi": "Mở rộng luồng GPU/NVENC và OCR batch lớn để rút ngắn tối đa thời gian xử lý phim dài.",
        "description_en": "High-concurrency GPU encoding and large-batch OCR for high-end workstations.",
        "process_priority": "above_normal",
        "use_gpu": True,
        "render_workers": 5,
        "ffmpeg_threads": 0,
        "default_quality_mode": "original_crf16",
        "ocr_allow_gpu": True,
        "ocr_hwaccel_decode": True,
        "ocr_ffmpeg_threads": 4,
        "ocr_cpu_engines": 3,
        "ocr_intra_threads": 8,
        "ocr_chunk_workers": 4,
        "ocr_batch_size": 12,
        "ocr_fps": 4.0,
        "ocr_target_w": 1280,
        "pcm_workers": 10,
        "download_threads": 16,
    },
    "ultra": {
        "id": "ultra",
        "label_vi": "Siêu Cao (5090 · Không giới hạn)",
        "label_en": "Ultra (5090 · Unbounded)",
        "badge": "🔥 Siêu Cao",
        "target_vi": "RTX 5090 / GPU ≥ 28 GB VRAM + CPU đầu bảng (i9-12900K+)",
        "target_en": "RTX 5090 / >= 28 GB VRAM flagship workstation",
        "description_vi": "Vượt mức Cao — mở tối đa không giới hạn worker NVENC, OCR batch 20, full luồng CPU cho tốc độ tối thượng.",
        "description_en": "Beyond High — unbounded multi-NVENC render workers, batch-20 GPU OCR, and full CPU threading.",
        "process_priority": "above_normal",
        "use_gpu": True,
        "render_workers": 8,
        "ffmpeg_threads": 0,
        "default_quality_mode": "original_crf16",
        "ocr_allow_gpu": True,
        "ocr_hwaccel_decode": True,
        "ocr_ffmpeg_threads": 4,
        "ocr_cpu_engines": 4,
        "ocr_intra_threads": 12,
        "ocr_chunk_workers": 6,
        "ocr_batch_size": 20,
        "ocr_fps": 4.0,
        "ocr_target_w": 1280,
        "pcm_workers": 16,
        "download_threads": 20,
    },
}

_SPECS_CACHE: Optional[Dict[str, Any]] = None
_SPECS_LOCK = threading.Lock()


def _detect_ram_gb() -> float:
    if os.name == "nt":
        try:
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [
                    ("dwLength", ctypes.c_ulong),
                    ("dwMemoryLoad", ctypes.c_ulong),
                    ("ullTotalPhys", ctypes.c_ulonglong),
                    ("ullAvailPhys", ctypes.c_ulonglong),
                    ("ullTotalPageFile", ctypes.c_ulonglong),
                    ("ullAvailPageFile", ctypes.c_ulonglong),
                    ("ullTotalVirtual", ctypes.c_ulonglong),
                    ("ullAvailVirtual", ctypes.c_ulonglong),
                    ("ullAvailExtendedVirtual", ctypes.c_ulonglong),
                ]

            stat = MEMORYSTATUSEX()
            stat.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(stat)):
                return round(stat.ullTotalPhys / (1024 ** 3), 1)
        except Exception:
            pass
    else:
        try:
            with open("/proc/meminfo", "r", encoding="utf-8") as fh:
                for line in fh:
                    if line.startswith("MemTotal:"):
                        kb = int(line.split()[1])
                        return round(kb / (1024 ** 2), 1)
        except Exception:
            pass
    return 16.0


def _detect_gpu_info() -> Tuple[str, float, str]:
    """Return (gpu_name, vram_gb, vendor). Never raises."""
    # 1. Fast NVIDIA query (exact VRAM even > 4 GB)
    try:
        res = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            capture_output=True,
            text=True,
            timeout=3,
            creationflags=_CREATE_NO_WINDOW,
        )
        if res.returncode == 0 and (res.stdout or "").strip():
            best_name = ""
            best_mb = 0.0
            for raw_line in res.stdout.strip().splitlines():
                parts = [p.strip() for p in raw_line.split(",")]
                if len(parts) >= 2:
                    try:
                        mb = float(parts[1])
                    except ValueError:
                        mb = 0.0
                    if mb >= best_mb:
                        best_mb = mb
                        best_name = parts[0]
            if best_name:
                return best_name, round(best_mb / 1024.0, 1), "nvidia"
    except Exception:
        pass

    # 2. Windows fallback via PowerShell CIM (covers AMD/Intel)
    if os.name == "nt":
        try:
            res = subprocess.run(
                [
                    "powershell",
                    "-NoProfile",
                    "-Command",
                    "Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM | ConvertTo-Json -Compress",
                ],
                capture_output=True,
                text=True,
                timeout=4,
                creationflags=_CREATE_NO_WINDOW,
            )
            if res.returncode == 0 and (res.stdout or "").strip():
                import json as _json
                raw = _json.loads(res.stdout.strip())
                items = raw if isinstance(raw, list) else [raw]
                best_name, best_gb, best_vendor = "", 0.0, "none"
                for item in items:
                    name = str((item or {}).get("Name") or "").strip()
                    if not name:
                        continue
                    ram_bytes = float((item or {}).get("AdapterRAM") or 0)
                    gb = round(ram_bytes / (1024 ** 3), 1) if ram_bytes > 0 else 0.0
                    low = name.lower()
                    vendor = "nvidia" if "nvidia" in low else ("amd" if ("amd" in low or "radeon" in low) else ("intel" if "intel" in low else "other"))
                    # Prefer discrete GPU over Intel UHD/Iris when both exist
                    score = gb + (100.0 if vendor in ("nvidia", "amd") else 0.0)
                    best_score = best_gb + (100.0 if best_vendor in ("nvidia", "amd") else 0.0)
                    if score >= best_score:
                        best_name, best_gb, best_vendor = name, gb, vendor
                if best_name:
                    return best_name, best_gb, best_vendor
        except Exception:
            pass

    return "CPU Only / Unknown GPU", 0.0, "none"


def detect_system_specs(force_refresh: bool = False) -> Dict[str, Any]:
    global _SPECS_CACHE
    with _SPECS_LOCK:
        if _SPECS_CACHE is not None and not force_refresh:
            return dict(_SPECS_CACHE)
        cpu_threads = int(os.cpu_count() or 4)
        ram_gb = _detect_ram_gb()
        gpu_name, vram_gb, gpu_vendor = _detect_gpu_info()
        specs = {
            "cpu_threads": cpu_threads,
            "ram_gb": ram_gb,
            "gpu_name": gpu_name,
            "vram_gb": vram_gb,
            "gpu_vendor": gpu_vendor,
        }
        _SPECS_CACHE = specs
        return dict(specs)


def _gpu_tier_from_name_and_vram(gpu_name: str, vram_gb: float, gpu_vendor: str) -> str:
    name = (gpu_name or "").lower()

    # Ultra: RTX 5090 or >= 28 GB VRAM flagship (e.g. RTX 5090 32GB, RTX 6000 Ada, A6000)
    if re.search(r"\brtx\s*5090\b", name) or vram_gb >= 28.0:
        return "ultra"

    # High: RTX 5070 Ti and above (5070 Ti, 5080, 4080, 4090, RX 7900 XTX/XT, 9070 XT) or >= 15.5 GB discrete
    if (
        re.search(r"\brtx\s*(5070\s*ti|5080|4080|4090)\b", name)
        or re.search(r"\brx\s*(7900|9070\s*xt)\b", name)
        or (gpu_vendor in ("nvidia", "amd") and vram_gb >= 15.5 and not re.search(r"\b(4060|3060)\b", name))
    ):
        return "high"

    # Mid-High: RTX 4070 / 4070S / 4070 Ti / 3080 / 3090 / 5070 (non-Ti) / RX 7800 XT
    if (
        re.search(r"\brtx\s*(4070|5070|3080|3090)\b", name)
        or re.search(r"\brx\s*(7800|7700|6800|6900|6950)\b", name)
        or (gpu_vendor in ("nvidia", "amd") and vram_gb >= 11.5 and not re.search(r"\b(3060|4060)\b", name))
    ):
        return "mid_high"

    # Low: explicit GTX 16xx / 10xx / 9xx / MX / Intel UHD / no GPU / < 5.5 GB
    if (
        gpu_vendor in ("none", "intel")
        or re.search(r"\b(gtx\s*16\d{2}|gtx\s*10\d{2}|gtx\s*9\d{2}|gt\s*\d+|mx\d+|uhd|iris|vega\s*\d+)\b", name)
        or vram_gb < 5.5
    ):
        return "low"

    # Mid: RTX 2060 / 2060S / 2070 / 2080 / 3050 / 3060 / 3060 Ti / 3070 / 4060 / 4060 Ti / 5060
    if re.search(r"\brtx\s*(2060|2070|2080|3050|3060|3070|4060|5060)\b", name) or vram_gb >= 5.5:
        return "mid"

    return "low"


def recommend_tier(specs: Dict[str, Any]) -> str:
    """
    Determine the safest fast tier (Default - Safe) from system specs using bottleneck-min rule:
      - i3-12100F (8t) + GTX 1650 (4GB)     -> low
      - i5-12400F (12t) + GTX 1660S (6GB)   -> low
      - i5-12400F (12t) + RTX 2060S (8GB)   -> mid
      - i5-12400F (12t) + RTX 4060 (8GB)    -> mid
      - i5-14600KF (20t) + RTX 4070S (12GB) -> mid_high
      - i5-14600KF/i7 + RTX 5070 Ti (16GB)  -> high
      - i9-12900K (24t) + RTX 5090 (32GB)   -> ultra
    """
    cpu_threads = int(specs.get("cpu_threads") or 4)
    ram_gb = float(specs.get("ram_gb") or 8.0)
    gpu_name = str(specs.get("gpu_name") or "")
    vram_gb = float(specs.get("vram_gb") or 0.0)
    gpu_vendor = str(specs.get("gpu_vendor") or "none")

    gpu_tier = _gpu_tier_from_name_and_vram(gpu_name, vram_gb, gpu_vendor)

    # CPU/RAM ceiling so a weak CPU or low RAM doesn't choke on high-tier parallelism
    if cpu_threads <= 8 or ram_gb < 15.0:
        sys_cap = "low"
    elif cpu_threads < 16 or ram_gb < 28.0:
        # 12-thread CPUs (e.g. i5-12400F) with 16GB RAM can still run high if GPU is 5070 Ti+,
        # cap at mid for <= 12GB GPUs, or high for 16GB+ GPUs.
        sys_cap = "high" if (gpu_tier in ("high", "ultra") and ram_gb >= 24.0) else "mid"
    elif cpu_threads < 20:
        sys_cap = "high"
    else:
        sys_cap = "ultra"

    final_rank = min(TIER_RANK[gpu_tier], TIER_RANK[sys_cap])
    return TIER_ORDER[final_rank]


def get_tier_config(tier_id: str, specs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    tid = tier_id if tier_id in TIER_DEFINITIONS else "mid"
    cfg = dict(TIER_DEFINITIONS[tid])
    if tid == "low" and specs:
        # On 6GB GTX 1660S, 1-engine GPU OCR is safe; on <= 4GB GTX 1650 keep OCR on CPU.
        vram_gb = float(specs.get("vram_gb") or 0.0)
        if vram_gb >= 5.5 and str(specs.get("gpu_vendor") or "") in ("nvidia", "amd"):
            cfg["ocr_allow_gpu"] = True
    return cfg


def get_subprocess_creation_flags(priority: str = "normal", no_window: bool = True) -> int:
    if os.name != "nt":
        return 0
    flags = _CREATE_NO_WINDOW if no_window else 0
    if priority == "below_normal":
        flags |= _BELOW_NORMAL_PRIORITY_CLASS
    elif priority == "above_normal":
        flags |= _ABOVE_NORMAL_PRIORITY_CLASS
    return flags


def _read_saved_hardware_mode() -> str:
    try:
        from backend.config import DATA_DIR
        import json as _json
        p = DATA_DIR / "settings.json"
        if p.exists():
            data = _json.loads(p.read_text(encoding="utf-8"))
            if isinstance(data, dict) and data.get("hardware_profile"):
                return str(data.get("hardware_profile")).strip().lower()
    except Exception:
        pass
    return "auto"


def get_active_hardware_profile(
    selected_mode: Optional[str] = None,
    specs: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Resolve active hardware profile from persisted setting (`auto` or explicit tier).
    Returns full payload for API & backend consumers, including override warning metadata.
    """
    if selected_mode is None:
        selected_mode = _read_saved_hardware_mode()
    else:
        selected_mode = str(selected_mode or "auto").strip().lower()

    if selected_mode != "auto" and selected_mode not in TIER_DEFINITIONS:
        selected_mode = "auto"

    sys_specs = specs if specs is not None else detect_system_specs()
    recommended = recommend_tier(sys_specs)
    effective = recommended if selected_mode == "auto" else selected_mode
    is_override_higher = TIER_RANK[effective] > TIER_RANK[recommended]

    rec_label_vi = TIER_DEFINITIONS[recommended]["label_vi"]
    eff_label_vi = TIER_DEFINITIONS[effective]["label_vi"]
    rec_label_en = TIER_DEFINITIONS[recommended]["label_en"]
    eff_label_en = TIER_DEFINITIONS[effective]["label_en"]

    warning_vi = (
        f"Cảnh báo: Bạn đang ép mức [{eff_label_vi}] cao hơn mức khuyến nghị an toàn của máy [{rec_label_vi}]. "
        "Máy có thể bị nóng, giật hoặc đơ khi OCR / xuất video — bạn tự chịu trách nhiệm khi tiếp tục."
        if is_override_higher
        else ""
    )
    warning_en = (
        f"Warning: [{eff_label_en}] exceeds your machine's safe recommended tier [{rec_label_en}]. "
        "Your system may overheat, lag, or freeze during OCR/export — proceed at your own risk."
        if is_override_higher
        else ""
    )

    return {
        "selected_mode": selected_mode,
        "recommended_tier": recommended,
        "effective_tier": effective,
        "is_auto": selected_mode == "auto",
        "is_override_higher": is_override_higher,
        "warning_vi": warning_vi,
        "warning_en": warning_en,
        "specs": sys_specs,
        "config": get_tier_config(effective, sys_specs),
        "tiers": [dict(TIER_DEFINITIONS[t]) for t in TIER_ORDER],
    }

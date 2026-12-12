import subprocess

FLAGS = getattr(subprocess, "CREATE_NO_WINDOW", 0)


def memory() -> tuple[str, int, int]:
    try:
        data = subprocess.check_output(
            [
                "nvidia-smi",
                "-i",
                "0",
                "--query-gpu=name,memory.total,memory.free",
                "--format=csv,noheader,nounits",
            ],
            text=True,
            creationflags=FLAGS,
            timeout=4,
        )
        name, total, free = data.strip().rsplit(",", 2)
        return name, int(total), int(free)
    except (ValueError, OSError, subprocess.SubprocessError):
        return "CPU", 0, 0


def profile() -> dict:
    name, total, free = memory()
    idx = sum(total >= n for n in (4608, 7680, 15360))
    return {
        "name": name,
        "total": total,
        "free": free,
        "gpu": bool(idx),
        "size": "medium" if idx >= 2 else "small",
        "profile": ["CPU_SAFE", "RTX_6GB", "RTX_8_12GB", "RTX_16GB_PLUS"][idx],
        "batch": [8, 16, 32, 64][idx],
        "fps": [3, 3, 4, 5][idx],
        "ctx": 2048 if idx >= 2 else 1024,
        "quant": "Q8_0" if idx >= 2 else "Q4_K_M",
        "target": [120, 120, 160, 200][idx],
        "limit": [150, 150, 200, 240][idx],
    }

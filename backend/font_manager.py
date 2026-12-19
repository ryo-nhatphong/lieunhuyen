import re
from functools import lru_cache
from hashlib import sha256
from io import BytesIO
from pathlib import Path

from fastapi import APIRouter, HTTPException, UploadFile
from fastapi.responses import FileResponse
from fontTools.ttLib import TTFont
from PIL import Image, ImageDraw, ImageFont

from backend.config import FONTS_DIR

router = APIRouter()
VI = "abcdefghijklmnopqrstuvwxyzđăâêôơưàáạảãầấậẩẫằắặẳẵèéẹẻẽềếệểễìíịỉĩòóọỏõồốộổỗờớợởỡùúụủũừứựửữỳýỵỷỹ"


def describe(data):
    with TTFont(BytesIO(data)) as f:
        family = f["name"].getBestFamilyName()
        if not family or re.search(r"[\\{},\x00-\x1f]", family):
            raise ValueError("Tên font không hợp lệ")
        missing = "".join(c for c in VI + VI.upper() if ord(c) not in f.getBestCmap())
        return dict(
            id=sha256(data).hexdigest(),
            family=family,
            style=f["name"].getBestSubFamilyName(),
            weight=f["OS/2"].usWeightClass,
            italic=bool(f["head"].macStyle & 2),
            missing=missing,
            category={
                "Noto Serif": "Cổ trang",
                "Montserrat": "Tiêu đề",
                "Baloo 2": "Hoạt hình",
            }.get(family, "Phụ đề"),
        )


@lru_cache(maxsize=8)
def _scan(entries):
    result = []
    for path, _ in entries:
        try:
            result.append((path, describe(path.read_bytes())))
        except Exception:
            continue
    return result


def files():
    return _scan(
        tuple(
            (p, p.stat().st_mtime_ns)
            for p in sorted(FONTS_DIR.iterdir())
            if p.is_file()
            and not p.is_symlink()
            and p.suffix.lower() in (".ttf", ".otf")
            and p.stat().st_size <= 16 * 1024**2
        )
    )


@router.get("/api/fonts")
def catalog():
    return [d for _, d in files()]


@router.get("/api/fonts/{digest}")
def get_font(digest: str):
    for path, d in files():
        if digest == d["id"]:
            return FileResponse(path, media_type="font/" + path.suffix[1:].lower())
    raise HTTPException(404, "Thiếu phông chữ")


@router.post("/api/fonts")
def upload_font(file: UploadFile):
    data = file.file.read(16 * 1024**2 + 1)
    ext = Path(file.filename or "").suffix.lower()
    if (
        ext not in (".ttf", ".otf")
        or len(data) > 16 * 1024**2
        or data[:4] not in (b"OTTO", b"\0\1\0\0")
    ):
        raise HTTPException(400, "Chọn TTF/OTF tối đa 16 MB")
    try:
        info = describe(data)
        ImageFont.truetype(BytesIO(data), 32)
    except Exception:
        raise HTTPException(400, "Không thể đọc phông chữ")
    for d in catalog():
        if d["id"] == info["id"]:
            return d
        if (d["family"], d["weight"], d["italic"]) == (
            info["family"],
            info["weight"],
            info["italic"],
        ):
            raise HTTPException(409, "Đã có biến thể phông này")
    (FONTS_DIR / (info["id"] + ext)).write_bytes(data)
    from backend.render_service import _FONT_CACHE

    _FONT_CACHE.clear()
    return info


def pick(name, bold=False, italic=False, weight=None):
    options = [(p, d) for p, d in files() if d["family"].casefold() == name.casefold()]
    if options:
        return min(
            options,
            key=lambda e: (
                e[1]["italic"] != italic,
                abs(e[1]["weight"] - (weight or (700 if bold else 400))),
            ),
        )[0]


def draw_layers(layers, folder, w, h, out):
    canvas = Image.new("RGBA", (w, h))
    for layer in layers:
        size = round(w * layer["size"] / 100)
        if layer["image"]:
            art = Image.open(folder / "studio" / (layer["image"] + ".png")).convert(
                "RGBA"
            )
            art.thumbnail((size, h), Image.Resampling.LANCZOS)
        else:
            path = pick(layer["font"], True) or pick("Be Vietnam Pro", True)
            font = ImageFont.truetype(str(path), max(8, min(512, size)))
            text = layer["text"]
            art = Image.new("RGBA", (w, h))
            ImageDraw.Draw(art).text(
                (w / 2, h / 2),
                text,
                fill=layer["color"],
                font=font,
                anchor="mm",
                stroke_width=max(1, size // 30),
                stroke_fill="black",
            )
            art = art.crop(art.getbbox() or (0, 0, 1, 1))
        art = art.rotate(
            -layer["angle"], expand=True, resample=Image.Resampling.BICUBIC
        )
        art.putalpha(art.getchannel("A").point(lambda n: n * layer["opacity"] / 100))
        canvas.alpha_composite(
            art,
            (
                round(layer["x"] * w - art.width / 2),
                round(layer["y"] * h - art.height / 2),
            ),
        )
    canvas.save(out)


@router.get("/studio-font/{weight}")
def interface_font(weight: str):
    return FileResponse(
        FONTS_DIR
        / ("BeVietnamPro-Bold.ttf" if weight == "bold" else "BeVietnamPro-Regular.ttf")
    )

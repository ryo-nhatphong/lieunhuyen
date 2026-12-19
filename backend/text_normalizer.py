"""Spoken text only. Never mutate a subtitle or a translation memory entry."""

import re
import unicodedata

DIGITS = "không một hai ba bốn năm sáu bảy tám chín".split()
OLD = {
    "tien_hiep",
    "vo_hiep",
    "kiem_hiep",
    "huyen_huyen",
    "tu_chan",
    "co_trang",
    "cung_dau",
    "lich_su",
    "auto:co_trang",
}
GAME = {
    "exp": "điểm kinh nghiệm",
    "xp": "điểm kinh nghiệm",
    "hp": "máu",
    "mp": "mana",
    "boss": "trùm",
    "skill": "kỹ năng",
    "atk": "sức tấn công",
    "def": "phòng thủ",
    "crit": "chí mạng",
    "dmg": "sát thương",
    "quest": "nhiệm vụ",
    "item": "vật phẩm",
}
SHORT = {
    "ko": "không",
    "đc": "được",
    "trc": "trước",
    "hnay": "hôm nay",
    "hqua": "hôm qua",
    "cx": "cũng",
    "mn": "mọi người",
}
UNITS = {
    "%": "phần trăm",
    "m": "mét",
    "m²": "mét vuông",
    "m³": "mét khối",
    "km": "ki lô mét",
    "kg": "ki lô gam",
    "cm": "xen ti mét",
    "km/h": "ki lô mét trên giờ",
    "s": "giây",
    "ms": "mili giây",
    "h": "giờ",
    "đ": "đồng",
    "USD": "đô la Mỹ",
    "RMB": "nhân dân tệ",
    "°C": "độ xê",
    "K": "nghìn",
    "M": "triệu",
    "B": "tỷ",
}


def ancient(p, c):
    cfg = p.get("studio") or {}
    mode = cfg.get("count", "auto")
    if mode != "auto":
        return mode == "old"
    g = c.get("scene_genre") or p.get("genre")
    tags = p.get("genre_tags") or []
    if g in ("xuyen_khong", "game_he_thong", "hoat_hinh"):
        return bool(OLD.intersection(tags)) or p.get("style_profile") in OLD
    return (p.get("style_profile") if g in (None, "", "auto") else g) in OLD


def number(n, old=False, full=False):
    if n < 10 and not full:
        return DIGITS[n]
    if n >= 1000:
        scales = (
            [(10**8, "ức"), (10000, "vạn")]
            if old
            else [(10**9, "tỷ"), (10**6, "triệu")]
        )
        for size, label in scales + [(1000, "nghìn")]:
            if n >= size:
                high, low = divmod(n, size)
                return (
                    number(high, old)
                    + " "
                    + label
                    + (" " + number(low, old, low < 100) if low else "")
                )
    h, t = divmod(n, 100)
    a, b = divmod(t, 10)
    parts = [DIGITS[h], "trăm"] if full or h else []
    if a > 1:
        parts.extend([DIGITS[a], "mươi"])
    elif a:
        parts.append("mười")
    elif b and parts:
        parts.append("linh")
    if b:
        parts.append(
            ({1: "mốt", 4: "tư", 5: "lăm"} if a > 1 else {5: "lăm"} if a else {}).get(
                b, DIGITS[b]
            )
        )
    return " ".join(parts)


def normalize(text, p, c=None):
    cfg = p.get("studio") or {}
    if (
        not cfg.get(
            "normalize",
            bool(
                p.get("genre") or p.get("style_profile") or (c or {}).get("scene_genre")
            ),
        )
        or not text
    ):
        return text
    c = c or {}
    old = ancient(p, c)
    game = cfg.get("game") or "game_he_thong" in [
        p.get("genre"),
        c.get("scene_genre"),
        *(p.get("genre_tags") or []),
    ]
    s = unicodedata.normalize("NFC", text)
    s = re.sub(r"<(?:/?[ibu]|/?font\b[^>]*)>|\{\\[^}]*\}", "", s, flags=re.I)
    s = re.sub(r"([!?])\1+", r"\1", s).replace("【", "").replace("】", ". ")
    saved = []

    def protect(value):
        saved.append(value)
        return chr(0xF0000 + len(saved) - 1)

    def digits(x):
        return " ".join(DIGITS[int(i)] for i in x)

    names = {}
    bible = p.get("auto_context_bible") or {}
    characters = bible.get("key_characters") or [] if isinstance(bible, dict) else []
    for entry in [*(p.get("glossary") or []), *characters]:
        if isinstance(entry, dict):
            val = (
                entry.get("vi_name")
                or entry.get("vi")
                or entry.get("target")
                or entry.get("translated")
            )
            if isinstance(val, str) and val:
                names[val] = val
    names.update(cfg.get("dictionary") or {})
    if names:
        pattern = "|".join(map(re.escape, sorted(names, key=len, reverse=True)))
        s = re.sub(
            r"(?<!\w)(?:" + pattern + r")(?!\w)", lambda m: protect(names[m[0]]), s
        )
    s = re.sub(
        r"(?i)\b(mật mã|mã|OTP|số hiệu|điện thoại)\s+(\d+)\b",
        lambda m: m[1] + " " + protect(digits(m[2])),
        s,
    )
    s = re.sub(
        r"(?i)\b(phòng) (0\d+)\b", lambda m: m[1] + " " + protect(digits(m[2])), s
    )
    s = re.sub(r"(?<![.,:/])\b0\d+\b(?![.,:/]\d)", lambda m: protect(digits(m[0])), s)
    s = re.sub(
        r"\b(?:https?://\S+|\d+(?:\.\d+){2,}(?!\d)\b)",
        lambda m: m[0] if re.fullmatch(r"\d{1,3}(?:\.\d{3})+", m[0]) else protect(m[0]),
        s,
    )
    if game:
        s = re.sub(r"(?i)\b(?:lv\.?|level)\s*(?=\d)", "cấp ", s)
    words = {**(GAME if game else {}), **(SHORT if cfg.get("short") else {})}
    s = re.sub(r"\b\w+\b", lambda m: words.get(m[0].lower(), m[0]), s)
    romans = "I II III IV V VI VII VIII IX X XI XII XIII XIV XV XVI XVII XVIII XIX XX XXI".split()
    s = re.sub(
        r"\b([Cc]hương|[Pp]hần|[Tt]ầng|[Tt]ập|[Hh]ồi|[Cc]ấp|phẩm|thế kỷ) ([IVX]+)\b",
        lambda m: (
            m[1] + " " + number(romans.index(m[2]) + 1) if m[2] in romans else m[0]
        ),
        s,
    )
    s = re.sub(r"(?i)\b(thứ|hạng) 1\b", r"\1 nhất", s)
    s = re.sub(
        r"\b(\d{1,2})/(\d{1,2})/(\d{4})\b",
        lambda m: f"ngày {int(m[1])} tháng {int(m[2])} năm {int(m[3])}",
        s,
    )
    s = re.sub(r"(?i)\bngày (\d{1,2})/(\d{1,2})\b", r"ngày \1 tháng \2", s)
    s = re.sub(r"\b(\d+)/(\d+) điểm", r"\1 trên \2 điểm", s)
    s = re.sub(r"\b(\d+):(\d{3,})\b", r"\1 trên \2", s)
    s = re.sub(r"\b(\d+)\s*×\s*(\d+)\b", r"\1 nhân \2", s)
    s = re.sub(
        r"([≥≤<>])\s*(?=\d)",
        lambda m: {
            "≥": "lớn hơn hoặc bằng ",
            "≤": "nhỏ hơn hoặc bằng ",
            ">": "lớn hơn ",
            "<": "nhỏ hơn ",
        }[m[1]],
        s,
    )
    s = re.sub(r"\b(\d+)\+(?!\w)", r"hơn \1", s)
    s = re.sub(
        r"\b(\d{1,2}):(\d{2})\b", lambda m: f"{int(m[1])} giờ {int(m[2])} phút", s
    )
    s = re.sub(r"\b(\d+)/(\d+)\b", r"\1 phần \2", s)
    s = re.sub(r"\b(\d+)[–~-](\d+)\b", r"từ \1 đến \2", s)
    s = re.sub(r"\b[xX](\d+)\b", r"gấp \1 lần", s)

    def read(m):
        sign, value, unit = m.groups()
        if re.fullmatch(r"\d{1,3}(?:\.\d{3})+(?:,\d+)?", value):
            value = value.replace(".", "")
        elif re.fullmatch(r"\d{1,3}(?:,\d{3})+\.\d+", value):
            value = value.replace(",", "")
        pieces = re.split("[.,]", value)
        if len(pieces) > 2 or len(pieces[0]) > 18:
            return m[0]
        result = number(int(pieces[0]), old)
        if len(pieces) == 2:
            result += " phẩy " + digits(pieces[1])
        return (
            {"+": "cộng ", "-": "âm ", "": ""}[sign]
            + result
            + (" " + UNITS[unit] if unit else "")
        )

    s = re.sub(
        r"(?<!\w)([+-]?)(\d+(?:[.,]\d+)*)(?:\s*("
        + "|".join(map(re.escape, UNITS))
        + r"))?(?!\w)",
        read,
        s,
    )
    for i, v in enumerate(saved):
        s = s.replace(chr(0xF0000 + i), v)
    return " ".join(s.split())

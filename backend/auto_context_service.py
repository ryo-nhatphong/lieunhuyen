"""
CineWeave Studio - Automatic Context, Genre & Pronoun Detection (Auto Story Bible)
Eliminates manual style selection while keeping KnowledgeTM buckets strictly isolated:
  - auto:co_trang        (Cổ trang / Tiên hiệp / Kiếm hiệp / Cung đấu / Dân quốc cổ phong)
  - auto:mat_the_quy_di  (Mạt thế / Quỷ dị / Quy tắc / Hệ thống / Dị năng)
  - auto:do_thi          (Đô thị / Hiện đại / Tổng tài / Học đường)
  - auto:thuyet_minh     (Thuần thuyết minh / Review phim)
"""
from __future__ import annotations

import json
import re
from typing import Any, Callable, Dict, List, Optional

_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")

VALID_BUCKETS = {
    "auto:co_trang",
    "auto:mat_the_quy_di",
    "auto:do_thi",
    "auto:thuyet_minh",
}

BUCKET_DEFAULTS: Dict[str, Dict[str, Any]] = {
    "auto:co_trang": {
        "setting_label": "Cổ trang / Tiên hiệp",
        "tone_guide": "Văn phong cổ phong, trang trọng hoặc khí phách; thuật ngữ tu luyện/cung đình chuẩn Hán-Việt.",
        "pronoun_rules": {
            "narrator": "Ngôi 3: hắn, y, nàng, thiếu niên, hoặc tên nhân vật.",
            "ally": "Ta – ngươi, huynh – đệ, sư huynh – sư muội, tại hạ – các hạ, công tử – cô nương.",
            "enemy": "Ta – ngươi, bản tôn/lão phu – tiểu tử/nghiệt súc.",
            "hierarchy": "Đệ tử/thuộc hạ/thần – sư tôn/tông chủ/bệ hạ/điện hạ/tiền bối.",
            "system": "Nếu có thông báo hệ thống: [Đinh! Ký chủ...].",
        },
    },
    "auto:mat_the_quy_di": {
        "setting_label": "Mạt thế / Quỷ dị",
        "tone_guide": "Giọng văn sắc bén, kịch tính, dứt khoát; giữ đúng thuật ngữ quy tắc, phó bản, dị năng và phiên âm Hán-Việt chuẩn.",
        "pronoun_rules": {
            "narrator": "Ngôi 3: hắn, anh ta, cô ta, hoặc tên nhân vật.",
            "ally": "Tôi – cậu, anh – em, cô – anh (tự nhiên theo độ tuổi và quan hệ).",
            "enemy": "Tao – mày (người với người đối địch) hoặc ta – ngươi (khi đối đầu quỷ vương/thực thể cổ xưa).",
            "hierarchy": "Tôi/thuộc hạ – ngài/đại nhân/đội trưởng; quỷ vương tự xưng bản tôn/ta.",
            "system": "Thông báo hệ thống/phó bản: [Đinh! Ký chủ / Người chơi...], ngắn gọn lạnh lùng.",
        },
    },
    "auto:do_thi": {
        "setting_label": "Đô thị / Hiện đại",
        "tone_guide": "Văn phong hiện đại, tự nhiên, đời thường hoặc sang trọng tùy bối cảnh công sở/tổng tài/học đường.",
        "pronoun_rules": {
            "narrator": "Ngôi 3: anh ta, cô ta, cậu ta, hắn, hoặc tên nhân vật.",
            "ally": "Tôi – anh/em/cậu/cô, tao – mày (bạn thân suồng sã), con – bố/mẹ.",
            "enemy": "Tôi – anh/cô hoặc tao – mày khi cãi vã gay gắt.",
            "hierarchy": "Tôi/em – sếp/tổng giám đốc/thầy/cô/chủ tịch.",
            "system": "Nếu có hệ thống đô thị: [Đinh! Ký chủ...].",
        },
    },
    "auto:thuyet_minh": {
        "setting_label": "Thuyết minh / Review",
        "tone_guide": "Văn phong tự sự cuốn hút, mạch lạc, rõ ràng, giữ đủ ý và nhịp kể chuyện tự nhiên.",
        "pronoun_rules": {
            "narrator": "Ngôi 3 xuyên suốt: hắn, anh ta, cô ta, chàng trai, cô gái, hoặc tên nhân vật.",
            "ally": "Khi trích lời thoại trực tiếp thì đổi sang ngôi 1–2 tự nhiên theo quan hệ nhân vật.",
            "enemy": "Khi trích lời thoại đối địch thì đổi sang tao – mày hoặc ta – ngươi tùy bối cảnh.",
            "hierarchy": "Giữ đúng danh xưng vai vế khi nhân vật xưng hô trực tiếp.",
            "system": "Thông báo hệ thống giữ dạng ngắn gọn, rõ ràng.",
        },
    },
}

NARRATIVE_LABELS: Dict[str, str] = {
    "dialogue_heavy": "Hội thoại trực tiếp",
    "narration_mixed": "Thuyết minh xen thoại",
    "pure_narration": "Thuyết minh ngôi 3",
}

_SETTING_KEYWORDS: Dict[str, List[str]] = {
    "mat_the_quy_di": [
        "诡异", "末世", "规则", "副本", "系统", "丧尸", "异能", "鬼", "厉鬼",
        "诡", "怪谈", "惊悚", "诡域", "觉醒", "污染", "怪物", "尸潮", "安全屋",
        "求生", "禁区", "诡秘", "恶灵", "血月", "克苏鲁", "收容", "诡异降临",
    ],
    "co_trang": [
        "师尊", "宗主", "陛下", "皇上", "皇帝", "灵气", "修炼", "道友", "公子",
        "姑娘", "剑气", "丹药", "境界", "筑基", "金丹", "元婴", "化神", "渡劫",
        "宗门", "长老", "掌门", "王爷", "太子", "皇后", "太后", "娘娘", "殿下",
        "本座", "老夫", "在下", "江湖", "武林", "仙尊", "妖兽", "魔族", "飞升",
        "法宝", "阵法", "神通", "修仙", "大帝", "圣地",
    ],
    "dan_quoc": [
        "少帅", "督军", "军阀", "租界", "洋行", "旗袍", "大帅", "姨太太",
        "先生", "公馆", "上海滩", "民国",
    ],
    "do_thi": [
        "公司", "总裁", "手机", "警察", "老板", "学校", "医院", "结婚", "离婚",
        "集团", "董事长", "经理", "律师", "超市", "地铁", "外卖", "直播", "网红",
        "大学", "高考", "面试", "房产", "股票", "银行", "酒店", "别墅", "豪门",
        "秘书", "合同", "办公室", "保安",
    ],
}

_NARRATOR_MARKERS = [
    "这个男人", "这个女人", "这名男子", "这名女子", "小伙", "女孩", "男孩",
    "没想到", "原来", "只见", "下一秒", "就在这时", "紧接着", "与此同时",
    "画面一转", "镜头一转", "众人", "所有人", "不禁", "顿时", "瞬间",
    "然而", "殊不知", "要知道", "于是", "就这样",
]

_SYSTEM_MARKERS = ["系统", "叮", "宿主", "任务", "奖励", "副本", "规则怪谈", "恭喜宿主"]
_ISEKAI_MARKERS = ["穿越", "重生", "穿书", "回到过去", "前世", "上一世", "重活一世"]


def sample_stratified_cues(
    cues: List[Dict[str, Any]],
    max_samples: int = 160,
) -> List[Dict[str, Any]]:
    """
    Sample cues evenly across 5 slices (start, 25%, 50%, 75%, 90%) so isekai/mixed
    long videos (e.g. 8 hours) are not misclassified by their first 20 lines.
    """
    valid = [c for c in (cues or []) if (c.get("source_text") or "").strip()]
    n = len(valid)
    if n <= max_samples:
        return valid

    slices = [
        (0.00, 0.06),
        (0.24, 0.30),
        (0.48, 0.54),
        (0.70, 0.76),
        (0.88, 0.94),
    ]
    per_slice = max(8, max_samples // len(slices))
    picked: List[Dict[str, Any]] = []
    seen_pos = set()
    for lo, hi in slices:
        s_idx = int(n * lo)
        e_idx = max(s_idx + 1, int(n * hi))
        step = max(1, (e_idx - s_idx) // per_slice)
        count = 0
        for pos in range(s_idx, min(n, e_idx), step):
            if pos not in seen_pos:
                seen_pos.add(pos)
                picked.append(valid[pos])
                count += 1
                if count >= per_slice:
                    break
    return picked[:max_samples]


def detect_context_heuristic(
    title: str,
    cues: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    0ms, zero-API 2-axis classifier (Setting + Narrative Mode) using stratified sampling.
    """
    title_s = (title or "").strip()
    sampled = sample_stratified_cues(cues, max_samples=160)
    joined_body = "\n".join((c.get("source_text") or "").strip() for c in sampled)

    scores: Dict[str, int] = {k: 0 for k in _SETTING_KEYWORDS}
    for cat, kws in _SETTING_KEYWORDS.items():
        for kw in kws:
            if kw in title_s:
                scores[cat] += 6
            hits = joined_body.count(kw)
            if hits:
                scores[cat] += min(hits, 25)

    # Check narrative vs dialogue ratio
    narrator_hits = sum(joined_body.count(m) for m in _NARRATOR_MARKERS)
    first_second_hits = joined_body.count("我") + joined_body.count("你") + joined_body.count("咱们")
    third_hits = joined_body.count("他") + joined_body.count("她")

    total_cues = max(1, len(sampled))
    narr_density = narrator_hits / total_cues
    if narr_density >= 0.25 and first_second_hits < max(8, third_hits * 0.45):
        narrative_mode = "pure_narration"
    elif narr_density >= 0.08 or (third_hits >= 12 and first_second_hits >= 12):
        narrative_mode = "narration_mixed"
    else:
        narrative_mode = "dialogue_heavy"

    has_system = any((m in title_s or m in joined_body) for m in _SYSTEM_MARKERS)
    has_isekai = any((m in title_s or m in joined_body) for m in _ISEKAI_MARKERS)

    # Map 4 raw settings into 4 clean KnowledgeTM buckets
    top_setting = max(scores, key=lambda k: scores[k])
    top_score = scores[top_setting]

    if top_score <= 1:
        bucket = "auto:thuyet_minh" if narrative_mode == "pure_narration" else "auto:do_thi"
        setting_label = BUCKET_DEFAULTS[bucket]["setting_label"]
    elif top_setting == "mat_the_quy_di":
        bucket = "auto:mat_the_quy_di"
        setting_label = "Mạt thế / Quỷ dị"
    elif top_setting == "co_trang":
        bucket = "auto:co_trang"
        setting_label = "Cổ trang / Tiên hiệp"
    elif top_setting == "dan_quoc":
        bucket = "auto:co_trang"
        setting_label = "Dân quốc / Cận đại"
    else:
        # Pure narration in modern setting -> thuyet_minh bucket if strongly review-style
        if narrative_mode == "pure_narration" and scores["do_thi"] < 8:
            bucket = "auto:thuyet_minh"
            setting_label = "Thuyết minh / Review"
        else:
            bucket = "auto:do_thi"
            setting_label = "Đô thị / Hiện đại"

    defaults = BUCKET_DEFAULTS[bucket]
    extra_notes: List[str] = []
    if has_system:
        extra_notes.append("có yếu tố Hệ thống / Phó bản")
    if has_isekai:
        extra_notes.append("có yếu tố Xuyên không / Trọng sinh")
    if top_setting == "dan_quoc":
        extra_notes.append("bối cảnh Dân quốc dùng xưng hô tiên sinh / thiếu soái / tiểu thư")

    summary = f"{setting_label} ({NARRATIVE_LABELS[narrative_mode]})"
    if extra_notes:
        summary += " — " + ", ".join(extra_notes)

    return {
        "bucket": bucket,
        "setting_label": setting_label,
        "narrative_mode": narrative_mode,
        "narrative_label": NARRATIVE_LABELS[narrative_mode],
        "setting_summary": summary,
        "tone_guide": defaults["tone_guide"],
        "pronoun_rules": dict(defaults["pronoun_rules"]),
        "key_characters": [],
        "source": "heuristic",
    }


_BIBLE_PROMPT = """Bạn là đạo diễn biên dịch phim Trung -> Việt. Hãy đọc tiêu đề và các câu thoại mẫu trải đều từ đầu đến cuối bộ phim dưới đây, sau đó phân tích bối cảnh, giọng văn, quy tắc xưng hô động và các nhân vật chính để giữ nhất quán xuyên suốt cả bộ phim dài.

Tiêu đề phim: {title}
Phân tích sơ bộ: {heuristic_summary}

Các câu thoại mẫu trải đều toàn phim:
{samples_block}

Hãy trả về DUY NHẤT 1 JSON object hợp lệ (không giải thích thêm) theo đúng cấu trúc:
{{
  "bucket": "auto:co_trang | auto:mat_the_quy_di | auto:do_thi | auto:thuyet_minh",
  "setting_label": "Nhãn ngắn tiếng Việt (2-5 từ, vd: Mạt thế / Quỷ dị)",
  "narrative_mode": "dialogue_heavy | narration_mixed | pure_narration",
  "setting_summary": "Tóm tắt ngắn bối cảnh phim (1-2 câu tiếng Việt)",
  "tone_guide": "Hướng dẫn giọng văn nền ngắn gọn (1 câu tiếng Việt)",
  "pronoun_rules": {{
    "narrator": "Cách gọi ở lời dẫn chuyện ngôi 3",
    "ally": "Cách xưng hô giữa đồng đội / bạn bè / người thân",
    "enemy": "Cách xưng hô khi đối địch / chiến đấu",
    "hierarchy": "Cách xưng hô bề trên - kẻ dưới / chức vị",
    "system": "Cách dịch thông báo hệ thống / quy tắc nếu có"
  }},
  "key_locations": [{{"zh": "Địa danh tiếng Trung", "vi": "Tên Hán-Việt chuẩn"}}],
  "key_characters": [
    {{
      "zh": "Tên tiếng Trung gốc",
      "vi": "Tên Hán-Việt viết hoa chuẩn (tuyệt đối không để sót chữ Hán, không dịch sang tiếng Anh)",
      "gender": "male | female | neutral",
      "role": "Vai trò ngắn gọn",
      "pronouns": "Cách xưng hô đặc trưng của nhân vật này"
    }}
  ]
}}"""


def _extract_json_obj(raw_text: str) -> Optional[Dict[str, Any]]:
    txt = (raw_text or "").strip()
    if not txt:
        return None
    if txt.startswith("```"):
        txt = re.sub(r"^```[a-zA-Z]*\s*", "", txt)
        txt = re.sub(r"\s*```$", "", txt)
    try:
        obj = json.loads(txt)
        return obj if isinstance(obj, dict) else None
    except Exception:
        m = re.search(r"\{[\s\S]*\}", txt)
        if m:
            try:
                obj = json.loads(m.group(0))
                return obj if isinstance(obj, dict) else None
            except Exception:
                return None
    return None


def build_auto_story_bible(
    title: str,
    cues: List[Dict[str, Any]],
    ai_call_fn: Optional[Callable[[str], str]] = None,
    existing_bible: Optional[Dict[str, Any]] = None,
) -> Dict[str, Any]:
    """
    Build or reuse the per-project Auto Story Bible.
    - Always runs 0ms heuristic first as guaranteed baseline.
    - If existing_bible is already populated (bucket + pronoun_rules), reuses it directly (0 API).
    - Otherwise makes at most 1 lightweight AI call to lock character names, genders & pronouns.
    """
    if (
        isinstance(existing_bible, dict)
        and existing_bible.get("bucket") in VALID_BUCKETS
        and isinstance(existing_bible.get("pronoun_rules"), dict)
        and existing_bible.get("source") in ("ai", "user")
    ):
        return existing_bible

    base = detect_context_heuristic(title=title, cues=cues)
    if ai_call_fn is None or not cues:
        return base

    sampled = sample_stratified_cues(cues, max_samples=36)
    samples_block = "\n".join(
        f"[{c.get('index', i + 1)}] {(c.get('source_text') or '').strip()}"
        for i, c in enumerate(sampled)
    )
    prompt = _BIBLE_PROMPT.format(
        title=(title or "Không rõ").strip(),
        heuristic_summary=base["setting_summary"],
        samples_block=samples_block,
    )
    try:
        raw = ai_call_fn(prompt)
        parsed = _extract_json_obj(raw)
        if not parsed:
            return base

        bucket = str(parsed.get("bucket") or "").strip()
        if bucket not in VALID_BUCKETS:
            bucket = base["bucket"]

        n_mode = str(parsed.get("narrative_mode") or "").strip()
        if n_mode not in NARRATIVE_LABELS:
            n_mode = base["narrative_mode"]

        defaults = BUCKET_DEFAULTS[bucket]
        pr_raw = parsed.get("pronoun_rules") if isinstance(parsed.get("pronoun_rules"), dict) else {}
        pronoun_rules = {
            k: str(pr_raw.get(k) or defaults["pronoun_rules"][k]).strip()
            for k in ("narrator", "ally", "enemy", "hierarchy", "system")
        }

        locations = parsed.get("key_locations")
        if not isinstance(locations, list):
            locations = []
        clean_chars: List[Dict[str, str]] = []
        raw_chars = parsed.get("key_characters")
        if isinstance(raw_chars, list):
            seen_zh = set()
            for ch in raw_chars[:20]:
                if not isinstance(ch, dict):
                    continue
                zh = str(ch.get("zh") or "").strip()
                vi = str(ch.get("vi") or "").strip()
                if not zh or not vi or _CJK_RE.search(vi) or zh in seen_zh:
                    continue
                seen_zh.add(zh)
                clean_chars.append(
                    {
                        "zh": zh,
                        "vi": vi,
                        "gender": str(ch.get("gender") or "neutral").strip(),
                        "role": str(ch.get("role") or "").strip(),
                        "pronouns": str(ch.get("pronouns") or "").strip(),
                    }
                )

        return {
            "bucket": bucket,
            "setting_label": str(parsed.get("setting_label") or defaults["setting_label"]).strip(),
            "narrative_mode": n_mode,
            "narrative_label": NARRATIVE_LABELS[n_mode],
            "setting_summary": str(parsed.get("setting_summary") or base["setting_summary"]).strip(),
            "tone_guide": str(parsed.get("tone_guide") or defaults["tone_guide"]).strip(),
            "pronoun_rules": pronoun_rules,
            "key_characters": clean_chars,
            "key_locations": [
                {"zh": loc["zh"].strip(), "vi": loc["vi"].strip()}
                for loc in locations[:20]
                if isinstance(loc, dict) and isinstance(loc.get("zh"), str)
                and isinstance(loc.get("vi"), str) and loc["zh"].strip()
                and loc["vi"].strip() and not _CJK_RE.search(loc["vi"])
            ],
            "source": "ai",
        }
    except Exception:
        return base


def format_story_bible_prompt(bible: Optional[Dict[str, Any]]) -> str:
    """Render Auto Story Bible as a compact prompt block for both Gemini and Local AI."""
    if not isinstance(bible, dict) or not bible.get("bucket"):
        return ""
    lines: List[str] = [
        "=== HỒ SƠ BỐI CẢNH & XƯNG HÔ TỰ ĐỘNG (BẮT BUỘC TUÂN THỦ XUYÊN SUỐT PHIM) ===",
        f"- Bối cảnh: {bible.get('setting_summary') or bible.get('setting_label')}",
        f"- Giọng văn nền: {bible.get('tone_guide') or ''}",
    ]
    pr = bible.get("pronoun_rules")
    if isinstance(pr, dict):
        lines.append("- Quy tắc đổi ngôi xưng hô linh hoạt theo từng cảnh:")
        if pr.get("narrator"):
            lines.append(f"  + Dẫn chuyện ngôi 3: {pr['narrator']}")
        if pr.get("ally"):
            lines.append(f"  + Đồng đội / Thân mật: {pr['ally']}")
        if pr.get("enemy"):
            lines.append(f"  + Đối địch / Chiến đấu: {pr['enemy']}")
        if pr.get("hierarchy"):
            lines.append(f"  + Trên - dưới / Chức vị: {pr['hierarchy']}")
        if pr.get("system"):
            lines.append(f"  + Hệ thống / Quy tắc: {pr['system']}")
    return "\n".join(lines) + "\n"


def format_badge_label(bible: Optional[Dict[str, Any]]) -> str:
    if not isinstance(bible, dict) or not bible.get("bucket"):
        return "Tự động nhận diện khi dịch"
    s_lbl = bible.get("setting_label") or "Tự động"
    n_lbl = bible.get("narrative_label") or ""
    return f"{s_lbl} · {n_lbl}" if n_lbl else s_lbl

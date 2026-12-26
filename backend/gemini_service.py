import json
from pathlib import Path
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests

from backend.qt_dictionary import qt_engine

BUILTIN_HAN_VIET_GLOSSARY: List[Dict[str, str]] = [
    {"zh_name": "萧炎", "pinyin": "Tiêu Viêm", "vi_name": "Tiêu Viêm", "gender": "male", "role": "Nam chính (Tiên hiệp)", "pronouns": "Ta / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "云韵", "pinyin": "Vân Vận", "vi_name": "Vân Vận", "gender": "female", "role": "Tông chủ Vân Lam Tông", "pronouns": "Ta / Ngươi", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "纳兰嫣然", "pinyin": "Nạp Lan Yên Nhiên", "vi_name": "Nạp Lan Yên Nhiên", "gender": "female", "role": "Thiếu tông chủ", "pronouns": "Ta / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "药老", "pinyin": "Dược Lão", "vi_name": "Dược Lão", "gender": "male", "role": "Sư tôn", "pronouns": "Lão phu / Tiểu tử", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "云岚宗", "pinyin": "Vân Lam Tông", "vi_name": "Vân Lam Tông", "gender": "neutral", "role": "Tông môn", "pronouns": "", "voice_type": "BV074_streaming"},
    {"zh_name": "斗气", "pinyin": "Đấu Khí", "vi_name": "Đấu Khí", "gender": "neutral", "role": "Thuật ngữ tu luyện", "pronouns": "", "voice_type": "BV074_streaming"},
    {"zh_name": "师尊", "pinyin": "Sư Tôn", "vi_name": "Sư tôn", "gender": "neutral", "role": "Danh xưng", "pronouns": "Đệ tử / Người", "voice_type": "BV074_streaming"},
    {"zh_name": "宗主", "pinyin": "Tông Chủ", "vi_name": "Tông chủ", "gender": "neutral", "role": "Danh xưng", "pronouns": "Thuộc hạ / Ngài", "voice_type": "BV074_streaming"},
    {"zh_name": "陛下", "pinyin": "Bệ Hạ", "vi_name": "Bệ hạ", "gender": "male", "role": "Hoàng đế", "pronouns": "Thần / Người", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "皇上", "pinyin": "Hoàng Thượng", "vi_name": "Hoàng thượng", "gender": "male", "role": "Hoàng đế", "pronouns": "Trẫm / Ái khanh", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "皇帝", "pinyin": "Hoàng Đế", "vi_name": "Hoàng đế", "gender": "male", "role": "Hoàng đế", "pronouns": "Trẫm / Các khanh", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "太后", "pinyin": "Thái Hậu", "vi_name": "Thái hậu", "gender": "female", "role": "Danh xưng", "pronouns": "Ai gia / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "皇后", "pinyin": "Hoàng Hậu", "vi_name": "Hoàng hậu", "gender": "female", "role": "Danh xưng", "pronouns": "Bản cung / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "太子", "pinyin": "Thái Tử", "vi_name": "Thái tử", "gender": "male", "role": "Danh xưng", "pronouns": "Cô / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "殿下", "pinyin": "Điện Hạ", "vi_name": "Điện hạ", "gender": "neutral", "role": "Danh xưng", "pronouns": "Thuộc hạ / Điện hạ", "voice_type": "BV075_streaming"},
    {"zh_name": "王爷", "pinyin": "Vương Gia", "vi_name": "Vương gia", "gender": "male", "role": "Danh xưng", "pronouns": "Bổn vương / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "长老", "pinyin": "Trưởng Lão", "vi_name": "Trưởng lão", "gender": "male", "role": "Danh xưng", "pronouns": "Lão phu / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "掌门", "pinyin": "Chưởng Môn", "vi_name": "Chưởng môn", "gender": "male", "role": "Danh xưng", "pronouns": "Bổn tọa / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "公子", "pinyin": "Công Tử", "vi_name": "Công tử", "gender": "male", "role": "Danh xưng", "pronouns": "Tại hạ / Các hạ", "voice_type": "BV075_streaming"},
    {"zh_name": "姑娘", "pinyin": "Cô Nương", "vi_name": "Cô nương", "gender": "female", "role": "Danh xưng", "pronouns": "Tiểu nữ / Công tử", "voice_type": "BV421_vivn_streaming"},
]


def _clean_translated_subtitle_text(text: str) -> str:
    """
    Post-process translated subtitle text:
    1. Strip stray spaces before/after newlines and punctuation, collapse double spaces.
    2. Rebalance 3+ hard-broken lines into at most 2 clean balanced lines so subtitles never overflow blur boxes.
    """
    if not text:
        return ""
    cleaned = "\n".join(line.strip() for line in text.splitlines() if line.strip())
    cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
    cleaned = re.sub(r" +([.,!?;:])", r"\1", cleaned)
    cleaned = re.sub(r",{2,}", ",", cleaned)
    cleaned = re.sub(r"(?<!\.)\.{2}(?!\.)", "...", cleaned)
    if cleaned.count("\n") >= 2:
        flat = re.sub(r"\s+", " ", cleaned).strip()
        if len(flat) <= 38:
            return flat
        mid = len(flat) // 2
        best_pos = -1
        best_dist = 9999
        for i, ch in enumerate(flat):
            if ch == " " and 4 < i < len(flat) - 4:
                bonus = -10 if flat[i - 1] in ",.!?;:" else 0
                dist = abs(i - mid) + bonus
                if dist < best_dist:
                    best_dist = dist
                    best_pos = i
        if best_pos > 0:
            return flat[:best_pos].strip() + "\n" + flat[best_pos + 1 :].strip()
        return flat
    return cleaned


class QuotaExhaustedError(RuntimeError):
    def __init__(self, message: str, reset_seconds: int = 60, is_daily: bool = False) -> None:
        super().__init__(message)
        self.reset_seconds = max(10, int(reset_seconds))
        self.is_daily = is_daily


STYLE_PRESETS: Dict[str, str] = {
    "tien_hiep": "Cổ trang / Tiên hiệp / Kiếm hiệp, chuẩn thuật ngữ Hán-Việt, xưng hô Ta - Ngươi",
    "tong_tai": "Đô thị / Tổng tài, hiện đại, sang trọng, tự nhiên, xưng hô Tôi - Cô/Anh",
    "cung_dau": "Cung đấu / Cổ đại, lễ nghi cung đình, xưng hô tôn ti trật tự chuẩn Hán-Việt",
    "review_phim": "Thuyết minh / Review phim, ngắn gọn, súc tích, văn phong tự sự hấp dẫn",
}


def _boundary_hints(cues):
    """Mark Chinese fragments that are easy to pull across a subtitle boundary."""
    hints = {}
    for left, right in zip(cues, cues[1:]):
        a, b = ((c.get("source_text") or "").strip() for c in (left, right))
        if not a or not b:
            continue
        i, j = int(left["index"]), int(right["index"])
        tail = re.search(r"(?<=.)(当年|那天|当时|如今|现在|后来|此时|昨天|明天)[这那][^，。！？]{1,6}$", a)
        if tail:
            hints[i] = f"Cuối dòng phải dịch cả cụm ‘{tail.group()}’ rồi ngắt bằng ..."
            hints[j] = f"Bắt đầu ngay từ ‘{b[:5]}’, không lặp cụm ‘{tail.group()}’."
        if re.search(r"[把将].+都给我$", a):
            hints[i] = "Giữ tân ngữ và lời ra lệnh ở đây, để động từ hành động ở dòng sau."
            hints[j] = f"Bắt đầu bằng hành động ‘{b[:3]}’."
        if len(a) >= 2 and a[-2] == "的" and re.match(r"^.[你我他她它]", b):
            word = a[-1] + b[0]
            qt_engine.ensure_loaded()
            meaning = qt_engine.vietphrase.get(word)
            if meaning:
                hints[i] = f"Dịch hết phần này, kể cả từ bị cắt ‘{word}’ ({qt_engine.primary_meaning(meaning)})."
                hints[j] = f"Chữ đầu thuộc từ ‘{word}’ đã dịch. Chỉ dịch từ ‘{b[1:6]}’ trở đi."
    return hints


MASTER_TRANSLATION_PROMPT = """Nhiệm vụ của bạn là chuyển ngữ danh sách các câu thoại gốc (kèm thời lượng hiển thị tính bằng giây) sang tiếng Việt sao cho tự nhiên, trôi chảy, đủ nghĩa và khớp nhịp thuyết minh.

Dữ liệu cấu hình đầu vào:
Phong cách dịch & Xưng hô nền: {style_preset}
Từ điển thuật ngữ / Tên riêng cố định (Glossary): {glossary_json}
{style_reference_block}
{previous_context_block}

Quy tắc xử lý bắt buộc:
Tuân thủ trường ranh_gioi nếu có. Dịch đúng 1-1 theo từng index. Không gộp nghĩa câu N+1 vào N hay đẩy vế cuối của N sang N+1.
Ranh giới index ưu tiên cao hơn độ trôi chảy, ngữ pháp và tốc độ đọc. Nếu ASR cắt lửng, chỉ dịch phần nghĩa thuộc index đó, dùng dấu ... để nối ý. Không tự hoàn chỉnh một câu thiếu vị ngữ bằng động từ ở dòng sau.
Ví dụ (dấu | phân cách hai index):
- 他走了那天这封信 | 就被烧了 → Anh ấy đi rồi. Hôm ấy, bức thư này... | ...đã bị đốt.
- 把院子里的人都给我 | 赶出去 → Tất cả người trong sân, các ngươi hãy... | ...đuổi hết ra cho ta!
Nếu ASR chẻ đôi một từ, dịch trọn từ đúng một lần ở nơi bắt đầu từ đó. Giữ mọi cụm còn lại đúng dòng gốc.
1. Hiệu đính lỗi nhận diện giọng nói (ASR Error Correction): Văn bản gốc được trích xuất từ âm thanh nên có thể bị sai từ đồng âm hoặc thiếu dấu câu. Hãy dựa vào mạch ngữ cảnh của các câu trước/sau để suy luận đúng nghĩa gốc trước khi dịch.
2. Trôi chảy, đủ nghĩa & có khoảng nghỉ (Natural Dubbing Pacing): Giữ đủ các thành phần có trong chính index đó, kể cả khi cuối dòng đã bắt đầu câu mới. Đồng thời diễn đạt gọn gàng theo tốc độ nói tự nhiên (~4.2–4.5 từ/giây trên `duration_sec`) để giữ được khoảng nghỉ tự nhiên giữa các câu.
3. Viết hoa & Phiên âm Tên Riêng / Tên Nước Ngoài thành Hán-Việt: BẮT BUỘC viết hoa chữ cái đầu mỗi tiếng của mọi tên người, địa danh, tông môn, tổ chức, biệt danh, danh hiệu/thần khí riêng (ví dụ: Hàn Bối Tháp, Hà Nhân, Giang Thành, Cửu Châu, Tự Do Liên Minh, Trần Trác, Lê Niệm). Đặc biệt, mọi tên người/địa danh/thuật ngữ nước ngoài được viết bằng chữ Hán phiên âm (ví dụ: 韩贝塔 → Hàn Bối Tháp, 杰克 → Kiệt Khắc, 艾丽丝 → Ngải Lệ Ti, 亚瑟 → Á Sắt, 维多利亚 → Duy Đa Lợi Á, 罗斯 → La Tư) PHẢI chuyển sang âm Hán-Việt thuần túy; TUYỆT ĐỐI KHÔNG dịch ngược ra tiếng Anh/La-tinh (như Hàn Beta, Jack, Alice).
4. Đổi ngôi xưng hô linh hoạt theo Bối cảnh & Quan hệ: Căn cứ trường `speaker`, bảng `Glossary` và mạch hội thoại liền trước để tự đổi ngôi phù hợp (dẫn chuyện ngôi 3 dùng hắn/anh ta/tên nhân vật; bề trên–kẻ dưới dùng Sư tôn/Tiền bối–con/vãn bối hoặc Lão phu–ngươi; ngang hàng dùng tôi–cậu/huynh–đệ; đối địch dùng ta–ngươi). Nếu có Mẫu tham chiếu phía trên, ưu tiên tuyệt đối văn phong và cách xưng hô của Mẫu tham chiếu đó.
5. Ngắt dòng thẩm mỹ & Định dạng JSON: Nếu câu dài hơn 42 ký tự, chèn `\\n` tại chỗ ngắt cụm từ hợp lý (tối đa 2 dòng). Chỉ trả về duy nhất mảng JSON hợp lệ gồm đúng đủ các `index`:
[
  {{
    "index": 1,
    "translated_text": "Nội dung đã dịch"
  }}
]

Trước khi trả kết quả, kiểm tra từng dòng có dịch đủ phần cuối văn bản gốc và không mượn động từ, thời gian, chủ ngữ của dòng liền kề.
Danh sách câu thoại gốc cần xử lý:
{transcript_block}"""


_SERIES_PART_STRIP_RE = re.compile(
    r"(?:[\s\-_|:：\(\[\{]*(?:phần|phan|mùa|mua|tập|tap|part|season|ep|episode|p)\s*\d+(?:\s*[\-~–]\s*\d+)?[\)\]\} ]*)+$",
    re.IGNORECASE,
)
_COMMON_ZH_SURNAMES = set(
    "赵钱孙李周吴郑王冯陈褚卫蒋沈韩杨朱秦尤许何吕施张孔曹严华金魏陶姜戚谢邹喻柏水窦章云苏潘葛奚范彭郎鲁韦昌马苗凤花方俞任袁柳酆鲍史唐费廉岑薛雷贺倪汤滕殷罗毕郝邬安常乐于时傅皮卞齐康伍余元卜顾孟平黄和穆萧尹姚邵湛汪祁毛禹狄米贝明臧计伏成戴谈宋茅庞熊纪舒屈项祝董梁杜阮蓝闵席季麻强贾路娄危江童颜郭梅盛林刁钟徐邱骆高夏蔡田樊胡凌霍虞万支柯昝管卢莫经房裘缪干解应宗丁宣贲邓郁单杭洪包诸左石崔吉钮龚程嵇邢滑裴陆荣翁荀羊於惠甄曲家封芮羿储靳汲邴糜松井段富巫乌焦巴弓牧隗山谷车侯宓蓬全郗班仰秋仲伊宫宁仇栾暴甘钭厉戎祖武符刘景詹束龙叶幸司韶郜黎蓟薄印宿白怀蒲邰从鄂索咸籍赖卓蔺屠蒙池乔阴郁胥能苍双闻莘党翟谭贡劳逄姬申扶堵冉宰郦雍郤璩桑桂濮牛寿通边扈燕冀郏浦尚农温别庄晏柴瞿阎充慕连茹习宦艾鱼容向古易慎戈廖庾终暨居衡步都耿满弘匡国文寇广禄阙东欧殳沃利蔚越夔隆师巩厍聂晁勾敖融冷辛阚那简饶空曾毋沙乜养鞠须丰巢关蒯相查后荆红游竺权逯盖益桓公"
)


def normalize_series_key(project_name: str) -> str:
    """Derive a stable series slug (e.g. 'Toàn Cầu Sát Cơ - Phần 2 (Mùa 3-4)' -> 'toan-cau-sat-co')."""
    import unicodedata
    raw = str(project_name or "").strip()
    if not raw:
        return ""
    base = _SERIES_PART_STRIP_RE.sub("", raw).strip(" -_|:")
    if not base:
        base = raw
    norm = unicodedata.normalize("NFKD", base).encode("ascii", "ignore").decode("ascii").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", norm).strip("-")
    return slug[:80]


def _series_glossary_path(series_key: str) -> Path:
    from backend.config import DATA_DIR
    folder = DATA_DIR / "series_glossaries"
    folder.mkdir(parents=True, exist_ok=True)
    return folder / f"{series_key}.json"


def load_series_glossary(series_key: str) -> List[Dict[str, Any]]:
    """Load shared glossary entries for a series (if present)."""
    key = normalize_series_key(series_key)
    if not key:
        return []
    path = _series_glossary_path(key)
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return [x for x in data if isinstance(x, dict) and x.get("zh_name") and x.get("vi_name")]
    except Exception:
        return []


def save_series_glossary(series_key: str, entries: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Merge and persist shared glossary entries for a series atomically."""
    key = normalize_series_key(series_key)
    if not key:
        return []
    existing = {e["zh_name"]: dict(e) for e in load_series_glossary(key)}
    for item in entries or []:
        if not isinstance(item, dict):
            continue
        zh = str(item.get("zh_name") or "").strip()
        vi = str(item.get("vi_name") or "").strip()
        if zh and vi:
            prev = existing.get(zh, {})
            if prev.get("approved") and not item.get("approved"):
                continue
            existing[zh] = {**prev, **item, "zh_name": zh, "vi_name": vi}
    merged = list(existing.values())
    path = _series_glossary_path(key)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(merged, ensure_ascii=False, indent=2), encoding="utf-8")
    tmp.replace(path)
    return merged


def normalize_name_variants_and_candidates(
    cues: List[Dict[str, Any]],
    glossary: Optional[List[Dict[str, Any]]] = None,
    min_freq: int = 3,
) -> Dict[str, Any]:
    """
    Scan the full script to:
      1. Detect 1-character OCR/ASR variants of canonical glossary names (len 3-4, Hamming == 1)
         where the canonical name appears >= min_freq and >= 3x more often than the variant.
      2. Collect frequent (>= min_freq) new 3-char Chinese proper-name candidates not yet in glossary,
         pre-annotated with QuickTranslator Hán-Việt so Gemini never falls back to Pinyin.
    """
    from collections import Counter
    full_text = "\n".join(str(c.get("source_text") or "") for c in cues)
    known = {
        str(g.get("zh_name") or "").strip(): str(g.get("vi_name") or "").strip()
        for g in (glossary or [])
        if isinstance(g, dict) and g.get("zh_name")
    }
    variant_replacements: Dict[str, str] = {}
    cjk_runs = re.findall(r"[\u4e00-\u9fff]{2,}", full_text)
    ngram_counts: Counter = Counter()
    for run in cjk_runs:
        n = len(run)
        for L in (2, 3, 4):
            for i in range(0, n - L + 1):
                ngram_counts[run[i : i + L]] += 1

    for canon in list(known.keys()):
        L = len(canon)
        if L < 3 or L > 4:
            continue
        c_cnt = ngram_counts.get(canon, 0)
        if c_cnt < min_freq:
            continue
        for cand, v_cnt in ngram_counts.items():
            if len(cand) != L or cand == canon or cand in known:
                continue
            if v_cnt * 3 > c_cnt:
                continue
            diffs = sum(1 for a, b in zip(canon, cand) if a != b)
            if diffs == 1 and (cand[1:] == canon[1:] or cand[:-1] == canon[:-1]):
                variant_replacements[cand] = canon

    new_candidates: List[Dict[str, Any]] = []
    seen_new = set(known.keys()) | set(variant_replacements.keys())
    for tok, cnt in ngram_counts.most_common(400):
        if cnt < min_freq or len(tok) != 3 or tok in seen_new:
            continue
        if tok[0] in _COMMON_ZH_SURNAMES:
            hv = qt_engine.to_han_viet(tok, title_case=True)
            new_candidates.append({"zh_name": tok, "vi_hint": hv, "count": cnt})
            seen_new.add(tok)
            if len(new_candidates) >= 40:
                break

    return {
        "variant_replacements": variant_replacements,
        "new_candidates": new_candidates,
    }


def _sample_script_lines_evenly(script_lines: List[str], limit: int = 240) -> List[str]:
    if len(script_lines) <= limit:
        return script_lines
    step = len(script_lines) / float(limit)
    return [script_lines[min(len(script_lines) - 1, int(i * step))] for i in range(limit)]


class GeminiService:
    """
    Lightweight, resource-efficient Translation Engine:
    - Sends clean line-by-line `[index] source_text` transcripts directly with the Master Translation Prompt.
    - No bloated per-cue VietPhrase/RAG JSON payloads, no silent error swallowing, no destructive post-processing.
    """

    def __init__(self) -> None:
        self._key_idx = 0
        self._key_bag: List[str] = []
        self._key_bag_sig: Tuple[str, ...] = ()
        self._last_picked_key: str = ""
        self._key_lock = __import__("threading").Lock()
        self.last_used_model = "gemini-3.5-flash"
        self._exhausted_until: Dict[Tuple[str, str], float] = {}
        self._no_thinking_cfg_models: set[str] = set()
        self._thinking_stage: Dict[str, int] = {}
        self._dead_models: set[str] = set()

    def _pick_key(self, api_keys: List[str]) -> str:
        import random
        clean_keys = list(dict.fromkeys(k.strip() for k in api_keys if k and k.strip()))
        if not clean_keys:
            raise ValueError("Chưa nhập Gemini API Key")
        if len(clean_keys) == 1:
            return clean_keys[0]
        sig = tuple(sorted(clean_keys))
        with self._key_lock:
            if sig != self._key_bag_sig or not self._key_bag:
                bag = list(clean_keys)
                random.shuffle(bag)
                if len(bag) > 1 and bag[-1] == self._last_picked_key:
                    bag[0], bag[-1] = bag[-1], bag[0]
                self._key_bag = bag
                self._key_bag_sig = sig
            key = self._key_bag.pop()
            self._last_picked_key = key
            self._key_idx += 1
            return key

    @staticmethod
    def _parse_quota_reset_seconds(resp_text: str) -> Tuple[int, bool]:
        is_daily = "PerDay" in resp_text or "per_day" in resp_text.lower() or "daily" in resp_text.lower()
        m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', resp_text)
        if not m:
            m = re.search(r"retry in (\d+(?:\.\d+)?)s", resp_text, re.IGNORECASE)
        if m:
            return (max(10, int(float(m.group(1))) + 2), is_daily)
        return (3600 if is_daily else 60, is_daily)

    def _call_gemini(
        self,
        prompt: str,
        api_keys: List[str],
        model: str = "gemini-3.5-flash",
        temperature: float = 0.2,
        json_mode: bool = False,
    ) -> str:
        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        if not clean_keys:
            raise ValueError("Chưa cấu hình Gemini API Key.")

        model_remap = {
            "gemini-2.5-flash": "gemini-3.5-flash",
            "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
            "gemini-2.5-pro": "gemini-3.5-flash",
            "gemini-2.0-flash": "gemini-3.5-flash",
        }
        primary_model = model_remap.get(model, model or "gemini-3.5-flash")
        model_order = [primary_model, "gemini-3.5-flash", "gemini-3-flash-preview", "gemini-3.5-flash-lite"]
        candidate_models = []
        for m in model_order:
            if m and m not in candidate_models:
                candidate_models.append(m)

        last_err: Optional[Exception] = None
        last_quota_err: Optional[QuotaExhaustedError] = None
        min_cooldown_remaining: Optional[float] = None
        now = time.time()
        for _ in range(len(clean_keys)):
            key = self._pick_key(clean_keys)
            for candidate_model in candidate_models:
                if candidate_model in self._dead_models:
                    continue
                model_until = self._exhausted_until.get(("*", candidate_model), 0.0)
                if model_until > now:
                    continue
                until = self._exhausted_until.get((key, candidate_model), 0.0)
                if until > now:
                    rem = until - now
                    if min_cooldown_remaining is None or rem < min_cooldown_remaining:
                        min_cooldown_remaining = rem
                    continue
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
                gen_cfg: Dict[str, Any] = {"temperature": temperature}
                if json_mode:
                    gen_cfg["responseMimeType"] = "application/json"
                think_stage = self._thinking_stage.get(candidate_model, 0)
                if candidate_model in self._no_thinking_cfg_models:
                    think_stage = 2
                if think_stage == 0:
                    gen_cfg["thinkingConfig"] = {"thinkingBudget": 0}
                elif think_stage == 1:
                    gen_cfg["thinkingConfig"] = {"thinkingLevel": "minimal"}

                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": gen_cfg,
                }
                resp = None
                transient_retries = 0
                for retry in range(4):
                    try:
                        resp = requests.post(
                            url,
                            headers={"x-goog-api-key": key},
                            json=payload,
                            timeout=45,
                        )
                    except requests.RequestException as req_err:
                        last_err = RuntimeError(f"Gemini ({candidate_model}) lỗi kết nối/timeout: {type(req_err).__name__}")
                        resp = None
                        if transient_retries == 0:
                            transient_retries += 1
                            time.sleep(1.0)
                            continue
                        self._exhausted_until[("*", candidate_model)] = time.time() + 600
                        break
                    if (
                        resp.status_code == 400
                        and "thinkingConfig" in gen_cfg
                    ):
                        think_stage += 1
                        if think_stage == 1:
                            gen_cfg["thinkingConfig"] = {"thinkingLevel": "minimal"}
                        else:
                            gen_cfg.pop("thinkingConfig", None)
                        payload["generationConfig"] = gen_cfg
                        continue
                    if resp.status_code == 503 and transient_retries == 0:
                        transient_retries += 1
                        last_err = RuntimeError(f"Gemini ({candidate_model}) HTTP 503")
                        time.sleep(1.5)
                        continue
                    break

                if resp is None:
                    continue
                if resp.status_code == 429:
                    r_sec, is_d = self._parse_quota_reset_seconds(resp.text)
                    self._exhausted_until[(key, candidate_model)] = time.time() + r_sec
                    last_quota_err = QuotaExhaustedError(
                        f"Chạm giới hạn hạn mức Gemini (HTTP 429) trên {candidate_model}. Chờ {r_sec}s.",
                        reset_seconds=r_sec,
                        is_daily=is_d,
                    )
                    continue
                if resp.status_code == 401:
                    last_err = RuntimeError(
                        f"Gemini API Key bị từ chối quyền (HTTP 401). Hãy kiểm tra mục API Restrictions trên Google Cloud Console (chọn 'Don't restrict key' hoặc 'Generative Language API'). Chi tiết: {resp.text[:200]}"
                    )
                    break
                if resp.status_code == 404:
                    self._dead_models.add(candidate_model)
                    last_err = RuntimeError(f"Gemini ({candidate_model}) HTTP 404")
                    continue
                if resp.status_code == 503 and candidate_model != candidate_models[-1]:
                    self._exhausted_until[("*", candidate_model)] = time.time() + 300
                    last_err = RuntimeError(f"Gemini ({candidate_model}) HTTP 503")
                    continue
                if resp.status_code >= 400:
                    last_err = RuntimeError(f"Gemini ({candidate_model}) HTTP {resp.status_code}: {resp.text[:250]}")
                    continue

                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    last_err = RuntimeError(f"Gemini không trả về nội dung: {data}")
                    continue
                text = candidates[0]["content"]["parts"][0]["text"]
                # Cache only a configuration that actually succeeded, not arbitrary bad requests.
                self._thinking_stage[candidate_model] = think_stage
                if think_stage == 2:
                    self._no_thinking_cfg_models.add(candidate_model)
                self.last_used_model = candidate_model
                return text

        if last_quota_err is not None:
            raise last_quota_err
        if last_err is None and min_cooldown_remaining is not None:
            wait_s = max(10, int(min_cooldown_remaining) + 2)
            raise QuotaExhaustedError(
                f"Tất cả Gemini API Key đang trong thời gian chờ hạn mức (HTTP 429). Tự chạy lại sau {wait_s}s.",
                reset_seconds=wait_s,
                is_daily=wait_s >= 1800,
            )
        raise RuntimeError(f"Gọi Gemini API thất bại: {last_err}")

    def _call_openai_compat(
        self,
        prompt: str,
        api_keys: List[str],
        base_url: str = "https://api.deepseek.com/v1",
        model: str = "deepseek-flash",
        temperature: float = 0.2,
        json_object: bool = False,
        disable_thinking: bool = True,
    ) -> str:
        clean_keys = [k.strip() for k in (api_keys or []) if k and k.strip()]
        if not clean_keys:
            raise ValueError("Chưa cấu hình DeepSeek / OpenAI-Compatible API Key.")

        url = f"{(base_url or 'https://api.deepseek.com/v1').strip().rstrip('/')}/chat/completions"
        target_model = (model or "deepseek-flash").strip()
        last_err: Optional[Exception] = None
        last_quota_err: Optional[QuotaExhaustedError] = None
        min_cooldown_remaining: Optional[float] = None
        now = time.time()

        for _ in range(len(clean_keys)):
            key = self._pick_key(clean_keys)
            cache_k = (key, f"oai:{target_model}")
            until = self._exhausted_until.get(cache_k, 0.0)
            if until > now:
                rem = until - now
                if min_cooldown_remaining is None or rem < min_cooldown_remaining:
                    min_cooldown_remaining = rem
                continue

            payload: Dict[str, Any] = {
                "model": target_model,
                "messages": [
                    {
                        "role": "system",
                        "content": (
                            "Bạn là chuyên gia biên dịch phim Trung - Việt chuẩn Hán-Việt cho lồng tiếng. "
                            "Luôn trả về đúng định dạng JSON hợp lệ theo yêu cầu, không giải thích thừa."
                        ),
                    },
                    {"role": "user", "content": prompt},
                ],
                "temperature": temperature,
            }
            if json_object:
                payload["response_format"] = {"type": "json_object"}
            if disable_thinking and ("deepseek" in url.lower() or target_model.lower().startswith("deepseek")) and target_model.lower() != "deepseek-reasoner":
                payload["thinking"] = {"type": "disabled"}

            headers = {
                "Authorization": f"Bearer {key}",
                "Content-Type": "application/json",
            }
            resp = None
            for retry in range(2):
                try:
                    resp = requests.post(url, headers=headers, json=payload, timeout=120)
                except requests.RequestException as req_err:
                    last_err = RuntimeError(f"DeepSeek ({target_model}) lỗi kết nối/timeout: {req_err}")
                    resp = None
                    if retry == 0:
                        time.sleep(1.5)
                        continue
                    break
                if resp.status_code in (502, 503, 504) and retry == 0:
                    last_err = RuntimeError(f"DeepSeek ({target_model}) HTTP {resp.status_code}")
                    time.sleep(2.0)
                    continue
                break

            if resp is None:
                continue
            if resp.status_code == 429:
                retry_hdr = resp.headers.get("Retry-After") or ""
                try:
                    r_sec = max(10, int(float(retry_hdr)) + 2)
                except Exception:
                    r_sec = 30
                self._exhausted_until[cache_k] = time.time() + r_sec
                last_quota_err = QuotaExhaustedError(
                    f"Chạm giới hạn tốc độ DeepSeek API (HTTP 429) trên {target_model}. Chờ {r_sec}s.",
                    reset_seconds=r_sec,
                    is_daily=False,
                )
                continue
            if resp.status_code == 402:
                raise RuntimeError(
                    f"DeepSeek API hết số dư tài khoản (HTTP 402 Insufficient Balance). Vui lòng nạp thêm hoặc đổi key. Chi tiết: {resp.text[:200]}"
                )
            if resp.status_code == 401:
                last_err = RuntimeError(
                    f"DeepSeek API Key không hợp lệ (HTTP 401). Hãy kiểm tra lại Key/Base URL. Chi tiết: {resp.text[:200]}"
                )
                continue
            if resp.status_code >= 400:
                last_err = RuntimeError(f"DeepSeek ({target_model}) HTTP {resp.status_code}: {resp.text[:250]}")
                continue

            data = resp.json()
            choices = data.get("choices") or []
            if not choices:
                last_err = RuntimeError(f"DeepSeek không trả về nội dung: {data}")
                continue
            msg = choices[0].get("message") or {}
            text = (msg.get("content") or "").strip()
            if not text:
                last_err = RuntimeError(f"DeepSeek trả về nội dung rỗng: {data}")
                continue
            self.last_used_model = target_model
            return text

        if last_quota_err is not None:
            raise last_quota_err
        if last_err is None and min_cooldown_remaining is not None:
            wait_s = max(10, int(min_cooldown_remaining) + 2)
            raise QuotaExhaustedError(
                f"Tất cả DeepSeek API Key đang trong thời gian chờ hạn mức (HTTP 429). Tự chạy lại sau {wait_s}s.",
                reset_seconds=wait_s,
                is_daily=False,
            )
        raise RuntimeError(f"Gọi DeepSeek API thất bại: {last_err}")

    def extract_characters_and_glossary(
        self,
        cues: List[Dict[str, Any]],
        api_keys: List[str],
        model: str = "gemini-3.5-flash",
        genre: str = "tien_hiep",
        existing_glossary: Optional[List[Dict[str, Any]]] = None,
        series_key: str = "",
    ) -> Dict[str, Any]:
        existing_map: Dict[str, Dict[str, Any]] = {}
        # 1. Inherit shared Series Glossary first (if series_key provided)
        if series_key:
            for item in load_series_glossary(series_key):
                existing_map[item["zh_name"]] = dict(item)
        # 2. Overlay project-level existing glossary
        for item in (existing_glossary or []):
            if item.get("zh_name"):
                existing_map[item["zh_name"]] = dict(item)

        combined_text = "\n".join(c.get("source_text", "") for c in cues)
        for item in BUILTIN_HAN_VIET_GLOSSARY:
            if item["zh_name"] in combined_text and item["zh_name"] not in existing_map:
                existing_map[item["zh_name"]] = dict(item)

        # 3. Pre-scan full script for 1-char OCR/ASR variants and frequent (>=3) new name candidates
        precheck = normalize_name_variants_and_candidates(cues, list(existing_map.values()), min_freq=3)
        variant_map = precheck.get("variant_replacements") or {}
        if variant_map:
            for c in cues:
                src = str(c.get("source_text") or "")
                for bad, canon in variant_map.items():
                    if bad in src:
                        src = src.replace(bad, canon)
                c["source_text"] = src

        new_candidates = precheck.get("new_candidates") or []
        cand_hint_block = ""
        if new_candidates:
            lines_hint = [f"- {x['zh_name']} (gợi ý Hán-Việt: {x['vi_hint']}, xuất hiện {x['count']} lần)" for x in new_candidates[:25]]
            cand_hint_block = (
                "\nDanh sách ứng viên tên mới xuất hiện ≥ 3 lần toàn phim (hãy kiểm tra và đưa vào characters nếu đúng là tên nhân vật/địa danh, dùng chuẩn Hán-Việt, tuyệt đối không để Pinyin):\n"
                + "\n".join(lines_hint)
                + "\n"
            )

        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        script_lines = [
            f"[{c['index']}] {c.get('source_text', '')}"
            for c in cues
            if (c.get("source_text") or "").strip()
        ]
        sampled_lines = _sample_script_lines_evenly(script_lines, limit=240)
        if clean_keys and sampled_lines:
            prompt = f"""Bạn là chuyên gia biên dịch phim Cổ trang / Tiên hiệp / Kiếm hiệp / Huyền huyễn Trung Quốc.
Hãy đọc transcript (lấy mẫu đều toàn phim) bên dưới và trích xuất danh sách nhân vật, danh xưng, địa danh, tông môn xuất hiện kèm âm Hán-Việt chuẩn xác (tuyệt đối không để Pinyin, ví dụ 明修成 -> Minh Tu Thành, KHÔNG viết Minh Xiu Thành).
Lưu ý: Toàn bộ phim sử dụng chế độ Thuyết minh Đơn giọng đồng nhất 1 giọng đọc ('BV074_streaming') để đảm bảo âm lượng và tần số ổn định, không chia giọng theo nhân vật.
{cand_hint_block}
Trả về JSON:
{{
  "characters": [
    {{
      "zh_name": "Chữ Hán",
      "vi_name": "Tên Hán-Việt chuẩn",
      "gender": "male|female|neutral",
      "role": "Vai trò",
      "pronouns": "Xưng hô (VD: Ta - Ngươi)",
      "voice_type": "BV074_streaming"
    }}
  ],
  "cue_speakers": {{
    "1": "Tên Hán-Việt người nói câu 1"
  }}
}}

Transcript:
{chr(10).join(sampled_lines)}"""
            raw_json = self._call_gemini(prompt, clean_keys, model=model, temperature=0.1, json_mode=True)
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json.strip())
            res = json.loads(cleaned)
            for char in res.get("characters") or []:
                zh = (char.get("zh_name") or "").strip()
                if not zh:
                    continue
                if zh in existing_map and existing_map[zh].get("approved"):
                    continue
                qt_hv = qt_engine.to_han_viet(zh, title_case=True)
                vi_name = (char.get("vi_name") or "").strip() or qt_hv
                existing_map[zh] = {
                    "zh_name": zh,
                    "pinyin": qt_hv,
                    "vi_name": vi_name,
                    "gender": char.get("gender") or "neutral",
                    "role": char.get("role") or "Nhân vật",
                    "pronouns": char.get("pronouns") or "Ta - Ngươi",
                    "voice_type": "BV074_streaming",
                }
            if series_key and existing_map:
                try:
                    save_series_glossary(series_key, list(existing_map.values()))
                except Exception:
                    pass
            cue_speakers = res.get("cue_speakers") or {}
            for c in cues:
                sp = cue_speakers.get(str(c["index"]))
                if sp:
                    c["speaker"] = sp

        return {
            "glossary": list(existing_map.values()),
            "cues": cues,
            "source": f"Gemini ({self.last_used_model})",
        }

    @staticmethod
    def _parse_gemini_json_output(raw_output: str, batch_cues: List[Dict[str, Any]]) -> Dict[int, str]:
        """Parse JSON response array: [{'index': 1, 'translated_text': '...'}, ...]"""
        result: Dict[int, str] = {}
        cleaned = raw_output.strip()
        if cleaned.startswith("```"):
            cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
            cleaned = re.sub(r"\s*```$", "", cleaned)
        try:
            data = json.loads(cleaned)
            if isinstance(data, list):
                for item in data:
                    if isinstance(item, dict) and "index" in item and "translated_text" in item:
                        result[int(item["index"])] = str(item["translated_text"]).strip()
            elif isinstance(data, dict):
                for k in ("translations", "cues", "subtitles", "data", "result"):
                    if k in data and isinstance(data[k], list):
                        for item in data[k]:
                            if isinstance(item, dict) and "index" in item and "translated_text" in item:
                                result[int(item["index"])] = str(item["translated_text"]).strip()
                        break
        except Exception:
            # Recover complete objects independently, even in a truncated array.
            decoder = json.JSONDecoder()
            for match in re.finditer(r"\{", cleaned):
                try:
                    row, _ = decoder.raw_decode(cleaned, match.start())
                    if isinstance(row.get("translated_text"), str):
                        result[int(row["index"])] = row["translated_text"].strip()
                except (ValueError, TypeError, KeyError):
                    continue

        # Fallback if model returned plain lines: [1] ...
        if not result:
            idx_pattern = re.compile(r"^\[?(\d+)\]?(?:\s*[:.\-–—]\s*|\s+)(.+)$")
            for line in cleaned.splitlines():
                line = line.strip()
                if not line or line.startswith("```") or line.startswith("#"):
                    continue
                m = idx_pattern.match(line)
                if m:
                    result[int(m.group(1))] = m.group(2).strip()

        # Reject placeholder punctuation-only outputs (e.g. "...", "…", "---") on real dialogue cues
        if result and batch_cues:
            src_by_idx = {
                int(c.get("index", 0)): str(c.get("source_text") or "").strip()
                for c in batch_cues
                if c.get("index") is not None
            }
            for k in list(result.keys()):
                val = result[k]
                if not re.search(r"[^\W_]", val, re.UNICODE):
                    src = src_by_idx.get(k, "")
                    if len(re.findall(r"[^\W_]", src, re.UNICODE)) >= 2:
                        del result[k]

        return result

    def translate_cues(
        self,
        cues: List[Dict[str, Any]],
        glossary: List[Dict[str, Any]],
        api_keys: List[str],
        model: str = "gemini-3.5-flash",
        genre: str = "tien_hiep",
        condense_for_dubbing: bool = True,
        skip_translated: bool = False,
        checkpoint_callback: Optional[Callable[[List[Dict[str, Any]]], None]] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        stop_on_quota_exhausted: bool = True,
        style_profile: str = "",
        mode: str = "hybrid",
        project_title: str = "",
        auto_context_bible: Optional[Dict[str, Any]] = None,
        bible_callback: Optional[Callable[[Dict[str, Any], str], None]] = None,
        deepseek_api_keys: Optional[List[str]] = None,
        deepseek_base_url: str = "https://api.deepseek.com/v1",
        deepseek_model: str = "deepseek-flash",
        **kwargs: Any,
    ) -> Dict[str, Any]:
        from backend.auto_context_service import (
            build_auto_story_bible,
            format_badge_label,
            format_story_bible_prompt,
        )
        from backend.knowledge_tm import knowledge_tm
        from backend import film_names, watch_learn
        classic_cloud = bool(kwargs.get("classic_cloud"))
        if not classic_cloud:
            from backend.local_llm_service import local_llm_svc

        film = kwargs.get("name_scope") or ""
        scoped = bool(film and (classic_cloud or kwargs.get("watch_learn_enabled")))
        scoped_prompt = scoped and not classic_cloud
        main_genre = watch_learn.genre_id(genre, "")
        secondary_genres = watch_learn.genre_tags(kwargs.get("genre_tags"), main_genre) if scoped else []
        locked_terms = watch_learn.terms_for_film(knowledge_tm, film) if scoped else []
        def active_rules():
            names = knowledge_tm.name_rules(film) if film else []
            if classic_cloud:
                names = [name for name in names if name.get("locked")]
            return watch_learn.effective_rules(locked_terms, names)

        rules = active_rules()
        total_all = len(cues)
        target_cues = [
            c for c in cues if not (skip_translated and (c.get("translated_text") or "").strip())
        ]
        already_done = total_all - len(target_cues)
        if not target_cues:
            if progress_callback:
                progress_callback(total_all, total_all, "Tất cả câu thoại đã được dịch đầy đủ!")
            return {
                "cues": cues,
                "glossary": glossary,
                "engine": "Skip Translated",
                "style_profile": style_profile,
                "auto_context_bible": auto_context_bible,
            }

        norm_mode = (mode or "hybrid").strip().lower()
        if classic_cloud:
            if norm_mode == "local":
                raise ValueError("AI Local đã tắt. Hãy chọn Gemini hoặc DeepSeek.")
            norm_mode = "deepseek" if norm_mode in ("deepseek", "hybrid_deepseek") else "gemini"
        if norm_mode not in ("hybrid", "local", "gemini", "deepseek", "hybrid_deepseek"):
            norm_mode = "hybrid"
        use_deepseek = norm_mode in ("deepseek", "hybrid_deepseek")
        ds_keys = [k.strip() for k in (deepseek_api_keys or []) if k and k.strip()]
        ds_base_url = (deepseek_base_url or "https://api.deepseek.com/v1").strip()
        ds_model = (deepseek_model or "deepseek-flash").strip()

        # TIER 0: Automatic Context, Genre & Pronoun Detection (1-shot Story Bible, cached per project)
        if progress_callback:
            progress_callback(
                already_done,
                total_all,
                "🧭 Đang tự động phân tích bối cảnh phim & quy tắc xưng hô...",
            )
        ai_bible_fn: Optional[Callable[[str], str]] = None
        if use_deepseek and ds_keys:
            ai_bible_fn = lambda p: self._call_openai_compat(
                prompt=p,
                api_keys=ds_keys,
                base_url=ds_base_url,
                model=ds_model,
                temperature=0.1,
                json_object=True,
            )
        elif norm_mode in ("hybrid", "gemini") and api_keys:
            ai_bible_fn = lambda p: self._call_gemini(
                prompt=p,
                api_keys=api_keys,
                model=model,
                temperature=0.1,
                json_mode=True,
            )
        elif not classic_cloud and local_llm_svc.is_available():
            ai_bible_fn = lambda p: local_llm_svc.call_json_text(p, timeout=60.0)

        if classic_cloud and not (
            isinstance(auto_context_bible, dict) and (
                auto_context_bible.get("source") == "user"
                or auto_context_bible.get("cloud_engine") == norm_mode
            )
        ):
            # Older projects cannot distinguish a local Story Bible from a cloud one.
            auto_context_bible = None
        auto_bible = build_auto_story_bible(
            title=project_title,
            cues=cues,
            ai_call_fn=ai_bible_fn,
            existing_bible=auto_context_bible,
        )
        if classic_cloud and auto_bible.get("source") == "ai":
            auto_bible = dict(auto_bible, cloud_engine=norm_mode)
        candidates = list(auto_bible.get("key_characters") or [])
        if film:
            # A name can already be in the Story Bible, so the model need not repeat it in "names".
            candidates.extend(dict(zh=g.get("zh_name") or "", vi=g.get("vi_name") or "") for g in (glossary or []))
            readings = [{"zh": z, "vi": qt_engine.to_han_viet(z, title_case=True)}
                        for z in {ch.get("zh") for ch in candidates if ch.get("zh")}]
            knowledge_tm.learn_from_archive(film, candidates + readings, [c.get("source_text") for c in cues], auto_bible["bucket"])
            rules = active_rules()

        def learn_resolved(items):
            if film and candidates:
                knowledge_tm.learn_names(film, ((ch["zh"], ch["vi"], c.get("source_text") or "",
                                                  c.get("translated_text") or "")
                                                 for c in items for ch in candidates if ch.get("zh") and ch.get("vi")))
                rules[:] = active_rules()

        if rules:
            by_zh = {r["zh"]: r["vi"] for r in rules}
            auto_bible = dict(auto_bible)
            auto_bible["key_characters"] = [dict(ch, vi=by_zh.get(ch.get("zh"), ch.get("vi")))
                                            for ch in auto_bible.get("key_characters", [])]
        style_profile = auto_bible["bucket"]
        if bible_callback is not None:
            try:
                bible_callback(auto_bible, style_profile)
            except Exception:
                pass
        auto_context_block = format_story_bible_prompt(auto_bible)
        manual_note = watch_learn.genre_note(main_genre) if scoped_prompt else ""
        genre_instructions = ""
        if scoped_prompt:
            genre_instructions = ("\nƯu tiên giọng cảnh theo trường giong_canh nếu có, rồi thể loại chính; "
                                  "không chép xưng hô từ gợi ý khi vai nói/nghe khác. "
                                  "Thuật ngữ đã khóa có ưu tiên cao hơn quy tắc phiên âm mặc định.")
            if manual_note:
                genre_instructions += "\nThể loại chính được chọn: " + manual_note
            if secondary_genres:
                genre_instructions += "\nNhãn phụ chỉ để định hướng: " + " ".join(
                    watch_learn.genre_note(g) for g in secondary_genres)
        auto_context_block += genre_instructions

        def cue_context(cue):
            return watch_learn.cue_prompt_fields(cue, main_genre, style_profile) if scoped_prompt else {}

        def memory_hints(items):
            if classic_cloud:
                return {}  # No unapproved legacy/local examples in classic cloud requests.
            if not scoped:
                return knowledge_tm.lookup_fuzzy_hints(items, style_profile=style_profile, min_similarity=0.75)
            clues = watch_learn.hints(knowledge_tm, film, main_genre, style_profile, items,
                                     tuple(rule["zh"] for rule in rules))
            # Old records lack film/role; only allow compatible same-genre hints, never exact fill.
            inferred = watch_learn.AUTO_GENRES.get(style_profile)
            eligible = [c for c in items if int(c["index"]) not in clues
                        and not c.get("scene_genre") and (not main_genre or main_genre == inferred)]
            if eligible:
                by_index = {int(c["index"]): c for c in eligible}
                for idx, hint in knowledge_tm.lookup_fuzzy_hints(
                    eligible, style_profile=style_profile, min_similarity=0.75
                ).items():
                    example, vi, _ = hint
                    src = by_index[idx].get("source_text") or ""
                    if (watch_learn.compatible(src, example, (r["zh"] for r in rules))
                        and not film_names.conflicts(rules, src, vi)):
                        clues[idx] = hint
            return clues

        if progress_callback:
            progress_callback(
                already_done,
                total_all,
                f"🧭 Bối cảnh tự nhận diện: {format_badge_label(auto_bible)}",
            )

        lookup_reasons = {}
        local_hints_seen = set()
        cloud_hints_seen = set()

        def local_hints(items):
            clues = memory_hints(items)
            local_hints_seen.update(clues)
            return clues

        def mark_ai(cue, hints):
            cue["translation_origin"] = "ai_with_hint" if int(cue["index"]) in hints else "ai_new"
            cue["translation_reason"] = lookup_reasons.get(int(cue["index"]))

        tm_hit_count = 0
        local_hit_count = 0
        gemini_hit_count = 0
        done_so_far = already_done
        remaining_cues = list(target_cues)

        # TIER 1: Knowledge TM exact/normalized lookup (< 1 ms) — enabled for all modes
        if norm_mode in ("hybrid", "local", "gemini", "deepseek", "hybrid_deepseek"):
            if scoped:
                tm_hits, remaining_cues = watch_learn.lookup(knowledge_tm, film, main_genre, style_profile, remaining_cues, lookup_reasons)
            else:
                tm_hits, remaining_cues = knowledge_tm.lookup_batch(remaining_cues, style_profile=style_profile)
            for c in target_cues:
                cid = int(c["index"])
                if cid in tm_hits and film_names.conflicts(rules, c["source_text"], tm_hits[cid]):
                    del tm_hits[cid]
                    lookup_reasons[cid] = "locked_term_mismatch"
                    remaining_cues.append(c)
            remaining_cues.sort(key=lambda c: int(c["index"]))
            if tm_hits:
                for c in target_cues:
                    cid = int(c["index"])
                    if cid in tm_hits:
                        c["translated_text"] = tm_hits[cid]
                        c["translation_origin"] = "approved" if scoped else "legacy_memory"
                        c["translation_reason"] = "same_context" if scoped else None
                tm_hit_count = len(tm_hits)
                done_so_far = min(total_all, done_so_far + tm_hit_count)
                if progress_callback:
                    progress_callback(
                        done_so_far,
                        total_all,
                        f"🧠 Kho Tri Thức khớp {tm_hit_count} câu · Còn {len(remaining_cues)} câu",
                    )
                if checkpoint_callback:
                    checkpoint_callback(cues)

            if not remaining_cues:
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "auto_learned_count": 0,
                    "han_viet_fixes_count": 0,
                    "engine": f"Knowledge TM ({tm_hit_count}/{len(target_cues)} câu)",
                    "quota_paused": False,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }

        # Only scan Quick Translator dictionary when Auto Story Bible has not already locked characters
        if not (auto_bible.get("key_characters") or []):
            try:
                extracted = qt_engine.extract_names_and_terms_from_cues(
                    cues=cues,
                    existing_glossary=glossary or [],
                    auto_learn_to_names2=False,
                )
                glossary = [g for g in extracted if not g.get("is_new_learned")]
            except Exception:
                glossary = glossary or []

        glossary_clean: List[Dict[str, str]] = []
        glossary_clean.extend({"zh": r["zh"], "vi": r["vi"]} for r in rules)
        seen_gl_zh = {r["zh"] for r in rules}
        # Priority 1: Characters locked by Auto Story Bible (guarantees name, gender & pronoun consistency)
        for ch in [*(auto_bible.get("key_characters") or []),
                   *(auto_bible.get("key_locations") or []),
                   *(auto_bible.get("locations") or [])]:
            if not isinstance(ch, dict):
                continue
            zh = (ch.get("zh") or "").strip()
            vi = (ch.get("vi") or "").strip()
            if zh and vi and zh not in seen_gl_zh:
                seen_gl_zh.add(zh)
                entry: Dict[str, str] = {"zh": zh, "vi": vi}
                if ch.get("gender"):
                    entry["gender"] = ch["gender"]
                if ch.get("role"):
                    entry["role"] = ch["role"]
                if ch.get("pronouns"):
                    entry["pronouns"] = ch["pronouns"]
                glossary_clean.append(entry)
        # Priority 2: Verified project & Quick Translator dictionary entries
        for g in (glossary or []):
            zh = (g.get("zh_name") or "").strip()
            vi = (g.get("vi_name") or "").strip()
            if zh and vi and zh not in seen_gl_zh:
                seen_gl_zh.add(zh)
                entry = {"zh": zh, "vi": vi}
                if g.get("role"):
                    entry["role"] = g["role"]
                if g.get("pronouns"):
                    entry["pronouns"] = g["pronouns"]
                glossary_clean.append(entry)

        # TIER 2: Local-only mode runs sequential Local pass;
        # Hybrid modes (hybrid / hybrid_deepseek) use Parallel API-Seeded Smart Hybrid 50/50 below!
        local_model_used = ""
        use_parallel_hybrid = (
            norm_mode in ("hybrid", "hybrid_deepseek")
            and remaining_cues
            and local_llm_svc.is_available()
            and ((norm_mode == "hybrid_deepseek" and bool(ds_keys)) or (norm_mode == "hybrid" and bool(api_keys)))
        )
        if (norm_mode == "local" or (norm_mode in ("hybrid", "hybrid_deepseek") and not use_parallel_hybrid)) and remaining_cues:
            if cancel_check and cancel_check():
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": "Đã tạm dừng theo yêu cầu",
                    "cancelled": True,
                }
            if local_llm_svc.is_available():
                local_base_done = done_so_far

                def _local_prog(cur: int, tot: int, msg: str) -> None:
                    if progress_callback:
                        progress_callback(min(total_all, local_base_done + cur), total_all, f"🖥️ {msg}")

                def _on_local_batch_done(resolved_map: Dict[int, str], batch_items: List[Dict[str, Any]]) -> None:
                    nonlocal local_hit_count, done_so_far
                    saved_here: List[Dict[str, Any]] = []
                    for c in batch_items:
                        cid = int(c["index"])
                        if cid in resolved_map:
                            c["translated_text"] = resolved_map[cid]
                            mark_ai(c, local_hints_seen)
                            saved_here.append(c)
                    if saved_here:
                        local_hit_count += len(saved_here)
                        done_so_far = min(total_all, done_so_far + len(saved_here))
                        learn_resolved(saved_here)
                        if not scoped:
                            knowledge_tm.save_batch(
                                [c for c in saved_here if not film_names.review_cue(c, rules)],
                                style_profile=style_profile,
                                source_engine=f"local:{local_llm_svc.select_best_model() or 'ollama'}",
                                quality_score=0.80,
                            )
                        if checkpoint_callback:
                            checkpoint_callback(cues)

                local_resolved, escalated_cues, local_model_used = local_llm_svc.translate_cues_local(
                    cues=remaining_cues,
                    style_profile=style_profile,
                    condense_for_dubbing=condense_for_dubbing,
                    few_shot_fn=(lambda b: [] if scoped else knowledge_tm.get_contextual_few_shot(
                        b, style_profile=style_profile, limit=5)),
                    **({"cue_context_fn": cue_context, "hint_fn": local_hints} if scoped else {}),
                    glossary=glossary_clean,
                    all_cues=cues,
                    auto_context_block=auto_context_block,
                    batch_size=20,
                    on_progress=_local_prog,
                    cancel_check=cancel_check,
                    on_batch_resolved=_on_local_batch_done,
                )
                if cancel_check and cancel_check():
                    if checkpoint_callback:
                        checkpoint_callback(cues)
                    return {
                        "cues": cues,
                        "glossary": glossary,
                        "engine": f"Đã tạm dừng Local AI (đã lưu {local_hit_count} câu)",
                        "cancelled": True,
                        "style_profile": style_profile,
                        "auto_context_bible": auto_bible,
                    }
                remaining_cues = escalated_cues

            if norm_mode == "local":
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "auto_learned_count": local_hit_count,
                    "han_viet_fixes_count": 0,
                    "engine": f"Local AI ({local_model_used or 'unavailable'}) · TM {tm_hit_count} · Local {local_hit_count}",
                    "quota_paused": False,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }
            if not remaining_cues:
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "auto_learned_count": local_hit_count,
                    "han_viet_fixes_count": 0,
                    "engine": f"Hybrid (TM {tm_hit_count} + Local {local_hit_count} · {local_model_used})",
                    "quota_paused": False,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }

        target_cues = remaining_cues

        style_preset = manual_note or auto_bible.get("setting_summary") or STYLE_PRESETS.get(
            genre,
            "Tự động phân biệt bối cảnh (Cổ trang / Hiện đại / Mạt thế / Thuyết minh) theo mạch hội thoại và đổi ngôi xưng hô linh hoạt",
        )
        style_reference_block = auto_context_block

        boundary_hints = _boundary_hints(cues)
        batch_size = 36
        total_batches = max(1, (len(target_cues) + batch_size - 1) // batch_size)
        cue_pos_by_idx = {int(c["index"]): pos for pos, c in enumerate(cues)}

        cjk_re = re.compile(r"[\u4e00-\u9fff]+")

        def _has_cjk(txt: str) -> bool:
            return bool(cjk_re.search(txt or ""))

        def _scrub_leftover_cjk(txt: str) -> str:
            if not txt or not _has_cjk(txt):
                return txt
            def _repl(m: re.Match) -> str:
                span = m.group(0)
                try:
                    hv = (qt_engine.to_han_viet(span, title_case=False) or "").strip()
                    if hv and not _has_cjk(hv):
                        return f" {hv} "
                except Exception:
                    pass
                return " "
            cleaned = cjk_re.sub(_repl, txt)
            cleaned = re.sub(r"[ \t]{2,}", " ", cleaned)
            cleaned = re.sub(r" ([.,!?;:])", r"\1", cleaned)
            return cleaned.strip()

        def _translate_gemini_subbatch(
            sub_batch: List[Dict[str, Any]],
            strict_no_cjk: bool = False,
            keys_override: Optional[List[str]] = None,
        ) -> Dict[int, str]:
            first_pos = cue_pos_by_idx.get(int(sub_batch[0]["index"]), 0)
            last_pos = cue_pos_by_idx.get(int(sub_batch[-1]["index"]), first_pos)

            # Expanded 2-way Context Bridge: 5 previous cues (zh + vi) + 2 lookahead Chinese cues
            prev_slice = cues[max(0, first_pos - 5) : first_pos]
            prev_lines = []
            for pc in prev_slice:
                p_src = (pc.get("source_text") or "").strip()
                p_vi = (pc.get("translated_text") or "").strip()
                if scoped_prompt and any(cue_context(pc) != cue_context(c)
                                  or watch_learn.role(pc.get("speaker")) != watch_learn.role(c.get("speaker"))
                                  for c in sub_batch):
                    p_vi = ""  # The source is useful context; a different role's wording is not.
                if not p_src and not p_vi:
                    continue
                spk = pc.get("speaker") or "Nhân vật"
                if p_src and p_vi:
                    prev_lines.append(f"[{pc['index']}] ({spk}): {p_src} => {p_vi}")
                else:
                    prev_lines.append(f"[{pc['index']}] ({spk}): {p_vi or p_src}")
            next_slice = cues[last_pos + 1 : last_pos + 3]
            next_lines = [
                f"[{nc['index']}]: {(nc.get('source_text') or '').strip()}"
                for nc in next_slice
                if (nc.get("source_text") or "").strip()
            ]
            ctx_parts: List[str] = []
            if prev_lines:
                ctx_parts.append(
                    "Ngữ cảnh 5 câu liền trước (chỉ để nối mạch, giữ đúng chủ ngữ & ngôi xưng, không dịch lại):\n"
                    + "\n".join(prev_lines)
                )
            if next_lines:
                ctx_parts.append(
                    "Ngữ cảnh 2 câu kế tiếp (chỉ đọc để hiểu câu bị ASR ngắt lửng, KHÔNG dịch lại):\n"
                    + "\n".join(next_lines)
                )

            # Contextual RAG Few-Shot from Knowledge TM (relevance-filtered top-3 examples)
            ctx_examples = [] if scoped or classic_cloud else knowledge_tm.get_contextual_few_shot(
                sub_batch, style_profile=style_profile, limit=3, min_overlap=2, allow_fallback=False
            )
            if ctx_examples:
                ex_lines = [f'- "{s}" => "{t}"' for s, t in ctx_examples]
                ctx_parts.append(
                    "Ví dụ mẫu sát ngữ cảnh đã duyệt từ Kho Tri Thức (ưu tiên giữ đúng văn phong này):\n"
                    + "\n".join(ex_lines)
                )

            # Style-specific correction rules learned from user edits
            joined_zh = " ".join((c.get("source_text") or "") for c in sub_batch)
            corr_rules = [] if scoped or classic_cloud else knowledge_tm.get_correction_rules(style_profile, batch_text=joined_zh, limit=6)
            if corr_rules:
                corr_lines = [
                    (f'- "{r["zh"]}": TRÁNH "{r["bad_vi"]}" → NÊN "{r["good_vi"]}"'
                     if r.get("bad_vi") else f'- "{r["zh"]}" → "{r["good_vi"]}"')
                    for r in corr_rules
                ]
                ctx_parts.append(
                    "Quy tắc sửa lỗi ưu tiên theo thể loại:\n" + "\n".join(corr_lines)
                )

            previous_context_block = ("\n\n".join(ctx_parts) + "\n") if ctx_parts else ""

            # Per-Batch Glossary Filtering: only include terms appearing in this sub-batch
            active = {g['zh']: g for g in glossary_clean if g['zh'] in joined_zh}
            active.update({r['zh']: {'zh': r['zh'], 'vi': r['vi']} for r in rules if r['zh'] in joined_zh})
            batch_glossary = list(active.values())
            glossary_json_str = (
                json.dumps(batch_glossary, ensure_ascii=False, indent=2)
                if batch_glossary
                else "[]"
            )

            fuzzy_hints = memory_hints(sub_batch)
            batch_input = []
            for c in sub_batch:
                cid = int(c["index"])
                item = {
                    "index": cid,
                    "speaker": (c.get("speaker") or "Nhân vật").strip(),
                    "duration_sec": round(
                        max(0.4, (int(c.get("end_ms", 0)) - int(c.get("start_ms", 0))) / 1000.0),
                        2,
                    ),
                    "text": (c.get("source_text") or "").strip(),
                }
                if cid in boundary_hints:
                    item["ranh_gioi"] = boundary_hints[cid]
                item.update(cue_context(c))
                if cid in fuzzy_hints:
                    _, h_vi, _ = fuzzy_hints[cid]
                    item["tm_hint"] = h_vi
                batch_input.append(item)
            transcript_block = json.dumps(batch_input, ensure_ascii=False, indent=2)

            prompt = MASTER_TRANSLATION_PROMPT.format(
                style_preset=style_preset,
                glossary_json=glossary_json_str,
                style_reference_block=style_reference_block,
                previous_context_block=previous_context_block,
                transcript_block=transcript_block,
            )
            if film:
                prompt += ('\nTrong mỗi mục JSON, chỉ khi gặp tên riêng mới ngoài bảng tên, thêm '
                           'trường names dạng [{"zh":"chữ gốc","vi":"tên trong bản dịch"}].')
            if strict_no_cjk:
                prompt += (
                    "\n\n[CẢNH BÁO BẮT BUỘC — CẤM SÓT CHỮ HÁN]: "
                    "TUYỆT ĐỐI KHÔNG ĐƯỢC để sót bất kỳ ký tự tiếng Trung/chữ Hán (中文) nào trong bản dịch tiếng Việt. "
                    "Mọi từ lóng, tên riêng, thuật ngữ đều PHẢI dịch sang tiếng Việt tự nhiên hoặc phiên âm Hán-Việt 100%, "
                    "không kèm ngoặc giải thích chữ Hán."
                )
            if use_deepseek:
                raw_out = self._call_openai_compat(
                    prompt=prompt,
                    api_keys=keys_override if keys_override is not None else ds_keys,
                    base_url=ds_base_url,
                    model=ds_model,
                    temperature=0.15 if strict_no_cjk else 0.2,
                    json_object=False,
                )
            else:
                raw_out = self._call_gemini(
                    prompt=prompt,
                    api_keys=keys_override if keys_override is not None else api_keys,
                    model=model,
                    temperature=0.15 if strict_no_cjk else 0.2,
                    json_mode=True,
                )
            parsed = self._parse_gemini_json_output(raw_out, sub_batch)
            with _tm_lock:
                # Only record hints for cues whose answer came from this successful prompt.
                for cid in parsed:
                    if cid in fuzzy_hints:
                        cloud_hints_seen.add(cid)
                    else:
                        cloud_hints_seen.discard(cid)
            if film:
                candidates = film_names.names_in_response(raw_out)
                evidence = []
                for cue in sub_batch:
                    idx = int(cue['index'])
                    for pair in candidates.get(idx, []):
                        if isinstance(pair, dict) and isinstance(pair.get('zh'), str) and isinstance(pair.get('vi'), str):
                            evidence.append((pair['zh'].strip(), pair['vi'].strip(), cue['source_text'], parsed.get(idx, '')))
                if evidence:
                    with _tm_lock:
                        knowledge_tm.learn_names(film, evidence)
                        rules[:] = watch_learn.effective_rules(locked_terms, knowledge_tm.name_rules(film))
            return parsed

        import threading as _threading
        from concurrent.futures import ThreadPoolExecutor as _TPE

        _tm_lock = _threading.Lock()
        translated_here = []

        def reconcile_translations():
            if film and translated_here:
                final_rules = watch_learn.effective_rules(locked_terms, knowledge_tm.name_rules(film))
                if final_rules:
                    film_names.reconcile_names(translated_here, final_rules, knowledge_tm.name_evidence(film))

        failed_batches = 0
        consecutive_errors = 0
        active_cloud_model = ds_model if use_deepseek else model
        active_cloud_icon = "🐋 DeepSeek" if use_deepseek else "✨ Gemini"
        active_key_pool = ds_keys if use_deepseek else [k.strip() for k in (api_keys or []) if k and k.strip()]
        all_batches = [target_cues[s : s + batch_size] for s in range(0, len(target_cues), batch_size)]
        # Gemini always runs 5-thread parallel waves (capped by key count); DeepSeek stays strictly 1-thread
        wave_size = 1 if use_deepseek else min(5, max(1, len(active_key_pool)))

        def _exec_single_batch(batch_items: List[Dict[str, Any]], slot_idx: int) -> Dict[int, str]:
            rot_keys = (
                active_key_pool[slot_idx % len(active_key_pool) :] + active_key_pool[: slot_idx % len(active_key_pool)]
                if active_key_pool
                else None
            )
            parsed_map = _translate_gemini_subbatch(batch_items, keys_override=rot_keys)
            with _tm_lock:
                rules_snap = list(rules)
            retry_needed = [
                c for c in batch_items
                if int(c["index"]) not in parsed_map or _has_cjk(parsed_map.get(int(c["index"]), ""))
                or film_names.conflicts(rules_snap, c["source_text"], parsed_map.get(int(c["index"]), ""))
            ]
            if retry_needed:
                for m_start in range(0, len(retry_needed), 16):
                    retry_sub = retry_needed[m_start : m_start + 16]
                    prior_hints = {int(c["index"]): int(c["index"]) in cloud_hints_seen for c in retry_sub}
                    retry_map = _translate_gemini_subbatch(retry_sub, strict_no_cjk=True, keys_override=rot_keys)
                    for r_idx, r_txt in retry_map.items():
                        if r_txt and (not _has_cjk(r_txt) or r_idx not in parsed_map):
                            parsed_map[r_idx] = r_txt
                        elif prior_hints.get(r_idx):
                            with _tm_lock:
                                cloud_hints_seen.add(r_idx)
                        else:
                            with _tm_lock:
                                cloud_hints_seen.discard(r_idx)
            return parsed_map

        # --- v3.3.5 PARALLEL API-SEEDED SMART HYBRID 50/50 (optional mode; default remains Full Gemini API) ---
        if use_parallel_hybrid and target_cues:
            from backend.hybrid_router import run_parallel_hybrid

            local_model_used = local_llm_svc.select_best_model() or "ollama"
            api_slot_counter = [0]

            def _api_batch_runner(batch: List[Dict[str, Any]]) -> Tuple[int, List[Tuple[str, str]]]:
                nonlocal gemini_hit_count, done_so_far
                with _tm_lock:
                    slot = api_slot_counter[0]
                    api_slot_counter[0] += 1
                parsed_map = _exec_single_batch(batch, slot)
                saved_in_batch: List[Dict[str, Any]] = []
                clean_for_tm: List[Dict[str, Any]] = []
                pairs: List[Tuple[str, str]] = []
                with _tm_lock:
                    for c in batch:
                        idx = int(c["index"])
                        if idx in parsed_map:
                            val = parsed_map[idx]
                            had_cjk = _has_cjk(val)
                            if had_cjk:
                                val = _scrub_leftover_cjk(val)
                            c["translated_text"] = val
                            c["translation_origin"] = "ai"
                            saved_in_batch.append(c)
                            pairs.append(((c.get("source_text") or "").strip(), val))
                            if not had_cjk and val and not _has_cjk(val):
                                clean_for_tm.append(c)
                    translated_here.extend(saved_in_batch)
                    gemini_hit_count += len(saved_in_batch)
                    done_so_far = min(total_all, done_so_far + len(saved_in_batch))
                    if clean_for_tm:
                        knowledge_tm.save_batch(
                            clean_for_tm,
                            style_profile=style_profile,
                            source_engine=f"deepseek:{self.last_used_model}" if use_deepseek else f"gemini:{self.last_used_model}",
                            quality_score=0.95,
                        )
                    if progress_callback:
                        progress_callback(
                            done_so_far, total_all,
                            f"⚡ Hybrid song song 50/50 ({active_cloud_icon}: {gemini_hit_count} · Local: {local_hit_count} / {total_all})",
                        )
                    if checkpoint_callback:
                        checkpoint_callback(cues)
                return len(saved_in_batch), pairs

            def _local_chunk_runner(chunk: List[Dict[str, Any]], seed_pairs: List[Tuple[str, str]]) -> Dict[int, str]:
                return local_llm_svc.translate_chunk_json(
                    chunk=chunk,
                    all_cues=cues,
                    seed_examples=seed_pairs,
                    style_profile=style_profile,
                    glossary=glossary_clean,
                    auto_context_block=auto_context_block,
                    model=local_model_used,
                )

            def _on_local_ok(accepted_map: Dict[int, str], chunk: List[Dict[str, Any]]) -> None:
                nonlocal local_hit_count, done_so_far
                saved_here: List[Dict[str, Any]] = []
                with _tm_lock:
                    for c in chunk:
                        cid = int(c["index"])
                        if cid in accepted_map:
                            c["translated_text"] = accepted_map[cid]
                            c["translation_origin"] = "local_hybrid"
                            saved_here.append(c)
                    if saved_here:
                        local_hit_count += len(saved_here)
                        done_so_far = min(total_all, done_so_far + len(saved_here))
                        # Keep main translation_memory.db strictly DeepSeek & Gemini only
                        if progress_callback:
                            progress_callback(
                                done_so_far, total_all,
                                f"⚡ Hybrid song song 50/50 ({active_cloud_icon}: {gemini_hit_count} · Local: {local_hit_count} / {total_all})",
                            )
                        if checkpoint_callback:
                            checkpoint_callback(cues)

            hyb = run_parallel_hybrid(
                remaining_cues=target_cues,
                all_cues=cues,
                api_translate_batch_fn=_api_batch_runner,
                local_translate_chunk_fn=_local_chunk_runner,
                on_local_accepted_fn=_on_local_ok,
                glossary=glossary_clean,
                style_profile=style_profile,
                qt_engine=qt_engine,
                seed_size=batch_size,
                max_local_ratio=0.50,
                api_workers=wave_size,
                local_takeover_on_quota=True,
                cancel_check=cancel_check,
                on_status=lambda m: progress_callback(done_so_far, total_all, m) if progress_callback else None,
                quota_error_cls=QuotaExhaustedError,
            )
            if hyb.get("quota_error") is not None:
                q_err = hyb["quota_error"]
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": f"Tạm dừng Hybrid do chạm Quota ({done_so_far}/{total_all} câu)",
                    "quota_paused": True,
                    "quota_reset_seconds": q_err.reset_seconds,
                    "quota_is_daily": q_err.is_daily,
                    "quota_message": str(q_err),
                    "completed_cues": done_so_far,
                    "total_cues": total_all,
                    "failed_batches": failed_batches,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }
            if hyb.get("fatal_error") is not None:
                raise hyb["fatal_error"]
            if cancel_check and cancel_check():
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": "Đã tạm dừng theo yêu cầu",
                    "cancelled": True,
                    "failed_batches": failed_batches,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }
            reconcile_translations()
            esc = int(hyb.get("escalated", 0))
            tk = " · Local cứu hộ Quota" if hyb.get("local_takeover") else ""
            engine_label = (
                f"Hybrid Song Song 50/50 (TM {tm_hit_count} · Local {local_hit_count} [{local_model_used}] · "
                f"{'DeepSeek' if use_deepseek else 'Gemini'} {gemini_hit_count} · Đẩy API: {esc}{tk})"
            )
            return {
                "cues": cues,
                "glossary": glossary,
                "auto_learned_count": local_hit_count + gemini_hit_count,
                "han_viet_fixes_count": 0,
                "failed_batches": failed_batches,
                "engine": engine_label,
                "quota_paused": False,
                "style_profile": style_profile,
                "auto_context_bible": auto_bible,
            }

        wave_start = 0
        while wave_start < len(all_batches):
            if cancel_check and cancel_check():
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": "Đã tạm dừng theo yêu cầu",
                    "cancelled": True,
                    "failed_batches": failed_batches,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }

            wave_indices = list(range(wave_start, min(len(all_batches), wave_start + wave_size)))
            wave_start += len(wave_indices)

            if progress_callback:
                if len(wave_indices) > 1:
                    first_b, last_b = wave_indices[0] + 1, wave_indices[-1] + 1
                    progress_callback(
                        done_so_far,
                        total_all,
                        f"{active_cloud_icon} · Đang dịch song song {len(wave_indices)} lô ({first_b}–{last_b}/{total_batches}) · Model: {active_cloud_model}...",
                    )
                else:
                    b0 = wave_indices[0]
                    progress_callback(
                        done_so_far,
                        total_all,
                        f"{active_cloud_icon} · Đang dịch Lô {b0 + 1}/{total_batches} ({len(all_batches[b0])} câu) · Model: {active_cloud_model}...",
                    )

            wave_outcomes: Dict[int, Tuple[Optional[Dict[int, str]], Optional[Exception]]] = {}
            if len(wave_indices) == 1:
                b0 = wave_indices[0]
                try:
                    wave_outcomes[b0] = (_exec_single_batch(all_batches[b0], 0), None)
                except Exception as exc:
                    wave_outcomes[b0] = (None, exc)
            else:
                with _TPE(max_workers=len(wave_indices)) as wave_pool:
                    futs = {
                        wave_pool.submit(_exec_single_batch, all_batches[bi], slot): bi
                        for slot, bi in enumerate(wave_indices)
                    }
                    for fut, bi in futs.items():
                        try:
                            wave_outcomes[bi] = (fut.result(), None)
                        except Exception as exc:
                            wave_outcomes[bi] = (None, exc)

            # Commit results sequentially in exact batch order
            quota_hit: Optional[Tuple[int, QuotaExhaustedError]] = None
            for b_idx in wave_indices:
                batch = all_batches[b_idx]
                parsed_map, batch_err = wave_outcomes[b_idx]
                if batch_err is not None:
                    if isinstance(batch_err, QuotaExhaustedError):
                        if quota_hit is None:
                            quota_hit = (b_idx, batch_err)
                        continue
                    failed_batches += 1
                    consecutive_errors += 1
                    if checkpoint_callback:
                        checkpoint_callback(cues)
                    if "HTTP 401" in str(batch_err) or "HTTP 402" in str(batch_err) or consecutive_errors >= 3:
                        raise batch_err
                    if progress_callback:
                        progress_callback(
                            done_so_far,
                            total_all,
                            f"⚠️ Lô {b_idx + 1}/{total_batches} lỗi tạm thời, bỏ qua để tiếp tục...",
                        )
                    continue

                assert parsed_map is not None
                saved_in_batch: List[Dict[str, Any]] = []
                clean_for_tm: List[Dict[str, Any]] = []
                for c in batch:
                    idx = int(c["index"])
                    if idx in parsed_map:
                        val = parsed_map[idx]
                        had_cjk = _has_cjk(val)
                        if had_cjk:
                            val = _scrub_leftover_cjk(val)
                        val = _clean_translated_subtitle_text(val)
                        c["translated_text"] = val
                        mark_ai(c, cloud_hints_seen)
                        saved_in_batch.append(c)
                        if film_names.conflicts(rules, c['source_text'], val):
                            c['name_review'] = True
                        else:
                            c.pop('name_review', None)
                        if not c.get('name_review') and not had_cjk and val and not _has_cjk(val):
                            clean_for_tm.append(c)
                if saved_in_batch:
                    translated_here.extend(saved_in_batch)
                    gemini_hit_count += len(saved_in_batch)
                if clean_for_tm:
                    learn_resolved(clean_for_tm)
                    clean_for_tm = [c for c in clean_for_tm if not film_names.review_cue(c, rules)]
                    if not scoped and not classic_cloud:
                        knowledge_tm.save_batch(
                            clean_for_tm,
                            style_profile=style_profile,
                            source_engine=f"deepseek:{self.last_used_model}" if use_deepseek else f"gemini:{self.last_used_model}",
                            quality_score=0.95,
                        )
                consecutive_errors = 0
                done_so_far = min(total_all, done_so_far + len(batch))
                if progress_callback:
                    progress_callback(
                        done_so_far,
                        total_all,
                        f"✅ Đã dịch xong Lô {b_idx + 1}/{total_batches} ({done_so_far}/{total_all} câu)",
                    )
                if checkpoint_callback:
                    checkpoint_callback(cues)

            if quota_hit is not None:
                q_bidx, q_err = quota_hit
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": f"Tạm dừng tại Lô {q_bidx + 1}/{total_batches} do chạm giới hạn Quota",
                    "quota_paused": True,
                    "quota_reset_seconds": q_err.reset_seconds,
                    "quota_is_daily": q_err.is_daily,
                    "quota_message": str(q_err),
                    "completed_cues": done_so_far,
                    "total_cues": total_all,
                    "failed_batches": failed_batches,
                    "style_profile": style_profile,
                    "auto_context_bible": auto_bible,
                }

        reconcile_translations()

        if norm_mode == "hybrid_deepseek":
            engine_label = f"Hybrid DeepSeek (TM {tm_hit_count} · Local {local_hit_count} · DeepSeek {gemini_hit_count})"
        elif norm_mode == "deepseek":
            engine_label = (
                f"DeepSeek ({self.last_used_model}) · TM {tm_hit_count} · API {gemini_hit_count}"
                if tm_hit_count > 0
                else f"DeepSeek ({self.last_used_model}) — Master Transcript Prompt"
            )
        elif norm_mode == "hybrid":
            engine_label = f"Hybrid (TM {tm_hit_count} · Local {local_hit_count} · Gemini {gemini_hit_count})"
        elif tm_hit_count > 0:
            engine_label = f"Gemini ({self.last_used_model}) · TM {tm_hit_count} · API {gemini_hit_count}"
        else:
            engine_label = f"Gemini ({self.last_used_model}) — Master Transcript Prompt"
        return {
            "cues": cues,
            "glossary": glossary,
            "auto_learned_count": local_hit_count + gemini_hit_count,
            "han_viet_fixes_count": 0,
            "failed_batches": failed_batches,
            "engine": engine_label,
            "quota_paused": False,
            "style_profile": style_profile,
            "auto_context_bible": auto_bible,
        }

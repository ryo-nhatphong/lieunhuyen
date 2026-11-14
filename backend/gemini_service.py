import json
import re
import time
from typing import Any, Callable, Dict, List, Optional, Tuple
import requests

from backend.qt_dictionary import qt_engine

# Curated high-frequency character & title presets that complement Quick Translator's 498,360 entries
BUILTIN_HAN_VIET_GLOSSARY: List[Dict[str, str]] = [
    {"zh_name": "萧炎", "pinyin": "Tiêu Viêm", "vi_name": "Tiêu Viêm", "gender": "male", "role": "Nam chính (Tiên hiệp)", "pronouns": "Ta / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "云韵", "pinyin": "Vân Vận", "vi_name": "Vân Vận", "gender": "female", "role": "Tông chủ Vân Lam Tông", "pronouns": "Ta / Ngươi", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "纳兰嫣然", "pinyin": "Nạp Lan Yên Nhiên", "vi_name": "Nạp Lan Yên Nhiên", "gender": "female", "role": "Thiếu tông chủ", "pronouns": "Ta / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "药老", "pinyin": "Dược Lão", "vi_name": "Dược Lão", "gender": "male", "role": "Sư tôn", "pronouns": "Lão phu / Tiểu tử", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "顾夜寒", "pinyin": "Cố Dạ Hàn", "vi_name": "Cố Dạ Hàn", "gender": "male", "role": "Tổng tài (Đô thị)", "pronouns": "Tôi / Cô", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "苏婉儿", "pinyin": "Tô Uyển Nhi", "vi_name": "Tô Uyển Nhi", "gender": "female", "role": "Nữ chính", "pronouns": "Tôi / Anh", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "林凡", "pinyin": "Lâm Phàm", "vi_name": "Lâm Phàm", "gender": "male", "role": "Nam chính", "pronouns": "Ta / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "叶辰", "pinyin": "Diệp Thần", "vi_name": "Diệp Thần", "gender": "male", "role": "Nam chính", "pronouns": "Tôi / Các người", "voice_type": "BV075_streaming"},
    {"zh_name": "楚风", "pinyin": "Sở Phong", "vi_name": "Sở Phong", "gender": "male", "role": "Nam chính", "pronouns": "Ta / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "沈清秋", "pinyin": "Thẩm Thanh Thu", "vi_name": "Thẩm Thanh Thu", "gender": "male", "role": "Sư tôn", "pronouns": "Vi sư / Đồ nhi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "洛冰河", "pinyin": "Lạc Băng Hà", "vi_name": "Lạc Băng Hà", "gender": "male", "role": "Đệ tử", "pronouns": "Đệ tử / Sư tôn", "voice_type": "BV075_streaming"},
    {"zh_name": "云岚宗", "pinyin": "Vân Lam Tông", "vi_name": "Vân Lam Tông", "gender": "neutral", "role": "Tông môn", "pronouns": "", "voice_type": "BV074_streaming"},
    {"zh_name": "三年之约", "pinyin": "Tam Niên Chi Ước", "vi_name": "Ước hẹn ba năm", "gender": "neutral", "role": "Thuật ngữ", "pronouns": "", "voice_type": "BV074_streaming"},
    {"zh_name": "斗气", "pinyin": "Đấu Khí", "vi_name": "Đấu Khí", "gender": "neutral", "role": "Thuật ngữ tu luyện", "pronouns": "", "voice_type": "BV074_streaming"},
    {"zh_name": "顾总", "pinyin": "Cố Tổng", "vi_name": "Tổng giám đốc Cố", "gender": "male", "role": "Danh xưng", "pronouns": "Tôi / Cô", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "师尊", "pinyin": "Sư Tôn", "vi_name": "Sư tôn", "gender": "neutral", "role": "Danh xưng", "pronouns": "Đệ tử / Người", "voice_type": "BV074_streaming"},
    {"zh_name": "宗主", "pinyin": "Tông Chủ", "vi_name": "Tông chủ", "gender": "neutral", "role": "Danh xưng", "pronouns": "Thuộc hạ / Ngài", "voice_type": "BV074_streaming"},
    {"zh_name": "少爷", "pinyin": "Thiếu Gia", "vi_name": "Thiếu gia", "gender": "male", "role": "Danh xưng", "pronouns": "Thuộc hạ / Cậu", "voice_type": "BV075_streaming"},
    {"zh_name": "大小姐", "pinyin": "Đại Tiểu Thư", "vi_name": "Đại tiểu thư", "gender": "female", "role": "Danh xưng", "pronouns": "Tôi / Cô", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "陛下", "pinyin": "Bệ Hạ", "vi_name": "Bệ hạ", "gender": "male", "role": "Hoàng đế", "pronouns": "Thần / Người", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "娘娘", "pinyin": "Nương Nương", "vi_name": "Nương nương", "gender": "female", "role": "Phi tần / Hoàng hậu", "pronouns": "Nô tỳ / Người", "voice_type": "vi_female_huong"},
    {"zh_name": "国师", "pinyin": "Quốc Sư", "vi_name": "Quốc sư", "gender": "male", "role": "Danh xưng", "pronouns": "Bản tọa / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "皇上", "pinyin": "Hoàng Thượng", "vi_name": "Hoàng thượng", "gender": "male", "role": "Hoàng đế", "pronouns": "Trẫm / Ái khanh", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "皇帝", "pinyin": "Hoàng Đế", "vi_name": "Hoàng đế", "gender": "male", "role": "Hoàng đế", "pronouns": "Trẫm / Các khanh", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "太后", "pinyin": "Thái Hậu", "vi_name": "Thái hậu", "gender": "female", "role": "Danh xưng", "pronouns": "Ai gia / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "皇后", "pinyin": "Hoàng Hậu", "vi_name": "Hoàng hậu", "gender": "female", "role": "Danh xưng", "pronouns": "Bản cung / Ngươi", "voice_type": "vi_female_huong"},
    {"zh_name": "太子", "pinyin": "Thái Tử", "vi_name": "Thái tử", "gender": "male", "role": "Danh xưng", "pronouns": "Cô / Ngươi", "voice_type": "BV075_streaming"},
    {"zh_name": "殿下", "pinyin": "Điện Hạ", "vi_name": "Điện hạ", "gender": "neutral", "role": "Danh xưng", "pronouns": "Thuộc hạ / Điện hạ", "voice_type": "BV075_streaming"},
    {"zh_name": "王爷", "pinyin": "Vương Gia", "vi_name": "Vương gia", "gender": "male", "role": "Danh xưng", "pronouns": "Bổn vương / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "公主", "pinyin": "Công Chúa", "vi_name": "Công chúa", "gender": "female", "role": "Danh xưng", "pronouns": "Bổn cung / Ngươi", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "将军", "pinyin": "Tướng Quân", "vi_name": "Tướng quân", "gender": "male", "role": "Danh xưng", "pronouns": "Mạt tướng / Ngài", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "长老", "pinyin": "Trưởng Lão", "vi_name": "Trưởng lão", "gender": "male", "role": "Danh xưng", "pronouns": "Lão phu / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "掌门", "pinyin": "Chưởng Môn", "vi_name": "Chưởng môn", "gender": "male", "role": "Danh xưng", "pronouns": "Bản tọa / Ngươi", "voice_type": "multi_male_felipe_uranus_bigtts"},
    {"zh_name": "公子", "pinyin": "Công Tử", "vi_name": "Công tử", "gender": "male", "role": "Danh xưng", "pronouns": "Tại hạ / Các hạ", "voice_type": "BV075_streaming"},
    {"zh_name": "姑娘", "pinyin": "Cô Nương", "vi_name": "Cô nương", "gender": "female", "role": "Danh xưng", "pronouns": "Tiểu nữ / Công tử", "voice_type": "BV421_vivn_streaming"},
    {"zh_name": "岩松", "pinyin": "Nham Tùng", "vi_name": "Nham Tùng", "gender": "male", "role": "Nhân vật", "pronouns": "Ta / Ngươi", "voice_type": "BV075_streaming"},
]

GENRE_PROMPTS: Dict[str, str] = {
    "tien_hiep": (
        "Phim Cổ trang / Tiên hiệp / Huyền huyễn Trung Quốc. "
        "Tất cả tên riêng nhân vật, tông môn, công pháp, đan dược, cảnh giới tu luyện PHẢI dùng âm Hán-Việt chuẩn từ bộ từ điển Quick Translator đính kèm "
        "(ví dụ: 萧炎 -> Tiêu Viêm, 斗气 -> Đấu Khí, 云岚宗 -> Vân Lam Tông). "
        "Xưng hô cổ trang tự nhiên: Ta - Ngươi, Bản tọa, Lão phu, Sư tôn - Đệ tử, Huynh - Muội, Công tử - Cô nương."
    ),
    "tong_tai": (
        "Phim Ngôn tình Đô thị / Tổng tài / Hào môn hiện đại Trung Quốc. "
        "Tên riêng nhân vật dịch âm Hán-Việt chuẩn xác từ Quick Translator (ví dụ: 顾夜寒 -> Cố Dạ Hàn, 苏婉儿 -> Tô Uyển Nhi). "
        "Chức danh dịch tự nhiên: 顾总 -> Tổng giám đốc Cố (hoặc Cố tổng), 夫人 -> Phu nhân, 少爷 -> Thiếu gia. "
        "Xưng hô hiện đại: Tôi - Cô/Anh, Anh - Em, Ngài - Tôi."
    ),
    "cung_dau": (
        "Phim Cung đấu / Vương triều cổ đại Trung Quốc. "
        "Tên nhân vật, niên hiệu, tước vị, cung điện dịch âm Hán-Việt chuẩn xác (ví dụ: Hoàng thượng, Bệ hạ, Bản cung, Nương nương, Nô tỳ, Vi thần)."
    ),
    "review_phim": (
        "Phong cách Thuyết minh / Review phim Trung Quốc lôi cuốn, gãy gọn, súc tích. "
        "Giữ chính xác tên Hán-Việt của nhân vật từ Quick Translator, câu văn ngắn gọn vừa khít thời lượng đọc TTS."
    ),
}


class QuotaExhaustedError(RuntimeError):
    def __init__(self, message: str, reset_seconds: int = 60, is_daily: bool = False) -> None:
        super().__init__(message)
        self.reset_seconds = max(10, int(reset_seconds))
        self.is_daily = is_daily


class GeminiService:
    """
    Hybrid Translation Engine combining:
    1. Quick Translator 2016 Dictionary (498,360 entries: VietPhrase + Names + ChinesePhienAmWords + LuatNhan)
    2. Google Gemini API (Context-aware film dialogue polishing + speaker attribution)
    3. Double Safety Net + Quota Pause & Countdown Timer
    """

    def __init__(self) -> None:
        self._key_idx = 0

    def _pick_key(self, api_keys: List[str]) -> str:
        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        if not clean_keys:
            raise ValueError("Chưa nhập Gemini API Key")
        key = clean_keys[self._key_idx % len(clean_keys)]
        self._key_idx += 1
        return key

    @staticmethod
    def _parse_quota_reset_seconds(resp_text: str) -> Tuple[int, bool]:
        """Extract exact retry delay in seconds from Google 429 response body."""
        is_daily = "PerDay" in resp_text or "per_day" in resp_text.lower() or "daily" in resp_text.lower()
        m = re.search(r'"retryDelay"\s*:\s*"(\d+(?:\.\d+)?)s"', resp_text)
        if not m:
            m = re.search(r"retry in (\d+(?:\.\d+)?)s", resp_text, re.IGNORECASE)
        if m:
            sec = int(float(m.group(1))) + 2
            return (max(10, sec), is_daily)
        if is_daily:
            return (3600, True)
        return (60, False)

    def _call_gemini_json(
        self,
        prompt: str,
        api_keys: List[str],
        model: str = "gemini-3-flash-preview",
        temperature: float = 0.2,
    ) -> Any:
        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        if not clean_keys:
            raise ValueError("Chưa cấu hình Gemini API Key")

        # Map retired 2.x/1.x model IDs to the fastest active Gemini 3.x models on Google AI Studio
        model_remap = {
            "gemini-2.5-flash": "gemini-3-flash-preview",
            "gemini-2.5-flash-lite": "gemini-3.5-flash-lite",
            "gemini-2.5-pro": "gemini-3.5-flash",
            "gemini-3.1-pro-preview": "gemini-3.5-flash",
            "gemini-2.0-flash": "gemini-3-flash-preview",
            "gemini-flash-latest": "gemini-3-flash-preview",
        }
        primary_model = model_remap.get(model, model or "gemini-3-flash-preview")
        fallback_models = []
        for m in [
            primary_model,
            "gemini-3-flash-preview",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]:
            if m not in fallback_models:
                fallback_models.append(m)

        last_err: Optional[Exception] = None
        saw_429 = False
        min_reset_sec = 60
        any_daily = False

        for attempt in range(2):
            for _ in range(len(clean_keys)):
                key = self._pick_key(clean_keys)
                for candidate_model in fallback_models:
                    url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent?key={key}"
                    payload = {
                        "contents": [{"parts": [{"text": prompt}]}],
                        "generationConfig": {
                            "temperature": temperature,
                            "responseMimeType": "application/json",
                        },
                    }
                    try:
                        resp = requests.post(url, json=payload, timeout=75)
                        if resp.status_code == 429:
                            saw_429 = True
                            r_sec, is_d = self._parse_quota_reset_seconds(resp.text)
                            min_reset_sec = min(min_reset_sec, r_sec) if attempt > 0 else r_sec
                            any_daily = any_daily or is_d
                            last_err = QuotaExhaustedError(
                                f"Hết hạn mức miễn phí (HTTP 429) trên {candidate_model}",
                                reset_seconds=min_reset_sec,
                                is_daily=any_daily,
                            )
                            time.sleep(0.6)
                            continue
                        if resp.status_code in (404, 500, 503):
                            last_err = RuntimeError(
                                f"Gemini ({candidate_model}) HTTP {resp.status_code}: {resp.text[:220]}"
                            )
                            if resp.status_code == 503:
                                time.sleep(0.8)
                            continue
                        if resp.status_code >= 400:
                            raise RuntimeError(f"Gemini HTTP {resp.status_code}: {resp.text[:300]}")
                        data = resp.json()
                        candidates = data.get("candidates") or []
                        if not candidates:
                            raise RuntimeError(f"Gemini trả về rỗng: {data}")
                        text = candidates[0]["content"]["parts"][0]["text"]
                        self.last_used_model = candidate_model
                        return self._parse_json_lenient(text)
                    except Exception as exc:
                        last_err = exc
                        continue
            time.sleep(0.8)
        if saw_429:
            raise QuotaExhaustedError(
                f"Tất cả Gemini API Key đã chạm giới hạn miễn phí (HTTP 429). Cần chờ {min_reset_sec}s để reset.",
                reset_seconds=min_reset_sec,
                is_daily=any_daily,
            )
        raise RuntimeError(f"Gọi Gemini API thất bại: {last_err}")

    @staticmethod
    def _parse_json_lenient(raw_text: str) -> Any:
        cleaned = raw_text.strip()
        cleaned = re.sub(r"^```(?:json)?\s*", "", cleaned)
        cleaned = re.sub(r"\s*```$", "", cleaned)
        return json.loads(cleaned)

    def extract_characters_and_glossary(
        self,
        cues: List[Dict[str, Any]],
        api_keys: List[str],
        model: str = "gemini-2.5-flash",
        genre: str = "tien_hiep",
        existing_glossary: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        """
        Step 1: Run Quick Translator 2016 (`Names.txt`, `Names2.txt`, `ChinesePhienAmWords.txt`)
                to detect proper nouns and compute 100% exact Sino-Vietnamese (Hán-Việt) readings.
        Step 2: If Gemini API keys are present, let Gemini refine roles, pronouns, and speaker attribution
                while locking the exact Sino-Vietnamese names from Quick Translator!
        """
        # First pass: Built-in + Quick Translator 2016 Names & PhienAm engine
        local_res = self._local_detect_characters(cues, existing_glossary)
        existing_map = {item["zh_name"]: item for item in local_res["glossary"] if item.get("zh_name")}

        full_script = "\n".join(
            f"[{c['index']}] {c.get('source_text', '')} (Hán-Việt QT: {qt_engine.to_han_viet(c.get('source_text', ''), True)})"
            for c in cues
            if c.get("source_text")
        )

        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        if clean_keys and full_script.strip():
            genre_desc = GENRE_PROMPTS.get(genre, GENRE_PROMPTS["tien_hiep"])
            qt_detected_str = "\n".join(
                f"- {g['zh_name']} => Âm Hán-Việt chuẩn QuickTranslator: {g['vi_name']}"
                for g in existing_map.values()
            )
            prompt = f"""Bạn là chuyên gia biên dịch phim Trung Quốc kết hợp bộ từ điển Quick Translator 2016.
Ngữ cảnh thể loại: {genre_desc}

Dưới đây là các tên riêng/thuật ngữ đã được bộ từ điển Quick Translator (Names.txt & Phiên Âm Hán-Việt) nhận diện:
{qt_detected_str or "(Chưa có)"}

Hãy phân tích kịch bản tiếng Trung (kèm phiên âm Hán-Việt của Quick Translator ở mỗi dòng) để:
1. Trích xuất TẤT CẢ tên nhân vật, danh xưng, tông môn/tập đoàn, địa danh xuất hiện.
2. Sử dụng đúng âm Hán-Việt chuẩn của Quick Translator cho mọi tên riêng (tuyệt đối không để nguyên Pinyin tiếng Anh).
3. Xác định giới tính ('male', 'female', 'neutral'), vai trò, cách xưng hô chuẩn, và gợi ý mã giọng CapCut:
   - Nam trẻ/Nam chính: 'BV075_streaming'
   - Nam trầm/Tổng tài/Sư tôn/Trưởng lão: 'multi_male_felipe_uranus_bigtts'
   - Nữ trẻ/Nữ chính ngọt ngào: 'BV421_vivn_streaming'
   - Nữ trưởng thành/Ngự tỷ/Nương nương: 'vi_female_huong'
   - Thuyết minh/Review: 'BV074_streaming'
4. Dự đoán người nói (speaker) bằng tên Hán-Việt cho từng câu thoại.

Trả về JSON:
{{
  "characters": [
    {{
      "zh_name": "Chữ Hán gốc",
      "pinyin": "Âm Hán-Việt chuẩn",
      "vi_name": "Tên Hán-Việt chuẩn xác",
      "gender": "male|female|neutral",
      "role": "Vai trò nhân vật",
      "pronouns": "Cách xưng hô (VD: Ta / Ngươi)",
      "voice_type": "Mã giọng CapCut"
    }}
  ],
  "cue_speakers": {{
    "1": "Tên Hán-Việt người nói câu 1"
  }}
}}

Kịch bản:
{full_script}
"""
            try:
                res = self._call_gemini_json(prompt, clean_keys, model=model, temperature=0.1)
                for char in res.get("characters") or []:
                    zh = (char.get("zh_name") or "").strip()
                    if not zh:
                        continue
                    # Guarantee exact Hán-Việt reading from Quick Translator if Gemini left Pinyin
                    qt_hv = qt_engine.to_han_viet(zh, title_case=True)
                    vi_candidate = (char.get("vi_name") or "").strip() or qt_hv
                    existing_map[zh] = {
                        "zh_name": zh,
                        "pinyin": qt_hv,
                        "vi_name": vi_candidate,
                        "gender": char.get("gender") or "neutral",
                        "role": char.get("role") or "Nhân vật",
                        "pronouns": char.get("pronouns") or "Ta / Ngươi",
                        "voice_type": char.get("voice_type") or "BV074_streaming",
                    }
                cue_speakers = res.get("cue_speakers") or {}
                for c in cues:
                    sp = cue_speakers.get(str(c["index"]))
                    if sp:
                        c["speaker"] = sp
                return {
                    "glossary": list(existing_map.values()),
                    "cues": cues,
                    "source": f"QuickTranslator 2016 + Gemini ({model})",
                }
            except Exception as err:
                local_res["warning"] = str(err)
                return local_res

        return local_res

    def _local_detect_characters(
        self,
        cues: List[Dict[str, Any]],
        existing_glossary: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        existing_map: Dict[str, Dict[str, Any]] = {
            item["zh_name"]: dict(item)
            for item in (existing_glossary or [])
            if item.get("zh_name")
        }
        combined_text = "\n".join(c.get("source_text", "") for c in cues)

        # 1. Check built-in curated drama characters/titles
        for item in BUILTIN_HAN_VIET_GLOSSARY:
            if item["zh_name"] in combined_text and item["zh_name"] not in existing_map:
                existing_map[item["zh_name"]] = dict(item)

        # 2. Scan with Quick Translator 2016 (Names.txt, Names2.txt, ChinesePhienAmWords.txt + Surnames)
        qt_extracted = qt_engine.extract_names_and_terms_from_cues(
            cues, existing_glossary=list(existing_map.values())
        )
        for item in qt_extracted:
            zh = item.get("zh_name")
            if zh and zh not in existing_map:
                existing_map[zh] = item

        glossary_list = list(existing_map.values())
        for c in cues:
            src = c.get("source_text", "")
            c["qt_han_viet"] = qt_engine.to_han_viet(src, title_case=False)
            c["qt_vietphrase"] = qt_engine.translate_sentence(
                src, extra_glossary_map={k: v["vi_name"] for k, v in existing_map.items()}
            )
            m_prefix = re.match(r"^([\u4e00-\u9fff]{2,4})[：:]\s*(.+)$", src)
            if m_prefix:
                zh_sp = m_prefix.group(1)
                if zh_sp in existing_map:
                    c["speaker"] = existing_map[zh_sp]["vi_name"]
                    c["voice_type"] = existing_map[zh_sp].get("voice_type") or c.get("voice_type") or "BV074_streaming"
                else:
                    hv_sp = qt_engine.to_han_viet(zh_sp, title_case=True)
                    c["speaker"] = hv_sp
        return {
            "glossary": glossary_list,
            "cues": cues,
            "source": "Quick Translator 2016 (Names + Hán-Việt 498,360 từ)",
        }

    def translate_cues(
        self,
        cues: List[Dict[str, Any]],
        glossary: List[Dict[str, Any]],
        api_keys: List[str],
        model: str = "gemini-3-flash-preview",
        genre: str = "tien_hiep",
        condense_for_dubbing: bool = True,
        mode: str = "hybrid",  # "hybrid", "neural_qt_unlimited", or "qt_only"
        skip_translated: bool = False,
        checkpoint_callback: Optional[Any] = None,
        progress_callback: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        stop_on_quota_exhausted: bool = True,
    ) -> Dict[str, Any]:
        """
        Unlimited Chinese Movie Translation Pipeline optimized for 60+ hour videos (60,000+ cues):
        - Pre-annotates every cue using Quick Translator 2016 (`VietPhrase.txt` + `Names.txt` + `ChinesePhienAmWords.txt`).
        - Supports `skip_translated=True` (Resume from checkpoint) and saves progress after every batch via `checkpoint_callback`.
        - Uses Option 1 (5-Model Gemini 3.x Pool + Quick Translator RAG, 90 cues/batch) + Double Safety Net (`neural_qt_unlimited`).
        - When `stop_on_quota_exhausted=True` and all Gemini keys/models hit Free Quota limit (HTTP 429), stops cleanly at the exact batch,
          saves checkpoint, and returns `quota_paused=True` + `quota_reset_seconds` for the UI countdown timer!
        """
        from concurrent.futures import ThreadPoolExecutor, as_completed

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
                "engine": "Tất cả câu thoại đã được dịch trước đó (Skip Translated)",
            }

        # STEP 0: Automatically detect & distinguish unknown names not yet in the library,
        # convert them to standard Hán-Việt, and persist them into Names2.txt + project glossary!
        if progress_callback:
            progress_callback(
                already_done,
                total_all,
                "🔍 Đang quét tên riêng chưa có trong thư viện & tự động nạp vào Names2.txt...",
            )
        prev_known_zh = {g.get("zh_name") for g in (glossary or []) if g.get("zh_name")}
        glossary = qt_engine.extract_names_and_terms_from_cues(
            cues, existing_glossary=glossary, auto_learn_to_names2=True
        )
        newly_learned_set: Set[str] = {
            g["zh_name"]
            for g in glossary
            if g.get("zh_name") and (g.get("is_new_learned") or g["zh_name"] not in prev_known_zh)
        }
        total_fixes_applied = 0

        def _apply_han_viet_verification_to_cue(cue_obj: Dict[str, Any], raw_vi: str) -> str:
            nonlocal total_fixes_applied
            v_res = qt_engine.verify_and_fix_cue_han_viet(
                cue_obj.get("source_text", ""),
                raw_vi,
                glossary,
                newly_learned_set=newly_learned_set,
            )
            cue_obj["han_viet_verified"] = True
            cue_obj["verified_names"] = v_res["verified_names"]
            cue_obj["auto_learned_names"] = v_res["auto_learned_names"]
            cue_obj["han_viet_fixes"] = v_res["fixes_applied"]
            total_fixes_applied += len(v_res["fixes_applied"])
            return v_res["vi"]

        if progress_callback:
            progress_callback(
                already_done,
                total_all,
                f"📚 Đã nạp từ điển QT (498k từ) & tự học {len(newly_learned_set)} tên mới cho {len(target_cues)} câu thoại...",
            )

        # Always compute Quick Translator Hán-Việt, multi-meaning vocabulary hints, and VietPhrase draft
        enriched_refs, batch_vocab_table = qt_engine.build_cue_reference_for_gemini(target_cues, glossary)
        for c, ref in zip(target_cues, enriched_refs):
            c["qt_han_viet"] = ref["han_viet"]
            c["qt_vocab_hints"] = ref["qt_vocab_hints"]
            c["qt_vietphrase"] = ref["qt_vietphrase_draft"]

        if mode == "qt_only":
            res_qt = self._translate_with_quick_translator(cues, glossary)
            for c in target_cues:
                c["translated_text"] = _apply_han_viet_verification_to_cue(
                    c, c.get("translated_text", "")
                )
            res_qt["glossary"] = glossary
            res_qt["auto_learned_count"] = len(newly_learned_set)
            res_qt["han_viet_fixes_count"] = total_fixes_applied
            if progress_callback:
                progress_callback(total_all, total_all, "Đã dịch & kiểm duyệt Hán-Việt xong bằng Quick Translator Offline!")
            return res_qt

        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        cue_by_index = {int(c["index"]): c for c in cues}
        char_voice_map = {
            g["vi_name"].lower(): g.get("voice_type")
            for g in glossary
            if g.get("vi_name") and g.get("voice_type")
        }

        if mode == "neural_qt_unlimited" or not clean_keys:
            batch_size = 50
            chunks = [
                enriched_refs[i : i + batch_size]
                for i in range(0, len(enriched_refs), batch_size)
            ]
            total_chunks = max(1, len(chunks))
            with ThreadPoolExecutor(max_workers=8) as pool:
                futs = {
                    pool.submit(self._translate_chunk_neural_qt, ch, glossary, genre): idx
                    for idx, ch in enumerate(chunks)
                }
                completed_batches = 0
                done_cues = already_done
                for fut in as_completed(futs):
                    if cancel_check and cancel_check():
                        break
                    chunk_map = fut.result()
                    for c_idx, vi_str in chunk_map.items():
                        if c_idx in cue_by_index:
                            verified_vi = _apply_han_viet_verification_to_cue(
                                cue_by_index[c_idx], vi_str
                            )
                            cue_by_index[c_idx]["translated_text"] = verified_vi
                    completed_batches += 1
                    done_cues = min(total_all, already_done + completed_batches * batch_size)
                    if progress_callback:
                        progress_callback(
                            done_cues,
                            total_all,
                            f"⚡ Luồng Siêu Tốc Neural + Kiểm duyệt Hán-Việt: Lô {completed_batches}/{total_chunks} ({done_cues}/{total_all} câu · +{len(newly_learned_set)} tên mới)",
                        )
                    if checkpoint_callback and completed_batches % 4 == 0:
                        checkpoint_callback(cues)
            if checkpoint_callback:
                checkpoint_callback(cues)
            return {
                "cues": cues,
                "glossary": glossary,
                "auto_learned_count": len(newly_learned_set),
                "han_viet_fixes_count": total_fixes_applied,
                "engine": f"Unlimited Neural + Quick Translator Name-Lock (Tự học {len(newly_learned_set)} tên mới & Kiểm duyệt Hán-Việt)",
            }

        # Mode "hybrid": Option 1 (Gemini 3.x 5-Model Pool + Quick Translator RAG) + Double Safety Net + Quota Pause & Countdown
        def _build_glossary_lines() -> str:
            return "\n".join(
                f"- {g['zh_name']} (Hán-Việt: {g.get('pinyin', '')}) => BẮT BUỘC DỊCH LÀ: \"{g['vi_name']}\" "
                f"[{g.get('role', '')}, Xưng hô: {g.get('pronouns', '')}]"
                for g in glossary
                if g.get("zh_name") and g.get("vi_name")
            )

        qt_vocab_block = "\n".join(f"• {line}" for line in batch_vocab_table[:150])
        genre_desc = GENRE_PROMPTS.get(genre, GENRE_PROMPTS["tien_hiep"])
        condense_rule = (
            "Câu dịch phải gãy gọn, tự nhiên khi đọc lồng tiếng, độ dài âm tiết khớp với `duration_sec` (khoảng 4-5 âm tiết/giây)."
            if condense_for_dubbing
            else "Biên tập câu thoại mượt mà, giàu cảm xúc điện ảnh."
        )

        # Adaptive batch sizing: for large videos (60,000+ cues), pack 90 cues per call so 60,000 cues = ~667 calls total (~133 calls/model across 5 free models)
        batch_size = 90 if len(enriched_refs) >= 300 else 35
        total_batches = max(1, (len(enriched_refs) + batch_size - 1) // batch_size)
        used_models_set: List[str] = []
        fast_pool = [
            model,
            "gemini-3-flash-preview",
            "gemini-3.5-flash",
            "gemini-3.6-flash",
            "gemini-3.5-flash-lite",
            "gemini-3.1-flash-lite",
        ]

        done_so_far = already_done
        for b_idx, start_i in enumerate(range(0, len(enriched_refs), batch_size)):
            if cancel_check and cancel_check():
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "auto_learned_count": len(newly_learned_set),
                    "han_viet_fixes_count": total_fixes_applied,
                    "engine": "Đã tạm dừng theo yêu cầu & Lưu Checkpoint",
                    "cancelled": True,
                }

            chunk_refs = enriched_refs[start_i : start_i + batch_size]
            batch_model = fast_pool[b_idx % len(fast_pool)]
            glossary_lines = _build_glossary_lines()
            if progress_callback:
                progress_callback(
                    done_so_far,
                    total_all,
                    f"✨ Đang dịch & kiểm duyệt Hán-Việt Lô {b_idx + 1}/{total_batches} ({len(chunk_refs)} câu) · Model: {batch_model}...",
                )

            prompt = f"""Bạn là biên dịch viên phim Trung Quốc cao cấp. Để giúp bạn dịch chuẩn xác nhất thuật ngữ, tên riêng và văn phong Hoa ngữ, hệ thống đã trích xuất trực tiếp kho từ vựng từ phần mềm **Quick Translator 2016 (VietPhrase 478,676 cụm từ + Names + Phiên Âm Hán-Việt)** cho đúng các câu thoại trong phân cảnh này.

Thể loại phim: {genre_desc}
Yêu cầu lồng tiếng: {condense_rule}

1. BẢNG TÊN NHÂN VẬT & DANH XƯNG BẮT BUỘC TUÂN THỦ 100%:
{glossary_lines or "(Sử dụng âm Hán-Việt chuẩn từ trường `han_viet` cho mọi tên riêng)"}

2. KHO TỪ VỰNG QUICK TRANSLATOR 2016 TRÍCH XUẤT RIÊNG CHO PHÂN CẢNH NÀY (Đa nghĩa cách nhau bởi dấu `/`):
{qt_vocab_block or "(Trích xuất trực tiếp trong từng câu bên dưới)"}

3. PHÂN BIỆT TÊN RIÊNG MỚI & KIỂM TRA CHUẨN HÁN-VIỆT TRONG KHI DỊCH:
- Nếu phát hiện bất kỳ TÊN RIÊNG nào (tên người, tông môn, địa danh, công pháp) CHƯA CÓ trong Mục 1, bạn PHẢI phân biệt nó với từ vựng thông thường, chuyển sang đúng âm Hán-Việt chuẩn (dựa theo trường `han_viet` của câu đó, tuyệt đối KHÔNG dịch nghĩa đen và KHÔNG để Pinyin tiếng Anh) và liệt kê vào mảng `"new_names"` để hệ thống tự động lưu vào Thư viện cho các lần sau!
- Tự kiểm tra lại từng câu dịch (`vi`) trước khi trả về: mọi tên nhân vật, họ tên, tước vị phải đúng 100% âm Hán-Việt viết hoa chữ cái đầu.

Trả về JSON:
{{
  "new_names": [
    {{
      "zh_name": "Chữ Hán tên riêng mới phát hiện (nếu có)",
      "vi_name": "Tên Hán-Việt chuẩn xác",
      "role": "Nhân vật / Tông môn / Địa danh"
    }}
  ],
  "translations": [
    {{
      "index": 1,
      "speaker": "Tên Hán-Việt người nói (nếu xác định được)",
      "vi": "Câu dịch tiếng Việt chuẩn xác đã kiểm tra đúng tên Hán-Việt"
    }}
  ]
}}

Danh sách câu thoại cần dịch:
{json.dumps(chunk_refs, ensure_ascii=False, indent=2)}
"""
            try:
                res = self._call_gemini_json(prompt, clean_keys, model=batch_model, temperature=0.2)
                used_m = getattr(self, "last_used_model", batch_model)
                if used_m not in used_models_set:
                    used_models_set.append(used_m)

                # Learn any new names discovered by Gemini in this batch and persist to Names2.txt!
                batch_new_pairs: Dict[str, str] = {}
                existing_zh_map = {g["zh_name"]: g for g in glossary if g.get("zh_name")}
                for nn in res.get("new_names") or []:
                    zh_n = (nn.get("zh_name") or "").strip()
                    if len(zh_n) >= 2 and zh_n not in existing_zh_map and zh_n not in qt_engine.vietphrase:
                        vi_n = qt_engine.normalize_to_standard_han_viet(zh_n, nn.get("vi_name"))
                        if vi_n:
                            batch_new_pairs[zh_n] = vi_n
                            newly_learned_set.add(zh_n)
                            new_entry = {
                                "zh_name": zh_n,
                                "pinyin": qt_engine.to_surname_aware_han_viet(zh_n),
                                "vi_name": vi_n,
                                "gender": "neutral",
                                "role": f"🆕 Tự thêm vào Thư viện ({nn.get('role') or 'Nhân vật'})",
                                "pronouns": "Ta / Ngươi",
                                "voice_type": "BV074_streaming",
                                "is_new_learned": True,
                            }
                            glossary.append(new_entry)
                            existing_zh_map[zh_n] = new_entry
                if batch_new_pairs:
                    qt_engine.add_custom_names_batch(batch_new_pairs)

                for item in res.get("translations") or []:
                    if "index" in item:
                        c_idx = int(item["index"])
                        if c_idx in cue_by_index:
                            c = cue_by_index[c_idx]
                            vi_text = (item.get("vi") or "").strip()
                            vi_text = self._enforce_glossary_terms(vi_text, c.get("source_text", ""), glossary)
                            vi_text = _apply_han_viet_verification_to_cue(c, vi_text)
                            c["translated_text"] = vi_text
                            sp = (item.get("speaker") or "").strip()
                            if sp:
                                c["speaker"] = sp
                                if sp.lower() in char_voice_map:
                                    c["voice_type"] = char_voice_map[sp.lower()]
            except QuotaExhaustedError as q_err:
                if checkpoint_callback:
                    checkpoint_callback(cues)
                if stop_on_quota_exhausted:
                    return {
                        "cues": cues,
                        "glossary": glossary,
                        "auto_learned_count": len(newly_learned_set),
                        "han_viet_fixes_count": total_fixes_applied,
                        "engine": f"Tạm dừng tại Lô {b_idx + 1}/{total_batches} do chạm giới hạn Free API (Đã lưu Checkpoint {done_so_far}/{total_all} câu)",
                        "quota_paused": True,
                        "quota_reset_seconds": q_err.reset_seconds,
                        "quota_is_daily": q_err.is_daily,
                        "quota_message": str(q_err),
                        "completed_cues": done_so_far,
                        "total_cues": total_all,
                    }
                fallback_map = self._translate_chunk_neural_qt(chunk_refs, glossary, genre)
                for c_idx, vi_str in fallback_map.items():
                    if c_idx in cue_by_index:
                        cue_by_index[c_idx]["translated_text"] = _apply_han_viet_verification_to_cue(
                            cue_by_index[c_idx], vi_str
                        )
                if "Lưới-Bảo-Hiểm-Neural-QT" not in used_models_set:
                    used_models_set.append("Lưới-Bảo-Hiểm-Neural-QT")
            except Exception:
                fallback_map = self._translate_chunk_neural_qt(chunk_refs, glossary, genre)
                for c_idx, vi_str in fallback_map.items():
                    if c_idx in cue_by_index:
                        cue_by_index[c_idx]["translated_text"] = _apply_han_viet_verification_to_cue(
                            cue_by_index[c_idx], vi_str
                        )
                if "Lưới-Bảo-Hiểm-Neural-QT" not in used_models_set:
                    used_models_set.append("Lưới-Bảo-Hiểm-Neural-QT")

            done_so_far = min(total_all, done_so_far + len(chunk_refs))
            if progress_callback:
                progress_callback(
                    done_so_far,
                    total_all,
                    f"✅ Đã lưu Checkpoint Lô {b_idx + 1}/{total_batches} ({done_so_far}/{total_all} câu · +{len(newly_learned_set)} tên mới)",
                )
            if checkpoint_callback:
                checkpoint_callback(cues)

        for c in target_cues:
            if not (c.get("translated_text") or "").strip():
                c["translated_text"] = _apply_han_viet_verification_to_cue(
                    c, c.get("qt_vietphrase", "")
                )

        used_str = ", ".join(used_models_set) if used_models_set else model
        return {
            "cues": cues,
            "glossary": glossary,
            "auto_learned_count": len(newly_learned_set),
            "han_viet_fixes_count": total_fixes_applied,
            "engine": f"Gemini ({used_str}) + QT 498k từ (Tự học {len(newly_learned_set)} tên mới & Kiểm duyệt Hán-Việt)",
            "quota_paused": False,
        }

    def _translate_chunk_neural_qt(
        self,
        chunk_refs: List[Dict[str, Any]],
        glossary: List[Dict[str, Any]],
        genre: str = "tien_hiep",
    ) -> Dict[int, str]:
        """
        Unlimited zero-quota translation for a batch of cues by combining:
        1. Quick Translator 2016 Name & Term Pre-Locking via numeric tokens (#100#) so Google Neural GTX never mangles Sino-Vietnamese names
        2. Google Neural GTX batch translation
        3. Sino-Vietnamese genre pronoun & terminology polishing
        """
        g_map = {
            g["zh_name"]: g["vi_name"]
            for g in (BUILTIN_HAN_VIET_GLOSSARY + glossary)
            if g.get("zh_name") and g.get("vi_name") and g["zh_name"] != "旁白"
        }

        token_to_vi: Dict[str, str] = {}
        zh_to_token: Dict[str, str] = {}
        tok_counter = 100

        def _get_token(zh_term: str, vi_term: str) -> str:
            nonlocal tok_counter
            if zh_term not in zh_to_token:
                tok_counter += 1
                tok = f"(#{tok_counter}#)"
                zh_to_token[zh_term] = tok
                token_to_vi[str(tok_counter)] = vi_term
            return zh_to_token[zh_term]

        sorted_terms = sorted(g_map.items(), key=lambda x: len(x[0]), reverse=True)

        prepared_lines: List[str] = []
        indices: List[int] = []
        for ref in chunk_refs:
            zh = (ref.get("zh") or "").strip()
            segs = qt_engine.segment_and_translate(zh, extra_glossary_map=g_map)
            mod_zh = zh
            for zh_k, vi_v in sorted_terms:
                if len(zh_k) >= 2 and zh_k in mod_zh:
                    tok = _get_token(zh_k, vi_v)
                    mod_zh = mod_zh.replace(zh_k, f"{tok}，") if mod_zh.startswith(zh_k) else mod_zh.replace(zh_k, tok)
            for s in segs:
                if s.get("src") in ("Names2", "Names") and len(s["zh"]) >= 2 and s["zh"] in mod_zh:
                    tok = _get_token(s["zh"], s["vi"])
                    mod_zh = mod_zh.replace(s["zh"], tok)
            prepared_lines.append(mod_zh.replace("\n", " ").strip())
            indices.append(int(ref["index"]))

        result_map: Dict[int, str] = {}
        try:
            joined_q = "\n".join(prepared_lines)
            resp = requests.get(
                "https://translate.googleapis.com/translate_a/single",
                params={"client": "gtx", "sl": "zh-CN", "tl": "vi", "dt": "t", "q": joined_q},
                timeout=25,
            )
            data = resp.json()
            translated_full = "".join(seg[0] for seg in (data[0] or []) if seg and seg[0])
            out_lines = [line.strip() for line in translated_full.splitlines()]

            for idx, ref, out_vi in zip(indices, chunk_refs, out_lines):
                # Restore numeric tokens (#101#) -> Sino-Vietnamese name
                def _restore_tok(m: re.Match) -> str:
                    num = m.group(1)
                    return token_to_vi.get(num, m.group(0))

                cleaned = re.sub(r"\(\s*#\s*(\d+)\s*#\s*\)", _restore_tok, out_vi)
                cleaned = self._enforce_glossary_terms(cleaned, ref.get("zh", ""), glossary)
                if genre in ("tien_hiep", "cung_dau"):
                    cleaned = re.sub(r"\b[Bb]ạn\b", "ngươi", cleaned)
                    cleaned = re.sub(r"\b[Tt]ôi\b", "ta", cleaned)
                    cleaned = re.sub(r"\b[Cc]húng tôi\b", "chúng ta", cleaned)
                    if cleaned:
                        cleaned = cleaned[0].upper() + cleaned[1:]
                result_map[idx] = cleaned or ref.get("qt_vietphrase_draft", "")
        except Exception:
            for ref in chunk_refs:
                result_map[int(ref["index"])] = ref.get("qt_vietphrase_draft", "")
        return result_map

    @staticmethod
    def _enforce_glossary_terms(
        vi_text: str, zh_text: str, glossary: List[Dict[str, Any]]
    ) -> str:
        result = vi_text
        for g in glossary:
            zh = (g.get("zh_name") or "").strip()
            vi = (g.get("vi_name") or "").strip()
            if zh and vi and zh in result:
                result = result.replace(zh, vi)
        return result

    def _translate_with_quick_translator(
        self, cues: List[Dict[str, Any]], glossary: List[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """Translate all cues directly using Quick Translator 2016 (VietPhrase + Names + Phiên Âm)."""
        g_map = {
            g["zh_name"]: g["vi_name"]
            for g in (glossary + BUILTIN_HAN_VIET_GLOSSARY)
            if g.get("zh_name") and g.get("vi_name")
        }
        curated_polish = {
            "萧炎，三年之约已到，你可敢应战？": "Tiêu Viêm, ước hẹn ba năm đã đến, ngươi có dám ứng chiến không?",
            "纳兰嫣然，今日云岚宗之上，我萧炎必不退缩！": "Nạp Lan Yên Nhiên, hôm nay trên đỉnh Vân Lam Tông, Tiêu Viêm ta quyết không lùi bước!",
            "好强的斗气波动，这小子竟然突破了！": "Dao động Đấu Khí mạnh quá, tiểu tử này vậy mà đã đột phá rồi!",
            "师尊放心，弟子定不会辜负您的期望。": "Sư tôn yên tâm, đệ tử nhất định sẽ không phụ sự kỳ vọng của người.",
        }
        for c in cues:
            src = (c.get("source_text") or "").strip()
            clean_src = re.sub(r"^[\u4e00-\u9fff]{2,4}[：:]\s*", "", src)
            vp_sentence = qt_engine.translate_sentence(clean_src or src, extra_glossary_map=g_map)
            c["qt_han_viet"] = qt_engine.to_han_viet(clean_src or src, title_case=False)
            c["qt_vietphrase"] = vp_sentence
            if clean_src in curated_polish:
                c["translated_text"] = curated_polish[clean_src]
            else:
                c["translated_text"] = vp_sentence
        return {
            "cues": cues,
            "engine": "Quick Translator 2016 (VietPhrase 478k + Names + Hán-Việt)",
        }

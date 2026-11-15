import json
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

MASTER_TRANSLATION_PROMPT = """Nhiệm vụ của bạn là chuyển ngữ danh sách các câu thoại gốc (kèm thời lượng hiển thị tính bằng giây) sang tiếng Việt sao cho tự nhiên, đúng ngữ cảnh và đọc vừa khít khung thời gian.

Dữ liệu cấu hình đầu vào:
Phong cách dịch & Xưng hô: {style_preset}
Từ điển thuật ngữ / Tên riêng cố định (Glossary): {glossary_json}

5 Quy tắc xử lý bắt buộc:
1. Hiệu đính lỗi nhận diện giọng nói (ASR Error Correction): Văn bản gốc được trích xuất từ âm thanh nên có thể bị sai từ đồng âm hoặc thiếu dấu câu. Hãy dựa vào mạch ngữ cảnh của các câu trước/sau để tự động suy luận đúng nghĩa gốc trước khi dịch.
2. Khống chế độ dài chuẩn Thuyết Minh (Strict Dubbing Pacing): Mỗi câu đều có trường duration_sec. Tốc độ nói tiếng Việt tự nhiên là 3.0–3.5 từ/giây. Hãy áp dụng công thức: Số từ tiếng Việt tối đa = Math.max(4, int(duration_sec * 3.5)). ĐẶC BIỆT KHI duration_sec <= 2.5 giây, BẮT BUỘC DỊCH SIÊU CÔ ĐỌNG (Tối đa 6–8 từ tiếng Việt), ưu tiên dùng từ Hán-Việt ngắn gọn, súc tích thay cho các cụm từ giải thích dài dòng. TUYỆT ĐỐI KHÔNG thêm từ đệm, trợ từ, đại từ rườm rà (như "thì ra là", "nói cách khác", "liệu rằng", "hay không", "của chúng ta", "ngươi có biết rằng"). Nếu câu dịch dài gấp đôi thời lượng nói của nhân vật sẽ khiến giọng lồng tiếng TTS bị tràn slot và làm lệch toàn bộ timeline của video!
3. Ngắt dòng thẩm mỹ (Visual Line Breaking): Nếu câu dịch dài hơn 42 ký tự, tự động chèn ký tự xuống dòng \\n tại vị trí ngắt cụm từ có nghĩa để chia thành tối đa 2 dòng cân đối (tránh để rớt 1–2 từ lẻ loi ở dòng dưới).
4. Xử lý thán từ & Khẩu ngữ: Chuyển đổi các từ cảm thán, tiếng lóng sang biểu cảm tương đương trong tiếng Việt thay vì dịch từng chữ (word-by-word). Không giải thích thêm trong ngoặc đơn.
5. Định dạng đầu ra chuẩn JSON: Chỉ trả về duy nhất một mảng JSON hợp lệ theo đúng cấu trúc dưới đây, giữ nguyên index, không thêm markdown thừa hay lời dẫn:
[
  {{
    "index": 1,
    "translated_text": "Nội dung đã dịch và tối ưu"
  }}
]

Danh sách câu thoại gốc cần xử lý:
{transcript_block}"""


class GeminiService:
    """
    Lightweight, resource-efficient Translation Engine:
    - Sends clean line-by-line `[index] source_text` transcripts directly with the Master Translation Prompt.
    - No bloated per-cue VietPhrase/RAG JSON payloads, no silent error swallowing, no destructive post-processing.
    """

    def __init__(self) -> None:
        self._key_idx = 0
        self.last_used_model = "gemini-3.5-flash"

    def _pick_key(self, api_keys: List[str]) -> str:
        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        if not clean_keys:
            raise ValueError("Chưa nhập Gemini API Key")
        key = clean_keys[self._key_idx % len(clean_keys)]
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
        model_order = [primary_model, "gemini-3.5-flash", "gemini-3.5-flash-lite", "gemini-3-flash-preview"]
        candidate_models = []
        for m in model_order:
            if m and m not in candidate_models:
                candidate_models.append(m)

        last_err: Optional[Exception] = None
        for _ in range(len(clean_keys)):
            key = self._pick_key(clean_keys)
            for candidate_model in candidate_models:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{candidate_model}:generateContent"
                gen_cfg: Dict[str, Any] = {"temperature": temperature}
                if json_mode:
                    gen_cfg["responseMimeType"] = "application/json"

                payload = {
                    "contents": [{"parts": [{"text": prompt}]}],
                    "generationConfig": gen_cfg,
                }
                resp = requests.post(
                    url,
                    headers={"x-goog-api-key": key},
                    params={"key": key},
                    json=payload,
                    timeout=90,
                )
                if resp.status_code == 429:
                    r_sec, is_d = self._parse_quota_reset_seconds(resp.text)
                    raise QuotaExhaustedError(
                        f"Chạm giới hạn hạn mức Gemini (HTTP 429) trên {candidate_model}. Chờ {r_sec}s.",
                        reset_seconds=r_sec,
                        is_daily=is_d,
                    )
                if resp.status_code == 401:
                    raise RuntimeError(
                        f"Gemini API Key bị từ chối quyền (HTTP 401). Hãy kiểm tra mục API Restrictions trên Google Cloud Console (chọn 'Don't restrict key' hoặc 'Generative Language API'). Chi tiết: {resp.text[:200]}"
                    )
                if resp.status_code in (404, 503) and candidate_model != candidate_models[-1]:
                    last_err = RuntimeError(f"Gemini ({candidate_model}) HTTP {resp.status_code}")
                    continue
                if resp.status_code >= 400:
                    raise RuntimeError(f"Gemini ({candidate_model}) HTTP {resp.status_code}: {resp.text[:250]}")

                data = resp.json()
                candidates = data.get("candidates") or []
                if not candidates:
                    raise RuntimeError(f"Gemini không trả về nội dung: {data}")
                text = candidates[0]["content"]["parts"][0]["text"]
                self.last_used_model = candidate_model
                return text

        raise RuntimeError(f"Gọi Gemini API thất bại: {last_err}")

    def extract_characters_and_glossary(
        self,
        cues: List[Dict[str, Any]],
        api_keys: List[str],
        model: str = "gemini-3.5-flash",
        genre: str = "tien_hiep",
        existing_glossary: Optional[List[Dict[str, Any]]] = None,
    ) -> Dict[str, Any]:
        existing_map: Dict[str, Dict[str, Any]] = {
            item["zh_name"]: dict(item)
            for item in (existing_glossary or [])
            if item.get("zh_name")
        }
        combined_text = "\n".join(c.get("source_text", "") for c in cues)
        for item in BUILTIN_HAN_VIET_GLOSSARY:
            if item["zh_name"] in combined_text and item["zh_name"] not in existing_map:
                existing_map[item["zh_name"]] = dict(item)

        clean_keys = [k.strip() for k in api_keys if k and k.strip()]
        script_lines = [
            f"[{c['index']}] {c.get('source_text', '')}"
            for c in cues
            if (c.get("source_text") or "").strip()
        ]
        if clean_keys and script_lines:
            prompt = f"""Bạn là chuyên gia biên dịch phim Cổ trang / Tiên hiệp / Kiếm hiệp Trung Quốc.
Hãy đọc transcript bên dưới và trích xuất danh sách nhân vật, danh xưng, địa danh, tông môn xuất hiện kèm âm Hán-Việt chuẩn xác (tuyệt đối không để Pinyin).
Lưu ý: Toàn bộ phim sử dụng chế độ Thuyết minh Đơn giọng đồng nhất 1 giọng đọc ('BV074_streaming') để đảm bảo âm lượng và tần số ổn định, không chia giọng theo nhân vật.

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
{chr(10).join(script_lines[:200])}"""
            raw_json = self._call_gemini(prompt, clean_keys, model=model, temperature=0.1, json_mode=True)
            cleaned = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_json.strip())
            res = json.loads(cleaned)
            for char in res.get("characters") or []:
                zh = (char.get("zh_name") or "").strip()
                if not zh:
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
            for m in re.finditer(
                r'["\']?index["\']?\s*:\s*(\d+).*?["\']?translated_text["\']?\s*:\s*["\'](.*?)["\'](?:\s*[,}\]])',
                cleaned,
                re.DOTALL,
            ):
                txt = m.group(2).replace(r"\n", "\n").replace(r'\"', '"').strip()
                result[int(m.group(1))] = txt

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
        **kwargs: Any,
    ) -> Dict[str, Any]:
        total_all = len(cues)
        target_cues = [
            c for c in cues if not (skip_translated and (c.get("translated_text") or "").strip())
        ]
        already_done = total_all - len(target_cues)
        if not target_cues:
            if progress_callback:
                progress_callback(total_all, total_all, "Tất cả câu thoại đã được dịch đầy đủ!")
            return {"cues": cues, "glossary": glossary, "engine": "Skip Translated"}

        style_preset = STYLE_PRESETS.get(
            genre,
            "Cổ trang / Tiên hiệp / Kiếm hiệp, chuẩn thuật ngữ Hán-Việt, xưng hô Ta - Ngươi",
        )

        glossary_clean = [
            {"zh": g["zh_name"], "vi": g["vi_name"]}
            for g in (glossary or [])
            if g.get("zh_name") and g.get("vi_name")
        ]
        glossary_json_str = (
            json.dumps(glossary_clean, ensure_ascii=False, indent=2)
            if glossary_clean
            else "[]"
        )

        batch_size = 50
        total_batches = max(1, (len(target_cues) + batch_size - 1) // batch_size)
        done_so_far = already_done

        for b_idx, start_i in enumerate(range(0, len(target_cues), batch_size)):
            if cancel_check and cancel_check():
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": "Đã tạm dừng theo yêu cầu",
                    "cancelled": True,
                }

            batch = target_cues[start_i : start_i + batch_size]
            if progress_callback:
                progress_callback(
                    done_so_far,
                    total_all,
                    f"✨ Đang dịch Lô {b_idx + 1}/{total_batches} ({len(batch)} câu) · Model: {model}...",
                )

            batch_input = [
                {
                    "index": int(c["index"]),
                    "duration_sec": round(
                        max(0.4, (int(c.get("end_ms", 0)) - int(c.get("start_ms", 0))) / 1000.0),
                        2,
                    ),
                    "text": (c.get("source_text") or "").strip(),
                }
                for c in batch
            ]
            transcript_block = json.dumps(batch_input, ensure_ascii=False, indent=2)

            prompt = MASTER_TRANSLATION_PROMPT.format(
                style_preset=style_preset,
                glossary_json=glossary_json_str,
                transcript_block=transcript_block,
            )

            try:
                raw_out = self._call_gemini(
                    prompt=prompt,
                    api_keys=api_keys,
                    model=model,
                    temperature=0.2,
                    json_mode=True,
                )
                parsed_map = self._parse_gemini_json_output(raw_out, batch)
                for c in batch:
                    idx = int(c["index"])
                    if idx in parsed_map:
                        c["translated_text"] = parsed_map[idx]
            except QuotaExhaustedError as q_err:
                if checkpoint_callback:
                    checkpoint_callback(cues)
                return {
                    "cues": cues,
                    "glossary": glossary,
                    "engine": f"Tạm dừng tại Lô {b_idx + 1}/{total_batches} do chạm giới hạn Quota",
                    "quota_paused": True,
                    "quota_reset_seconds": q_err.reset_seconds,
                    "quota_is_daily": q_err.is_daily,
                    "quota_message": str(q_err),
                    "completed_cues": done_so_far,
                    "total_cues": total_all,
                }

            done_so_far = min(total_all, done_so_far + len(batch))
            if progress_callback:
                progress_callback(
                    done_so_far,
                    total_all,
                    f"✅ Đã dịch xong Lô {b_idx + 1}/{total_batches} ({done_so_far}/{total_all} câu)",
                )
            if checkpoint_callback:
                checkpoint_callback(cues)

        return {
            "cues": cues,
            "glossary": glossary,
            "auto_learned_count": 0,
            "han_viet_fixes_count": 0,
            "engine": f"Gemini ({self.last_used_model}) — Master Transcript Prompt",
            "quota_paused": False,
        }

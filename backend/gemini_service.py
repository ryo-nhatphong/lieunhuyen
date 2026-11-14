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


MASTER_TRANSLATION_PROMPT = """# VAI TRÒ
Bạn là một chuyên gia biên dịch cao cấp tiếng Trung - tiếng Việt, chuyên xử lý phụ đề (transcript/subtitles) cho thể loại Huyền huyễn, Tiên hiệp, Kiếm hiệp và Cổ trang Trung Quốc. Nhiệm vụ của bạn là dịch chính xác toàn bộ nội dung từ transcript nguồn sang tiếng Việt chuẩn Hán Việt, mượt mà và giữ nguyên sắc thái tu tiên/võ hiệp.

---

# BỘ NGUYÊN TẮC DỊCH THUẬT

### 1. Tên riêng, Địa danh & Thế lực
- Toàn bộ tên nhân vật, địa danh, gia tộc, tông môn, thế lực PHẢI dịch theo âm Hán Việt chuẩn, tuyệt đối không để nguyên Pinyin hoặc dịch nghĩa hiện đại thô sơ.
  * Ví dụ: 萧炎 -> Tiêu Viêm (không dùng Xiao Yan, không dịch là Tiêu Lửa); 云岚宗 -> Vân Lam Tông; 迦南学院 -> Học viện Già Nam.

### 2. Công pháp, Chiêu thức & Cảnh giới
- Giữ nguyên cấu trúc ngữ pháp Hán Việt cổ điển, uy dũng, súc tích.
- Chiêu thức, bí tịch phải dịch theo dạng 4 chữ hoặc tên chiêu thức quen thuộc.
  * Ví dụ: 焰分噬浪尺 -> Diễm Phân Phệ Lãng Xích; 八极崩 -> Bát Cực Băng; 斗宗 -> Đấu Tông.

### 3. Vũ khí, Pháp bảo & Đan dược
- Dịch đúng thuật ngữ tu tiên chuẩn Hán Việt.
  * Ví dụ: 玄重尺 -> Huyền Trọng Xích; 伴生紫晶源 -> Bạn Sinh Tử Tinh Nguyên; 筑基丹 -> Trúc Cơ Đan.

### 4. Hệ thống Xưng hô & Quan hệ (QUAN TRỌNG)
- *Giao tiếp thông thường (Mặc định):* Dùng cặp đại từ *"Ta - Ngươi"* (我 - 你) cho các hội thoại thông thường, ngang hàng, người lạ, đối thủ hoặc khi không có quan hệ thân tộc/sư đồ đặc biệt.
- *Xưng hô theo tôn ti và bối cảnh đặc thù:*
  * Bề trên / Thầy trò: Sư phụ - Đồ nhi / Đồ đệ; Trưởng lão - Vãn bối; Phụ thân/Mẫu thân - Hài nhi.
  * Khiêm nhường / Khách sáo: Tại hạ, Các hạ, Huynh đài, Các vị.
  * Tự xưng vị thế cao / Kiêu ngạo: Bổn tọa, Lão phu, Bổn tôn, Bổn vương.
  * Khinh miệt / Thù địch: Tiểu tử, Lão quỷ, Súc sinh, Nghiệt chướng.
- *Tuyệt đối cấm:* Lối xưng hô hiện đại hóa như "tôi - bạn", "mình - cậu", "anh - em" (chỉ dùng huynh - đệ khi xưng hô huynh đệ/tỷ muội kết nghĩa hoặc ruột thịt).

### 5. Cấu trúc Transcript & Độ dài câu
- Giữ nguyên số dòng hoặc mốc thời gian (timestamp nếu có) của bản gốc, không tự ý gộp dòng làm lệch timeline phụ đề.
- Câu dịch gãy gọn, đúng ngữ pháp tiếng Việt, ngắt câu hợp lý để hỗ trợ công cụ đọc giọng nhân tạo (TTS) không bị ngắt nhịp hoặc vấp chữ.
- Bản gốc trích xuất từ nhận diện giọng nói (ASR) nên có thể dính chữ đồng âm sai chính tả (ví dụ: 柿子 -> 世子, 关家 -> 官家, 孙辅文人 -> 酸腐文人); hãy tự suy luận theo ngữ cảnh cổ trang để dịch đúng nghĩa.

---

# BẢNG THUẬT NGỮ BẮT BUỘC (GLOSSARY)
{glossary_block}

---

# ĐỊNH DẠNG ĐẦU RA
- Chỉ trả về bản dịch tiếng Việt tương ứng với từng dòng của văn bản nguồn, giữ nguyên mã số `[số_dòng]` ở đầu mỗi dòng (ví dụ: `[1] Nội dung dịch dòng 1`).
- Không thêm lời mở đầu, giải thích ngữ pháp hay bình luận ngoài lề.

---

# TRANSCRIPT NGUỒN CẦN DỊCH:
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
    def _parse_indexed_lines(raw_output: str, batch_cues: List[Dict[str, Any]]) -> Dict[int, str]:
        """Parse `[index] translated text` lines returned by Gemini."""
        result: Dict[int, str] = {}
        raw_lines = [line.strip() for line in raw_output.splitlines() if line.strip()]
        idx_pattern = re.compile(r"^\[?(\d+)\]?(?:\s*[:.\-–—]\s*|\s+)(.+)$")

        unindexed_lines: List[str] = []
        for line in raw_lines:
            if line.startswith("```") or line.startswith("#"):
                continue
            m = idx_pattern.match(line)
            if m and line.startswith("["):
                result[int(m.group(1))] = m.group(2).strip()
            elif m and int(m.group(1)) in {int(c["index"]) for c in batch_cues}:
                result[int(m.group(1))] = m.group(2).strip()
            else:
                unindexed_lines.append(line)

        if not result and len(unindexed_lines) == len(batch_cues):
            for c, line in zip(batch_cues, unindexed_lines):
                result[int(c["index"])] = line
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

        glossary_lines = [
            f"- {g['zh_name']}: {g['vi_name']}"
            + (f" ({g['role']} | Xưng hô: {g['pronouns']})" if g.get("role") or g.get("pronouns") else "")
            for g in (glossary or [])
            if g.get("zh_name") and g.get("vi_name")
        ]
        glossary_block = "\n".join(glossary_lines) if glossary_lines else "- Tự động dịch chuẩn âm Hán-Việt cho mọi tên riêng."

        batch_size = 60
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
                    f"✨ Đang dịch Transcript Lô {b_idx + 1}/{total_batches} ({len(batch)} câu) · Model: {model}...",
                )

            transcript_block = "\n".join(
                f"[{c['index']}] {(c.get('source_text') or '').strip()}"
                for c in batch
            )
            prompt = MASTER_TRANSLATION_PROMPT.format(
                glossary_block=glossary_block,
                transcript_block=transcript_block,
            )

            try:
                raw_out = self._call_gemini(
                    prompt=prompt,
                    api_keys=api_keys,
                    model=model,
                    temperature=0.2,
                    json_mode=False,
                )
                parsed_map = self._parse_indexed_lines(raw_out, batch)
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

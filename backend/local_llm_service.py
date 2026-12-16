"""
CineWeave Studio v1.3 - Local LLM Translation Service (Ollama)
Runs on local GPU (RTX 4070 Super, strictly < 10.5 GB VRAM per Rule 9).
Supports dynamic Few-Shot injection from KnowledgeTM and flags hard/CJK-leftover cues
for Gemini escalation in Hybrid 3-Tier Cascade mode.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional, Tuple


DEFAULT_OLLAMA_URL = os.environ.get("OLLAMA_HOST", "http://127.0.0.1:11434").rstrip("/")
PREFERRED_MODELS = [
    "qwen3.5:9b",         # Fast Chinese->Vietnamese parallel Hybrid (~6.6 GB VRAM, ~2.2s/10 cues)
    "qwen3:14b",          # Best Chinese->Vietnamese movie prose (~9.3 GB VRAM < 10.5 GB, think=false)
    "qwen2.5:14b",        # General Chinese->Vietnamese prose (~9.0 GB VRAM < 10.5 GB)
    "qwen2.5-coder:14b",  # Fallback 14B (~9.0 GB VRAM)
    "gemma3:12b",         # Natural Vietnamese prose (~8.1 GB VRAM)
    "qwen2.5:7b",         # General 7B (~4.7 GB VRAM)
    "qwen2.5-coder:7b",   # Fallback 7B (~4.7 GB VRAM)
    "deepseek-r1:14b",
]
_CJK_RE = re.compile(r"[\u4e00-\u9fff\u3400-\u4dbf]")


def contains_cjk(text: str) -> bool:
    return bool(text and _CJK_RE.search(text))


def _passes_quality_guard(
    src: str,
    vi: str,
    glossary_items: Optional[List[Dict[str, str]]] = None,
) -> bool:
    """
    Meaning & Quality Guard: ensure Local AI output preserves full meaning,
    contains no CJK leftovers/hallucinations, and respects locked glossary names.
    """
    from backend.knowledge_tm import is_clean_translation

    if not vi or contains_cjk(vi):
        return False
    if not is_clean_translation(src, vi, is_user_edit=False):
        return False
    if glossary_items:
        vi_low = vi.lower()
        for g in glossary_items:
            zh = (g.get("zh") or "").strip()
            vi_name = (g.get("vi") or "").strip()
            if zh and vi_name and zh in src:
                if vi_name.lower() not in vi_low:
                    return False
    return True


class LocalLLMService:
    def __init__(self, base_url: str = DEFAULT_OLLAMA_URL) -> None:
        self.base_url = base_url.rstrip("/")
        self._cached_model: Optional[str] = None

    def list_models(self, timeout: float = 3.0) -> List[Dict[str, Any]]:
        req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data.get("models", []) or []
        except Exception:
            return []

    def is_available(self) -> bool:
        return len(self.list_models()) > 0

    def select_best_model(self, force_refresh: bool = False) -> Optional[str]:
        if self._cached_model and not force_refresh:
            return self._cached_model
        models = self.list_models()
        names = [str(m.get("name", "")) for m in models if m.get("name")]
        if not names:
            return None
        for pref in PREFERRED_MODELS:
            if pref in names:
                self._cached_model = pref
                return pref
        # Fallback to first non-VL model under reasonable size, else first model
        for n in names:
            if "vl" not in n.lower():
                self._cached_model = n
                return n
        self._cached_model = names[0]
        return self._cached_model

    def get_status(self) -> Dict[str, Any]:
        models = self.list_models()
        selected = self.select_best_model(force_refresh=True)
        return {
            "available": len(models) > 0,
            "base_url": self.base_url,
            "selected_model": selected,
            "installed_models": [m.get("name") for m in models if m.get("name")],
        }

    def _build_prompt(
        self,
        batch: List[Dict[str, Any]],
        style_profile: str,
        condense_for_dubbing: bool,
        few_shot_examples: List[Tuple[str, str]],
        context_tail: List[str],
        lookahead_lines: Optional[List[str]] = None,
        batch_glossary: Optional[List[Dict[str, str]]] = None,
        auto_context_block: str = "",
        cue_context_fn=None,
        batch_hints=None,
    ) -> str:
        if auto_context_block and auto_context_block.strip():
            style_note = auto_context_block.strip()
        else:
            style_note = (
                "Phong cách HÀ NHÂN / Cổ trang: dùng xưng hô cổ phong (ta/ngươi, tại hạ/các hạ, đạo hữu, công tử, cô nương), Hán-Việt chuẩn."
                if style_profile == "ha_nhan"
                else "Phong cách HÀN BỐI THÁP / Huyền huyễn: giọng văn sắc bén, dứt khoát, thuật ngữ tu tiên/đô thị tự nhiên."
                if style_profile == "han_boi_thap"
                else "Tiếng Việt tự nhiên, mượt mà, tự phân biệt bối cảnh và đổi ngôi xưng hô linh hoạt theo quan hệ nhân vật."
            )
        dub_note = (
            "Đặt ĐẦY ĐỦ NGHĨA và giữ trọn chủ–vị–tân ngữ làm ưu tiên số 1; tuyệt đối không cắt xén cụt lủn làm mất ý. Diễn đạt gọn tự nhiên cho thuyết minh."
            if condense_for_dubbing
            else "Dịch đầy đủ ý nghĩa tự nhiên, giữ trọn sắc thái và chủ–vị–tân ngữ."
        )

        lines: List[str] = [
            "Bạn là chuyên gia dịch phụ đề phim Trung -> Việt.",
            style_note,
            dub_note,
            "QUY TẮC BẮT BUỘC:",
            "- Chỉ trả về JSON object dạng {\"items\": [{\"id\": <int>, \"vi\": \"<tiếng Việt>\"}]}.",
            "- KHÔNG để sót bất kỳ chữ Hán (CJK) nào trong \"vi\".",
            "- Giữ nguyên đúng số lượng và đúng \"id\" của từng câu đầu vào.",
            "- Mọi tên người/địa danh/thuật ngữ tiếng nước ngoài viết bằng chữ Hán phiên âm PHẢI chuyển sang Hán-Việt chuẩn (viết hoa chữ cái đầu mỗi tiếng).",
        ]

        if batch_glossary:
            lines.append("\nTỪ ĐIỂN TÊN RIÊNG / THUẬT NGỮ BẮT BUỘC TRONG LÔ NÀY:")
            for g in batch_glossary[:20]:
                extra = f" ({g['pronouns']})" if g.get("pronouns") else ""
                lines.append(f"- {g['zh']} => {g['vi']}{extra}")

        if few_shot_examples:
            lines.append("\nVÍ DỤ MẪU GẦN NGỮ CẢNH ĐÃ DUYỆT TỪ KHO TRI THỨC:")
            for src, tgt in few_shot_examples[:5]:
                lines.append(f"- \"{src}\" => \"{tgt}\"")

        if context_tail:
            lines.append("\nNGỮ CẢNH 4 CÂU VỪA DỊCH TRƯỚC ĐÓ (chỉ đọc để giữ mạch & xưng hô):")
            for c in context_tail[-4:]:
                lines.append(f"- {c}")

        payload_items = []
        for idx, cue in enumerate(batch):
            cid = int(cue.get("index", cue.get("id", idx)))
            item = {"id": cid, "zh": str(cue.get("source_text") or cue.get("text_zh") or "")}
            if cue_context_fn:
                item.update(cue_context_fn(cue))
                item["nguoi_noi"] = str(cue.get("speaker") or "")[:120]
            if batch_hints and cid in batch_hints:
                item["tm_hint"] = batch_hints[cid][1]
            payload_items.append(item)
        lines.append("\nDANH SÁCH CÂU CẦN DỊCH:")
        lines.append(json.dumps(payload_items, ensure_ascii=False))

        if lookahead_lines:
            lines.append("\n2 CÂU KẾ TIẾP (CHỈ ĐỌC ĐỂ HIỂU CÂU BỊ NGẮT LỬNG, KHÔNG DỊCH):")
            for la in lookahead_lines[:2]:
                lines.append(f"- {la}")

        return "\n".join(lines)

    def _call_ollama_json(
        self,
        model: str,
        prompt: str,
        timeout: float = 90.0,
    ) -> Dict[str, Any]:
        body: Dict[str, Any] = {
            "model": model,
            "messages": [
                {
                    "role": "system",
                    "content": "You are a precise Chinese-to-Vietnamese subtitle translator. Always output valid JSON only.",
                },
                {"role": "user", "content": prompt},
            ],
            "stream": False,
            "format": "json",
            "options": {
                "temperature": 0.2,
                "num_ctx": 4096,  # Strictly keeps KV cache small (< 10.5 GB VRAM on 14B)
            },
        }
        if model.lower().startswith("qwen3"):
            body["think"] = False
        req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=json.dumps(body).encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = json.loads(resp.read().decode("utf-8"))
        content = ((raw.get("message") or {}).get("content") or "").strip()
        if content.startswith("<think>"):
            content = re.sub(r"^<think>[\s\S]*?</think>\s*", "", content).strip()
        if not content:
            raise ValueError("Empty response from Ollama")
        return json.loads(content)

    def call_json_text(self, prompt: str, timeout: float = 60.0) -> str:
        """Utility for lightweight 1-shot structured JSON analysis (e.g. Auto Story Bible)."""
        chosen_model = self.select_best_model()
        if not chosen_model:
            return ""
        data = self._call_ollama_json(chosen_model, prompt, timeout=timeout)
        return json.dumps(data, ensure_ascii=False)

    def translate_batch(
        self,
        batch: List[Dict[str, Any]],
        style_profile: str = "",
        condense_for_dubbing: bool = True,
        few_shot_examples: Optional[List[Tuple[str, str]]] = None,
        context_tail: Optional[List[str]] = None,
        lookahead_lines: Optional[List[str]] = None,
        batch_glossary: Optional[List[Dict[str, str]]] = None,
        auto_context_block: str = "",
        model: Optional[str] = None,
        cue_context_fn=None,
        batch_hints=None,
    ) -> Tuple[Dict[int, str], List[Dict[str, Any]], str]:
        """
        Translate a batch of cues via local Ollama.
        Returns:
          - resolved: dict mapping cue['id'] -> clean Vietnamese text passing Meaning & Quality Guard
          - escalated: list of cue dicts that failed guard (CJK, truncated, hallucinated, glossary mismatch)
          - used_model: model name used
        """
        chosen_model = model or self.select_best_model()
        if not chosen_model:
            return {}, list(batch), ""

        prompt = self._build_prompt(
            batch=batch,
            style_profile=style_profile,
            condense_for_dubbing=condense_for_dubbing,
            few_shot_examples=few_shot_examples or [],
            context_tail=context_tail or [],
            lookahead_lines=lookahead_lines or [],
            batch_glossary=batch_glossary or [],
            auto_context_block=auto_context_block,
            cue_context_fn=cue_context_fn,
            batch_hints=batch_hints,
        )
        data = self._call_ollama_json(chosen_model, prompt)
        items = data.get("items")
        if not isinstance(items, list):
            # Support alternative {"translations": [...]} or direct id->text mapping
            if isinstance(data.get("translations"), list):
                items = data["translations"]
            else:
                items = []

        by_id: Dict[int, str] = {}
        for item in items:
            if not isinstance(item, dict):
                continue
            try:
                cid = int(item.get("id"))
            except (TypeError, ValueError):
                continue
            vi = str(item.get("vi") or item.get("text_vi") or item.get("text") or "").strip()
            if vi:
                by_id[cid] = vi

        resolved: Dict[int, str] = {}
        escalated: List[Dict[str, Any]] = []
        for idx, cue in enumerate(batch):
            cid = int(cue.get("index", cue.get("id", idx)))
            src = str(cue.get("source_text") or cue.get("text_zh") or "")
            vi = by_id.get(cid, "")
            if not _passes_quality_guard(src, vi, glossary_items=batch_glossary):
                escalated.append(cue)
            else:
                resolved[cid] = vi

        return resolved, escalated, chosen_model

    def translate_cues_local(
        self,
        cues: List[Dict[str, Any]],
        style_profile: str = "",
        condense_for_dubbing: bool = True,
        few_shot_examples: Optional[List[Tuple[str, str]]] = None,
        few_shot_fn: Optional[Callable[[List[Dict[str, Any]]], List[Tuple[str, str]]]] = None,
        glossary: Optional[List[Dict[str, str]]] = None,
        all_cues: Optional[List[Dict[str, Any]]] = None,
        auto_context_block: str = "",
        batch_size: int = 20,
        on_progress: Optional[Callable[[int, int, str], None]] = None,
        cancel_check: Optional[Callable[[], bool]] = None,
        on_batch_resolved: Optional[Callable[[Dict[int, str], List[Dict[str, Any]]], None]] = None,
        cue_context_fn=None,
        hint_fn=None,
    ) -> Tuple[Dict[int, str], List[Dict[str, Any]], str]:
        """
        Translate a list of cues in batches via local Ollama with contextual few-shot,
        2-way context bridge (lookback + lookahead), and per-batch glossary filtering.
        Returns (resolved_map, escalated_cues, model_name).
        """
        chosen_model = self.select_best_model()
        if not chosen_model:
            return {}, list(cues), ""

        resolved_all: Dict[int, str] = {}
        escalated_all: List[Dict[str, Any]] = []
        context_tail: List[str] = []
        last_voice_signature = None

        def voice_signature(cue):
            if cue_context_fn is None:
                return None
            return (str(cue.get("speaker") or ""), tuple(sorted(cue_context_fn(cue).items())))

        total = len(cues)

        full_cues = all_cues if all_cues is not None else cues
        pos_by_idx = {int(c.get("index", i)): i for i, c in enumerate(full_cues)}

        for start in range(0, total, batch_size):
            if cancel_check and cancel_check():
                break
            batch = cues[start : start + batch_size]
            batch_few_shot = (
                few_shot_fn(batch)
                if few_shot_fn is not None
                else (few_shot_examples or [])
            )

            # Filter glossary strictly to entities appearing in this batch
            batch_glossary: List[Dict[str, str]] = []
            if glossary:
                joined_zh = " ".join(str(c.get("source_text") or "") for c in batch)
                batch_glossary = [
                    g for g in glossary if g.get("zh") and g["zh"] in joined_zh
                ]

            # Build 2-line lookahead after the last cue of this batch
            lookahead_lines: List[str] = []
            if batch:
                last_pos = pos_by_idx.get(int(batch[-1].get("index", -1)), -1)
                if last_pos >= 0:
                    for nc in full_cues[last_pos + 1 : last_pos + 3]:
                        nsrc = (nc.get("source_text") or "").strip()
                        if nsrc:
                            lookahead_lines.append(nsrc)

            try:
                resolved, escalated, _ = self.translate_batch(
                    batch=batch,
                    style_profile=style_profile,
                    condense_for_dubbing=condense_for_dubbing,
                    few_shot_examples=batch_few_shot,
                    context_tail=(context_tail if all(voice_signature(c) == last_voice_signature for c in batch)
                                  else []),
                    lookahead_lines=lookahead_lines,
                    batch_glossary=batch_glossary,
                    auto_context_block=auto_context_block,
                    model=chosen_model,
                    **({"cue_context_fn": cue_context_fn, "batch_hints": hint_fn(batch)} if hint_fn else {}),
                )
                resolved_all.update(resolved)
                escalated_all.extend(escalated)
                if resolved and on_batch_resolved is not None:
                    on_batch_resolved(resolved, batch)
                for idx, cue in enumerate(batch):
                    cid = int(cue.get("index", cue.get("id", idx)))
                    if cid in resolved:
                        signature = voice_signature(cue)
                        if signature != last_voice_signature:
                            context_tail = []
                            last_voice_signature = signature
                        context_tail.append(resolved[cid])
                context_tail = context_tail[-4:]
            except Exception:
                escalated_all.extend(batch)

            if on_progress:
                done_count = min(start + len(batch), total)
                on_progress(
                    done_count,
                    total,
                    f"Local AI ({chosen_model}): {done_count}/{total} câu...",
                )

        return resolved_all, escalated_all, chosen_model


    def translate_chunk_json(
        self,
        chunk: List[Dict[str, Any]],
        all_cues: List[Dict[str, Any]],
        seed_examples: List[Tuple[str, str]],
        style_profile: str = "",
        glossary: Optional[List[Dict[str, str]]] = None,
        auto_context_block: str = "",
        model: Optional[str] = None,
        timeout: float = 90.0,
    ) -> Dict[int, str]:
        """Fast JSON-locked translation for one Easy chunk in Parallel Smart Hybrid 50/50 mode."""
        chosen_model = model or self.select_best_model()
        if not chosen_model or not chunk:
            return {}

        pos_by_idx = {int(c.get("index", i)): i for i, c in enumerate(all_cues)}
        first_pos = pos_by_idx.get(int(chunk[0].get("index", 0)), 0)
        last_pos = pos_by_idx.get(int(chunk[-1].get("index", 0)), first_pos)

        prev_lines: List[str] = []
        for pc in all_cues[max(0, first_pos - 3) : first_pos]:
            ps = (pc.get("source_text") or "").strip()
            pv = (pc.get("translated_text") or "").strip()
            if ps and pv:
                prev_lines.append(f"- {ps} => {pv}")
            elif ps:
                prev_lines.append(f"- {ps}")

        next_lines = [
            (nc.get("source_text") or "").strip()
            for nc in all_cues[last_pos + 1 : last_pos + 3]
            if (nc.get("source_text") or "").strip()
        ]

        _TM_HONORIFICS = (
            ("陛下", "Bệ hạ"), ("殿下", "Điện hạ"), ("前辈", "tiền bối"), ("晚辈", "vãn bối"),
            ("老祖", "Lão tổ"), ("本座", "bản tọa"), ("本尊", "bản tôn"), ("师尊", "Sư tôn"),
            ("师父", "sư phụ"), ("师兄", "sư huynh"), ("师姐", "sư tỷ"), ("师弟", "sư đệ"),
            ("师妹", "sư muội"), ("宗主", "Tông chủ"), ("长老", "Trưởng lão"), ("阁主", "Các chủ"),
            ("家主", "Gia chủ"), ("圣女", "Thánh nữ"), ("圣子", "Thánh tử"), ("道友", "đạo hữu"),
            ("公子", "công tử"), ("姑娘", "cô nương"), ("小姐", "tiểu thư"), ("少爷", "thiếu gia"),
            ("大人", "đại nhân"), ("领主", "Lãnh chúa"), ("主公", "chủ công"), ("属下", "thuộc hạ"),
            ("在下", "tại hạ"), ("阁下", "các hạ"), ("兄弟", "huynh đệ"), ("老板", "ông chủ"),
            ("队长", "đội trưởng"), ("教授", "giáo sư"), ("博士", "tiến sĩ"),
        )
        joined_zh = " ".join((c.get("source_text") or "") for c in chunk)
        seen_zh = set()
        active_gloss: List[str] = []
        for g in (glossary or []):
            zh_k = (g.get("zh") or "").strip()
            vi_v = (g.get("vi") or "").strip()
            if zh_k and vi_v and zh_k in joined_zh and zh_k not in seen_zh:
                seen_zh.add(zh_k)
                active_gloss.append(f"{zh_k} = {vi_v}")
        for zh_k, vi_v in _TM_HONORIFICS:
            if zh_k in joined_zh and zh_k not in seen_zh:
                seen_zh.add(zh_k)
                active_gloss.append(f"{zh_k} = {vi_v}")
        try:
            from backend.qt_dictionary import qt_engine
            if getattr(qt_engine, "loaded", False):
                qt_terms = qt_engine.extract_names_and_terms_from_cues(chunk, max_terms=10)
                for qt_item in (qt_terms or []):
                    zh_k = (qt_item.get("zh_name") or qt_item.get("zh") or "").strip()
                    vi_v = (qt_item.get("vi_name") or qt_item.get("vi") or "").strip()
                    if 2 <= len(zh_k) <= 6 and vi_v and zh_k in joined_zh and zh_k not in seen_zh:
                        seen_zh.add(zh_k)
                        active_gloss.append(f"{zh_k} = {vi_v}")
                        if len(active_gloss) >= 18:
                            break
        except Exception:
            pass
        active_gloss = active_gloss[:18]

        inp_map: Dict[str, str] = {}
        for i, c in enumerate(chunk):
            cid = str(int(c["index"]))
            txt = (c.get("source_text") or "").strip()
            if i > 0:
                gap = int(c.get("start_ms", 0)) - int(chunk[i - 1].get("end_ms", 0))
                if gap >= 2500:
                    txt = f"[CHUYỂN CẢNH] {txt}"
            inp_map[cid] = txt

        is_ancient = any(
            k in (style_profile or "").lower()
            for k in ("co_trang", "tien_hiep", "huyen_huyen", "mat_the_quy_di")
        )
        tone_rule = (
            "Thể loại cổ trang/tiên hiệp: dùng Hán Việt tự nhiên (Sơ kỳ/Viên mãn, kiến hôi, dập đầu, Đa tạ), "
            "xưng hô ta/bản tọa/ngươi/tiền bối/hắn/nàng, KHÔNG dùng tôi/bạn/anh ấy/cô ấy."
            if is_ancient
            else "Dịch tiếng Việt tự nhiên, gọn gàng, đúng giọng hội thoại hiện đại của bộ phim. "
                 "Khẩu ngữ hay gặp: 我去/我靠/卧槽 = Vãi thật/Trời đất | 好家伙 = Trời ạ/Ghê thật | "
                 "咸鱼 = cá ươn/lười biếng | 白手起家 = tay trắng dựng nghiệp | 半斤八两 = kẻ tám lạng người nửa cân."
        )
        sys_parts = [
            "Bạn là biên dịch phụ đề phim Trung-Việt chuyên nghiệp.",
            auto_context_block.strip()[:600] if auto_context_block else tone_rule,
            tone_rule,
        ]
        if active_gloss:
            sys_parts.append("Glossary bắt buộc trong đoạn này: " + " | ".join(active_gloss))
        if seed_examples:
            ex_obj = {
                "input": {str(i + 1): z for i, (z, _) in enumerate(seed_examples[:4])},
                "output": {str(i + 1): v for i, (_, v) in enumerate(seed_examples[:4])},
            }
            sys_parts.append("Mẫu văn phong chuẩn của chính bộ phim này (JSON): " + json.dumps(ex_obj, ensure_ascii=False))
        sys_parts.append(
            f"YÊU CẦU: Trả về DUY NHẤT 1 JSON object có đúng {len(inp_map)} khóa như đầu vào. "
            "Mỗi giá trị CHỈ chứa bản dịch tiếng Việt thuần (bỏ thẻ [CHUYỂN CẢNH]), "
            "KHÔNG sót chữ Hán, KHÔNG gộp dòng, KHÔNG bỏ trống."
        )

        usr_parts: List[str] = []
        if prev_lines:
            usr_parts.append("3 câu liền trước (chỉ đọc để nối mạch):\n" + "\n".join(prev_lines))
        if next_lines:
            usr_parts.append("2 câu kế tiếp (chỉ đọc để nối câu lửng): " + " | ".join(next_lines))
        usr_parts.append("Dịch JSON sau:\n" + json.dumps(inp_map, ensure_ascii=False))

        def _call_once(sys_text: str, usr_text: str) -> Dict[str, Any]:
            payload = {
                "model": chosen_model,
                "stream": False,
                "think": False,
                "format": "json",
                "options": {"temperature": 0.15, "num_ctx": 4096},
                "messages": [
                    {"role": "system", "content": sys_text},
                    {"role": "user", "content": usr_text},
                ],
            }
            req = urllib.request.Request(
                f"{self.base_url}/api/chat",
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(req, timeout=timeout) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            raw = (data.get("message", {}).get("content") or "").strip()
            parsed_obj = json.loads(raw) if raw else {}
            return parsed_obj if isinstance(parsed_obj, dict) else {}

        sys_str = "\n".join(sys_parts)
        parsed = _call_once(sys_str, "\n\n".join(usr_parts))
        out: Dict[int, str] = {}
        for cid_str in inp_map:
            val = str(parsed.get(cid_str, "") or "").replace("[CHUYỂN CẢNH]", "").strip()
            if val:
                out[int(cid_str)] = val

        bad_cids = [
            cid_str for cid_str in inp_map
            if int(cid_str) not in out or contains_cjk(out[int(cid_str)])
        ]
        if 0 < len(bad_cids) <= 3:
            retry_map = {k: inp_map[k].replace("[CHUYỂN CẢNH] ", "") for k in bad_cids}
            try:
                fixed = _call_once(
                    sys_str + "\nCẢNH BÁO: Tuyệt đối KHÔNG để sót bất kỳ chữ Hán nào!",
                    "Dịch lại chính xác các câu sau sang tiếng Việt thuần (JSON):\n"
                    + json.dumps(retry_map, ensure_ascii=False),
                )
                for k in bad_cids:
                    v = str(fixed.get(k, "") or "").replace("[CHUYỂN CẢNH]", "").strip()
                    if v and not contains_cjk(v):
                        out[int(k)] = v
            except Exception:
                pass
        return out


local_llm_svc = LocalLLMService()

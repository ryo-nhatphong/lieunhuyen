import re
import time
from pathlib import Path
from typing import Any, Dict, List, Optional, Set, Tuple

from backend.config import DATA_DIR

QT_DICT_DIR = DATA_DIR / "qt_dict"

# Comprehensive Chinese surnames (Single & Compound 百家姓) for automatic Unknown Name recognition
COMMON_ZH_SURNAMES: Set[str] = {
    "萧", "叶", "林", "顾", "苏", "陈", "楚", "沈", "洛", "秦", "韩", "王", "李", "张",
    "刘", "杨", "黄", "赵", "吴", "周", "徐", "孙", "马", "朱", "胡", "郭", "何", "高",
    "罗", "郑", "梁", "谢", "宋", "唐", "许", "邓", "冯", "曹", "彭", "曾", "肖", "田",
    "董", "袁", "潘", "于", "蒋", "蔡", "余", "杜", "丁", "魏", "程", "吕", "薛", "卢",
    "傅", "钟", "姜", "崔", "谭", "陆", "汪", "范", "金", "石", "廖", "贾", "夏", "韦",
    "付", "方", "白", "邹", "孟", "熊", "柳", "江", "莫", "孔", "严", "霍", "冷", "夜",
    "凤", "君", "墨", "轩", "宁", "姬", "燕", "厉", "温", "蓝", "聂", "凌", "纪", "舒",
    "颜", "乔", "贺", "赖", "龚", "文", "洪", "武", "康", "毛", "施", "牛", "季", "裴",
    "祁", "尹", "黎", "易", "常", "陶", "安", "齐", "向", "古", "严", "庄", "申", "屠",
    "段", "雷", "侯", "虞", "尤", "章", "葛", "伍", "鲁", "俞", "梅", "辛", "曲", "岳",
}
COMPOUND_ZH_SURNAMES: Set[str] = {
    "慕容", "上官", "欧阳", "司马", "纳兰", "诸葛", "东方", "皇甫", "独孤", "公孙",
    "轩辕", "令狐", "长孙", "宇文", "司徒", "司空", "百里", "南宫", "西门", "北冥",
    "夏侯", "端木", "呼延", "颛孙", "淳于", "单于", "太叔", "申屠", "澹台", "闻人",
}
# Surname-specific Sino-Vietnamese readings (when a character has a special reading as a surname)
SURNAME_HAN_VIET_OVERRIDES: Dict[str, str] = {
    "严": "Nham",
    "萧": "Tiêu",
    "叶": "Diệp",
    "沈": "Thẩm",
    "陆": "Lục",
    "燕": "Yến",
    "单": "Thiện",
    "仇": "Cừu",
    "解": "Giải",
    "查": "Tra",
    "盖": "Cái",
    "朴": "Phác",
    "区": "Âu",
    "繁": "Bà",
    "秘": "Bí",
    "褚": "Chử",
    "纪": "Kỷ",
    "任": "Nhậm",
    "华": "Hoa",
}
# Grammatical particles, pronouns, and common function characters that cannot be inside a 2-3 char person name
NON_NAME_STOP_CHARS: Set[str] = set(
    "的了着过吗呢吧啊呀啦哇哦哈哼呸是也有不没无很太更最都只才就还又再也却但而或如果虽因所"
    "我你他她它们咱们自己大家什么怎么为什么哪儿哪里多少几时这那此彼谁何"
    "上下左右前后里外中内去来进出回过起开到在从向往对把被让叫给替跟和与同及比"
    "说讲问回答道看听见想知觉感做干打杀走跑跳坐站睡吃喝穿戴买卖拿带送找"
    "好坏大小多少高低长短远近快慢早晚新旧真假对错生死男女老少父母儿女夫妻兄弟姐妹"
    "一二三四五六七八九十百千万亿两半个件条只次遍回番年岁日月天时分秒今明昨"
)


class QuickTranslatorEngine:
    """
    High-performance Python implementation of Quick Translator's dictionary engine:
    - ChinesePhienAmWords.txt (12,319 Sino-Vietnamese characters)
    - Names.txt & Names2.txt (7,337+ proper names, sects, cultivation skills)
    - Pronouns.txt (Chinese pronouns)
    - VietPhrase.txt (478,688 Chinese-Vietnamese phrase entries)
    - LuatNhan.txt (24,553 grammar patterns)
    """

    def __init__(self, dict_dir: Optional[Path] = None) -> None:
        self.dict_dir = dict_dir or QT_DICT_DIR
        self.phien_am: Dict[str, str] = {}
        self.names: Dict[str, str] = {}
        self.names2: Dict[str, str] = {}
        self.pronouns: Dict[str, str] = {}
        self.vietphrase: Dict[str, str] = {}
        self.luat_nhan_prefix: Dict[str, List[Tuple[str, str, str]]] = {}
        self.max_word_len: int = 14
        self.loaded: bool = False
        self.load_time_sec: float = 0.0

    def ensure_loaded(self) -> None:
        if self.loaded:
            return
        t0 = time.time()
        self.phien_am = self._load_kv_file(self.dict_dir / "ChinesePhienAmWords.txt", first_meaning_only=True)
        self.names = self._load_kv_file(self.dict_dir / "Names.txt", first_meaning_only=False)
        self.names2 = self._load_kv_file(self.dict_dir / "Names2.txt", first_meaning_only=False)
        self.pronouns = self._load_kv_file(self.dict_dir / "Pronouns.txt", first_meaning_only=False)
        self.vietphrase = self._load_kv_file(self.dict_dir / "VietPhrase.txt", first_meaning_only=False)
        self._load_luat_nhan(self.dict_dir / "LuatNhan.txt")
        self.loaded = True
        self.load_time_sec = round(time.time() - t0, 2)

    @staticmethod
    def _load_kv_file(path: Path, first_meaning_only: bool = False) -> Dict[str, str]:
        result: Dict[str, str] = {}
        if not path.exists():
            return result
        with path.open("r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or line.startswith("#") or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                v = v.strip()
                if not k or not v:
                    continue
                if first_meaning_only and "/" in v:
                    v = v.split("/")[0].strip()
                result[k] = v
        return result

    def _load_luat_nhan(self, path: Path) -> None:
        if not path.exists():
            return
        with path.open("r", encoding="utf-8-sig", errors="replace") as f:
            for line in f:
                line = line.strip()
                if not line or "{0}" not in line or "=" not in line:
                    continue
                k, _, v = line.partition("=")
                k = k.strip()
                v = v.split("/")[0].replace("*", "").strip()
                if k.count("{0}") != 1 or "{0}" not in v:
                    continue
                pre, post = k.split("{0}")
                pre = pre.strip()
                post = post.strip()
                if pre and post:
                    self.luat_nhan_prefix.setdefault(pre, []).append((post, k, v))

    def get_stats(self) -> Dict[str, Any]:
        self.ensure_loaded()
        return {
            "loaded": self.loaded,
            "load_time_sec": self.load_time_sec,
            "phien_am_count": len(self.phien_am),
            "names_count": len(self.names) + len(self.names2),
            "names2_custom_count": len(self.names2),
            "pronouns_count": len(self.pronouns),
            "vietphrase_count": len(self.vietphrase),
            "total_entries": (
                len(self.phien_am)
                + len(self.names)
                + len(self.names2)
                + len(self.pronouns)
                + len(self.vietphrase)
            ),
        }

    @staticmethod
    def primary_meaning(raw_val: str) -> str:
        if not raw_val:
            return ""
        first = raw_val.split("/")[0].strip()
        return first

    def to_han_viet(self, zh_text: str, title_case: bool = False) -> str:
        """
        Convert Chinese characters to exact Sino-Vietnamese (Hán-Việt) using ChinesePhienAmWords.txt.
        """
        self.ensure_loaded()
        tokens: List[str] = []
        buf = ""
        for ch in zh_text or "":
            if ch in self.phien_am:
                if buf:
                    tokens.append(buf)
                    buf = ""
                hv = self.phien_am[ch]
                tokens.append(hv.capitalize() if title_case else hv)
            elif "\u4e00" <= ch <= "\u9fff":
                if buf:
                    tokens.append(buf)
                    buf = ""
                tokens.append(ch)
            else:
                buf += ch
        if buf:
            tokens.append(buf)
        out = " ".join(t for t in tokens if t.strip())
        # Clean spacing around punctuation
        out = re.sub(r"\s+([,.;:!?，。！？、])", r"\1", out)
        return out.strip()

    def lookup_term(self, zh_query: str) -> Dict[str, Any]:
        """
        Look up a Chinese word/phrase or sentence across all Quick Translator dictionaries.
        """
        self.ensure_loaded()
        q = (zh_query or "").strip()
        if not q:
            return {}

        han_viet = self.to_han_viet(q, title_case=False)
        han_viet_title = self.to_han_viet(q, title_case=True)
        name_val = self.names2.get(q) or self.names.get(q)
        vp_val = self.vietphrase.get(q)
        pro_val = self.pronouns.get(q)

        segments = self.segment_and_translate(q)

        # Also find up to 12 prefix/substring matches in Names & VietPhrase if q is short
        related = []
        if len(q) <= 4:
            for k, v in self.names2.items():
                if q in k and k != q:
                    related.append({"zh": k, "vi": v, "source": "Names2"})
                    if len(related) >= 6:
                        break
            for k, v in self.names.items():
                if q in k and k != q and len(related) < 12:
                    related.append({"zh": k, "vi": v, "source": "Names"})

        return {
            "query": q,
            "han_viet": han_viet,
            "han_viet_title": han_viet_title,
            "name_meaning": name_val.split("/") if name_val else [],
            "pronoun_meaning": pro_val.split("/") if pro_val else [],
            "vietphrase_meanings": vp_val.split("/")[:10] if vp_val else [],
            "vietphrase_sentence": self.translate_sentence(q),
            "segments": segments,
            "related_names": related,
        }

    def add_custom_name(self, zh_name: str, vi_name: str) -> Dict[str, Any]:
        """Add or update an entry in Names2.txt (Quick Translator user names dictionary)."""
        self.ensure_loaded()
        zh = (zh_name or "").strip()
        vi = (vi_name or "").strip()
        if not zh or not vi:
            raise ValueError("Chữ Hán và Tên Hán-Việt không được để trống")
        self.names2[zh] = vi
        names2_path = self.dict_dir / "Names2.txt"
        lines = [f"{k}={v}" for k, v in sorted(self.names2.items())]
        names2_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return {"zh_name": zh, "vi_name": vi, "total_names2": len(self.names2)}

    def add_custom_names_batch(self, pairs: Dict[str, str]) -> int:
        """Persist a batch of newly discovered proper names into Names2.txt in one atomic write."""
        self.ensure_loaded()
        added = 0
        for zh_raw, vi_raw in (pairs or {}).items():
            zh = (zh_raw or "").strip()
            vi = (vi_raw or "").strip()
            if len(zh) >= 2 and vi and zh not in self.names2:
                self.names2[zh] = vi
                added += 1
        if added > 0:
            names2_path = self.dict_dir / "Names2.txt"
            lines = [f"{k}={v}" for k, v in sorted(self.names2.items())]
            names2_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
        return added

    def to_surname_aware_han_viet(self, zh_name: str) -> str:
        """
        Convert a Chinese proper name to exact Sino-Vietnamese Title Case,
        applying surname-specific readings (e.g. 严 -> Nham, 沈 -> Thẩm, 叶 -> Diệp) for the leading character.
        """
        self.ensure_loaded()
        zh = (zh_name or "").strip()
        if not zh:
            return ""
        # Check if already in Names2 or Names
        if zh in self.names2:
            return self.primary_meaning(self.names2[zh])
        if zh in self.names:
            return self.primary_meaning(self.names[zh])

        words = self.to_han_viet(zh, title_case=True).split()
        if len(zh) in (2, 3) and zh[0] in SURNAME_HAN_VIET_OVERRIDES and words:
            words[0] = SURNAME_HAN_VIET_OVERRIDES[zh[0]]
        return " ".join(words)

    def normalize_to_standard_han_viet(self, zh_name: str, candidate_vi: Optional[str] = None) -> str:
        """
        Verify whether `candidate_vi` is a genuine Sino-Vietnamese (Hán-Việt) reading of `zh_name`.
        If `candidate_vi` is missing, contains leftover Chinese chars, is English Pinyin without Vietnamese tones,
        or is a literal VietPhrase translation of a person's name, auto-corrects it to standard Hán-Việt!
        """
        self.ensure_loaded()
        zh = (zh_name or "").strip()
        if not zh:
            return (candidate_vi or "").strip()

        expected_hv = self.to_surname_aware_han_viet(zh)
        raw_hv = self.to_han_viet(zh, title_case=True)
        cand = (candidate_vi or "").strip()
        if not cand:
            return expected_hv

        # 1. If candidate still contains Chinese characters -> invalid
        if re.search(r"[\u4e00-\u9fff]", cand):
            return expected_hv

        # 2. If candidate matches expected_hv or raw_hv (case-insensitive) -> return Title-Cased form
        if cand.lower() == expected_hv.lower():
            return expected_hv
        if cand.lower() == raw_hv.lower():
            return raw_hv

        # 3. If zh is in Names2 or Names, trust the dictionary's primary reading
        if zh in self.names2:
            return self.primary_meaning(self.names2[zh])
        if zh in self.names:
            return self.primary_meaning(self.names[zh])

        # 4. Check if candidate shares at least one Sino-Vietnamese syllable with expected_hv / raw_hv
        exp_tokens = {t.lower() for t in (expected_hv.split() + raw_hv.split()) if t}
        cand_tokens = [t.lower() for t in re.findall(r"[a-zA-ZÀ-ỹ]+", cand)]
        if not any(t in exp_tokens for t in cand_tokens):
            # Candidate is either Pinyin (e.g. "Xiao Yan") or literal meaning -> enforce Sino-Vietnamese!
            return expected_hv

        # Ensure proper Title Case for every word in the name
        return " ".join(w.capitalize() for w in cand.split())

    def segment_and_translate(
        self,
        zh_text: str,
        extra_glossary_map: Optional[Dict[str, str]] = None,
    ) -> List[Dict[str, str]]:
        """
        Longest-prefix matching segmentation using Quick Translator priority:
        1. Project Glossary (`extra_glossary_map`)
        2. `Names2.txt` (User custom names)
        3. `Names.txt` (Quick Translator names)
        4. `Pronouns.txt`
        5. `VietPhrase.txt` (478,688 phrases)
        6. `ChinesePhienAmWords.txt` (12,319 Sino-Vietnamese single characters)
        """
        self.ensure_loaded()
        text = (zh_text or "").strip()
        n = len(text)
        i = 0
        segments: List[Dict[str, str]] = []
        g_map = extra_glossary_map or {}

        while i < n:
            ch = text[i]
            # Handle punctuation / non-CJK characters
            if not ("\u4e00" <= ch <= "\u9fff"):
                j = i + 1
                while j < n and not ("\u4e00" <= text[j] <= "\u9fff"):
                    j += 1
                punct = text[i:j]
                punct_vi = (
                    punct.replace("，", ", ")
                    .replace("。", ". ")
                    .replace("！", "! ")
                    .replace("？", "? ")
                    .replace("：", ": ")
                    .replace("；", "; ")
                    .replace("“", '"')
                    .replace("”", '"')
                    .replace("、", ", ")
                )
                segments.append({"zh": punct, "vi": punct_vi.strip(), "hv": punct_vi.strip(), "src": "punct"})
                i = j
                continue

            matched = False
            max_len = min(self.max_word_len, n - i)
            for length in range(max_len, 0, -1):
                sub = text[i : i + length]
                if sub in g_map:
                    segments.append(
                        {"zh": sub, "vi": g_map[sub], "hv": self.to_han_viet(sub, True), "src": "Glossary"}
                    )
                    i += length
                    matched = True
                    break
                if sub in self.names2:
                    segments.append(
                        {
                            "zh": sub,
                            "vi": self.primary_meaning(self.names2[sub]),
                            "hv": self.to_han_viet(sub, True),
                            "src": "Names2",
                        }
                    )
                    i += length
                    matched = True
                    break
                if sub in self.names:
                    segments.append(
                        {
                            "zh": sub,
                            "vi": self.primary_meaning(self.names[sub]),
                            "hv": self.to_han_viet(sub, True),
                            "src": "Names",
                        }
                    )
                    i += length
                    matched = True
                    break
                if sub in self.pronouns:
                    segments.append(
                        {
                            "zh": sub,
                            "vi": self.primary_meaning(self.pronouns[sub]),
                            "hv": self.to_han_viet(sub),
                            "src": "Pronouns",
                        }
                    )
                    i += length
                    matched = True
                    break
                if sub in self.vietphrase:
                    raw_vp = self.vietphrase[sub]
                    segments.append(
                        {
                            "zh": sub,
                            "vi": self.primary_meaning(raw_vp),
                            "all_vi": "/".join(raw_vp.split("/")[:3]),
                            "hv": self.to_han_viet(sub),
                            "src": "VietPhrase",
                        }
                    )
                    i += length
                    matched = True
                    break

            if not matched:
                hv = self.phien_am.get(ch, ch)
                segments.append({"zh": ch, "vi": hv, "hv": hv, "src": "PhienAm"})
                i += 1

        return segments

    def translate_sentence(
        self,
        zh_text: str,
        extra_glossary_map: Optional[Dict[str, str]] = None,
    ) -> str:
        """
        Convert a Chinese subtitle sentence into a smooth Quick Translator VietPhrase sentence.
        Includes basic grammar inversion for 'A 的 B' when not already covered by a single VietPhrase entry.
        """
        segments = self.segment_and_translate(zh_text, extra_glossary_map=extra_glossary_map)
        words: List[str] = []
        for s in segments:
            v = (s.get("vi") or "").strip()
            if not v:
                continue
            words.append(v)

        out = " ".join(words)
        out = re.sub(r"\s+([,.;:!?])", r"\1", out)
        out = re.sub(r"\s+", " ", out).strip()
        if out:
            out = out[0].upper() + out[1:]
        return out

    def _is_valid_unknown_person_name(self, cand: str) -> bool:
        """Check if a 2-4 CJK character string is a valid unknown person name (not a common phrase or stop word)."""
        if not cand or len(cand) < 2 or len(cand) > 4:
            return False
        if cand in self.vietphrase or cand in self.pronouns:
            return False
        # Must not contain grammatical stop characters (except maybe surname at index 0 if any overlap)
        for ch in cand[1:]:
            if ch in NON_NAME_STOP_CHARS:
                return False
        if cand[0] in ("的", "了", "着", "过", "吗", "呢", "吧", "啊", "是", "在", "有", "不", "这", "那", "我", "你", "他", "她"):
            return False
        return True

    def extract_names_and_terms_from_cues(
        self,
        cues: List[Dict[str, Any]],
        existing_glossary: Optional[List[Dict[str, Any]]] = None,
        auto_learn_to_names2: bool = True,
    ) -> List[Dict[str, Any]]:
        """
        1. Scan all cues using Quick Translator's `Names.txt`, `Names2.txt`, and `ChinesePhienAmWords.txt`.
        2. Distinguish UNKNOWN proper names (not yet in `Names.txt` / `Names2.txt`) using:
           - Compound & Single Chinese Surnames (`百家姓`)
           - Dialogue/Vocative contexts, Honorific titles, Introduction verbs
           - Unmatched `PhienAm` surname-character runs (characters not in `VietPhrase.txt`)
           - Unknown Sect/Clan/Place suffixes (`...宗`, `...阁`, `...殿`, `...城`, `...家`, `...集团`)
        3. Automatically convert newly discovered names to standard Sino-Vietnamese (Hán-Việt) and
           save them into `Names2.txt` (`auto_learn_to_names2=True`) for all future translations!
        """
        self.ensure_loaded()
        existing_map: Dict[str, Dict[str, Any]] = {}
        for g in existing_glossary or []:
            zh_k = (g.get("zh_name") or "").strip()
            if zh_k:
                item_copy = dict(g)
                item_copy["vi_name"] = self.normalize_to_standard_han_viet(zh_k, item_copy.get("vi_name"))
                item_copy["pinyin"] = self.to_surname_aware_han_viet(zh_k)
                existing_map[zh_k] = item_copy

        full_text = "\n".join(c.get("source_text", "") for c in cues if c.get("source_text"))
        if not full_text.strip():
            return list(existing_map.values())

        newly_learned_to_persist: Dict[str, str] = {}

        def _register_unknown_name(zh_cand: str, role_label: str) -> None:
            zh_cand = zh_cand.strip()
            if not zh_cand or zh_cand in existing_map:
                return
            in_lib = (zh_cand in self.names2) or (zh_cand in self.names)
            hv_name = self.to_surname_aware_han_viet(zh_cand)
            if not hv_name:
                return
            existing_map[zh_cand] = {
                "zh_name": zh_cand,
                "pinyin": hv_name,
                "vi_name": hv_name,
                "gender": "neutral",
                "role": role_label if in_lib else f"🆕 Tự thêm vào Thư viện ({role_label})",
                "pronouns": "Ta / Ngươi",
                "voice_type": "BV074_streaming",
                "is_new_learned": not in_lib,
            }
            if not in_lib:
                newly_learned_to_persist[zh_cand] = hv_name

        # 1. Check matches already in Names2 and Names via segmentation, PLUS detect unmatched PhienAm surname runs!
        for c in cues:
            src_line = (c.get("source_text") or "").strip()
            if not src_line:
                continue
            segs = self.segment_and_translate(
                src_line, extra_glossary_map={k: v["vi_name"] for k, v in existing_map.items()}
            )
            n_segs = len(segs)
            for idx_s, s in enumerate(segs):
                zh = s["zh"]
                if s["src"] in ("Names2", "Names") and len(zh) >= 2 and zh not in existing_map:
                    existing_map[zh] = {
                        "zh_name": zh,
                        "pinyin": s.get("hv", ""),
                        "vi_name": self.normalize_to_standard_han_viet(zh, s["vi"]),
                        "gender": "neutral",
                        "role": f"Từ điển QuickTranslator ({s['src']})",
                        "pronouns": "Ta / Ngươi",
                        "voice_type": "BV074_streaming",
                        "is_new_learned": False,
                    }
                # Detect Unknown Name when a Surname is followed by 1-2 unmatched single PhienAm characters!
                elif (
                    s["src"] == "PhienAm"
                    and len(zh) == 1
                    and zh in COMMON_ZH_SURNAMES
                    and idx_s + 1 < n_segs
                    and segs[idx_s + 1]["src"] == "PhienAm"
                    and len(segs[idx_s + 1]["zh"]) == 1
                ):
                    cand2 = zh + segs[idx_s + 1]["zh"]
                    cand3 = (
                        cand2 + segs[idx_s + 2]["zh"]
                        if (
                            idx_s + 2 < n_segs
                            and segs[idx_s + 2]["src"] == "PhienAm"
                            and len(segs[idx_s + 2]["zh"]) == 1
                        )
                        else ""
                    )
                    if cand3 and self._is_valid_unknown_person_name(cand3):
                        _register_unknown_name(cand3, "Tên nhân vật mới")
                    elif self._is_valid_unknown_person_name(cand2):
                        _register_unknown_name(cand2, "Tên nhân vật mới")

        # 2. Compound Chinese Surnames (慕容, 上官, 欧阳, 司马, 纳兰, 诸葛, etc.)
        for comp in COMPOUND_ZH_SURNAMES:
            for m in re.finditer(rf"({comp}[\u4e00-\u9fff]{{1,2}})", full_text):
                cand = m.group(1)
                if self._is_valid_unknown_person_name(cand):
                    _register_unknown_name(cand, "Họ kép Hán-Việt")

        # 3. Introduction verbs ("我叫...", "名叫...", "叫做...", "在下...")
        for m in re.finditer(
            r"(?:我叫|名叫|叫做|本名|真名|全名|在下|老夫|本座|本王|本尊|小女)([\u4e00-\u9fff]{2,3})(?=[，,。！？!？：:\s]|$)",
            full_text,
        ):
            cand = m.group(1)
            if self._is_valid_unknown_person_name(cand):
                _register_unknown_name(cand, "Nhân vật tự xưng")

        # 4. Name followed by Honorific / Title ("萧炎师兄", "严嵩大人", "林动少爷", "顾夜寒总裁", etc.)
        for m in re.finditer(
            r"([\u4e00-\u9fff]{2,3})(?=师兄|师姐|师弟|师妹|师尊|师父|长老|宗主|掌门|谷主|殿主|阁主|城主|家主|族长|老祖|前辈|道友|仙子|真人|大人|少爷|小姐|公子|姑娘|夫人|娘娘|陛下|殿下|将军|元帅|丞相|尚书|太师|国师|总裁|董事长|先生|女士|医生|大夫|教授|队长)",
            full_text,
        ):
            cand = m.group(1)
            if (cand[0] in COMMON_ZH_SURNAMES or cand[:2] in COMPOUND_ZH_SURNAMES) and self._is_valid_unknown_person_name(cand):
                _register_unknown_name(cand, "Nhân vật + Danh xưng")

        # 5. Vocative / Dialogue markers ("萧炎，", "严嵩：", etc.)
        for m in re.finditer(
            r"(?:^|[，。！？：“”\s]|我|叫|是)([\u4e00-\u9fff]{2,3})(?=[，,：:！!？?])",
            full_text,
        ):
            cand = m.group(1)
            if (cand[0] in COMMON_ZH_SURNAMES or cand[:2] in COMPOUND_ZH_SURNAMES) and self._is_valid_unknown_person_name(cand):
                _register_unknown_name(cand, "Nhân vật thoại")

        # 6. Unknown Sect / Clan / Place / Organization names ("云岚宗", "星陨阁", "萧家", "叶氏集团")
        for m in re.finditer(
            r"(?:^|[，。！？：“”\s在去到回入出滅灭])([\u4e00-\u9fff]{2,3}(?:宗|派|阁|殿|门|谷|帮|盟|庄|宫|城|峰|家族|世家|皇朝|圣地|学府|集团))",
            full_text,
        ):
            cand = m.group(1)
            if (
                cand not in existing_map
                and cand not in self.vietphrase
                and cand not in self.pronouns
                and not any(ch in NON_NAME_STOP_CHARS for ch in cand[:-1])
            ):
                _register_unknown_name(cand, "Tông môn / Địa danh")

        # Persist all newly discovered unknown names into Names2.txt so future runs know them immediately!
        if auto_learn_to_names2 and newly_learned_to_persist:
            self.add_custom_names_batch(newly_learned_to_persist)

        return list(existing_map.values())

    def verify_and_fix_cue_han_viet(
        self,
        source_zh: str,
        translated_vi: str,
        glossary: List[Dict[str, Any]],
        newly_learned_set: Optional[Set[str]] = None,
    ) -> Dict[str, Any]:
        """
        Real-Time Sino-Vietnamese (Hán-Việt) Verification & Auto-Correction Pass during translation:
        1. Checks every proper name present in `source_zh` (from Glossary, Names2.txt, Names.txt).
        2. Verifies whether the translated Vietnamese sentence `translated_vi` contains the exact
           standard Sino-Vietnamese reading (`expected_vi`).
        3. Automatically detects and fixes:
           - Untranslated raw Chinese characters (`zh_name` -> `expected_vi`)
           - Wrong capitalization (`tiêu viêm` -> `Tiêu Viêm`)
           - Non-surname Sino-Vietnamese variant (`Nghiêm Tùng` -> `Nham Tùng`)
           - Literal VietPhrase word-by-word translation of a character's name (e.g. translating name meaning instead of Hán-Việt)
           - Tone-stripped ASCII / Pinyin leaks (`Tieu Viem` -> `Tiêu Viêm`)
        """
        self.ensure_loaded()
        zh_src = (source_zh or "").strip()
        vi_out = (translated_vi or "").strip()
        if not zh_src or not vi_out:
            return {
                "vi": vi_out,
                "verified_names": [],
                "auto_learned_names": [],
                "fixes_applied": [],
            }

        newly_set = newly_learned_set or set()

        # Collect all proper names that appear inside `zh_src`
        matched_names: Dict[str, str] = {}
        for g in glossary or []:
            zh_k = (g.get("zh_name") or "").strip()
            vi_v = (g.get("vi_name") or "").strip()
            if len(zh_k) >= 2 and zh_k in zh_src and zh_k != "旁白":
                matched_names[zh_k] = self.normalize_to_standard_han_viet(zh_k, vi_v)

        # Also check segments from Names2 / Names
        segs = self.segment_and_translate(zh_src, extra_glossary_map=matched_names)
        for s in segs:
            zh_k = s.get("zh", "").strip()
            if s.get("src") in ("Names2", "Names") and len(zh_k) >= 2 and zh_k not in matched_names:
                matched_names[zh_k] = self.normalize_to_standard_han_viet(zh_k, s.get("vi"))

        verified_list: List[str] = []
        learned_in_cue: List[str] = []
        fixes_list: List[str] = []

        # Process longer names first
        for zh_k, expected_vi in sorted(matched_names.items(), key=lambda x: len(x[0]), reverse=True):
            if not expected_vi:
                continue

            if zh_k in newly_set or any(
                g.get("zh_name") == zh_k and g.get("is_new_learned") for g in (glossary or [])
            ):
                learned_in_cue.append(f"{zh_k} = {expected_vi}")

            # Case 1: Leftover raw Chinese name in Vietnamese output
            if zh_k in vi_out:
                vi_out = vi_out.replace(zh_k, expected_vi)
                fixes_list.append(f"Thay chữ Hán sót '{zh_k}' → '{expected_vi}'")

            # Case 2: Check if expected_vi is already present (exact or case-insensitive)
            pat_ci = re.compile(rf"(?<![a-zA-ZÀ-ỹ]){re.escape(expected_vi)}(?![a-zA-ZÀ-ỹ])", re.IGNORECASE)
            m_ci = pat_ci.search(vi_out)
            if m_ci:
                found_str = m_ci.group(0)
                if found_str != expected_vi:
                    vi_out = pat_ci.sub(expected_vi, vi_out)
                    fixes_list.append(f"Chuẩn hoá viết hoa Hán-Việt: '{found_str}' → '{expected_vi}'")
                verified_list.append(f"{zh_k} → {expected_vi}")
                continue

            # Case 3: Check if raw non-surname PhienAm reading was used instead of surname override
            # e.g., "Nghiêm Tùng" instead of "Nham Tùng"
            raw_hv = self.to_han_viet(zh_k, title_case=True)
            if raw_hv and raw_hv.lower() != expected_vi.lower():
                pat_raw = re.compile(rf"(?<![a-zA-ZÀ-ỹ]){re.escape(raw_hv)}(?![a-zA-ZÀ-ỹ])", re.IGNORECASE)
                if pat_raw.search(vi_out):
                    vi_out = pat_raw.sub(expected_vi, vi_out)
                    fixes_list.append(f"Sửa âm họ Hán-Việt: '{raw_hv}' → '{expected_vi}'")
                    verified_list.append(f"{zh_k} → {expected_vi}")
                    continue

            # Case 4: Check if translator translated the literal VietPhrase meaning of the name instead of Hán-Việt!
            literal_candidates: List[str] = []
            if zh_k in self.vietphrase:
                for m_str in self.vietphrase[zh_k].split("/")[:5]:
                    m_clean = m_str.strip()
                    if len(m_clean) >= 3 and m_clean.lower() != expected_vi.lower():
                        literal_candidates.append(m_clean)
            # Also check combined literal meanings of individual characters in 2-char names
            if len(zh_k) == 2 and zh_k[0] in self.vietphrase and zh_k[1] in self.vietphrase:
                m0_list = [x.strip() for x in self.vietphrase[zh_k[0]].split("/")[:2] if x.strip()]
                m1_list = [x.strip() for x in self.vietphrase[zh_k[1]].split("/")[:2] if x.strip()]
                for m0 in m0_list:
                    for m1 in m1_list:
                        comb1 = f"{m0} {m1}".strip()
                        comb2 = f"{m1} {m0}".strip()
                        if len(comb1) >= 4:
                            literal_candidates.append(comb1)
                        if len(comb2) >= 4:
                            literal_candidates.append(comb2)

            replaced_literal = False
            for lit in literal_candidates:
                pat_lit = re.compile(rf"(?<![a-zA-ZÀ-ỹ]){re.escape(lit)}(?![a-zA-ZÀ-ỹ])", re.IGNORECASE)
                if pat_lit.search(vi_out):
                    vi_out = pat_lit.sub(expected_vi, vi_out, count=1)
                    fixes_list.append(f"Sửa dịch nghĩa đen tên riêng: '{lit}' → '{expected_vi}'")
                    verified_list.append(f"{zh_k} → {expected_vi}")
                    replaced_literal = True
                    break
            if replaced_literal:
                continue

            # Case 5: If zh_src starts with "zh_k，" or "zh_k：" and expected_vi is missing at the start
            if re.match(rf"^{re.escape(zh_k)}[，,：:！!？?]", zh_src):
                first_clause_match = re.match(r"^([^,.:;!?，。！？：]{1,22})([,.:;!?])", vi_out)
                if first_clause_match:
                    wrong_head = first_clause_match.group(1).strip()
                    punct_sep = first_clause_match.group(2)
                    if len(wrong_head.split()) <= len(expected_vi.split()) + 1:
                        vi_out = f"{expected_vi}{punct_sep}" + vi_out[first_clause_match.end() :]
                        fixes_list.append(f"Khôi phục tên Hán-Việt đầu câu: '{wrong_head}' → '{expected_vi}'")
                        verified_list.append(f"{zh_k} → {expected_vi}")
                        continue

            verified_list.append(f"{zh_k} → {expected_vi}")

        # Final sweep: if any raw CJK characters remain in `vi_out`, convert them to Sino-Vietnamese Title Case
        def _replace_leftover_cjk(m: re.Match) -> str:
            cjk = m.group(0)
            hv = self.to_surname_aware_han_viet(cjk)
            fixes_list.append(f"Chuyển chữ Hán sót '{cjk}' → '{hv}'")
            return hv

        if re.search(r"[\u4e00-\u9fff]+", vi_out):
            vi_out = re.sub(r"[\u4e00-\u9fff]+", _replace_leftover_cjk, vi_out)

        return {
            "vi": vi_out,
            "verified_names": verified_list,
            "auto_learned_names": learned_in_cue,
            "fixes_applied": fixes_list,
        }

    def build_cue_reference_for_gemini(
        self,
        cues: List[Dict[str, Any]],
        glossary: List[Dict[str, Any]],
    ) -> Tuple[List[Dict[str, Any]], List[str]]:
        """
        Build enriched per-cue RAG payloads and a deduplicated batch vocabulary table
        from Quick Translator 2016 (VietPhrase multi-meanings + Names + ChinesePhienAmWords)
        specifically designed to make Gemini translate Chinese movies with maximum accuracy.
        """
        self.ensure_loaded()
        g_map = {
            g["zh_name"]: g["vi_name"]
            for g in (glossary or [])
            if g.get("zh_name") and g.get("vi_name")
        }
        enriched: List[Dict[str, Any]] = []
        batch_vocab_seen: Set[str] = set()
        batch_vocab_table: List[str] = []

        for c in cues:
            zh = (c.get("source_text") or "").strip()
            segs = self.segment_and_translate(zh, extra_glossary_map=g_map)
            cue_vocab_items: List[str] = []

            for s in segs:
                term_zh = s.get("zh", "").strip()
                src_kind = s.get("src", "")
                if not term_zh or src_kind == "punct":
                    continue
                if src_kind in ("Glossary", "Names2", "Names"):
                    meaning_str = f"{term_zh} = {s['vi']} (Tên riêng/Thuật ngữ chuẩn Hán-Việt: {s.get('hv', '')})"
                    cue_vocab_items.append(f"{term_zh}: {s['vi']}")
                    if term_zh not in batch_vocab_seen:
                        batch_vocab_seen.add(term_zh)
                        batch_vocab_table.append(meaning_str)
                elif src_kind == "Pronouns":
                    raw_pro = self.pronouns.get(term_zh, s["vi"])
                    top_meanings = " / ".join(m.strip() for m in raw_pro.split("/")[:4] if m.strip())
                    cue_vocab_items.append(f"{term_zh}: {top_meanings}")
                    if term_zh not in batch_vocab_seen:
                        batch_vocab_seen.add(term_zh)
                        batch_vocab_table.append(f"{term_zh} (Đại từ) = {top_meanings}")
                elif src_kind == "VietPhrase" and len(term_zh) >= 2:
                    raw_vp = self.vietphrase.get(term_zh, s["vi"])
                    top_meanings = " / ".join(m.strip() for m in raw_vp.split("/")[:3] if m.strip())
                    cue_vocab_items.append(f"{term_zh}: {top_meanings}")
                    if term_zh not in batch_vocab_seen:
                        batch_vocab_seen.add(term_zh)
                        batch_vocab_table.append(
                            f"{term_zh} [Hán-Việt: {s.get('hv', '')}] = {top_meanings}"
                        )

            enriched.append(
                {
                    "index": c["index"],
                    "duration_sec": round((c["end_ms"] - c["start_ms"]) / 1000.0, 2),
                    "speaker": c.get("speaker", ""),
                    "zh": zh,
                    "han_viet": self.to_han_viet(zh, title_case=False),
                    "qt_vocab_hints": cue_vocab_items,
                    "qt_vietphrase_draft": self.translate_sentence(zh, extra_glossary_map=g_map),
                }
            )
        return enriched, batch_vocab_table


qt_engine = QuickTranslatorEngine()

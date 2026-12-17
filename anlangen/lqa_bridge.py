"""把 anlangen-lqa 的本地化质检接到工作台（`/lqa` 与 `/api/lqa/*`）。

职责很窄：术语库存 `data/lqa/terms.json`、翻译记忆存 `data/lqa/tm.json`、
检查走 `lqa.lqa.check_doc`、翻译走既有模型配置（含 BYOK 请求头临时覆盖）。
没有模型 Key 就明确失败，绝不拿原文冒充译文。
"""
from __future__ import annotations

import base64
import csv
import io
import json
import os
import time
from typing import Dict, List, Optional, Sequence, Tuple

from . import docparse, llm
from . import config as _cfg

try:
    import lqa
    from lqa import lqa as lqa_core
    from lqa import terms as lqa_terms
    from lqa import tm as lqa_tm
    from lqa import ocr as lqa_ocr
    from lqa import config as lqa_config
    _IMPORT_ERR = ""
except Exception as _e:  # noqa: BLE001  没装/没带 lqa 源码时其余系统照常
    lqa = lqa_core = lqa_terms = lqa_tm = lqa_ocr = lqa_config = None
    _IMPORT_ERR = str(_e)


def _root() -> str:
    return os.environ.get("ANLANGEN_DATA_DIR") or os.path.join(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "data")


def _lqa_dir() -> str:
    d = os.path.join(_root(), "lqa")
    os.makedirs(d, exist_ok=True)
    return d


def _tb_path() -> str:
    return os.path.join(_lqa_dir(), "terms.json")


def _tm_path() -> str:
    return os.path.join(_lqa_dir(), "tm.json")


def _need() -> str:
    return ("本地化质检模块不可用：%s" % _IMPORT_ERR) if _IMPORT_ERR else ""


# ---------------- 术语库 ----------------
def _load_tb():
    if _tb_path() and os.path.exists(_tb_path()):
        return lqa_terms.Termbase.load(_tb_path())
    return lqa_terms.Termbase()


def _save_tb(tb) -> None:
    tb.save(_tb_path())


def import_terms_csv(text: str, *, client: str = "", group: str = "",
                     industry: str = "", source: str = "页面导入") -> dict:
    """CSV：原文,译文[,备注][,禁用译法用|分隔][,歧义 1/0]。首行表头自动跳过。"""
    if _IMPORT_ERR:
        return {"ok": False, "error": _need()}
    tb = _load_tb()
    raw = (text or "").strip()
    if not raw:
        return {"ok": False, "error": "CSV 内容为空"}
    rows = list(csv.reader(io.StringIO(raw)))
    added, skipped = 0, 0
    seen = set()
    for i, row in enumerate(rows):
        row = [c.strip() for c in row]
        if not any(row):
            continue
        if len(row) < 2:
            skipped += 1
            continue
        a, b = row[0], row[1]
        if not a or not b:
            skipped += 1
            continue
        if i == 0 and a.lower() in ("source", "src", "原文", "源语") and \
                b.lower() in ("target", "tgt", "译文"):
            continue
        key = (a, b)
        if key in seen:
            skipped += 1
            continue
        seen.add(key)
        note = row[2] if len(row) > 2 else ""
        forb = [x.strip() for x in (row[3] if len(row) > 3 else "").replace("、", "|").split("|")
                if x.strip()]
        amb = len(row) > 4 and row[4].lower() in ("1", "true", "yes", "是", "y")
        tb.add(a, b, group=group, client=client, industry=industry,
               source=source, note=note, forbidden=forb, ambiguous=amb)
        added += 1
    _save_tb(tb)
    return {"ok": True, "imported": added, "skipped": skipped,
            "total": len(tb.entries), "terms": tb_stats(tb)}


def tb_stats(tb=None) -> dict:
    if _IMPORT_ERR:
        return {"total": 0, "clients": [], "groups": []}
    tb = tb if tb is not None else _load_tb()
    return {"total": len(tb.entries), "clients": tb.clients(), "groups": tb.groups(),
            "ambiguous": sum(1 for e in tb.entries if e.ambiguous),
            "forbidden": sum(len(e.forbidden) for e in tb.entries)}


def terms_view(client: str = "", group: str = "") -> dict:
    if _IMPORT_ERR:
        return {"ok": False, "error": _need()}
    tb = _load_tb()
    entries = []
    for e in tb.entries:
        entries.append({"src": e.src, "tgt": e.tgt, "group": e.group,
                        "client": e.client, "industry": e.industry,
                        "source": e.source, "note": e.note,
                        "forbidden": list(e.forbidden), "ambiguous": bool(e.ambiguous)})
    return {"ok": True, "stats": tb_stats(tb), "entries": entries}


# ---------------- 质检 ----------------
def _pairs(v, what: str) -> List[Tuple[str, str]]:
    out: List[Tuple[str, str]] = []
    if not v:
        return out
    if isinstance(v, str):
        # 也接受「原文=>译文」逐行文本
        for ln in v.splitlines():
            for sep in ("=>", "\t", "，", ","):
                if sep in ln:
                    a, b = ln.split(sep, 1)
                    if a.strip() and b.strip():
                        out.append((a.strip(), b.strip()))
                    break
        return out
    if not isinstance(v, list):
        raise ValueError("%s 需为二元组列表" % what)
    for it in v:
        if isinstance(it, (list, tuple)) and len(it) >= 2:
            a, b = str(it[0]).strip(), str(it[1]).strip()
            if a and b:
                out.append((a, b))
        elif isinstance(it, str) and "=>" in it:
            a, b = it.split("=>", 1)
            if a.strip() and b.strip():
                out.append((a.strip(), b.strip()))
    return out


def resolve_terms(body: dict) -> Tuple[List[Tuple[str, str]], List[Tuple[str, str]],
                                        List[Tuple[str, str]], int]:
    """按客户隔离：填了客户=通用条目+该客户；没填客户=只用通用条目，避免串用。"""
    tb = _load_tb()
    client = (body.get("client") or "").strip()
    group = (body.get("group") or "").strip()
    industry = (body.get("industry") or "").strip()
    picked = []
    for e in tb.entries:
        if _IMPORT_ERR:
            break
        if e.client and e.client != client:
            continue
        if group and e.group and e.group != group:
            continue
        if industry and e.industry and e.industry != industry:
            continue
        picked.append(e)
    glossary = [(e.src, e.tgt) for e in picked]
    forbidden = [(e.src, bad) for e in picked for bad in e.forbidden]
    ambiguous = [(e.src, e.note or "需人工确认") for e in picked if e.ambiguous]
    for a, b in _pairs(body.get("glossary"), "glossary"):
        if (a, b) not in glossary:
            glossary.append((a, b))
    for a, b in _pairs(body.get("forbidden"), "forbidden"):
        forbidden.append((a, b))
    for a, n in _pairs(body.get("ambiguous"), "ambiguous"):
        ambiguous.append((a, n))
    return glossary, forbidden, ambiguous, len(picked)


def check(body: dict) -> dict:
    if _IMPORT_ERR:
        return {"ok": False, "error": _need()}
    src = body.get("src") or ""
    tgt = body.get("tgt") or ""
    if not isinstance(src, str) or not isinstance(tgt, str):
        return {"ok": False, "error": "src / tgt 需为文本"}
    if not src.strip():
        return {"ok": False, "error": "请先填原文"}
    if not tgt.strip():
        # 允许空译文：check_doc 会逐段报漏译，但整篇全空更可能是还没填
        if not (body.get("allow_empty_tgt")):
            return {"ok": False, "error": "译文为空：要么贴译文，要么先用「翻译」生成"}
    try:
        glossary, forbidden, ambiguous, used = resolve_terms(body)
        findings = lqa_core.check_doc(src, tgt, src_lang=str(body.get("src_lang") or ""),
                                      tgt_lang=str(body.get("tgt_lang") or ""),
                                      glossary=glossary, forbidden=forbidden,
                                      ambiguous=ambiguous)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": "质检失败：%s" % e}
    s_seg = lqa_core.split_segments(src)
    t_seg = lqa_core.split_segments(tgt)
    summary = lqa_core.summarize(findings)
    return {"ok": True, "findings": [f.as_dict() for f in findings],
            "summary": summary, "segments": {"src": len(s_seg), "tgt": len(t_seg)},
            "terms_used": used, "glossary_count": len(glossary),
            "forbidden_count": len(forbidden)}


# ---------------- 翻译（可选，走已配置模型 / BYOK） ----------------
class _LlmTranslator:
    """逐段调 llm.chat_ex：沿用 thinking 关闭、max_tokens 与代理绕过，不另写 HTTP。"""
    name = "llm"

    def __init__(self, override: Optional[Dict[str, str]] = None,
                 system: str = "") -> None:
        self.override = override
        self.system = system or (
            "你是外贸合同、说明书与技术文档的专业翻译。只输出译文，不要解释、不要加引号；"
            "必须保留数字、单位、占位符与格式标记；术语表里的译法必须遵守。")
        self.calls = 0
        self.elapsed_ms = 0
        self.usage = {"prompt_tokens": 0, "completion_tokens": 0, "total_tokens": 0}
        self.model = ""
        self.provider = ""

    def translate(self, text: str, src: str, tgt: str, glossary: Sequence = ()) -> str:
        kg = "；".join("%s => %s" % (a, b) for a, b in glossary) if glossary else "（无）"
        prompt = ("源语言：%s；目标语言：%s\n术语表（必须遵守）：%s\n待译段落：\n%s"
                  % (src or "auto", tgt, kg, text))
        r = llm.chat_ex(prompt, system=self.system, timeout=60.0,
                        max_tokens=1500, override=self.override)
        self.calls += 1
        self.elapsed_ms += int(r.get("elapsed_ms") or 0)
        self.model = str(r.get("model") or self.model)
        self.provider = str(r.get("provider") or self.provider)
        u = r.get("usage") or {}
        for k in self.usage:
            try:
                self.usage[k] += int(u.get(k) or 0)
            except (TypeError, ValueError):
                pass
        if not r.get("ok"):
            raise RuntimeError(str(r.get("error") or "模型调用失败"))
        return str(r.get("text") or "").strip()


def translate(body: dict, override: Optional[Dict[str, str]] = None) -> dict:
    if _IMPORT_ERR:
        return {"ok": False, "error": _need()}
    src_text = body.get("src") or ""
    if not isinstance(src_text, str) or not src_text.strip():
        return {"ok": False, "error": "请先填原文"}
    tgt_lang = (body.get("tgt_lang") or "zh").strip() or "zh"
    src_lang = (body.get("src_lang") or "").strip()
    try:
        glossary, forbidden, ambiguous, _used = resolve_terms(body)
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "error": str(e)}
    tm = lqa_tm.TranslationMemory(_tm_path(), fuzzy=bool(body.get("fuzzy", True)),
                                  threshold=float(body.get("threshold") or 0.80))
    tr = _LlmTranslator(override=override)
    segs = lqa_core.split_segments(src_text)
    out: List[str] = []
    stats = {"tm_exact": 0, "tm_fuzzy": 0, "tm_miss": 0}
    gfp = lqa_tm.glossary_fingerprint(glossary)
    client = (body.get("client") or "").strip()
    try:
        for s in segs:
            got = tm.lookup(s, src_lang, tgt_lang, client, gfp)
            if got is not None and got.get("target"):
                out.append(got["target"].strip())
                stats["tm_exact" if got.get("kind") == "exact" else "tm_fuzzy"] += 1
                continue
            stats["tm_miss"] += 1
            t = tr.translate(s, src_lang, tgt_lang, glossary).strip()
            if not t:
                raise RuntimeError("模型返回空译文")
            out.append(t)
            tm.store(s, t, src_lang, tgt_lang, client, gfp)
    except Exception as e:  # noqa: BLE001
        tm.save()
        r = {"ok": False, "error": "翻译失败：%s" % e, "done": len(out), "total": len(segs),
             "tm": stats, "model": tr.model, "calls": tr.calls}
        if out:
            r["text"] = "\n\n".join(out)
        return r
    tm.save()
    return {"ok": True, "text": "\n\n".join(out), "src_lang": src_lang,
            "tgt_lang": tgt_lang, "segments": len(segs), "tm": stats,
            "calls": tr.calls, "model": tr.model, "provider": tr.provider,
            "elapsed_ms": tr.elapsed_ms, "usage": tr.usage,
            "tm_total": len(tm.entries)}


def tm_stats() -> dict:
    if _IMPORT_ERR:
        return {"entries": 0}
    try:
        tm = lqa_tm.TranslationMemory(_tm_path())
        return {"entries": len(tm.entries), "file": os.path.basename(_tm_path())}
    except Exception:
        return {"entries": 0}


# ---------------- 文档解析 / 元信息 ----------------
def parse_document(name: str, data_b64: str) -> dict:
    raw = (data_b64 or "").strip()
    if not raw:
        return {"ok": False, "error": "没有文件内容"}
    if "," in raw and raw[:40].lower().startswith("data:"):
        raw = raw.split(",", 1)[1]
    try:
        data = base64.b64decode(raw)
    except Exception:
        return {"ok": False, "error": "文件内容不是合法 base64"}
    if len(data) > 8 * 1024 * 1024:
        return {"ok": False, "error": "文件超过 8MB"}
    doc, err = docparse.parse_bytes(name or "upload.txt", data)
    if not doc:
        return {"ok": False, "error": err or "解析失败"}
    return {"ok": True, "title": doc.get("title") or name, "text": doc.get("text") or "",
            "chars": len(doc.get("text") or "")}


def meta() -> dict:
    d: Dict[str, object] = {"ok": not bool(_IMPORT_ERR)}
    if _IMPORT_ERR:
        d["error"] = _need()
        return d
    ocr_ok, ocr_backend = False, ""
    try:
        o = lqa_ocr.available()
        ocr_ok, ocr_backend = bool(o.get("ok")), str(o.get("backend") or o.get("reason") or "")
    except Exception:
        pass
    llm_st = llm.status()
    d.update({
        "version": getattr(lqa, "__version__", ""),
        "parsers": list(lqa_config.SUPPORTED),
        "ocr": {"available": ocr_ok, "backend": ocr_backend},
        "terms": tb_stats(),
        "tm": tm_stats(),
        "llm": {"available": bool(llm_st.get("available")),
                "model": llm_st.get("model", ""), "provider": llm_st.get("provider", ""),
                "byok_only": True},
        "rules": ["placeholder", "number", "glossary", "term_forbidden",
                  "term_ambiguous", "untranslated", "length", "punctuation", "misalign"],
    })
    return d

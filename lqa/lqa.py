"""LQA 质检：术语一致性、漏译、数字/单位、占位符、标点全半角。

设计取向：每条 finding 都要能指到「第几段、哪条规则、原文/译文是什么」，
否则等于没报。规则可单独关掉；结果不塞进正文，由调用方写进 tags 或报告。
"""
from __future__ import annotations

import csv
import io
import os
import re
from dataclasses import dataclass, asdict
from typing import Dict, Iterable, List, Optional, Sequence, Tuple

_PLACEHOLDER = re.compile(
    r"\{\{\s*\w+\s*\}\}|\{[A-Za-z_]\w*\}|%[sdif]|\$\{[^}]+\}|<[^/][^>]*>|\[\[?[A-Z_]+\]?\]"
)
_NUM = re.compile(r"\d+(?:[.,]\d+)*%?")
_CJK = r"\u4e00-\u9fff"
_PUNCT_HALF = re.compile(r"[%s][,;:?!]|[,;:?!][%s]" % (_CJK, _CJK))


@dataclass
class Finding:
    seg: int
    rule: str
    severity: str          # error / warn / info
    message: str
    src: str = ""
    tgt: str = ""

    def as_dict(self) -> dict:
        return asdict(self)


def split_segments(text: str) -> List[str]:
    """按空行/换行切段。表格行、字幕行都各自成段，便于对齐定位。"""
    t = (text or "").replace("\r\n", "\n").replace("\r", "\n")
    parts = re.split(r"\n\s*\n", t)
    out: List[str] = []
    for p in parts:
        p = p.strip()
        if not p:
            continue
        lines = [ln.strip() for ln in p.splitlines() if ln.strip()]
        if len(lines) == 1:
            out.append(lines[0])
        else:
            out.extend(lines)
    return out


def load_glossary(path: str) -> List[Tuple[str, str]]:
    """CSV：source,target（可带表头，可带第三列备注）。"""
    if not path or not os.path.exists(path):
        return []
    terms: List[Tuple[str, str]] = []
    with open(path, "r", encoding="utf-8-sig", newline="") as f:
        for row in csv.reader(f):
            if not row or len(row) < 2:
                continue
            a, b = row[0].strip(), row[1].strip()
            if not a or not b:
                continue
            if a.lower() in ("source", "src", "原文", "源语") and b.lower() in ("target", "tgt", "译文"):
                continue
            terms.append((a, b))
    return terms


def _nums(s: str) -> Dict[str, int]:
    out: Dict[str, int] = {}
    for m in _NUM.finditer(s):
        tok = m.group(0).replace(",", "")
        out[tok] = out.get(tok, 0) + 1
    return out


def _ph(s: str) -> List[str]:
    return sorted(x.strip() for x in _PLACEHOLDER.findall(s or ""))


def _latin_words(s: str) -> List[str]:
    return [w for w in re.findall(r"[A-Za-z][A-Za-z'-]+", s or "") if len(w) >= 3]


def _has_cjk(s: str) -> bool:
    return bool(re.search("[%s]" % _CJK, s or ""))


def check_pair(src: str, tgt: str, *, seg: int = 0,
               src_lang: str = "", tgt_lang: str = "",
               glossary: Sequence[Tuple[str, str]] = (),
               forbidden: Sequence[Tuple[str, str]] = (),
               ambiguous: Sequence[Tuple[str, str]] = ()) -> List[Finding]:
    """对一对（原文段, 译文段）跑全部规则。空译文直接报漏译。"""
    fs: List[Finding] = []
    s = (src or "").strip()
    t = (tgt or "").strip()
    if not s:
        return fs
    if not t:
        fs.append(Finding(seg, "empty_translation", "error", "译文为空（漏译）", s, t))
        return fs

    # 1) 占位符
    ps, pt = _ph(s), _ph(t)
    if ps != pt:
        missing = [x for x in ps if x not in pt]
        extra = [x for x in pt if x not in ps]
        msg = "占位符不一致"
        if missing:
            msg += "；缺 %s" % "、".join(sorted(set(missing)))
        if extra:
            msg += "；多出 %s" % "、".join(sorted(set(extra)))
        fs.append(Finding(seg, "placeholder", "error", msg, s, t))

    # 2) 数字/单位值（型号、金额、百分比、日期数字）
    ns, nt = _nums(s), _nums(t)
    if ns != nt:
        miss = [k for k in ns if nt.get(k, 0) < ns[k]]
        extra = [k for k in nt if ns.get(k, 0) < nt[k]]
        msg = "数字不一致"
        if miss:
            msg += "；原文有译文无 %s" % "、".join(miss[:8])
        if extra:
            msg += "；译文多出 %s" % "、".join(extra[:8])
        fs.append(Finding(seg, "number", "error", msg, s, t))

    # 3) 术语一致性（主表）
    for a, b in glossary:
        if a in s and b not in t:
            fs.append(Finding(seg, "glossary", "warn",
                              "术语「%s」应译为「%s」" % (a, b), s, t))
    # 3b) 禁用译法（客户已否掉的版本）
    for a, bad in forbidden:
        if a in s and bad in t:
            fs.append(Finding(seg, "term_forbidden", "error",
                              "术语「%s」用了禁用译法「%s」" % (a, bad), s, t))
    # 3c) 有歧义的术语：提醒人工确认，不判错
    for a, note in ambiguous:
        if a in s:
            fs.append(Finding(seg, "term_ambiguous", "info",
                              "术语「%s」有歧义：%s" % (a, note), s, t))

    # 4) 未翻译 / 源文照抄
    if _has_cjk(t) and not _has_cjk(s):
        ratio_cjk = len(re.findall("[%s]" % _CJK, t)) / (len(t) or 1)
        if ratio_cjk < 0.15:
            fs.append(Finding(seg, "untranslated", "error",
                              "译文几乎无中文（%d%%），疑似未翻译" % int(ratio_cjk * 100), s, t))
    else:
        sw = set(w.lower() for w in _latin_words(s))
        if len(sw) >= 4:
            tw = set(w.lower() for w in _latin_words(t))
            overlap = len(sw & tw) / len(sw)
            if overlap >= 0.7 and s.lower() != t.lower():
                fs.append(Finding(seg, "untranslated", "warn",
                                  "译文与原文重合 %.0f%%，疑似照抄" % (overlap * 100), s, t))
            if s.lower() == t.lower() and len(s) > 20:
                fs.append(Finding(seg, "untranslated", "warn", "译文与原文完全相同", s, t))

    # 5) 长度比（漏译/过译的粗筛）
    if len(s) >= 12:
        r = len(t) / max(1, len(s))
        if r < 0.22:
            fs.append(Finding(seg, "length", "warn",
                              "译文长度仅为原文的 %d%%，疑似漏译" % int(r * 100), s, t))
        elif r > 3.2:
            fs.append(Finding(seg, "length", "warn",
                              "译文长度是原文的 %.1f 倍，疑似多译" % r, s, t))

    # 6) 中文里的半角标点（术语表/英文缩写除外，只抓紧贴汉字的）
    if _has_cjk(t):
        m = _PUNCT_HALF.findall(t)
        if m:
            fs.append(Finding(seg, "punctuation", "info",
                              "中文段落夹了半角标点 %d 处（%s）" % (
                                  len(m), "".join(sorted(set(m)))[:12]), s, t))

    # 7) 术语表未命中但源文含术语的兜底：同一段内出现译文另一写法由主表覆盖
    return fs


def check_doc(src_text: str, tgt_text: str, *, src_lang: str = "",
              tgt_lang: str = "", glossary: Sequence[Tuple[str, str]] = (),
              forbidden: Sequence[Tuple[str, str]] = (),
              ambiguous: Sequence[Tuple[str, str]] = ()) -> List[Finding]:
    """整篇检查。段数对不上会单独报 misalign，但仍按 min(n) 逐段比对。"""
    ss = split_segments(src_text)
    ts = split_segments(tgt_text)
    out: List[Finding] = []
    if len(ss) != len(ts):
        out.append(Finding(-1, "misalign", "error",
                           "段落数不一致：原文 %d 段，译文 %d 段" % (len(ss), len(ts))))
    for i in range(min(len(ss), len(ts))):
        out.extend(check_pair(ss[i], ts[i], seg=i, src_lang=src_lang,
                              tgt_lang=tgt_lang, glossary=glossary,
                              forbidden=forbidden, ambiguous=ambiguous))
    return out


def summarize(findings: Iterable[Finding]) -> Dict[str, int]:
    d = {"error": 0, "warn": 0, "info": 0}
    for f in findings:
        d[f.severity] = d.get(f.severity, 0) + 1
    return d

"""版式还原：页眉页脚剥离 + 表格转 Markdown。

面向外贸文档里最常见的两类噪音：
  - 每页重复的页眉/页脚（公司名、文件编号、页码）——多页对比后剥掉；
  - 表格（报价单、术语对照、规格参数）——转成 GFM Markdown 表格，不被压成一团文字。

不依赖第三方包：docx 直接读 word/document.xml（段落与表格保序）；纯文本表格按制表符分列。
PDF 页眉页脚剥离在 extract 里对逐页文本调用 strip_headers_footers。
"""
from __future__ import annotations

import io
import re
import zipfile
import xml.etree.ElementTree as ET
from typing import List, Sequence, Tuple

_NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NUM = re.compile(r"\d+")
_HAS_WORD = re.compile(r"[^\W\d_]", re.UNICODE)


def _norm_line(s: str) -> str:
    s = re.sub(r"\s+", " ", (s or "").strip().lower())
    return _NUM.sub("#", s)


def strip_headers_footers(pages: Sequence[str], min_pages: int = 2,
                          repeat_ratio: float = 0.6,
                          window: int = 2) -> Tuple[List[str], List[str]]:
    """剥掉跨页重复的页眉/页脚。

    pages: 每页文本。只在每页开头/结尾各 window 行里找候选；
    归一化（小写、去空白、数字统一成 #）后，在足够多页出现的行判为页眉/页脚。
    返回 (清洗后的页列表, 被剥掉的原行)。
    """
    raw = [(p or "").splitlines() for p in pages]
    n = len(raw)
    if n < max(2, min_pages):
        return list(pages or []), []
    window = max(1, int(window))
    cand: List[set] = []
    for lines in raw:
        idx = set(range(min(window, len(lines))))
        idx |= set(range(max(0, len(lines) - window), len(lines)))
        cand.append(idx)
    counts: dict = {}
    for i, lines in enumerate(raw):
        seen = set()
        for j in cand[i]:
            key = _norm_line(lines[j])
            if len(key) < 2 or key in seen:
                continue
            seen.add(key)
            counts[key] = counts.get(key, 0) + 1
    need = max(int(min_pages), -(-(n * repeat_ratio) // 1))
    need = int(need)
    repeated = {k for k, v in counts.items()
                if v >= need and len(k) <= 120 and _HAS_WORD.search(k)}
    if not repeated:
        return list(pages or []), []
    removed: List[str] = []
    clean: List[str] = []
    for i, lines in enumerate(raw):
        kept: List[str] = []
        for j, ln in enumerate(lines):
            if j in cand[i] and _norm_line(ln) in repeated:
                s = ln.strip()
                if s and s not in removed:
                    removed.append(s)
                continue
            kept.append(ln)
        while kept and not kept[0].strip():
            kept.pop(0)
        while kept and not kept[-1].strip():
            kept.pop()
        clean.append("\n".join(kept))
    return clean, removed


def _cell(s) -> str:
    t = "" if s is None else str(s)
    t = re.sub(r"\s+", " ", t.replace("\r", " ").replace("\n", " ")).strip()
    return t.replace("|", "\\|")


def grid_to_markdown(rows: Sequence[Sequence[str]]) -> str:
    """二维表 → GFM Markdown 表格（对齐列数，转义竖线）。"""
    norm: List[List[str]] = []
    for r in rows or []:
        cells = [_cell(c) for c in (r or [])]
        if any(cells):
            norm.append(cells)
    if not norm:
        return ""
    ncol = max(len(r) for r in norm)
    for r in norm:
        if len(r) < ncol:
            r.extend([""] * (ncol - len(r)))
    lines = ["| " + " | ".join(norm[0]) + " |",
             "| " + " | ".join(["---"] * ncol) + " |"]
    for r in norm[1:]:
        lines.append("| " + " | ".join(r) + " |")
    return "\n".join(lines)


def tables_to_markdown(text: str) -> str:
    """把连续、等列数的制表符分隔行块转成 Markdown 表格；其余原样保留。"""
    lines = (text or "").splitlines()
    out: List[str] = []
    i, n = 0, len(lines)
    while i < n:
        if "\t" in lines[i]:
            block: List[List[str]] = []
            while i < n and "\t" in lines[i]:
                block.append(lines[i].split("\t"))
                i += 1
            widths = {len(r) for r in block}
            if len(block) >= 2 and len(widths) == 1 and min(widths) >= 2:
                out.append(grid_to_markdown(block))
            else:
                out.append("\n".join("\t".join(r) for r in block))
            continue
        out.append(lines[i])
        i += 1
    return "\n".join(out)


def docx_to_text(data: bytes) -> str:
    """docx 正文：段落与表格按文档顺序输出；表格转成 Markdown。"""
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    body = root.find(_NS_W + "body")
    if body is None:
        body = root
    out: List[str] = []
    for el in body:
        if el.tag == _NS_W + "p":
            s = "".join(t.text or "" for t in el.iter(_NS_W + "t")).strip()
            if s:
                out.append(s)
        elif el.tag == _NS_W + "tbl":
            rows: List[List[str]] = []
            for tr in el.findall(_NS_W + "tr"):
                cells: List[str] = []
                for tc in tr.findall(_NS_W + "tc"):
                    parts: List[str] = []
                    for p in tc.findall(_NS_W + "p"):
                        ps = "".join(t.text or "" for t in p.iter(_NS_W + "t")).strip()
                        if ps:
                            parts.append(ps)
                    cells.append(" ".join(parts))
                if cells:
                    rows.append(cells)
            md = grid_to_markdown(rows)
            if md:
                out.append(md)
    return "\n".join(out)

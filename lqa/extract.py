"""文档解析：把「各种文件」变成纯文本。

原则：
- 只用标准库也能跑（txt/md/html/csv/srt/vtt/docx/pptx/xlsx 全部内置解析）；
- PDF 交给可选包（pdfplumber / pypdf），没装就明确说「不支持」，不装作读到了；
- 解析失败不抛异常，返回 None + 原因，由上层记 skipped，不拖垮整批。
"""
from __future__ import annotations

import csv
import html as _html
import io
import json
import os
import re
import urllib.request
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from html.parser import HTMLParser
from typing import List, Optional, Tuple

from . import config
from . import layout
from . import ocr as ocr_mod

_NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NS_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"
IMAGES = ocr_mod.IMAGE_EXTS


@dataclass
class Doc:
    title: str = ""
    text: str = ""
    url: str = ""
    source: str = ""
    lang: str = ""
    level: str = "private"
    tags: List[str] = field(default_factory=list)
    published_at: str = ""
    ext: str = ""
    path: str = ""

    def as_dict(self) -> dict:
        d = {"title": self.title, "text": self.text, "level": self.level}
        if self.url:
            d["url"] = self.url
        if self.source:
            d["source"] = self.source
        if self.lang:
            d["lang"] = self.lang
        if self.tags:
            d["tags"] = self.tags
        if self.published_at:
            d["published_at"] = self.published_at
        return d


# --------------------------------------------------------------------------- #
# HTML
# --------------------------------------------------------------------------- #
class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._title = False
        self.title = ""
        self.parts: List[str] = []
        # 表格状态：<table> 内收集行/单元格，</table> 时输出 Markdown 表格
        self._table = 0
        self._rows: List[List[str]] = []
        self._row: Optional[List[str]] = None
        self._cell: Optional[List[str]] = None

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
            return
        if self._table:
            if tag == "tr":
                self._row = []
            elif tag in ("td", "th"):
                if self._row is None:
                    self._row = []
                self._cell = []
            elif tag in ("br", "p", "div") and self._cell is not None:
                self._cell.append(" ")
            return
        if tag == "table":
            self._table = 1
            self._rows = []
            self._row = None
            self._cell = None
            return
        if tag == "title":
            self._title = True
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
            return
        if self._table:
            if tag in ("td", "th") and self._row is not None:
                txt = " ".join("".join(self._cell or []).split())
                self._row.append(txt)
                self._cell = None
            elif tag == "tr":
                if self._row and any(c.strip() for c in self._row):
                    self._rows.append(self._row)
                self._row = None
            elif tag == "table":
                self._table = 0
                if self._rows:
                    from . import layout as _layout
                    md = _layout.grid_to_markdown(self._rows)
                    if md:
                        self.parts.append("\n" + md + "\n")
                self._rows = []
            return
        if tag == "title":
            self._title = False
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._table:
            if self._cell is not None:
                self._cell.append(data)
            return
        if self._title:
            self.title += data.strip()
            return
        s = data.strip()
        if s:
            self.parts.append(s)


def html_to_text(raw: str) -> Tuple[str, str]:
    p = _HTMLText()
    p.feed(raw)
    text = re.sub(r"[ \t]+\n", "\n", "".join(p.parts)).replace("\xa0", " ")
    text = re.sub(r"\n{3,}", "\n\n", text)
    lines = [ln.strip() for ln in text.splitlines()]
    return p.title.strip(), "\n".join(ln for ln in lines if ln)


# --------------------------------------------------------------------------- #
# Office（zip + xml，标准库直读）
# --------------------------------------------------------------------------- #
def _docx_text(data: bytes) -> str:
    """段落与表格按原顺序输出；表格转 Markdown（见 layout.docx_to_text）。"""
    return layout.docx_to_text(data)


def _pptx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        names = sorted((n for n in z.namelist()
                        if re.match(r"ppt/slides/slide\d+\.xml$", n)),
                       key=lambda n: int(re.findall(r"(\d+)", n)[-1]))
        chunks = []
        for n in names:
            root = ET.fromstring(z.read(n))
            lines = []
            for p in root.iter(_NS_A + "p"):
                s = "".join(t.text or "" for t in p.iter(_NS_A + "t"))
                if s.strip():
                    lines.append(s.strip())
            if lines:
                chunks.append("\n".join(lines))
    return "\n\n".join(chunks)


def _xlsx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        shared: List[str] = []
        if "xl/sharedStrings.xml" in z.namelist():
            root = ET.fromstring(z.read("xl/sharedStrings.xml"))
            for si in root:
                shared.append("".join(t.text or "" for t in si.iter()
                                      if t.tag.endswith("}t")))
        sheets = sorted((n for n in z.namelist()
                         if re.match(r"xl/worksheets/sheet\d+\.xml$", n)),
                        key=lambda n: int(re.findall(r"(\d+)", n)[-1]))
        rows_out = []
        for n in sheets:
            root = ET.fromstring(z.read(n))
            for row in root.iter():
                if not row.tag.endswith("}row"):
                    continue
                cells = []
                for c in row:
                    if not c.tag.endswith("}c"):
                        continue
                    t = c.get("t")
                    v = ""
                    if t == "inlineStr":
                        v = "".join(x.text or "" for x in c.iter()
                                    if x.tag.endswith("}t"))
                    else:
                        node = next((x for x in c if x.tag.endswith("}v")), None)
                        if node is not None and node.text:
                            v = node.text
                            if t == "s" and v.isdigit():
                                i = int(v)
                                v = shared[i] if i < len(shared) else ""
                    cells.append(v.strip())
                if any(cells):
                    rows_out.append("\t".join(cells))
    return "\n".join(rows_out)


# --------------------------------------------------------------------------- #
# 字幕
# --------------------------------------------------------------------------- #
def _subtitle_text(raw: str) -> str:
    out = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s:
            continue
        if s.startswith("WEBVTT") or s == "NOTE":
            continue
        if s.isdigit():
            continue
        if "-->" in s:
            continue
        s = re.sub(r"<[^>]+>", "", s)
        s = re.sub(r"\{\\[^}]*\}", "", s)
        if s.strip():
            out.append(s.strip())
    return "\n".join(out)


# --------------------------------------------------------------------------- #
# PDF（可选依赖）
# --------------------------------------------------------------------------- #
def _pdf_text(data: bytes) -> Optional[str]:
    pages: Optional[List[str]] = None
    try:
        import pdfplumber  # type: ignore
        with pdfplumber.open(io.BytesIO(data)) as pdf:
            pages = [(pg.extract_text() or "") for pg in pdf.pages]
    except ImportError:
        pages = None
    except Exception:
        return None
    if pages is None:
        try:
            from pypdf import PdfReader  # type: ignore
            r = PdfReader(io.BytesIO(data))
            pages = [(pg.extract_text() or "") for pg in r.pages]
        except ImportError:
            return None
        except Exception:
            return None
    if not pages:
        return None
    # 版式还原：跨页重复的页眉/页脚（公司名、文件号、页码）先剥掉
    cleaned, _removed = layout.strip_headers_footers(pages)
    return "\n\n".join(cleaned).strip()


# --------------------------------------------------------------------------- #
# 入口
# --------------------------------------------------------------------------- #
def extract_bytes(name: str, data: bytes) -> Tuple[Optional[Doc], str]:
    """返回 (Doc|None, 失败原因)。"""
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    title = name.rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    title = title[: -(len(ext) + 1)] if ext and title.lower().endswith("." + ext) else title
    text = ""
    if ext in IMAGES:
        r = ocr_mod.ocr_image(data)
        if not r.get("ok"):
            return None, "图片 OCR 未成功：%s" % r.get("reason", "")
        text = r.get("text", "")
    elif ext == "pdf":
        text = _pdf_text(data) or ""
        if len(text.strip()) < 20:
            r = ocr_mod.ocr_pdf(data)
            if r.get("ok") and r.get("text", "").strip():
                text = r["text"]
            elif not text.strip():
                return None, ("PDF 无可提取文字层，OCR 也未完成：%s（或需要可选包 "
                              "pdfplumber / pypdf）" % r.get("reason", ""))
        if not text:
            return None, "PDF 需要可选包 pdfplumber 或 pypdf（未安装或扫描件无文字层）"
    else:
        try:
            raw = data.decode("utf-8")
        except UnicodeDecodeError:
            try:
                raw = data.decode("gb18030")
            except UnicodeDecodeError:
                raw = data.decode("latin-1", "replace")
        if ext in ("html", "htm"):
            t, text = html_to_text(raw)
            title = t or title
        elif ext in ("md", "markdown", "txt"):
            text = raw
        elif ext == "csv":
            rows = list(csv.reader(io.StringIO(raw)))
            text = "\n".join("\t".join(c.strip() for c in r) for r in rows if any(r))
        elif ext == "json":
            try:
                obj = json.loads(raw)
            except ValueError:
                text = raw
            else:
                if isinstance(obj, list):
                    text = "\n".join(json.dumps(x, ensure_ascii=False) for x in obj)
                else:
                    text = str(obj.get("text") or obj.get("content") or json.dumps(obj, ensure_ascii=False))
        elif ext in ("srt", "vtt"):
            text = _subtitle_text(raw)
        elif ext == "docx":
            text = _docx_text(data)
        elif ext == "pptx":
            text = _pptx_text(data)
        elif ext == "xlsx":
            text = _xlsx_text(data)
        else:
            return None, "不支持的扩展名：.%s" % (ext or "?")
    text = text.strip()
    if not text:
        return None, "正文为空"
    return Doc(title=title.strip()[:200], text=text, source=title[:120], ext=ext, path=name), ""


def extract_file(path: str) -> Tuple[Optional[Doc], str]:
    try:
        with open(path, "rb") as f:
            data = f.read()
    except OSError as e:
        return None, "读取失败：%s" % e
    doc, why = extract_bytes(os.path.basename(path), data)
    if doc:
        doc.path = path
        if not doc.url:
            doc.url = "file://" + os.path.abspath(path).replace("\\", "/")
    return doc, why


def extract_url(url: str) -> Tuple[Optional[Doc], str]:
    req = urllib.request.Request(url, headers={"User-Agent": config.UA})
    try:
        with urllib.request.urlopen(req, timeout=config.TIMEOUT) as r:
            ctype = r.headers.get("Content-Type", "")
            data = r.read(5 * 1024 * 1024)
    except Exception as e:  # noqa: BLE001
        return None, "抓取失败：%s" % e
    host = url.split("/")[2] if url.count("/") >= 2 else url
    if "pdf" in ctype.lower() or url.lower().endswith(".pdf"):
        doc, why = extract_bytes(host + ".pdf", data)
    else:
        try:
            raw = data.decode("utf-8")
        except UnicodeDecodeError:
            raw = data.decode("gb18030", "replace")
        t, text = html_to_text(raw)
        doc = Doc(title=t or host, text=text) if text else None
        why = "" if doc else "页面无正文"
    if not doc:
        return None, why
    doc.url = url
    doc.source = host
    return doc, ""


def collect(paths: List[str]) -> Tuple[List[Doc], List[Tuple[str, str]]]:
    """路径可以是本地文件/目录或 http(s) 链接。返回 (docs, skipped[(位置, 原因)])。"""
    docs: List[Doc] = []
    skipped: List[Tuple[str, str]] = []
    for p in paths:
        if p.startswith("http://") or p.startswith("https://"):
            doc, why = extract_url(p)
            (docs.append(doc) if doc else skipped.append((p, why)))
        elif os.path.isdir(p):
            for root, _dirs, files in os.walk(p):
                if any(part.startswith(".") for part in root.split(os.sep)):
                    continue
                for fn in sorted(files):
                    full = os.path.join(root, fn)
                    doc, why = extract_file(full)
                    (docs.append(doc) if doc else skipped.append((full, why)))
        else:
            doc, why = extract_file(p)
            (docs.append(doc) if doc else skipped.append((p, why)))
    return docs, skipped


def clean_text(text: str) -> str:
    return _html.unescape(text).replace("\r\n", "\n").replace("\r", "\n").strip()

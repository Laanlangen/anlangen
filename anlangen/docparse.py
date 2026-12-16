"""通用文档解析：让主站自己也能「读到文件」，而不是只等插件推文本。

定位：面向大多数人的通用层——常见文档格式解析成归一化正文。
外贸本地化的「语言识别 → 翻译 → 术语库 → LQA」在另一个仓库做，不在这里。

零第三方依赖：txt/md/html/csv/json/srt/vtt/docx/pptx/xlsx 全部用标准库；
PDF 交给可选包 pdfplumber/pypdf，没装就如实说「需要可选包」，不假装读到了。
"""
from __future__ import annotations

import csv
import io
import json
import re
import zipfile
import xml.etree.ElementTree as ET
from html.parser import HTMLParser
from typing import Dict, List, Optional, Tuple

_NS_W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
_NS_A = "{http://schemas.openxmlformats.org/drawingml/2006/main}"

PLAIN = ("txt", "md", "markdown")
IMAGES = ("png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp")
SUPPORTED = ("txt", "md", "markdown", "html", "htm", "csv", "json", "srt", "vtt",
             "docx", "pptx", "xlsx", "pdf") + IMAGES
MAX_BYTES = 8 * 1024 * 1024


class _HTMLText(HTMLParser):
    SKIP = {"script", "style", "noscript", "svg"}
    BREAK = {"p", "div", "br", "li", "tr", "h1", "h2", "h3", "h4", "h5", "h6",
             "section", "article", "blockquote", "pre"}

    def __init__(self) -> None:
        super().__init__(convert_charrefs=True)
        self._skip = 0
        self._in_title = False
        self.title = ""
        self.parts: List[str] = []

    def handle_starttag(self, tag, attrs):
        if tag in self.SKIP:
            self._skip += 1
        elif tag == "title":
            self._in_title = True
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_endtag(self, tag):
        if tag in self.SKIP and self._skip:
            self._skip -= 1
        elif tag == "title":
            self._in_title = False
        elif tag in self.BREAK:
            self.parts.append("\n")

    def handle_data(self, data):
        if self._skip:
            return
        if self._in_title:
            self.title += data.strip()
            return
        s = data.strip()
        if s:
            self.parts.append(s)


def html_to_text(raw: str) -> Tuple[str, str]:
    p = _HTMLText()
    p.feed(raw)
    text = "".join(p.parts).replace("\xa0", " ")
    text = re.sub(r"[ \t]+\n", "\n", text)
    lines = [ln.strip() for ln in text.splitlines()]
    return p.title.strip(), "\n".join(ln for ln in lines if ln)


def _docx_text(data: bytes) -> str:
    with zipfile.ZipFile(io.BytesIO(data)) as z:
        root = ET.fromstring(z.read("word/document.xml"))
    out = []
    for p in root.iter(_NS_W + "p"):
        s = "".join(t.text or "" for t in p.iter(_NS_W + "t"))
        if s.strip():
            out.append(s.strip())
    return "\n".join(out)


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
        rows = []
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
                    rows.append("\t".join(cells))
    return "\n".join(rows)


def _subtitle_text(raw: str) -> str:
    out = []
    for ln in raw.splitlines():
        s = ln.strip()
        if not s or s == "WEBVTT" or s.isdigit() or "-->" in s:
            continue
        s = re.sub(r"<[^>]+>", "", s)
        s = re.sub(r"\{\\[^}]*\}", "", s).strip()
        if s:
            out.append(s)
    return "\n".join(out)


def _pdf_text(data: bytes) -> Optional[str]:
    for mod, fn in (("pdfplumber", "pdfplumber"), ("pypdf", "pypdf")):
        try:
            m = __import__(mod)
        except ImportError:
            continue
        try:
            if fn == "pdfplumber":
                with m.open(io.BytesIO(data)) as pdf:
                    return "\n\n".join((pg.extract_text() or "") for pg in pdf.pages).strip()
            r = m.PdfReader(io.BytesIO(data))
            return "\n\n".join((pg.extract_text() or "") for pg in r.pages).strip()
        except Exception:
            return None
    return None


def parse_bytes(name: str, data: bytes) -> Tuple[Optional[Dict], str]:
    """把一份文件解析成契约 v1 的文档字段；失败返回 (None, 原因)。"""
    if len(data) > MAX_BYTES:
        return None, "文件超过 %d MB 上限" % (MAX_BYTES // 1024 // 1024)
    base = (name or "未命名").rsplit("/", 1)[-1].rsplit("\\", 1)[-1]
    ext = base.rsplit(".", 1)[-1].lower() if "." in base else ""
    title = base[: -(len(ext) + 1)] if ext and base.lower().endswith("." + ext) else base
    ocr_info: Optional[Dict] = None
    if ext in IMAGES:
        from . import ocr as ocr_mod
        r = ocr_mod.ocr_image(data)
        if not r.get("ok"):
            return None, "图片 OCR 未成功：%s" % r.get("reason", "")
        text = r.get("text", "")
        ocr_info = {"backend": r.get("backend", ""), "chars": r.get("chars", len(text))}
    elif ext == "pdf":
        text = _pdf_text(data) or ""
        if len(text.strip()) < 20:
            from . import ocr as ocr_mod
            r = ocr_mod.ocr_pdf(data)
            if r.get("ok") and r.get("text", "").strip():
                text = r["text"]
                ocr_info = {"backend": r.get("backend", ""), "pages": r.get("pages", 0),
                            "chars": r.get("chars", len(text))}
            elif not text.strip():
                return None, ("PDF 无可提取文字层，OCR 也未完成：%s"
                              % r.get("reason", "未安装可选包 pdfplumber / pypdf"))
        if not text.strip():
            return None, "PDF 需要可选包 pdfplumber 或 pypdf（未安装或扫描件无文字层）"
    elif ext in SUPPORTED:
        if ext == "docx":
            text = _docx_text(data)
        elif ext == "pptx":
            text = _pptx_text(data)
        elif ext == "xlsx":
            text = _xlsx_text(data)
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
            elif ext in PLAIN:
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
                    elif isinstance(obj, dict):
                        text = str(obj.get("text") or obj.get("content")
                                   or json.dumps(obj, ensure_ascii=False))
                    else:
                        text = str(obj)
            elif ext in ("srt", "vtt"):
                text = _subtitle_text(raw)
            else:
                text = raw
    else:
        return None, "不支持的扩展名：.%s" % (ext or "?")
    text = (text or "").strip()
    if not text:
        return None, "正文为空"
    out = {"title": (title or base).strip()[:300], "text": text,
           "source": base[:120]}
    if ocr_info:
        out["ocr"] = ocr_info
    return out, ""

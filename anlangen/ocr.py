"""扫描件 OCR：图片 / 无文字层 PDF → 文本。可选后端，不在本机就如实说。

后端（按优先级）：
  1. RapidOCR（`pip install rapidocr_onnxruntime`）——本地跑，不依赖外部程序
  2. Tesseract CLI（`tesseract` 在 PATH，或 ANLANGEN_TESSERACT 指定可执行文件）
PDF 光栅化需要 `pypdfium2`（+ Pillow 存中间 PNG）；没装就明说，不假装读到了图。

环境变量：
  ANLANGEN_TESSERACT      tesseract 可执行文件路径
  ANLANGEN_OCR_LANG       语言包（默认 chi_sim+eng）
  ANLANGEN_OCR_MAX_PAGES  PDF 最多 OCR 多少页（默认 20）
"""
from __future__ import annotations

import io
import os
import shutil
import subprocess
import sys
import tempfile
from typing import Dict, List, Optional

MAGIC = (
    (b"\x89PNG\r\n\x1a\n", ".png"),
    (b"\xff\xd8\xff", ".jpg"),
    (b"GIF87a", ".gif"),
    (b"GIF89a", ".gif"),
    (b"BM", ".bmp"),
    (b"II*\x00", ".tif"),
    (b"MM\x00*", ".tif"),
)
IMAGE_EXTS = ("png", "jpg", "jpeg", "bmp", "tif", "tiff", "webp")


def _suffix(data: bytes) -> str:
    for magic, ext in MAGIC:
        if data.startswith(magic):
            return ext
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return ".webp"
    return ".png"


def _lang(lang: str = "") -> str:
    return (lang or os.environ.get("ANLANGEN_OCR_LANG", "chi_sim+eng")).strip() or "chi_sim+eng"


def _find_tesseract() -> str:
    env = os.environ.get("ANLANGEN_TESSERACT", "").strip()
    if env and os.path.isfile(env):
        return env
    return shutil.which("tesseract") or ""


def _has_rapid() -> bool:
    try:
        __import__("rapidocr_onnxruntime")
        return True
    except Exception:  # noqa: BLE001
        return False


def _has_pdfium() -> bool:
    try:
        __import__("pypdfium2")
        __import__("PIL")
        return True
    except Exception:  # noqa: BLE001
        return False


def available() -> Dict:
    """当前机器可用的 OCR 能力。"""
    backends: List[str] = []
    if _has_rapid():
        backends.append("rapidocr")
    if _find_tesseract():
        backends.append("tesseract")
    return {"ok": bool(backends), "backends": backends,
            "pdf": bool(backends) and _has_pdfium(),
            "reason": "" if backends else
            "本机没有 OCR 后端（可装 rapidocr_onnxruntime，或安装 tesseract 并保证在 PATH）"}


def _clean(text: str) -> str:
    lines = [ln.rstrip() for ln in (text or "").replace("\r\n", "\n").replace("\r", "\n").split("\n")]
    out: List[str] = []
    blank = False
    for ln in lines:
        if ln.strip():
            out.append(ln.strip())
            blank = False
        elif out and not blank:
            out.append("")
            blank = True
    return "\n".join(out).strip()


def _ocr_rapid(data: bytes, suffix: str) -> Optional[Dict]:
    try:
        from rapidocr_onnxruntime import RapidOCR  # type: ignore
    except Exception:  # noqa: BLE001
        return None
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(prefix="anlangen_ocr_", suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        engine = RapidOCR()
        result, _elapse = engine(tmp)
        lines = []
        for row in result or []:
            if len(row) >= 2 and str(row[1]).strip():
                lines.append(str(row[1]).strip())
        return {"ok": True, "text": "\n".join(lines), "backend": "rapidocr", "reason": ""}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "backend": "rapidocr", "reason": "RapidOCR 失败：%s" % e}
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def _ocr_tesseract(data: bytes, suffix: str, lang: str) -> Dict:
    exe = _find_tesseract()
    if not exe:
        return {"ok": False, "text": "", "backend": "tesseract",
                "reason": "未找到 tesseract（PATH 或 ANLANGEN_TESSERACT）"}
    tmp = ""
    try:
        fd, tmp = tempfile.mkstemp(prefix="anlangen_ocr_", suffix=suffix)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        args = [exe, tmp, "stdout", "-l", _lang(lang), "--psm", "3"]
        kwargs: Dict = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": 90}
        if os.name == "nt":
            kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(args, **kwargs)
        text = (proc.stdout or b"").decode("utf-8", "ignore")
        if proc.returncode != 0 and not text.strip():
            err = (proc.stderr or b"").decode("utf-8", "ignore").strip().splitlines()
            return {"ok": False, "text": "", "backend": "tesseract",
                    "reason": "tesseract 失败：%s" % (err[-1][:160] if err else proc.returncode)}
        return {"ok": True, "text": text, "backend": "tesseract", "reason": ""}
    except subprocess.TimeoutExpired:
        return {"ok": False, "text": "", "backend": "tesseract", "reason": "tesseract 超时"}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "backend": "tesseract", "reason": "tesseract 失败：%s" % e}
    finally:
        if tmp:
            try:
                os.unlink(tmp)
            except OSError:
                pass


def ocr_image(data: bytes, lang: str = "") -> Dict:
    """图片字节 → 文本。返回 {ok, text, backend, chars, reason}；失败不抛异常。"""
    if not data:
        return {"ok": False, "text": "", "backend": "", "chars": 0, "reason": "图片为空"}
    suffix = _suffix(data)
    errs: List[str] = []
    r = _ocr_rapid(data, suffix)
    if r and r.get("ok") and r.get("text", "").strip():
        r["text"] = _clean(r["text"])
        r["chars"] = len(r["text"])
        return r
    if r and r.get("reason"):
        errs.append(r["reason"])
    t = _ocr_tesseract(data, suffix, lang)
    if t.get("ok") and t.get("text", "").strip():
        t["text"] = _clean(t["text"])
        t["chars"] = len(t["text"])
        return t
    if t.get("reason"):
        errs.append(t["reason"])
    a = available()
    if not a["ok"]:
        errs.append(a["reason"])
    return {"ok": False, "text": "", "backend": "", "chars": 0,
            "reason": "；".join(errs) or "OCR 未识别出文字"}


def _pdf_pages_png(data: bytes, max_pages: int) -> List[bytes]:
    import pypdfium2 as pdfium  # type: ignore
    pdf = pdfium.PdfDocument(data)
    out: List[bytes] = []
    try:
        n = min(len(pdf), max_pages)
        for i in range(n):
            page = pdf[i]
            bitmap = page.render(scale=2.0)
            img = bitmap.to_pil()
            buf = io.BytesIO()
            img.save(buf, "PNG")
            out.append(buf.getvalue())
    finally:
        try:
            pdf.close()
        except Exception:  # noqa: BLE001
            pass
    return out


def ocr_pdf(data: bytes, lang: str = "", max_pages: int = 0) -> Dict:
    """扫描版 PDF → 逐页光栅化后 OCR。返回 {ok, text, backend, pages, chars, reason}。"""
    if not available()["ok"]:
        return {"ok": False, "text": "", "backend": "", "pages": 0, "chars": 0,
                "reason": available()["reason"]}
    if not _has_pdfium():
        return {"ok": False, "text": "", "backend": "", "pages": 0, "chars": 0,
                "reason": "PDF 扫描件 OCR 需先装 pypdfium2 与 Pillow（用于逐页转图）"}
    try:
        max_pages = int(max_pages or os.environ.get("ANLANGEN_OCR_MAX_PAGES", "20") or 20)
    except ValueError:
        max_pages = 20
    try:
        pages_png = _pdf_pages_png(data, max(1, max_pages))
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "text": "", "backend": "", "pages": 0, "chars": 0,
                "reason": "PDF 转图失败：%s" % e}
    texts: List[str] = []
    backend = ""
    for png in pages_png:
        r = ocr_image(png, lang=lang)
        if r.get("ok") and r.get("text", "").strip():
            texts.append(r["text"])
            backend = r.get("backend") or backend
    text = "\n\n".join(texts).strip()
    if not text:
        return {"ok": False, "text": "", "backend": backend, "pages": len(pages_png), "chars": 0,
                "reason": "PDF 各页均未识别出文字"}
    return {"ok": True, "text": text, "backend": backend, "pages": len(pages_png),
            "chars": len(text), "reason": ""}

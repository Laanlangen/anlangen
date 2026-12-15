#!/usr/bin/env python3
"""把本地文件/文件夹通过 /api/library/upload 推进主站文档库（主站自己解析）。

  python tools/import_docs.py ./客户文件 --token anl_xxx --tags 客户:ACME,巴西
  python tools/import_docs.py a.pdf b.docx --endpoint http://127.0.0.1:8771 --level private

令牌可用 --token 或环境变量 ANLANGEN_TOKEN。只上传不翻译；翻译/LQA 在 anlangen-lqa。
"""
from __future__ import annotations

import argparse
import base64
import json
import os
import sys
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
from anlangen import docparse  # noqa: E402

UA = "anlangen-import/0.1"


def gather(paths):
    out = []
    for p in paths:
        if os.path.isdir(p):
            for base, dirs, files in os.walk(p):
                dirs[:] = [d for d in dirs if not d.startswith(".")]
                for fn in sorted(files):
                    full = os.path.join(base, fn)
                    ext = fn.rsplit(".", 1)[-1].lower() if "." in fn else ""
                    out.append((full, ext))
        else:
            ext = p.rsplit(".", 1)[-1].lower() if "." in p else ""
            out.append((p, ext))
    return out


def post(endpoint, token, files, level, tags, source, timeout=60):
    payload = {"files": files, "level": level}
    if tags:
        payload["tags"] = tags
    if source:
        payload["source"] = source
    req = urllib.request.Request(
        endpoint.rstrip("/") + "/api/library/upload",
        data=json.dumps(payload).encode("utf-8"), method="POST",
        headers={"Content-Type": "application/json", "X-Anlangen-Admin": token,
                 "User-Agent": UA})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def main(argv=None):
    ap = argparse.ArgumentParser(description="主站通用文档解析入库")
    ap.add_argument("paths", nargs="+")
    ap.add_argument("--endpoint", default=os.environ.get("ANLANGEN_ENDPOINT",
                                                       "http://127.0.0.1:8771"))
    ap.add_argument("--token", default=os.environ.get("ANLANGEN_TOKEN", ""))
    ap.add_argument("--level", default="private", choices=["private", "shared"])
    ap.add_argument("--tags", default="")
    ap.add_argument("--source", default="")
    ap.add_argument("--batch", type=int, default=20, help="每批文件数（建议 20，单文件最大 8MB）")
    a = ap.parse_args(argv)
    if not a.token:
        print("缺少令牌：--token 或 ANLANGEN_TOKEN", file=sys.stderr)
        return 2
    total = {"added": 0, "updated": 0, "skipped": 0, "parsed": 0, "skipped_files": []}
    batch, n = [], 0
    for full, ext in gather(a.paths):
        if ext not in docparse.SUPPORTED:
            total["skipped_files"].append({"name": os.path.basename(full),
                                           "why": "不支持的扩展名：.%s" % (ext or "?")})
            continue
        try:
            with open(full, "rb") as f:
                data = f.read()
        except OSError as e:
            total["skipped_files"].append({"name": os.path.basename(full),
                                           "why": "读取失败：%s" % e})
            continue
        batch.append({"name": os.path.basename(full),
                      "data": base64.b64encode(data).decode("ascii")})
        if len(batch) >= a.batch:
            r = post(a.endpoint, a.token, batch, a.level, a.tags, a.source)
            total.update({k: total[k] + int(r.get(k) or 0)
                          for k in ("added", "updated", "skipped", "parsed")})
            total["skipped_files"] += r.get("skipped_files") or []
            n += len(batch)
            print("· 已传 %d 个（新增 %s / 更新 %s / 跳过 %s）" % (
                n, r.get("added"), r.get("updated"), r.get("skipped")), file=sys.stderr)
            batch = []
    if batch:
        r = post(a.endpoint, a.token, batch, a.level, a.tags, a.source)
        total.update({k: total[k] + int(r.get(k) or 0)
                      for k in ("added", "updated", "skipped", "parsed")})
        total["skipped_files"] += r.get("skipped_files") or []
    print(json.dumps({"ok": True, **total}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        print("主站返回 %d：%s" % (e.code, body), file=sys.stderr)
        raise SystemExit(3)
    except urllib.error.URLError as e:
        print("连不上主站：%s" % e, file=sys.stderr)
        raise SystemExit(3)

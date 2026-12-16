"""anlangen 桌面版更新器（安装包根目录，升级时不替换）。

用法：
  更新.bat                      从 GitHub 拉最新 main，装到 app/，保留 data/
  python updater.py --check     只看有没有新版，不下载不替换
  python updater.py --zip X.zip 离线更新：用本地 zip 包（仓库 zip 或 app 目录压缩包都行）

数据安全：只替换 app/，data/ 是用户数据，更新前后都不动；替换失败自动回滚。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
import tempfile
import time
import urllib.error
import urllib.request
import zipfile

BASE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(BASE, "app")
DATA = os.path.join(BASE, "data")
VER = os.path.join(BASE, "version.json")
DEFAULT_REPO = "Laanlangen/anlangen"
DEFAULT_BRANCH = "main"
UA = "anlangen-updater/1.0 (+https://github.com/Laanlangen/anlangen)"
_SKIP_SEED = {"id_secret.txt", "admin_token.txt", "token_ledger.jsonl",
              "store.db", "store.db-wal", "store.db-shm", "report.md",
              "enterprise_audit.jsonl"}


def load_ver() -> dict:
    try:
        with open(VER, encoding="utf-8") as f:
            return json.load(f)
    except Exception:
        return {}


def save_ver(d: dict) -> None:
    with open(VER, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=2)


def _get(url: str, timeout: float = 20.0):
    req = urllib.request.Request(url, headers={"User-Agent": UA, "Accept": "*/*"})
    return urllib.request.urlopen(req, timeout=timeout)


def remote_sha(repo: str, branch: str) -> tuple:
    url = "https://api.github.com/repos/%s/commits/%s" % (repo, branch)
    with _get(url) as r:
        obj = json.loads(r.read().decode("utf-8"))
    sha = obj.get("sha", "")
    msg = ((obj.get("commit") or {}).get("message") or "").splitlines()[0]
    date = (((obj.get("commit") or {}).get("committer") or {}).get("date") or "")
    if not sha:
        raise RuntimeError("GitHub 没有返回提交号")
    return sha, msg, date


def _valid_app(root: str) -> bool:
    return (os.path.isfile(os.path.join(root, "server.py"))
            and os.path.isdir(os.path.join(root, "anlangen"))
            and os.path.isfile(os.path.join(root, "web", "index.html")))


def extract_app(zip_path: str, work: str) -> str:
    with zipfile.ZipFile(zip_path) as z:
        names = z.namelist()
        bad = [n for n in names if n.startswith("/") or ".." in n.replace("\\", "/").split("/")]
        if bad:
            raise RuntimeError("压缩包路径不安全，已拒绝：%s" % bad[0])
        z.extractall(work)
    # 仓库 zip 解压后多一层顶级目录；直接压 app/ 内容则没有
    if _valid_app(work):
        return work
    for name in sorted(os.listdir(work)):
        sub = os.path.join(work, name)
        if os.path.isdir(sub) and _valid_app(sub):
            return sub
    raise RuntimeError("压缩包里没找到 app（缺少 server.py / anlangen / web）")


def seed_data() -> int:
    src = os.path.join(APP, "data")
    if not os.path.isdir(src):
        return 0
    n = 0
    for root, dirs, files in os.walk(src):
        dirs[:] = [d for d in dirs if d not in ("__pycache__", "brain")]
        rel = os.path.relpath(root, src)
        dst_dir = DATA if rel == "." else os.path.join(DATA, rel)
        os.makedirs(dst_dir, exist_ok=True)
        for fn in files:
            if fn in _SKIP_SEED or fn.endswith((".db", ".db-wal", ".db-shm", ".pyc")):
                continue
            dst = os.path.join(dst_dir, fn)
            if not os.path.exists(dst):
                shutil.copy2(os.path.join(root, fn), dst)
                n += 1
    return n


def swap_in(new_app: str) -> None:
    old = os.path.join(BASE, "app.old")
    if os.path.exists(old):
        shutil.rmtree(old, ignore_errors=True)
    if os.path.exists(APP):
        os.rename(APP, old)
    try:
        shutil.move(new_app, APP)
    except Exception:
        if not os.path.exists(APP) and os.path.exists(old):
            os.rename(old, APP)
        raise
    shutil.rmtree(old, ignore_errors=True)
    # 旧 app 里残留的 pyc 不影响；顺手清掉新 app 的缓存
    for root, dirs, _ in os.walk(APP):
        for d in list(dirs):
            if d == "__pycache__":
                shutil.rmtree(os.path.join(root, d), ignore_errors=True)
                dirs.remove(d)


def apply_zip(zip_path: str, commit: str = "", msg: str = "") -> None:
    work = tempfile.mkdtemp(prefix="anlangen-upd-")
    try:
        new_app = extract_app(zip_path, work)
        if not _valid_app(new_app):
            raise RuntimeError("更新包校验失败")
        swap_in(new_app)
    finally:
        shutil.rmtree(work, ignore_errors=True)
    seeded = seed_data()
    v = load_ver()
    v.update({"version": v.get("version", ""), "commit": commit or "local-zip",
              "updated": time.strftime("%Y-%m-%d %H:%M:%S"), "message": msg[:200]})
    save_ver(v)
    print("已更新到 commit %s%s" % ((commit or "本地包")[:10], "，补充默认样例 %d 个" % seeded if seeded else ""))


def main() -> int:
    ap = argparse.ArgumentParser(description="anlangen 桌面版更新器")
    ap.add_argument("--check", action="store_true", help="只检查，不更新")
    ap.add_argument("--zip", default="", help="离线更新：本地 zip 包")
    ap.add_argument("--repo", default="", help="GitHub 仓库，如 owner/repo")
    ap.add_argument("--branch", default="", help="分支")
    a = ap.parse_args()
    v = load_ver()
    repo = a.repo or v.get("repo") or DEFAULT_REPO
    branch = a.branch or v.get("branch") or DEFAULT_BRANCH

    if a.zip:
        if not os.path.isfile(a.zip):
            print("找不到更新包：%s" % a.zip)
            return 2
        try:
            apply_zip(a.zip)
        except Exception as e:
            print("更新失败：%s" % e)
            return 1
        print("请重新双击「启动工作台.bat」。")
        return 0

    print("当前安装：%s（commit %s）" % (v.get("built") or "未知", (v.get("commit") or "未知")[:10]))
    print("检查更新：%s @ %s ..." % (repo, branch))
    try:
        sha, msg, date = remote_sha(repo, branch)
    except (urllib.error.URLError, OSError, RuntimeError) as e:
        print("连不上更新服务器（%s）。" % e)
        print("可以稍后重试，或让别人把更新包传给你后运行：python updater.py --zip 更新包.zip")
        return 1
    print("最新版本：commit %s  %s  %s" % (sha[:10], (date or "")[:10], msg))
    if sha == v.get("commit"):
        print("已经是最新，无需更新。")
        return 0
    if a.check:
        print("有新版可更新：运行「更新.bat」即可（只换程序，data/ 数据保留）。")
        return 0
    url = "https://codeload.github.com/%s/zip/%s" % (repo, sha)
    tmp = tempfile.mkdtemp(prefix="anlangen-dl-")
    zp = os.path.join(tmp, "update.zip")
    try:
        print("下载新版本 ...")
        with _get(url, timeout=120.0) as r, open(zp, "wb") as f:
            shutil.copyfileobj(r, f)
        print("下载完成 %.1f KB，正在替换 app/（保留 data/）..." % (os.path.getsize(zp) / 1024.0))
        apply_zip(zp, commit=sha, msg=msg)
    except Exception as e:
        print("更新失败，原版本保持不变：%s" % e)
        return 1
    finally:
        shutil.rmtree(tmp, ignore_errors=True)
    print("请重新双击「启动工作台.bat」。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

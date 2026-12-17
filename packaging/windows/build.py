"""打 Windows 桌面安装包：内嵌 Python 运行时 + 源码 + 启动/更新脚本。

用法：python packaging/windows/build.py [--out 输出目录] [--no-zip] [--runtime-zip 本地运行时zip]
产物：<out>/anlangen-win64/ 目录 + <out>/anlangen-win64-<日期>.zip

更新机制：app/ 是纯源码，更新时只替换 app/；data/ 放包外持久保存；launch.py / updater.py
在包根目录，升级时不替换。所以更新只需换源码，不用重打安装包。
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import subprocess
import sys
import time
import urllib.request
import zipfile

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
PY_VER = "3.13.12"
RUNTIME_URL = "https://www.python.org/ftp/python/%s/python-%s-embed-amd64.zip" % (PY_VER, PY_VER)
ROOT_NAME = "anlangen-win64"

APP_FILES = ["server.py", "README.md", "LICENSE", "requirements.txt",
             "requirements-optional.txt"]
APP_DIRS = ["anlangen", "lqa", "web", "tools"]
SEED_FILES = ["categories.json", "demo_sources.json", "demo_report.md",
              "sites_seed.json", "sites_seed_cn.json", "site_health.json"]
SEED_DIRS = ["sources"]


def log(msg: str) -> None:
    print("[build] " + msg, flush=True)


def copytree_clean(src: str, dst: str) -> None:
    def _ignore(_d, names):
        return [n for n in names if n in ("__pycache__", ".pytest_cache") or n.endswith(".pyc")]
    shutil.copytree(src, dst, ignore=_ignore)


def get_runtime(cache_dir: str, local_zip: str = "") -> str:
    os.makedirs(cache_dir, exist_ok=True)
    zp = local_zip or os.path.join(cache_dir, "python-%s-embed-amd64.zip" % PY_VER)
    if not os.path.isfile(zp) or os.path.getsize(zp) < 1_000_000:
        log("下载 Python 嵌入式运行时 %s ..." % PY_VER)
        req = urllib.request.Request(RUNTIME_URL, headers={"User-Agent": "anlangen-build"})
        with urllib.request.urlopen(req, timeout=120) as r, open(zp + ".part", "wb") as f:
            shutil.copyfileobj(r, f)
        os.replace(zp + ".part", zp)
    return zp


def git_commit() -> str:
    try:
        return subprocess.check_output(["git", "-C", REPO, "rev-parse", "HEAD"], text=True).strip()
    except Exception:
        return ""


def build(out_dir: str, no_zip: bool = False, runtime_zip: str = "") -> str:
    pkg = os.path.join(out_dir, ROOT_NAME)
    if os.path.isdir(pkg):
        shutil.rmtree(pkg)
    os.makedirs(pkg, exist_ok=True)

    # 1) runtime
    rt_zip = get_runtime(os.path.join(HERE, ".cache"), runtime_zip)
    rt = os.path.join(pkg, "runtime")
    with zipfile.ZipFile(rt_zip) as z:
        z.extractall(rt)
    pth = os.path.join(rt, "python313._pth")
    if os.path.exists(pth):
        # 保留标准库路径；桌面版不需要 site-packages
        with open(pth, "w", encoding="utf-8") as f:
            f.write("python313.zip\n.\n")
    log("运行时就绪：%s" % rt)

    # 2) app
    app = os.path.join(pkg, "app")
    os.makedirs(app, exist_ok=True)
    for fn in APP_FILES:
        src = os.path.join(REPO, fn)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(app, fn))
    for dn in APP_DIRS:
        copytree_clean(os.path.join(REPO, dn), os.path.join(app, dn))
    # 部分工具脚本从仓库根读取，保持相对结构即可（tools 在 app/ 下与仓库一致）
    seed_dst = os.path.join(app, "data")
    os.makedirs(seed_dst, exist_ok=True)
    for fn in SEED_FILES:
        src = os.path.join(REPO, "data", fn)
        if os.path.isfile(src):
            shutil.copy2(src, os.path.join(seed_dst, fn))
    for dn in SEED_DIRS:
        src = os.path.join(REPO, "data", dn)
        if os.path.isdir(src):
            copytree_clean(src, os.path.join(seed_dst, dn))
    log("app 就绪：%s" % app)

    # 3) 根目录脚本
    for fn in ("launch.py", "updater.py", "启动工作台.bat", "更新.bat"):
        shutil.copy2(os.path.join(HERE, fn), os.path.join(pkg, fn))

    try:
        version = subprocess.check_output(
            [sys.executable, "-c",
             "import sys;sys.path.insert(0,r'%s');import anlangen;print(anlangen.__version__)" % REPO],
            text=True).strip()
    except Exception:
        version = "0.1.0"
    ver = {"version": version, "commit": git_commit(), "built": time.strftime("%Y-%m-%d %H:%M:%S"),
           "repo": "Laanlangen/anlangen", "branch": "main"}
    with open(os.path.join(pkg, "version.json"), "w", encoding="utf-8") as f:
        json.dump(ver, f, ensure_ascii=False, indent=2)

    # 4) 说明
    readme = (
        "anlangen 桌面版（Windows 64 位）\n"
        "================================\n\n"
        "启动：双击「启动工作台.bat」，浏览器会自动打开工作台（本机自动登录，仅监听 127.0.0.1）。\n"
        "两个功能在同一份包、同一个服务里：\n"
        "  · 企业大脑 /brain      —— 收文抽取、复核学习、分类/关键句、蓝区脱敏外发（一至四期）\n"
        "  · 本地化质检 /lqa      —— 外文文档翻译质检：占位符/数字/术语/禁用译法/漏译/长度/标点/段错位，\n"
        "                            带术语库（按客户分组）与翻译记忆，可直接贴原文译文或上传文件\n"
        "停止：关掉黑色窗口即可。\n\n"
        "更新：先关掉工作台，再双击「更新.bat」，它会从 GitHub 拉最新版本，只替换 app/，\n"
        "      data/ 里的数据（企业、单证、学习记录）不会动。连不上外网时，\n"
        "      可运行：runtime\\python.exe updater.py --zip 更新包.zip\n"
        "      只看有没有新版：runtime\\python.exe updater.py --check\n\n"
        "数据：都在本目录 data/ 下，复制走即可备份/迁移。\n"
        "模型：默认不配置大模型也能跑；要接模型，在工作台页面里填自己的 Key（只存在当前浏览器会话），\n"
        "      或设置用户环境变量 ANLANGEN_LLM_KEY。安装包里不带任何 Key。\n"
    )
    with open(os.path.join(pkg, "使用说明.txt"), "w", encoding="utf-8") as f:
        f.write(readme)

    if no_zip:
        return pkg
    stamp = time.strftime("%Y%m%d")
    zpath = os.path.join(out_dir, "%s-%s.zip" % (ROOT_NAME, stamp))
    if os.path.exists(zpath):
        os.remove(zpath)
    with zipfile.ZipFile(zpath, "w", zipfile.ZIP_DEFLATED, compresslevel=6) as z:
        for root, _dirs, files in os.walk(pkg):
            for fn in files:
                full = os.path.join(root, fn)
                arc = os.path.join(ROOT_NAME, os.path.relpath(full, pkg))
                z.write(full, arc)
    log("zip 完成：%s（%.1f MB）" % (zpath, os.path.getsize(zpath) / 1024.0 / 1024.0))
    return pkg


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=os.path.join(os.path.dirname(REPO), "安装包"))
    ap.add_argument("--no-zip", action="store_true")
    ap.add_argument("--runtime-zip", default="")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    build(a.out, a.no_zip, a.runtime_zip)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

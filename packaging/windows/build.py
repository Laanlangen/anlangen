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
        "anlangen 桌面版（Windows 64 位）使用说明\n"
        "========================================\n\n"
        "一、启动\n"
        "  双击「启动工作台.bat」。黑色窗口不要关（关掉即停止）；浏览器会自动打开 企业大脑：\n"
        "    http://127.0.0.1:<端口>/brain?token=...   （本机自动登录，令牌存在 data/desktop_token.txt）\n"
        "  本地化质检直接打开：\n"
        "    http://127.0.0.1:<端口>/lqa                 （不需要令牌）\n"
        "  只监听 127.0.0.1，同局域网其他机器访问不到；端口被占会自动往后找。\n\n"
        "二、两个功能（同一服务、同一份包）\n"
        "  企业大脑 /brain：上传/粘贴文件抽取字段与复核、整单采用即弱确认学习、分类与关键句、\n"
        "                  脱敏预览与逐次授权外发、外发台账与零外发证明。\n"
        "  本地化质检 /lqa：原文+译文逐段质检（占位符、数字/单位、术语、禁用译法、歧义术语、\n"
        "                  漏译/照抄、长度异常、半角标点、段落错位）；支持上传 txt/docx/pdf 等\n"
        "                  解析原文；术语库按客户分组隔离；翻译记忆只重译改动的段落；\n"
        "                  可选「翻译并质检」（用服务端配置的模型或页面里填的 Key）。\n\n"
        "三、更新（保留数据）\n"
        "  先关掉工作台，再双击「更新.bat」：从 GitHub 拉最新 main，只替换 app/，data/ 不动，\n"
        "  替换失败会自动回滚。\n"
        "  离线更新：runtime\\python.exe updater.py --zip 更新包.zip\n"
        "  只检查不更新：runtime\\python.exe updater.py --check\n"
        "  更新后重新双击「启动工作台.bat」。\n\n"
        "四、数据与 Key\n"
        "  data/ 是数据目录（单证、企业大脑库、术语库 data/lqa/terms.json、翻译记忆、令牌），\n"
        "  整个目录复制走即可备份/迁移；更新程序不会碰它。\n"
        "  安装包内不带任何模型 Key 或历史数据。默认可离线质检；需要模型时，在 /lqa 页面填 Key\n"
        "  （只留在当前浏览器会话）或设置用户环境变量 ANLANGEN_LLM_KEY。\n\n"
        "五、目录\n"
        "  启动工作台.bat / 更新.bat / 使用说明.txt\n"
        "  app/      程序源码（更新时整体替换）\n"
        "  data/     运行数据（首次启动自动生成，更新不动）\n"
        "  runtime/  内嵌 Python 3.13 运行时，无需另外安装 Python\n"
        "  launch.py / updater.py  启动器与更新器（升级时不替换）\n"
        "  version.json  当前版本与对应 GitHub 提交\n"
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

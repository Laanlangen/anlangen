"""anlangen 桌面版启动器（安装包根目录，升级时不替换）。

职责：
  1. 把 app/data 里的默认样例（分类目录、信源、网站库）补进持久数据目录 data/，已有文件绝不覆盖；
  2. 只监听 127.0.0.1，端口被占就自动往后找；
  3. 等服务起来后自动打开浏览器到工作台；
  4. 前台运行服务，关掉这个窗口即停止。
"""
from __future__ import annotations

import os
import shutil
import socket
import subprocess
import sys
import threading
import time
import webbrowser

BASE = os.path.dirname(os.path.abspath(__file__))
APP = os.path.join(BASE, "app")
DATA = os.path.join(BASE, "data")

# 这些是每台机器自己的运行时文件，不能从安装包里的样例数据复制
_SKIP_SEED = {"id_secret.txt", "admin_token.txt", "token_ledger.jsonl",
              "store.db", "store.db-wal", "store.db-shm", "report.md",
              "enterprise_audit.jsonl"}


def seed_data() -> None:
    src = os.path.join(APP, "data")
    if not os.path.isdir(src):
        return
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
                try:
                    shutil.copy2(os.path.join(root, fn), dst)
                except OSError:
                    pass


def free_port(preferred: int) -> int:
    for p in [preferred] + list(range(preferred + 1, preferred + 30)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                s.bind(("127.0.0.1", p))
                return p
            except OSError:
                continue
    return preferred


def _open_when_ready(port: int) -> None:
    if os.environ.get("ANLANGEN_NO_BROWSER"):
        return
    url = "http://127.0.0.1:%d/brain" % port
    for _ in range(40):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            s.settimeout(0.3)
            if s.connect_ex(("127.0.0.1", port)) == 0:
                try:
                    webbrowser.open(url)
                except Exception:
                    pass
                return
        time.sleep(0.25)


def main() -> int:
    seed_data()
    pref = int(os.environ.get("ANLANGEN_PORT") or (sys.argv[1] if len(sys.argv) > 1 else 8766))
    port = free_port(pref)
    env = dict(os.environ)
    env["ANLANGEN_DATA_DIR"] = DATA
    env["ANLANGEN_HOST"] = "127.0.0.1"
    env["PYTHONUTF8"] = "1"
    env["PYTHONIOENCODING"] = "utf-8"
    print("=" * 56)
    print(" anlangen 工作台启动中 ...")
    print(" 浏览器没自动打开的话，手动访问： http://127.0.0.1:%d/brain" % port)
    print(" 这个窗口不要关；关掉窗口服务就停了。")
    print("=" * 56)
    threading.Thread(target=_open_when_ready, args=(port,), daemon=True).start()
    return subprocess.call([sys.executable, os.path.join(APP, "server.py"), str(port)],
                           env=env, cwd=BASE)


if __name__ == "__main__":
    raise SystemExit(main())

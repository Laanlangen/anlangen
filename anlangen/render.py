"""浏览器渲染层（可选）：把 JS 渲染页交给本机已装的浏览器跑一遍，再取渲染后的 DOM。

零第三方依赖：不装 Playwright / Selenium，只调用本机现有的 Chrome / Edge / Chromium
（`--headless=new --dump-dom`）。找不到浏览器就如实说，不做假渲染。

边界：
  - 只处理公开可读、`probe` 判定为 `render` 的站点；`login` 朝向不归这里管（不绕登录）；
  - 仍然受 `compliance` 与 robots 约束——引擎在调用前已做合规检查；
  - 不伪造指纹、不注入脚本、不点弹窗、不绕付费墙。

环境变量：
  ANLANGEN_BROWSER           指定浏览器可执行文件路径
  ANLANGEN_RENDER=0          关闭渲染层
  ANLANGEN_RENDER_TIMEOUT    单页超时秒数（默认 30）
  ANLANGEN_RENDER_BUDGET_MS  虚拟时间预算毫秒（默认 6000，等页面 JS 把内容渲染出来）
"""
from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from typing import Dict, List, Optional

_WIN_PATHS = (
    r"%ProgramFiles%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles(x86)%\Google\Chrome\Application\chrome.exe",
    r"%LocalAppData%\Google\Chrome\Application\chrome.exe",
    r"%ProgramFiles%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles(x86)%\Microsoft\Edge\Application\msedge.exe",
    r"%LocalAppData%\Microsoft\Edge\Application\msedge.exe",
    r"%ProgramFiles%\Chromium\Application\chrome.exe",
    r"%ProgramFiles%\BraveSoftware\Brave-Browser\Application\brave.exe",
)
_UNIX_PATHS = (
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "/usr/bin/google-chrome",
    "/usr/bin/chromium",
    "/usr/bin/chromium-browser",
    "/usr/bin/microsoft-edge",
)


def enabled() -> bool:
    return os.environ.get("ANLANGEN_RENDER", "1").strip().lower() not in ("0", "off", "false", "no")


def find_browser() -> Dict:
    """返回 {ok, path, name, reason}。"""
    env = os.environ.get("ANLANGEN_BROWSER", "").strip()
    if env:
        if os.path.isfile(env):
            return {"ok": True, "path": env, "name": os.path.basename(env), "reason": "ANLANGEN_BROWSER"}
        return {"ok": False, "path": "", "name": "",
                "reason": "ANLANGEN_BROWSER 指向的文件不存在：%s" % env}
    for name in ("google-chrome", "google-chrome-stable", "chromium", "chromium-browser",
                 "chrome", "microsoft-edge", "msedge", "brave-browser"):
        p = shutil.which(name)
        if p:
            return {"ok": True, "path": p, "name": os.path.basename(p), "reason": "PATH"}
    paths: List[str] = []
    if os.name == "nt":
        paths = [os.path.expandvars(p) for p in _WIN_PATHS]
    else:
        paths = list(_UNIX_PATHS)
    for p in paths:
        if p and os.path.isfile(p):
            return {"ok": True, "path": p, "name": os.path.basename(p), "reason": "常见安装路径"}
    return {"ok": False, "path": "", "name": "",
            "reason": "未找到本机 Chrome/Edge/Chromium（可设 ANLANGEN_BROWSER 指定路径）"}


def available() -> bool:
    return enabled() and find_browser()["ok"]


def _decode(raw: bytes) -> str:
    for enc in ("utf-8", "gb18030"):
        try:
            return raw.decode(enc)
        except UnicodeDecodeError:
            continue
    return raw.decode("utf-8", "ignore")


def render_html(url: str, timeout: Optional[float] = None,
                budget_ms: Optional[int] = None) -> Dict:
    """渲染一个 URL，返回 {ok, html, backend, bytes, reason}。失败不抛异常。"""
    if not enabled():
        return {"ok": False, "html": "", "backend": "", "bytes": 0,
                "reason": "渲染层已关闭（ANLANGEN_RENDER=0）"}
    b = find_browser()
    if not b["ok"]:
        return {"ok": False, "html": "", "backend": "", "bytes": 0, "reason": b["reason"]}
    url = (url or "").strip()
    if not url.lower().startswith(("http://", "https://")):
        return {"ok": False, "html": "", "backend": b["name"], "bytes": 0,
                "reason": "只渲染 http/https 地址"}
    try:
        timeout = float(timeout if timeout is not None
                        else os.environ.get("ANLANGEN_RENDER_TIMEOUT", "30"))
    except ValueError:
        timeout = 30.0
    try:
        budget = int(budget_ms if budget_ms is not None
                     else os.environ.get("ANLANGEN_RENDER_BUDGET_MS", "6000"))
    except ValueError:
        budget = 6000

    profile = tempfile.mkdtemp(prefix="anlangen_render_")
    args = [
        b["path"], "--headless=new", "--disable-gpu", "--hide-scrollbars",
        "--no-first-run", "--no-default-browser-check", "--disable-extensions",
        "--disable-background-networking", "--disable-sync", "--mute-audio",
        "--virtual-time-budget=%d" % max(1000, budget),
        "--user-data-dir=%s" % profile,
        "--dump-dom", url,
    ]
    kwargs: Dict = {"stdout": subprocess.PIPE, "stderr": subprocess.PIPE, "timeout": timeout}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    try:
        proc = subprocess.run(args, **kwargs)
        html = _decode(proc.stdout or b"")
        if not html.strip() or "<" not in html:
            tail = _decode(proc.stderr or b"").strip().splitlines()[-1:] or [""]
            return {"ok": False, "html": "", "backend": b["name"], "bytes": 0,
                    "reason": "浏览器未返回 DOM（退出码 %s）%s" % (proc.returncode, tail[0][:160])}
        return {"ok": True, "html": html, "backend": b["name"], "bytes": len(html),
                "reason": "headless 渲染完成"}
    except subprocess.TimeoutExpired:
        return {"ok": False, "html": "", "backend": b["name"], "bytes": 0,
                "reason": "渲染超时（%.0f 秒）" % timeout}
    except Exception as e:  # noqa: BLE001
        return {"ok": False, "html": "", "backend": b["name"], "bytes": 0,
                "reason": "渲染失败：%s" % e}
    finally:
        shutil.rmtree(profile, ignore_errors=True)

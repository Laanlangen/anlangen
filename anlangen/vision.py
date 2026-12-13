"""截图 → 日程 / 待办：两条路，都不花站主的钱。

路线 A（零成本、图不出本机）：浏览器用 Tesseract.js 本地 OCR 出文字，
          再由本模块的规则解析器把文字拆成「周几 几点到几点 做什么」和待办。
路线 B（更准，花调用者自己的钱）：请求自带视觉模型 Key（BYOK），
          把图片直接交给 qwen-vl / glm-4v 这类多模态模型，让它回严格 JSON。

两条路共用同一个「结构化」出口，前端不用关心走的是哪条：
    {"blocks":[{weekday,start_hour,end_hour,label}], "todos":[{date,text}], "source":"rule|llm"}

为什么规则解析要放在服务端而不是前端：
  1) 只有一份实现，本地 OCR 与手打粘贴走同一套逻辑，不会两边漂移；
  2) 可测（tests/test_vision.py 覆盖各种截图上常见的写法）；
  3) 服务端跑规则 = 零 token、零费用。
"""

from __future__ import annotations

import json
import re
import urllib.error
import urllib.request
from datetime import date, datetime, timedelta
from typing import Dict, List, Optional

from . import llm

# 各家多模态模型名：只有这些 provider 才能走「看图」这条路
VISION_MODELS: Dict[str, str] = {
    "dashscope": "qwen-vl-plus",
    "zhipu": "glm-4v-flash",
    "moonshot": "moonshot-v1-8k-vision-preview",
    "ollama": "llava",
    "openai": "gpt-4o-mini",
}
VISION_LABELS = {
    "dashscope": "通义千问 qwen-vl（看图最稳，有免费额度）",
    "zhipu": "智谱 GLM-4V（免费档可用）",
    "moonshot": "Kimi 视觉版",
    "openai": "OpenAI GPT-4o-mini",
    "ollama": "本地 Ollama llava（不联网）",
}

_WD_CHARS = {"一": 1, "二": 2, "三": 3, "四": 4, "五": 5, "六": 6, "日": 7, "天": 7,
             "1": 1, "2": 2, "3": 3, "4": 4, "5": 5, "6": 6, "7": 7}
_WD = re.compile(r"(?:周|星期|礼拜)\s*([一二三四五六日天1-7])")
# 9:00-11:00 / 9点-11点 / 09：30～12：00 / 14 时 到 16 时
_TIME_RANGE = re.compile(
    r"(\d{1,2})\s*[:：点时]\s*(\d{1,2})?\s*(?:-|–|—|~|～|至|到|to)\s*(\d{1,2})\s*[:：点时]?\s*(\d{1,2})?")
# 3月5日 / 2026-03-05 / 3/5
_DATE = re.compile(r"(?:(\d{4})\s*[年\-/\.])?\s*(\d{1,2})\s*[月\-/\.]\s*(\d{1,2})\s*[日号]?")
_LEAD_NOISE = re.compile(r"^[\s\-–—•·*#>|\[\]（）()【】:：、,.，。]+")
# OCR 常把页眉页脚、页码、纯符号也吐出来；这些不是待办
_NOISE = re.compile(r"^(?:页码?\s*\d+|\d+\s*/\s*\d+|第\s*\d+\s*页?|page\s*\d+|\d{1,4}|[\W_]+)$",
                    re.I)

MAX_BLOCKS = 20
MAX_TODOS = 40


def _clean_label(s: str) -> str:
    s = _LEAD_NOISE.sub("", s or "")
    s = re.sub(r"[\s\-–—~～|]+$", "", s)
    s = re.sub(r"\s{2,}", " ", s)
    return s.strip()[:40]


def _is_noise(label: str) -> bool:
    return (not label) or bool(_NOISE.match(label))


def _norm_range(h1: int, m1: Optional[int], h2: int, m2: Optional[int]):
    """把 9:30-11:00 归一成 start=9、end=11（跨到 11 点后按 ceil 收尾）。"""
    if not (0 <= h1 <= 24 and 0 <= h2 <= 24):
        return None
    end = h2 + (1 if (m2 or 0) > 0 else 0)
    end = min(end, 24)
    if end <= h1:
        end = min(h1 + 1, 24)
    return h1, end


def _resolve_date(d: Optional[date], weekday: Optional[int], today: date) -> date:
    if d:
        return d
    if weekday:
        delta = (weekday - today.isoweekday()) % 7
        return today + timedelta(days=delta)
    return today


def parse_text(text: str, today: Optional[date] = None, hint: str = "") -> Dict:
    """规则解析：把 OCR 出来的一堆文字拆成可导入的日程块与待办。

    能认的写法（README 里也写了）：周一 / 星期三 / 礼拜5，9:00-11:00 / 9点-11点 / 14时到16时，
    3月5日 / 2026-03-05。认不出时间的行，只要像一件事，就当待办。
    """
    today = today or date.today()
    blocks: List[Dict] = []
    todos: List[Dict] = []
    seen_block, seen_todo = set(), set()

    for raw in (text or "").replace("\r", "").split("\n"):
        line = raw.strip()
        if len(line) < 2:
            continue
        wd_m = _WD.search(line)
        weekday = _WD_CHARS.get(wd_m.group(1)) if wd_m else None
        tr = _TIME_RANGE.search(line)
        dt = _DATE.search(line)

        rest = line
        for m in (wd_m, tr, dt):
            if m:
                rest = rest.replace(m.group(0), " ")
        label = _clean_label(rest)
        # OCR 常见脏东西：纯符号、纯数字、页眉页码
        if _is_noise(label):
            label = ""

        if tr:
            got = _norm_range(int(tr.group(1)), int(tr.group(2) or 0),
                              int(tr.group(3)), int(tr.group(4) or 0))
            if got:
                wk = weekday or _resolve_date(
                    date(int(dt.group(1)), int(dt.group(2)), int(dt.group(3))) if dt and dt.group(1)
                    else None, None, today).isoweekday()
                key = (wk, got[0], got[1], label)
                if key not in seen_block and len(blocks) < MAX_BLOCKS:
                    seen_block.add(key)
                    blocks.append({"weekday": wk, "start_hour": got[0],
                                   "end_hour": got[1], "label": label or "时间段"})
                continue

        if not label:
            continue
        d = None
        if dt:
            try:
                y = int(dt.group(1)) if dt.group(1) else today.year
                d = date(y, int(dt.group(2)), int(dt.group(3)))
            except ValueError:
                d = None
        key = (d.isoformat() if d else "", weekday, label)
        if key in seen_todo or len(todos) >= MAX_TODOS:
            continue
        seen_todo.add(key)
        todos.append({"date": _resolve_date(d, weekday, today).isoformat(), "text": label})

    # 「只抽待办」模式（日报/汇报截图）：带时间的事件也当待办收，不占用周历
    if hint == "todo" and blocks:
        for b in blocks:
            d = (today + timedelta(days=(b["weekday"] - today.isoweekday()) % 7)).isoformat()
            todos.append({"date": d, "text": b["label"]})
        blocks = []

    return {"blocks": blocks, "todos": todos, "source": "rule",
            "hint": hint, "chars": len(text or "")}


# ---------------------------------------------------------------- 视觉模型
PROMPT = (
    "你是日程/待办抽取器。图片可能是日程表、周计划、会议通知或手写待办的截图。\n"
    "把图里的安排抽成严格 JSON，只输出 JSON，不要解释、不要 markdown 代码块：\n"
    '{"blocks":[{"weekday":1,"start_hour":9,"end_hour":11,"label":"采集实习信息"}],'
    '"todos":[{"date":"2026-03-05","text":"交材料"}]}\n'
    "规则：weekday 用 1-7 表示周一到周日；start_hour/end_hour 用 24 小时制整数、只到小时；"
    "label 是这件事本身（不超过 20 字），不要带时间；有具体日期的事件放 todos，date 用 YYYY-MM-DD；"
    "认不出的字段不要编造，宁可不输出。最多 20 个 blocks、40 个 todos。"
)


def llm_vision(image_data_url: str, byok: Dict[str, str], hint: str = "",
               timeout: float = 45.0) -> Optional[Dict]:
    """把图片交给多模态模型，回结构化 JSON。失败返回 None（调用方降级到本地 OCR）。"""
    key = (byok or {}).get("key", "").strip()
    if not key or not image_data_url.startswith("data:image/"):
        return None
    c = llm._cfg_with(byok)
    prov = c["provider"]
    if not byok.get("model") and not VISION_MODELS.get(prov):
        return None                      # 该服务商没有可用的视觉模型
    model = byok.get("model") or VISION_MODELS[prov]
    payload = {
        "model": model,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": PROMPT + ("\n这次只抽待办：全部放进 todos，blocks 留空。" if hint == "todo" else "")},
            {"type": "image_url", "image_url": {"url": image_data_url}},
        ]}],
        "temperature": 0,
        "max_tokens": 900,
        "stream": False,
    }
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + key}
    try:
        req = urllib.request.Request(c["base"] + "/chat/completions",
                                     data=json.dumps(payload).encode("utf-8"),
                                     headers=headers, method="POST")
        with urllib.request.urlopen(req, timeout=timeout) as r:
            resp = json.loads(r.read().decode("utf-8"))
        text = ((resp.get("choices") or [{}])[0].get("message") or {}).get("content") or ""
        data = _json_from(text)
        if not isinstance(data, dict):
            return None
        return _normalize(data, model)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, ValueError,
            KeyError, json.JSONDecodeError):
        return None
    except Exception:
        return None


def _json_from(text: str):
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    try:
        return json.loads(text)
    except Exception:
        pass
    m = re.search(r"\{[\s\S]*\}", text)
    if not m:
        return None
    try:
        return json.loads(m.group(0))
    except Exception:
        return None


def _normalize(data: Dict, model: str) -> Dict:
    """模型给的字段可能带字符串、缺失、越界——这里统一成入库形状。"""
    blocks, todos = [], []
    for b in (data.get("blocks") or [])[:MAX_BLOCKS]:
        if not isinstance(b, dict):
            continue
        try:
            wk = int(b.get("weekday") or 0)
            sh = int(b.get("start_hour") or 0)
            eh = int(b.get("end_hour") or 0)
        except (TypeError, ValueError):
            continue
        if not (1 <= wk <= 7 and 0 <= sh <= 23 and 0 < eh <= 24 and eh > sh):
            continue
        blocks.append({"weekday": wk, "start_hour": sh, "end_hour": eh,
                       "label": _clean_label(str(b.get("label") or "")) or "时间段"})
    today = date.today()
    for t in (data.get("todos") or [])[:MAX_TODOS]:
        if not isinstance(t, dict):
            continue
        text = _clean_label(str(t.get("text") or ""))
        if not text:
            continue
        d = str(t.get("date") or "").strip()
        try:
            datetime.strptime(d, "%Y-%m-%d")
        except ValueError:
            d = today.isoformat()
        todos.append({"date": d, "text": text})
    return {"blocks": blocks, "todos": todos, "source": "llm", "model": model}

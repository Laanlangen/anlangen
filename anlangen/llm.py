"""LLM 关键词借喻（反客为主 · 第二步）

V2 文档里的「反客为主」不是"让大模型上网搜"，而是：
  * 信源范围**已经由用户圈定** —— 边界是确定的，不是全网
  * 大模型只负责一件事：把用户一句自然语言，翻译成"在这批站点里该找什么"的词表
  * 于是模型的能力被用在**理解**上，而不是替代检索；检索仍然发生在你圈定的网站上

为什么这一层值得单独做：通用搜索的问题不在"搜不到"，而在"不区分站点新旧、不管信源是谁"。
把模型塞进"圈定范围"里，检索结果天然带上了边界与可信度。

设计要点
--------
1. 零第三方依赖：直接走 OpenAI 兼容的 /chat/completions（urllib 即可）。
   DeepSeek / 智谱 / 通义 / Moonshot / 本地 Ollama 都是这个形状，换 base_url 和 model 就行。
2. 没有 key 就**不假装能用**：available() 为假时调用方降级到规则词表，
   界面上会明确标注这次扩展是"规则"还是"模型"。
3. 进程内缓存：同一句需求不重复花钱。
4. 超时、异常、返回不是 JSON —— 全部降级，绝不让采集链因为模型故障而中断。

配置（环境变量，便于云端部署）
----------------------------
  ANLANGEN_LLM_KEY   必填，你的 API Key
  ANLANGEN_LLM_BASE  可选，默认 https://api.deepseek.com/v1
  ANLANGEN_LLM_MODEL 可选，默认 deepseek-chat
  ANLANGEN_LLM_PROVIDER 可选预设：deepseek | zhipu | dashscope | moonshot | ollama
"""

from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Dict, List, Optional

PRESETS: Dict[str, Dict[str, str]] = {
    "deepseek":  {"base": "https://api.deepseek.com/v1", "model": "deepseek-chat",
                  "label": "DeepSeek（便宜、中文稳）"},
    "dashscope": {"base": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-turbo",
                  "label": "通义千问 / 阿里百炼（有免费额度）"},
    "moonshot":  {"base": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k",
                  "label": "Moonshot Kimi（长上下文）"},
    "zhipu":     {"base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
                  "label": "智谱 GLM-4-Flash（免费，但部分网络连不上）"},
    "ollama":    {"base": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b",
                  "label": "本地 Ollama（不联网、不花钱）"},
}

# 运行时配置落盘位置：不进仓库（.gitignore），只在本机/本实例生效
CONFIG_PATH = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                           "data", "llm_config.json")

SYSTEM_PROMPT = (
    "你是检索词扩展器。用户不是在公网搜索，而是在【他自己圈定的一批网站】里找东西。\n"
    "任务：把用户的一句自然语言需求，扩写成 10-16 个中文检索词，覆盖这几类：\n"
    "  1) 同义/近义说法（同一件事的不同叫法）\n"
    "  2) 具体实体词（岗位名、机构类型、材料名、流程名、时间词）\n"
    "  3) 页面标题里常见的动词与名词组合\n"
    "要求：\n"
    "  - 只输出一个 JSON 字符串数组，不要解释、不要编号、不要句子\n"
    "  - 每个词 2-8 个字，不要标点\n"
    "  - 不要输出与目标无关的泛词（如'信息''内容''网站'）\n"
)

_cache: Dict[str, List[str]] = {}
_CACHE_MAX = 64


def _file_cfg() -> Dict[str, str]:
    try:
        with open(CONFIG_PATH, encoding="utf-8") as f:
            d = json.load(f)
        return {k: str(d.get(k) or "") for k in ("provider", "key", "base", "model")}
    except Exception:
        return {}


def save_config(provider: str = "", key: str = "", base: str = "", model: str = "") -> Dict[str, str]:
    """把配置写进 data/llm_config.json（不进仓库）。空值不会覆盖已有值。"""
    d = _file_cfg()
    provider = (provider or "").strip().lower()
    if provider:
        d["provider"] = provider
    if key:
        d["key"] = key.strip()
    if base:
        d["base"] = base.strip().rstrip("/")
    if model:
        d["model"] = model.strip()
    os.makedirs(os.path.dirname(CONFIG_PATH), exist_ok=True)
    with open(CONFIG_PATH, "w", encoding="utf-8") as f:
        json.dump(d, f, ensure_ascii=False, indent=1)
    _cache.clear()
    return d


def _cfg() -> Dict[str, str]:
    f = _file_cfg()
    provider = ((os.environ.get("ANLANGEN_LLM_PROVIDER") or f.get("provider") or "")
                .strip().lower())
    preset = PRESETS.get(provider, {})
    return {
        "key": (os.environ.get("ANLANGEN_LLM_KEY") or f.get("key") or "").strip(),
        "base": (os.environ.get("ANLANGEN_LLM_BASE") or f.get("base") or preset.get("base")
                 or PRESETS["deepseek"]["base"]).rstrip("/"),
        "model": (os.environ.get("ANLANGEN_LLM_MODEL") or f.get("model") or preset.get("model")
                  or PRESETS["deepseek"]["model"]).strip(),
        "provider": provider or "deepseek",
    }


def available() -> bool:
    """没有 key 就明确返回 False，避免上层误以为模型在参与。"""
    return bool(_cfg()["key"])


def status() -> Dict[str, object]:
    c = _cfg()
    return {
        "available": bool(c["key"]), "provider": c["provider"],
        "base": c["base"], "model": c["model"],
        "key_tail": ("…" + c["key"][-4:]) if c["key"] else "",
        "providers": [{"id": k, "label": v.get("label", k), "model": v.get("model", "")}
                      for k, v in PRESETS.items()],
    }


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _parse_keywords(text: str) -> List[str]:
    """模型偶尔会裹一层解释或代码块，这里尽量把数组抠出来。"""
    t = text.strip()
    if "```" in t:
        t = t.split("```")[1] if len(t.split("```")) > 1 else t
        t = t.replace("json", "", 1).strip()
    start, end = t.find("["), t.rfind("]")
    if start != -1 and end > start:
        t = t[start:end + 1]
    try:
        arr = json.loads(t)
        if isinstance(arr, list):
            out = [str(x).strip().strip('"') for x in arr if str(x).strip()]
            return [w for w in out if 1 < len(w) <= 12]
    except Exception:
        pass
    # 兜底：按行/逗号切
    raw = t.replace("[", " ").replace("]", " ").replace('"', " ")
    parts = [p.strip() for p in raw.replace("\n", ",").replace("，", ",").replace(" ", ",").split(",")]
    return [p for p in parts if 1 < len(p) <= 12][:16]


def _cfg_with(override: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """在服务端配置的基础上，用调用方临时带来的 key/模型覆盖（BYOK：谁用谁付费）。"""
    c = _cfg()
    if override:
        prov = (override.get("provider") or "").strip().lower()
        preset = PRESETS.get(prov, {})
        if prov:
            c["provider"] = prov
        if override.get("key"):
            c["key"] = override["key"].strip()
        if override.get("base"):
            c["base"] = override["base"].strip().rstrip("/")
        elif prov and preset.get("base"):
            c["base"] = preset["base"]
        if override.get("model"):
            c["model"] = override["model"].strip()
        elif prov and preset.get("model"):
            c["model"] = preset["model"]
    return c


def expand_keywords(intent: str, template_name: str = "", timeout: float = 20.0,
                    override: Optional[Dict[str, str]] = None) -> Optional[List[str]]:
    """把一句需求扩成检索词。返回 None 表示模型不可用或失败——调用方应降级。

    override 用于 BYOK：请求里临时带来的 key，不落盘、不共享。
    """
    intent = (intent or "").strip()
    if not intent:
        return None
    c = _cfg_with(override)
    if not c["key"]:
        return None
    ck = f"{c['provider']}|{c['model']}|{template_name}|{intent}"
    if ck in _cache:
        return list(_cache[ck])

    user_msg = f"需求：{intent}"
    if template_name:
        user_msg += f"\n目标模板：{template_name}（这决定了优先找哪类页面）"
    payload = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.3,
        "max_tokens": 400,
        "stream": False,
    }
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + c["key"]}
    try:
        resp = _post(c["base"] + "/chat/completions", payload, headers, timeout)
        msg = (resp.get("choices") or [{}])[0].get("message", {}) or {}
        text = msg.get("content") or ""
        kws = _parse_keywords(text)
        if not kws:
            return None
        if len(_cache) >= _CACHE_MAX:
            _cache.pop(next(iter(_cache)))
        _cache[ck] = kws
        return list(kws)
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError, ValueError, json.JSONDecodeError):
        return None
    except Exception:
        return None


def make_callable(template_name: str = ""):
    """给 KeywordBorrow 注入用：返回一个 意图->词表 的函数；无 key 时返回 None。"""
    if not available():
        return None
    return lambda intent: expand_keywords(intent, template_name) or []

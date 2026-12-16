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

分工不可变（这是卖点本身，不是实现细节）
------------------------------------------
  * **词表 = 大模型生成**。用户没想到的说法只能从模型来，词典里没有就是没有。
  * **分类树 = 坐标**，只告诉模型"你在哪条赛道上"，绝不拿它的词条当答案返回。
  * **词典/拆词 = 断电时的最后一手**，只在模型不可用或失败时出场，且返回体里
    `source` 必须如实写 `dict` / `split`，不许冒充 `llm`。
  谁把顺序改成"先查树、查不到再问模型"，`tests/test_llm_priority.py` 会直接红。

配置（环境变量，便于云端部署）
----------------------------
  ANLANGEN_LLM_KEY   必填，你的 API Key
  ANLANGEN_LLM_BASE  可选，默认 https://api.deepseek.com/v1
  ANLANGEN_LLM_MODEL 可选，默认 deepseek-flash
  ANLANGEN_LLM_PROVIDER 可选预设：deepseek | zhipu | dashscope | moonshot | ollama
"""

from __future__ import annotations

import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Dict, List, Optional

PRESETS: Dict[str, Dict[str, str]] = {
    "deepseek":  {"base": "https://api.deepseek.com/v1", "model": "deepseek-flash",
                  "label": "DeepSeek V4.1 Flash（便宜、快、中文稳）"},
    "dashscope": {"base": "https://dashscope.aliyuncs.com/compatible-mode/v1", "model": "qwen-turbo",
                  "label": "通义千问 / 阿里百炼（有免费额度）"},
    "moonshot":  {"base": "https://api.moonshot.cn/v1", "model": "moonshot-v1-8k",
                  "label": "Moonshot Kimi（长上下文）"},
    "zhipu":     {"base": "https://open.bigmodel.cn/api/paas/v4", "model": "glm-4-flash",
                  "label": "智谱 GLM-4-Flash（免费，但部分网络连不上）"},
    "ollama":    {"base": "http://127.0.0.1:11434/v1", "model": "qwen2.5:7b",
                  "label": "本地 Ollama（不联网、不花钱）"},
}


SYSTEM_PROMPT = (
    "你是检索词扩展器。用户不是在公网搜索，而是在【他自己圈定的一批网站】里找东西。\n"
    "任务：把用户的一句自然语言需求，扩写成 18-26 个中文检索词，覆盖这几类：\n"
    "  1) 同义/近义说法（同一件事的不同叫法）\n"
    "  2) 具体实体词（岗位名、机构类型、材料名、流程名、时间词）\n"
    "  3) 页面标题里常见的动词与名词组合\n"
    "  4) 上位词与下位词各给 2 个（例：实习 → 岗位/校招/管培生）\n"
    "要求：\n"
    "  - 只输出一个 JSON 字符串数组，不要解释、不要编号、不要句子\n"
    "  - 每个词 2-8 个字，不要标点\n"
    "  - 不要输出与目标无关的泛词（如'信息''内容''网站'）\n"
)

_cache: Dict[str, List[str]] = {}
_CACHE_MULTI: Dict[str, List[Dict[str, str]]] = {}
_CACHE_MAX = 64

SYSTEM_PROMPT_MULTI = (
    "你是外贸多国多语种检索词扩展器。用户不是全网搜索，而是在他圈定的一批网站"
    "（含各国官方源）里找最近几天的商机、政策、法规、单证要求。\n"
    "任务：把一句自然语言需求扩成 20-30 个本地化检索词，只输出 JSON 数组，"
    "每个元素形如 {\"kw\": \"检索词\", \"lang\": \"语言\", \"country\": \"国家\"}。\n"
    "规则：\n"
    "  1) lang 用 ISO 639-1 小写（如 en/de/es/pt/ar/ja/ko/tr/vi），country 用 ISO 3166-1 "
    "两位大写（如 US/DE/BR/AE/SA/JP/VN）；通用英文贸易词 country 写 GLOBAL，欧盟层面写 EU。\n"
    "  2) 目标市场由用户需求或「目标市场」决定；未指定时选 3 个最相关市场 + GLOBAL 通用词。\n"
    "  3) 每个市场给 1-2 个当地官方语言的实际检索说法（海关/采购/招标/认证/法规里的本地叫法），"
    "再加 1 个英文国际贸易词（country 仍写该市场）。\n"
    "  4) 词长 1-8 个词或 2-12 个汉字，不要泛词（如信息、内容、网站），不要句子。\n"
    "  5) 只输出 JSON 数组，不要解释、不要编号、不要 markdown 代码块。"
)


def _apply_thinking(payload: dict, c: Dict[str, str]) -> None:
    """DeepSeek V4.1 Flash 默认先产 reasoning_content，且思考 token 计入 max_tokens；
    脱敏摘要/扩词不需要长思考，关掉可省 token/耗时并避免思考占满预算后正文为空。
    需要深度思考时设 ANLANGEN_LLM_THINKING=1。"""
    if c.get("provider") == "deepseek" and not _env_var("ANLANGEN_LLM_THINKING"):
        payload["thinking"] = {"type": "disabled"}


def _warn(msg: str) -> None:
    """编程错误（NameError/TypeError）不该被当成「模型超时」静默吞掉。

    这一层以前用裸 except 兜住所有异常，结果 `_parse_keywords` 缺失这种硬错误
    表现为「模型接了但永远不出词」——降级看起来正常，卖点其实是断的。
    现在任何非网络类异常都留一行 stderr，运维能看见。
    """
    import sys
    import time
    try:
        sys.stderr.write("[llm %s] %s\n" % (time.strftime("%Y-%m-%d %H:%M:%S"), msg))
        sys.stderr.flush()
    except Exception:
        pass


def _post(url: str, payload: dict, headers: dict, timeout: float) -> dict:
    """POST 一个 JSON 并读回 JSON。只走标准库，换 base_url 就能换服务商。"""
    body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
    req = urllib.request.Request(url, data=body, headers=headers, method="POST")
    host = (urllib.parse.urlparse(url).hostname or "").lower()
    if host in ("127.0.0.1", "localhost", "::1"):
        # 本地 Ollama 不走系统代理，避免 HTTP_PROXY 把 127.0.0.1 请求劫走
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=timeout) as r:
            return json.loads(r.read().decode("utf-8", "replace"))
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def _parse_keywords(text: str) -> List[str]:
    """模型偶尔会裹一层解释或代码块，这里尽量把数组抠出来。

    宁可少给几个干净词，也不要把「以下是关键词：」这种句子塞进检索。
    """
    t = (text or "").strip()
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
    # 兜底：按行/逗号切。但模型偶尔不吐数组、直接回一句「抱歉，我无法…」，
    # 按逗号切就会得到「抱歉」「我无法」这种词，混进检索里比没有词更糟。
    # 所以：整句（带句号/问号）直接判废；切出来的段里带说话口气的也丢掉。
    if any(ch in t for ch in "。？！?!"):
        return []
    _TALK = ("抱歉", "对不起", "无法", "我不能", "以下", "请", "希望", "作为",
             "你可以", "如果需要", "注意", "说明", "抱歉，")
    raw = t.replace("[", " ").replace("]", " ").replace('"', " ")
    parts = [p.strip() for p in raw.replace("\n", ",").replace("，", ",")
             .replace("、", ",").replace(" ", ",").split(",")]
    keep = [p for p in parts if 1 < len(p) <= 12]
    return [p for p in keep if not any(w in p for w in _TALK)][:16]


def _env_var(name: str) -> str:
    """读环境变量；Windows 下若本进程没有，再只读补查用户级/系统级注册表。

    原因：WorkBuddy 等服务进程早于用户设置环境变量启动，不会动态继承；
    用户按提示设置用户级 `ANLANGEN_LLM_KEY` 后无需重启服务即可生效。
    只读，不写任何文件，也不出现在日志/接口回包里。
    """
    # 显式在进程环境里设了（哪怕是空串用于临时模拟「无 Key」）就以它为准，
    # 不再回落到注册表；只有完全没设时才去查用户级设置。
    if name in os.environ:
        return (os.environ.get(name) or "").strip()
    if os.name != "nt":
        return ""
    try:
        import winreg
        for root, path in (
            (winreg.HKEY_CURRENT_USER, "Environment"),
            (winreg.HKEY_LOCAL_MACHINE,
             r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
        ):
            try:
                with winreg.OpenKey(root, path) as k:
                    val, _ = winreg.QueryValueEx(k, name)
                    if str(val).strip():
                        return str(val).strip()
            except OSError:
                continue
    except Exception:
        pass
    return ""


def _cfg() -> Dict[str, str]:
    """服务端只认环境变量，**从不落盘、也从不接受网页写入** —— 见 README 的零消耗说明。

    ANLANGEN_LLM_KEY / ANLANGEN_LLM_PROVIDER / ANLANGEN_LLM_BASE / ANLANGEN_LLM_MODEL
    """
    provider = _env_var("ANLANGEN_LLM_PROVIDER").lower()
    preset = PRESETS.get(provider, {})
    return {
        "key": _env_var("ANLANGEN_LLM_KEY"),
        "base": (_env_var("ANLANGEN_LLM_BASE") or preset.get("base")
                 or PRESETS["deepseek"]["base"]).rstrip("/"),
        "model": (_env_var("ANLANGEN_LLM_MODEL") or preset.get("model")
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
        "byok_only": True,   # 服务端不存 Key：网页里的 Key 只留在使用者自己的浏览器
    }


def _cfg_with(override: Optional[Dict[str, str]] = None) -> Dict[str, str]:
    """在服务端配置的基础上，用调用方临时带来的 key/模型覆盖（BYOK：谁用谁付费）。"""
    c = _cfg()
    env_base = _env_var("ANLANGEN_LLM_BASE")
    if override:
        prov = (override.get("provider") or "").strip().lower()
        preset = PRESETS.get(prov, {})
        if prov:
            c["provider"] = prov
        if override.get("key"):
            c["key"] = override["key"].strip()
        if override.get("base"):
            c["base"] = override["base"].strip().rstrip("/")
        elif prov and preset.get("base") and not env_base:
            c["base"] = preset["base"]
        if override.get("model"):
            c["model"] = override["model"].strip()
        elif prov and preset.get("model"):
            c["model"] = preset["model"]
    return c


def expand_keywords(intent: str, template_name: str = "", timeout: float = 20.0,
                    override: Optional[Dict[str, str]] = None,
                    branch: Optional[Dict[str, object]] = None) -> Optional[List[str]]:
    """把一句需求扩成检索词。返回 None 表示模型不可用或失败——调用方应降级。

    override 用于 BYOK：请求里临时带来的 key，不落盘、不共享。
    branch   是分类树的「坐标」（{"path": [...], "terms": [...]}）：
             只用来限定赛道，让模型别跑到别的行业去扩词；**不当作答案**。
             不给 branch 也能扩，只是模型少了行业先验。
    """
    intent = (intent or "").strip()
    if not intent:
        return None
    c = _cfg_with(override)
    if not c["key"]:
        return None
    bpath = " › ".join(str(x) for x in (branch or {}).get("path") or [])
    ck = f"{c['provider']}|{c['model']}|{template_name}|{bpath}|{intent}"
    if ck in _cache:
        return list(_cache[ck])

    user_msg = f"需求：{intent}"
    if template_name:
        user_msg += f"\n目标模板：{template_name}（这决定了优先找哪类页面）"
    if bpath:
        seeds = [str(t) for t in ((branch or {}).get("terms") or [])][:6]
        user_msg += f"\n用户已选分类：{bpath}（这只是坐标，用来说明赛道，不是答案）"
        if seeds:
            user_msg += "\n该分类下的旧词表（用户自己多半也想得到）：" + "、".join(seeds)
        user_msg += ("\n请在这条赛道内扩词：旧词表里的说法可以用，但必须自己生成"
                     "用户没想到的同义说法、具体实体词、上位词与下位词各两个；"
                     "不要把旧词表原样复述一遍。")
    payload = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": SYSTEM_PROMPT},
            {"role": "user", "content": user_msg},
        ],
        "temperature": 0.3,
        "max_tokens": 500,
        "stream": False,
    }
    _apply_thinking(payload, c)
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
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError, ValueError, json.JSONDecodeError) as e:
        _warn("调用失败，降级：%r" % (e,))        # 网络/额度/返回格式问题：预期内
        return None
    except Exception as e:                        # 代码错误：必须留痕，不许伪装成超时
        _warn("内部异常（非网络）：%r" % (e,))
        return None


_COUNTRY_FIX = {"UK": "GB", "USA": "US", "UAE": "AE", "KSA": "SA"}


def _parse_keywords_i18n(text: str) -> List[Dict[str, str]]:
    """解析 {kw, lang, country} 数组；宽容代码围栏/对象包裹，但字段不合规直接丢弃。"""
    t = (text or "").strip()
    if "```" in t:
        t = re.sub(r"^```[a-zA-Z]*\s*|\s*```$", "", t.strip())
    if not t.startswith("["):
        i, j = t.find("["), t.rfind("]")
        if i >= 0 and j > i:
            t = t[i:j + 1]
    try:
        obj = json.loads(t)
    except (ValueError, json.JSONDecodeError):
        return []
    if isinstance(obj, dict):
        obj = obj.get("keywords") or obj.get("items") or []
    if not isinstance(obj, list):
        return []
    out: List[Dict[str, str]] = []
    seen = set()
    for x in obj:
        if not isinstance(x, dict):
            continue
        kw = str(x.get("kw") or x.get("keyword") or "").strip()
        if not (1 < len(kw) <= 80):
            continue
        lang = str(x.get("lang") or x.get("language") or "").strip().lower().replace("_", "-")
        if not re.fullmatch(r"[a-z]{2,3}(?:-[a-z0-9]{2,4})?", lang or ""):
            continue
        country = str(x.get("country") or x.get("market") or "").strip().upper()
        country = _COUNTRY_FIX.get(country, country)
        if country != "GLOBAL" and not re.fullmatch(r"[A-Z]{2}", country):
            continue
        key = (kw.lower(), lang, country)
        if key in seen:
            continue
        seen.add(key)
        out.append({"kw": kw, "lang": lang, "country": country})
        if len(out) >= 40:
            break
    return out


def expand_keywords_i18n(intent: str, template_name: str = "",
                         countries: Optional[List[str]] = None,
                         timeout: float = 30.0,
                         override: Optional[Dict[str, str]] = None,
                         branch: Optional[Dict[str, object]] = None,
                         ) -> Optional[List[Dict[str, str]]]:
    """多国多语种扩词：返回 [{kw, lang, country}]；无 key/失败返回 None（调用方降级）。"""
    intent = (intent or "").strip()
    if not intent:
        return None
    c = _cfg_with(override)
    if not c["key"]:
        return None
    mkts = [str(x).strip() for x in (countries or []) if str(x).strip()]
    bpath = " › ".join(str(x) for x in (branch or {}).get("path") or [])
    ck = "|".join([c["provider"], c["model"], template_name, bpath, intent,
                   ",".join(sorted(mkts))])
    if ck in _CACHE_MULTI:
        return [dict(x) for x in _CACHE_MULTI[ck]]

    user_msg = f"需求：{intent}"
    if template_name:
        user_msg += f"\n目标模板：{template_name}"
    if mkts:
        user_msg += "\n目标市场：" + "、".join(mkts)
    else:
        user_msg += "\n目标市场：未指定（请按需求推断 3 个最相关市场 + GLOBAL）"
    if bpath:
        seeds = [str(t) for t in ((branch or {}).get("terms") or [])][:6]
        user_msg += f"\n用户已选分类：{bpath}（只是赛道坐标，不是答案）"
        if seeds:
            user_msg += "\n该分类旧词表（可参考，不要复述）：" + "、".join(seeds)
    payload = {
        "model": c["model"],
        "messages": [{"role": "system", "content": SYSTEM_PROMPT_MULTI},
                     {"role": "user", "content": user_msg}],
        "temperature": 0.3,
        "max_tokens": 1000,
        "stream": False,
    }
    _apply_thinking(payload, c)
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + c["key"]}
    try:
        resp = _post(c["base"] + "/chat/completions", payload, headers, timeout)
        msg = (resp.get("choices") or [{}])[0].get("message", {}) or {}
        items = _parse_keywords_i18n(msg.get("content") or "")
        if not items:
            return None
        if len(_CACHE_MULTI) >= _CACHE_MAX:
            _CACHE_MULTI.pop(next(iter(_CACHE_MULTI)))
        _CACHE_MULTI[ck] = items
        return [dict(x) for x in items]
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError,
            ValueError, json.JSONDecodeError) as e:
        _warn("多语种扩词失败，降级：%r" % (e,))
        return None
    except Exception as e:
        _warn("多语种扩词内部异常（非网络）：%r" % (e,))
        return None


def chat_ex(prompt: str, system: str = "", timeout: float = 30.0, max_tokens: int = 1500,
            override: Optional[Dict[str, str]] = None) -> Dict[str, object]:
    """蓝区通用补全（带耗时、token 用量、模型名，供实测与成本核算）。

    只应接收**已脱敏**文本；无 key/失败返回 ok=False，不冒充模型输出。
    """
    c = _cfg_with(override)
    if not c["key"]:
        return {"ok": False, "error": "no_key", "provider": c["provider"],
                "model": c["model"], "elapsed_ms": 0, "usage": {}}
    payload = {
        "model": c["model"],
        "messages": [
            {"role": "system", "content": system or "你是外贸单证与本地化助手。只基于给定内容回答，不要编造。"},
            {"role": "user", "content": prompt},
        ],
        "temperature": 0.2,
        "max_tokens": max_tokens,
        "stream": False,
    }
    _apply_thinking(payload, c)
    headers = {"Content-Type": "application/json", "Authorization": "Bearer " + c["key"]}
    t0 = time.time()
    try:
        resp = _post(c["base"] + "/chat/completions", payload, headers, timeout)
        elapsed = int((time.time() - t0) * 1000)
        msg = (resp.get("choices") or [{}])[0].get("message", {}) or {}
        text = msg.get("content")
        usage = resp.get("usage") or {}
        if not text:
            return {"ok": False, "error": "空返回（模型未给正文）", "provider": c["provider"],
                    "model": c["model"], "elapsed_ms": elapsed, "usage": usage}
        return {"ok": True, "text": str(text).strip(), "provider": c["provider"],
                "model": c["model"], "elapsed_ms": elapsed, "usage": usage}
    except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, KeyError,
            ValueError, json.JSONDecodeError) as e:
        _warn("蓝区补全失败：%r" % (e,))
        return {"ok": False, "error": "调用失败：%s" % (e,), "provider": c["provider"],
                "model": c["model"], "elapsed_ms": int((time.time() - t0) * 1000), "usage": {}}
    except Exception as e:
        _warn("蓝区补全内部异常（非网络）：%r" % (e,))
        return {"ok": False, "error": "内部异常：%s" % (e,), "provider": c["provider"],
                "model": c["model"], "elapsed_ms": int((time.time() - t0) * 1000), "usage": {}}


def chat(prompt: str, system: str = "", timeout: float = 30.0, max_tokens: int = 1500,
         override: Optional[Dict[str, str]] = None) -> Optional[str]:
    """蓝区通用补全：只应接收**已脱敏**文本；无 key/失败返回 None（不冒充模型输出）。"""
    r = chat_ex(prompt, system=system, timeout=timeout, max_tokens=max_tokens, override=override)
    return str(r["text"]) if r.get("ok") else None


def make_callable(template_name: str = "", branch: Optional[Dict[str, object]] = None):
    """给 KeywordBorrow 注入用：返回一个 意图->词表 的函数；无 key 时返回 None。"""
    if not available():
        return None
    return lambda intent: expand_keywords(intent, template_name, branch=branch) or []

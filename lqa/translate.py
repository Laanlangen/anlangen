"""翻译器：本地模型优先（Ollama / 兼容接口），云端 BYOK。

原则：
- 翻译不是贵在模型，是贵在「术语和数字不能错」——所以提示词把硬约束写死；
- 没有翻译器就明说，不偷偷把原文当译文（LQA 会误判成全过）；
- 逐段翻译，段号不乱，LQA 才能指到第几段。
"""
from __future__ import annotations

import json
import urllib.request
from typing import List, Optional, Sequence

from . import config
from .lqa import split_segments

SYSTEM = (
    "你是外贸与本地化领域的专业译者。把用户给的段落翻译成目标语言。\n"
    "硬规则：\n"
    "1. 占位符（如 {name}、%s、{{var}}）原样保留，不得翻译或增删；\n"
    "2. 数字、日期、型号、单位、货币、法条编号必须与原文完全一致；\n"
    "3. 术语按给定对照表翻译，没有对照表时用行业通用译法并保持全文一致；\n"
    "4. 只输出译文，不要解释、不要加引号、不要输出原文。"
)


class Translator:
    name = "base"

    def translate(self, text: str, src: str, tgt: str,
                  glossary: Sequence = ()) -> str:
        raise NotImplementedError


def _post_json(url: str, payload: dict, headers: Optional[dict] = None,
               timeout: float = 60.0) -> dict:
    data = json.dumps(payload).encode("utf-8")
    h = {"Content-Type": "application/json", "User-Agent": config.UA}
    if headers:
        h.update(headers)
    req = urllib.request.Request(url, data=data, headers=h, method="POST")
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


class OllamaTranslator(Translator):
    name = "ollama"

    def __init__(self, model: str = "qwen2.5:7b", base: str = "") -> None:
        self.model = model
        self.base = (base or config.OLLAMA_BASE).rstrip("/")

    def translate(self, text, src, tgt, glossary=()):
        kg = "；".join("%s → %s" % (a, b) for a, b in glossary) if glossary else "（无）"
        prompt = ("源语言：%s；目标语言：%s\n术语表：%s\n待译段落：\n%s"
                  % (src or "auto", tgt, kg, text))
        out = _post_json(self.base + "/api/chat", {
            "model": self.model, "stream": False,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": prompt}],
        })
        return ((out.get("message") or {}).get("content") or "").strip()


class OpenAICompatTranslator(Translator):
    name = "openai"

    def __init__(self, base: str, key: str, model: str) -> None:
        self.base = base.rstrip("/")
        self.key = key
        self.model = model

    def translate(self, text, src, tgt, glossary=()):
        kg = "；".join("%s → %s" % (a, b) for a, b in glossary) if glossary else "（无）"
        prompt = ("源语言：%s；目标语言：%s\n术语表：%s\n待译段落：\n%s"
                  % (src or "auto", tgt, kg, text))
        out = _post_json(self.base + "/chat/completions", {
            "model": self.model,
            "messages": [{"role": "system", "content": SYSTEM},
                         {"role": "user", "content": prompt}],
            "temperature": 0.1,
        }, headers={"Authorization": "Bearer " + self.key}, timeout=90.0)
        return (out["choices"][0]["message"]["content"] or "").strip()


class UpperStub(Translator):
    """仅用于测试：标出每段被翻译过。"""
    name = "stub"

    def translate(self, text, src, tgt, glossary=()):
        return text


def build(kind: str = "", model: str = "", base: str = "", key: str = "") -> Optional[Translator]:
    """kind: none | ollama | openai。返回 None 表示不翻译。"""
    k = (kind or "").strip().lower()
    if not k or k == "none":
        return None
    if k == "ollama":
        return OllamaTranslator(model or config.LLM_MODEL or "qwen2.5:7b", base or config.OLLAMA_BASE)
    if k == "openai":
        b = base or config.LLM_BASE
        kk = key or config.LLM_KEY
        if not b or not kk:
            raise ValueError("openai 翻译需要 base 与 key（LQA_LLM_BASE / LQA_LLM_KEY）")
        return OpenAICompatTranslator(b, kk, model or config.LLM_MODEL or "gpt-4o-mini")
    raise ValueError("未知翻译器：%s（可选 none / ollama / openai）" % kind)


def translate_text(tr: Translator, text: str, src: str, tgt: str,
                   glossary: Sequence = (), tm=None, client: str = "",
                   stats: Optional[dict] = None) -> str:
    """逐段翻译后拼回，段数一致（空段丢弃，与 lqa.split_segments 同规则）。

    传入 tm（TranslationMemory）时：先查记忆——精确命中直接用，近乎相同的段落模糊命中；
    命中就不再调模型。没命中才翻译，译完写回记忆。
    stats 可选，累计 {"tm_exact","tm_fuzzy","tm_miss","translated"}。
    """
    segs = split_segments(text)
    out: List[str] = []
    gfp = ""
    if tm is not None:
        from .tm import glossary_fingerprint
        gfp = glossary_fingerprint(glossary)
    for s in segs:
        got = None
        if tm is not None:
            got = tm.lookup(s, src, tgt, client, gfp)
        if got is not None and got.get("target"):
            out.append(got["target"].strip())
            if stats is not None:
                k = "tm_exact" if got.get("kind") == "exact" else "tm_fuzzy"
                stats[k] = stats.get(k, 0) + 1
            continue
        if stats is not None:
            stats["tm_miss" if tm is not None else "translated"] = \
                stats.get("tm_miss" if tm is not None else "translated", 0) + 1
        t = (tr.translate(s, src, tgt, glossary) or "").strip()
        out.append(t)
        if tm is not None and t:
            tm.store(s, t, src, tgt, client, gfp)
    return "\n\n".join(x for x in out if x)

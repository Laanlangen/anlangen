"""语言识别：够用就行。只回答「大概是什么语」，不追求 CLD3 精度。

策略：先看文字系统（CJK 等），拉丁字母再看高频停用词计分。
识别结果是给翻译和 LQA 当提示用的，判错时可由 --lang 覆盖。
"""
from __future__ import annotations

import re

_STOP = {
    "en": set("the of and to in is are for on with as by at from this that be it or an".split()),
    "pt": set("de os em que nao para com uma um por do da dos das como mais".split()),
    "es": set("de la que el en y los del se las por un para con una su al como".split()),
    "fr": set("de la le et des les en un une du que est pour dans qui sur au".split()),
    "de": set("der die das und ist nicht dem den mit von zu ein eine auf fur".split()),
    "it": set("di che il la per un una non del della con sono come".split()),
}


def detect(text: str) -> str:
    t = (text or "").strip()
    if not t:
        return ""
    sample = t[:4000]
    cjk = len(re.findall(r"[\u4e00-\u9fff]", sample))
    kana = len(re.findall(r"[\u3040-\u30ff]", sample))
    hangul = len(re.findall(r"[\uac00-\ud7af]", sample))
    letters = len(re.findall(r"[A-Za-z\u4e00-\u9fff]", sample)) or 1
    if kana > 8 and kana / letters > 0.1:
        return "ja"
    if hangul > 8 and hangul / letters > 0.1:
        return "ko"
    if cjk / letters > 0.25:
        return "zh"
    words = re.findall(r"[a-zA-Z\u00c0-\u024f']+", sample.lower())
    if not words:
        return ""
    # 去掉重音，方便匹配 pt/es 的停用词表
    norm = [re.sub(r"[^a-z]", "", w) for w in words]
    scores = {lang: sum(1 for w in norm if w in sw) for lang, sw in _STOP.items()}
    best = max(scores, key=lambda k: scores[k])
    return best if scores[best] >= 2 else ""

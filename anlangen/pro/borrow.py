"""反客为主（专业层）。

核心思想：以前是"用户问问题 -> 大模型提关键词 -> 全网搜页面"。
反客为主是：信源范围已知 -> 把大模型当作"关键词理解器" ->
在圈定的网页范围内精准提取，不全网乱抓。

本模块提供关键词扩展接口，可接入任意 LLM；无 LLM 时用规则同义词扩展降级。
"""

from __future__ import annotations

from typing import Callable, Dict, List, Optional

# 规则降级词表：无 LLM 时的关键词理解
_SYNONYMS: Dict[str, List[str]] = {
    "实习": ["校招", "招聘", "见习", "网申", "open day"],
    "招聘": ["岗位", "招人", "校招", "社招", "职位"],
    "政策": ["通知", "办法", "规划", "意见", "补贴"],
    "商机": ["招标", "采购", "中标", "合作", "项目"],
    "预算": ["金额", "采购预算", "最高限价", "资金"],
    "截止": ["deadline", "网申截止", "投递截止", "报名截止"],
}


class KeywordBorrow:
    """借大模型的关键词理解能力，服务于圈定信源内的提取。"""

    def __init__(self, llm_callable: Optional[Callable[[str], List[str]]] = None):
        # llm_callable: 输入自然语言需求，输出关键词列表。由调用方注入任意模型。
        self.llm = llm_callable

    def expand(self, user_intent: str) -> List[str]:
        """从用户意图扩展出检索关键词。"""
        if self.llm:
            try:
                kws = self.llm(user_intent)
                if kws:
                    return list(dict.fromkeys(kws))
            except Exception:
                pass  # LLM 不可用时降级
        return self._rule_expand(user_intent)

    def _rule_expand(self, text: str) -> List[str]:
        out: List[str] = []
        for seed, syns in _SYNONYMS.items():
            if seed in text:
                out.append(seed)
                out.extend(syns)
        # 自动按 2-4 字切分兜底
        if not out:
            out = [t for t in text.replace("，", " ").replace(" ", " ").split(" ") if 2 <= len(t) <= 6]
        return list(dict.fromkeys(out))

    @staticmethod
    def scope_guard(allowed_domains: List[str], url: str) -> bool:
        """确保提取只在圈定信源内——反客为主的前提。"""
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        return any(host == d.lower() or host.endswith("." + d.lower())
                   for d in allowed_domains)

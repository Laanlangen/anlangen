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
    # 下面三组是「文档本地化 / LQA」与「外贸」两条线真正会用的词
    "本地化": ["L10n", "翻译", "术语表", "审校", "LQA", "多语"],
    "术语": ["词表", "术语表", "glossary", "统一译名", "对照表"],
    "外贸": ["跨境", "出口", "进出口", "B2B", "海关", "报关"],
    "客户": ["询盘", "客商", "买家", "采购商", "经销商"],
    "询盘": ["报价", "inquiry", "RFQ", "样品单", "MOQ"],
    "订单": ["PO", "合同", "交期", "提单", "回款"],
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
        """没接模型时的兜底：命中词的近义 + 原句实词 + 通用页标题词。

        宁可给 10 个干净的，也不要给 26 个「浙江国公告」这种拼出来的废词——
        词块能逐个删，但垃圾词会让人一个个点到烦。
        """
        out: List[str] = []
        for seed, syns in _SYNONYMS.items():
            if seed in text:
                out.append(seed)
                out.extend(syns)
        words = [t for t in text.replace("，", " ").replace("、", " ").split(" ")
                 if 2 <= len(t) <= 8]
        out.extend(words)
        tail = ["通知", "公告", "时间", "要求", "流程", "名单"]
        for w in words[:3]:
            if len(w) <= 4:
                out.extend(w + t for t in tail[:4])
        if len(text) <= 8 and len(text) >= 2:
            out.append(text)                     # 短句整句本身也是个好词
        out.extend(["截止时间", "报名入口", "结果公示"])   # 页标题里常见的落点词
        return list(dict.fromkeys([w for w in out if 2 <= len(w) <= 10]))[:18]

    @staticmethod
    def scope_guard(allowed_domains: List[str], url: str) -> bool:
        """确保提取只在圈定信源内——反客为主的前提。"""
        from urllib.parse import urlparse
        host = urlparse(url).netloc.lower()
        return any(host == d.lower() or host.endswith("." + d.lower())
                   for d in allowed_domains)

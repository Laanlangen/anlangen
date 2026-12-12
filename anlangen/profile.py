"""画像推演（核心层基础版）。

从课表/工作安排文本推演出"这是一个什么样的群体"，生成初版重点模板建议。
关键原则：**人主引擎辅** —— 这里只给建议，用户随时覆盖。
专业版演化能力见 anlangen/pro/evolution.py。
"""

from __future__ import annotations

import re
from typing import Dict, List, Tuple

from .models import Profile, Template


# 群体信号词 -> 建议模板类型 + 关键词
_SIGNALS: Dict[str, Tuple[str, List[str]]] = {
    "金融": ("实习", ["金融", "实习", "校招", "券商", "银行"]),
    "计算机": ("实习", ["计算机", "算法", "开发", "校招", "实习"]),
    "土地": ("政策", ["土地", "规划", "政策", "自然资源"]),
    "求职": ("实习", ["实习", "校招", "招聘", "截止"]),
    "创业": ("商机", ["招标", "采购", "合作", "商机"]),
    "中小企业": ("商机", ["招标", "采购", "预算", "商机"]),
}


def infer(text: str) -> Profile:
    """从课表/工作安排等文本推演画像。"""
    hits: List[str] = []
    kw: List[str] = []
    for signal, (_, words) in _SIGNALS.items():
        if signal in text:
            hits.append(signal)
            kw.extend(words)
    # 从时间/周次信息推断"学生"身份
    is_student = bool(re.search(r"周[一二三四五六日]|第\d+周|课表|上课", text))
    group = ""
    if hits and is_student:
        group = f"{'/'.join(hits)}方向的学生"
    elif hits:
        group = f"关注{'/'.join(hits)}的用户"
    elif is_student:
        group = "在校学生"
    else:
        group = "通用用户"
    return Profile(group_hint=group, keywords=list(dict.fromkeys(kw)),
                   signals={"matched": hits, "student": is_student})


def suggest_template(profile: Profile) -> Template:
    """由画像给出初版模板建议——仅建议，人可改。"""
    for signal, (tmpl_name, _) in _SIGNALS.items():
        if signal in profile.group_hint:
            return {
                "实习": Template.internship(),
                "商机": Template.business(),
                "政策": Template.policy(),
            }[tmpl_name]
    return Template("通用", ["标题", "时间", "要点"], profile.keywords[:5],
                    "画像推演的初版建议，请人工确认")

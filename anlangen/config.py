"""配置与常量。半衰期档位借鉴记忆科学，见 docs/PRINCIPLES.md。"""

from __future__ import annotations

# 礼貌 UA：真实、可识别，便于站点管理员联系（占位邮箱请自行替换）
USER_AGENT = (
    "Mozilla/5.0 (compatible; anlangen/0.1; "
    "+https://github.com/Laanlangen/anlangen; contact: Laanlangen@users.noreply.github.com)"
)

# 请求超时（秒）
TIMEOUT = 12

# 每站最小请求间隔（秒），robots.txt 的 Crawl-delay 更大则取大值
DEFAULT_CRAWL_DELAY = 3.0

# 球式反弹：随机停顿范围（秒）
JITTER_MIN = 2.0
JITTER_MAX = 8.0

# 时间窗档位（天）
TIME_WINDOWS = {"3d": 3, "5d": 5, "1w": 7, "1m": 30}

# 半衰期档位（天）：借鉴艾宾浩斯间隔与业务时效
HALF_LIFE = {
    "实习": 7,
    "商机": 14,
    "政策": 30,
    "默认": 14,
}

# 重要情报回看节奏（天）：记忆科学经典间隔
REVIEW_INTERVALS = [1, 3, 7, 30]

# 打分权重：α·语义相关 + (1-α)·时间衰减
ALPHA = 0.6

# 时间衰减底
DECAY_BASE = 0.5

# 正文抽取最小长度（过短视为无效）
MIN_BODY_LEN = 40

# 数据目录：桌面安装包用 ANLANGEN_DATA_DIR 指向包外持久目录，升级源码不丢数据
import os as _os
DATA_DIR = (_os.environ.get("ANLANGEN_DATA_DIR") or "data").rstrip("/\\") or "data"
STORE_FILE = _os.path.join(DATA_DIR, "store.json")
AUDIT_FILE = _os.path.join(DATA_DIR, "audit.jsonl")
REPORT_FILE = _os.path.join(DATA_DIR, "report.md")

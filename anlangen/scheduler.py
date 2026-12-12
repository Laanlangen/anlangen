"""球式反弹调度：降低高并发靠工程调度，不是靠隐喻。

同一用户站点：串行 + 随机停顿(jitter) + 每站限速 + 错峰窗口。
每一站完成立即回流提炼，用户不空等。
"""

from __future__ import annotations

import random
import time
from datetime import datetime
from typing import Callable, List, TypeVar

from .config import DEFAULT_CRAWL_DELAY, JITTER_MIN, JITTER_MAX
from .models import Source

T = TypeVar("T")


class BallScheduler:
    """球式反弹调度器。

    real_time=True 时按文档 §6.3 真正执行 2-8 秒随机停顿与每站限速；
    real_time=False（默认）时压缩为 0.05 秒，仅供演示快速验证调度顺序。
    """

    def __init__(self, jitter: bool = True, quiet_window: tuple = None,
                 crawl_delay: float = DEFAULT_CRAWL_DELAY, real_time: bool = False):
        self.jitter = jitter
        self.quiet_window = quiet_window   # (start_hour, end_hour) 错峰，如 (8, 18) 表示只在这之外抓
        self.crawl_delay = crawl_delay
        self.real_time = real_time
        self.log: List[dict] = []

    def _should_wait_for_window(self, now: datetime) -> float:
        """错峰：若在活跃时段内，返回需等待秒数（简化：仅记录，不真正长睡）。"""
        if not self.quiet_window:
            return 0.0
        start, end = self.quiet_window
        h = now.hour
        if start <= h < end:
            # 计算到 end 点的秒数，封顶避免测试卡住
            return min(3600, ((end - h) * 3600))
        return 0.0

    def run(self, sources: List[Source], task: Callable[[Source], T]) -> List[T]:
        """串行访问所有站点，执行 task，返回每个结果。"""
        results: List[T] = []
        for i, src in enumerate(sources):
            if not src.enabled:
                continue
            wait = self._should_wait_for_window(datetime.now())
            if wait > 0 and i == 0:  # 演示：仅第一站记录错峰决定，不实际长睡
                self.log.append({"event": "offpeak_want_wait", "seconds": wait})
            if i > 0 and self.jitter:
                pause = random.uniform(JITTER_MIN, JITTER_MAX)
                pause = max(pause, self.crawl_delay)
                self.log.append({"event": "jitter", "seconds": round(pause, 2),
                                 "source": src.url,
                                 "mode": "real" if self.real_time else "demo"})
                # 真实采集严格按文档限速；演示模式压缩以便快速验证调度顺序
                time.sleep(pause if self.real_time else min(pause, 0.05))
            else:
                self.log.append({"event": "visit", "source": src.url})
            try:
                results.append(task(src))
            except Exception as e:
                self.log.append({"event": "error", "source": src.url, "error": str(e)})
        return results

    def stats(self) -> dict:
        return {"visits": sum(1 for x in self.log if x["event"] in ("visit", "jitter")),
                "errors": sum(1 for x in self.log if x["event"] == "error"),
                "log": self.log}

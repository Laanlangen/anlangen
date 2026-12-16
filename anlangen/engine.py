"""主引擎：串联全链路。

朴实版（核心层）：probe → discover → extract → timefilter → distill → report
专业版（pro 层，可选启用）：quality 四维评分 + alerting 告警 + evolution 画像演化
                          + borrow 关键词理解 + internal 内部授权

设计原则：
  - 核心层零依赖，clone 即跑
  - pro 层是一等公民的能力增强，不是装饰；启用了就走完整专业流程
  - 人主引擎辅：画像/模板只给建议，人可覆盖
"""

from __future__ import annotations

import hashlib
from datetime import datetime, timezone
from typing import Dict, List, Optional, Tuple

from . import probe as probe_mod
from . import discovery, extract, timefilter, distill, report, profile as profile_mod, render as render_mod
from .config import TIME_WINDOWS, REPORT_FILE
from .models import Source, Template, Intel, Article, Profile
from .store import Store
from .scheduler import BallScheduler


class Engine:
    def __init__(self, store: Optional[Store] = None, use_pro: bool = False,
                 offline: bool = False, owner: str = ""):
        self.store = store or Store()
        self.use_pro = use_pro
        self.offline = offline
        self.owner = owner or ""
        self._demo_pages = {}
        if offline:
            try:
                from .demo_data import DEMO_PAGES
                self._demo_pages = DEMO_PAGES
            except Exception:
                pass
        self._pro = None
        if use_pro:
            try:
                from .pro import QualityScorer, AlertEngine, ProfileEvolution, KeywordBorrow
                self._pro = {
                    "quality": QualityScorer(),
                    "alert": AlertEngine(quiet_hours=(23, 7)),
                    "evolution": ProfileEvolution(),
                    "borrow": KeywordBorrow(),
                }
            except Exception as e:
                self._pro = None
                self.use_pro = False
                self.store.audit({"event": "pro_unavailable", "error": str(e)})

    # ---------- 信源管理 ----------
    def add_source(self, source: Source, do_probe: bool = True) -> Dict:
        # 内置演示页：无论是否离线模式都按 offline 处理（无网络也能添加）
        note = ""
        try:
            from .demo_data import DEMO_PAGES
            is_demo = source.url in DEMO_PAGES
            if is_demo:
                self._demo_pages = DEMO_PAGES
        except Exception:
            is_demo = False
        if is_demo:
            info = {"orientation": "offline", "ok": True, "evidence": "内置演示页（离线，无需网络）"}
            source.orientation = "offline"
            source.enabled = True
        elif self.offline and source.url in self._demo_pages:
            info = {"orientation": "offline", "ok": True, "evidence": "内置演示页（离线）"}
            source.orientation = "offline"
            source.enabled = True
        elif do_probe:
            info = probe_mod.probe(source.url)
            source.orientation = info.get("orientation", "auto")
            ok = info.get("ok", True)
            if source.orientation == "render":
                # 渲染层：本机有 Chrome/Edge/Chromium 且未关闭，就能收；否则如实标「需浏览器渲染」
                source.enabled = ok and render_mod.available()
                note = "" if source.enabled else "渲染层不可用：未检测到本机 Chrome/Edge/Chromium（可设 ANLANGEN_BROWSER）"
            elif source.orientation == "login":
                source.enabled = False
                note = "需登录，不自动抓取"
            else:
                source.enabled = ok
        else:
            info = {"orientation": source.orientation, "ok": True}
            if source.orientation == "render" and not render_mod.available():
                source.enabled = False
                note = "渲染层不可用：未检测到本机 Chrome/Edge/Chromium"
        self.store.put_source(source, self.owner)
        self.store.audit({"event": "add_source", "url": source.url,
                          "orientation": source.orientation, "evidence": info.get("evidence", "")})
        return {"url": source.url, "orientation": source.orientation,
                "evidence": info.get("evidence", ""),
                "note": note,
                "ok": info.get("ok", False)}

    def probe_only(self, url: str) -> Dict:
        return probe_mod.probe(url)

    def list_sources(self) -> List[Source]:
        return self.store.get_sources(self.owner or None, include_shared=True)

    def remove_source(self, url: str) -> bool:
        return self.store.remove_source(url, self.owner or None)

    # ---------- 画像与模板 ----------
    def infer_profile(self, schedule_text: str) -> Profile:
        p = profile_mod.infer(schedule_text)
        self.store.put_profile(p)
        return p

    def suggest_template(self) -> Template:
        p = self.store.get_profile()
        t = profile_mod.suggest_template(p)
        self.store.put_template(t)
        return t

    def save_template(self, t: Template) -> None:
        self.store.put_template(t)   # 人定义优先

    # ---------- 主链 ----------
    def run(self, days: int = 7, template: Optional[Template] = None,
            keywords: Optional[List[str]] = None,
            use_scheduler: bool = True, real_time: bool = False,
            progress=None) -> Dict:
        """跑主链，返回 {intel, report, audit, pro_stats}。

        real_time=True：按文档严格限速（每站 2-8 秒），用于真实采集；
        progress(done, total, url)：可选进度回调，供后台任务上报。
        """
        # 演示模式：只跑内置样例页，绝不碰用户真实信源。
        # 否则库里有几百个站时「演示采集」会去真抓，变慢甚至被卡死。
        if self.offline and self._demo_pages:
            sources = []
            for url, page in self._demo_pages.items():
                src = Source(url=url, category=page.get("category", "校内"))
                src.orientation = "offline"
                src.enabled = True
                sources.append(src)
        else:
            sources = [s for s in self.store.get_sources(self.owner or None, include_shared=True) if s.enabled]
        template = template or (self.store.get_templates() or [Template.internship()])[0]
        kws = keywords or template.keywords

        # 专业层：关键词理解（反客为主）
        if self.use_pro and self._pro:
            kws = self._pro["borrow"].expand(" ".join(kws)) or kws

        scheduler = BallScheduler(jitter=use_scheduler, real_time=real_time)
        collected: List[Tuple[Intel, Source]] = []
        total = len(sources)
        done = [0]

        def task(src: Source):
            # 上报「正在抓这一个」：前端的拓扑节点据此实时亮灯
            if progress:
                try:
                    progress(done[0], total, src.url)
                except Exception:
                    pass
            r = self._process_one(src, template, kws, days)
            done[0] += 1
            if progress:
                try:
                    progress(done[0], total, src.url)
                except Exception:
                    pass
            return r

        results = scheduler.run(sources, task)
        for r in results:
            if r:
                collected.append(r)

        intel = [x for x, _ in collected]
        intel.sort(key=lambda x: -x.score)

        # 专业层：质量重排 + 告警分级
        pro_stats = None
        if self.use_pro and self._pro:
            rescored = []
            for x, src in collected:
                art = Article(title=x.title, body=" ".join(x.highlights), url=x.url,
                              publish_time=x.publish_time, time_source=x.time_source)
                age, trusted = timefilter.age_days(art)
                q = self._pro["quality"].score(art, src, kws,
                                               age if trusted else 999)
                x.score = q.overall()
                rescored.append((x, self._pro["quality"].grade(x.score)))
            intel.sort(key=lambda x: -x.score)
            for x, grade in rescored:
                self._pro["alert"].evaluate(x, x.score)
            pro_stats = {
                "quality_grades": {g: sum(1 for _, gg in rescored if gg == g)
                                   for g in ["A-推送", "B-备选", "C-归档", "D-丢弃"]},
                "alerts": self._pro["alert"].stats(),
                "digest": self._pro["alert"].daily_digest(),
            }

        md = report.generate(intel, template_name=template.name)
        if not self.owner:
            # 只有站主自己的运行才落到公共日报；访客的日报由服务端按人存
            try:
                with open(REPORT_FILE, "w", encoding="utf-8") as f:
                    f.write(md)
            except Exception as e:
                self.store.audit({"event": "report_write_error", "error": str(e)})

        self.store.audit({"event": "run", "days": days, "sources": len(sources),
                          "intel": len(intel), "use_pro": self.use_pro})
        return {
            "intel": [x.to_dict() for x in intel],
            "report": md,
            "stats": scheduler.stats(),
            "pro_stats": pro_stats,
            "extractor": extract.using_pro_extractor() and "trafilatura" or "builtin",
            "mode": "real" if real_time else "demo",
            "sources_total": total,
            "sources_visited": scheduler.stats()["visits"],
        }

    def _process_one(self, src: Source, template: Template,
                     kws: List[str], days: int) -> Optional[Tuple[Intel, Source]]:
        # 离线演示模式：直接用内置样例 HTML 走同样的抽取/提炼链路
        if src.orientation == "offline" and src.url in self._demo_pages:
            page = self._demo_pages[src.url]
            self.store.audit({"event": "fetch_offline", "url": src.url, "status": 200})
            art = extract.extract(page["html"], src.url, page["headers"],
                                  datetime.now(timezone.utc).isoformat(), kws)
            intel, trusted, reason = distill.distill(art, src, template, kws, days)
            if intel.score < 0.15 and not intel.highlights:
                return None
            return intel, src

        # 合规检查（专业版严格，朴实版也做基础检查）
        from . import compliance
        cp = compliance.check(src.url)
        self.store.audit({"event": "compliance", "url": src.url, **cp.to_dict()})
        if not cp.allowed:
            return None

        # 渲染层（可选）：公开页 JS 渲染后取 DOM；无浏览器/关闭时如实跳过
        if src.orientation == "render":
            rr = render_mod.render_html(src.url)
            self.store.audit({"event": "render", "url": src.url,
                              "ok": bool(rr.get("ok")), "backend": rr.get("backend", ""),
                              "bytes": rr.get("bytes", 0), "reason": rr.get("reason", "")})
            if not rr.get("ok"):
                return None
            body = rr.get("html", "")
            h = hashlib.sha256(body.encode("utf-8", "ignore")).hexdigest()
            if src.content_hash and src.content_hash == h:
                self.store.audit({"event": "render_unchanged", "url": src.url})
                return None
            src.content_hash = h
            src.last_modified = datetime.now(timezone.utc).isoformat()
            self.store.put_source(src, self.owner)
            art = extract.extract(body, src.url, {"Content-Type": "text/html; charset=utf-8"},
                                  datetime.now(timezone.utc).isoformat(), kws)
            intel, trusted, reason = distill.distill(art, src, template, kws, days)
            if intel.score < 0.15 and not intel.highlights:
                return None
            return intel, src

        # login 朝向：不绕登录，标记跳过
        if src.orientation == "login":
            self.store.audit({"event": "skip_pro_only", "url": src.url,
                              "orientation": src.orientation})
            return None

        fr = discovery.fetch_compare(src)
        self.store.audit({"event": "fetch", "url": src.url, **fr.to_dict()})
        self.store.put_source(src, self.owner)   # 持久化 ETag/hash
        if not fr.changed or not fr.body:
            return None

        art = extract.extract(fr.body, src.url, fr.headers,
                              datetime.now(timezone.utc).isoformat(), kws)
        intel, trusted, reason = distill.distill(art, src, template, kws, days)
        # 无关键词命中且分数过低 -> 不推送
        if intel.score < 0.15 and not intel.highlights:
            return None
        return intel, src

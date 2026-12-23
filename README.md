# anlangen

## English Summary

**anlangen** is a local-first workbench for trade intelligence and trade-document processing: it watches the sources you trust, extracts structured fields with traceable source offsets, and runs bilingual localization QA — keeping files local unless you explicitly approve an outbound call.

**Real local run (actual UI, not mockups; all sample data is fictional; UI is Chinese):**

![Enterprise Brain: 18 fields extracted from a sample SWIFT MT700 documentary credit](docs/demo_brain.png)

*Enterprise Brain — a sample SWIFT MT700 documentary credit → 18 fields extracted by deterministic rules (18 auto, 0 to review), each with source offset and rule id.*

![Localization QA: 3 segments checked, 2 errors and 1 warning](docs/demo_lqa.png)

*Localization QA — 3-segment EN→ZH sample → 2 errors + 1 warning (terminology consistency, forbidden term, number mismatch); 1 termbase entry applied.*

**What it does**
- **Mirror topology + incremental discovery:** five source adapters (`rss` / `sitemap` / `incremental` / `render` / `login`); conditional GET (`ETag` / `Last-Modified`) with content-hash incremental diff; time-window + half-life filtering (internships 7 days, leads 14 days, policy 30 days).
- **Multilingual query expansion + official source packs:** one request expands into up to 30 `{keyword, language, country}` tuples; 20 markets and 62 official sources built in.
- **Enterprise rule brain (Phases 1–4):** deterministic regex extraction with source offsets; weak supervision (0.5 confidence on accepted documents, error-driven re-teaching, duplicate guard); layout memory + anchor templates; TF-IDF n-gram + centroid cosine classifier; TextRank + 18 features + logistic regression key-sentence scoring; Wilson 95% CI calibration with Beta smoothing; red/blue dual channel with local masking and a tamper-evident hash-chained outbound ledger.
- **Rendering layer & OCR fallback:** JS-rendered pages fall back to local headless Edge / Chrome (no Playwright / Selenium); scanned images and textless PDFs go through RapidOCR / Tesseract backends.
- **Localization QA (merged into the same workbench):** 9 rule families with segment-level findings; per-client / per-industry termbases; translation memory with exact + fuzzy matching (threshold 0.80) that refuses to reuse translations when numbers or placeholders differ; layout reconstruction (docx/HTML tables, repeated headers/footers); 20 input formats.

**Verified locally**
- `202` automated tests pass: `python -m unittest discover -s tests -q`.
- Windows desktop build: bundled Python runtime, localhost-only server, auto-issued owner token, offline updater that replaces `app/` and keeps `data/`.

**Quick start**
```bash
git clone https://github.com/Laanlangen/anlangen.git
cd anlangen
python server.py
# run tests
python -m unittest discover -s tests -q
```

Chinese documentation continues below. Companion repository: [Laanlangen/anlangen-lqa](https://github.com/Laanlangen/anlangen-lqa) (localization QA engine, also merged into `/lqa` of this workbench).

---


> **精准情报引擎**——圈定你信任的网站，按时间窗发现更新，抽取正文，按你的模板提炼重点，只把结论推给你，而不是把链接堆给你。

[![Python 3.10+](https://img.shields.io/badge/python-3.10%2B-blue.svg)](https://www.python.org/)
[![License: Apache-2.0](https://img.shields.io/badge/License-Apache%202.0-green.svg)](./LICENSE)
[![zero-dependency](https://img.shields.io/badge/dependencies-standard%20library-orange.svg)](#安装)

anlangen 不是一个搜索引擎，也不是又一个 RSS 阅读器。它解决一个具体问题：**当你已经知道该信哪些网站时，如何低成本、合规、持续地从它们里面拿到"最近发生的、对你有用的、被提炼过的"情报。**

![anlangen 情报日报样例](docs/screenshot.png)

> 这就是它交给你的东西：一张日报，每条只有重点字段（岗位/地点/截止日期/是否留用），不是一堆待你点开的链接。

工作台内置 **235 个网站库**（图片资源 178 + 国内公开官网 57，20 个分类），可搜索、按分类筛选、一键全部导入为信源；盗版资源站（Anna's Archive / Sci-Hub / Z-Library）默认合规排除，不进采集。

![anlangen 网站库](docs/screenshot_sites.png)

---

## 为什么做这个

学生找实习、中小企业盯商机、团队收素材、研究者跟政策——都面临同一个困境：信息分散在几十个网站，刷新快、过期也快，人工逐个刷是一个每天重复、耗时且低效的动作。通用大模型搜索不区分网页新旧、不管信源是谁、把一堆链接丢给你。

anlangen 的做法是反过来：**先圈定信源，再按时间窗锁定，再只提炼重点。** 这就是它的全部。

---

## 五个核心机制

| 机制 | 说明 |
|---|---|
| **镜像拓扑（机制名）** | 每个网站是一面"镜子"，有一个 `orientation`（朝向/适配器）：`rss` / `sitemap` / `incremental` / `render` / `login`。先按网站特点确定朝向，再访问——不是一把钥匙开所有锁。 |
| **增量发现** | 用 `ETag` / `Last-Modified` 条件请求只问"变没变"，没变就跳过（HTTP 304）；拿不到时间戳的网站用内容哈希 + 首日基线，仅在"内容变化且命中关键词"时标记。 |
| **时间窗 + 半衰期** | `3天/5天/1月` 过滤借鉴记忆科学的间隔规律设定半衰期（见 [原理文档](docs/PRINCIPLES.md)）：实习 7 天、商机 14 天、政策 30 天，重要情报按 `1/3/7/30` 天回看。 |
| **重点模板（人主引擎辅）** | "什么算重点"由人定义。系统可按画像推演初版模板、支持导入文件学习，但**人始终为主**——实习看截止日期，商机看预算，政策看数字。 |
| **球式反弹调度** | 降低高并发靠的是工程调度，不是隐喻：同一用户站点串行访问 + 随机停顿 + 每站限速 + 错峰。降低对目标站的压力，也降低被封风险。 |

完整设计见 [架构文档](docs/ARCHITECTURE.md) 与 [V2 设计文档](../output/情报引擎_双层架构设计文档_V2整合版.md)。

---

## 合规优先（重要）

anlangen 走**合规阶梯**，从最推荐到最不推荐：

1. 官方 API / 开放数据
2. RSS / RSS-Bridge / sitemap
3. `robots.txt`（RFC 9309）+ 限速 + 错峰
4. 真实浏览器渲染（引擎内置 `anlangen/render.py`：调用本机已装 Chrome/Edge/Chromium 无头渲染，只跑探测为 `render` 的公开页，不碰需登录的站）
5. 企业内部授权部署（密钥准入 + 审计，**私有交付**）

**本项目默认不伪造指纹、不做代理池、不绕过付费墙、不绕过验证码。** 它面向公开、授权、礼貌的数据访问。使用者需自行遵守目标网站的服务条款与所在地区法规。详见 [合规说明](docs/COMPLIANCE.md)。

---

## 安装

**零依赖**——只需要 Python 3.10+，不需要 pip install 任何东西。接入真实网站见 [ONLINE.md](docs/ONLINE.md)。

```bash
git clone https://github.com/Laanlangen/anlangen.git
cd anlangen
python demo.py          # 命令行跑通演示
python server.py        # 启动 Web 工作台，浏览器打开 http://127.0.0.1:8766
```

如需更高质量的正文抽取，可**可选**安装 `trafilatura`（不装则自动降级到内置抽取器）：

```bash
pip install -r requirements-pro.txt
```

> **两版并行**：核心层（`anlangen/*.py`）零依赖、clone 即跑；专业层（`anlangen/pro/`）是一等公民的能力增强——告警系统、四维质量评分、画像演化、反客为主关键词，需装 pro 依赖启用（`python demo.py --pro`）。这是刻意的分层：**朴实版保证普适，专业版保证高度**，不为普适性牺牲质量。见 [ARCHITECTURE.md](docs/ARCHITECTURE.md)。

---

## 快速开始

### 1. 命令行演示

```bash
python demo.py
```

会用内置的演示站点跑通全链路：探测朝向 → 增量发现 → 时间窗过滤 → 正文抽取 → 按模板提炼 → 生成情报日报，并把日报写到 `data/demo_report.md`。

### 2. Web 工作台

```bash
python server.py
```

浏览器打开 `http://127.0.0.1:8766`，可以：
- 添加网站（自动探测朝向）
- 选择时间窗（3 天 / 5 天 / 1 月）
- 选择或自定义重点模板（**树状分类**：板块 › 类别 › 环节，逐层点或直接搜；
  现场表是《职业赛道与岗位词条库》：8 板块 / 48 类别 / 189 环节 / 569 条词条）
- 一句话需求 → 扩展检索词 → 在**你圈定的网站里**找（模型只做理解，不替你全网搜）
- 多领域并行采集，各自显示进度；真实采集按文档每站限速 2–8 秒
- 日程（按星期 × 时段）+ 每日待办；**截图识别**自动填充
- 站主看板 `/admin`：多少人用、省了多少时间、一键导出
- 查看每次采集的请求元数据（可审计）

### 3. 作为库调用

```python
from anlangen.engine import Engine
from anlangen.models import Source, Template

engine = Engine()
engine.add_source(Source(url="https://example.edu.cn/jobs", category="校内"))
result = engine.run(days=7, template=Template.internship())
for intel in result:
    print(intel.title, intel.highlights)
```

---

## 目录结构

```
anlangen/
├── README.md                 本文件
├── LICENSE                   Apache-2.0
├── requirements-optional.txt 可选增强依赖
├── demo.py                   命令行演示
├── server.py                 Web 服务（标准库 http.server）
├── anlangen/                 核心包
│   ├── models.py             数据模型（Source/Template/Intel/Profile）
│   ├── config.py             配置与常量（半衰期档位等）
│   ├── store.py              JSON 持久化
│   ├── probe.py              镜像朝向探测
│   ├── discovery.py          增量发现（ETag/Last-Modified/hash）
│   ├── extract.py            正文抽取（内置 + 可选 trafilatura）
│   ├── timefilter.py         时间窗与半衰期打分
│   ├── profile.py            画像推演（课表/工作安排 → 初版模板）
│   ├── distill.py            重点提炼（模板 + 关键词）
│   ├── scheduler.py          球式反弹调度（串行/限速/错峰）
│   ├── compliance.py         robots.txt / RFC 9309 检查
│   ├── engine.py             主引擎串联
│   ├── llm.py                关键词借喻（BYOK，服务端不存 Key）
│   ├── vision.py             截图 → 日程/待办（视觉模型 + 规则解析）
│   ├── impact.py             站主看板指标与效率口径
│   └── report.py             情报日报生成
├── web/                      前端（原生 HTML/CSS/JS）
│   ├── index.html            工作台
│   ├── style.css
│   ├── app.js
│   ├── admin.html            站主看板（令牌门禁）
│   └── admin.js
├── data/                     数据与样例
│   ├── demo_sources.json
│   └── demo_report.md（运行后生成）
├── docs/
│   ├── ARCHITECTURE.md       架构设计
│   ├── PRINCIPLES.md         底层原理与前沿出处
│   ├── COMPLIANCE.md         合规说明
│   ├── ORIGINALITY.md        原创性声明
│   └── API.md                接口文档
└── tests/
    ├── test_engine.py        单元测试（标准库 unittest）
    └── test_vision.py        截图解析与看板口径
```

---

## 测试

```bash
python -m unittest discover -s tests -v
```

---

## 渲染层与扫描件 OCR（可选能力，不装也能跑）

**浏览器渲染层 `anlangen/render.py`**——不加 Playwright/Selenium 依赖，直接调用本机已装的 Chrome / Edge / Chromium（`--headless=new --dump-dom`）：
- 探测为 `render` 的站点（首屏无正文、靠 JS 渲染）自动走渲染层；渲染后与上次内容哈希比对，没变不重复提炼；成功后写入审计 `event:"render"`。
- 找不到浏览器时如实标「渲染层不可用」（`add_source` 返回 `note`），不假装抓到了；`ANLANGEN_BROWSER` 可指定浏览器路径，`ANLANGEN_RENDER=0` 可关闭，`ANLANGEN_RENDER_TIMEOUT` / `ANLANGEN_RENDER_BUDGET_MS` 调超时与等待预算。
- `login` 朝向不归渲染层管（不绕登录）；渲染前仍过 `compliance` 合规检查。
- 实测：本机 Edge 无头渲染 `https://example.com` 返回 1,994 字节 DOM。

**扫描件 OCR `anlangen/ocr.py`**——图片（png/jpg/bmp/tif/webp）与无文字层 PDF 都能进文档解析（`docparse.parse_bytes`）：
- 后端按优先级：RapidOCR（`pip install rapidocr_onnxruntime`，纯本地）→ Tesseract CLI（PATH 或 `ANLANGEN_TESSERACT`，语言 `ANLANGEN_OCR_LANG` 默认 `chi_sim+eng`）。
- PDF 逐页光栅化需 `pypdfium2` + Pillow（上限 `ANLANGEN_OCR_MAX_PAGES`，默认 20 页）；有文字层的 PDF 仍走文字层，不触发 OCR。
- 本机没有 OCR 后端时明确返回原因（不编正文）；解析结果附 `ocr:{backend,pages,chars}` 供核查。
- 接入点：文档库上传、`tools/brain.py`、`tools/import_docs.py` 都经 `docparse.parse_bytes`，自动获得 OCR 能力。

---

## 大模型借喻（反客为主 · 核心，不是增强项）

反客为主不是"让模型上网搜"，而是把模型用在**理解一句自然语言需求**上——
把它翻成"在这批圈定站点里该找什么"的词表，检索仍然只发生在你选的网站上。
模型负责理解，边界由你划，检索由引擎在范围内完成。

这一层没有替代品。分类树（569 条）再全也只是模板：它决定字段、决定挂哪个枝、
给模型一个赛道先验；而"用户没想到的同义说法、具体实体、上位/下位词"只能由模型
当场想出来。所以接模型不是可选项，是产品形态本身。

配置任意 OpenAI 兼容服务（DeepSeek / 智谱 / 通义 / Moonshot / 本地 Ollama）：

    # 智谱 GLM-4-Flash（有免费额度，学生最省）
    export ANLANGEN_LLM_PROVIDER=zhipu
    export ANLANGEN_LLM_KEY=你的key

    # 或 DeepSeek（便宜、中文稳）
    export ANLANGEN_LLM_PROVIDER=deepseek
    export ANLANGEN_LLM_KEY=你的key

没配 key 时不会装作能用：接口返回 `"source": "dict"|"split"` 并带 `"need_llm": true`，
界面来源行写「未接大模型：词面兜底，不是借喻」，同时把「填 Key」的入口展开到你眼前，
填完自动重跑刚才那一句。两种降级原因（未配置 / 配了但调用失败）分开标注。

### 多国多语种扩词与国家信源包（外贸抓新）

`POST /api/expand/i18n`（或 `python tools/expand_i18n.py "需求" --markets SA,AE --with-sources`）把一句话扩成最多 30 个 `{kw, lang, country}`：
- 每个目标市场给当地官方语言（阿拉伯语/葡语/西语/日语/越南语…）的实际检索说法 + 英文国际贸易词；未指定市场时模型推断 3 个最相关市场 + `GLOBAL`。
- `data/sources/<ISO国家码>.json`：20 个市场（US/GB/DE/FR/ES/NL/IT/AE/SA/BR/MX/CA/AU/JP/KR/IN/VN/TR/SG/EU）共 62 个官方信源种子（海关/贸易部/公报/统计/监管），字段 `name/name_zh/url/category/lang/trust/focus`；接口 `GET /api/sources/packs`、`GET /api/sources/pack?country=SA`（支持中文名），`sources_for()` 按国家合并去重并附 `country_name_zh`。这些是候选官方源，导入前仍走引擎 probe 与 robots 合规检查。
- 模型返回的 `country` 若命中信源包，`/api/expand/i18n` 会一并返回对应 `sources`；无 Key 直接拒绝（`need_llm:true`），不输出假词；模型失败时才用 `KeywordBorrow` 兜底并标 `degraded:"crash"`。

### 分类树与大模型：一张是地图，一个是向导（分工不可变）

词条库（`data/categories.json`，出厂 569 条）很强很全，但它**只是一个模板**。
它决定字段长什么样、这次该挂到哪个枝、给模型一个赛道先验；它不负责"想到新说法"。

    模型（llm）   → 出词。用户没想到的同义、实体、上下位词，只能从这里来
    分类树        → 坐标。告诉模型"你在 D 外贸出海 › 市场准入 这条赛道上"，别扩到别的行业
    词典 / 拆词   → 断电兜底。无 key、超时、配额满了才出场，且 source 如实写 dict / split

顺序是写死的，不是约定：**先问模型，模型答不上来才查表**。分类树的词条会进模型
提示当参考（并明确要求"不要原样复述"），但永远不会被当成结果直接返回——否则
就是把卖点从"模型扩词"偷换成"查表"。

`tests/test_llm_priority.py` 守这条线：词典能命中的词也必须先走模型；模型失败时
`source` 不许标成 `llm`；无 key 时一次网络请求都不许发。

对应接口：`POST /api/expand`（一句话需求 → 词表）、`POST /api/llm/selftest`（实测能否接通）、
`GET /api/llm/status`（当前模型状态）。

「保存并实测」走 `selftest`：真发一次最小请求，返回模型名、耗时与样例词。
只证明「环境变量非空」不算接通——要能证明它**想得出词**。

---

## 截图识别：日程与待办（两条路，都不花站主的钱）

课程表、排班表、会议通知、工作汇报——截一张图丢进「日程」页，识别后勾选导入。

| 路线 | 怎么做 | 成本 | 图片去哪 |
| --- | --- | --- | --- |
| A 本机 OCR → 规则解析 | 浏览器 Tesseract.js（chi_sim+eng）出文字，服务端规则拆成时间/事项 | **0 元** | 不出你的电脑 |
| B 视觉模型直读 | 请求自带 Key（qwen-vl / GLM-4V / GPT-4o-mini / llava），模型回严格 JSON | 花**调用者自己**的额度 | 只发给你自己的服务商 |

两条路的输出形状一致：`{"blocks":[{weekday,start_hour,end_hour,label}], "todos":[{date,text}]}`。
能认的写法：`周一 / 星期三 / 礼拜5`、`9:00-11:00 / 9点-11点 / 14时到16时 / 20:30~22:00`、
`3月5日 / 2026-03-05`；认不出时间的独立一行当待办，页码与纯符号会被丢掉（`tests/test_vision.py` 覆盖）。
「识别目标」选「只抽待办」时，日报截图里带时间的事件也收进待办，不占周历。

为什么规则解析放在服务端：本地 OCR 和手动粘贴共用同一份实现，不会两边漂移，可测，且零 token。

---

## 站主看板与数据导出（履历 / 企业展示）

`/admin` 需要站主令牌（启动日志打印，或 `data/admin_token.txt`；云端用 `ANLANGEN_ADMIN_TOKEN` 指定）。
看板把匿名记录算成两组数，分开标注，绝不混：

- **实测**：独立设备数、近 7 天活跃、采集轮次、提炼条数、圈定信源、待办完成率、众包贡献
- **估算**：每轮采集替代人工 25 分钟 × 轮次、每条情报通读 3 分钟 × 条数、每次登记信源 4 分钟 × 次数
  —— 三个系数在看板上可改，导出的 Markdown 里把算式原样写出，别人可以自己复算

导出四件，**都能离线**：

- `GET /api/admin/export?fmt=html&token=…` → 单文件离线报告（样式内嵌，双击就能给企业/面试官看）
- `GET /api/admin/export?fmt=md&token=…` → GitHub README 可直接贴的表格 + 口径说明
- `GET /api/admin/export?fmt=json&token=…` → `events / visits / todos / blocks / contributions / sources` 全表
- `GET /api/admin/export?fmt=csv&token=…` → 动作分布 CSV

数据始终在你自己的库（SQLite）；要放到 GitHub 做项目展示，是**你主动导出**这一步，不是平台默认采集。

### 匿名身份：能证明「真有一个人在」，但不指认是谁

没有微信授权登录时，一个前端自己 `Math.random()` 出来的 ID 不能当证据——清缓存就变、别人也能伪造。
所以这里做了两层（`anlangen/identity.py`）：

1. **服务端签名令牌**：设备号由服务端 HMAC-SHA256 签发（密钥 `data/id_secret.txt` 或 `ANLANGEN_ID_SECRET`），
   之后每个请求带签名。改一位就验不过，记一次 `id_tamper`。看板把「已验证设备」与「未签名老记录」分开计数。
2. **指纹归并**：设备号会因清缓存/换浏览器而变，所以同时上报弱指纹
   （canvas、时区、语言、屏幕、平台、核数），相似度 ≥ 0.72 视为同一个人，归并成一个 `person`。
   看板显示的是「独立真人」而不是「设备台数」，并列出「一人多设备」归并了几人。

隐私底线：不存 IP 原文（只存单向哈希前 8 位，用于判断是否同一出口网络）、不存 UA 全串、不存内容、不做跨站跟踪。
能力边界也写明：清缓存 + 换设备 + 换网络会被算成两个人——宁可高估人数，也不假装能追踪到个人。

### 分享出去的，是各自独立的一份

同一个链接发给十个人，他们**不会**看到你圈定的信源、采出来的日报、排好的日程，
也看不到热度榜（热度是站主挑公共库用的，个体只看到「我贡献了几个站」）。

做法很轻：所有个人数据（信源 / 日报 / 上次结果 / 待办 / 时间段 / 采集任务）都带一个 `owner`，
取值是上一步指纹归并出来的 `person`。同一个人换浏览器还是同一份；不同的人即使加同一个站，
也是各存一行（`sources` 主键从 `url` 改成 `(url, owner)`，老库启动时自动重建，不用手工迁移）。

三条边界要讲清楚：

- **没领身份卡的请求**落到 `anon` 这一格，不会掉进站主那一格
- **站主看板不受影响**：它走令牌，看的是全站汇总；个体看不到别人的，站主两样都能看
- **这是隔离，不是加密**：库仍在你手里。要防的是「误看」，不是「恶意拖库」——后者需要企业版的密钥与审计链

### 球体拓扑：网站铺在球面，你在球心

镜像拓扑有两套视图，右上角切：

- **球体（默认）**：所有网站按斐波那契球面均匀铺开，远近决定大小与透明度；可拖拽旋转、滚轮缩放，
  停手后缓慢自转。正在抓的那个站会亮起红色脉冲，采完自动熄灭
- **平面镜像**：原来的圆形扇区视图，按分类分辐条，适合一眼看清「哪一类圈得多」

不论哪种视图，节点状态都是三档：库内未圈定 / 已圈定待首次抓取 / 抓过（24 小时内有新内容标红）。

### 上手就三步

工作台首屏有一张引导卡，走完自动变淡：

1. **挑网站**（网站库，可按分类筛选后「勾选当前筛选」整类批量选；也可以自己建分组，
   比如「LQA 术语站」「大湾区外贸」，把一个分组一次性加进信源）
2. **加进信源**（只有进了信源，采集才会访问它；初始是 0 个，不预置）
3. **写需求 → 正式采集**（关键词是**可单独删的词块**：一次给 12 个，不想要的点 × 删掉那一个，
   不需要的清空重来；补全会告诉你词是「模型 / 分类词典 / 拆词」哪来的，不再黑箱）

没圈定信源就点采集会被拦下，不会空跑；「样例演示」只用内置样例页，不联网、不碰你的信源。

**分类目录不写死在代码里，而且它是一棵树**：两三百条分类没法用下拉，所以按路径存、
按层展开。格式见 `docs/categories-template.csv`（列：分类路径 / 分类 / 别名 / 字段模板 /
初始关键词 / 建议信源 / 说明；路径写成 `板块/类别/细分`，多值用 `|` 或 `;` 分隔）。
中间层（板块、类别）可以只给名字不给词——它们只用来收窄，选到叶子才有词表与字段；
路径里出现而没单独给行的中间层会自动补空节点，不会出现「第三层点不出来」。
自己的表导进去就换一整套模板与词表。默认按**路径**合并（不删别人加的分类），
表就是全量时加 `--replace` 整表替换：

```bash
python -m anlangen.catalog --list                                  # 树形列出（层级 + 词数）
python -m anlangen.catalog --import 我的分类表.csv                    # 按路径合并
python -m anlangen.catalog --import 词条库.csv --replace             # 整表替换
```

**现场这套从 Excel 来的**（`docs/categories-职业赛道岗位词条库.csv`，由
`tools/build_catalog_from_xlsx.py` 从《职业赛道与岗位词条库.xlsx》转换，改表就重跑它）：一级分类=板块，二级分类=类别，**环节/节点列=第三层**，
该层下的「词条」就是选到它能拿到的检索词（最多 14 个，可逐个删）。字段模板按这一层里
词条的类型定（指标→数值/统计期/发布机构，岗位→职责/门槛/薪酬区间，证件→出具方/有效期…），
建议信源按板块给默认值（外贸给海关总署/贸促会，体制内给公务员局/人事考试网…）。
词条本身同时做**别名**，所以打「国家线」能定位到 `研究生入学考试 › 分数线`，
打「补贴」能到 `补贴与人才政策`；句子太长时按段匹配（「跨境电商的支付结算」→ 支付结算那一节）。

📌 **口语层**：Excel 是「分类学」的词（研究生入学考试），用户打的是嘴上的词（考研、考公、
秋招、补贴、五险一金）。`tools/build_catalog_from_xlsx.py` 里有一张 `ALIAS` 表补这一层，
每行写成「节点名 → 常见说法」，重跑脚本就带上；整词命中会往上游走（打「考研」落在
`A2 研究生入学考试` 这一层，并下级的初试/复试/分数线，不是只给一个环节叶子）。

```bash
python tools/build_catalog_from_xlsx.py 新表.xlsx --import    # 换表：CSV + data/categories.json 一起生成
```

界面上的两点：**逐层点**（点板块出类别，点类别出细分，选到叶子自动换 12 个词，可逐个删）和
**直接搜**（`报关` / `LQA` / `补贴` 都能搜到，结果显示完整路径，避免同名不同枝选错）。
深链：`/?catpick=商业经营/外贸/报关合规` 直接把某个分类发给同事；`?cat=1` 打开面板、
`?catq=报关` 直接看搜索结果。

**关键词补全的三层**（`/api/expand` 返回 `source` 与 `category`，前端照着显示）：

| 层 | 什么时候用 | 结果 |
|---|---|---|
| `llm` | 配了模型 Key（BYOK 或站主额度内） | 模型给词义扩展，十几个词 |
| `dict` | 需求里命中某个分类名/别名 | 该分类的 12 个词 + 需求里的实词 |
| `split` | 谁都没命中（如「考研」在旧版本里） | 拆词 × 通知/公告/要求/条件/时间/名单，**永远不为空** |

上一版的毛病是只有一张 11 个词的白名单：打「考研」不在表里，就只剩「通知/公告」几个泛词，
看起来像模型没接上。现在任何词都有词面兜底，命中分类才叠分类词表——模型不可用也能采到东西。

### 两种视角：用户端 / 管理者端

同一个链接分发给不同角色时，看到的东西不一样：

- **用户端 `/`**：采集、网站库、信源、镜像拓扑、热度、日程、日报、审计、**小组**
- **管理者端 `/console`**（需令牌）：只有监控——成员、下达回执、使用概览、边界说明。
  没有网站库、没有热度、没有日程。给老板看的是「这件事到哪一步了」，不是「员工在干嘛」

`/admin`（站主看板）看的是使用与效率、身份连续性、导出；`/console` 看的是人 × 下达 × 交付。
两者共用一把令牌（`ANLANGEN_ADMIN_TOKEN`），也可以带 `?token=` 一次性链接进入。

**小组**是企业侧最小的协作单元：一个人圈信源，全组看到下达。一条下达有三档状态：

| 状态 | 含义 | 存哪 |
|---|---|---|
| 发出 | 谁在什么时候发给了这个组 | `group_posts` |
| 已读 | 组员打开过（进页面即记） | `group_reads.read_at` |
| 确认 | 组员点了「确认收到」 | `group_reads.ack_at` |
| 交付 | 组员把自己最新一轮提炼贴上来 | `group_posts.kind='digest'` |
| 进度 | 做到几成（0/25/50/75/100） | `group_reads.progress` |

回执只统计别人：N 人组里一条下达的应读数是 N-1，发起人那一格不算「已读」，
否则 1/2 会被读成「有组员看过」。

**边界（写在监控台页面上，不是口头承诺）**：只记录与工作产出有关的三件事——下达、已读、交付。
不记停留时长、点击位置、键盘输入、屏幕内容、位置。这不是员工监控，是把「我说过了」
变成「这件事到哪一步了」。相应地，它也不会替企业去抓私人微信、QQ 的聊天。

**下发即建组**：不用先建群、也不用把邀请码一个个发出去。在监控台写一件事（可选项目名），
系统给出 `/?g=<码>` 的链接，谁点开谁进组、直接看到这条下达。同名项目自动归到同一条链上，
所以「第三章返修」的第二件事不会另起一个组。

**共享信源池**：组长在小组页勾一下「把我的信源对全组开放」，组员的采集就会把组长圈的站并进去
（只读，改不了组长的信源）。一个人圈一次，全组可采——这是省重复劳动的地方。

**进度百分比**：每条任务/文档，组员可以标 0/25/50/75/100。组长看到的是平均进度与每个人的卡点，
管理者看到的是项目完成度。比「已读/未读」更接近真实状态——已读只说明他打开了。

**为什么企业要单买这一层**：微信群能说、钉钉能已读，但都没有「下达 → 谁读了 → 谁交了东西 →
交的是哪一轮提炼」这条链。链的最后一环必须是引擎产出的东西，所以它抄不走——
这正是 anlangen 的差异化：不是又一个聊天框，而是**带产出的下达**。

---

### 企业数据台：`/enterprise`（独立于站主看板）

站主看板回答「这个站被用成什么样」；企业数据台回答「这家公司的工作推进到哪一步」。
两者是两套页面、两个用途，令牌相同：

```
/console      站主/管理者监控：成员在不在用、谁没读、回执矩阵
/enterprise   企业数据台：多维度汇总 + 导出，给老板和 HR 看的一页
```

企业数据台不是「一个 KPI 看板」，而是**五套模式**，同一批数据换五种说法：

| 模式 | 给谁看 | 说什么 |
|---|---|---|
| **责任链**（默认） | 老板 / PM | 一条下达一条链：谁接手、谁确认、谁交付、谁验收；当前卡在谁那、卡了几天、责任在谁。可整条复制发给当事人 |
| **汇报** | 老板 / 客户 | 一段话把本期讲完：做了什么、跟上期比好了还是坏了、卡在谁那里。可一键复制成周报文本 |
| **对比** | 老板 / PM | 本期 vs 上一个等长窗口（同口径）、项目互比、人与组均的偏差 |
| **追踪** | PM / 审计 | 动作流水：谁在什么时候下达/已读/确认/交付/采集，逐条带项目名；点一个人，就是他一个人的全链路 |
| **考核** | HR / 老板 | KPI 八格 + 时间趋势 + 交付漏斗 + 信源构成 + 六维人员矩阵 + 明细表 |

**责任链为什么是正面**：中小企业最缺的不是监控，是「出了问题查不到人」。IM（钉钉/企微）记的是**消息**，
所以能回答「他收到没有」；责任链记的是**承诺**，所以能回答「这一步该谁动、卡了几天」。
差别在数据结构，不在界面：

**五个环节只是默认值，不是天花板。** 真实流程更长（勘察、会签、报价、施工、自检……），
所以 `stages` 是可配的：`POST /api/enterprise/chainspec` 改阶段序列与 SLA，台阶、漏斗、
瓶颈全部跟着变。机器看得见的四环（接手/确认/交付/验收）自动填人填时间；
看不出来的那些环用 `POST /api/enterprise/chain/step` 由人点一下「这一环过了」，
人和时间一样落账，点错能撤（`op=del`）。加环节不用改代码，也不会因为「引擎只认五环」把流程卡在半路。

| 环节 | 记谁 | 时间从哪来 |
|---|---|---|
| 下达 | 发布人 | 下达那一刻 |
| 接手 | 第一个打开的人（广播下发时，先点开就是事实接手） | 首次已读时间 |
| 确认 | 接手人 | 确认时间 |
| 交付 | 最后动这一步的人 | 把进度改到 100% 的时间（`progress_at`，不是首次打开时间） |
| 验收 | 组长 | 交付之后组长的那次动作 |

三条硬规则，避免变成「又一个已读未读」：
1. **没人接手，责任回到发布人**——单子发了没指人、也没人接，那是派活的问题，不是组员的问题；
2. **交付了没人验收，责任在组长**——不能让干活的人替管理动作背锅；
3. **未闭环的老账不随窗口过期**：45 天前发的、到现在没交付，照样排在最上面，标「窗口外未闭环」。
   只有验收过的链才会真正离开列表。

每一环的**停留时长**是下一个动作的时间减这一环的时间；最后一个环节算到「现在」，所以它等于
「卡了多久」。瓶颈图里的平均停留**含还在卡着的**——只算走完的，会把「压了 38 天没交付」那条漏掉，
于是显示「交付平均 0.5 天」，那正是 KPI 骗人的地方。接手/确认/验收各给 1 天、交付看截止日，
超了就算这一环卡住（常量在 `store._CHAIN_SLA`）。

后四套模式共用五个维度的口径，互相对得上（有测试守着）：

| 维度 | 看什么 | 怎么切 |
|---|---|---|
| 时间 | 采集轮次、下达、确认、在线人数的日趋势 | 1 / 3 / 7 / 14 / 30 天，缺的那天补 0 |
| 人 | 六项归一后的人员矩阵 + 加权总分 | 采集 / 信源 / 产出 / 协作 / 进度 / 出勤 |
| 项目 | 项目 → 每条下达 → 每个人（已读/确认/百分比） | 同名项目落在同一条链上 |
| 交付 | 下达 → 应读 → 已读 → 确认 → 交付（漏斗） | 人次与条数分开算，不混分母 |
| 内容 | 个人圈定 vs 组内共享、信源分类、情报来自哪些站 | 从最近一轮提炼反查来源域名 |
| 对比 | 本期 vs 上期、项目互比、人与组均 | 等长窗口、同口径，只换时间 |

**为什么不是纯 KPI**：KPI 只回答「多少」，不回答「所以呢」。汇报模式里的那段结论是服务端按数据
生成的（`narrative`），不是模板填空——它会把「采集 5 → 10（+100%）」「第三章返修停在 33%」
「周有 3 条没打开」直接写成句子。老板读一段话就知道要不要开会，而不是自己对着八格数字找异常。

人员矩阵用的是**相对值**：每项按本次窗口内的最高值归一为 100，所以它衡量的是「组内相对靠前/靠后」，
不是绝对绩效。要拿去考核必须配上绝对量（表里同时给了原始数字、对比模式里给了与组均的偏差），
否则会被读成打分。

导出三种：成员多维 **CSV**（带 BOM，Excel 直接开）、整包 **JSON**、以及 **打印/PDF**
（打印样式已单独处理，去掉按钮与切换器，卡片不跨页断开）；汇报模式下还能把结论**复制成周报文本**。

**追踪模式的筛法**：人和动作大类都在服务端筛（`/api/enterprise/trace?who=&group=`），
前端不先揽全量再过滤——否则 200 条之后的人永远筛不出来。选中一个人时，上面会多一条他自己的
链路（下达 / 已读 / 确认 / 交付 / 采集各几次），下面的表格就是逐条记录：时间、人、动作、对象、
项目、备注（采集跨度、加信源的站点）。人和各类的计数**始终是全窗口的**，不会因为筛完只剩 2 条
就跟着缩水——那会被读成「数据丢了」。已读与确认按同一口径（已读含确认），跟交付漏斗对得上。

演示数据：`python tools/seed_demo.py`（4 个人 / 5 条链，分别停在「没人接手」「做到 40%」
「交付未验收」「已验收」「45 天前的老账」），看完 `--clear` 一条命令清干净。

深链：`/enterprise?token=…&mode=chain|brief|compare|trace|audit&` 带窗口 `days=1|3|7|14|30`，
责任链还能带 `&state=late|unclaimed|unverified|done&chwho=<人员id>` 直接落到「谁的账」，
追踪还能带上 `&who=<人员id>&group=dispatch|read|ack|deliver|collect`，
可以把某个模式直接发给某个人（老板那一栏给 `mode=brief`，HR 给 `mode=audit`，
要问「这条为什么没交付」就把某个人的流水链接甩过去）。

企业名可以点着改（存 `kv=org_name`），客户现场不会顶着一个模板名。

---

## 站主台：令牌就是身份，备案能证明没被改过（`/owner`）

中小企业真正会问的不是「能不能看板」，而是**「出了事，这条记录是谁在什么时候动的」**。
所以这里把「站主」做成一张令牌，而不是一个口令：

- **令牌即身份**：每张带 `tid`、给谁用、所属企业、角色（`owner` / `operator` / `viewer`）。
  `operator` 能干活但不能发牌，`viewer` 只能看。发牌、吊销只有 `owner`。
- **明文只出现一次**：库里只存 `sha256` 与前缀（`anl_DqSpQ…`，人工核对用）。
  数据库被拿走 ≠ 令牌被拿走。丢了只能吊销重发，旧记录仍然在。
- **每一次校验都留痕**：成功记 `use`，**失败也记 `deny`**（未知令牌、已吊销）。
  只记成功的台账，追责时一定缺一半。同一分钟内同一接口的轮询合并成一条，
  次数仍累计在令牌上，避免仪表盘把台账淹掉。
- **只追加的哈希链**：每条记录把上一条的 `hash` 一起算进 sha256。删一行、改一行、
  调换两行，后面的链都会断，`verify` 会指出**断在第几条**、期望值是多少。
- **备案包可外发**：`导出备案包` 下载 JSON（不含任何明文），带 `verify` 结果与链头；
  同时落 `data/token_ledger.jsonl`（append-only）与 `data/tokens_backup.json`。
  换一台机器用同样的算法就能重算——这就是「可举证」的技术基础。

边界要说清：它证明的是**系统内记录未被静默篡改**，不等于司法认定。真要走法律程序，
把导出包和 JSONL 一起做一次时间戳/公证，链条才完整。这一页也照实写了这段。

首次启动会把 `ANLANGEN_ADMIN_TOKEN` / `data/admin_token.txt` 里的老令牌登记成
「站主令牌（初始）」，既有部署不用改任何东西，且它立刻出现在台账里——
否则站主自己那张「总闸」在备案里查不到来处。

---

## 文档库：主站做到解析，本地化交给第二仓库

分工是一条清晰的线：**主站管「到解析为止」**（抓取信源 + 通用文档解析 + 入库/检索/台账），
面向大多数人；**第二仓库管「解析之后」**（语言识别 → 翻译 → 术语库 → LQA）。

主站自己的通用解析：`POST /api/library/upload`（或 `python tools/import_docs.py <文件或目录>`）。
支持 txt/md/html/csv/json/srt/vtt/docx/pptx/xlsx，PDF 走可选包 `pdfplumber`/`pypdf`；
解析成归一化正文后直接入库，不用装任何插件。

那个仓库是 **https://github.com/Laanlangen/anlangen-lqa**（外贸本地化文档引擎）。
它通过 `GET /api/library/docs?full=1` 从主站文档库取待本地化文档（或收客户直投文件），
走完翻译 + 术语库 + LQA 之后推回这里。两个项目看似分裂，实则联动：本项目管「整体」
（责任链/追踪/备案台账/通用情报），它管「细节」（文档本地化质量）。

这样分的好处是两边都能独立演进：第二仓库换翻译模型、扩术语库、加语种，都不用动主站；
主站加字段只做加法，不会把它弄坏。契约写在 `docs/PLUGIN-CONTRACT.md`，
包含字段表、去重指纹规则、批量与错误码、密级策略。

去重按**正文 sha256**：同一份文件改名、换路径、重新导出，不会重复入库；重复的只更新，
`id` 不变——追责链挂在 `id` 上，换 id 等于把历史切断。默认 `private`，
要进共享池必须显式 `level: "shared"`（企业版解锁）——客户给的巴西/北美政策文件不该默认共享。

---

## 企业内部授权部署（第 5 级能力 · 私有交付）

面向已协调的小型企业的内部工作人员：凭密钥在**事先约定的信源范围**内使用引擎，
数据不出企业边界。

设计上处理了四个企业采购真正会问的问题：

- **独立进程与独立端口**：企业内部服务与公开工作台在部署上完全隔离，公网不暴露
- **多租户密钥体系**：按企业租户签发、轮换、吊销密钥，权限按读/采集/导出分级，带配额
- **请求级防重放**：每个请求带时间戳与一次性随机数，用密钥派生签名，重放窗口外直接拒绝
- **可核验的审计链**：每次调用写入哈希链，跨进程追加时从链尾续接，任何一条被改动都会断链

与企业版「觅食」的对应（`觅食 = information foraging`，信息觅食理论：在信息斑块之间权衡收益与成本，
找最省力而收益最高的路径——不是"找吃的"）。设计层面如下，实现在私有交付件里：

- **文档本地化 / LQA（先做的一条线）**：术语表 + 双语段落对齐 + 审校留痕；
  一个条目一条审计，谁在什么时间改了什么可回溯。适用于本地化团队的日常交付与返修
- **行业拓扑（按行业出定制版，外贸只是其中之一）**：把某个行业里大量「小而散」的网站
  当节点，用同一套镜像拓扑管起来；小站抗压能力弱，限速比公开版更保守（每站 4–10 秒、单域串行）。
  大湾区的外贸小站是其中一个版本，不是唯一方向
- **同传**：新政策 / 新询盘 / 新交付要求聚合后按角色分发到企业内部通道，人不必再逐个群翻
- **钥匙**：每个租户一把（密码钥匙），按读/采集/导出分级，离职即吊销，操作进哈希链

> 这一层**不随本仓库分发**。公开仓库只保留能力说明与设计取舍，核心实现按商业交付件单独提供。
> 如果你是需要内部部署的企业方，可通过仓库主页的联系方式沟通。
>
> 设计底线：这一层只做"在已授权信源内的检索与整理"，不做越权采集；使用者需自行遵守目标站条款与当地法规。

---

## 企业规则大脑（一至四期 + 蓝区，`anlangen/brain/`）

不做"通才模型"：给每家企业一个**独立、本地、带原文偏移、越用越准**的规则大脑。
一期只做确定性层，不联网、不调大模型、不生成改写：

- `rules.py`：确定性正则规则（公告编号/项目编号/发文与落款单位/发布·起算·截止时间/
  预算·限价·投资·合同金额/采购单位），每条字段返回 `value`（原文切片）、`start/end`
  （字符偏移，可点击回原句）、`rule_id`、`conf`、`status`；同字段多值**不拍板**，标冲突转待核。
- `store.py`：一家企业一个独立 sqlite（`data/brain/<sha1(org)>.sqlite`）；
  确认/更正/驳回逐条沉淀为本企业标注样本，跨企业物理隔离，不共享样本与权重。
- 网页工作台：打开 `/brain?token=…`（企业数据台右上角有入口）——上传/粘贴抽取、正文标注点选、复核、教学、词典版式、分类/关键句/校准、蓝区脱敏预览与逐次授权外发、外发台账与零外发证明均已接入 `/api/brain/*`。
- `tools/brain.py`：命令行覆盖一至四期：`extract / list / show / review`、`teach / lexicon / relearn`、`classify train|predict`、`sentences / sentence-feedback / calibration`、`signals / suggest / event`、`blue preview|send|status / egress`。
- 接口：`POST /api/brain/extract`、`POST /api/brain/review`、`POST /api/brain/event`、`GET /api/brain/docs`、`GET /api/brain/doc?id=&full=1`、`GET /api/brain/signals`、`GET /api/brain/suggest?id=`（企业令牌鉴权，按令牌 `org` 隔离）。
- 隐式反馈（弱信号，仅本地）：`view_source`(0.4) 点开原文对照、`ignore`(-0.2) 忽略字段、`confirm_layout`(0.3) 连续确认同一版式；显式复核 `confirm/correct` 1.0、`reject` -1.0，按字段汇总的权重可在 `/api/brain/signals` 核查，不做黑箱。
- 零标注学习（不逼员工标注）：员工正常「整单采用 / 导出」结果即记一次弱确认（`POST /api/brain/accept` 或 `tools/brain.py accept <doc_id>`，权重 0.5，同一结果重复采用不重复计分）；显式确认=1.0，「更正」按更正值的真实位置重教并把原错模板记否决，「驳回」一票降权；有效分（确认 + 0.5×采用）≥3 且确认>否决才升为自动。冲突字段不因采用变成结论。
- 领域词候选（不靠通用词表）：`suggest_terms` 用冒号前标签、引号/书名号内说法、高频 3–6 字片段找「这家企业文档自己的关键词」，人只需认领/命名，不用手写正则。
- 校准 ≠ 训练：逐字段用本企业历史确认记录算「置信档 → 实际通过率」的查表并滚动更新，不改规则、不做梯度更新，可解释、可回滚。
- 真实夹具：`examples/real/`（海关总署公告、上交所上市公司公告、政府采购招标公告，均带公开 URL）；`examples/trade/` 是**真实外贸单证**：SEC 备案的真实 SWIFT MT700 信用证、广东松发陶瓷 6 艘 VLCC 出口合同公告、吉林大学允许进口设备招标公告（均带公开 URL / sha256 / 解析文本）。
- 外贸字段族 `anlangen/brain/trade.py`：信用证（号/开证日/效期/金额/浮动/分批/转运/装运港/目的港/最迟装运日/45A 货物/46A 单据清单/47A 溢短装·不符点费·UCP 600/71B 费用/48 交单期）、出口合同（标的/金额/支付货币/交期/争议解决）、进口招标（进口产品/合同履行期限）。`store.extract_doc` 已合并 `rules + trade`；英文术语候选 `suggest_terms_en`、中文种子词表 `suggest_terms_cn`。

### 二期：版式记忆 + 词典/锚点自动归纳（`learn.py`）
- 版式记忆：正文归一化骨架（数字→#、小写、按行），新文档与同企业已有版式比相似度（difflib），命中则标注 `layout.matched/seen/similarity`；
- 锚点模板：人工确认/更正（`review`）或**高亮一段+命名**（`POST /api/brain/teach`）→ 自动归纳「左 10 字 + 值类型 + 右 10 字」模板。下次同句式出现直接抽成 `learned:tpl_<id>`（默认待核；同模板确认满 3 次升级自动通过）；被否决（`reject_field`）即停用；`GET /api/brain/lexicon` 可查全部模板。

### 三期：分类器 + 关键句打分 + 校准（`model.py`）
- 文档类型：字符 2–4 gram TF-IDF 加权多项式朴素贝叶斯 + 类质心余弦相似度融合（`POST /api/brain/classify/train` 标注即学，`POST /api/brain/classify` 预测，返回判别力最强的 `why_terms`）；未训练时退回外贸先验规则并如实标 `source:"prior"`；
- 关键句：TextRank 句子图中心性 + 日期/金额/义务/期限/单证术语/违约/付款/数量/机构等 18 维线索特征 + 逻辑回归；`POST /api/brain/sentences` 返回带偏移与可解释 `why` 的 top 句，抽取时做最大边际相关去重；`POST /api/brain/sentence_feedback` 标重要/不重要，满 5 条自动 SGD 微调（向先验做 L2 约束，权重与训练准确率/对数损失可查）；
- 校准：`GET /api/brain/calibration` 只用本企业复核记录算逐字段「置信分档→实际通过率」，附 Wilson 95% 区间与 Beta 平滑率；n≥2 且通过率≥98% 才给出建议自动阈值，否则 `null`（暂不放权）。

### 四期：红蓝双通道 + 脱敏 + airgap + 出站哈希链（`blue.py`）
- 红区默认本地：`uses_llm:false`、`egress:0`；
- 脱敏：本地把公司/人名/电话/邮箱/账号/证件号/金额替换为一致占位符（`<ORG_1>` 等），映射表只留本企业库；
- 蓝区三步：`POST /api/brain/blue/preview` 生成脱敏预览（不外发）→ 用户看过带 `consent:true` 调 `POST /api/brain/blue/send` → 只发占位符文本，回包本地回填；`send` 拒绝重复外发，映射不回传；
- 硬闸：环境变量 `ANLANGEN_AIRGAP=1` 时蓝区直接禁用（`blocked:"airgap"`），台账 0 条；`GET /api/brain/egress` 出站台账 + `prev_hash→hash` 链校验 + `proof` 零外发证明（篡改可检出）；
- 模型通道：默认走 `llm.chat`（OpenAI 兼容 / Ollama，需配 `ANLANGEN_LLM_KEY` 或自托管），也可注入自定义 callable；未配置时拒绝外发、不记假记录。
- 填 Key 只从环境变量或 Windows 用户级环境变量读取（**不落盘、不进仓库、不进聊天记录**；Windows 下服务进程无需重启即可读到用户级设置）。别把 Key 直接发在聊天里；若已暴露，去平台控制台轮换。
- DeepSeek 默认模型已更新为 `deepseek-flash`（旧 `deepseek-chat/ reasoner` 已于 2026-07-24 下线）；蓝区调用默认带 `thinking:{type:"disabled"}`（不产推理 token、省费且避免思考占满 max_tokens 导致空正文），需要深度思考可设 `ANLANGEN_LLM_THINKING=1`；`chat/chat_ex` 默认 `max_tokens=1500`；BYOK 通过 `X-LLM-Key`/`X-LLM-Provider`/`X-LLM-Model` 请求头临时覆盖，不落盘。员工无需各自持 Key：企业服务端配一把共享 Key + 企业令牌逐次授权即可；想自己付费的员工再走 BYOK。
- 真实模型端到端实测脚本：`tools/brain_e2e.py --file examples/trade/sec_lc_keyuan_2011.txt --purpose "信用证要素中文摘要" --show-result`（Key 只读环境变量；输出耗时、token 用量、按官方刊例估算的费用、外发台账哈希）；本地 Ollama 或带免费额度的服务商可 0 成本跑通。
- 综合实跑脚本：`tools/brain_full_run.py --report ../demo/四期综合实跑记录.md`——6 份真实公开单证（信用证/出口合同/进口招标/政采/海关/上市公司公告）走完一至四期 + 蓝区；未配 `ANLANGEN_LLM_KEY` 时自动起本机模拟端点（不联网不计费）并在输出标注。

```bash
python -m unittest tests.test_brain tests.test_trade tests.test_brain_phases -v
python tools/brain.py extract examples/real/ccgp_t20251120_25734773.html
# 入库 → 复核（存企业大脑样本）
python tools/brain.py extract examples/real/customs_2025_58.pdf --org ACME --save
python tools/brain.py teach 1 warranty 质保期 --value 验收合格后24个月 --org ACME
python tools/brain.py classify train --org ACME --doc-id 1 --label 跟单信用证
python tools/brain.py sentences --org ACME --doc-id 1 --top 5
python tools/brain.py blue preview --org ACME --doc-id 1 --purpose 摘要
# 真模型实测（Key 只从环境变量读；先 export ANLANGEN_LLM_KEY=...）
python tools/brain_e2e.py --file examples/trade/sec_lc_keyuan_2011.txt --purpose "信用证要素中文摘要"
```

## 双层架构中的位置

本仓库实现的是 **anlangen 的阶段 0 / 基础层**：

- ✅ 镜像拓扑 + 增量发现 + 时间窗 + 正文抽取 + 重点提炼 + 合规检查（本仓库）
- 🔜 网页服务化与画像推荐（ roadmap 阶段 1/3）
- 🔜 浏览器扩展"真我模式"（roadmap 阶段 2，差异化层）

路线图见 [ROADMAP.md](docs/ROADMAP.md)。

---

## 原创性声明

本项目的四项核心构想——**镜像拓扑、真我模式、反客为主（借通用大模型关键词在已知信源内提取）、画像驱动的人主引擎辅模板**——由项目提出者本人构想设计。详见 [ORIGINALITY.md](docs/ORIGINALITY.md)。

---

## License

[Apache License 2.0](./LICENSE) — 可自由使用、修改、商用，需保留署名与许可证声明。

## Windows 桌面安装包（可更新）

`python packaging/windows/build.py --out <输出目录>` 打出一份免装 Python 的绿色包：

- `启动工作台.bat`：双击启动，内嵌 Python 运行时，只监听 `127.0.0.1`，自动打开 `/brain`；
- `更新.bat`：从 GitHub 拉最新 `main`，**只替换 `app/` 源码**，`data/` 用户数据原样保留，失败自动回滚；
  断网可用 `runtime\python.exe updater.py --zip 更新包.zip` 离线更新；`--check` 只检查不替换；
- 数据目录可用 `ANLANGEN_DATA_DIR` 指向包外；`ANLANGEN_HOST` 控制监听地址（默认 `0.0.0.0`，桌面启动器设为 `127.0.0.1`）；
- 安装包内不含任何 Key、管理令牌与历史运行数据，首次启动时自动生成/播种默认样例。

## 本地化质检（/lqa，已并入同一工作台）
- 页面：`/lqa`（免企业令牌，本机直接可用；顶部有入口连到 `/brain` 与首页）。
- 接口：`GET /api/lqa/meta|terms|tm`，`POST /api/lqa/check|translate|terms/import|parse`。
  术语库存 `data/lqa/terms.json`（按客户隔离，不填客户用通用条目），翻译记忆存 `data/lqa/tm.json`；
  翻译复用 `anlangen.llm`（服务端共享 Key 或页面 BYOK `X-LLM-*`，无 Key 明确报错不冒充译文）。
- 源码：`lqa/` 为 anlangen-lqa 的并入副本（同一套规则与术语库结构），桌面安装包直接打包。
- 测试：`tests/test_lqa_integration.py`（术语隔离、规则、TM 精确/模糊、数字改动不复用、无 Key 失败）。

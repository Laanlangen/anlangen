# anlangen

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
4. 真实浏览器渲染（规划中的扩展层，本仓库暂未内置）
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
- 选择或自定义重点模板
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

## 大模型接入（反客为主 · 可选）

反客为主不是"让模型上网搜"，而是把模型用在**理解一句自然语言需求**上——
把它翻成"在这批圈定站点里该找什么"的词表，检索仍然只发生在你选的网站上。
模型负责理解，边界由你划，检索由引擎在范围内完成。

配置任意 OpenAI 兼容服务（DeepSeek / 智谱 / 通义 / Moonshot / 本地 Ollama）：

    # 智谱 GLM-4-Flash（有免费额度，学生最省）
    export ANLANGEN_LLM_PROVIDER=zhipu
    export ANLANGEN_LLM_KEY=你的key

    # 或 DeepSeek（便宜、中文稳）
    export ANLANGEN_LLM_PROVIDER=deepseek
    export ANLANGEN_LLM_KEY=你的key

没配 key 时不会装作能用：接口明确返回 `"source": "rule"`，界面按钮旁显示
「模型：未配置（走规则词表）」。配了但调用失败也会降级，并在返回里说明是
「模型调用失败」而不是「未配置」——两种降级原因分开标注。

对应接口：`POST /api/expand`（一句话需求 → 词表）、`GET /api/llm/status`（当前模型状态）。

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

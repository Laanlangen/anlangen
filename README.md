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
5. 内部授权模式（密钥准入 + 审计，**默认不启用**）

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

> **两版并行**：核心层（`anlangen/*.py`）零依赖、clone 即跑；专业层（`anlangen/pro/`）是一等公民的能力增强——告警系统、四维质量评分、画像演化、反客为主关键词、内部授权模式，需装 pro 依赖启用（`python demo.py --pro`）。这是刻意的分层：**朴实版保证普适，专业版保证高度**，不为普适性牺牲质量。见 [ARCHITECTURE.md](docs/ARCHITECTURE.md)。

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
- 一键"采集并提炼"，查看情报卡片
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
│   └── report.py             情报日报生成
├── web/                      前端（原生 HTML/CSS/JS）
│   ├── index.html
│   ├── style.css
│   └── app.js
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
    └── test_engine.py        单元测试（标准库 unittest）
```

---

## 测试

```bash
python -m unittest discover -s tests -v
```

---

## 企业内部授权版（第 5 级能力 · 默认关闭）

面向已协调的小型企业的内部工作人员：凭密钥在授权范围内使用引擎。

- **独立服务** `internal_server.py`（默认 8771），不挂在公开工作台上；无主密钥拒绝启动
- **密钥管理** `keytool.py`：多企业租户、密钥签发/轮换/吊销、scope 分级、配额
- **安全**：HMAC 请求签名（防重放）、域名白名单、审计链（跨进程安全）
- **默认关闭**：不对外展示，使用者需自行遵守目标站条款与法规

演示：`python demo_internal.py`（临时文件，不碰真实数据）。详见 [docs/INTERNAL.md](docs/INTERNAL.md)。

> 这是设计文档中的第 5 级能力，按批注"默认不放在台面上"处理——代码在仓库里可审计，但不出现在公开工作台界面。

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

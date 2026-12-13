# 底层原理与前沿出处

> 本文件记录引擎每个机制背后的原理与公开出处，供学习者核对。所有链接为公开资料。

## 一、增量发现：怎么知道"有没有更新"

优先级从优到劣（来源 [1][2][3]）：

1. **HTTP 条件请求**：`ETag` / `Last-Modified`，第二次带 `If-None-Match` / `If-Modified-Since` 问服务器，没变回 304 跳过，变了回 200 再抓。你添加 200 个网站，绝大多数轮询是 304，流量和被封风险极低。
2. **Sitemap `<lastmod>`**：直接读站点地图知道哪些页面最近改过。
3. **内容哈希**：拿不到时间戳时，对正文算哈希，变了才算更新。
4. **语义变化检测**：OwlerLite（WWW 2026，[4]）做限定范围 + 新鲜度 + 语义级变化检测——与 anlangen 构想高度相似。

现成轮子：changedetection.io（[5]，网页变化检测 + 版本历史）、RSS-Bridge（[6]，给无 RSS 网站生成 feed）、RSSHub（[7]）、Huginn（[8]）。

## 二、时间窗：可信时间戳与半衰期

**时间来源可信度**（来源 [9]）：
`JSON-LD datePublished` > `<time datetime>` > RSS `pubDate` > sitemap `lastmod` > HTTP `Last-Modified` > 首次抓取时间（兜底）。

**半衰期借鉴记忆科学**（按项目要求查证）：

| 依据 | 结论 | 借鉴 |
|---|---|---|
| 艾宾浩斯遗忘曲线（1885；Murre & Dros 2015 在 PLOS ONE 复现，[10][11]） | `R = e^(-t/S)`，S 为记忆强度；遗忘先快后慢 | 资讯新鲜度同样先快后慢 |
| 间隔重复经典序列（Leitner / Human Benchmark，[12][13]） | 复习间隔 1/3/7/16/35 天 | 重要情报按 1/3/7/30 天回看 |
| Cepeda 等元分析（2006，184 篇 / 317 实验，[14]） | 间隔练习优于集中练习 10–30% | 分散推送优于一次给全 |
| Karpicke & Roediger（2008，Science，[15]） | 检索练习长期记忆 +150% | 用户标记"有用"强化画像 |

**注意**：这是**类比借鉴**——记忆科学描述人脑，此处借其衰减/间隔规律设计推送节奏，不是把资讯当记忆。

## 三、正文抽取

WCEB 榜单（webcontentextraction.org，2026-04，[16]）词级 F1：

| 系统 | F1 |
|---|---|
| rs-trafilatura | 0.859 |
| MinerU-HTML (0.6B) | 0.827 |
| Resiliparse | 0.797 |
| Trafilatura | 0.791 |
| Readability | 0.674 |

网页通常 80% 是导航/广告/页脚。anlangen 默认用 Trafilatura（可选装），未装则用内置基于文本密度的启发式抽取器降级。神经网络方法 MinerU-HTML（arXiv 2511.16397，[17]）在代码块/公式/表格保持上显著更强，作为未来增强方向。

## 四、反爬与合规

**网站在检测什么**（[18][19]）：
- 协议指纹 JA3/JA4（TLS + HTTP/2）
- 浏览器指纹 Canvas/WebGL/AudioContext/字体/时区/Header 顺序
- Cookie 历史与会话连贯性
- 行为特征（请求间隔、滚动、鼠标）
- 蜜罐链接、验证码、行为 ML（Cloudflare Bot Management 等）

**换 IP 只解决最浅一层，指纹和行为才是核心**——所以"代理池猛抓"又贵又脆。anlangen 的合规阶梯（[20][21]）：API → RSS → robots.txt(RFC 9309) + 限速错峰 → 真实浏览器渲染 → 仅在已授权信源内的企业内部部署。

**大势**：Cloudflare 负责任 AI 机器人原则（[20]）、Content Signals Policy、Pay per Crawl / Pay per Use、Search/Agent/Training 三类机器人分化（[21][22]）。

## 出处清单

[1] https://cloud.tencent.com/developer/ask/2193490
[2] https://cloud.tencent.com.cn/developer/techpedia/2343
[3] https://www.tencentcloud.com/techpedia/115227
[4] OwlerLite, WWW 2026（scope + freshness + semantic change detection）
[5] https://changedetection.io/
[6] https://github.com/RSS-Bridge/rss-bridge
[7] https://github.com/DIYgod/RSSHub
[8] https://github.com/huginn/huginn
[9] Web 标准：JSON-LD / <time datetime> / RSS pubDate / sitemap lastmod
[10] https://baike.baidu.com/item/保持曲线
[11] https://www.kepuchina.cn/article/articleinfo?ar_id=752266
[12] https://www.humanbenchmark.in/science/why-humans-forget
[13] https://cognitivebiases.academy/zh/spacing-effect
[14] Cepeda et al. 2006, 元分析（184 studies / 317 experiments）
[15] Karpicke & Roediger 2008, Science
[16] https://webcontentextraction.org/
[17] https://arxiv.org/html/2511.16397
[18] https://cloud.tencent.com/developer/article/2561331
[19] http://mobileproxies.org/zh/blog/web-scraping-vs-web-crawling-2025
[20] https://blog.cloudflare.com/zh-cn/building-a-better-internet-with-responsible-ai-bot-principles
[21] https://www.impingesolutions.com/ai-crawlers-robots-txt
[22] https://ipscanner.io/zh_cn/blog/cloudflare-blocking-ai-crawlers-what-it-means

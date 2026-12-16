# 架构设计

## 一、系统定位

anlangen = **用户圈定信源 → 按时间窗发现更新 → 抽正文 → 按模板提炼重点 → 回流**。

五层流水线，每层可独立替换：

```
① 圈定信源    probe.py       用户/系统添加网站，探测朝向
② 增量发现    discovery.py   只问"变没变"，不变不下载
③ 时间窗      timefilter.py  按发布时间/变更时间 + 半衰期打分
④ 正文抽取    extract.py     去掉导航广告，只留正文
⑤ 重点提炼    distill.py     按模板抽字段，去重排序
```

贯穿层：`scheduler.py`（球式反弹调度）、`compliance.py`（合规检查）、`store.py`（持久化）、`profile.py`（画像推演）。

## 二、核心数据流

```
URL
 │  probe(): 探测 RSS / sitemap / 静态 / 需渲染
 ▼
Source(orientation)
 │  discover(): 条件请求 ETag/Last-Modified → 304 跳过 / 200 抓
 ▼
RawPage(html, headers, fetched_at)
 │  extract(): 正文抽取（trafilatura 可选，降级 html.parser）
 ▼
CleanArticle(title, body, publish_time, time_source)
 │  timefilter(): 时间窗过滤 + 半衰期打分
 ▼
ScoredArticle
 │  distill(): 按 Template 抽字段 + 关键词命中
 ▼
Intel(title, highlights, fields, score, source, url)
 │  report(): 生成情报日报
 ▼
data/demo_report.md
```

## 三、模块职责

| 模块 | 职责 | 关键设计 |
|---|---|---|
| `models.py` | 数据结构 | `Source` / `Template` / `Intel` / `Article` / `Profile`，全部 dataclass 可序列化 |
| `config.py` | 常量 | 半衰期档位、时间窗、UA、限速默认值 |
| `probe.py` | 朝向探测 | 优先级 API→RSS→sitemap→静态→render；返回 orientation + 证据 |
| `discovery.py` | 增量发现 | 条件请求；ETag/Last-Modified 比对；无时间戳用内容哈希 + 首日基线 |
| `extract.py` | 正文抽取 | 可选 trafilatura；内置基于 html.parser 的密度启发式降级 |
| `timefilter.py` | 时间窗 | 多来源时间提取（JSON-LD/time/pubDate/lastmod）；半衰期打分 |
| `profile.py` | 画像推演 | 从课表/工作安排文本推群体与关键词，生成初版模板（仅建议，人可改） |
| `distill.py` | 重点提炼 | 模板字段抽取（正则 + 关键词邻域）；高亮句生成 |
| `scheduler.py` | 球式反弹 | 串行队列 + jitter + 每站限速 + 错峰窗口 |
| `compliance.py` | 合规 | robots.txt 解析（RFC 9309）；4xx/5xx 语义；礼貌 UA |
| `store.py` | 持久化 | JSON 文件存储；源状态（ETag/hash/last_seen）；可选 trafilatura |
| `engine.py` | 主引擎 | 串联全链路，提供 `add_source` / `run` / `probe_only` |
| `report.py` | 日报 | Markdown 情报日报 |

## 四、镜像朝向（orientation）判定优先级

1. 页面/站点存在 RSS 链接 → `rss`
2. 存在 sitemap.xml 且含 `<lastmod>` → `sitemap`
3. 静态 HTML，可条件请求 → `incremental`
4. 强 JS 渲染 → `render`（由 `render.py` 调本机浏览器无头渲染后抽取）；需登录 → `login`（不抓）

## 五、双层架构中的位置

本仓库是**阶段 0 / 基础层**：
- 服务端跑批量、零安装、合规抓取
- 扩展层（真我模式）在 roadmap 阶段 2，本仓库预留接口 `internal/ingest`

## 六、设计约束

- **零依赖**：核心只用标准库，clone 即可运行
- **合规优先**：默认不做指纹伪装/代理池；robots.txt 不通过则跳过
- **人主引擎辅**：模板由人定，画像只给建议
- **可审计**：每次请求记录时间/URL/状态码/元数据

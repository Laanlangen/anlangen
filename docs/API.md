# 接口文档

## Python API（核心）

### `Engine.add_source(source) -> dict`
添加一个网站（镜子），自动探测朝向。
```python
from anlangen.engine import Engine
from anlangen.models import Source
e = Engine()
info = e.add_source(Source(url="https://example.edu.cn/jobs"))
# -> {"orientation": "incremental", "evidence": "...", "ok": True}
```

### `Engine.run(days, template, keywords) -> list[Intel]`
跑主链：发现 → 抽取 → 时间窗 → 提炼，返回情报卡片列表。
```python
result = e.run(days=7, keywords=["实习", "招聘"])
for x in result:
    print(x.score, x.title, x.highlights)
```

### `Engine.probe(url) -> dict`
只探测朝向，不抓取。

### `Template.internship() / business() / policy()`
内置重点模板。也可自定义：
```python
from anlangen.models import Template
t = Template(name="校招", fields=["岗位", "地点", "截止日期"], keywords=["校招", "网申"])
```

### `Profile.infer(text) -> Template`
画像推演（课表/工作安排文本 → 初版模板建议），人可改。

## HTTP API（server.py）

| 方法 | 路径 | 说明 |
|---|---|---|
| GET | `/` | Web 工作台 |
| GET | `/api/sources` | 列出所有源 |
| POST | `/api/sources` | 添加源 `{url, category}` |
| DELETE | `/api/sources?url=...` | 删除源 |
| POST | `/api/probe` | 探测某 URL 朝向 `{url}` |
| POST | `/api/run` | 采集提炼 `{days, keywords, template}` |
| GET | `/api/report` | 最近一份情报日报（Markdown） |
| GET | `/api/audit` | 请求审计日志 |
| GET | `/api/templates` | 内置模板列表 |
| GET | `/api/llm/status` | 当前模型接入状态（provider / model / available） |
| POST | `/api/expand` | 一句话需求 → 圈定信源内的检索词表（LLM 或规则降级） |
| GET | `/api/vision/providers` | 支持「看图」的服务商与默认视觉模型 |
| POST | `/api/vision/parse` | 截图/文字 → 日程与待办。`{image?, text?, hint?}` + BYOK 头；无 Key 返回 `need_ocr` 让前端本地 OCR 后再传 `text` |
| GET | `/api/calendar` | 时间段与待办 |
| POST | `/api/calendar` | `op`：`add_block` / `del_block` / `add_todo` / `toggle_todo` / `del_todo` |
| POST | `/api/run/async`、`GET /api/run/status`、`POST /api/tasks/stop` | 多领域并行真实采集与进度 |
| GET | `/api/crowd` | 众包热度（匿名汇总） |
| GET | `/api/usage` | 匿名使用概况 |
| GET | `/admin` | 站主看板（令牌门禁） |
| POST | `/api/identity` | 领签名身份卡 `{vid?, fp}`；同指纹跨设备号归并为同一个 `person` |
| GET | `/api/admin/overview?token=` | 实测指标 + 身份连续性 + 效率估算 |
| GET | `/api/admin/export?token=&fmt=json\|md\|csv\|html` | 完整导出（html 为单文件离线报告） |
| POST | `/api/admin/assumptions?token=` | 修改效率估算口径 |
| GET | `/console` | 管理者监控台（令牌门禁，管理视角，不含网站库/热度/日程） |
| GET | `/api/console/overview?token=&days=` | 小组 × 成员 × 下达回执矩阵 + 使用概览 |
| GET | `/api/group` | 我所在的小组：成员、下达、我的已读与待确认数 |
| POST | `/api/group/create` | 建组 `{name, shown}` → `{gid, code}`（`code` 是 7 位邀请码） |
| POST | `/api/group/join` | 邀请码入组 `{code, shown}` |
| POST | `/api/group/post` | 发下达/留言 `{gid, kind, title, body, link, due}`，`kind`：`task`/`doc`/`note` |
| POST | `/api/group/read` | 记已读 `{id}`；`{id, ack:true}` 同时记「确认收到」 |
| POST | `/api/group/digest` | 把我最新一轮提炼作为 `digest` 交付到组里 `{gid, shown}` |

站主令牌：环境变量 `ANLANGEN_ADMIN_TOKEN`，未设置时首次启动生成到 `data/admin_token.txt`。
BYOK 头：`X-LLM-Key` / `X-LLM-Provider` / `X-LLM-Model`，服务端不落盘。

### 按人隔离（分享链接必读）

- 个人接口（`/api/sources`、`/api/calendar`、`/api/report`、`/api/latest`、`/api/run/*`）以
  `X-Anlangen-Visitor`（签名令牌）→ `person` 作为 `owner`，各看各的
- 没有身份卡时 `owner=anon`，不会落进站主的数据
- `/api/crowd`、`/api/usage`、`/api/admin/*` 需站主令牌；个体访问 `/api/crowd` 只拿到
  `{locked:true, mine:{sites,adds}}`
- `/api/run/async` 在该 `owner` 没有可用信源时返回 `{started:false, need_sources:true}`

### 小组与回执（管理者视角）

- 小组是「一个人圈信源、全组看得到下达」的最小单元；一人目前只归一个组（先加入的那个）
- 回执只统计**别人**：发起人自己那一格不算「已读」，所以 N 人组里一条下达的应读数是 N-1
- 三种记录分开存：`group_posts`（下达/交付）、`group_reads.read_at`（打开过）、
  `group_reads.ack_at`（点了确认）。不记停留时长、点击位置、屏幕内容
- `/api/console/overview` 与 `/admin` 共用一把令牌（`ANLANGEN_ADMIN_TOKEN`）；
  也接受 `?token=` 一次性链接，进页面后写进本机 localStorage

启动：`python server.py`，默认 `http://127.0.0.1:8766`。

## 企业内部接口（私有交付，不在本仓库）

企业内部授权部署是独立进程、独立端口、独立密钥体系的一套服务，
接口契约与鉴权细节随私有交付件提供，不在公开仓库中列出。

公开仓库只说明其能力边界：按租户签发的密钥、请求级防重放、scope 分级的采集/读取/导出、可核验的审计哈希链。
需要内部部署的企业方可通过仓库主页联系方式沟通。

## 数据模型

- `Source(url, category, orientation, check_interval, last_seen, etag, last_modified, content_hash, first_seen_articles, enabled)`
- `Article(title, body, url, publish_time, time_source, fetched_at)`
- `Intel(title, url, source, publish_time, score, highlights, fields, reason)`
- `Template(name, fields, keywords)`
- `Profile(group_hint, keywords, updated_at)`

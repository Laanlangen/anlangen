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

启动：`python server.py`，默认 `http://127.0.0.1:8766`。

## 企业内部接口（独立服务，默认关闭）

见 [INTERNAL.md](INTERNAL.md)。启动 `python internal_server.py 8771`（需主密钥）。
所有接口需 HMAC 签名头（X-Alk-Key-Id / X-Alk-Timestamp / X-Alk-Nonce / X-Alk-Signature）：

| 方法 | 路径 | scope | 说明 |
|---|---|---|---|
| POST | `/api/internal/collect` | collect | 采集（仅授权域名） |
| GET | `/api/internal/intel` | read | 读情报（仅授权来源） |
| POST | `/api/internal/export` | export | 导出日报 |
| GET | `/api/internal/audit` | read | 本密钥审计 |

密钥管理用 `python keytool.py`，详见 INTERNAL.md。

## 数据模型

- `Source(url, category, orientation, check_interval, last_seen, etag, last_modified, content_hash, first_seen_articles, enabled)`
- `Article(title, body, url, publish_time, time_source, fetched_at)`
- `Intel(title, url, source, publish_time, score, highlights, fields, reason)`
- `Template(name, fields, keywords)`
- `Profile(group_hint, keywords, updated_at)`

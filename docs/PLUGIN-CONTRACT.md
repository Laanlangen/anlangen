# 文档库插件契约 v1

这个仓库只做两件事：**定义接口**、**留下台账**。解析 pdf/docx/字幕/网页、翻译、LQA 质检
由另一个仓库的插件做。两个项目不是靠代码耦合，而是靠这份契约联动——插件升级不用改主站，
主站换版本也不会把插件弄坏。

```
   [ 插件项目：解析 / 翻译 / LQA ]
                │  归一化后的文档（JSON）
                ▼
   POST /api/library/ingest  ──►  library_docs（去重 / 密级 / 留痕）
                ▲
                │  令牌（operator 即可）
        /owner 生成，明文只出现一次
```

## 1. 契约版本

请求体带 `contract`（可选，当前 `1`）。主站只做**加法**：新增字段不会破坏老插件；
删除或改语义一律升 v2，并至少保留一个版本的兼容。

## 2. 文档形状

| 字段 | 必填 | 说明 |
|---|---|---|
| `title` | 是* | 标题。没有标题时用 `url` 或正文首行 |
| `text` | 是* | 正文纯文本（不要带 HTML 标签、不要带页眉页脚） |
| `url` | 否 | 原文地址；同正文不同 URL 视为同一份 |
| `source` | 否 | 发布方（`inmetro.gov.br`、`FDA`、客户名） |
| `lang` | 否 | BCP-47 简化：`pt` / `en` / `zh` / `es` |
| `level` | 否 | `private`（默认）或 `shared`（企业共享池） |
| `tags` | 否 | 数组或逗号串；建议带「主题」「国别」 |
| `published_at` | 否 | 原文发布日，`YYYY-MM-DD` |
| `fingerprint` | 否 | 插件自己算的稳定指纹；不给则由正文 sha256 生成 |
| `plugin` / `plugin_ver` | 否 | 单条覆盖批次级插件信息 |

\* `title`、`text`、`url` 至少有一个非空，否则整条跳过并计入 `skipped`。

**指纹规则（重要）**：去重键是正文的 sha256 前 32 位。同一份文件改名、换路径、
重新导出一次，只要正文一致就不会重复入库；已存在的记录只**更新内容**，
`id` 不变——追责链挂在 `id` 上，换 id 等于把历史切断。

## 3. 接口

### POST `/api/library/ingest`

认证：`X-Anlangen-Admin: <令牌>`（或 `?token=`）。`operator` 即可，不需要 owner。

```json
{
  "contract": 1,
  "plugin": {"name": "lqa-parser", "version": "0.3.1"},
  "docs": [
    {"title": "巴西 INMETRO 医疗器械新规", "text": "Portaria 384/2020 …",
     "url": "https://www.gov.br/inmetro/x", "lang": "pt",
     "level": "private", "source": "inmetro.gov.br", "tags": ["政策", "巴西"]}
  ]
}
```

返回：

```json
{"ok": true, "added": 1, "updated": 0, "skipped": 0, "total": 2, "by": "李四 · 外贸组"}
```

- 单次上限 **5000 条**（建议 200 条一批，失败重试代价小）。超限返回 `413`。
- 幂等：同一批重推只会 `updated`，不会翻倍。
- 入库动作本身写进备案台账（`action=ingest`），记插件名、版本、条数。

### GET `/api/library/docs?limit=&level=&q=`

列出已入库文档（`level` 过滤 `private`/`shared`，`q` 搜标题/正文/来源）。
返回 `{total, docs[{id,title,url,source,lang,level,tags,published_at,plugin,plugin_ver,imported_at,words}]}`。

## 4. 插件这边建议怎么做（不强制，主站不关心）

```
导入 → 解析 → 语言识别 → （可选）翻译 → LQA 质检 → 归一化 → ingest
```

- **解析**：能接开源的就接，别自己写。`pdfplumber`/`docling`（PDF，含版式）、
  `python-docx`、`python-pptx`、`openpyxl`、`markdown-it`、`srt`/`webvtt`（字幕）、
  `ffmpeg + whisper`（音视频转写）。Office 老格式先过 LibreOffice 转 OOXML。
- **翻译**：本地模型优先（Ollama / 本地 NMT），云端按 BYOK；译文与原文分开存，
  推给主站的是哪一版由插件决定（建议 `text` 放原文，译文另起一条并 `tags` 标 `译文`）。
- **LQA**：术语一致性、漏译、数字/单位、占位符、标点全半角。质检结果不要塞进正文，
  放 `tags` 或插件自己的库——主站只做检索与追责，不做质检面板。
- **密级**：默认 `private`。要进共享池必须显式 `level: "shared"`，且由企业版解锁；
  客户给的巴西/北美政策文件不要默认共享。

## 5. 插件清单（建议，便于主站识别来源）

```json
{
  "name": "anlangen-lqa",
  "version": "0.3.1",
  "contract": 1,
  "handles": ["pdf", "docx", "pptx", "xlsx", "html", "md", "srt", "vtt", "mp3", "mp4"],
  "endpoint": "http://127.0.0.1:8771",
  "auth": "X-Anlangen-Admin"
}
```

## 6. 错误码

| 码 | 含义 | 插件该做什么 |
|---|---|---|
| `400` | `docs` 不是数组 / 单条缺关键字段 | 修正数据，不要重试 |
| `403` | 令牌无效或已吊销 | 停手，去 `/owner` 换一张 |
| `413` | 单批超过 5000 条 | 拆批重试 |
| `5xx` | 主站故障 | 指数退避重试，批次保持幂等 |

## 7. 已验证的最小调用

```bash
TOKEN=anl_xxx
curl -s -X POST http://127.0.0.1:8771/api/library/ingest \
  -H "X-Anlangen-Admin: $TOKEN" -H 'Content-Type: application/json' \
  -d '{"contract":1,"plugin":{"name":"lqa-parser","version":"0.1.0"},
       "docs":[{"title":"巴西 INMETRO 新规","text":"…","lang":"pt","level":"private"}]}'
```

跑完去 `/owner`：文档库那一段会显示条数与最近入库，备案台账里会多一条 `ingest`。

## 8. 主站自己的通用解析与反向拉取（v1 兼容扩展）

- 主站提供 `POST /api/library/upload`：`{files:[{name, data(base64)}], level?, tags?, source?}`，
  解析 txt/md/html/csv/json/srt/vtt/docx/pptx/xlsx（PDF 需可选包）后直接入库；
  面向「大多数人」，不依赖插件。
- `GET /api/library/docs?full=1` 返回带 `text` 的文档，供插件按需拉取待本地化内容。
- 分工：主站做到**解析 + 入库**；语言识别、翻译、术语库、LQA 由插件项目
  （`Laanlangen/anlangen-lqa`）完成并推回。已本地化文档打 `已本地化` 标签，避免重复处理。

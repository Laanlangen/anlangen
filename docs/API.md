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
| GET | `/api/categories` | 分类树 `{tree[{id,name,path,children,n,fields,keywords}], nodes, leaves}`；id 是路径（`商业经营/外贸/报关合规`），同名不同枝靠路径区分 |
| GET | `/api/templates` | 模板列表：只取分类目录的叶子（板块/类别没有字段，不能当模板），内置三条只补缺，自定义最后 |
| | ↳ 返回 `templates[{name,fields,keywords,description}]`、`custom`、`categories`（本次来自目录的条数） |
| GET | `/api/llm/status` | 当前模型接入状态（provider / model / available） |
| POST | `/api/expand` | 一句话需求 → 圈定信源内的检索词表 `{intent, template, template_id?}`；返回 `{keywords, source, branch?, need_llm?, category?, note?, hint?}` |
| POST | `/api/expand/i18n` | 多国多语种扩词 `{intent, template?, markets?:["SA","AE"]}` → `{ok, keywords:[{kw,lang,country}], markets, sources:[官方信源包站点], model, source}`；无 Key 返回 `need_llm:true` |
| GET | `/api/sources/packs` | 列出各国官方信源包摘要（20 个市场/62 源） |
| GET | `/api/sources/pack?country=SA` | 取单个国家信源包（支持 `US`/`美国`/`USA` 等写法） |
| | ↳ **顺序固定，不可调换**：先打模型（`llm`）→ 模型不可用/失败才落分类词典（`dict`）→ 再不行拆词（`split`）。词典不参与「优先」 |
| | ↳ `need_llm: true`：这次不是借喻，只是词面兜底。前端据此展开「填 Key」并把兑现的入口摆出来 |
| | ↳ `template_id`（分类路径）只作为**赛道坐标**塞进模型提示：告诉模型别跑到别的行业扩词，并给出该枝旧词条作参考；**绝不把这些词条当结果返回** |
| | ↳ `branch`：本次扩词所用的分类路径（`"G 外贸与跨境电商 › G3 报价与合同"`），仅 `source=llm` 时有，前端用来显示「赛道」 |
| | ↳ `source`：`llm`（模型生成）/ `none`（**没有模型、不产出词**）/ `dict`（模型崩溃时用分类词条兜底）/ `split`（词面拆分，同为崩溃兜底）；最多 12 词；命中父节点时词表并下级 |
| | ↳ `degraded: "crash"`：只有模型调用失败/超时时才会出现，表示这批词是应急的，不是借喻 |
| | ↳ 降级原因分开标注：未配 key 与「配了但调用失败」是两种 note，不混为一谈 |
| | ↳ 命中规则：节点名/别名出现在需求里 → 命中；需求是节点名的一截 → 命中；需求分词后某段是节点名的一截 → 命中（「跨境电商的支付结算」）。命中的词排在最前 |
| POST | `/api/llm/selftest` | 实测模型能不能用（BYOK 头或服务端配置）。返回 `{ok, model, latency_ms, sample[], count}`；失败 `{ok:false, error, hint?}`。**存在性检查不算接通**：这里会真的发一次请求 |
| POST | `/api/run` | 采集请求体里 `template` 可带 `id`（分类路径），服务端按 **id** 取字段模板与词表，同名节点（「环节」「岗位」）不会串枝 |
| GET | `/api/vision/providers` | 支持「看图」的服务商与默认视觉模型 |
| POST | `/api/vision/parse` | 截图/文字 → 日程与待办。`{image?, text?, hint?}` + BYOK 头；无 Key 返回 `need_ocr` 让前端本地 OCR 后再传 `text` |
| GET | `/api/calendar` | 时间段与待办 |
| POST | `/api/calendar` | `op`：`add_block` / `del_block` / `add_todo` / `toggle_todo` / `del_todo` |
| POST | `/api/run/async`、`GET /api/run/status`、`POST /api/tasks/stop` | 多领域并行真实采集与进度 |
| GET | `/api/crowd` | 众包热度（匿名汇总） |
| GET | `/api/usage` | 匿名使用概况 |
| GET | `/admin` | 站主看板（令牌门禁） |
| POST | `/api/identity` | 领签名身份卡 `{vid?, fp}`；同指纹跨设备号归并为同一个 `person` |
| GET | `/api/enterprise/overview?days=1\|3\|7\|14\|30&token=` | 企业数据台多维度汇总（time/people/projects/funnel/content/risk） |
| | ↳ 附加 `prev` / `now` / `delta`（上一等长窗口）、`timeline`（动作流水摘要）、`narrative`（汇报句子） |
| GET | `/api/enterprise/chain?days=&who=&state=&token=` | 责任链台账（默认模式）：一条下达一条链，`days` 1–365（默认 30） |
| | ↳ 返回 `chains[{id,title,project,due,by,owner{pid,who,why},stage,stage_label,steps[{stage,who,pid,at,days,open}],progress,stall_days,late_days,state,accepted,aged}]` |
| | ↳ `stage`：`issue`/`claim`/`ack`/`deliver`/`accept`；`state`：`open`/`late`/`unverified`/`done`/`late_done` |
| | ↳ 另有 `counts{all,closed,open,late,unclaimed,unverified,late_days,aged}`、`people[]`（在手/逾期/已压/最久卡住/平均接手/平均交付/已闭环）、`bottlenecks[]`（各环平均停留，**含还在卡着的**，另给 `done_avg`）、`narrative[]` |
| | ↳ 口径：没人接手 → 责任回到发布人；交付未验收 → 责任在组长；已验收且早于窗口的链不再返回（未闭环的再老也返回，标 `aged`）；各环 `days` 之和 = 从下达到现在 |
| GET | `/api/enterprise/chainspec?token=` | 当前流程定义 `{spec{name,stages[{id,label,sla}]}, default}`。**环节不是写死的五个** |
| POST | `/api/enterprise/chainspec?token=` | 改流程 `{name, stages[]}`：阶段可增减、改名、改 SLA。`claim/ack/deliver/accept` 由机器自动填人填时间，其余等手工推进；少于 2 环或 id 重复的 spec 会被拒绝/去重，坏 spec 回落默认五环 |
| POST | `/api/enterprise/chain/step?token=` | 手工推进一环 `{chain_id, stage, person, who?, note?, op?}`；`op=del` 撤销。同一环只记一次（重复点不覆盖第一责任人）。返回 `{ok, chain_id, stage, why?}` |
| GET | `/api/enterprise/trace?days=&who=&group=&limit=&token=` | 动作流水全量查询（追踪模式专用） |
| | ↳ `who` 人员 id 精确筛、`group`：`dispatch`/`read`/`ack`/`deliver`/`collect`/`other`、`limit` 20–600（默认 300） |
| | ↳ 返回 `rows[{ts,pid,who,what,group,title,project,note,due,progress}]`、`people[].n/dispatch/read/ack/deliver/collect`、`kinds[]`、`total/all`；`people`/`kinds` 是全窗口计数，不随筛选变化；`已读` 含 `确认`（与交付漏斗同口径） |
| POST | `/api/enterprise/org?token=` | 改组织名 `{name}` → `kv=org_name` |
| GET | `/owner` | **站主台**：令牌清单、生成/吊销、备案台账、文档库（仅 `owner` 令牌可进） |
| GET | `/api/owner/tokens` | 令牌清单 + 链校验 `{ok, me, tokens[], verify}`；`operator` 403 |
| POST | `/api/owner/tokens` | 发令牌 `{label, org?, role?}` → `{tid, token, prefix, warn}`。**明文只回这一次**，库里只存 sha256 |
| POST | `/api/owner/tokens/revoke` | 吊销 `{tid, reason?}`，立即生效，记录不删（否则无法回溯） |
| GET | `/api/owner/ledger?limit=&tid=&action=` | 备案台账，倒序；`action`：`use/issue/revoke/deny/export/ingest` |
| GET | `/api/owner/ledger/export` | 下载备案包（JSON 附件）：令牌（无明文）+ 台账 + `verify` 链校验结果 |
| POST | `/api/library/ingest` | **文档库插件入口**：`{contract?, plugin{name,version}, docs[]}`；指纹去重、`level` 分层、入库写台账。单批 ≤5000 |
| POST | `/api/library/upload` | **主站自己的通用解析入库**：`{files:[{name, data(base64)}], level?, tags?, source?}`；支持 txt/md/html/csv/json/srt/vtt/docx/pptx/xlsx（PDF 需可选包）；返回 `{added,updated,skipped,files,parsed,skipped_files[]}`。单次最多 200 个文件、单文件 ≤8MB |
| GET | `/api/library/docs?limit=&level=&q=&full=1` | 文档列表 `{total, docs[]}`（不含正文，避免一次拉爆）；`full=1` 时带 `text`，供插件项目（anlangen-lqa）拉取待本地化文档 |
| | ↳ 分工：主站做到**抓取 + 通用解析 + 入库/检索/台账**；语言识别、翻译、术语库、LQA 在 `Laanlangen/anlangen-lqa` |
| | ↳ 文档形状与插件分工见 `docs/PLUGIN-CONTRACT.md`；解析/翻译/LQA 在独立插件项目里做 |
| POST | `/api/brain/extract` | 企业规则大脑（一期）抽取：`{text,title?}` 或 `{file:{name,data(base64)}}`；返回 `{id,fields[],stats,conflicts,uses_llm:false,egress:"none"}`，字段带 `start/end/rule_id/conf/status(auto\|review)`，同字段多值标冲突转待核 |
| POST | `/api/brain/review` | 复核 `{doc_id,id,action:confirm\|correct\|reject,value?}`；沉淀为本企业标注样本（独立库，跨企业隔离） |
| POST | `/api/brain/accept` | 零标注学习：整体采用一份抽取结果 `{doc_id}`（导出/复制/入单证即弱确认）→ 待核学习模板字段 passive+1（权重 0.5，同字段重复采用不重复计分）；显式确认+被动采用达到有效分 3 且否决少于确认即升为自动；冲突字段不会因此变成结论 |
| POST | `/api/brain/event` | 隐式反馈 `{doc_id,id?,event:view_source\|ignore\|confirm_layout,field?}`；弱信号仅入本地学习池 |
| GET | `/api/brain/docs?limit=` / `/api/brain/doc?id=&full=1` | 本企业大脑文档列表 / 单文档字段与统计；`full=1` 返回正文 `text`（供 `/brain` 工作台标注原文） |
| GET | `/api/brain/signals?doc_id=` | 学习池信号汇总（显式权重 1.0、隐式按事件权重，可核查） |
| GET | `/api/brain/suggest?id=&limit=` | 领域词候选（冒号前标签/引号/书名号/高频片段，纯统计，供人认领命名） |
| POST | `/api/brain/teach` | 二期：人工高亮并命名新要素 `{doc_id, field, label, value?\|start?,end?}` → 归纳锚点模板，下次自动命中（`confirms>=3` 升自动） |
| GET | `/api/brain/lexicon?limit=&layouts=` | 二期：本企业的锚点模板（字段/左右锚点/命中/确认/否决）与版式记忆列表 |
| POST | `/api/brain/classify/train` | 三期：标注文档类型 `{text\|doc_id, label}`，增量训练字符 2–4 gram TF-IDF 朴素贝叶斯 + 质心 |
| POST | `/api/brain/classify` | 三期：预测类型 `{text\|doc_id}` → `{label,confidence,scores,why_terms,source:learned\|prior}` |
| POST | `/api/brain/sentences` | 三期：关键句打分 `{text\|doc_id, top?}` → 带 `start/end/score/why` 的句子 |
| POST | `/api/brain/sentence_feedback` | 三期：句子重要性标注 `{doc_id, idx, label:1\|0}`；满 5 条自动微调权重 |
| GET | `/api/brain/calibration?field=` | 三期：逐字段置信校准表/实际通过率/建议自动阈值（仅本企业复核记录；样本不足为 null） |
| GET | `/api/brain/blue/status` | 四期：红蓝状态 `{airgap,blue,red}`（airgap 硬禁用蓝区） |
| POST | `/api/brain/blue/preview` | 四期：本地脱敏预览 `{text, purpose?}` → `{session_id, masked, counts, placeholders}`，不外发 |
| POST | `/api/brain/blue/send` | 四期：逐次授权外发 `{session_id, consent:true, purpose?}`；只发占位符，本地回填；重复发送/airgap/无授权均拒绝；模型 Key 优先取 `X-LLM-Key`（BYOK，不落盘不共享），否则用服务端 `ANLANGEN_LLM_KEY`（全公司共用一把） |
| GET | `/api/brain/blue/session?id=` | 四期：查看某次脱敏会话（仅脱敏文本与状态，不回映射表） |
| GET | `/api/brain/egress` | 四期：出站台账 + 哈希链校验 + 零外发证明 |
| GET | `/api/admin/overview?token=` | 实测指标 + 身份连续性 + 效率估算 |
| GET | `/api/admin/export?token=&fmt=json\|md\|csv\|html` | 完整导出（html 为单文件离线报告） |
| POST | `/api/admin/assumptions?token=` | 修改效率估算口径 |
| GET | `/console` | 管理者监控台（令牌门禁，管理视角，不含网站库/热度/日程） |
| GET | `/brain?token=` | 企业大脑工作台：抽取复核/教学词典/分类关键句校准/蓝区脱敏授权与台账（静态页 `brain.html+brain.js+brain.css`，数据全部走 `/api/brain/*`） |
| GET | `/api/console/overview?token=&days=` | 小组 × 成员 × 下达回执矩阵 + 使用概览 |
| GET | `/api/group` | 我所在的小组：成员、下达、我的已读与待确认数 |
| POST | `/api/group/create` | 建组 `{name, shown}` → `{gid, code}`（`code` 是 7 位邀请码） |
| POST | `/api/group/join` | 邀请码入组 `{code, shown}` |
| POST | `/api/group/post` | 发下达/留言 `{gid, kind, title, body, link, due}`，`kind`：`task`/`doc`/`note` |
| POST | `/api/group/read` | 记已读 `{id}`；`{id, ack:true}` 同时记「确认收到」 |
| POST | `/api/group/digest` | 把我最新一轮提炼作为 `digest` 交付到组里 `{gid, shown}` |
| GET | `/api/group/autojoin?code=&shown=` | 下发链接点开即进组（`?g=码` 走这里） |
| POST | `/api/group/dispatch` | 下发即建组 `{project?, title, body?, due?, kind?}` → `{gid, code, link}`；同名项目复用同一组 |
| POST | `/api/group/progress` | 标进度 `{id, pct}`（0–100，越界夹住） |
| POST | `/api/group/share` | 组长开关共享信源池 `{gid, on}` |
| GET | `/api/sitegroups` | 我的网站库分组（名称、数量、URL 列表） |
| POST | `/api/sitegroups` | 分组操作 `{op: create/rename/delete/add/remove, name, urls?, newname?}` |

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
- 「下发即建组」不需要先有组：`/api/group/dispatch` 用项目名找到（或创建）组，再挂上这条下达。
  同名项目永远落在同一个 `gid` 上，跟进都在一条链里
- 共享信源池只在 `groups.share_pool=1` 时生效：`get_sources(owner, include_shared=True)` 会并入
  「我所在组的组长」圈定的站，重叠的按 URL 去重；`/api/sources` 会给这些条目打 `shared: true`
- `/api/console/overview`、`/api/enterprise/overview` 与 `/admin` 共用一把令牌
  （`ANLANGEN_ADMIN_TOKEN`）；企业版接口无令牌一律 403，不给游客看半张表
- `/api/enterprise/overview` 的五张视图同源：`kpi.runs` = `series[].runs` 之和，
  `funnel.ack` = `people[].acks` 之和，`funnel.dispatched` = 项目树下非 digest 条数。
  `tests/test_enterprise.py` 会校验这三条，改口径时先改测试；
- `delta` 是「上一个等长窗口 → 本期」，只换时间上下界（`_ent_counts(since, until)`），不做加权，
  所以 `delta.x.now` 与 `now.x` 必然相等；`prev` 为 0 时 `pct` 返回 `null`（前端显示「新增/上期无」，
  不编造百分比）；`timeline` 不含发起人自己的「已读」（自己发的不算别人读）。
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

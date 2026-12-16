# examples/real — 公开可查的真实文件（大脑一期测试夹具）

这里**不是伪造样例**。三份文件都是公开发布、带原始 URL 与发布日期的大机构公开文件，
用于离线测试「企业规则大脑（一期）」的规则抽取、原文偏移回指与待核分档。

| 原文件 | 公开来源（可点开核对） | 发布主体 / 日期 |
|---|---|---|
| `customs_2025_58.pdf` | http://www.customs.gov.cn/gss/fileDir/resource/cms/article/2692452/6588510/ 海关总署公告2025年第58号 | 海关总署 · 2025-04-09 |
| `sse_688621_20251212.pdf` | https://big5.sse.com.cn/disclosure/listedinfo/announcement/c/new/2025-12-12/688621_20251212_U9CP.pdf | 上交所上市公司公告（阳光诺和 688621）· 2025-12-12 |
| `ccgp_t20251120_25734773.html` | https://www.ccgp.gov.cn/cggg/zygg/gkzb/202511/t20251120_25734773.htm | 中国政府采购网 · 2025-11-20 |

- 抓取日期：2026-12-16；原文件 sha256、字节数见 `manifest.json`。
- `*.txt` 是用主站 `anlangen.docparse` 从原文件抽出的正文（未改字、未改写），供离线测试与
  浏览器/API 直接对照；运行时点字段仍会按 `start/end` 切回正文原句。
- PDF 解析需要可选包：`pip install pypdf`（或 `pdfplumber`）。

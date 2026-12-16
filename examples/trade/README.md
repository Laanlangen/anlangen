# examples/trade — 真实外贸单证夹具

三份公开可查、未改写的真实外贸文件，供 `anlangen/brain/trade.py` 与演示页使用；来源、哈希见 `manifest.json`。

| 文件 | 类型 | 关键内容 | 来源 |
|---|---|---|---|
| `sec_lc_keyuan_2011.htm` | 真实跟单信用证 SWIFT MT700（英文） | 招商银行宁波分行开立，USD 14,792,760，塔林→舟山，最迟装运 111010，UCP LATEST VERSION | SEC EDGAR Exhibit 10.52 |
| `sse_603268_20251010.pdf` | 广东上市公司出口合同公告 | 6 艘 VLCC，6–9 亿美元，美元支付，2026H2–2027H1 交付，LMAA 伦敦仲裁 | 上交所公告 2025临-104 |
| `ccgp_jlu_wt25105.html` | 高校进口设备招标公告 | 预算 250 万元、允许进口产品、收到信用证后 120 日内发货 | 中国政府采购网 |

`*.txt` 是 `anlangen.docparse` 从原文件抽取的正文（未改一字），供离线复跑：

```bash
python -m unittest tests.test_trade -v
python tools/brain.py extract examples/trade/sec_lc_keyuan_2011.htm
```

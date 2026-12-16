# -*- coding: utf-8 -*-
"""四期蓝区真实模型端到端实测：本地抽取 → 脱敏预览 → 逐次授权 → 真实模型 → 本地回填。

Key 只从环境变量读取（不落盘、不打印）：
  ANLANGEN_LLM_KEY=sk-xxx  （或 DEEPSEEK_API_KEY=sk-xxx）
  ANLANGEN_LLM_PROVIDER=deepseek  （默认 deepseek）
  ANLANGEN_LLM_MODEL=deepseek-flash  （默认，官方当前 Flash 模型名）

用法：
  python tools/brain_e2e.py --file examples/trade/sec_lc_keyuan_2011.txt --purpose "信用证要素中文摘要"
  python tools/brain_e2e.py --file ... --report e2e_report.json --show-result

没有 Key 时明确退出（不伪造模型输出、不记虚假外发）。想 0 成本验证：
  * 本地 Ollama： ANLANGEN_LLM_PROVIDER=ollama ANLANGEN_LLM_KEY=ollama python tools/brain_e2e.py ...
  * 或用有免费额度的服务商（如通义 / 智谱），把 provider 换掉即可。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Dict

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)
try:
    sys.stdout.reconfigure(encoding="utf-8")
except Exception:
    pass

from anlangen import docparse, llm  # noqa: E402
from anlangen.brain import blue, store  # noqa: E402

SYSTEM = ("你是外贸单证与本地化助手。请求内容已做脱敏，占位符如 <ORG_1>、<AMOUNT_1> 代表敏感值；"
          "请原样保留所有占位符、不要猜测或还原它们，只基于给定内容完成任务。")

# DeepSeek 官方价（USD / 1M tokens，2026-11-19 核对）：V4.1-Flash 峰谷价
# 高峰：UTC 01-04、06-10 的周一至周五；其余为空闲，空闲价为高峰一半。
_PRICE_FLASH = {
    "peak": {"hit": 0.006, "miss": 0.30, "out": 1.20},
    "off": {"hit": 0.003, "miss": 0.15, "out": 0.60},
}


def _is_peak(now_utc: datetime) -> bool:
    if now_utc.weekday() >= 5:
        return False
    h = now_utc.hour
    return (1 <= h < 4) or (6 <= h < 10)


def _estimate(usage: Dict, provider: str, model: str) -> Dict:
    prompt = int(usage.get("prompt_tokens") or 0)
    completion = int(usage.get("completion_tokens") or 0)
    hit = int(usage.get("prompt_cache_hit_tokens") or 0)
    miss = int(usage.get("prompt_cache_miss_tokens") or 0)
    if not miss and prompt:
        miss = max(0, prompt - hit)
    if provider == "deepseek" and ("flash" in model.lower() or "chat" in model.lower()):
        tier = "peak" if _is_peak(datetime.now(timezone.utc)) else "off"
        p = _PRICE_FLASH[tier]
    else:
        tier = "unknown"
        p = {"hit": 0.0, "miss": 0.0, "out": 0.0}
    usd = (hit * p["hit"] + miss * p["miss"] + completion * p["out"]) / 1_000_000.0
    return {"tokens": {"prompt": prompt, "completion": completion, "cache_hit": hit,
                       "cache_miss": miss},
            "deepseek_tier": tier, "price_per_1m_usd": p,
            "estimated_usd": round(usd, 6), "estimated_cny": round(usd * 7.2, 4),
            "note": "按官方 V4.1-Flash 刊例价估算；非 DeepSeek / 免费额度服务商不套用该价目"}


def main() -> int:
    ap = argparse.ArgumentParser(description="四期蓝区真实模型端到端实测（只从环境变量读 Key）")
    ap.add_argument("--file", required=True, help="待测真实文件（txt/html/docx/pdf）")
    ap.add_argument("--org", default="e2e-blue", help="企业标识（独立 sqlite）")
    ap.add_argument("--purpose", default="外贸单证要素中文摘要")
    ap.add_argument("--provider", default="")
    ap.add_argument("--model", default="")
    ap.add_argument("--max-tokens", type=int, default=700)
    ap.add_argument("--show-result", action="store_true")
    ap.add_argument("--report", default="", help="把实测报告另存为 JSON")
    a = ap.parse_args()

    key = (os.environ.get("ANLANGEN_LLM_KEY") or "").strip()
    provider = (a.provider or os.environ.get("ANLANGEN_LLM_PROVIDER") or "deepseek").strip().lower()
    model = (a.model or os.environ.get("ANLANGEN_LLM_MODEL") or "").strip()
    if not key and provider == "deepseek":
        dk = (os.environ.get("DEEPSEEK_API_KEY") or "").strip()
        if dk:
            key = dk
    if provider == "ollama" and not key:
        key = "ollama"   # 本地 Ollama 不校验 key，但 llm 层非空才发请求
    if not key:
        print("没有可用的模型 Key：请设置环境变量 ANLANGEN_LLM_KEY（或 DEEPSEEK_API_KEY）后重跑。")
        print("本次未调用任何模型、未外发、未记外发台账。")
        print("0 成本替代：本地 Ollama（ANLANGEN_LLM_PROVIDER=ollama ANLANGEN_LLM_KEY=ollama），"
              "或通义/智谱等有免费额度的服务商。")
        return 2

    with open(a.file, "rb") as f:
        raw = f.read()
    doc, why = docparse.parse_bytes(os.path.basename(a.file), raw)
    if not doc:
        print("解析失败：", why, file=sys.stderr)
        return 2
    text = doc.get("text") or ""
    if not text.strip():
        print("文件没有可解析的文本", file=sys.stderr)
        return 2

    # 1) 本地红区入库（零外发）
    t_ext = time.time()
    got = store.extract_doc(a.org, text, title=doc.get("title") or os.path.basename(a.file),
                            filename=os.path.basename(a.file), by_label="e2e")
    ext_ms = int((time.time() - t_ext) * 1000)

    # 2) 本地脱敏预览（不外发）
    prev = blue.preview(a.org, text, purpose=a.purpose)
    if not prev.get("ok"):
        print("脱敏预览失败：", prev.get("error"))
        return 1

    override = {"key": key, "provider": provider}
    if model:
        override["model"] = model
    calls = []

    def caller(masked: str):
        r = llm.chat_ex(masked, system=SYSTEM, max_tokens=a.max_tokens, override=override)
        calls.append(r)
        return r.get("text") if r.get("ok") else None

    # 3) 逐次授权 + 外发 + 本地回填（blue.send 内完成台账哈希链）
    t0 = time.time()
    sent = blue.send(a.org, prev["session_id"], consent=True, purpose=a.purpose,
                     by_who="e2e-real-model", caller=caller)
    total_ms = int((time.time() - t0) * 1000)
    c1 = calls[0] if calls else {}
    usage = c1.get("usage") or {}
    est = _estimate(usage, c1.get("provider") or provider, c1.get("model") or model or "")
    eg = blue.egress_report(a.org)
    pf = blue.zero_egress_proof(a.org)

    out = {
        "ok": bool(sent.get("ok")),
        "file": os.path.basename(a.file),
        "chars": len(text),
        "extract": {"ms": ext_ms, "fields": got.get("stats", {}).get("total"),
                    "auto": got.get("stats", {}).get("auto"),
                    "review": got.get("stats", {}).get("review")},
        "mask": {"counts": prev.get("counts"), "placeholders": len(prev.get("placeholders") or []),
                 "masked_chars": len(prev.get("masked") or "")},
        "model": {"provider": c1.get("provider") or provider,
                  "model": c1.get("model") or model,
                  "latency_ms": c1.get("elapsed_ms"), "total_send_ms": total_ms,
                  "error": c1.get("error") or sent.get("error")},
        "usage": usage,
        "cost": est,
        "egress": {"count": eg.get("count"), "chain_ok": eg.get("chain_ok"),
                   "head_hash": eg.get("head_hash"),
                   "zero_egress": pf.get("zero_egress"),
                   "proof_sha256": pf.get("proof_sha256"),
                   "record": sent.get("egress")},
        "send": {"ok": sent.get("ok"), "error": sent.get("error"),
                 "blocked": sent.get("blocked"), "placeholders": sent.get("placeholders")},
    }
    if sent.get("ok"):
        out["result_excerpt"] = (sent.get("result") or "")[:1200]
        out["masked_reply_excerpt"] = (sent.get("masked_reply") or "")[:500]

    print(json.dumps(out, ensure_ascii=False, indent=1))
    if a.report:
        with open(a.report, "w", encoding="utf-8") as f:
            json.dump(out, f, ensure_ascii=False, indent=1)
        print("报告已写入：", a.report)
    if a.show_result and sent.get("ok"):
        print("\n===== 回填后的本地结果 =====\n" + (sent.get("result") or ""))
    return 0 if sent.get("ok") else 1


if __name__ == "__main__":
    sys.exit(main())

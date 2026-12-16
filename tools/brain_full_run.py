#!/usr/bin/env python
"""企业大脑一至四期 + 蓝区：真实公开单证的「全链路实跑」脚本。

一批 6 份真实公开文件（外贸信用证 / 出口合同公告 / 进口招标 / 政采公告 /
海关公告 / 上市公司公告），模拟外贸部一周的正常工作流：

  入库抽取 → 员工只做自然动作（一次性命名 1 个字段、点几下确认、整单采用）→
  被动采用推动模板升级 → 新同类文件自动命中 → 分类/关键句/校准 →
  蓝区脱敏预览 → 无授权/airgap/无 Key 拒绝 → 授权外发（真实 Key 或本地模拟端点）→
  本地回填 → 台账哈希链校验。

模型调用：
  - 环境变量已配 ANLANGEN_LLM_KEY → 走真实模型（默认 DeepSeek deepseek-flash）；
  - 未配 → 自动起一个本机模拟端点（127.0.0.1，不联网、不计费），输出里会明确标注。
Key 只从环境变量读取，不写入任何文件。

用法：
  python tools/brain_full_run.py
  python tools/brain_full_run.py --report ../demo/四期综合实跑记录.md
  $env:ANLANGEN_LLM_KEY="sk-..." ; python tools/brain_full_run.py
"""
from __future__ import annotations

import argparse
import http.server
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from anlangen import llm  # noqa: E402
from anlangen.brain import store, learn, model, blue  # noqa: E402

DOCS = [
    ("examples/trade/sec_lc_keyuan_2011.txt", "跟单信用证 MT700（招商银行宁波分行）", "跟单信用证"),
    ("examples/trade/sse_603268_20251010.txt", "广东松发陶瓷 VLCC 出口合同公告", "出口合同公告"),
    ("examples/trade/ccgp_jlu_wt25105.txt", "吉林大学进口设备招标公告", "招标采购公告"),
    ("examples/real/ccgp_t20251120_25734773.txt", "财政部信息网络中心采购公告", "招标采购公告"),
    ("examples/real/customs_2025_58.txt", "海关总署公告 2025 年第 58 号", "海关公告"),
    ("examples/real/sse_688621_20251212.txt", "阳光诺和 688621 公告", "上市公司公告"),
]


# ---------------- 本地模拟模型端点（无 Key 时用，只监听 127.0.0.1） ----------------
class _MockHandler(http.server.BaseHTTPRequestHandler):
    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        masked = body["messages"][-1]["content"]
        lines = [ln.strip() for ln in masked.splitlines() if ln.strip()]
        key_lines = [ln for ln in lines if (":" in ln or "：" in ln) and len(ln) <= 120][:10]
        if not key_lines:
            key_lines = [ln[:120] for ln in lines[:8]]
        reply = ("中文要素摘要（本地模拟模型输出，非真实大模型）：\n"
                 + "\n".join("- " + ln for ln in key_lines)
                 + "\n（占位符保持原样，如 <ORG_1>、<AMOUNT_1>；共收到 %d 字符脱敏文本）" % len(masked))
        usage = {"prompt_tokens": max(120, len(masked) // 2 + 60),
                 "completion_tokens": max(60, len(reply) // 2),
                 "total_tokens": 0}
        usage["total_tokens"] = usage["prompt_tokens"] + usage["completion_tokens"]
        data = json.dumps({"choices": [{"message": {"content": reply}}], "usage": usage},
                          ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *a):
        pass


def _start_mock():
    srv = http.server.ThreadingHTTPServer(("127.0.0.1", 0), _MockHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d/v1" % port


def _wait_port(host, port, timeout=5.0):
    t0 = time.time()
    while time.time() - t0 < timeout:
        try:
            with socket.create_connection((host, port), timeout=0.3):
                return True
        except OSError:
            time.sleep(0.1)
    return False


def _cost_cny(usage: dict) -> float:
    """按 DeepSeek V4.1 Flash 空闲时段刊例粗算（USD→CNY 7.2）。仅走真实 DeepSeek 时有意义。"""
    in_miss = float(usage.get("prompt_cache_miss_tokens", usage.get("prompt_tokens", 0)) or 0)
    in_hit = float(usage.get("prompt_cache_hit_tokens", 0) or 0)
    out = float(usage.get("completion_tokens", 0) or 0)
    usd = in_miss / 1e6 * 0.15 + in_hit / 1e6 * 0.003 + out / 1e6 * 0.60
    return round(usd * 7.2, 5)


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--org", default="demo-trade-dept")
    ap.add_argument("--report", default="")
    ap.add_argument("--show-text", action="store_true", help="打印蓝区回填结果片段")
    args = ap.parse_args()

    L = []

    def p(s=""):
        print(s)
        L.append(s)

    tmp = None
    if not os.environ.get("ANLANGEN_BRAIN_DIR"):
        tmp = tempfile.mkdtemp(prefix="anlangen_fullrun_")
        os.environ["ANLANGEN_BRAIN_DIR"] = os.path.join(tmp, "brain")
    os.environ.pop("ANLANGEN_AIRGAP", None)
    store.reset(args.org)

    real_key = llm.available()   # 读环境变量或 Windows 用户级设置（不落盘）
    mock_srv = None
    if not real_key:
        mock_srv, base = _start_mock()
        os.environ["ANLANGEN_LLM_KEY"] = "sk-local-mock-not-billed"
        os.environ["ANLANGEN_LLM_BASE"] = base
        os.environ.setdefault("ANLANGEN_LLM_PROVIDER", "deepseek")
        os.environ.setdefault("ANLANGEN_LLM_MODEL", "deepseek-flash")
    _c = llm._cfg()
    provider = _c["provider"]
    model_name = _c["model"]

    p("# 企业大脑 · 一至四期 + 蓝区 综合实跑记录")
    p()
    p("- 时间：%s" % time.strftime("%Y-%m-%d %H:%M:%S"))
    p("- 企业库：`%s`（独立 sqlite，按 org 隔离）" % os.path.basename(store.org_path(args.org)))
    p("- 蓝区模型：**%s**（%s / %s）" % (
        "真实模型" if real_key else "本地模拟端点（127.0.0.1，不联网、不计费）",
        provider, model_name))
    p("- 语料：6 份真实公开文件（外贸信用证、出口合同公告、进口招标、政采公告、海关公告、上市公司公告）")
    p()

    # ---------- 0. 入库抽取 ----------
    p("## 一、入库抽取（一期，全本地，零员工标注）")
    p()
    p("| # | 文档 | 字符 | 字段数 | 自动 | 待核 | 版式 |")
    p("|---|---|---:|---:|---:|---:|---|")
    ids = {}
    texts = {}
    total_fields = 0
    for i, (rel, title, label) in enumerate(DOCS, 1):
        text = open(os.path.join(ROOT, rel), encoding="utf-8").read()
        texts[rel] = text
        got = store.extract_doc(args.org, text, title=title, filename=os.path.basename(rel))
        ids[rel] = got["id"]
        st = got["stats"]
        total_fields += st["total"]
        lay = got.get("layout") or {}
        p("| %d | %s | %d | %d | %d | %d | #%s sim=%s%s |" % (
            i, title, len(text), st["total"], st["auto"], st["review"],
            lay.get("layout_id", "-"), lay.get("similarity", "-"),
            " 同版式" if lay.get("matched") else ""))
    p()
    p("6 份文件共抽 **%d** 个字段；两期「待核」只来自同名多值冲突和规则低置信（其余自动）。" % total_fields)
    p()

    lc_rel, contract_rel, jlu_rel, fin_rel, cus_rel, yg_rel = [d[0] for d in DOCS]
    fin_id, jlu_id = ids[fin_rel], ids[jlu_rel]

    # ---------- 1. 自然动作：一次性命名 1 个新字段 + 2 次确认 ----------
    p("## 二、零标注学习（二期）：员工只做正常动作，不逐条标注")
    p()
    t = learn.teach(args.org, fin_id, "contact_phone", "项目联系电话", value="010-63966992-858")
    p("1. 员工在财政部公告上**一次性**把「项目联系电话」标为要收的字段（1 次操作）→ 模板 #%d，锚点 `%s`｜`%s`"
      % (t["template_id"], t["left_ctx"], t["right_ctx"]))
    clicks = 1

    confirmed = []
    for rel in (fin_rel, jlu_rel):
        doc = store.get_doc(args.org, ids[rel])
        weak = [f for f in doc["fields"] if f["status"] == "review" and f["field"] == "buyer"]
        if weak:
            rv = store.review(args.org, ids[rel], weak[0]["id"], "confirm",
                              by_label="业务员")
            confirmed.append((rel, weak[0]["value"]))
            clicks += 1
            p("2. 在《%s》上点一次确认「买方/采购人 = %s」（1 次操作）" % (rel.split("/")[-1], weak[0]["value"]))
    if not confirmed:
        p("2. 本批无可确认的采购人冲突字段")

    # 复跑同正文：学习模板命中新字段
    for rel in (fin_rel, jlu_rel):
        got = store.extract_doc(args.org, texts[rel], title=dict((r, t2) for r, t2, _ in DOCS)[rel])
        lp = [f for f in got["fields"] if f["rule_id"].startswith("learned:")]
        p("   · 复跑《%s》：学习模板命中 %d 条（%s）" % (
            os.path.basename(rel), len(lp),
            "、".join("%s=%s[%s]" % (x["label"], x["value"], x["status"]) for x in lp) or "无"))
    p()

    # ---------- 2. 整单采用 ----------
    p("3. 员工正常工作：6 份结果各点一次「整单采用」（导出/复制/入单证）——不逐条确认")
    p()
    p("| 文档 | 采用字段数 | 待核模板累计 | 本次升级模板 |")
    p("|---|---:|---:|---|")
    adopted_rows = []
    for rel, title, _ in DOCS:
        acc = store.accept_doc(args.org, ids[rel], by_label="业务员")
        clicks += 1
        adopted_rows.append((os.path.basename(rel), acc))
        p("| %s | %d | %d | %s |" % (
            os.path.basename(rel), acc["accepted"], acc["learned_pending"],
            "、".join("tpl#%d(%s)" % (x["template_id"], x["field"]) for x in acc["promoted"]) or "—"))
    p()
    lex = learn.lexicon(args.org)["templates"]
    p("| 模板 | 字段 | 显式确认 | 被动采用 | 否决 | 有效分 | 已升级自动 |")
    p("|---|---|---:|---:|---:|---:|---|")
    for x in lex:
        p("| #%d | %s / %s | %d | %d | %d | %.1f | %s |" % (
            x["id"], x["field"], x["label"], x["confirms"], x["passive"], x["rejections"],
            x["effective"], "是" if x["promoted"] else "否"))
    p()

    # 点一次确认学习出来的电话（第 3 次有效确认 → 达到阈值）
    fin_doc = store.get_doc(args.org, fin_id)
    lph = [f for f in fin_doc["fields"] if f["rule_id"].startswith("learned:") and f["field"] == "contact_phone"]
    if lph:
        store.review(args.org, fin_id, lph[0]["id"], "confirm", by_label="业务员")
        clicks += 1
        p("4. 员工觉得新抽出的「项目联系电话」是对的，点一次确认（1 次操作）")
    # 复跑：另一份同版式公告应自动命中
    jlu_after = store.extract_doc(args.org, texts[jlu_rel], title="吉林大学进口设备招标公告")
    phone = [f for f in jlu_after["fields"] if f["field"] == "contact_phone"]
    lex2 = [x for x in learn.lexicon(args.org)["templates"] if x["field"] == "contact_phone"]
    p("   · 模板 #%s：显式%d + 被动%d = 有效分 %.1f → %s" % (
        lex2[0]["id"] if lex2 else "-", lex2[0]["confirms"] if lex2 else 0,
        lex2[0]["passive"] if lex2 else 0, lex2[0]["effective"] if lex2 else 0,
        "已升级为自动" if lex2 and lex2[0]["promoted"] else "仍是待核"))
    p("   · 复跑吉林大学公告：`项目联系电话` = %s，状态 **%s**（员工没再教、没再点）" % (
        phone[0]["value"] if phone else "未命中", phone[0]["status"] if phone else "-"))
    st_jlu = jlu_after["stats"]
    p("   · 吉林大学公告当前：%d 条（自动 %d / 已确认 %d / 待核 %d）" % (
        st_jlu["total"], st_jlu["auto"], st_jlu["confirmed"], st_jlu["review"]))
    p()

    # ---------- 3. 三期 ----------
    p("## 三、本地模型（三期，不用大模型）：分类 / 关键句 / 校准")
    p()
    for rel, title, label in DOCS:
        model.train_classifier(args.org, texts[rel], label)
    p("| 文档 | 训练标签 | 预测 | 置信 | 来源 | 判别词（前3） |")
    p("|---|---|---|---:|---|---|")
    for rel, title, label in DOCS:
        r = model.predict_classifier(args.org, texts[rel])
        p("| %s | %s | %s | %s | %s | %s |" % (
            os.path.basename(rel), label, r.get("label"), r.get("confidence"),
            r.get("source"), "、".join(r.get("why_terms", [])[:3])))
    p()
    lc_text = texts[lc_rel]
    ks_before = model.key_sentences(args.org, lc_text, top=3)
    p("信用证关键句 Top3（微调前，%s 句，来源 %s）：" % (ks_before["total_sentences"], ks_before["source"]))
    for s in ks_before["sentences"]:
        p("  - [%s] %.3f %s…" % (s["idx"], s["score"], s["text"][:56].replace("\n", " ")))
    for idx, lab in [(ks_before["sentences"][0]["idx"], 1),
                     (ks_before["sentences"][1]["idx"], 1),
                     (0, 0), (1, 0), (2, 0)]:
        model.feedback_sentence(args.org, ids[lc_rel], idx, lab, by_label="业务员")
    ks_after = model.key_sentences(args.org, lc_text, top=3)
    p("人工只标了 5 句重要/不重要 → 逻辑回归微调（%s）：" % ks_after["source"])
    for s in ks_after["sentences"]:
        p("  - [%s] %.3f %s…" % (s["idx"], s["score"], s["text"][:56].replace("\n", " ")))
    acc = model.accuracy_report(args.org)
    flds = acc.get("fields") or {}
    ready = {k: v.get("threshold") for k, v in flds.items() if v.get("threshold") is not None}
    p("校准报告：已复核 %s 条，整体精确率 %s；%d 个字段中给出自动阈值的 %d 个（其余样本不足保持 null，暂不放权）" % (
        acc.get("reviewed"), acc.get("precision"), len(flds), len(ready)))
    p()

    # ---------- 4. 四期 ----------
    p("## 四、红蓝通道与蓝区（四期）")
    p()
    pv = blue.preview(args.org, lc_text, purpose="信用证要素中文摘要")
    p("- 本地脱敏预览：原 %d 字符 → 脱敏后 %d 字符，替换占位符 **%d** 个（%s）" % (
        len(lc_text), pv["chars"], len(pv["placeholders"]),
        "、".join("%s×%d" % (k, v) for k, v in sorted(pv["counts"].items()))))
    sid = pv["session_id"]

    r_no = blue.send(args.org, sid, consent=False, purpose="信用证要素中文摘要")
    p("- 无逐次授权 → 拒绝：`%s`" % r_no.get("blocked"))

    # airgap 演示（用新会话）+ 无 Key 演示
    pv2 = blue.preview(args.org, lc_text, purpose="airgap 演示")
    os.environ["ANLANGEN_AIRGAP"] = "1"
    r_air = blue.send(args.org, pv2["session_id"], consent=True, purpose="airgap 演示")
    os.environ.pop("ANLANGEN_AIRGAP", None)
    p("- `ANLANGEN_AIRGAP=1` 即使授权也硬拦截：`%s`" % r_air.get("blocked"))

    saved_key = os.environ.get("ANLANGEN_LLM_KEY")
    os.environ["ANLANGEN_LLM_KEY"] = ""   # 显式置空 = 此刻模拟未配 Key（不回落注册表）
    pv3 = blue.preview(args.org, lc_text, purpose="无 Key 演示")
    r_nokey = blue.send(args.org, pv3["session_id"], consent=True, purpose="无 Key 演示")
    if saved_key is None:
        os.environ.pop("ANLANGEN_LLM_KEY", None)
    else:
        os.environ["ANLANGEN_LLM_KEY"] = saved_key
    p("- 摘掉 Key 后授权也拒绝外发、不记假台账：`%s`（%s）" % (
        r_nokey.get("blocked"), r_nokey.get("error")))
    p("- 以上 3 次被拒尝试之后，外发台账仍为 **%d** 条（拒绝不写假记录）" % blue.egress_report(args.org)["count"])

    # 真正授权外发（真实 Key 或模拟端点）
    def caller(masked: str):
        r = llm.chat_ex(
            masked,
            system=("你是外贸单证助手。输入已脱敏，占位符如 <ORG_1>、<AMOUNT_1>、<DATE_1> 代表敏感值；"
                    "必须原样保留占位符，不要猜测或还原。请输出：1) 一句话摘要；2) 5–10 条要素清单；"
                    "3) 风险/待办提示。"),
            timeout=45, max_tokens=1500)
        caller.last = r
        return r.get("text") if r.get("ok") else None
    caller.last = {}
    t0 = time.time()
    r_ok = blue.send(args.org, sid, consent=True, purpose="信用证要素中文摘要",
                     by_who="业务员-演示", caller=caller)
    elapsed = int((time.time() - t0) * 1000)
    p()
    if r_ok.get("ok"):
        usage = caller.last.get("usage") or {}
        p("- ✅ 授权外发成功：耗时约 %d ms（模型调用 %s ms），tokens=%s" % (
            elapsed, caller.last.get("elapsed_ms"), usage.get("total_tokens", "?")))
        p("  - 只发出占位符文本：脱敏哈希 `%s…`，占位符 %d 个" % (
            r_ok["egress"]["masked_sha"][:16], r_ok["placeholders"]))
        p("  - 回包已本地回填（占位符全部还原）；示例：")
        shown = (r_ok.get("result") or "").strip().splitlines()[:5]
        for ln in shown:
            p("    > " + ln[:100])
        if args.show_text:
            p("  - 完整回填结果：")
            for ln in (r_ok.get("result") or "").splitlines():
                p("    " + ln)
        if real_key:
            p("  - 按 DeepSeek 空闲价目粗算本次费用：约 **¥%s**（输入 %s / 输出 %s tokens）" % (
                _cost_cny(usage), usage.get("prompt_tokens"), usage.get("completion_tokens")))
        else:
            p("  - 本地模拟端点不计费（¥0）；真实 Key 跑同一条命令即可得到真实耗时与费用")
        # 重复发送应被拒绝
        r_dup = blue.send(args.org, sid, consent=True, purpose="信用证要素中文摘要")
        p("- 同一会话重复发送 → 拒绝：%s" % (r_dup.get("error") or "?"))
    else:
        p("- ❌ 授权外发失败：%s" % r_ok.get("error"))

    eg = blue.egress_report(args.org)
    proof = blue.zero_egress_proof(args.org)
    p("- 外发台账：%d 条，哈希链校验 **%s**，head=`%s…`" % (
        eg["count"], "通过" if eg["chain_ok"] else "失败", eg["head_hash"][:24]))
    p("- 零外发证明（未外发的企业库）: `zero_egress=%s`" % blue.zero_egress_proof("demo-untouched-org")["zero_egress"])
    p()
    p("## 五、人工动作统计")
    p()
    p("- 6 份文件共 %d 个字段；员工动作合计 **%d 次**（1 次命名 + 3 次确认 + 6 次整单采用）" % (
        total_fields, clicks))
    p("- 未做任何逐字段标注；重复采用不会重复计分；驳回/更正始终优先于采用。")
    p()

    out = "\n".join(L) + "\n"
    if args.report:
        rp = args.report if os.path.isabs(args.report) else os.path.join(ROOT, args.report)
        os.makedirs(os.path.dirname(rp), exist_ok=True)
        with open(rp, "w", encoding="utf-8") as f:
            f.write(out)
        print("[report] %s" % rp)

    if mock_srv:
        mock_srv.shutdown()
    if tmp:
        shutil.rmtree(tmp, ignore_errors=True)
    return 0


if __name__ == "__main__":
    sys.exit(main())

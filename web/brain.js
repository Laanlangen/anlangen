/* anlangen 企业大脑工作台
   零外部依赖；所有数据来自 /api/brain/*，页面本身不发任何第三方请求。
   令牌与企业数据台共用本机存储；模型 Key 只存 sessionStorage，通过请求头发送。 */

const LS = 'anlangen.admin';
const URL_TOKEN = new URLSearchParams(location.search).get('token') || '';
let TOKEN = URL_TOKEN || localStorage.getItem(LS) || '';
if (URL_TOKEN) { try { localStorage.setItem(LS, URL_TOKEN); } catch (e) { /* 隐私模式 */ } }

let DOCS = [], CUR = null, SEL = null, TAB = 'extract', BLUE = null, CAL = null, KS = null;
let UPLOAD_FILE = null, TOAST_T = null, HIDE_SIG = false;

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.prototype.slice.call(document.querySelectorAll(s));
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN'));
const clamp = (n, lo, hi) => Math.max(lo, Math.min(hi, n));
const STATUS_CN = { auto: '自动', review: '待核', confirmed: '已确认', corrected: '已更正', rejected: '已驳回' };

function toast(msg, ms) {
  const t = $('#toast');
  t.textContent = msg;
  t.hidden = false;
  clearTimeout(TOAST_T);
  TOAST_T = setTimeout(() => { t.hidden = true; }, ms || 2400);
}
function setMsg(sel, msg, kind) {
  const el = $(sel);
  if (!el) return;
  el.textContent = msg || '';
  el.className = 'br-msg' + (kind ? ' ' + kind : '');
}

function byokHeaders() {
  const key = ($('#llmKey') ? $('#llmKey').value : '').trim();
  const h = {};
  if (key) {
    h['X-LLM-Key'] = key;
    h['X-LLM-Provider'] = ($('#llmProvider') ? $('#llmProvider').value : '').trim();
    const m = ($('#llmModel') ? $('#llmModel').value : '').trim();
    if (m) h['X-LLM-Model'] = m;
  }
  return h;
}

async function api(path, body, opt) {
  let url = path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN);
  const init = { method: body !== undefined ? 'POST' : 'GET', headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  if (opt && opt.byok) Object.assign(init.headers, byokHeaders());
  let r;
  try { r = await fetch(url, init); }
  catch (e) { return { ok: false, error: '网络错误：' + e.message }; }
  if (r.status === 403) { showGate('令牌无效或已失效，请重新输入'); throw new Error('403'); }
  try { return await r.json(); }
  catch (e) { return { ok: false, error: '返回不是 JSON（HTTP ' + r.status + '）' }; }
}

function showGate(msg) {
  $('#main').hidden = true;
  $('#gate').hidden = false;
  if (msg) $('#gateErr').textContent = msg;
}
function enter() {
  $('#gate').hidden = true;
  $('#main').hidden = false;
  $('#linkEnt').href = '/enterprise?token=' + encodeURIComponent(TOKEN);
  $('#gateErr').textContent = '';
}

/* ---------------- 顶栏 KPI 与文档列表 ---------------- */
function renderKpis(s) {
  s = s || {};
  const total = (s.auto || 0) + (s.review || 0);
  const items = [
    { k: '文档', v: num(s.docs || 0), d: '独立大脑库' },
    { k: '抽取字段', v: num(total), d: '本地规则 + 学习' },
    { k: '自动命中', v: num(s.auto || 0), d: '无需逐条看', cls: 'good' },
    { k: '待核', v: num(s.review || 0), d: '需要人确认', cls: (s.review || 0) > 0 ? 'warn' : '' },
    { k: '复核样本', v: num(s.samples || 0), d: '确认 / 更正 / 驳回' },
    { k: '隐式信号', v: num(s.events || 0), d: '点开 / 忽略 / 沿用版式' },
  ];
  $('#kpis').innerHTML = items.map((it) =>
    `<div><div class="k">${esc(it.k)}</div><div class="v ${it.cls || ''}">${esc(it.v)}</div>` +
    `<div class="d">${esc(it.d)}</div></div>`).join('');
}

function renderDocList() {
  const box = $('#docList');
  $('#docCount').textContent = (DOCS.length || 0) + ' 份';
  if (!DOCS.length) {
    box.innerHTML = '<p class="muted">还没有文档。先在左侧抽取一份。</p>';
    return;
  }
  box.innerHTML = DOCS.map((d) => {
    const title = d.title || d.filename || ('文档 #' + d.id);
    return `<div class="doc-item ${CUR && CUR.id === d.id ? 'on' : ''}" data-id="${d.id}">
      <div class="t">${esc(title)}</div>
      <div class="m">#${d.id} · ${num(d.chars)} 字 · 共 ${num(d.total)} 条
        <b>${num(d.auto)} 自动</b> · ${num(d.review)} 待核` +
      (d.confirmed ? ` · ${num(d.confirmed)} 确认` : '') +
      (d.corrected ? ` · ${num(d.corrected)} 更正` : '') +
      (d.rejected ? ` · <i>${num(d.rejected)} 驳回</i>` : '') + `</div></div>`;
  }).join('');
  $$('#docList .doc-item').forEach((el) => {
    el.addEventListener('click', () => loadDoc(+el.dataset.id));
  });
}

async function refreshMeta() {
  const d = await api('/api/brain/docs?limit=100');
  if (!d.ok) return;
  DOCS = d.docs || [];
  renderKpis(d.summary || {});
  renderDocList();
  const s = d.summary || {};
  $('#sub').innerHTML = `本企业独立库 <code>${esc(s.brain || '')}</code> · 引擎 <b>${esc(s.engine || '')}</b> · ` +
    `红区本地运行 <b>uses_llm=false</b> · 外发只走四期蓝区且逐次授权`;
}

/* ---------------- 载入文档 ---------------- */
async function loadDoc(id) {
  const res = await api('/api/brain/doc?id=' + encodeURIComponent(id) + '&full=1');
  if (!res.ok) { toast(res.error || '载入失败'); return; }
  CUR = res;
  CUR.text = res.text || '';
  SEL = null;
  KS = null;
  resetBlueUI();
  renderWork();
  highlightDocItem();
  switchTab(TAB, true);
}

function highlightDocItem() {
  $$('#docList .doc-item').forEach((el) => {
    el.classList.toggle('on', !!(CUR && +el.dataset.id === CUR.id));
  });
}

async function reloadCurrent(keepMsg) {
  if (!CUR) return;
  const res = await api('/api/brain/doc?id=' + encodeURIComponent(CUR.id) + '&full=1');
  if (res.ok) {
    const selId = SEL ? SEL.id : null;
    CUR = res;
    CUR.text = res.text || '';
    renderWork();
    if (selId) {
      SEL = CUR.fields.find((f) => f.id === selId) || null;
      if (SEL) selectField(SEL.id, true);
    }
  }
  await refreshMeta();
  if (!keepMsg) switchTab(TAB, true);
}

function renderWork() {
  if (!CUR) {
    $('#work').hidden = true;
    $('#emptyHint').hidden = false;
    return;
  }
  $('#emptyHint').hidden = true;
  $('#work').hidden = false;
  const title = CUR.title || CUR.filename || ('文档 #' + CUR.id);
  $('#docTitle').textContent = title;
  const st = CUR.stats || {};
  $('#docMeta').innerHTML = `#${CUR.id} · sha256 <span class="mono">${esc((CUR.sha256 || '').slice(0, 12))}</span> · ` +
    `${num(CUR.chars)} 字符 · 共 ${num(st.total)} 条 · ${num(st.auto)} 自动 · ${num(st.review)} 待核` +
    (st.confirmed ? ` · ${num(st.confirmed)} 确认` : '') +
    (st.corrected ? ` · ${num(st.corrected)} 更正` : '') +
    (st.rejected ? ` · ${num(st.rejected)} 驳回` : '') +
    (CUR.layout ? ` · 版式 <b>#${CUR.layout.layout_id}</b> 相似度 ${CUR.layout.similarity}` : '');
  renderAnnotated();
  renderFieldTable();
  renderFieldDetail(null);
  loadWordCand();
}

/* ---------------- 一期：正文标注、字段表、复核 ---------------- */
function fieldsInOrder() {
  return (CUR.fields || []).slice().sort((a, b) =>
    (a.start - b.start) || ((b.end - b.start) - (a.end - a.start)));
}

function renderAnnotated() {
  const root = $('#annotText');
  root.innerHTML = '';
  const txt = CUR.text || '';
  const fields = fieldsInOrder().filter((f) =>
    Number.isFinite(f.start) && Number.isFinite(f.end) && f.start >= 0 && f.end <= txt.length && f.end > f.start);
  let cursor = 0;
  const counts = { auto: 0, review: 0, confirmed: 0, corrected: 0, rejected: 0 };
  for (const f of fields) {
    if (f.start < cursor) continue; // 重叠的只用最先出现的一条标注；
    if (f.start > cursor) root.appendChild(document.createTextNode(txt.slice(cursor, f.start)));
    const m = document.createElement('mark');
    m.className = 'mk st-' + (f.status || 'review');
    m.dataset.id = f.id;
    m.title = `${f.label || f.field} | ${STATUS_CN[f.status] || f.status} | 置信 ${f.conf} | ${f.rule_id}`;
    m.textContent = txt.slice(f.start, f.end);
    m.addEventListener('click', () => selectField(f.id, false, true));
    root.appendChild(m);
    counts[f.status] = (counts[f.status] || 0) + 1;
    cursor = f.end;
  }
  if (cursor < txt.length) root.appendChild(document.createTextNode(txt.slice(cursor)));
  $('#legend').innerHTML =
    `<span><i class="auto"></i>自动 ${counts.auto}</span>` +
    `<span><i class="review"></i>待核 ${counts.review}</span>` +
    `<span><i class="confirmed"></i>已确认 ${counts.confirmed}</span>` +
    `<span><i class="corrected"></i>已更正 ${counts.corrected}</span>` +
    (counts.rejected ? `<span><i style="background:transparent;border-bottom:2px dotted var(--alert)"></i>已驳回 ${counts.rejected}</span>` : '');
}

function renderFieldTable() {
  const rows = fieldsInOrder();
  $('#fieldCount').textContent = rows.length ? `${rows.length} 条` : '';
  const tb = $('#fieldTable');
  if (!rows.length) {
    tb.innerHTML = '<tr><td class="empty" colspan="5">这份文档暂无字段命中。可以到「教学」里教一个新要素。</td></tr>';
    return;
  }
  tb.innerHTML = `<thead><tr><th>状态</th><th>字段 / 标签</th><th>值</th><th>置信</th><th>规则</th></tr></thead><tbody>` +
    rows.map((f) => `<tr data-id="${f.id}" class="${SEL && SEL.id === f.id ? 'on' : ''}">
      <td><span class="st ${esc(f.status)}">${esc(STATUS_CN[f.status] || f.status)}</span></td>
      <td><b>${esc(f.label || f.field)}</b><div class="mono">${esc(f.field)}</div></td>
      <td class="val">${esc(f.value)}</td>
      <td>${esc(f.conf)}</td>
      <td class="mono">${esc(f.rule_id)}</td></tr>`).join('') + '</tbody>';
  $$('#fieldTable tbody tr').forEach((tr) => {
    tr.addEventListener('click', () => {
      if (tr.dataset.id) selectField(+tr.dataset.id, false, true);
    });
  });
}

function selectField(id, silent, record) {
  if (!CUR) return;
  const f = (CUR.fields || []).find((x) => x.id === id);
  if (!f) return;
  SEL = f;
  $$('#annotText .mk').forEach((m) => m.classList.toggle('on', +m.dataset.id === id));
  $$('#fieldTable tbody tr').forEach((tr) => tr.classList.toggle('on', +tr.dataset.id === id));
  renderFieldDetail(f);
  if (record) {
    api('/api/brain/event', {
      doc_id: CUR.id, event: 'view_source', id: f.id, field: f.field,
    }).catch(() => {});
    HIDE_SIG = false;
  }
}

function renderFieldDetail(f) {
  const box = $('#fieldDetail');
  if (!f) {
    box.innerHTML = '<p class="muted">点正文标记或下表一行查看详情。</p>';
    return;
  }
  box.innerHTML = `<div class="fd-label">${esc(f.label || f.field)} <span class="mono">${esc(f.field)}</span> ` +
    `<span class="st ${esc(f.status)}">${esc(STATUS_CN[f.status] || f.status)}</span></div>
    <div class="fd-val">${esc(f.value)}</div>
    <div class="fd-meta">置信 <b>${esc(f.conf)}</b> · 规则 <span class="mono">${esc(f.rule_id)}</span> · ` +
    `偏移 ${esc(f.start)}–${esc(f.end)} · 归一化 ${esc(f.norm || '—')}` +
    (f.review_action ? `<br>人工：${esc(f.review_action)} · ${esc(f.review_by || '')} · ${esc(f.review_at || '')}` +
      (f.review_value ? `（改为：${esc(f.review_value)}）` : '') : '') + `</div>
    <input id="fdCorrectVal" value="${esc(f.review_value || f.value)}" placeholder="更正后的值">
    <div class="actions">
      <button class="sm" id="fdConfirm">确认</button>
      <button class="sm" id="fdCorrect">更正为输入值</button>
      <button class="sm" id="fdReject">驳回</button>
    </div>`;
  $('#fdConfirm').addEventListener('click', () => doReview(f.id, 'confirm', ''));
  $('#fdCorrect').addEventListener('click', () => doReview(f.id, 'correct', $('#fdCorrectVal').value));
  $('#fdReject').addEventListener('click', () => doReview(f.id, 'reject', ''));
}

async function doReview(eid, action, value) {
  if (!CUR) return;
  const res = await api('/api/brain/review', {
    doc_id: CUR.id, id: eid, action: action, value: value || '',
  });
  if (!res.ok) { toast(res.error || '复核失败'); return; }
  toast(action === 'confirm' ? '已确认；样本已存入本企业大脑' :
    action === 'correct' ? '已更正；样本已存入本企业大脑' : '已驳回；样本已存入本企业大脑');
  await reloadCurrent(true);
}

async function doReExtract(silent) {
  if (!CUR) return false;
  const res = await api('/api/brain/extract', {
    text: CUR.text, title: CUR.title || '', filename: CUR.filename || '',
  });
  if (!res.ok) { if (!silent) toast(res.error || '重新抽取失败'); return false; }
  const newId = res.id;
  const doc = await api('/api/brain/doc?id=' + encodeURIComponent(newId) + '&full=1');
  if (doc.ok) { CUR = doc; CUR.text = doc.text || ''; SEL = null; KS = null; renderWork(); }
  await refreshMeta();
  highlightDocItem();
  if (TAB === 'learn') loadLex(); else if (TAB === 'judge') { loadCls(); loadCal(); }
  return true;
}

/* ---------------- 正文选中 → 教学 ---------------- */
function selectionOffsets(root) {
  const sel = window.getSelection();
  if (!sel || !sel.rangeCount || sel.isCollapsed) return null;
  const r = sel.getRangeAt(0);
  if (!root.contains(r.commonAncestorContainer)) return null;
  const pre = r.cloneRange();
  pre.selectNodeContents(root);
  pre.setEnd(r.startContainer, r.startOffset);
  const s = pre.toString().length;
  const raw = r.toString();
  const e = s + raw.length;
  if (!raw || e <= s) return null;
  return { start: s, end: e, value: raw };
}

async function doTeach() {
  if (!CUR) return;
  const field = $('#tField').value.trim();
  const label = $('#tLabel').value.trim();
  const value = $('#tValue').value.trim();
  const s = $('#tStart').value.trim(), e = $('#tEnd').value.trim();
  if (!field) { setMsg('#teachMsg', '需要字段英文标识', 'err'); return; }
  const body = { doc_id: CUR.id, field, label: label || field, value };
  if (s !== '' && e !== '') { body.start = +s; body.end = +e; }
  const res = await api('/api/brain/teach', body);
  if (!res.ok) { setMsg('#teachMsg', res.error || '教学失败', 'err'); return; }
  setMsg('#teachMsg', `模板 #${res.template_id} 已确认 ${res.confirms} 次` +
    (res.promote_to_auto ? '，已升级为自动' : '，再教几次可升级自动'), 'ok');
  toast('模板已入库；正在用新模板重抽当前文档');
  const ok = await doReExtract(true);
  if (ok) toast('已按新学模板刷新当前文档');
}

async function loadWordCand() {
  if (!CUR) return;
  const d = await api('/api/brain/suggest?id=' + encodeURIComponent(CUR.id) + '&limit=18');
  const box = $('#wordCand');
  if (!d.ok) { box.innerHTML = '<p class="muted">' + esc(d.error || '候选加载失败') + '</p>'; return; }
  const terms = d.terms || [];
  if (!terms.length) { box.innerHTML = '<p class="muted">没有找到候选词。</p>'; return; }
  box.innerHTML = terms.map((t) =>
    `<span class="chip" title="${esc(t.why)}，出现 ${esc(t.count)} 次">${esc(t.term)}` +
    `<small>${esc(t.zh || t.why)}</small></span>`).join('');
}

/* ---------------- 二期：词典、版式、信号 ---------------- */
async function loadLex() {
  const d = await api('/api/brain/lexicon?limit=100');
  const tb = $('#lexTable');
  if (!d.ok) { setMsg('#lexMsg', d.error || '加载失败', 'err'); return; }
  const tpls = (d.lexicon && d.lexicon.templates) || [];
  tb.innerHTML = `<thead><tr><th>字段 / 标签</th><th>左锚点</th><th>右锚点</th><th>类型</th><th>命中</th><th>确认</th><th>否定</th><th>样例</th></tr></thead><tbody>` +
    (tpls.length ? tpls.map((t) => `<tr title="模板 #${t.id}">
      <td><b>${esc(t.label || t.field)}</b><div class="mono">${esc(t.field)}</div></td>
      <td class="mono">${esc(t.left_ctx)}</td><td class="mono">${esc(t.right_ctx)}</td>
      <td>${esc(t.kind)}</td><td>${num(t.hits)}</td><td><b>${num(t.confirms)}</b></td>
      <td>${num(t.rejections)}</td><td class="val">${esc(t.sample)}</td></tr>`).join('')
      : '<tr><td class="empty" colspan="8">还没有锚点模板。到一期点「教一次」，或在复核里确认字段。</td></tr>') + '</tbody>';
  const layouts = d.layouts || [];
  $('#layoutTable').innerHTML = `<thead><tr><th>#</th><th>标题</th><th>文档数</th><th>指纹</th><th>最近出现</th></tr></thead><tbody>` +
    (layouts.length ? layouts.map((l) => `<tr>
      <td>${l.id}</td><td>${esc(l.title || '未命名版式')}</td><td><b>${num(l.docs)}</b></td>
      <td class="mono">${esc(l.fp)}</td><td class="mono">${esc(l.seen_at || '')}</td></tr>`).join('')
      : '<tr><td class="empty" colspan="5">尚无版式记录。</td></tr>') + '</tbody>';
  loadSignals();
}

async function loadSignals() {
  if (!CUR) return;
  const d = await api('/api/brain/signals?doc_id=' + encodeURIComponent(CUR.id));
  const tb = $('#signalTable');
  if (!d.ok) return;
  const sig = d.signals || {};
  const keys = Object.keys(sig).sort();
  tb.innerHTML = `<thead><tr><th>字段</th><th>显式权重</th><th>隐式权重</th><th>事件明细（本文）</th></tr></thead><tbody>` +
    (keys.length ? keys.map((k) => {
      const s = sig[k] || {};
      const ev = Object.keys(s.events || {}).map((x) => `${x} × ${s.events[x]}`).join(' · ') || '—';
      return `<tr><td><b>${esc(k)}</b></td>
        <td>${s.explicit ? (s.explicit > 0 ? '+' : '') + s.explicit : '0'}</td>
        <td>${s.implicit ? (s.implicit > 0 ? '+' : '') + s.implicit : '0'}</td>
        <td>${esc(ev)}</td></tr>`;
    }).join('') : '<tr><td class="empty" colspan="4">本文还没有学习信号：点正文标记会记隐式「查看原文」，复核会记显式样本。</td></tr>') + '</tbody>';
}

/* ---------------- 三期：分类、关键句、校准 ---------------- */
function renderScores(scores) {
  const keys = Object.keys(scores || {}).sort((a, b) => scores[b] - scores[a]);
  return keys.map((k) => {
    const v = Number(scores[k]) || 0;
    const pct = clamp(v <= 1 ? v * 100 : v, 0, 100);
    return `<div class="bar-row"><div class="bl" title="${esc(k)}">${esc(k)}</div>
      <div class="bar-track"><div class="bar-fill" style="width:${pct.toFixed(1)}%"></div></div>
      <div class="bv">${esc(Number(v).toFixed(3))}</div></div>`;
  }).join('');
}

async function loadCls() {
  if (!CUR) return;
  const r = await api('/api/brain/classify', { doc_id: CUR.id });
  const now = $('#clsNow');
  const result = $('#clsResult');
  if (!r.ok) { now.innerHTML = '<span class="muted">' + esc(r.error || '分类失败') + '</span>'; return; }
  const srcCN = r.source === 'learned' ? '本企业已学分类器' : '先验规则（尚未训练）';
  now.innerHTML = `<b>${esc(r.label)}</b>置信 ${esc(r.confidence)} <span class="st ${r.source === 'learned' ? 'auto' : 'review'}">${esc(srcCN)}</span>` +
    (r.trained_docs ? `<div class="muted">已用本企业 ${r.trained_docs} 篇标注训练 · 算法 ${esc(r.algorithm || '')}</div>` : '');
  const why = (r.why || []).concat(r.why_terms || []);
  result.innerHTML = renderScores(r.scores || {}) +
    (why.length ? `<div class="muted">依据：${why.map((x) => `<span class="chip">${esc(x)}</span>`).join(' ')}</div>` : '') +
    (r.note ? `<div class="muted">${esc(r.note)}</div>` : '');
}

async function trainCls() {
  if (!CUR) return;
  const label = $('#clsLabel').value.trim();
  if (!label) { setMsg('#clsMsg', '先填一个类型标签', 'err'); return; }
  const r = await api('/api/brain/classify/train', { doc_id: CUR.id, label });
  if (!r.ok) { setMsg('#clsMsg', r.error || '训练失败', 'err'); return; }
  setMsg('#clsMsg', `已训练：${r.label}（累计 ${r.docs} 篇，${r.labels.length} 类，词表 ${r.vocab}）`, 'ok');
  await loadCls();
}

async function loadKs() {
  if (!CUR) return;
  const top = clamp(parseInt($('#ksTop').value || '5', 10) || 5, 1, 20);
  const r = await api('/api/brain/sentences', { doc_id: CUR.id, top });
  const box = $('#ksList');
  if (!r.ok) { setMsg('#ksMsg', r.error || '打分失败', 'err'); return; }
  KS = r;
  const srcCN = r.source === 'learned' ? '已学权重' : '先验权重';
  $('#ksMeta').textContent = `${r.total_sentences || 0} 句 · ${srcCN} · ${r.algorithm || 'textrank+lr'}`;
  setMsg('#ksMsg', '', '');
  const sents = r.sentences || [];
  if (!sents.length) { box.innerHTML = '<p class="muted">没有可打分的句子。</p>'; return; }
  box.innerHTML = sents.map((s) => `<div class="ks-item" data-idx="${s.idx}">
    <div class="kt">${esc(s.text)}</div>
    <div class="km"><b>得分 ${esc(s.score)}</b><span>句子 #${s.idx}</span><span>中心性 ${esc(s.centrality)}</span>` +
    (s.why || []).map((w) => `<span class="chip">${esc(w)}</span>`).join('') +
    `<span style="margin-left:auto"></span>
      <button class="sm ks-fb" data-idx="${s.idx}" data-y="1">重要</button>
      <button class="sm ks-fb" data-idx="${s.idx}" data-y="0">不重要</button>
    </div></div>`).join('');
  $$('#ksList .ks-fb').forEach((b) => {
    b.addEventListener('click', () => doSentenceFeedback(+b.dataset.idx, +b.dataset.y));
  });
}

async function doSentenceFeedback(idx, label) {
  if (!CUR) return;
  const r = await api('/api/brain/sentence_feedback', { doc_id: CUR.id, idx, label });
  if (!r.ok) { setMsg('#ksMsg', r.error || '反馈失败', 'err'); return; }
  toast(`句子反馈已记（${r.samples} 条）` + (r.trained ? '，已微调权重' : '，满 5 条自动微调'));
  setMsg('#ksMsg', `样本 ${r.samples} 条 · ` + (r.trained ? '已微调逻辑回归权重' : '满 5 条自动微调'), 'ok');
  await loadKs();
}

async function loadCal() {
  const r = await api('/api/brain/calibration');
  const tb = $('#calTable');
  if (!r.ok) { setMsg('#calMsg', r.error || '校准加载失败', 'err'); return; }
  CAL = r;
  const sum = $('#calSum');
  sum.textContent = `复核 ${r.reviewed || 0} 条 · 精确率 ${r.precision == null ? '—' : r.precision}` +
    (r.ece == null ? '' : ` · ECE ${r.ece}`);
  const fields = r.fields || {};
  const keys = Object.keys(fields).sort();
  tb.innerHTML = `<thead><tr><th>字段 / 标签</th><th>出现</th><th>已复核</th><th>确认</th><th>更正</th><th>驳回</th><th>精确率</th><th>建议自动阈值</th></tr></thead><tbody>` +
    (keys.length ? keys.map((k) => {
      const f = fields[k];
      const thr = r.thresholds && r.thresholds[k];
      return `<tr data-field="${esc(k)}">
        <td><b>${esc(f.label || k)}</b><div class="mono">${esc(k)}</div></td>
        <td>${num(f.total)}</td><td>${num(f.reviewed)}</td><td>${num(f.confirmed)}</td>
        <td>${num(f.corrected)}</td><td>${num(f.rejected)}</td>
        <td>${f.precision == null ? '—' : f.precision}</td>
        <td>${thr == null ? '<span class="muted">— 样本不足</span>' : '<b>' + esc(thr) + '</b>'}</td></tr>`;
    }).join('') : '<tr><td class="empty" colspan="8">还没有复核记录。到一期确认/更正/驳回几条后，这里会自动生成校准表。</td></tr>') + '</tbody>';
  $('#calDetail').innerHTML = '';
  $$('#calTable tbody tr').forEach((tr) => {
    if (!tr.dataset.field) return;
    tr.addEventListener('click', () => renderCalDetail(tr.dataset.field));
  });
  setMsg('#calMsg', '', '');
}

function renderCalDetail(field) {
  const f = CAL && CAL.fields ? CAL.fields[field] : null;
  if (!f) return;
  const rows = (f.curve || []).map((c) => `<tr><td>${esc(c.bucket)}</td><td>${c.n}</td><td>${c.pass}</td>
    <td>${c.pass_rate}</td><td>${c.wilson_low} – ${c.wilson_high}</td><td>${c.adjusted_rate}</td>
    <td>${c.recommended ? '<b>推荐</b>' : '—'}</td></tr>`).join('');
  $('#calDetail').innerHTML = `<div class="card-h" style="margin-top:10px">${esc(f.label || field)} 分档曲线
      <span>通过率 + Wilson 95% 区间 + Beta 平滑；样本少不虚高</span></div>
    <div class="tbl-scroll"><table class="tbl"><thead><tr><th>置信分档</th><th>n</th><th>确认</th><th>通过率</th>
      <th>Wilson 95%</th><th>平滑率</th><th>建议</th></tr></thead><tbody>${rows || '<tr><td class="empty" colspan="7">暂无分档数据</td></tr>'}</tbody></table></div>`;
}

/* ---------------- 四期：蓝区 ---------------- */
function resetBlueUI() {
  BLUE = null;
  const m = $('#blueMasked'); if (m) m.textContent = '（尚未生成预览）';
  const c = $('#blueCounts'); if (c) c.innerHTML = '';
  const r = $('#blueResult'); if (r) r.innerHTML = '';
  const src = $('#blueSrc'); if (src) src.value = '';
  if ($('#blueConsent')) $('#blueConsent').checked = false;
  if ($('#btnBlueSend')) $('#btnBlueSend').disabled = true;
  setMsg('#blueMsg', '', '');
  setMsg('#blueSendMsg', '', '');
}

function updateBlueSendState() {
  const ok = !!(BLUE && BLUE.session_id && $('#blueConsent').checked);
  $('#btnBlueSend').disabled = !ok;
}

async function doBluePreview() {
  const text = $('#blueSrc').value.trim();
  if (!text) { setMsg('#blueMsg', '先在下方填入原文，或点「用当前文档正文」', 'err'); return; }
  const r = await api('/api/brain/blue/preview', { text, purpose: $('#bluePurpose').value.trim() });
  if (!r.ok) { setMsg('#blueMsg', r.error || '脱敏失败', 'err'); return; }
  BLUE = r;
  $('#blueMasked').textContent = r.masked || '';
  const cs = Object.keys(r.counts || {}).map((k) => `<span class="chip"><b>${esc(k)}</b> × ${esc(r.counts[k])}</span>`).join('');
  const ps = (r.placeholders || []).map((p) => `<span class="chip">${esc(p)}</span>`).join('');
  $('#blueCounts').innerHTML = cs + ps + `<span class="chip">原 ${num(r.chars)} 字符</span>`;
  setMsg('#blueMsg', r.airgap ? 'airgap 已开启：可预览，但外发会被硬拒绝' :
    `已生成脱敏会话 ${r.session_id}（未外发）`, r.airgap ? 'err' : 'ok');
  $('#blueResult').innerHTML = '';
  $('#blueConsent').checked = false;
  updateBlueSendState();
}

async function doBlueSend() {
  if (!BLUE) { setMsg('#blueSendMsg', '先生成脱敏预览', 'err'); return; }
  if (!$('#blueConsent').checked) { setMsg('#blueSendMsg', '必须勾选逐次授权才能外发', 'err'); return; }
  setMsg('#blueSendMsg', '外发中…', '');
  const r = await api('/api/brain/blue/send', {
    session_id: BLUE.session_id, consent: true, purpose: $('#bluePurpose').value.trim(),
  }, { byok: true });
  const box = $('#blueResult');
  if (!r.ok) {
    const blocked = r.blocked ? `（${r.blocked}）` : '';
    box.innerHTML = `<div class="err"><b>未外发/失败${esc(blocked)}：</b>${esc(r.error || '未知错误')}</div>` +
      (r.note ? `<div class="muted">${esc(r.note)}</div>` : '') +
      (r.egress ? `<div class="muted">台账：hash ${esc(r.egress.hash)} · 尝试已记入哈希链</div>` : '');
    setMsg('#blueSendMsg', r.error || '外发失败', 'err');
    if (r.egress) { BLUE = null; $('#blueConsent').checked = false; }
    updateBlueSendState();
    await loadEgress();
    return;
  }
  box.innerHTML = `<div><b>外发成功</b> · 只发占位符 ${r.placeholders} 处 · 本地回填完成</div>
    <div class="muted">${esc(r.note || '')}</div>
    <div class="card-h" style="margin-top:10px">回填后的结果 <span>模型只见过占位符</span></div>
    <div class="block">${esc(r.result || '')}</div>
    <details class="llm-box"><summary>查看实际外发的脱敏回包（含占位符）</summary>
      <div class="block">${esc(r.masked_reply || '')}</div></details>
    <div class="muted">本次台账：prev_hash <span class="mono">${esc((r.egress || {}).prev_hash || '')}</span> →
      hash <span class="mono">${esc((r.egress || {}).hash || '')}</span></div>`;
  setMsg('#blueSendMsg', '已外发并写入哈希链台账', 'ok');
  BLUE = null;
  $('#blueConsent').checked = false;
  updateBlueSendState();
  await loadEgress();
}

async function loadEgress() {
  const r = await api('/api/brain/egress');
  if (!r.ok) { setMsg('#egMsg', r.error || '加载失败', 'err'); return; }
  const rep = r.report || {}, proof = r.proof || {}, st = r.status || {};
  $('#egSum').innerHTML = `外发 <b>${rep.count || 0}</b> 条 · 哈希链 ` +
    (rep.chain_ok ? '<b>校验通过</b>' : '<b style="color:var(--alert)">校验失败</b>') +
    ` · 蓝区 ${esc(st.blue || '')} · airgap ${st.airgap ? '开' : '关'}`;
  const rows = rep.records || [];
  $('#egTable').innerHTML = `<thead><tr><th>#</th><th>时间</th><th>目的</th><th>操作人</th><th>字符</th><th>占位符</th><th>prev_hash</th><th>hash</th></tr></thead><tbody>` +
    (rows.length ? rows.map((x) => `<tr><td>${x.id}</td><td class="mono">${esc(x.ts)}</td>
      <td>${esc(x.purpose)}</td><td>${esc(x.by_who)}</td><td>${x.chars}</td><td>${x.placeholders}</td>
      <td class="mono" title="${esc(x.prev_hash)}">${esc(String(x.prev_hash || '').slice(0, 12))}…</td>
      <td class="mono" title="${esc(x.hash)}">${esc(String(x.hash || '').slice(0, 12))}…</td></tr>`).join('')
      : '<tr><td class="empty" colspan="8">外发台账为空：红区零外发，蓝区尚未授权外发。</td></tr>') + '</tbody>';
  $('#egProof').innerHTML = `<b>零外发证明</b>：${proof.zero_egress ? '成立（外发记录 0 条）' : '当前有 ' + (rep.count || 0) + ' 条外发记录'}<br>` +
    `哈希链：${rep.chain_ok ? '通过' : '失败'} · 链头 <span class="mono">${esc(rep.head_hash || 'GENESIS')}</span><br>` +
    `证明 sha256：<span class="mono">${esc(proof.proof_sha256 || '—')}</span>` +
    `<div class="muted">${esc(proof.note || '')} · 红区：${esc(st.red || '')}</div>`;
  setMsg('#egMsg', '', '');
}

/* ---------------- 页签切换 ---------------- */
function switchTab(tab, force) {
  TAB = tab;
  $$('#tabs button').forEach((b) => b.classList.toggle('on', b.dataset.tab === tab));
  $$('.br-panel').forEach((p) => { p.hidden = p.dataset.panel !== tab; });
  if (!CUR) return;
  if (tab === 'extract') { /* 已随 renderWork 渲染 */ }
  if (tab === 'learn') loadLex();
  if (tab === 'judge') {
    loadCls();
    loadCal();
    if (!KS) loadKs();
  }
  if (tab === 'blue') {
    if (!BLUE) loadEgress();
  }
}

/* ---------------- 上传与抽取 ---------------- */
function onFileChange() {
  const f = $('#fileInput').files && $('#fileInput').files[0];
  UPLOAD_FILE = null;
  setMsg('#upMsg', '', '');
  if (!f) return;
  if (f.size > 12 * 1024 * 1024) { setMsg('#upMsg', '文件超过 12MB，请拆分', 'err'); return; }
  if (/\.(txt|md|html?|csv|json)$/i.test(f.name)) {
    const rd = new FileReader();
    rd.onload = () => {
      $('#upText').value = String(rd.result || '');
      if (!$('#upTitle').value.trim()) $('#upTitle').value = f.name.replace(/\.[^.]+$/, '');
      setMsg('#upMsg', '文本已读入，可直接编辑后抽取', 'ok');
    };
    rd.readAsText(f, 'utf-8');
  } else {
    UPLOAD_FILE = { name: f.name, file: f };
    $('#upText').value = '';
    if (!$('#upTitle').value.trim()) $('#upTitle').value = f.name.replace(/\.[^.]+$/, '');
    setMsg('#upMsg', '将上传解析：' + f.name, '');
  }
}

function fileToDataURL(file) {
  return new Promise((resolve, reject) => {
    const rd = new FileReader();
    rd.onload = () => resolve(String(rd.result || ''));
    rd.onerror = () => reject(new Error('读取文件失败'));
    rd.readAsDataURL(file);
  });
}

async function doUpload(ev) {
  ev.preventDefault();
  const text = $('#upText').value;
  const title = $('#upTitle').value.trim();
  const body = { title };
  if (text.trim()) body.text = text;
  else if (UPLOAD_FILE) {
    try { body.file = { name: UPLOAD_FILE.name, data: await fileToDataURL(UPLOAD_FILE.file) }; }
    catch (e) { setMsg('#upMsg', e.message, 'err'); return; }
  } else { setMsg('#upMsg', '请选择文件或粘贴正文', 'err'); return; }
  setMsg('#upMsg', '抽取中…', '');
  const r = await api('/api/brain/extract', body);
  if (!r.ok) { setMsg('#upMsg', r.error || '抽取失败', 'err'); return; }
  UPLOAD_FILE = null;
  $('#uploadForm').reset();
  setMsg('#upMsg', `已入库：文档 #${r.id}，${r.stats.total} 条（${r.stats.auto} 自动 / ${r.stats.review} 待核）`, 'ok');
  await refreshMeta();
  await loadDoc(r.id);
  toast('抽取完成并已存入本企业大脑');
}

/* ---------------- 启动 ---------------- */
$$('#tabs button').forEach((b) => b.addEventListener('click', () => switchTab(b.dataset.tab)));

$('#btnEnter').addEventListener('click', async () => {
  TOKEN = ($('#token').value || '').trim();
  if (!TOKEN) { $('#gateErr').textContent = '请输入企业令牌'; return; }
  try { localStorage.setItem(LS, TOKEN); } catch (e) { /* 隐私模式 */ }
  enter();
  try { await bootData(); } catch (e) { /* api 已处理 403 */ }
});
$('#token').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#btnEnter').click(); });
$('#btnOut').addEventListener('click', () => {
  try { localStorage.removeItem(LS); } catch (e) { /* 忽略 */ }
  TOKEN = '';
  CUR = null; DOCS = [];
  showGate('');
});
$('#btnRefresh').addEventListener('click', async () => {
  await refreshMeta();
  if (CUR) await loadDoc(CUR.id);
  if (TAB === 'blue') loadEgress();
  toast('已刷新');
});
$('#fileInput').addEventListener('change', onFileChange);
$('#uploadForm').addEventListener('submit', doUpload);
$('#btnAccept').addEventListener('click', async () => {
  if (!CUR) return;
  const res = await api('/api/brain/accept', { doc_id: CUR.id });
  if (!res.ok) { toast(res.error || '采用失败'); return; }
  const pro = (res.promoted || []).length;
  toast(`已整单采用 ${res.accepted} 条：无需逐条标注，采用已记为弱确认` +
    (pro ? `；${pro} 个模板升为自动` : res.learned_pending ? `；${res.learned_pending} 条待核模板累计采用次数` : ''));
  await reloadCurrent(true);
});
$('#btnReExtract').addEventListener('click', async () => {
  const ok = await doReExtract(false);
  if (ok) toast('已重新抽取并刷新学习字段');
});
$('#btnWordCand').addEventListener('click', () => { loadWordCand(); toast('已刷新领域词候选'); });
$('#btnSelTeach').addEventListener('click', () => {
  const sel = selectionOffsets($('#annotText'));
  if (!sel) { setMsg('#teachMsg', '先在左侧正文里拖选一段文字', 'err'); return; }
  $('#tValue').value = sel.value;
  $('#tStart').value = sel.start;
  $('#tEnd').value = sel.end;
  setMsg('#teachMsg', `已抓取 ${sel.start}–${sel.end}，再填字段/标签即可教`, 'ok');
});
$('#btnTeach').addEventListener('click', doTeach);
$('#btnLexRefresh').addEventListener('click', () => { loadLex(); toast('词典与版式已刷新'); });
$('#btnClsTrain').addEventListener('click', trainCls);
$('#btnClsPredict').addEventListener('click', async () => { await loadCls(); toast('已预测'); });
$('#btnKs').addEventListener('click', () => { loadKs(); });
$('#btnCal').addEventListener('click', () => { loadCal(); toast('校准表已刷新'); });
$('#btnBlueText').addEventListener('click', () => {
  if (!CUR) return;
  $('#blueSrc').value = CUR.text || '';
  if (!$('#bluePurpose').value.trim()) $('#bluePurpose').value = (CUR.title || '文档') + ' 要素摘要';
  setMsg('#blueMsg', '已填入当前文档正文（尚未脱敏）', '');
});
$('#btnBluePreview').addEventListener('click', doBluePreview);
$('#blueConsent').addEventListener('change', updateBlueSendState);
$('#btnBlueSend').addEventListener('click', doBlueSend);
$('#btnEgress').addEventListener('click', () => { loadEgress(); toast('台账已刷新'); });

/* BYOK Key：只存当前标签页 sessionStorage，不写 localStorage、不进服务端。 */
const LLM_SS = 'anlangen.brain.llm';
$('#llmKey').addEventListener('input', () => {
  try {
    sessionStorage.setItem(LLM_SS, JSON.stringify({
      key: $('#llmKey').value.trim(), provider: $('#llmProvider').value,
      model: $('#llmModel').value.trim(),
    }));
  } catch (e) { /* 忽略 */ }
});
['#llmProvider', '#llmModel'].forEach((s) => $(s).addEventListener('change', () => {
  try {
    const old = JSON.parse(sessionStorage.getItem(LLM_SS) || '{}');
    sessionStorage.setItem(LLM_SS, JSON.stringify({
      key: $('#llmKey').value.trim(), provider: $('#llmProvider').value,
      model: $('#llmModel').value.trim(),
    }));
    if (old && old.key) { /* 保留 key */ }
  } catch (e) { /* 忽略 */ }
}));
try {
  const saved = JSON.parse(sessionStorage.getItem(LLM_SS) || 'null');
  if (saved) {
    if (saved.provider) $('#llmProvider').value = saved.provider;
    if (saved.model) $('#llmModel').value = saved.model;
    if (saved.key) $('#llmKey').value = saved.key;
  }
} catch (e) { /* 忽略 */ }

async function bootData() {
  const qTab = new URLSearchParams(location.search).get('tab');
  if (['extract', 'learn', 'judge', 'blue'].includes(qTab)) TAB = qTab;
  await refreshMeta();
  if (!DOCS.length) {
    $('#emptyHint').hidden = false;
    $('#work').hidden = true;
    return;
  }
  const want = parseInt(new URLSearchParams(location.search).get('doc') || '0', 10);
  const pick = (want && DOCS.find((d) => d.id === want)) || (CUR && DOCS.find((d) => d.id === CUR.id)) || DOCS[0];
  await loadDoc(pick.id);
  loadEgress();
}

(async function boot() {
  if (!TOKEN) { $('#gate').hidden = false; return; }
  enter();
  try { await bootData(); } catch (e) { /* 403 已切回门禁 */ }
})();

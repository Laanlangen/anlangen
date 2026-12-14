/* 站主台：令牌 + 备案。所有请求把令牌放在头里，不写进 URL——
   放进 URL 会进浏览记录、进 Referer、进代理日志，等于把总闸抄在门上。 */

const LS = 'anlangen.owner.tok';
let TOK = '';
let STATE = {tokens: [], rows: [], docs: [], verify: null, total: 0};

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
  c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'}[c]));
const fmt = (s) => (s || '').replace('T', ' ').slice(0, 19);

async function api(path, opt = {}) {
  const r = await fetch(path, {
    method: opt.method || 'GET',
    headers: Object.assign({'Content-Type': 'application/json',
                            'X-Anlangen-Admin': TOK}, opt.headers || {}),
    body: opt.body ? JSON.stringify(opt.body) : undefined
  });
  const j = await r.json().catch(() => ({}));
  if (!r.ok) throw new Error(j.error || ('HTTP ' + r.status));
  return j;
}

/* ---------------- 门禁 ---------------- */
async function enter(token) {
  TOK = token.trim();
  $('#gateErr').textContent = '';
  try {
    const j = await api('/api/owner/tokens');
    if (j.me && j.me.role !== 'owner') {
      throw new Error('这张令牌是 ' + j.me.role + '，站主台只收 owner');
    }
    sessionStorage.setItem(LS, TOK);
    $('#gate').hidden = true;
    $('#main').hidden = false;
    STATE.tokens = j.tokens || [];
    STATE.verify = j.verify || null;
    renderTokens();
    renderChain();
    await Promise.all([loadLedger(), loadDocs()]);
  } catch (e) {
    $('#gateErr').textContent = /403|owner/.test(e.message)
      ? '进不去：' + e.message : '令牌不对，或这张不是 owner 令牌';
    sessionStorage.removeItem(LS);
  }
}

$('#btnEnter').addEventListener('click', () => {
  const t = $('#token').value.trim();
  if (!t) { $('#token').focus(); return; }
  enter(t);
});
$('#token').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#btnEnter').click(); });

/* ---------------- 令牌 ---------------- */
function renderTokens() {
  const tb = $('#tokTbl tbody');
  const list = STATE.tokens || [];
  $('#tokCount').textContent = list.length + ' 张 · 生效 '
    + list.filter(t => t.status === 'active').length + ' 张';
  if (!list.length) { tb.innerHTML = '<tr><td colspan="9" class="own-empty">还没有令牌</td></tr>'; return; }
  tb.innerHTML = list.map(t => {
    const on = t.status === 'active';
    return '<tr>' +
      '<td><code>' + esc(t.tid) + '</code></td>' +
      '<td>' + esc(t.label || '—') + '<br><span class="own-note">' + esc(t.org || '') + '</span></td>' +
      '<td><span class="own-tag' + (t.role === 'owner' ? ' o' : '') + '">' + esc(t.role) + '</span></td>' +
      '<td><code>' + esc(t.prefix || '—') + '</code></td>' +
      '<td>' + fmt(t.created_at) + '</td>' +
      '<td>' + (t.last_used ? fmt(t.last_used) : '<span class="own-note">没用过</span>') + '</td>' +
      '<td class="num">' + (t.uses || 0) + '</td>' +
      '<td><span class="own-tag ' + (on ? 'ok' : 'off') + '">' + (on ? '生效' : '已吊销') + '</span></td>' +
      '<td>' + (on ? '<button class="own-mini" data-revoke="' + esc(t.tid) + '">吊销</button>' : '') + '</td>' +
      '</tr>';
  }).join('');
  fillTidFilter();
}

function fillTidFilter() {
  const sel = $('#fTid');
  const keep = sel.value;
  sel.innerHTML = '<option value="">全部令牌</option>' +
    (STATE.tokens || []).map(t => '<option value="' + esc(t.tid) + '">'
      + esc(t.tid + ' · ' + (t.label || '')) + '</option>').join('');
  sel.value = keep || '';
}

document.addEventListener('click', async (e) => {
  const b = e.target.closest && e.target.closest('[data-revoke]');
  if (!b) return;
  const tid = b.getAttribute('data-revoke');
  const why = prompt('吊销 ' + tid + '，原因（会写进备案）：', '');
  if (why === null) return;
  try {
    await api('/api/owner/tokens/revoke', {method: 'POST', body: {tid, reason: why}});
    b.closest('tr').querySelector('td:last-child').innerHTML = '';
    await refresh();
  } catch (err) { alert('吊销失败：' + err.message); }
});

$('#btnNew').addEventListener('click', async () => {
  const btn = $('#btnNew');
  btn.disabled = true;
  try {
    const j = await api('/api/owner/tokens', {method: 'POST', body: {
      label: $('#nLabel').value.trim() || '未命名令牌',
      org: $('#nOrg').value.trim(),
      role: $('#nRole').value
    }});
    $('#newBox').hidden = false;
    $('#newTok').textContent = j.token;
    $('#nLabel').value = ''; $('#nOrg').value = '';
    await refresh();
  } catch (err) { alert('生成失败：' + err.message); }
  finally { btn.disabled = false; }
});

$('#btnCopy').addEventListener('click', async () => {
  const t = $('#newTok').textContent;
  try { await navigator.clipboard.writeText(t); $('#btnCopy').textContent = '已复制'; }
  catch (e) { $('#btnCopy').textContent = '请手动全选复制'; }
  setTimeout(() => { $('#btnCopy').textContent = '复制'; }, 1600);
});

/* ---------------- 备案 ---------------- */
async function loadLedger() {
  const q = new URLSearchParams({limit: '300'});
  if ($('#fAction').value) q.set('action', $('#fAction').value);
  if ($('#fTid').value) q.set('tid', $('#fTid').value);
  const j = await api('/api/owner/ledger?' + q.toString());
  STATE.rows = j.rows || [];
  STATE.verify = j.verify || STATE.verify;
  renderLedger();
  renderChain();
}

const ACT = {use: '使用', issue: '生成', revoke: '吊销', deny: '拒绝',
             export: '导出', ingest: '入库'};

function renderLedger() {
  const tb = $('#ledgerTbl tbody');
  const rows = STATE.rows || [];
  $('#ledgerNote').textContent = rows.length + ' 条（最近的在前）';
  if (!rows.length) { tb.innerHTML = '<tr><td colspan="9" class="own-empty">这个条件下没有记录</td></tr>'; return; }
  tb.innerHTML = rows.map(r => {
    const bad = r.action === 'deny';
    return '<tr>' +
      '<td class="num">' + r.id + '</td>' +
      '<td>' + fmt(r.at) + '</td>' +
      '<td><code>' + esc(r.tid || '—') + '</code></td>' +
      '<td><span class="own-tag' + (bad ? ' off' : (r.action === 'issue' ? ' ok' : '')) + '">'
        + esc(ACT[r.action] || r.action) + '</span></td>' +
      '<td>' + esc(r.actor || '—') + '</td>' +
      '<td><code>' + esc(r.ip || '—') + '</code></td>' +
      '<td><code>' + esc(r.path || '—') + '</code></td>' +
      '<td>' + esc(r.detail || '') + '</td>' +
      '<td><code title="' + esc(r.hash) + '">' + esc((r.hash || '').slice(0, 8)) + '</code></td>' +
      '</tr>';
  }).join('');
}

function renderChain() {
  const v = STATE.verify;
  const el = $('#chainLine');
  if (!v) { el.textContent = '还没核对'; return; }
  if (v.ok) {
    el.className = 'own-sub';
    el.innerHTML = '<b>哈希链完好</b> · 已核对 ' + v.checked + ' / ' + v.total
      + ' 条 · 链头 <code>' + esc((v.head || '').slice(0, 16)) + '…</code>';
  } else {
    el.className = 'own-sub bad';
    el.innerHTML = '<b>哈希链在第 ' + (v.broken && v.broken.id) + ' 条断开</b> · 已核对 '
      + v.checked + ' 条 —— 这条之后的记录不能再当作原始记录使用，请立刻导出备案包。';
  }
}

$('#fAction').addEventListener('change', loadLedger);
$('#fTid').addEventListener('change', loadLedger);

/* ---------------- 文档库 ---------------- */
async function loadDocs() {
  try {
    const j = await api('/api/library/docs?limit=20');
    STATE.docs = j.docs || [];
    $('#docLine').textContent = '共 ' + (j.total || 0) + ' 篇'
      + (j.total ? '；下表是最近入库的 20 篇' : '；插件还没推过文档');
    const tb = $('#docTbl tbody');
    if (!STATE.docs.length) {
      tb.innerHTML = '<tr><td colspan="7" class="own-empty">空库。跑一次插件导入就会出现在这里</td></tr>';
      return;
    }
    tb.innerHTML = STATE.docs.map(d => '<tr>' +
      '<td>' + esc(d.title || '（无标题）') + '</td>' +
      '<td>' + esc(d.source || '—') + '</td>' +
      '<td>' + esc(d.lang || '—') + '</td>' +
      '<td><span class="own-tag' + (d.level === 'shared' ? ' ok' : '') + '">'
        + (d.level === 'shared' ? '共享池' : '私密') + '</span></td>' +
      '<td><code>' + esc((d.plugin || '—') + (d.plugin_ver ? ' ' + d.plugin_ver : '')) + '</code></td>' +
      '<td class="num">' + (d.words || 0) + '</td>' +
      '<td>' + fmt(d.imported_at) + '</td>' +
      '</tr>').join('');
  } catch (e) {
    $('#docLine').textContent = '文档库读不到：' + e.message;
  }
}

/* ---------------- 刷新 / 导出 ---------------- */
async function refresh() {
  const j = await api('/api/owner/tokens');
  STATE.tokens = j.tokens || [];
  STATE.verify = j.verify || STATE.verify;
  renderTokens();
  renderChain();
  await Promise.all([loadLedger(), loadDocs()]);
}
$('#btnRefresh').addEventListener('click', () => refresh().catch(e => alert(e.message)));

$('#btnExport').addEventListener('click', async () => {
  try {
    const r = await fetch('/api/owner/ledger/export', {headers: {'X-Anlangen-Admin': TOK}});
    if (!r.ok) throw new Error('HTTP ' + r.status);
    const blob = await r.blob();
    const a = document.createElement('a');
    a.href = URL.createObjectURL(blob);
    a.download = 'anlangen-token-ledger.json';
    a.click();
    setTimeout(() => URL.revokeObjectURL(a.href), 4000);
    setTimeout(() => refresh().catch(() => {}), 600);   // 导出本身也进备案
  } catch (e) { alert('导出失败：' + e.message); }
});

/* ---------------- 启动 ---------------- */
(function boot() {
  const fromUrl = new URLSearchParams(location.search).get('token');
  if (fromUrl) { history.replaceState(null, '', location.pathname); enter(fromUrl); return; }
  const saved = sessionStorage.getItem(LS);
  if (saved) { enter(saved); return; }
  $('#gate').hidden = false;
})();

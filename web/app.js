/* anlangen 前端：原生 JS，零依赖。文案精简。 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function api(path, opts = {}) {
  const r = await fetch(path, {
    method: opts.method || 'GET',
    headers: {'Content-Type':'application/json'},
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return r.json();
}
const status = (t) => { $('#status').textContent = t; };

/* 标签 */
$$('.tab').forEach(tab => tab.addEventListener('click', async () => {
  $$('.tab').forEach(t => t.classList.remove('active'));
  $$('.panel').forEach(p => p.classList.remove('active'));
  tab.classList.add('active');
  $('#panel-' + tab.dataset.tab).classList.add('active');
  if (tab.dataset.tab === 'sources') await loadSources();
  if (tab.dataset.tab === 'report') await loadReport();
  if (tab.dataset.tab === 'audit') await loadAudit();
}));

/* 模板下拉 */
async function loadTemplates() {
  const d = await api('/api/templates');
  $('#tpl').innerHTML = '';
  (d.templates || []).forEach(t => {
    const o = document.createElement('option'); o.value = t.name; o.textContent = t.name;
    $('#tpl').appendChild(o);
  });
}

/* 采集 */
$('#btnRun').addEventListener('click', async () => {
  $('#btnRun').disabled = true; status('采集中');
  const kw = $('#kw').value.trim();
  const body = { days: +$('#days').value, use_pro: $('#pro').checked,
    offline: $('#offline').checked, template: {name: $('#tpl').value || '实习'} };
  if (kw) body.keywords = kw.split(/\s+/);
  try {
    const r = await api('/api/run', {method:'POST', body});
    render(r); status('完成 · ' + r.intel.length + ' 条');
  } catch (e) { $('#result').innerHTML = '<p class="empty">错误：' + esc(e) + '</p>'; status('出错'); }
  finally { $('#btnRun').disabled = false; }
});

function render(r) {
  let h = '';
  if (r.pro_stats) h += '<div class="pro-box">质量分层 ' + esc(JSON.stringify(r.pro_stats.quality_grades)) + '　告警 ' + esc(JSON.stringify(r.pro_stats.alerts)) + '　抽取 ' + esc(r.extractor) + '</div>';
  else h += '<div class="pro-box">抽取 ' + esc(r.extractor) + '　访问 ' + r.stats.visits + ' 站</div>';
  if (!r.intel.length) h += '<p class="empty">无符合条件的情报。放宽时间窗或加关键词。</p>';
  r.intel.forEach((x, i) => {
    const f = Object.entries(x.fields || {}).map(([k,v]) => '<div class="f"><b>' + esc(k) + '</b> ' + esc(v) + '</div>').join('');
    const hl = (x.highlights || []).map(s => '<div class="hl">' + esc(s) + '</div>').join('');
    h += '<div class="intel"><div class="it">' + (i+1) + '. ' + esc(x.title) + '<span class="score">' + (+x.score).toFixed(2) + '</span></div>'
      + '<div class="meta">' + esc(x.source) + '　' + esc(x.publish_time || '时间未知') + '　<a href="' + esc(x.url) + '" target="_blank">原文</a></div>'
      + f + hl + '<div class="reason">' + esc(x.reason) + '</div></div>';
  });
  $('#result').innerHTML = h;
}

/* 信源 */
$('#btnAdd').addEventListener('click', async () => {
  const url = $('#srcUrl').value.trim(); if (!url) return;
  status('探测');
  const info = await api('/api/sources', {method:'POST', body:{url, category:$('#srcCat').value}});
  $('#probeNote').textContent = info.orientation + (info.evidence ? '　' + info.evidence : '');
  $('#srcUrl').value = ''; status('已添加'); await loadSources();
});

async function loadSources() {
  const d = await api('/api/sources');
  $('#srcCount').textContent = (d.sources || []).length;
  $('#srcList').innerHTML = (d.sources || []).map(s =>
    '<div class="list-item"><div><div>' + esc(s.url) + '</div><div class="m">' + esc(s.category) + '　' + esc(s.orientation) + '</div></div><button data-u="' + esc(s.url) + '">移除</button></div>'
  ).join('') || '<p class="empty">无信源</p>';
  $$('#srcList button').forEach(b => b.addEventListener('click', async () => {
    await api('/api/sources?url=' + encodeURIComponent(b.dataset.u), {method:'DELETE'});
    await loadSources();
  }));
}

async function loadReport() { const r = await api('/api/report'); $('#reportView').textContent = r.report || '暂无'; }
async function loadAudit() {
  const r = await api('/api/audit');
  $('#auditView').innerHTML = (r.audit || []).slice().reverse().map(a =>
    '<div class="audit-row"><span class="e">[' + esc(a.event) + ']</span> ' + esc(a.ts) + ' ' + esc(JSON.stringify(a.detail || {})) + '</div>'
  ).join('') || '<p class="empty">无记录</p>';
}

/* 初始化 */
(async function init() {
  await loadTemplates();
  try { const l = await api('/api/latest'); if (l && l.intel && l.intel.length) render(l); } catch (e) {}
  await api('/api/health').then(r => status(r.ok ? '就绪' : '异常')).catch(() => status('未连接'));
})();

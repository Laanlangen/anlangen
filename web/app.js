/* anlangen Web 工作台前端：原生 JS，零依赖。 */

const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));

function setStatus(text, busy) {
  const el = $('#status');
  el.textContent = text;
  el.classList.toggle('busy', !!busy);
}

async function api(path, opts = {}) {
  const res = await fetch(path, {
    method: opts.method || 'GET',
    headers: { 'Content-Type': 'application/json' },
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return res.json();
}

// ---- 标签切换 ----
$$('.tab').forEach(tab => {
  tab.addEventListener('click', async () => {
    $$('.tab').forEach(t => t.classList.remove('active'));
    $$('.panel').forEach(p => p.classList.remove('active'));
    tab.classList.add('active');
    $('#panel-' + tab.dataset.tab).classList.add('active');
    if (tab.dataset.tab === 'sources') await loadSources();
    if (tab.dataset.tab === 'report') await loadReport();
    if (tab.dataset.tab === 'audit') await loadAudit();
    if (tab.dataset.tab === 'template') await loadTemplates();
  });
});

// ---- 运行采集 ----
async function loadTemplates() {
  const sel = $('#run-template');
  const data = await api('/api/templates');
  sel.innerHTML = '';
  (data.templates || []).forEach(t => {
    const o = document.createElement('option');
    o.value = t.name;
    o.textContent = t.name;
    sel.appendChild(o);
  });
}

$('#btn-run').addEventListener('click', async () => {
  const btn = $('#btn-run');
  btn.disabled = true;
  setStatus('采集中…', true);
  const kwStr = $('#run-keywords').value.trim();
  const body = {
    days: Number($('#run-days').value),
    use_pro: $('#run-pro').checked,
    offline: $('#run-offline').checked,
    template: { name: $('#run-template').value || '实习', fields: [], keywords: [] },
  };
  if (kwStr) body.keywords = kwStr.split(/\s+/);
  try {
    const r = await api('/api/run', { method: 'POST', body });
    renderResult(r);
    setStatus(`完成 · ${r.intel.length} 条情报`, false);
  } catch (e) {
    $('#result-area').innerHTML = `<div class="card"><p style="color:var(--red)">错误：${e}</p></div>`;
    setStatus('出错', false);
  } finally {
    btn.disabled = false;
  }
});

function renderResult(r) {
  let html = '';
  if (r.pro_stats) {
    html += `<div class="pro-box">专业层 · 质量分层：${JSON.stringify(r.pro_stats.quality_grades)} ｜ 告警：${JSON.stringify(r.pro_stats.alerts)} ｜ 抽取器：${r.extractor}</div>`;
  } else {
    html += `<div class="pro-box" style="background:#1a2133;border-color:var(--line);color:var(--muted)">朴实版 · 抽取器：${r.extractor} ｜ 访问 ${r.stats.visits} 站</div>`;
  }
  if (!r.intel.length) {
    html += '<div class="card"><p>暂无符合条件的情报。可放宽时间窗、加关键词或添加更多信源。</p></div>';
  }
  r.intel.forEach((x, i) => {
    const fields = Object.entries(x.fields || {}).map(([k, v]) => `<span class="field"><b>${esc(k)}</b> ${esc(v)}</span>`).join('');
    const hls = (x.highlights || []).map(h => `<div class="hl">${esc(h)}</div>`).join('');
    html += `<div class="intel">
      <div class="it-title">${i + 1}. ${esc(x.title)} <span class="score">${Number(x.score).toFixed(2)}</span></div>
      <div class="it-meta">来源 ${esc(x.source)} ｜ 时间 ${esc(x.publish_time || '未知')}（${esc(x.time_source || '兜底')}） ｜ <a href="${esc(x.url)}" target="_blank" style="color:var(--accent)">原文</a></div>
      <div class="fields">${fields}</div>${hls}
      <div class="reason">判定依据：${esc(x.reason)}</div>
    </div>`;
  });
  $('#result-area').innerHTML = html;
}

function esc(s) { return String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c])); }

// ---- 信源管理 ----
$('#btn-add-src').addEventListener('click', async () => {
  const url = $('#src-url').value.trim();
  if (!url) return;
  setStatus('探测朝向…', true);
  const info = await api('/api/sources', {
    method: 'POST', body: { url, category: $('#src-cat').value },
  });
  $('#probe-result').innerHTML = `朝向 <span class="badge">${esc(info.orientation)}</span> ｜ ${esc(info.evidence || '')} ${info.note ? `<span class="badge off">${esc(info.note)}</span>` : ''}`;
  $('#src-url').value = '';
  setStatus('已添加', false);
  await loadSources();
});

async function loadSources() {
  const data = await api('/api/sources');
  const list = $('#src-list');
  $('#src-count').textContent = (data.sources || []).length;
  if (!data.sources || !data.sources.length) {
    list.innerHTML = '<p class="hint">还没有信源。添加一面"镜子"开始。</p>';
    return;
  }
  list.innerHTML = data.sources.map(s => `
    <div class="item">
      <div>
        <div class="url">${esc(s.url)} <span class="badge ${s.orientation === 'render' || s.orientation === 'login' ? 'pro' : ''}">${esc(s.orientation)}</span></div>
        <div class="meta">${esc(s.category)} ｜ 探测间隔 ${s.check_interval}s ｜ 上次 ${esc(s.last_seen || '未抓取')}</div>
      </div>
      <button data-url="${esc(s.url)}">删除</button>
    </div>`).join('');
  $$('#src-list button').forEach(b => b.addEventListener('click', async () => {
    await api('/api/sources?url=' + encodeURIComponent(b.dataset.url), { method: 'DELETE' });
    await loadSources();
  }));
}

// ---- 画像与模板 ----
$('#btn-infer').addEventListener('click', async () => {
  const p = await api('/api/profile/infer', {
    method: 'POST', body: { text: $('#profile-text').value },
  });
  $('#profile-result').innerHTML = `<div class="pro-box" style="background:#1a2133;border-color:var(--line);color:var(--fg)">推演群体：<b>${esc(p.group_hint)}</b> ｜ 关键词：${esc((p.keywords || []).join(', '))}<br><span style="color:var(--muted)">仅初版建议，你随时可改——人为主，引擎为辅。</span></div>`;
});

$('#btn-save-tpl').addEventListener('click', async () => {
  const name = $('#tpl-name').value.trim();
  if (!name) return;
  const tpl = {
    name,
    fields: $('#tpl-fields').value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
    keywords: $('#tpl-keywords').value.split(/[,，]/).map(s => s.trim()).filter(Boolean),
    description: '用户自定义模板',
  };
  const res = await api('/api/templates', { method: 'POST', body: { template: tpl } });
  setStatus(res.saved ? `模板「${res.saved}」已保存` : '保存失败', false);
  $('#tpl-name').value = ''; $('#tpl-fields').value = ''; $('#tpl-keywords').value = '';
  await loadTemplates();
});

// ---- 日报与审计 ----
async function loadReport() {
  const r = await api('/api/report');
  $('#report-view').textContent = r.report || '暂无日报';
}
async function loadAudit() {
  const r = await api('/api/audit');
  const rows = (r.audit || []).slice().reverse().map(a => {
    const { ts, event, ...rest } = a;
    return `<div class="audit-row"><span class="ev">[${esc(event)}]</span> ${esc(ts)} ${esc(JSON.stringify(rest))}</div>`;
  }).join('');
  $('#audit-view').innerHTML = rows || '<p class="hint">暂无审计记录。</p>';
}

// ---- 初始化 ----
(async function init() {
  await loadTemplates();
  await api('/api/health').then(r => setStatus(r.ok ? '服务正常' : '异常', false)).catch(() => setStatus('连接失败', false));
  // 恢复最近一次采集结果到首屏（让打开页面即可看到真实情报，也是截图来源）
  try {
    const last = await api('/api/latest');
    if (last && last.intel && last.intel.length) renderResult(last);
  } catch (e) { /* 无缓存则保持空态 */ }
})();

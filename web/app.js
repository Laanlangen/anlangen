/* anlangen 前端：原生 JS，零依赖。文案精简。 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

async function api(path, opts = {}) {
  const headers = {'Content-Type':'application/json'};
  // BYOK：模型调用带上浏览器本地保存的 Key（服务端不存，只有你自己付费）
  const bk = myKey();
  if (bk && path === '/api/expand') {
    headers['X-LLM-Key'] = bk.key;
    headers['X-LLM-Provider'] = bk.provider || 'deepseek';
  }
  const r = await fetch(path, {
    method: opts.method || 'GET',
    headers,
    body: opts.body ? JSON.stringify(opts.body) : undefined,
  });
  return r.json();
}
/* 你的 Key 只存在这台设备的浏览器里，不上传、不落服务端 */
const LLM_LS = 'anlangen.llm';
function myKey() {
  try { const d = JSON.parse(localStorage.getItem(LLM_LS) || 'null');
        return d && d.key ? d : null; } catch (e) { return null; }
}
const status = (t) => { $('#status').textContent = t; };

/* 标签 */
async function showTab(name) {
  const tab = $$('.tab').find(t => t.dataset.tab === name) || $$('.tab')[0];
  $$('.tab').forEach(t => t.classList.remove('active'));
  $$('.panel').forEach(p => p.classList.remove('active'));
  tab.classList.add('active');
  $('#panel-' + tab.dataset.tab).classList.add('active');
  if (location.hash.slice(1) !== tab.dataset.tab) history.replaceState(null, '', '#' + tab.dataset.tab);
  if (tab.dataset.tab === 'sites') await loadSites();
  if (tab.dataset.tab === 'sources') await loadSources();
  if (tab.dataset.tab === 'mirror') await loadTopology();
  if (tab.dataset.tab === 'report') await loadReport();
  if (tab.dataset.tab === 'audit') await loadAudit();
}
$$('.tab').forEach(tab => tab.addEventListener('click', () => showTab(tab.dataset.tab)));
window.addEventListener('hashchange', () => showTab(location.hash.slice(1) || 'run'));

/* 模板下拉 */
async function loadTemplates() {
  const d = await api('/api/templates');
  $('#tpl').innerHTML = '';
  (d.templates || []).forEach(t => {
    const o = document.createElement('option'); o.value = t.name; o.textContent = t.name;
    $('#tpl').appendChild(o);
  });
}

/* 采集：演示（秒级）与真实（后台限速）两条路 */
function runBody() {
  const kw = $('#kw').value.trim();
  const body = { days: +$('#days').value, use_pro: $('#pro').checked,
    template: {name: $('#tpl').value || '实习'} };
  if (kw) body.keywords = kw.split(/\s+/);
  return body;
}
/* 反客为主：一句话需求 → 圈定信源内的检索词 */
$('#btnExpand').addEventListener('click', async () => {
  const intent = $('#intent').value.trim();
  if (!intent) { status('先写一句需求'); $('#intent').focus(); return; }
  const b = $('#btnExpand'); const old = b.textContent;
  b.disabled = true; b.textContent = '扩展中…';
  try {
    const r = await api('/api/expand', {method:'POST', body:{intent, template: $('#tpl').value}});
    const kws = r.keywords || [];
    $('#kw').value = kws.join(' ');
    status((r.source === 'llm' ? '模型扩展' : '规则降级') + ' · ' + kws.length + ' 词');
    $('#llmNote').textContent = r.source === 'llm'
      ? ('模型：' + (r.model || '已接入'))
      : '模型：未配置，已用规则词表';
  } catch (e) {
    $('#result').innerHTML = '<p class="empty">扩展失败：' + esc(e) + '</p>';
    status('扩展失败');
  } finally { b.disabled = false; b.textContent = old; }
});

async function loadLlmStatus() {
  const n = $('#llmNote'); if (!n) return;
  try {
    const s = await api('/api/llm/status');
    const bk = myKey();
    const sel = $('#llmProvider');
    if (sel && !sel.options.length && s.providers) {
      s.providers.forEach(p => {
        const o = document.createElement('option');
        o.value = p.id; o.textContent = p.label + ' · ' + p.model;
        sel.appendChild(o);
      });
      sel.value = (bk && bk.provider) || s.provider || 'deepseek';
    }
    if (bk) {
      n.textContent = '模型：用你自己的 Key（' + (bk.provider || 'deepseek') + '，浏览器本地，不计站主费用）';
    } else if (s.available) {
      n.textContent = '模型：站主已配 ' + s.provider + ' / ' + s.model;
    } else {
      n.textContent = '模型：未填 Key · 走规则词表（零消耗）';
    }
  } catch (e) { n.textContent = '模型：未知'; }
}

/* 模型接入：Key 存在你这台设备的浏览器里，服务端不保存，花的是你自己的额度 */
$('#btnLlmSave').addEventListener('click', async () => {
  const btn = $('#btnLlmSave'); const note = $('#llmSaveNote');
  const key = ($('#llmKey').value || '').trim();
  if (!key) { note.textContent = '先粘贴 Key'; return; }
  localStorage.setItem(LLM_LS, JSON.stringify({key, provider: $('#llmProvider').value}));
  $('#llmKey').value = '';
  btn.disabled = true; note.textContent = '已存在本机浏览器，正在测试…';
  try {
    const r = await api('/api/expand', {method:'POST',
      body:{intent:'我想找浙江的国土空间规划实习，最好有截止时间', template:'实习'}});
    if (r.source === 'llm') {
      note.textContent = '连接成功 · 返回 ' + (r.keywords || []).length + ' 个词（消耗的是你的额度）';
      $('#kw').value = (r.keywords || []).join(' ');
    } else {
      note.textContent = 'Key 已存本地，但调用失败：' + (r.note || '未知原因');
    }
    loadLlmStatus();
  } catch (e) { note.textContent = '测试失败：' + esc(e); }
  finally { btn.disabled = false; }
});
$('#btnLlmClear') && $('#btnLlmClear').addEventListener('click', () => {
  localStorage.removeItem(LLM_LS);
  $('#llmSaveNote').textContent = '已清除本机 Key，恢复规则词表（零消耗）';
  loadLlmStatus();
});

$('#btnDemo').addEventListener('click', async () => {
  const btn = $('#btnDemo'); btn.disabled = true; status('演示采集中');
  $('#progress').hidden = true;
  try {
    const r = await api('/api/run', {method:'POST', body:{...runBody(), offline:true}});
    render(r); status('演示完成 · ' + r.intel.length + ' 条');
  } catch (e) { $('#result').innerHTML = '<p class="empty">错误：' + esc(e) + '</p>'; status('出错'); }
  finally { btn.disabled = false; }
});
$('#btnRun').addEventListener('click', async () => {
  const btn = $('#btnRun'); btn.disabled = true; status('真实采集启动');
  $('#progress').hidden = false;
  $('#progFill').style.width = '0%'; $('#progText').textContent = '启动中…';
  try {
    const started = await api('/api/run/async', {method:'POST', body:runBody()});
    if (!started.started) { status(started.error || '启动失败'); btn.disabled = false; return; }
    pollProgress();
  } catch (e) { status('启动出错'); btn.disabled = false; }
});
async function pollProgress() {
  try {
    const s = await api('/api/run/status');
    if (s.total) {
      const pct = Math.round(s.done / s.total * 100);
      $('#progFill').style.width = pct + '%';
      $('#progText').textContent = '已访问 ' + s.done + '/' + s.total + ' 站' + (s.url ? ' · ' + s.url : '');
    }
    if (s.error) { status('采集出错：' + s.error); $('#btnRun').disabled = false; return; }
    if (s.running) { status('真实采集中 · ' + s.done + '/' + s.total); setTimeout(pollProgress, 1500); return; }
    if (s.finished) {
      const r = await api('/api/latest');
      render(r); status('真实采集完成 · ' + (r.intel || []).length + ' 条');
      $('#btnRun').disabled = false; $('#progText').textContent = '完成';
      return;
    }
    setTimeout(pollProgress, 1500);
  } catch (e) { status('进度查询出错'); $('#btnRun').disabled = false; }
}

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

/* 网站库 */
let SITE_LIB = [];
async function loadSites() {
  if (!SITE_LIB.length) {
    const d = await api('/api/sites');
    SITE_LIB = d.sites || [];
    const cats = d.categories || {};
    const sel = $('#siteCat');
    Object.keys(cats).sort().forEach(c => {
      const o = document.createElement('option'); o.value = c; o.textContent = c + ' (' + cats[c] + ')';
      sel.appendChild(o);
    });
  }
  renderSites();
}
function renderSites() {
  const q = ($('#siteSearch').value || '').trim().toLowerCase();
  const cat = $('#siteCat').value;
  const net = $('#siteNet') ? $('#siteNet').value : '';
  const list = SITE_LIB.filter(s =>
    (!cat || s.cat === cat) &&
    (!net || (net === 'ok' ? s.net_ok === true : s.net_ok === false)) &&
    (!q || (s.name + s.url + (s.desc||'') + (s.use||'')).toLowerCase().includes(q)));
  const okN = SITE_LIB.filter(s => s.net_ok === true).length;
  const pxN = SITE_LIB.filter(s => s.net_ok === false).length;
  $('#siteNote').textContent = '显示 ' + list.length + ' / 收录 ' + SITE_LIB.length
    + ' 个网站（直连可用 ' + okN + ' · 需代理 ' + pxN + '）';
  $('#siteList').innerHTML = list.map(s => {
    const ex = s.compliance === 'exclude';
    const dead = s.net_ok === false;              // 实测直连不可达（多为境外站）
    const link = !ex && !dead;
    const name = link
      ? '<a href="' + esc(s.url) + '" target="_blank" rel="noopener noreferrer">' + esc(s.name) + '</a>'
      : esc(s.name);
    const url = link
      ? '<a href="' + esc(s.url) + '" target="_blank" rel="noopener noreferrer">' + esc(s.url) + '</a>'
      : esc(s.url);
    return '<div class="site-item' + (dead ? ' site-dead' : '') + '"><div class="site-main"><b>' + name + '</b>'
      + '<span class="site-url">' + url + '</span>'
      + '<div class="site-desc">' + esc(s.desc || s.use || '') + '</div></div>'
      + '<div class="site-side"><span class="site-cat">' + esc(s.cat) + '</span>'
      + (ex ? '<span class="site-ex">合规排除</span>' : '')
      + (dead ? '<span class="site-dead-tag">直连不可达</span>' : '') + '</div></div>';
  }).join('') || '<p class="empty">无匹配网站</p>';
}
$('#siteSearch').addEventListener('input', renderSites);
$('#siteCat').addEventListener('change', renderSites);
if ($('#siteNet')) $('#siteNet').addEventListener('change', renderSites);
$('#btnImportAll').addEventListener('click', async () => {
  const btn = $('#btnImportAll'); btn.disabled = true; status('导入中');
  try {
    const d = await api('/api/sites/import', {method:'POST', body:{}});
    status('已导入 ' + d.added + ' 个');
    $('#siteNote').textContent = '已导入 ' + d.added + ' 个 · 信源共 ' + d.total_sources + ' 个'
      + (d.skipped_unreachable ? ' · 跳过直连不可达 ' + d.skipped_unreachable + ' 个' : '')
      + (d.skipped_excluded ? ' · 跳过盗版站 ' + d.skipped_excluded + ' 个' : '');
  } catch (e) { status('导入失败'); }
  finally { btn.disabled = false; }
});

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

/* ---------------- 镜像拓扑：观测者居中，信源环绕 ---------------- */
let TOPO = { sites: [], sources: [] };

const ORIENT_LABEL = { rss: 'rss', sitemap: 'map', render: 'rend', login: 'auth',
                       api: 'api', html: 'html', unknown: '?' };

function orientAbbr(o) {
  return ORIENT_LABEL[(o || 'unknown').toLowerCase()] || String(o || '?').slice(0, 4);
}

async function loadTopology() {
  try {
    const [sites, srcs] = await Promise.all([
      api('/api/sites').then(d => d.sites || []).catch(() => []),
      api('/api/sources').then(d => d.sources || []).catch(() => []),
    ]);
    TOPO = { sites, sources: srcs };
  } catch (e) { TOPO = { sites: [], sources: [] }; }
  renderTopology();
}

function renderTopology() {
  const svg = $('#topoSvg');
  if (!svg) return;
  const scope = $('#topoScope') ? $('#topoScope').value : 'sites';
  const spread = parseFloat(($('#topoSpread') && $('#topoSpread').value) || '1');

  const srcByUrl = {};
  TOPO.sources.forEach(s => { srcByUrl[s.url] = s; });

  // 组节点：全库时把库内站点作为底图，已圈定的额外标记
  let nodes = [];
  if (scope === 'sources') {
    nodes = TOPO.sources.map(s => ({
      url: s.url, name: (s.url || '').replace(/^https?:\/\//, '').replace(/\/$/, ''),
      cat: s.category || '自定义', on: true, src: s,
    }));
  } else {
    const inLib = new Set();
    TOPO.sites.forEach(s => {
      inLib.add(s.url);
      nodes.push({ url: s.url, name: s.name || s.url, cat: s.cat || '未分类',
                   on: !!srcByUrl[s.url], src: srcByUrl[s.url] || null,
                   excluded: s.compliance === 'exclude', desc: s.desc || s.use || '' });
    });
    // 已圈定但不在库里的（用户手动加的）
    TOPO.sources.forEach(s => {
      if (!inLib.has(s.url)) {
        nodes.push({ url: s.url, name: (s.url || '').replace(/^https?:\/\//, ''),
                     cat: s.category || '自定义', on: true, src: s });
      }
    });
  }

  const W = 760, CX = W / 2, CY = W / 2, R = 232 * spread;
  const cats = [];
  const byCat = {};
  nodes.forEach(n => {
    if (!byCat[n.cat]) { byCat[n.cat] = []; cats.push(n.cat); }
    byCat[n.cat].push(n);
  });
  // 扇区宽度按该类节点数占比分配，小的也有最小角度，避免标签重叠
  const total = nodes.length || 1;
  const MIN_ANG = 0.10;
  let angs = cats.map(c => Math.max(MIN_ANG, (byCat[c].length / total) * Math.PI * 2));
  const sumA = angs.reduce((a, b) => a + b, 0);
  angs = angs.map(a => a / sumA * Math.PI * 2);

  const p = [];
  const labels = [];
  p.push('<circle class="ring" cx="' + CX + '" cy="' + CY + '" r="' + (R - 22) + '"/>');
  p.push('<circle class="ring-faint" cx="' + CX + '" cy="' + CY + '" r="' + (R + 30) + '"/>');
  p.push('<circle class="ring-faint" cx="' + CX + '" cy="' + CY + '" r="' + (R * 0.62) + '"/>');
  const now = Date.now();
  let a0 = -Math.PI / 2;   // 从正上方开始

  cats.forEach((c, ci) => {
    const span = angs[ci];
    const list = byCat[c];
    const mid = a0 + span / 2;
    // 扇区分隔辐条
    p.push('<line class="spoke" x1="' + CX + '" y1="' + CY + '" x2="' +
      (CX + Math.cos(a0) * (R + 30)).toFixed(1) + '" y2="' +
      (CY + Math.sin(a0) * (R + 30)).toFixed(1) + '"/>');
    // 分类标签：按方向决定锚点，再夹到画布安全区，避免长标签被切掉
    const anchor = Math.cos(mid) >= 0 ? 'start' : 'end';
    let lx = CX + Math.cos(mid) * (R + 44);
    lx = Math.max(112, Math.min(W - 112, lx));
    const ly = Math.min(W - 16, Math.max(18, CY + Math.sin(mid) * (R + 44)));
    labels.push({ text: c, n: list.length, x: lx, y: ly, anchor });

    list.forEach((n, i) => {
      const t = (i + 0.5) / list.length;
      const ang = a0 + span * t;
      // 轻微错开：235 个点也能分辨，又不至于散成两圈
      const rr = R + (i % 2 === 0 ? -11 : 11);
      const x = CX + Math.cos(ang) * rr;
      const y = CY + Math.sin(ang) * rr;
      const s = n.src;
      let fresh = false;
      if (s && s.last_seen) {
        const ts = Date.parse(s.last_seen);
        if (!isNaN(ts) && now - ts < 864e5) fresh = true;
      }
      let cls = 'node ';
      let r = 3.2;
      if (n.on) {
        // 已圈定但还没抓过 = 空心青环；抓过 = 实心青；24h 内有新内容 = 红
        cls += fresh ? 'n-fresh' : (s && s.last_seen ? 'n-on' : 'n-on-empty');
        r = 4.4;
      } else {
        cls += 'n-off';
        r = n.excluded ? 2.4 : 3.0;
      }
      p.push('<circle class="' + cls + '" data-u="' + esc(n.url) + '" data-n="' + esc(n.name) +
        '" data-c="' + esc(n.cat) + '" data-o="' + esc(s ? (s.orientation || '') : '') +
        '" data-ls="' + esc(s && s.last_seen ? s.last_seen : '') + '" cx="' + x.toFixed(1) +
        '" cy="' + y.toFixed(1) + '" r="' + r + '"/>');
      if (n.on && scope === 'sources') {
        p.push('<text class="orient" x="' + (x + 6).toFixed(1) + '" y="' + (y + 3).toFixed(1) +
          '">' + esc(orientAbbr(s && s.orientation)) + '</text>');
      }
    });
    a0 += span;
  });

  // 分类标签去碰撞：同侧按 y 排序后强制最小行距，避免小分类的文字叠在一起
  ['start', 'end'].forEach(anc => {
    const g = labels.filter(l => l.anchor === anc).sort((a, b) => a.y - b.y);
    const MIN = 15;
    for (let i = 1; i < g.length; i++) {
      if (g[i].y - g[i - 1].y < MIN) g[i].y = g[i - 1].y + MIN;
    }
    if (g.length) {
      const over = g[g.length - 1].y - (W - 16);
      if (over > 0) g.forEach(l => { l.y -= over; });
      // 上溢回推
      if (g[0].y < 16) {
        const push = 16 - g[0].y;
        g.forEach(l => { l.y += push; });
      }
    }
  });
  labels.forEach(l => {
    p.push('<text class="cat-label" x="' + l.x.toFixed(1) + '" y="' + l.y.toFixed(1) +
      '" text-anchor="' + l.anchor + '" dominant-baseline="middle">' + esc(l.text) +
      ' <tspan opacity=".55">' + l.n + '</tspan></text>');
  });

  // 中心：观测者
  p.push('<circle class="ring-faint" cx="' + CX + '" cy="' + CY + '" r="' + (R * 0.3) + '"/>');
  p.push('<circle class="me-core" cx="' + CX + '" cy="' + CY + '" r="46"/>');
  p.push('<text class="me-text" x="' + CX + '" y="' + (CY - 4) + '" text-anchor="middle">你</text>');
  p.push('<text class="me-sub" x="' + CX + '" y="' + (CY + 15) + '" text-anchor="middle">观测者 · 信源由你圈定</text>');

  svg.innerHTML = p.join('');
  const onN = nodes.filter(n => n.on).length;
  const note = $('#topoNote');
  if (note) {
    note.textContent = '当前星图：' + nodes.length + ' 个网站，已圈定 ' + onN +
      ' 个，' + cats.length + ' 个分类';
  }
  bindTopoTip();
}

function bindTopoTip() {
  const tip = $('#topoTip');
  if (!tip) return;
  $$('#topoSvg .node').forEach(el => {
    el.addEventListener('mouseenter', () => {
      const o = el.dataset.o;
      const ls = el.dataset.ls;
      const part = [];
      part.push('<b>' + esc(el.dataset.n) + '</b>');
      part.push('分类：' + esc(el.dataset.c));
      if (o) part.push('朝向：' + esc(orientAbbr(o)) + '（' + esc(o) + '）');
      if (ls) part.push('上次抓取：' + esc(ls.replace('T', ' ').slice(0, 16)));
      else part.push('尚未抓取');
      tip.innerHTML = part.join('<br>');
      tip.hidden = false;
    });
    el.addEventListener('mousemove', (ev) => {
      const box = tip.parentElement.getBoundingClientRect();
      let x = ev.clientX - box.left + 14;
      let y = ev.clientY - box.top + 14;
      if (x + tip.offsetWidth > box.width - 8) x = box.width - tip.offsetWidth - 8;
      if (y + tip.offsetHeight > box.height - 8) y = y - tip.offsetHeight - 28;
      tip.style.left = Math.max(4, x) + 'px';
      tip.style.top = Math.max(4, y) + 'px';
    });
    el.addEventListener('mouseleave', () => { tip.hidden = true; });
    el.addEventListener('click', () => {
      if (el.dataset.u) window.open(el.dataset.u, '_blank', 'noopener,noreferrer');
    });
  });
}

if ($('#topoScope')) $('#topoScope').addEventListener('change', renderTopology);
if ($('#topoSpread')) $('#topoSpread').addEventListener('change', renderTopology);

/* 初始化 */
(async function init() {
  await showTab(location.hash.slice(1) || 'run');
  await loadTemplates();
  await loadLlmStatus();
  try { const l = await api('/api/latest'); if (l && l.intel && l.intel.length) render(l); } catch (e) {}
  await api('/api/health').then(r => status(r.ok ? '就绪' : '异常')).catch(() => status('未连接'));
})();

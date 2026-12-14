/* anlangen 前端：原生 JS，零依赖。文案精简。 */
const $ = (s) => document.querySelector(s);
const $$ = (s) => Array.from(document.querySelectorAll(s));
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));

/* 匿名身份：设备号由服务端签发（签名令牌），指纹用于认出同一个人的不同设备 */
let VID = localStorage.getItem('anlangen.vid') || '';
function visitorId() { return VID || 'anon'; }
function fingerprint() {
  let canvas = '';
  try {
    const c = document.createElement('canvas');
    c.width = 200; c.height = 40;
    const g = c.getContext('2d');
    g.textBaseline = 'top'; g.font = '14px Arial';
    g.fillStyle = '#2E7D6B'; g.fillRect(0, 0, 60, 20);
    g.fillStyle = '#F7F5EF'; g.fillText('anlangen 情报 abc', 2, 2);
    canvas = c.toDataURL().slice(-72);
  } catch (e) {}
  const n = navigator;
  return {
    canvas, tz: (Intl.DateTimeFormat().resolvedOptions().timeZone || ''),
    screen: screen.width + 'x' + screen.height, dpr: String(window.devicePixelRatio || 1),
    platform: (n.userAgentData && n.userAgentData.platform) || n.platform || '',
    lang: n.language || '', cores: String(n.hardwareConcurrency || ''),
    mem: String(n.deviceMemory || ''),
    fonts: String(document.fonts && document.fonts.check('14px "PingFang SC"')),
  };
}
async function ensureIdentity() {
  if (VID && VID.indexOf('v1.') === 0) return;
  try {
    const r = await fetch('/api/identity', {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({vid: VID || '', fp: fingerprint()}),
    });
    const d = await r.json();
    if (d && d.vid) { VID = d.vid; localStorage.setItem('anlangen.vid', VID); }
  } catch (e) { /* 离线也能用，只是这次不计入统计 */ }
}
async function api(path, opts = {}) {
  const headers = {'Content-Type':'application/json', 'X-Anlangen-Visitor': visitorId()};
  // BYOK：模型调用带上浏览器本地保存的 Key（服务端不存，只有你自己付费）
  const bk = myKey();
  if (bk && (path === '/api/expand' || path === '/api/vision/parse')) {
    headers['X-LLM-Key'] = bk.key;
    headers['X-LLM-Provider'] = bk.provider || 'deepseek';
    if (bk.model) headers['X-LLM-Model'] = bk.model;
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
  if (tab.dataset.tab === 'crowd') await loadCrowd();
  if (tab.dataset.tab === 'plan') await loadPlan();
  if (tab.dataset.tab === 'audit') await loadAudit();
  if (tab.dataset.tab === 'group') await loadGroup();
}
$$('.tab').forEach(tab => tab.addEventListener('click', () => showTab(tab.dataset.tab)));
window.addEventListener('hashchange', () => showTab(location.hash.slice(1) || 'run'));

/* 补全来源：模型 / 分类词典 / 拆词兜底。说清来源，别让人对着空词表猜 */
function srcLabel(r) {
  if (r.source === 'llm') {
    // 分类树只提供坐标：说清「在哪个赛道里扩的词」，别让人以为词是树里抄的
    return '模型：' + (r.model || '已接入') + (r.branch ? ' · 赛道「' + r.branch + '」' : '');
  }
  if (r.source === 'none') {
    return '未接大模型：没有生成关键词（借喻是必须项，点下面填 Key）';
  }
  if (r.source === 'dict') {
    return '模型崩溃兜底：分类「' + (r.category || '') + '」词条，不是借喻';
  }
  return '模型崩溃兜底：词面拆分，不是借喻';
}
function srcShort(r) {
  if (r.source === 'llm') return '模型借喻';
  if (r.source === 'none') return '未接模型';
  if (r.source === 'dict') return '崩溃兜底·分类词条';
  return '崩溃兜底·拆词';
}

/* ---------------- 分类树：板块 › 类别 › 细分 ----------------
   两三百条分类不给下拉：逐层点进去，或直接搜。只认叶子（有词表 + 字段模板的那层），
   上层只用来收窄范围，点它不会替你选一个「空模板」。 */
let CAT_TREE = [], CAT_STAGE = [], CAT_SEL = null, CAT_META = {};

function catWalk(nodes, fn) {
  (nodes || []).forEach(n => { fn(n); catWalk(n.children, fn); });
}
function catFind(id, nodes) {
  let hit = null;
  catWalk(nodes || CAT_TREE, n => { if (!hit && n.id === id) hit = n; });
  return hit;
}
function catFirstLeaf(nodes) {
  let hit = null;
  catWalk(nodes, n => {
    if (!hit && !(n.children || []).length && (n.keywords || []).length) hit = n;
  });
  return hit;
}

async function loadTemplates() {
  try {
    const d = await api('/api/categories');
    CAT_TREE = d.tree || [];
    CAT_META = d;
  } catch (e) {
    CAT_TREE = [];      // 目录拉不到不影响手打关键词，只是没树可点
  }
  const saved = localStorage.getItem('anlangen.cat') || '';
  const pick = (saved && catFind(saved)) || catFirstLeaf(CAT_TREE);
  if (pick) selectCat(pick, false);
  else { $('#catName').textContent = '未分类'; $('#catPath').textContent = '点右边选一个'; }
  $('#catNote').textContent = CAT_META.nodes
    ? ('共 ' + CAT_META.nodes + ' 个节点 · ' + CAT_META.leaves + ' 个可选择分类' +
       (CAT_META.terms ? ' · ' + CAT_META.terms + ' 条词条' : ''))
    : '分类目录没载入，仍可手打关键词';
}

function selectCat(n, fill) {
  if (!n) return;
  CAT_SEL = n;
  CAT_STAGE = n.path.map((_, i) => n.path.slice(0, i + 1).join('/'));
  localStorage.setItem('anlangen.cat', n.id);
  $('#tpl').value = n.name;
  $('#catName').textContent = n.name;
  $('#catPath').textContent = n.path.join(' › ');
  if (fill) {
    KWS = [];
    addKws(n.keywords || [], false);
    status('分类「' + n.path.join(' › ') + '」· ' + KWS.length + ' 个词，可逐个删');
  }
}

function catLevels() {
  const levels = [CAT_TREE];
  CAT_STAGE.forEach(id => {
    const n = catFind(id);
    if (n && (n.children || []).length) levels.push(n.children);
  });
  return levels;
}

function renderCat() {
  // 窄屏一屏放不下三列：只出当前这一层，用面包屑回退（比三列各 40px 强）
  let levels = catLevels();
  if (window.innerWidth <= 640) levels = levels.slice(-1);
  const onPath = new Set(CAT_STAGE);
  $('#catCols').innerHTML = levels.map((items, li) =>
    '<div class="cat-col">' + (items.length ? items.map(n => {
      const leaf = !(n.children || []).length;
      return '<div class="cat-it' + (onPath.has(n.id) ? ' sel' : '') +
        '" data-id="' + esc(n.id) + '" title="' +
        esc((n.keywords || []).slice(0, 8).join('、') ||
            ((n.n - 1) + ' 个子类，点进去再选')) + '">' +
        (leaf ? '<span class="dot">·</span>' : '') + esc(n.name) +
        '<span class="m' + (leaf ? ' lf' : '') + '">' +
        (leaf ? ((n.keywords || []).length || 0) + ' 词' : (n.n - 1) + ' 项') + '</span></div>';
    }).join('') : '<p class="cat-empty">这一层没有子类</p>') + '</div>').join('');

  const names = CAT_STAGE.map(id => (catFind(id) || {}).name || '');
  $('#catCrumb').innerHTML = '<a data-root="1"' +
    (CAT_STAGE.length ? '' : ' class="on"') + '>全部板块</a>' +
    names.map((nm, i) => '<i>›</i><a data-cat="' + esc(CAT_STAGE[i]) + '">' + esc(nm) + '</a>').join('');
}

function renderCatHits(q) {
  const hits = [];
  catWalk(CAT_TREE, n => {
    if (hits.length >= 60) return;
    const hay = n.name + ' ' + n.path.join('/') + ' ' + (n.aliases || []).join(' ');
    if (hay.toLowerCase().includes(q.toLowerCase())) hits.push(n);
  });
  $('#catCols').innerHTML = '<div class="cat-col" style="flex:1 1 auto">' +
    (hits.length ? hits.map(n =>
      '<button type="button" class="cat-hit" data-id="' + esc(n.id) + '">' + esc(n.name) +
      '<span class="p">' + esc(n.path.join(' › ')) +
      ((n.children || []).length ? ' · ' + (n.n - 1) + ' 个子类' : ' · ' +
        (n.keywords || []).length + ' 词') + '</span></button>').join('')
      : '<p class="cat-empty">没有匹配的分类；可直接手打关键词，或把分类名发我加进表</p>') +
    '</div>';
  $('#catCrumb').innerHTML = '<a data-root="1">全部板块</a><i>›</i><b>搜「' + esc(q) + '」</b>';
}

function openCat(open) {
  $('#catPop').hidden = !open;
  $('#catBtn').classList.toggle('on', open);
  $('#catBtn').setAttribute('aria-expanded', open ? 'true' : 'false');
  if (open) {
    $('#catSearch').value = '';
    renderCat();
    // 采集窗在首屏偏下：下方放不下就往上翻，别让人为了选分类先滚一屏
    const r = $('#catField').getBoundingClientRect();
    // 面板不吃到屏幕外：窄屏/靠右的字段按剩余宽度收，放不下就往上翻
    const pop = $('#catPop');
    pop.style.width = Math.max(320, Math.min(660, window.innerWidth - r.left - 24)) + 'px';
    pop.classList.toggle('up', r.bottom + 390 > window.innerHeight && r.top > 200);
    setTimeout(() => $('#catSearch').focus(), 30);
  }
}

/* 点树：有子类就钻进去，是叶子就选中并收起 */
document.addEventListener('click', (e) => {
  const it = e.target.closest && e.target.closest('.cat-it, .cat-hit');
  if (it) {
    const n = catFind(it.dataset.id);
    if (!n) return;
    if ((n.children || []).length) {
      CAT_STAGE = n.path.map((_, i) => n.path.slice(0, i + 1).join('/'));
      $('#catSearch').value = '';
      renderCat();
    } else {
      selectCat(n, true);
      openCat(false);
    }
    return;
  }
  const cr = e.target.closest && e.target.closest('#catCrumb a');
  if (cr) {
    if (cr.dataset.root) CAT_STAGE = [];
    else {
      const n = catFind(cr.dataset.cat);
      CAT_STAGE = n ? n.path.map((_, i) => n.path.slice(0, i + 1).join('/')) : [];
    }
    $('#catSearch').value = '';
    renderCat();
    return;
  }
  if (e.target.closest && e.target.closest('#catBtn')) { openCat($('#catPop').hidden); return; }
  if (e.target.closest && (e.target.closest('#catClose') || e.target.closest('#catRoot'))) {
    if (e.target.closest('#catRoot')) { CAT_STAGE = []; renderCat(); $('#catSearch').value = ''; }
    else openCat(false);
    return;
  }
  if (!e.target.closest || !e.target.closest('#catPop, #catBtn')) openCat(false);
});

$('#catSearch').addEventListener('input', (e) => {
  const q = (e.target.value || '').trim();
  if (!q) renderCat(); else renderCatHits(q);
});
$('#catSearch').addEventListener('keydown', (e) => {
  if (e.key === 'Escape') { openCat(false); $('#catBtn').focus(); }
  if (e.key === 'Enter') {
    const first = document.querySelector('#catCols .cat-hit, #catCols .cat-it');
    if (first) first.click();
  }
});


/* 采集：演示（秒级）与真实（后台限速）两条路 */
function runBody() {
  const pending = ($('#kw').value || '').trim();
  if (pending) { addKws(pending.split(/[\s,，、]+/), false); $('#kw').value = ''; }
  const cat = CAT_SEL || {};
  const body = { days: +$('#days').value, use_pro: $('#pro').checked,
    template: {name: $('#tpl').value || '实习', fields: cat.fields || [],
               keywords: cat.keywords || [], description: cat.description || ''} };
  if (KWS.length) body.keywords = KWS.map(x => x.w);
  return body;
}
/* 反客为主：一句话需求 → 圈定信源内的检索词。
   借喻是核心能力，不是增强项：模型出不来词时，不能安安静静给一堆词面拆分词，
   得把「填 Key」这一步直接摆到眼前，填完自动重跑这句。 */
let LAST_INTENT = '', LLM_PROMPTED = false;

function promptForLlm(r) {
  const box = $('#llmBox');
  const note = $('#llmSaveNote');
  if (note) {
    note.textContent = '这批是词面兜底，不是借喻。' +
      (r.hint || '填一个 Key（只存本机浏览器），填完自动重跑这句需求');
  }
  if (!myKey() && !LLM_PROMPTED) {
    LLM_PROMPTED = true;
    if (box) box.open = true;
    const inp = $('#llmKey');
    if (inp) { try { inp.focus(); } catch (e) {} }
  }
}

async function expandWith(intent, quiet) {
  const r = await api('/api/expand', {method:'POST',
    body:{intent, template: $('#tpl').value, template_id: (CAT_SEL && CAT_SEL.id) || ''}});
  LAST_INTENT = intent;
  const kws = r.keywords || [];
  if (r.source === 'none' || (!kws.length && r.need_llm)) {
    // 没有模型就不给词：不清空你已经打的，也不拿分类词条冒充借喻
    status('未接模型 · 没有生成词');
    $('#llmNote').textContent = srcLabel(r);
    promptForLlm(r);
    return r;
  }
  if (quiet) {
    const n = addKws(kws, r.source === 'llm');
    if (n) status(srcShort(r) + ' +' + n + ' 词');
  } else {
    KWS = [];
    addKws(kws, r.source === 'llm');
    status(srcShort(r) + ' · ' + kws.length + ' 词');
  }
  $('#llmNote').textContent = srcLabel(r);
  if (r.need_llm) promptForLlm(r);
  return r;
}

$('#btnExpand').addEventListener('click', async () => {
  const intent = $('#intent').value.trim();
  if (!intent) { status('先写一句需求'); $('#intent').focus(); return; }
  const b = $('#btnExpand'); const old = b.textContent;
  b.disabled = true; b.textContent = '扩展中…';
  try {
    await expandWith(intent, false);
  } catch (e) {
    $('#result').innerHTML = '<p class="empty">扩展失败：' + esc(e) + '</p>';
    status('扩展失败');
  } finally { b.disabled = false; b.textContent = old; }
});

/* 关键词词块：一个词一块，点 × 只删那一个；停止输入 900ms 让模型继续补
   为什么要改成块：模型一次会给 20 来个词，混在一行文字里没法单个取舍 */
let KWS = [];
let BORROW_T = null, BORROW_BUSY = false;

function renderKws() {
  const box = $('#kwChips');
  if (!box) return;
  box.innerHTML = KWS.map((k, i) =>
    '<span class="kw-chip' + (k.llm ? ' llm' : '') + '">' + esc(k.w) +
    '<button title="只删这一个" data-del="' + i + '">×</button></span>').join('');
  $$('#kwChips [data-del]').forEach(b => b.addEventListener('click', (e) => {
    e.preventDefault(); e.stopPropagation();
    KWS.splice(+b.dataset.del, 1);
    renderKws();
  }));
  const c = $('#kwCount');
  if (c) c.textContent = KWS.length ? KWS.length + ' 个词' : '';
}

function addKws(list, isLlm) {
  const have = new Set(KWS.map(x => x.w.toLowerCase()));
  let n = 0;
  (list || []).forEach(raw => {
    const w = String(raw || '').trim().replace(/^[，,、\s]+|[，,、\s]+$/g, '');
    if (!w || w.length > 24) return;
    if (/^[\d\s.]+$/.test(w)) return;
    const k = w.toLowerCase();
    if (have.has(k)) return;
    have.add(k); KWS.push({w, llm: !!isLlm}); n++;
  });
  if (KWS.length > 80) KWS = KWS.slice(0, 80);
  renderKws();
  return n;
}

async function borrowKeywords(text) {
  if (BORROW_BUSY) return;
  BORROW_BUSY = true;
  try { await expandWith(text, true); }
  catch (e) { /* 静默：补全失败不影响手打 */ }
  finally { BORROW_BUSY = false; }
}

if ($('#kw')) {
  $('#kw').addEventListener('keydown', (e) => {
    if (e.key === 'Enter' || e.key === ',' || e.key === '，') {
      e.preventDefault();
      const v = $('#kw').value;
      if (v.trim()) { addKws(v.split(/[\s,，、]+/), false); $('#kw').value = ''; }
    }
    if (e.key === 'Backspace' && !$('#kw').value && KWS.length) {
      KWS.pop(); renderKws();
    }
  });
  $('#kw').addEventListener('paste', (e) => {
    // 粘贴一整句时，按分隔符拆成块，不再塞成一串
    const t = (e.clipboardData || window.clipboardData).getData('text') || '';
    if (!/[\n,，、]/.test(t)) return;
    e.preventDefault();
    addKws(t.split(/[\n,，、]+/), false);
  });
  $('#kw').addEventListener('input', () => {
    clearTimeout(BORROW_T);
    const v = ($('#kw').value || '').trim();
    const intent = ($('#intent').value || '').trim();
    if (v.length < 2 && intent.length < 4) return;
    BORROW_T = setTimeout(() => borrowKeywords(v || intent), 900);
  });
  $('#kw').addEventListener('blur', () => {
    const v = ($('#kw').value || '').trim();
    if (v) { addKws(v.split(/[\s,，、]+/), false); $('#kw').value = ''; }
  });
}
if ($('#kwClear')) $('#kwClear').addEventListener('click', () => { KWS = []; renderKws(); });

async function loadLlmStatus() {
  const n = $('#llmNote'); if (!n) return;
  try {
    const s = await api('/api/llm/status');
    const bk = myKey();
    const sel = $('#llmProvider');
    if (sel && !sel.options.length && s.providers) {
      const canSee = {dashscope:1, zhipu:1, moonshot:1, ollama:1};
      s.providers.forEach(p => {
        const o = document.createElement('option');
        o.value = p.id;
        o.textContent = p.label + ' · ' + p.model + (canSee[p.id] ? ' · 可识图' : '');
        sel.appendChild(o);
      });
      sel.value = (bk && bk.provider) || s.provider || 'deepseek';
    }
    if (bk) {
      n.textContent = '模型：用你自己的 Key（' + (bk.provider || 'deepseek') + '，浏览器本地，不计站主费用）';
    } else if (s.available) {
      n.textContent = '模型：站主已配 ' + s.provider + ' / ' + s.model;
    } else {
      // 不能说“零消耗”就完事：没模型的时候扩词只是词面拆分，得让人知道差在哪
      n.textContent = '模型：未接 · 扩词只是词面拆分（借喻未启用，点下面填 Key）';
    }
  } catch (e) { n.textContent = '模型：未知'; }
}

/* 模型接入：Key 存在你这台设备的浏览器里，服务端不保存，花的是你自己的额度。
   「保存并实测」不是存个字符串就算完——真发一次最小请求，返回模型名、耗时和样例词。
   借喻是必须品，所以这条自检要能证明「它能想出词」，而不是「环境变量非空」。 */
$('#btnLlmSave').addEventListener('click', async () => {
  const btn = $('#btnLlmSave'); const note = $('#llmSaveNote');
  const key = ($('#llmKey').value || '').trim();
  if (!key) { note.textContent = '先粘贴 Key'; $('#llmKey').focus(); return; }
  localStorage.setItem(LLM_LS, JSON.stringify({key, provider: $('#llmProvider').value}));
  $('#llmKey').value = '';
  btn.disabled = true; note.textContent = '已存在本机浏览器，正在实测模型…';
  try {
    const r = await api('/api/llm/selftest', {method:'POST', body:{}});
    if (r.ok) {
      note.textContent = '接通了 · ' + r.model + ' · ' + r.latency_ms + 'ms · 样例词：' +
        (r.sample || []).join('、');
      loadLlmStatus();
      if (LAST_INTENT) {                 // 刚才那句只拿到词面兜底，现在补回真正的借喻
        note.textContent += ' · 正在重跑刚才的需求…';
        await expandWith(LAST_INTENT, false);
        note.textContent += ' 完成';
      }
    } else {
      note.textContent = 'Key 已存本地，但没接通：' + (r.error || '未知原因');
      loadLlmStatus();
    }
  } catch (e) { note.textContent = '实测失败：' + esc(e); }
  finally { btn.disabled = false; }
});
$('#btnLlmClear') && $('#btnLlmClear').addEventListener('click', () => {
  localStorage.removeItem(LLM_LS);
  LLM_PROMPTED = false;
  $('#llmSaveNote').textContent = '已清除本机 Key：扩词退回词面拆分，借喻停用';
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
  const btn = $('#btnRun');
  const body = runBody();
  body.label = ($('#jobLabel').value || '').trim() || ('任务 ' + (($('#tpl').value || '采集')));
  btn.disabled = true;
  // 只写了需求、没填关键词：先让模型把词补出来，再正式采集
  const intent = ($('#intent').value || '').trim();
  if (!body.keywords && intent) {
    status('按需求扩展关键词…');
    await borrowKeywords(intent);
    const got = ($('#kw').value || '').split(/\s+/).filter(Boolean);
    if (got.length) { body.keywords = got; status('已扩展 ' + got.length + ' 个词，开始采集'); }
  }
  status('启动中');
  try {
    const started = await api('/api/run/async', {method:'POST', body});
    if (!started.started) {
      status(started.error || '启动失败');
      if (started.need_sources) { await loadSources(); showTab('sites'); }
      return;
    }
    status('已启动「' + started.label + '」');
    localStorage.setItem('anlangen.ran', '1'); LAST_RUN = true; syncGuide();
    await pollTasks();
  } catch (e) { status('启动出错'); }
  finally { btn.disabled = false; }
});

/* 任务列表：多个领域并行，各自一条进度 */
let TASK_TIMER = null, TOPO_TICK = 0;
async function pollTasks() {
  clearTimeout(TASK_TIMER);
  let s;
  try { s = await api('/api/run/status'); } catch (e) { TASK_TIMER = setTimeout(pollTasks, 3000); return; }
  const tasks = s.tasks || [];
  setFetching(s.fetching || []);
  // 采集进行中：镜像页跟着刷新节点状态（每 ~10 秒一次，别把球体一直重置）
  TOPO_TICK = (TOPO_TICK + 1) % 5;
  if ($('#panel-mirror').classList.contains('active') && TOPO_TICK === 0) loadTopology();
  if (!tasks.length) {
    setFetching([]);
    $('#taskList').innerHTML = '<p class="empty">还没有任务。圈定信源、写一句需求，点「正式采集」就开始。</p>';
    $('#taskNote').textContent = '可同时开多个领域';
    return;
  }
  const runningN = tasks.filter(t => t.running).length;
  $('#taskNote').textContent = runningN + ' 个进行中 · 最多并行 ' + (s.max_parallel || 3) + ' 个';
  $('#taskList').innerHTML = tasks.map(t => {
    const pct = t.total ? Math.round(t.done / t.total * 100) : (t.running ? 2 : 100);
    const state = t.running ? '采集中' : (t.error ? '中断' : (t.finished ? '完成' : '已停止'));
    return '<div class="task-card' + (t.running ? ' on' : '') + '">'
      + '<div class="task-line"><b>' + esc(t.label) + '</b>'
      + '<span class="task-meta">' + esc(state) + ' · 访问 ' + t.done + '/' + (t.total || '?')
      + ' 站 · 命中 ' + (t.intel || 0) + ' 条' + (t.started ? ' · ' + esc(t.started) + ' 起' : '') + '</span>'
      + (t.running ? '<button class="mini stop" data-id="' + esc(t.id) + '">停止</button>' : '')
      + '</div>'
      + '<div class="task-bar"><i style="width:' + pct + '%"></i></div>'
      + (t.url ? '<div class="task-url">当前：' + esc(t.url) + '</div>' : '')
      + (t.error ? '<div class="task-err">' + esc(t.error) + '</div>' : '')
      + '</div>';
  }).join('');
  $$('#taskList .stop').forEach(b => b.addEventListener('click', async () => {
    await api('/api/tasks/stop', {method:'POST', body:{id: b.dataset.id}});
    pollTasks();
  }));
  if (runningN) TASK_TIMER = setTimeout(pollTasks, 2000);
  else {
    setFetching([]);
    // 全部结束后把最新一次结果铺到下面，并把拓扑的抓取状态刷新掉
    try { const r = await api('/api/latest'); if (r && r.intel) render(r); } catch (e) {}
    if ($('#panel-mirror').classList.contains('active')) loadTopology();
  }
}
$('#btnTaskClear').addEventListener('click', async () => {
  await api('/api/tasks/clear', {method:'POST', body:{}});
  pollTasks();
});

/* ---------------- 众包热度 ---------------- */
async function loadCrowd() {
  const d = await api('/api/crowd');
  const st = d.stats || {};
  const lock = $('#crowdLocked');
  if (d.locked) {
    const head = document.querySelector('.crowd-head');
    if (head) head.hidden = true;
    if (lock) {
      lock.hidden = false;
      lock.innerHTML = '<b>热度榜仅站主可见</b><p>你带进信源的网站计到自己的账上：目前 '
        + ((d.mine && (d.mine.sites || d.mine.adds)) || 0)
        + ' 个。想看全站汇总，用站主令牌打开 /admin。</p>';
    }
    $('#crowdList').innerHTML = '';
    return;
  }
  if (lock) lock.hidden = true;
  const head = document.querySelector('.crowd-head');
  if (head) head.hidden = false;
  $('#crowdSites').textContent = st.sites || 0;
  $('#crowdAdds').textContent = st.adds || 0;
  $('#crowdVisitors').textContent = st.visitors || 0;
  const items = d.items || [];
  $('#crowdList').innerHTML = items.map((x, i) =>
    '<div class="site-item"><div class="site-main"><b>' + (i + 1) + '. ' + esc(x.host || x.url) + '</b>'
    + '<span class="site-url">' + esc(x.url) + '</span>'
    + '<div class="site-desc">' + esc(x.category || '未分类') + '　首次 ' + esc((x.first_seen || '').slice(0, 10))
    + '　最近 ' + esc((x.last_seen || '').slice(0, 10)) + '</div></div>'
    + '<div class="site-side"><span class="site-cat">' + (x.adds || 0) + ' 次添加</span>'
    + ((x.visitors || 1) > 1 ? '<span class="site-cat">' + x.visitors + ' 人</span>' : '')
    + '</div></div>'
  ).join('') || '<p class="empty">还没有用户添加过新站点。等朋友用起来，这里就会长出来。</p>';
}

/* ---------------- 日程：时间段网格 + 待办 ---------------- */
let PLAN = { blocks: [], todos: [] };
async function loadPlan() {
  const d = await api('/api/calendar');
  PLAN = { blocks: d.blocks || [], todos: d.todos || [] };
  renderPlan();
}
function renderPlan() {
  const W = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  const hours = Array.from({length: 15}, (_, i) => i + 7);   // 07:00 – 21:00
  let html = '<div class="pg-row pg-head"><div class="pg-cell pg-hour"></div>'
    + W.map(w => '<div class="pg-cell pg-day">' + w + '</div>').join('') + '</div>';
  hours.forEach(h => {
    html += '<div class="pg-row"><div class="pg-cell pg-hour">' + h + ':00</div>';
    for (let d = 1; d <= 7; d++) {
      const bs = PLAN.blocks.filter(b => b.weekday === d && h >= b.start_hour && h < b.end_hour);
      const first = bs.length && h === bs[0].start_hour;
      html += '<div class="pg-cell pg-slot' + (bs.length ? ' on' : '') + '">'
        + (bs.length ? (first ? '<span class="pg-tag" data-id="' + bs[0].id + '" title="点击删除">'
            + esc(bs[0].label || '时间段') + '</span>' : '') : '')
        + '</div>';
    }
    html += '</div>';
  });
  $('#planGrid').innerHTML = html;
  $$('#planGrid .pg-tag').forEach(t => t.addEventListener('click', async () => {
    await api('/api/calendar', {method:'POST', body:{op:'del_block', id:+t.dataset.id}});
    await loadPlan();
  }));
  const todos = PLAN.todos || [];
  $('#todoList').innerHTML = todos.map(t =>
    '<div class="list-item' + (t.done ? ' done' : '') + '">'
    + '<label class="pick"><input type="checkbox" class="todoChk" data-id="' + t.id + '"' + (t.done ? ' checked' : '') + '></label>'
    + '<div><div>' + esc(t.text) + '</div><div class="m">' + esc(t.date) + '</div></div>'
    + '<button class="todoDel" data-id="' + t.id + '">删</button></div>'
  ).join('') || '<p class="empty">今天还没有待办。</p>';
  $$('.todoChk').forEach(c => c.addEventListener('change', async () => {
    await api('/api/calendar', {method:'POST', body:{op:'toggle_todo', id:+c.dataset.id, done:c.checked}});
    await loadPlan();
  }));
  $$('.todoDel').forEach(b => b.addEventListener('click', async () => {
    await api('/api/calendar', {method:'POST', body:{op:'del_todo', id:+b.dataset.id}});
    await loadPlan();
  }));
}
(function initPlanForm() {
  const st = $('#planStart'), en = $('#planEnd');
  if (!st) return;
  for (let h = 6; h <= 22; h++) {
    st.insertAdjacentHTML('beforeend', '<option value="' + h + '"' + (h === 9 ? ' selected' : '') + '>' + h + ':00</option>');
    en.insertAdjacentHTML('beforeend', '<option value="' + h + '"' + (h === 11 ? ' selected' : '') + '>' + h + ':00</option>');
  }
  $('#todoDate').value = new Date().toISOString().slice(0, 10);
})();
$('#btnAddBlock').addEventListener('click', async () => {
  const wd = +$('#planWeekday').value, sh = +$('#planStart').value, eh = +$('#planEnd').value;
  if (eh <= sh) { $('#planNote').textContent = '结束要晚于开始'; return; }
  await api('/api/calendar', {method:'POST',
    body:{op:'add_block', weekday:wd, start_hour:sh, end_hour:eh, label:$('#planLabel').value.trim()}});
  $('#planLabel').value = ''; $('#planNote').textContent = '已加入';
  await loadPlan();
});
$('#btnAddTodo').addEventListener('click', async () => {
  const text = ($('#todoText').value || '').trim();
  if (!text) return;
  await api('/api/calendar', {method:'POST',
    body:{op:'add_todo', text, date: $('#todoDate').value || undefined}});
  $('#todoText').value = '';
  await loadPlan();
});

/* ---------------- 截图识别 → 日程 / 待办 ----------------
   两条路都不花站主的钱：
   ① 配了自己的视觉模型 Key → 图直接交给你的模型（qwen-vl / glm-4v / gpt-4o-mini）；
   ② 没配 → 浏览器本地 Tesseract.js OCR，图不出本机，再回服务端走规则解析。 */
const OCR = { data: null, last: null };

function setOcrImage(file) {
  if (!file || !/^image\//.test(file.type)) return;
  const fr = new FileReader();
  fr.onload = () => {
    OCR.data = fr.result;
    OCR.last = null;
    const p = $('#ocrPreview');
    if (p) { p.src = fr.result; p.hidden = false; }
    $('#ocrStatus').textContent = '已选图，点「识别」';
    $('#ocrResult').innerHTML = '';
  };
  fr.readAsDataURL(file);
}
function ocrCompress(dataUrl, max = 1400) {
  return new Promise(res => {
    const im = new Image();
    im.onload = () => {
      const s = Math.min(1, max / Math.max(im.width, im.height));
      if (s >= 1) return res(dataUrl);
      const c = document.createElement('canvas');
      c.width = Math.round(im.width * s); c.height = Math.round(im.height * s);
      c.getContext('2d').drawImage(im, 0, 0, c.width, c.height);
      res(c.toDataURL('image/jpeg', 0.85));
    };
    im.onerror = () => res(dataUrl);
    im.src = dataUrl;
  });
}
function loadTesseract() {
  if (window.Tesseract) return Promise.resolve(window.Tesseract);
  return new Promise((res, rej) => {
    const s = document.createElement('script');
    s.src = 'https://cdn.jsdelivr.net/npm/tesseract.js@5/dist/tesseract.min.js';
    s.onload = () => res(window.Tesseract);
    s.onerror = () => rej(new Error('CDN 加载失败'));
    document.head.appendChild(s);
  });
}
async function localOcr(dataUrl) {
  const T = await loadTesseract();
  $('#ocrStatus').textContent = '本机 OCR 启动中（首次会下载中文包，约 15MB）…';
  const { data } = await T.recognize(dataUrl, 'chi_sim+eng', {
    logger: m => {
      if (m.status === 'recognizing text')
        $('#ocrStatus').textContent = '本机 OCR ' + Math.round((m.progress || 0) * 100) + '%';
    },
  });
  return ((data && data.text) || '').trim();
}
async function ocrRun() {
  const hint = ($('#ocrMode') && $('#ocrMode').value === 'todo') ? 'todo' : '';
  const pasted = ($('#ocrText').value || '').trim();
  if (!OCR.data && !pasted) { $('#ocrStatus').textContent = '先选一张图，或把文字粘到输入框'; return; }
  let out = null;
  if (OCR.data) {
    $('#ocrStatus').textContent = '识别中…';
    const img = await ocrCompress(OCR.data);
    out = await api('/api/vision/parse', {method:'POST', body:{image:img, hint}});
    if (out && out.need_ocr) {
      try {
        const t = await localOcr(img);
        if (!t) out = {error:'本机 OCR 没认出文字，换张清晰点的图，或把文字粘进来'};
        else {
          out = await api('/api/vision/parse', {method:'POST', body:{text:t, hint}});
          out.raw = t;
        }
      } catch (e) {
        out = {error:'本机 OCR 没能加载（网络或 CDN 被墙）。可以：①在「采集」页填一个视觉模型 Key（通义 qwen-vl 有免费额度）②把文字粘到下面输入框'};
      }
    }
  } else {
    out = await api('/api/vision/parse', {method:'POST', body:{text:pasted, hint}});
  }
  renderOcr(out || {});
}
function renderOcr(d) {
  if (!d || d.error) { $('#ocrStatus').textContent = (d && d.error) || '识别失败'; return; }
  const W = ['周一', '周二', '周三', '周四', '周五', '周六', '周日'];
  const blocks = d.blocks || [], todos = d.todos || [];
  $('#ocrStatus').textContent = '';
  if (!blocks.length && !todos.length) {
    $('#ocrResult').innerHTML = '<p class="note" style="margin-top:10px">没认出可导入的条目。截图里要有「周几 + 时间」或一行一件事。</p>';
    return;
  }
  OCR.last = d;
  const src = d.source === 'llm' ? ('视觉模型 ' + esc(d.model || '')) : '本机 OCR + 规则解析';
  let html = '<p class="note" style="margin-top:10px">来源：' + src + ' · 认出 '
    + blocks.length + ' 个时间段、' + todos.length + ' 条待办，勾选后导入</p><div class="ocr-list">';
  blocks.forEach((b, i) => {
    html += '<label class="ocr-item"><input type="checkbox" class="ocrB" data-i="' + i + '" checked>'
      + '<span class="ocr-tag">' + W[b.weekday - 1] + ' '
      + String(b.start_hour).padStart(2, '0') + ':00–' + String(b.end_hour).padStart(2, '0') + ':00</span> '
      + esc(b.label) + '</label>';
  });
  todos.forEach((t, i) => {
    html += '<label class="ocr-item"><input type="checkbox" class="ocrT" data-i="' + i + '" checked>'
      + '<span class="ocr-tag">' + esc(t.date) + '</span> ' + esc(t.text) + '</label>';
  });
  html += '</div><div class="actions"><button class="primary" id="btnOcrImport">导入选中</button>'
    + (d.raw ? '<span class="note">原文：' + esc(d.raw.slice(0, 90)) + '…</span>' : '') + '</div>';
  $('#ocrResult').innerHTML = html;
  $('#btnOcrImport').addEventListener('click', importOcr);
}
async function importOcr() {
  const d = OCR.last || {blocks: [], todos: []};
  let n = 0;
  for (const c of $$('.ocrB').filter(x => x.checked)) {
    const b = d.blocks[+c.dataset.i];
    await api('/api/calendar', {method:'POST', body:{op:'add_block', weekday:b.weekday,
      start_hour:b.start_hour, end_hour:b.end_hour, label:b.label}});
    n++;
  }
  for (const c of $$('.ocrT').filter(x => x.checked)) {
    const t = d.todos[+c.dataset.i];
    await api('/api/calendar', {method:'POST', body:{op:'add_todo', text:t.text, date:t.date}});
    n++;
  }
  $('#ocrStatus').textContent = '已导入 ' + n + ' 条';
  $('#ocrResult').innerHTML = '';
  await loadPlan();
}
(function initOcr() {
  const drop = $('#ocrDrop');
  if (!drop) return;
  drop.addEventListener('click', () => $('#ocrFile').click());
  $('#ocrFile').addEventListener('change', e => setOcrImage(e.target.files[0]));
  ['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => {
    e.preventDefault(); drop.classList.add('hot');
  }));
  ['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => {
    e.preventDefault(); drop.classList.remove('hot');
  }));
  drop.addEventListener('drop', e => setOcrImage((e.dataTransfer.files || [])[0]));
  $('#btnOcr').addEventListener('click', ocrRun);
  $('#btnOcrClear').addEventListener('click', () => {
    OCR.data = null; OCR.last = null;
    $('#ocrPreview').hidden = true; $('#ocrPreview').src = '';
    $('#ocrResult').innerHTML = ''; $('#ocrStatus').textContent = '';
    $('#ocrFile').value = ''; $('#ocrText').value = '';
  });
  $('#btnOcrPaste').addEventListener('click', async () => {
    try {
      const items = await navigator.clipboard.read();
      for (const it of items) {
        const t = it.types.find(x => x.startsWith('image/'));
        if (t) { setOcrImage(new File([await it.getType(t)], 'paste.png', {type:t})); return; }
      }
      $('#ocrStatus').textContent = '剪贴板里没有图片，按 Ctrl+V 直接粘贴也可以';
    } catch (e) {
      $('#ocrStatus').textContent = '浏览器不允许读剪贴板，按 Ctrl+V 直接粘贴即可';
    }
  });
  document.addEventListener('paste', e => {
    if (!$('#panel-plan') || !$('#panel-plan').classList.contains('active')) return;
    const it = Array.from(e.clipboardData?.items || []).find(x => x.type.startsWith('image/'));
    if (it) { e.preventDefault(); setOcrImage(it.getAsFile()); }
  });
  const bo = $('#btnReportOcr');
  if (bo) bo.addEventListener('click', async () => {
    await showTab('plan');
    if ($('#ocrMode')) $('#ocrMode').value = 'todo';
    $('#ocrDrop').scrollIntoView({behavior:'smooth', block:'center'});
    $('#ocrStatus').textContent = '选一张汇报截图，识别目标已设为「只抽待办」';
  });
})();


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
let SITE_LIB = [], SITE_GROUPS = [];

async function loadSiteGroups() {
  try {
    const d = await api('/api/sitegroups');
    SITE_GROUPS = d.groups || [];
  } catch (e) { SITE_GROUPS = []; }
  const sel = $('#siteGroup');
  if (!sel) return;
  const cur = sel.value;
  sel.innerHTML = '<option value="">全部网站</option>' +
    SITE_GROUPS.map(g => '<option value="' + esc(g.name) + '">' + esc(g.name) +
      ' (' + g.count + ')</option>').join('');
  if (cur && SITE_GROUPS.some(g => g.name === cur)) sel.value = cur;
}
function groupUrls(name) {
  const g = SITE_GROUPS.find(x => x.name === name);
  return g ? g.urls.slice() : [];
}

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
  await loadSiteGroups();
  renderSites();
}
function renderSites() {
  const q = ($('#siteSearch').value || '').trim().toLowerCase();
  const cat = $('#siteCat').value;
  const net = $('#siteNet') ? $('#siteNet').value : '';
  const gsel = $('#siteGroup') ? $('#siteGroup').value : '';
  const gset = new Set(groupUrls(gsel).map(u => u.replace(/\/$/, '').toLowerCase()));
  const list = SITE_LIB.filter(s =>
    (!gsel || gset.has(String(s.url).replace(/\/$/, '').toLowerCase())) &&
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
    return '<div class="site-item' + (dead ? ' site-dead' : '') + '">' + (ex ? '' :
      '<label class="pick"><input type="checkbox" class="sitePick" value="' + esc(s.url) + '"></label>')
      + '<div class="site-main"><b>' + name + '</b>'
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
async function importSites(urls) {
  if (!urls || !urls.length) { status('没有可加入的网站'); return; }
  status('导入中');
  try {
    const d = await api('/api/sites/import', {method:'POST', body:{urls}});
    status('已加入信源 ' + d.added + ' 个');
    $('#siteNote').textContent = '已加入信源 ' + d.added + ' 个（共 ' + d.total_sources + ' 个）';
    SRC_N = d.total_sources || SRC_N + d.added; syncGuide();
  } catch (e) { status('导入失败'); }
}
$('#btnImportPicked').addEventListener('click', async () => {
  const urls = $$('.sitePick').filter(c => c.checked).map(c => c.value);
  if (!urls.length) { status('先勾选网站'); return; }
  const btn = $('#btnImportPicked'); btn.disabled = true;
  try { await importSites(urls); } finally { btn.disabled = false; }
});
$('#btnPickFiltered').addEventListener('click', () => {
  const boxes = $$('.sitePick');
  const allOn = boxes.length && boxes.every(c => c.checked);
  boxes.forEach(c => { c.checked = !allOn; });
  status((allOn ? '已取消 ' : '已勾选 ') + boxes.length + ' 个');
});
$('#btnImportAll').addEventListener('click', async () => {
  const btn = $('#btnImportAll'); btn.disabled = true; status('导入中');
  try {
    const d = await api('/api/sites/import', {method:'POST', body:{}});
    status('已加入信源 ' + d.added + ' 个');
    SRC_N = d.total_sources || SRC_N; syncGuide();
    $('#siteNote').textContent = '已加入信源 ' + d.added + ' 个 · 信源共 ' + d.total_sources + ' 个'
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

let SRC_N = 0;
async function loadSources() {
  const d = await api('/api/sources');
  const list = d.sources || [];
  SRC_N = list.length;
  $('#srcCount').textContent = list.length;
  const onN = list.filter(s => s.enabled !== false).length;
  $('#srcBulkNote').textContent = list.length ? ('已启用 ' + onN + ' / ' + list.length) : '';
  const emp = $('#srcEmpty');
  if (emp) emp.innerHTML = list.length ? '' :
    '<p class="empty">信源现在是空的。采集只会访问你圈定的网站，所以先去网站库挑几个。</p>';
  $$('#panel-sources .bulkBtn').forEach(b => { b.hidden = !list.length; });
  syncGuide();
  $('#srcList').innerHTML = list.map(s =>
    '<div class="list-item"><label class="pick"><input type="checkbox" class="srcPick" value="' + esc(s.url) + '"></label>'
    + '<div><div>' + esc(s.url) + '</div><div class="m">' + esc(s.category) + '　' + esc(s.orientation)
    + (s.enabled === false ? '　已停用' : '') + '</div></div>'
    + '<button data-u="' + esc(s.url) + '">移除</button></div>'
  ).join('');
  $$('#srcList button').forEach(b => b.addEventListener('click', async () => {
    await api('/api/sources?url=' + encodeURIComponent(b.dataset.u), {method:'DELETE'});
    await loadSources();
  }));
}
function srcPicked() { return $$('.srcPick').filter(c => c.checked).map(c => c.value); }
$$('.bulkBtn').forEach(b => b.addEventListener('click', async () => {
  const urls = srcPicked();
  if (!urls.length) { status('先勾选信源'); return; }
  if (b.dataset.op === 'delete' && !confirm('删除 ' + urls.length + ' 个信源？')) return;
  await api('/api/sources/bulk', {method:'POST', body:{op: b.dataset.op, urls}});
  status(b.dataset.op + ' ' + urls.length + ' 个');
  await loadSources();
}));

async function loadReport() {
  const r = await api('/api/report');
  const md = (r.report || '').trim();
  const empty = $('#reportEmpty'), view = $('#reportView');
  if (!md) { if (empty) empty.hidden = false; if (view) { view.hidden = true; view.textContent = ''; } }
  else { if (empty) empty.hidden = true; if (view) { view.hidden = false; view.textContent = md; } }
}
async function loadAudit() {
  const r = await api('/api/audit');
  $('#auditView').innerHTML = (r.audit || []).slice().reverse().map(a =>
    '<div class="audit-row"><span class="e">[' + esc(a.event) + ']</span> ' + esc(a.ts) + ' ' + esc(JSON.stringify(a.detail || {})) + '</div>'
  ).join('') || '<p class="empty">无记录</p>';
}

/* ---------------- 小组：下达 / 已读 / 交付 ---------------- */
let GROUP = { in_group: false };
const KIND_LABEL = { task: '任务', doc: '文档', note: '留言', digest: '交付' };

function myName() {
  let n = localStorage.getItem('anlangen.name') || '';
  if (!n) {
    n = (prompt('组里怎么称呼你？（只显示给组内的人，随时可改）', '') || '').trim().slice(0, 12);
    if (n) localStorage.setItem('anlangen.name', n);
  }
  return n;
}
function ago(ts) {
  if (!ts) return '—';
  const t = new Date(String(ts).replace(' ', 'T')).getTime();
  if (!t || isNaN(t)) return String(ts).slice(5, 16);
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 90) return '刚刚';
  if (s < 3600) return Math.round(s / 60) + ' 分钟前';
  if (s < 86400) return Math.round(s / 3600) + ' 小时前';
  if (s < 86400 * 30) return Math.round(s / 86400) + ' 天前';
  return String(ts).slice(0, 10);
}

async function loadGroup() {
  const r = await api('/api/group');
  GROUP = r || { in_group: false };
  const empty = $('#groupEmpty'), main = $('#groupMain');
  if (!empty || !main) return;
  if (!r || !r.in_group) {
    empty.hidden = false; main.hidden = true;
    const dot = $('#tabGroupDot'); if (dot) dot.hidden = true;
    return;
  }
  empty.hidden = true; main.hidden = false;
  $('#grpTitle').textContent = r.project || r.name || '小组';
  $('#grpCodeView').textContent = r.code || '—';
  $('#grpMeta').textContent = (r.members || []).length + ' 人 · 你的身份：' +
    (r.role === 'lead' ? '组长' : '组员') +
    (r.share_pool ? ' · 共享信源池已开' : '');
  const pool = $('#grpPool');
  if (pool) {
    pool.hidden = r.role !== 'lead';
    const cb = $('#grpSharePool');
    if (cb) cb.checked = !!r.share_pool;
    const pn = $('#grpPoolNote');
    if (pn) pn.textContent = r.share_pool
      ? '组员采集时会把你这批站并进去（只读，改不了你的信源）'
      : '不开也能用：组员各自圈自己的站';
  }
  $('#grpStat').textContent = '未读 ' + (r.unread || 0) + ' · 待确认 ' + (r.need_ack || 0);

  const dot = $('#tabGroupDot');
  if (dot) dot.hidden = !(r.unread > 0);

  $('#grpMembers').innerHTML = (r.members || []).map(m => {
    const fresh = (m.last_seen || '').slice(0, 10) === new Date().toISOString().slice(0, 10);
    return '<span class="gm' + (m.role === 'lead' ? ' lead' : '') + '">' +
      '<i>' + esc((m.shown || m.person || '?').slice(0, 1)) + '</i>' +
      '<b>' + esc(m.shown || (m.person || '').slice(0, 8)) + '</b>' +
      (m.role === 'lead' ? ' · 组长' : '') +
      '<span class="dot' + (fresh ? ' on' : '') + '"></span></span>';
  }).join('');

  $('#grpPosts').innerHTML = (r.posts || []).map(p => {
    const mine = p.mine || {};
    const unread = !p.is_mine && !mine.read_at;
    const k = p.kind || 'note';
    const total = Math.max(1, (r.members || []).length - 1);
    const rp = Math.min(100, 100 * (p.read_n || 0) / total);
    const ap = Math.min(100, 100 * (p.ack_n || 0) / total);
    const needAck = (k === 'task' || k === 'doc') && !p.is_mine;
    const showAck = k === 'task' || k === 'doc' || k === 'digest';
    const dueTxt = p.due ? ' · 截止 ' + esc(p.due) : '';
    const link = p.link
      ? '<div class="post-body"><a href="' + esc(p.link) + '" target="_blank" rel="noopener">' +
        esc(p.link) + '</a></div>' : '';
    return '<div class="post' + (unread ? ' unread' : '') + (k === 'task' ? ' post-task' : '') +
      '" data-id="' + p.id + '">' +
      '<div class="post-head"><span class="post-kind k-' + k + '">' + (KIND_LABEL[k] || k) + '</span>' +
      '<span class="post-title">' + esc(p.title || '(无标题)') + '</span>' +
      '<span class="post-meta">' + esc(p.sender_name || (p.sender || '').slice(0, 8)) + ' · ' +
      ago(p.ts) + dueTxt + '</span></div>' +
      (p.body ? '<div class="post-body">' + esc(p.body) + '</div>' : '') + link +
      '<div class="post-foot">' +
      '<span class="rc">已读 ' + (p.read_n || 0) + '/' + total +
      ' <span class="rc-bar"><i style="width:' + rp + '%"></i></span></span>' +
      (showAck ? '<span class="rc">确认 ' + (p.ack_n || 0) +
        ' <span class="rc-bar"><i class="ack" style="width:' + ap + '%"></i></span></span>' : '') +
      '<span class="prog">进度 ' + (p.progress || 0) + '%' +
      ' <span class="prog-bar"><i style="width:' + (p.progress || 0) + '%"></i></span></span>' +
      (mine.ack_at ? '<span class="pill ok">你已确认</span>'
        : needAck ? '<button class="mini ackBtn" data-id="' + p.id + '">确认收到</button>'
        : (p.is_mine ? '<span class="pill idle">我发出的</span>' : '')) +
      (p.is_mine && (k === 'task' || k === 'doc') && (p.peers || []).length
        ? '<span class="peers">' + p.peers.map(x =>
            esc((x.person || '').slice(0, 6)) + ' ' + (x.progress || 0) + '%' +
            (x.ack ? '·已确认' : x.read ? '·已读' : '·未读')).join('　') + '</span>' : '') +
      (needAck ? '<span class="prog-sel" data-id="' + p.id + '">' +
        [0, 25, 50, 75, 100].map(v =>
          '<button class="pbtn' + ((mine.progress || 0) === v ? ' on' : '') +
          '" data-id="' + p.id + '" data-v="' + v + '">' + v + '</button>').join('') +
        '</span>' : '') +
      '</div></div>';
  }).join('') || '<p class="empty">组里还没有下达。写一条，或者把最新采集交付上去。</p>';

  // 看到即已读：只对别人发的、且还没读过的上报一次
  (r.posts || []).filter(p => !p.is_mine && !(p.mine || {}).read_at).forEach(p => {
    api('/api/group/read', {method: 'POST', body: {id: p.id}}).catch(() => {});
  });
  $$('#grpPosts .ackBtn').forEach(b => b.addEventListener('click', async () => {
    await api('/api/group/read', {method: 'POST', body: {id: +b.dataset.id, ack: true}});
    await loadGroup();
  }));
  $$('#grpPosts .pbtn').forEach(b => b.addEventListener('click', async () => {
    const r2 = await api('/api/group/progress', {method: 'POST',
      body: {id: +b.dataset.id, pct: +b.dataset.v}});
    if (r2.ok) { status('进度 ' + r2.progress + '%'); await loadGroup(); }
  }));
}

async function groupPost(kind) {
  const gid = GROUP.gid;
  if (!gid) return;
  const body = {
    gid, kind,
    shown: myName(),
    title: kind === 'digest' ? '' : ($('#grpTitleIn') || {}).value || '',
    body: kind === 'digest' ? '' : ($('#grpBodyIn') || {}).value || '',
    due: ($('#grpDue') || {}).value || '',
    link: '',
  };
  if (kind !== 'digest' && !body.title.trim()) {
    $('#grpPostNote').textContent = '标题不能空'; return;
  }
  const r = await api('/api/group/post', {method: 'POST', body});
  if (r.error) { $('#grpPostNote').textContent = r.error; return; }
  if ($('#grpTitleIn')) $('#grpTitleIn').value = '';
  if ($('#grpBodyIn')) $('#grpBodyIn').value = '';
  $('#grpPostNote').textContent = '已发出';
  await loadGroup();
}

if ($('#btnGrpCreate')) $('#btnGrpCreate').addEventListener('click', async () => {
  const name = ($('#grpName') || {}).value || '';
  const r = await api('/api/group/create', {method: 'POST', body: {name, shown: myName()}});
  if (r.error) { $('#grpNote').textContent = r.error; return; }
  $('#grpNote').textContent = '建好了，邀请码 ' + r.code + ' —— 发给组里的人';
  await loadGroup();
});
if ($('#btnGrpJoin')) $('#btnGrpJoin').addEventListener('click', async () => {
  const code = ($('#grpCodeIn') || {}).value || '';
  if (!code.trim()) { $('#grpNote').textContent = '先填邀请码'; return; }
  const r = await api('/api/group/join', {method: 'POST', body: {code, shown: myName()}});
  if (!r.ok) { $('#grpNote').textContent = r.error || '加入失败'; return; }
  await loadGroup();
});
if ($('#btnGrpCopy')) $('#btnGrpCopy').addEventListener('click', async () => {
  const url = location.origin + '/?g=' + (GROUP.code || '');
  try { await navigator.clipboard.writeText(url); status('加入链接已复制，发给谁谁点开就进'); }
  catch (e) { status('复制失败：' + url); }
});
if ($('#grpSharePool')) $('#grpSharePool').addEventListener('change', async (e) => {
  const r = await api('/api/group/share', {method: 'POST',
    body: {gid: GROUP.gid, on: e.target.checked}});
  if (r.ok) { status(r.share_pool ? '共享信源池已开' : '共享信源池已关'); await loadGroup(); }
  else { e.target.checked = !e.target.checked; status(r.error || '失败'); }
});
if ($('#btnGrpPost')) $('#btnGrpPost').addEventListener('click', () => {
  groupPost(($('#grpKind') || {}).value || 'note');
});
if ($('#btnGrpDeliver')) $('#btnGrpDeliver').addEventListener('click', async () => {
  if (!GROUP.gid) return;
  const r = await api('/api/group/digest', {method: 'POST',
    body: {gid: GROUP.gid, shown: myName()}});
  $('#grpPostNote').textContent = r.ok ? '已交付到组里' : (r.error || '交付失败');
  if (r.ok) await loadGroup();
});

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

  const view = $('#topoView') ? $('#topoView').value : 'sphere';
  if (view === 'sphere') { renderSphere(nodes, spread); return; }
  stopSphere();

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

/* ---------------- 球体拓扑：网站铺在球面，观测者在球心 ---------------- */
let FETCHING = new Set();
let SPHERE = { timer: null, yaw: 0.7, pitch: -0.32, drag: null, nodes: [], spread: 1 };

function stopSphere() {
  if (SPHERE.timer) { clearInterval(SPHERE.timer); SPHERE.timer = null; }
}

function renderSphere(nodes, spread) {
  const svg = $('#topoSvg');
  if (!svg) return;
  SPHERE.nodes = nodes;
  SPHERE.spread = spread || 1;
  stopSphere();

  const W = 760, CX = W / 2, CY = W / 2;
  const n = Math.max(nodes.length, 1);
  // 斐波那契球面：点分布均匀，不会在极地挤成一团
  const GA = Math.PI * (3 - Math.sqrt(5));
  nodes.forEach((node, i) => {
    const y = 1 - (i / Math.max(n - 1, 1)) * 2;
    const rr = Math.sqrt(Math.max(0, 1 - y * y));
    const th = GA * i;
    node._p = { x: Math.cos(th) * rr, y: y, z: Math.sin(th) * rr };
  });

  const R = 186 * SPHERE.spread, F = 450;

  function project(p) {
    const cy = Math.cos(SPHERE.yaw), sy = Math.sin(SPHERE.yaw);
    const x1 = p.x * cy + p.z * sy;
    const z1 = -p.x * sy + p.z * cy;
    const cp = Math.cos(SPHERE.pitch), sp = Math.sin(SPHERE.pitch);
    const y2 = p.y * cp - z1 * sp;
    const z2 = p.y * sp + z1 * cp;
    const k = F / (F - z2 * R);
    return { x: CX + x1 * R * k, y: CY + y2 * R * k, z: z2, k: k };
  }

  function draw() {
    const parts = [];
    // 经线纬线：给球一个体积感
    for (let m = 0; m < 3; m++) {
      const ang = m * Math.PI / 3;
      let d = '';
      for (let t = 0; t <= 64; t++) {
        const a = t / 64 * Math.PI * 2;
        const p = project({ x: Math.cos(a) * Math.cos(ang), y: Math.sin(a),
                            z: Math.cos(a) * Math.sin(ang) });
        d += (t ? 'L' : 'M') + p.x.toFixed(1) + ' ' + p.y.toFixed(1);
      }
      parts.push('<path class="ring-faint" fill="none" d="' + d + 'Z"/>');
    }
    for (const lat of [-0.62, 0, 0.62]) {
      const rr = Math.sqrt(1 - lat * lat);
      let d = '';
      for (let t = 0; t <= 64; t++) {
        const a = t / 64 * Math.PI * 2;
        const p = project({ x: Math.cos(a) * rr, y: lat, z: Math.sin(a) * rr });
        d += (t ? 'L' : 'M') + p.x.toFixed(1) + ' ' + p.y.toFixed(1);
      }
      parts.push('<path class="ring-faint" fill="none" d="' + d + 'Z"/>');
    }

    const now = Date.now();
    const drawn = SPHERE.nodes.map(nd => {
      const q = project(nd._p);
      return { nd: nd, q: q };
    }).sort((a, b) => a.q.z - b.q.z);   // 远的先画，近的盖在上面

    drawn.forEach(({ nd, q }) => {
      const src = nd.src;
      let fresh = false;
      if (src && src.last_seen) {
        const ts = Date.parse(src.last_seen);
        if (!isNaN(ts) && now - ts < 864e5) fresh = true;
      }
      let cls = 'node ';
      if (nd.on) cls += fresh ? 'n-fresh' : (src && src.last_seen ? 'n-on' : 'n-on-empty');
      else cls += 'n-off';
      const depth = (q.z + 1) / 2;                   // 0 远 → 1 近
      const base = nd.on ? 5.2 : 3.4;
      const r = Math.max(1.6, base * q.k);
      const op = nd.on ? (0.62 + depth * 0.38) : (0.30 + depth * 0.42);
      parts.push('<circle class="' + cls + '" data-u="' + esc(nd.url) + '" data-n="' + esc(nd.name) +
        '" data-c="' + esc(nd.cat) + '" data-o="' + esc(src ? (src.orientation || '') : '') +
        '" data-ls="' + esc(src && src.last_seen ? src.last_seen : '') +
        '" cx="' + q.x.toFixed(1) + '" cy="' + q.y.toFixed(1) + '" r="' + r.toFixed(1) +
        '" style="opacity:' + op.toFixed(2) + '"/>');
      if (nd.on && q.k > 1.06) {
        parts.push('<text class="orient" x="' + (q.x + r + 3).toFixed(1) + '" y="' +
          (q.y + 3).toFixed(1) + '" style="opacity:' + (op * 0.9).toFixed(2) + '">' +
          esc(orientAbbr(src && src.orientation)) + '</text>');
      }
    });

    // 球心的观测者
    const core = 40;
    parts.push('<circle class="me-glow" cx="' + CX + '" cy="' + CY + '" r="' + (core + 26) + '"/>');
    parts.push('<circle class="me-core" cx="' + CX + '" cy="' + CY + '" r="' + core + '"/>');
    parts.push('<text class="me-text" x="' + CX + '" y="' + (CY - 2) + '" text-anchor="middle">你</text>');
    parts.push('<text class="me-sub" x="' + CX + '" y="' + (CY + 17) + '" text-anchor="middle">球心 · 观测者</text>');

    svg.innerHTML = parts.join('');
    paintFetching();
    bindTopoTip();
  }

  draw();
  SPHERE.timer = setInterval(() => {
    if (SPHERE.drag || document.hidden) return;
    SPHERE.yaw += 0.0032;
    draw();
  }, 60);

  // 拖拽旋转 + 滚轮缩放
  const box = svg.parentElement;
  svg.style.cursor = 'grab';
  svg.onpointerdown = (ev) => {
    SPHERE.drag = { x: ev.clientX, y: ev.clientY };
    svg.style.cursor = 'grabbing';
    if (svg.setPointerCapture) { try { svg.setPointerCapture(ev.pointerId); } catch (e) {} }
  };
  svg.onpointermove = (ev) => {
    if (!SPHERE.drag) return;
    SPHERE.yaw += (ev.clientX - SPHERE.drag.x) * 0.008;
    SPHERE.pitch = Math.max(-1.3, Math.min(1.3, SPHERE.pitch + (ev.clientY - SPHERE.drag.y) * 0.006));
    SPHERE.drag = { x: ev.clientX, y: ev.clientY };
    draw();
  };
  const up = () => { SPHERE.drag = null; svg.style.cursor = 'grab'; };
  svg.onpointerup = up; svg.onpointerleave = up;
  if (!svg._wheel) {
    svg._wheel = true;
    svg.addEventListener('wheel', (ev) => {
      if ($('#topoView') && $('#topoView').value !== 'sphere') return;
      ev.preventDefault();
      SPHERE.spread = Math.max(0.6, Math.min(1.8, SPHERE.spread + (ev.deltaY > 0 ? -0.08 : 0.08)));
      renderTopology();
    }, {passive: false});
  }

  const onN = nodes.filter(x => x.on).length;
  const note = $('#topoNote');
  if (note) {
    note.textContent = '球面 ' + nodes.length + ' 个网站，已圈定 ' + onN + ' 个'
      + (FETCHING.size ? '　正在抓取 ' + FETCHING.size + ' 个' : '');
  }
}

/* 正在抓取的节点：亮脉冲（平铺与球体共用） */
function paintFetching() {
  $$('#topoSvg .node').forEach(el => {
    el.classList.toggle('n-fetch', FETCHING.has(el.dataset.u));
  });
}
function setFetching(urls) {
  const next = new Set(urls || []);
  const same = next.size === FETCHING.size && [...next].every(u => FETCHING.has(u));
  FETCHING = next;
  if (!same) paintFetching();
}

if ($('#topoScope')) $('#topoScope').addEventListener('change', renderTopology);
if ($('#topoSpread')) $('#topoSpread').addEventListener('change', renderTopology);
if ($('#topoView')) $('#topoView').addEventListener('change', () => { stopSphere(); renderTopology(); });

/* ---------------- 上手引导：三步走完就自动收起 ---------------- */
let LAST_RUN = localStorage.getItem('anlangen.ran') === '1';
function syncGuide() {
  const g = $('#guide');
  if (!g) return;
  if (localStorage.getItem('anlangen.guide') === 'off') { g.hidden = true; return; }
  g.hidden = false;
  const s1 = SRC_N > 0, s3 = LAST_RUN;
  $$('#guide .gs').forEach(el => {
    const n = +el.dataset.step;
    el.classList.toggle('done', n === 1 ? s1 : n === 2 ? s1 : s3);
  });
  const now = $('#guideNow');
  if (now) now.textContent = !s1
    ? '现在：还没圈定信源（0 个）——采集不会空跑，先去网站库挑。'
    : (!s3 ? '现在：已圈定 ' + SRC_N + ' 个信源，写一句需求就能正式采集。'
           : '现在：已圈定 ' + SRC_N + ' 个信源，最近跑过一次。');
}
if ($('#guideHide')) $('#guideHide').addEventListener('click', () => {
  localStorage.setItem('anlangen.guide', 'off'); syncGuide();
});
if ($('#guideToSites')) $('#guideToSites').addEventListener('click', () => showTab('sites'));
if ($('#guideToSources')) $('#guideToSources').addEventListener('click', () => showTab('sources'));
if ($('#guideToRun')) $('#guideToRun').addEventListener('click', () => {
  $('#intent').focus(); window.scrollTo({top: 0, behavior: 'smooth'});
});
if ($('#srcGoLib')) $('#srcGoLib').addEventListener('click', () => showTab('sites'));
if ($('#btnReportGo')) $('#btnReportGo').addEventListener('click', () => showTab('run'));

/* 初始化 */
(async function init() {
  await ensureIdentity();
  // 组长下发的链接：?g=CODE 点开就进组，不用再去要邀请码
  const gCode = new URLSearchParams(location.search).get('g');
  if (gCode) {
    try {
      const d = await api('/api/group/autojoin?code=' + encodeURIComponent(gCode) +
                          '&shown=' + encodeURIComponent(myName()));
      if (d && d.ok) {
        status('已进入小组「' + (d.name || '') + '」');
        history.replaceState(null, '', location.pathname + '#group');
      } else if (d && d.error) {
        status(d.error);
      }
    } catch (e) { /* 进组失败不拦着用别的功能 */ }
  }
  const seed = new URLSearchParams(location.search).get('q');
  if (seed) addKws(seed.split(/[\s,，、]+/), false);
  await showTab(location.hash.slice(1) || 'run');
  await loadTemplates();
  // 深链：?cat=1 直接展开分类树，?catq=报关 直接看搜索结果（发给同事定位分类用）
  const catq = new URLSearchParams(location.search);
  if (catq.get('catpick')) {
    const n = catFind(decodeURIComponent(catq.get('catpick')));
    if (n && !(n.children || []).length) selectCat(n, true);
  }
  if (catq.get('cat') === '1') openCat(true);
  if (catq.get('catq')) {
    openCat(true);
    $('#catSearch').value = catq.get('catq');
    renderCatHits(catq.get('catq'));
  }
  await loadLlmStatus();
  try {
    const d = await api('/api/sources');
    SRC_N = (d.sources || []).length;
  } catch (e) {}
  try {
    const g = await api('/api/group');
    if (g && g.in_group) {
      GROUP = g;
      const dot = $('#tabGroupDot');
      if (dot) dot.hidden = !(g.unread > 0);
    }
  } catch (e) {}
  syncGuide();
  try { const l = await api('/api/latest'); if (l && l.intel && l.intel.length) render(l); } catch (e) {}
  await api('/api/health').then(r => status(r.ok ? '就绪' : '异常')).catch(() => status('未连接'));
})();

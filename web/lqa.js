/* anlangen 本地化质检页：无外部依赖，所有请求只打本机 /api/lqa/* */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const RULE_CN = {
  placeholder: '占位符', number: '数字/单位', glossary: '术语一致性',
  term_forbidden: '禁用译法', term_ambiguous: '歧义术语', untranslated: '漏译/照抄',
  length: '长度异常', punctuation: '半角标点', misalign: '段落错位',
  empty_translation: '空译文',
};
const SEV_CN = { error: '错误', warn: '警告', info: '提醒' };
let LAST = null;

function setMsg(sel, text, kind) {
  const el = $(sel); el.textContent = text || '';
  el.className = 'lqa-msg' + (kind ? ' ' + kind : '');
}
function byokHeaders() {
  const key = ($('#llmKey').value || '').trim();
  if (!key) return {};
  const h = { 'X-LLM-Key': key, 'Content-Type': 'application/json' };
  const p = ($('#llmProvider').value || '').trim();
  const m = ($('#llmModel').value || '').trim();
  if (p) h['X-LLM-Provider'] = p;
  if (m) h['X-LLM-Model'] = m;
  return h;
}
async function api(path, body, byok) {
  const init = { method: body === undefined ? 'GET' : 'POST', headers: {} };
  if (body !== undefined) {
    init.headers['Content-Type'] = 'application/json';
    init.body = JSON.stringify(body);
  }
  if (byok && byokHeaders()['X-LLM-Key']) Object.assign(init.headers, byokHeaders());
  let r;
  try { r = await fetch(path, init); }
  catch (e) { return { ok: false, error: '连不上本机服务：' + e.message }; }
  try { return await r.json(); }
  catch (e) { return { ok: false, error: '返回不是 JSON（HTTP ' + r.status + '）' }; }
}

async function loadMeta() {
  const m = await api('/api/lqa/meta');
  if (!m.ok) { $('#metaLine').innerHTML = '<span class="warnt">' + esc(m.error || '模块不可用') + '</span>'; return; }
  const parts = [
    '质检引擎 v' + esc(m.version),
    '可解析 ' + (m.parsers || []).length + ' 种格式',
    m.ocr && m.ocr.available ? 'OCR 可用（' + esc(m.ocr.backend) + '）' : '扫描件 OCR 未装后端',
    '术语 <b>' + (m.terms ? m.terms.total : 0) + '</b> 条',
    '翻译记忆 <b>' + (m.tm ? m.tm.entries : 0) + '</b> 条',
    m.llm && m.llm.available ? '模型已配置（<b>' + esc(m.llm.model) + '</b>）' : '<span class="warnt">未配置模型 Key（仍可质检；翻译需在下方填 Key）</span>',
  ];
  $('#metaLine').innerHTML = parts.join(' · ');
}

function renderTerms(v) {
  const st = v.stats || {};
  $('#termStats').textContent = '共 ' + (st.total || 0) + ' 条 · 客户 ' + ((st.clients || []).join('、') || '无') + ' · 分组 ' + ((st.groups || []).join('、') || '无');
  const list = v.entries || [];
  if (!list.length) {
    $('#termsList').innerHTML = '<div class="lqa-term-empty">术语库还是空的。导入一份 CSV 后，质检会自动按客户/分组套用。</div>';
    return;
  }
  $('#termsList').innerHTML = list.map((e) => {
    const tags = [];
    if (e.client) tags.push('<span class="tag">客户:' + esc(e.client) + '</span>');
    if (e.group) tags.push('<span class="tag">' + esc(e.group) + '</span>');
    (e.forbidden || []).forEach((b) => tags.push('<span class="tag bad">禁用:' + esc(b) + '</span>'));
    if (e.ambiguous) tags.push('<span class="tag amb">歧义</span>');
    return '<div class="lqa-term"><span class="tsrc">' + esc(e.src) + '</span><span class="tarrow">→</span><span class="ttgt">' + esc(e.tgt) + '</span>' + tags.join('') + '</div>';
  }).join('');
}
async function loadTerms() {
  const client = ($('#client').value || '').trim();
  const q = client ? '?client=' + encodeURIComponent(client) : '';
  const v = await api('/api/lqa/terms' + q);
  if (v.ok) renderTerms(v);
}

function renderResult(r) {
  LAST = r;
  const s = r.summary || {};
  $('#resMeta').textContent = '原文 ' + (r.segments ? r.segments.src : 0) + ' 段 · 译文 ' +
    (r.segments ? r.segments.tgt : 0) + ' 段 · 套用术语 ' + (r.terms_used || 0) + ' 条';
  const items = [
    ['error', s.error || 0, '错误'], ['warn', s.warn || 0, '警告'], ['info', s.info || 0, '提醒'],
  ];
  const total = (s.error || 0) + (s.warn || 0) + (s.info || 0);
  if (!total) {
    $('#summary').innerHTML = '<div class="lqa-sum-item good"><b>0</b><span>未发现问题</span></div>';
  } else {
    $('#summary').innerHTML = items.map(([k, n, label]) =>
      '<div class="lqa-sum-item ' + k + '"><b>' + n + '</b><span>' + label + '</span></div>').join('');
  }
  const fs = r.findings || [];
  $('#resEmpty').hidden = true;
  $('#btnExport').hidden = false;
  if (!fs.length) {
    $('#findings').innerHTML = '<div class="lqa-pass">共 ' + (r.segments ? r.segments.src : 0) + ' 段全部通过已启用规则。</div>';
    return;
  }
  $('#findings').innerHTML = fs.map((f) => {
    const seg = f.seg < 0 ? '<span class="lqa-seg">整篇</span>' : '<span class="lqa-seg">第 ' + (f.seg + 1) + ' 段</span>';
    const src = f.src ? '<div><b>原文</b>' + esc(f.src) + '</div>' : '';
    const tgt = f.tgt ? '<div><b>译文</b>' + esc(f.tgt) + '</div>' : '<div><b>译文</b>（空）</div>';
    return '<div class="lqa-finding ' + esc(f.severity) + '">' +
      '<div class="lqa-f-head">' + seg +
      '<span class="lqa-badge ' + esc(f.severity) + '">' + (SEV_CN[f.severity] || esc(f.severity)) + '</span>' +
      '<span class="lqa-rule">' + esc(RULE_CN[f.rule] || f.rule) + '</span></div>' +
      '<div class="lqa-f-msg">' + esc(f.message) + '</div>' +
      '<div class="lqa-f-pair">' + src + tgt + '</div></div>';
  }).join('');
}

function payload() {
  const body = {
    src: $('#src').value, tgt: $('#tgt').value,
    src_lang: ($('#srcLang').value || '').trim(), tgt_lang: ($('#tgtLang').value || 'zh').trim(),
    client: ($('#client').value || '').trim(), group: ($('#group').value || '').trim(),
    industry: ($('#industry').value || '').trim(),
  };
  const ex = ($('#extraTerms').value || '').trim();
  if (ex) body.glossary = ex;
  return body;
}

async function runCheck() {
  if (!($('#src').value || '').trim()) { setMsg('#msg', '请先填原文', 'err'); return; }
  setMsg('#msg', '质检中 ...');
  const r = await api('/api/lqa/check', payload());
  if (!r.ok) { setMsg('#msg', r.error || '质检失败', 'err'); return; }
  renderResult(r);
  const s = r.summary || {};
  setMsg('#msg', s.error || s.warn || s.info ? ('发现 ' + ((s.error || 0) + (s.warn || 0) + (s.info || 0)) + ' 条') : '全部通过', (s.error || s.warn ? 'err' : 'ok'));
}

async function runTranslate() {
  if (!($('#src').value || '').trim()) { setMsg('#msg', '请先填原文', 'err'); return; }
  const btn = $('#btnTranslate');
  btn.disabled = true; const old = btn.textContent; btn.textContent = '翻译中 ...';
  setMsg('#msg', '正在逐段翻译（未改动段落会走翻译记忆）...');
  const r = await api('/api/lqa/translate', payload(), true);
  btn.disabled = false; btn.textContent = old;
  if (!r.ok) { setMsg('#msg', r.error || '翻译失败', 'err'); return; }
  $('#tgt').value = r.text || '';
  const tm = r.tm || {};
  const hit = (tm.tm_exact || 0) + (tm.tm_fuzzy || 0);
  setMsg('#msg', '翻译完成：' + (r.calls || 0) + ' 次模型调用，记忆命中 ' + hit + ' 段（精确 ' +
    (tm.tm_exact || 0) + ' / 相近 ' + (tm.tm_fuzzy || 0) + '）', 'ok');
  await runCheck();
}

async function importTerms() {
  const text = ($('#csvText').value || '').trim();
  if (!text) { setMsg('#termMsg', '粘贴或读入 CSV 后再导入', 'err'); return; }
  setMsg('#termMsg', '导入中 ...');
  const r = await api('/api/lqa/terms/import', {
    csv: text, client: ($('#csvClient').value || '').trim(),
    group: ($('#csvGroup').value || '').trim(), source: '页面导入',
  });
  if (!r.ok) { setMsg('#termMsg', r.error || '导入失败', 'err'); return; }
  setMsg('#termMsg', '已导入 ' + r.imported + ' 条（跳过 ' + r.skipped + '），术语库共 ' + r.total + ' 条', 'ok');
  await loadTerms(); await loadMeta();
}

$('#btnCheck').addEventListener('click', runCheck);
$('#btnTranslate').addEventListener('click', runTranslate);
$('#btnImport').addEventListener('click', importTerms);
$('#btnExport').addEventListener('click', () => {
  if (!LAST) return;
  const blob = new Blob([JSON.stringify({
    generated_at: new Date().toISOString(), client: ($('#client').value || '').trim(),
    src_lang: ($('#srcLang').value || '').trim(), tgt_lang: ($('#tgtLang').value || 'zh').trim(),
    summary: LAST.summary, segments: LAST.segments, terms_used: LAST.terms_used,
    findings: LAST.findings,
  }, null, 2)], { type: 'application/json' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  const d = new Date(); const p = (n) => String(n).padStart(2, '0');
  a.download = 'lqa-report-' + d.getFullYear() + p(d.getMonth() + 1) + p(d.getDate()) + '-' + p(d.getHours()) + p(d.getMinutes()) + '.json';
  a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 1000);
});
$('#btnSample').addEventListener('click', () => {
  $('#srcLang').value = 'pt'; $('#tgtLang').value = 'zh';
  $('#src').value = 'A embalagem contém 90 comprimidos.\n\nManter em local seco e arejado.\n\nValidade: 24 meses a partir da fabricação.';
  $('#tgt').value = '包装内含 900 片。\n\n请置于阴凉干燥处保存。\n\n有效期：24 个月，自生产之日起计算。';
  $('#extraTerms').value = 'comprimidos=>片剂';
  setMsg('#msg', '已填入示例（含 1 处数字错误、1 处术语不一致）');
});
$('#btnClear').addEventListener('click', () => {
  ['src', 'tgt', 'extraTerms'].forEach((id) => { $('#' + id).value = ''; });
  $('#summary').innerHTML = ''; $('#findings').innerHTML = ''; $('#resMeta').textContent = '';
  $('#resEmpty').hidden = false; $('#btnExport').hidden = true; LAST = null; setMsg('#msg', '');
});
$('#fileSrc').addEventListener('change', (ev) => {
  const f = ev.target.files && ev.target.files[0]; if (!f) return;
  if (f.size > 8 * 1024 * 1024) { setMsg('#msg', '文件超过 8MB', 'err'); return; }
  const reader = new FileReader();
  reader.onload = async () => {
    setMsg('#msg', '解析 ' + f.name + ' ...');
    const r = await api('/api/lqa/parse', { name: f.name, data: String(reader.result || '') });
    if (!r.ok) { setMsg('#msg', r.error || '解析失败', 'err'); return; }
    $('#src').value = r.text || '';
    setMsg('#msg', '已读取 ' + f.name + '：' + (r.chars || 0) + ' 字符', 'ok');
  };
  reader.readAsDataURL(f);
});
$('#fileCsv').addEventListener('change', (ev) => {
  const f = ev.target.files && ev.target.files[0]; if (!f) return;
  const reader = new FileReader();
  reader.onload = () => { $('#csvText').value = String(reader.result || ''); setMsg('#termMsg', '已读入 ' + f.name); };
  reader.readAsText(f, 'utf-8');
});

(async function init() {
  await loadMeta();
  await loadTerms();
})();

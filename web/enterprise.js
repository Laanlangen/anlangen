/* anlangen 企业数据台
   一张页面上把同一批事实切五次：时间 / 人 / 项目 / 交付 / 内容。
   所有图表是现搓的 SVG，不引外部库——内网私有部署里没有 CDN 可依赖。 */

const LS = 'anlangen.admin';
const URL_TOKEN = new URLSearchParams(location.search).get('token') || '';
let TOKEN = URL_TOKEN || localStorage.getItem(LS) || '';
let DAYS = (() => {
  try { return +localStorage.getItem('anlangen.days') || 7; } catch (e) { return 7; }
})(), DATA = null, TIMER = null;
let MODE = new URLSearchParams(location.search).get('mode')
  || localStorage.getItem('anlangen.ent.mode') || 'chain';
const TRACE_QS = new URLSearchParams(location.search);
let TRACE_WHO = TRACE_QS.get('who') || '';
let TRACE_GROUP = TRACE_QS.get('group') || '';

const $ = (s) => document.querySelector(s);
const esc = (s) => String(s == null ? '' : s).replace(/[&<>"']/g,
  (c) => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
const num = (n) => (n == null ? '—' : Number(n).toLocaleString('zh-CN'));
const pct = (a, b) => (b > 0 ? Math.round(100 * a / b) : 0);

async function get(path) {
  const r = await fetch(path + (path.includes('?') ? '&' : '?') +
    'token=' + encodeURIComponent(TOKEN));
  if (r.status === 403) throw new Error('403');
  return r.json();
}

/* ---------------- 图：多系列折线 ---------------- */
function trendChart(series) {
  const W = 720, H = 208, P = { l: 30, r: 8, t: 10, b: 22 };
  const iw = W - P.l - P.r, ih = H - P.t - P.b;
  const max = Math.max(1, ...series.map(s => Math.max(s.runs, s.dispatch, s.ack, s.active)));
  const X = i => P.l + (series.length <= 1 ? iw / 2 : iw * i / (series.length - 1));
  const Y = v => P.t + ih - ih * v / max;
  const base = P.t + ih;

  const grid = [0, .5, 1].map(f => {
    const v = Math.round(max * f), y = Y(v);
    return `<line x1="${P.l}" y1="${y}" x2="${W - P.r}" y2="${y}"
      stroke="var(--line)" stroke-width=".6"/>
      <text x="${P.l - 6}" y="${y + 3}" text-anchor="end" font-size="8"
      fill="var(--ink-2)">${v}</text>`;
  }).join('');

  const step = Math.max(1, Math.ceil(series.length / 8));
  const xlab = series.map((s, i) => (i % step === 0 || i === series.length - 1)
    ? `<text x="${X(i)}" y="${H - 6}" text-anchor="middle" font-size="8"
       fill="var(--ink-2)">${esc((s.d || '').slice(5))}</text>` : '').join('');

  const line = (key, color, dash) => {
    const d = series.map((s, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(s[key]).toFixed(1)}`).join(' ');
    return `<path d="${d}" fill="none" stroke="${color}" stroke-width="1.6"
      ${dash ? 'stroke-dasharray="3 3"' : ''} stroke-linejoin="round"/>`;
  };
  const dots = (key, color) => series.map((s, i) =>
    `<circle cx="${X(i).toFixed(1)}" cy="${Y(s[key]).toFixed(1)}" r="2" fill="${color}">
      <title>${esc(s.d)} · ${key === 'runs' ? '采集' : key === 'dispatch' ? '下达'
        : key === 'ack' ? '确认' : '在线'} ${s[key]}</title></circle>`).join('');

  const areaD = series.map((s, i) => `${i ? 'L' : 'M'}${X(i).toFixed(1)},${Y(s.runs).toFixed(1)}`).join(' ')
    + ` L${X(series.length - 1).toFixed(1)},${base} L${X(0).toFixed(1)},${base} Z`;

  return `<svg viewBox="0 0 ${W} ${H}" role="img">
    ${grid}
    <path d="${areaD}" fill="var(--accent-soft)" opacity=".55"/>
    ${line('runs', 'var(--accent)')}
    ${line('dispatch', 'var(--ink)')}
    ${line('ack', 'var(--alert)')}
    ${line('active', 'var(--ink-2)', true)}
    ${dots('runs', 'var(--accent)')}${dots('ack', 'var(--alert)')}
    ${xlab}
    <line x1="${P.l}" y1="${base}" x2="${W - P.r}" y2="${base}" stroke="var(--ink)" stroke-width=".8"/>
  </svg>
  <div class="legend">
    <span><i style="background:var(--accent)"></i>采集轮次</span>
    <span><i style="background:var(--ink)"></i>下达</span>
    <span><i style="background:var(--alert)"></i>确认</span>
    <span><i class="dash" style="background:var(--ink-2)"></i>在线人数</span>
  </div>`;
}

/* ---------------- 图：交付漏斗 ---------------- */
function funnelChart(f) {
  const rows = [
    { k: '下达', v: f.dispatched, base: f.dispatched, unit: '条' },
    { k: '应读人次', v: f.expected, base: f.expected, unit: '人次' },
    { k: '已读', v: f.read, base: f.expected, unit: '人次' },
    { k: '确认', v: f.ack, base: f.expected, unit: '人次' },
    { k: '交付', v: f.delivered, base: f.dispatched, unit: '条' },
  ];
  const max = Math.max(1, ...rows.map(r => r.v));
  const W = 300, RH = 30, H = rows.length * RH + 6;
  return `<svg viewBox="0 0 ${W} ${H}" role="img">
    ${rows.map((r, i) => {
      const w = Math.max(2, (W - 76) * r.v / max);
      const strong = i === 0 || i === 4;
      return `<g>
        <text x="0" y="${i * RH + 14}" font-size="9" fill="var(--ink-2)">${r.k}</text>
        <rect x="52" y="${i * RH + 5}" width="${W - 76}" height="13" fill="var(--paper)"/>
        <rect x="52" y="${i * RH + 5}" width="${w}" height="13"
          fill="${strong ? 'var(--accent)' : 'var(--accent-soft)'}"
          stroke="var(--accent)" stroke-width=".6"/>
        <text x="${W - 20}" y="${i * RH + 15}" font-size="9" text-anchor="end"
          fill="var(--ink)">${num(r.v)}</text>
        <text x="${52}" y="${i * RH + 27}" font-size="7.5" fill="var(--ink-2)">
          ${r.base > 0 ? pct(r.v, r.base) + '% of ' + num(r.base) : ''}</text>
      </g>`;
    }).join('')}
  </svg>`;
}

/* ---------------- 图：信源环形 ---------------- */
function donut(shared, personal) {
  const total = shared + personal;
  const R = 46, C = 2 * Math.PI * R;
  const s1 = total ? C * personal / total : 0;
  return `<div class="donut">
    <svg viewBox="0 0 120 120" role="img">
      <circle cx="60" cy="60" r="${R}" fill="none" stroke="var(--accent-soft)" stroke-width="14"/>
      <circle cx="60" cy="60" r="${R}" fill="none" stroke="var(--accent)" stroke-width="14"
        stroke-dasharray="${s1.toFixed(1)} ${(C - s1).toFixed(1)}"
        transform="rotate(-90 60 60)"/>
      <text x="60" y="57" text-anchor="middle" font-size="19" fill="var(--ink)"
        font-family="Georgia,serif">${num(total)}</text>
      <text x="60" y="71" text-anchor="middle" font-size="7.5" fill="var(--ink-2)">个信源</text>
    </svg>
    <div class="donut-k">
      <div><i style="background:var(--accent)"></i>组内共享 <b>${num(shared)}</b></div>
      <div><i style="background:var(--accent-soft)"></i>个人圈定 <b>${num(personal)}</b></div>
      <div class="note">共享池：一人圈定、全组可采，改不了彼此的信源</div>
    </div>
  </div>`;
}

/* ---------------- 条形列表 ---------------- */
function bars(items, keyLabel) {
  if (!items.length) return '<p class="risk-empty">暂无数据</p>';
  const max = Math.max(1, ...items.map(x => x.n));
  return items.map(x => `<div class="bar-row">
    <div class="t"><i style="width:${Math.round(100 * x.n / max)}%"></i>
      <span>${esc(x[keyLabel])}</span></div>
    <div class="n">${num(x.n)}</div></div>`).join('');
}

/* ---------------- 渲染 ---------------- */
/* 时间窗口条单独画，并且**先于**整页内容画：
   以前它在 render 的最后一行，前面任何一段（KPI/项目树/风险）抛个错，
   这条就会被跳过——表现就是「五个天数都在，但点了没反应」。 */
function renderWins() {
  const box = $('#wins');
  if (!box) return;
  box.innerHTML = [1, 3, 7, 14, 30].map(n =>
    `<button data-d="${n}" class="${n === DAYS ? 'on' : ''}" aria-pressed="${n === DAYS}">${n} 天</button>`
  ).join('');
}

function render(d) {
  DATA = d;
  renderWins();
  const k = d.kpi, s = d.series, w = d.window;
  $('#orgName').textContent = d.org || '企业数据台';
  $('#sub').textContent = `窗口 ${w.start} → ${w.end}（${w.days} 天）· `
    + `${k.people} 人在册 · ${k.projects} 个项目 · 生成于 ${(d.generated_at || '').replace('T', ' ')}`;
  $('#genAt').textContent = '数据时间 ' + (d.generated_at || '').replace('T', ' ');

  const cells = [
    ['在册人数', num(k.people), k.active + ' 人本期有动作', ''],
    ['采集轮次', num(k.runs), '窗口内启动的正式采集', ''],
    ['情报条数', num(k.intel), '每人最近一轮提炼之和', ''],
    ['交付条数', num(k.delivers), '组内交付的提炼', ''],
    ['确认率', num(k.ack_rate) + '<small>%</small>', '已确认 / 应确认人次', ''],
    ['未读下达', num(k.unread), k.unread ? '有人没打开' : '无人积压', k.unread ? 'warn' : ''],
    ['逾期任务', num(k.overdue), k.overdue ? '过了截止仍未完成' : '无逾期', k.overdue ? 'warn' : ''],
    ['信源总数', num(k.sources), '共享 ' + num(d.content.shared) + ' / 个人 ' + num(d.content.personal), ''],
  ];
  $('#kpi').innerHTML = cells.map(([label, v, note, cls]) =>
    '<div><div class="k">' + label + '</div>' +
    '<div class="v ' + cls + '">' + v + '</div>' +
    '<div class="d">' + esc(note) + '</div></div>').join('');

  // 趋势 + 多一行动作合计
  $('#chartTrend').innerHTML = trendChart(s);

  // 漏斗
  $('#chartFunnel').innerHTML = funnelChart(d.funnel);

  // 信源
  $('#chartSources').innerHTML = donut(d.content.shared, d.content.personal);
  $('#catBars').innerHTML = bars(d.content.categories, 'name');

  // 人员多维
  const dims = d.dims;
  const lv = (v) => (v >= 80 ? 'lv5' : v >= 60 ? 'lv4' : v >= 40 ? 'lv3' : v >= 20 ? 'lv2' : v > 0 ? 'lv1' : 'lv0');
  $('#matrix').innerHTML = `<table class="mx"><thead><tr>
      <th>成员</th><th>项目 / 身份</th>
      ${dims.map(x => `<th class="sc">${esc(x.label)}</th>`).join('')}
      <th class="score">综合</th><th class="sc">未读</th>
    </tr></thead><tbody>${(d.people.length ? d.people : []).map(p => `<tr>
      <td class="who"><b>${esc(p.shown)}</b><span class="mono">${esc((p.person || '').slice(0, 6))}</span></td>
      <td>${esc(p.project || '—')} · ${p.role === 'lead' ? '组长' : '组员'}</td>
      ${dims.map(x => `<td class="sc"><span class="cell ${lv(p.score[x.key])}"
        title="${esc(x.label)} ${p.score[x.key]}">${p.score[x.key]}</span></td>`).join('')}
      <td class="score"><div class="bar"><i style="width:${p.overall}%"></i></div>
        <span class="n">${p.overall} / 100</span></td>
      <td class="sc" style="${p.unread ? 'color:var(--alert)' : ''}">${p.unread || 0}</td>
    </tr>`).join('') || `<tr><td colspan="${dims.length + 4}" class="risk-empty">
      还没有成员。在用户端建组或下发后，这里会有人。</td></tr>`}</tbody></table>`;

  // 项目
  $('#projects').innerHTML = (d.projects || []).length ? d.projects.map(pj => `
    <div class="proj2">
      <div class="proj2-h">
        <span class="nm">${esc(pj.project || pj.name)}</span>
        <span class="pill">${(pj.members || []).length} 人</span>
        ${pj.share_pool ? '<span class="pill ok">共享信源池</span>' : ''}
        <span class="stat">
          <span>完成度 <b>${pj.progress || 0}%</b></span>
          <span>确认率 <b>${pj.ack_rate || 0}%</b></span>
          <span>下达 <b>${(pj.tasks || []).filter(t => t.kind !== 'digest').length}</b> 条</span>
        </span>
      </div>
      <div class="pbar"><i style="width:${pj.progress || 0}%"></i></div>
      ${(pj.tasks || []).map((t, i) => `
        <div class="branch">
          <span class="no">${String(i + 1).padStart(2, '0')}</span>
          <span class="ttl"><span class="kind ${t.kind === 'task' ? 'task' : ''}">
            ${t.kind === 'task' ? '任务' : t.kind === 'doc' ? '文档' : '交付'}</span>${esc(t.title || '（未命名）')}
            ${t.due ? `<span class="mono" style="font-size:9px;color:var(--ink-2)"> 截止 ${esc(t.due)}</span>` : ''}</span>
          <span class="meta">${t.kind === 'digest'
            ? '交付 · 已读 ' + t.read + '/' + t.total
            : '读 ' + t.read + '/' + t.total + ' · 确认 ' + t.ack + '/' + t.total}</span>
          <span class="pct2">${t.progress}%</span>
          <div class="kids">${(t.members || []).length ? t.members.map(m =>
            `<span class="kid2"><span class="dot ${m.ack ? 'a' : m.read ? 'r' : ''}"></span>
             <b>${esc(m.shown)}</b>
             <span>${m.ack ? '已确认' : m.read ? '已读' : '未读'}</span>
             <span class="pct">${m.progress || 0}%</span></span>`).join('')
            : '<span class="kid2"><span class="dot"></span>还没有组员点开</span>'}</div>
        </div>`).join('')}
    </div>`).join('') : '<p class="risk-empty">还没有项目。在用户端点「生成链接并下发」后，这里会长出项目树。</p>';

  // 成员明细
  const rows = d.people || [];
  $('#people').innerHTML = rows.length ? `<table class="tbl"><thead><tr>
      <th>成员</th><th>项目</th><th style="text-align:right">采集</th>
      <th style="text-align:right">信源</th><th style="text-align:right">情报</th>
      <th style="text-align:right">确认</th><th style="text-align:right">未读</th>
      <th style="text-align:right">进度</th><th style="text-align:right">最近在线</th>
    </tr></thead><tbody>${rows.map(p => `<tr>
      <td><b>${esc(p.shown)}</b></td><td>${esc(p.project || '—')}</td>
      <td class="n">${p.runs || 0}</td><td class="n">${p.sources || 0}</td>
      <td class="n">${p.intel || 0}</td><td class="n">${p.acks || 0}</td>
      <td class="n${p.unread ? ' red' : ''}">${p.unread || 0}</td>
      <td class="n">${p.progress || 0}%</td>
      <td class="n">${esc((p.last_seen || '').replace('T', ' ').slice(5, 16) || '—')}</td>
    </tr>`).join('')}</tbody></table>` : '<p class="risk-empty">暂无成员。</p>';

  // 风险
  const r = d.risk;
  const grp = (title, items, fmt, empty) => `<div class="risk-g">
    <div class="rh">${title}</div>
    ${items.length ? items.map(fmt).join('') : `<div class="risk-empty">${empty}</div>`}</div>`;
  $('#risk').innerHTML =
    grp('逾期未完成', r.overdue ? [{ n: r.overdue }] : [],
      (x) => `<div class="ri"><span>过了截止日期仍挂在项目上</span><span class="n">${x.n} 条</span></div>`,
      '没有逾期') +
    grp('零产出成员', r.silent,
      (x) => `<div class="ri"><span>${esc(x.shown)}</span><span class="n">0</span></div>`,
      '每个人都有产出') +
    grp('未读积压', r.unread,
      (x) => `<div class="ri"><span>${esc(x.shown)}</span><span class="n">${x.n}</span></div>`,
      '无积压') +
    grp('卡住的项目', r.stalled,
      (x) => `<div class="ri"><span>${esc(x.project)}</span><span class="n">${x.progress}%</span></div>`,
      '没有卡住的项目');

  // 情报来源
  $('#hosts').innerHTML = bars(d.content.hosts, 'host');

  renderBrief(d);
  renderCompare(d);
  if (MODE === 'trace') renderTrace();
  if (MODE === 'chain') loadChain();
}

/* ---------------- 责任链：一条下达一条链 ----------------
   这一页不画「消息」，画「承诺」：每一环都有责任人和停留天数。
   数据是服务端算的（/api/enterprise/chain），前端只负责把「卡在谁那」摆到第一眼。 */
let CH = null, CH_STATE = '', CH_WHO = '';

/* 环节不是写死的五个：默认五环，但企业可以把流程改长（勘察/会签/自检…）。
   台阶、漏斗、标签全部按后端返回的 spec 画，加环不用改前端。 */
let SPEC = [];
let STAGE_ORDER = ['issue', 'claim', 'ack', 'deliver', 'accept'];
const STAGE_LABEL = { issue: '下达', claim: '接手', ack: '确认', deliver: '交付', accept: '验收' };

function setSpec(d) {
  const got = (d && d.stages) || [];
  if (!got.length) return;
  SPEC = got.map(s => ({ key: s.key, label: s.label, sla: s.sla }));
  SPEC.forEach(s => { STAGE_LABEL[s.key] = s.label; });
  STAGE_ORDER = SPEC.map(s => s.key);
}

function fmtDays(d) {
  if (d == null) return '—';
  if (d <= 0) return '0';
  return d < 1 ? Math.round(d * 24) + 'h' : (Math.round(d * 10) / 10) + 'd';
}
function hm(ts) {
  return (ts || '').replace('T', ' ').slice(5, 16);
}

async function loadChain() {
  const qs = new URLSearchParams(location.search);
  if (!CH_STATE) CH_STATE = qs.get('state') || '';
  if (!CH_WHO) CH_WHO = qs.get('chwho') || '';
  const q = 'days=' + DAYS + (CH_STATE ? '&state=' + CH_STATE : '') +
    (CH_WHO ? '&who=' + encodeURIComponent(CH_WHO) : '');
  try {
    CH = await get('/api/enterprise/chain?' + q);
    renderChain();
  } catch (e) {
    if (String(e.message) === '403') return;
    $('#chnList').innerHTML = '<p class="chn-empty">责任链载入失败：' + esc(e.message) + '</p>';
  }
}

function chainCard(c) {
  const by = {};
  c.steps.forEach(s => { by[s.stage] = s; });
  const segs = STAGE_ORDER.map(k => {
    const s = by[k];
    const lab = STAGE_LABEL[k] || k;
    if (!s) {
      const passed = c.steps.some(x => STAGE_ORDER.indexOf(x.stage) > STAGE_ORDER.indexOf(k));
      return '<span class="seg' + (passed ? ' skip' : '') + '"><i>' + lab + '</i><em>' +
        (passed ? '未确认' : '未到') + '</em><u></u></span>';
    }
    const now = s.open ? (c.hot ? ' now hot' : ' now') : ' done';
    return '<span class="seg' + now + '"><i>' + lab + '</i><em>' +
      esc(s.who) + '</em><u>' + fmtDays(s.days) + '</u></span>';
  }).join('<span class="arr"></span>');

  const badge = c.state === 'late'
    ? '<span class="chn-badge hot">逾期 ' + fmtDays(c.late_days) + '</span>'
    : c.state === 'unverified'
      ? '<span class="chn-badge wait">交付待验收 ' + fmtDays(c.stall_days) + '</span>'
      : c.stage === STAGE_ORDER[0]
        ? '<span class="chn-badge wait">没人接手 ' + fmtDays(c.stall_days) + '</span>'
        : c.state === 'late_done'
          ? '<span class="chn-badge">逾期后闭环 ' + fmtDays(c.late_days) + '</span>'
          : c.state === 'done'
            ? '<span class="chn-badge ok">已验收</span>'
            : '<span class="chn-badge">在跑 ' + fmtDays(c.stall_days) + '</span>';

  const total = Math.max(0.01, c.steps.reduce((a, s) => a + (s.days || 0), 0));
  const wf = c.steps.map(s => {
    const w = Math.max(2, Math.round(100 * (s.days || 0) / total));
    return '<div class="wf-r"><span class="wf-l">' + (STAGE_LABEL[s.stage] || s.stage) + '</span>' +
      '<div class="wf-b"><i class="' + (s.open ? 'now' : '') + '" style="width:' + w + '%"></i></div>' +
      '<span class="wf-d">' + fmtDays(s.days) + '</span>' +
      '<span class="wf-w">' + esc(s.who) + ' · ' + hm(s.at) + '</span></div>';
  }).join('');

  // 未走的环手工推进：勘察、会签、自检这些机器看不出来的步骤，靠这一下留痕。
  const pending = SPEC.filter(s => !by[s.key]);
  const adv = (c.accepted || !pending.length) ? '' :
    '<span class="wf-adv">' +
      '<select data-advsel="' + c.id + '">' +
        pending.map(s => '<option value="' + s.key + '">' + esc(s.label) + '</option>').join('') +
      '</select>' +
      '<button class="mini" data-adv="' + c.id + '">这一环过了</button>' +
    '</span>';

  return '<div class="chn-item' + (c.hot ? ' hot' : '') + '" data-id="' + c.id + '">' +
    '<div class="chn-row">' +
      '<div class="chn-main">' +
        '<div class="chn-t"><b>' + esc(c.title || '（未命名）') + '</b>' +
          '<span class="chn-pj">' + esc(c.project || '—') + '</span>' +
          (c.aged ? '<span class="chn-aged">窗口外未闭环</span>' : '') + '</div>' +
        '<div class="chn-track">' + segs + '</div>' +
      '</div>' +
      '<div class="chn-side">' + badge +
        '<span class="chn-own"><b>' + esc(c.owner.who) + '</b> · ' + esc(c.owner.why) + '</span>' +
        '<span class="chn-due">' + (c.due ? '截止 ' + esc(c.due.slice(5)) : '未设截止') + '</span>' +
      '</div>' +
    '</div>' +
    '<div class="chn-det">' + wf + adv +
      '<button class="mini chn-cp" data-id="' + c.id + '">复制这条链（发给他）</button>' +
      '<p class="chn-why">承诺 ' + (c.due ? esc(c.due) : '未定') + '；' +
        (c.late_days > 0 ? '已压 ' + fmtDays(c.late_days) : '未逾期') + '；' +
        '现在停在「' + esc(c.stage_label) + '」，责任在 ' + esc(c.owner.who) + '。' +
        (c.accepted ? ' 组长已验收。' : '') + '</p>' +
    '</div>' +
  '</div>';
}

function renderChain() {
  const d = CH;
  setSpec(d);
  if (!d) return;
  const k = d.counts;

  $('#chnKpi').innerHTML = [
    ['在跑', num(k.open), '含逾期与待验收', ''],
    ['已逾期', num(k.late), k.late_days ? '合计压了 ' + fmtDays(k.late_days) : '没有逾期', k.late ? 'warn' : ''],
    ['没人接手', num(k.unclaimed), '责任在发布人', k.unclaimed ? 'warn' : ''],
    ['待验收', num(k.unverified), '责任在组长', k.unverified ? 'warn' : ''],
  ].map(([a, b, c2, cls]) =>
    '<div><div class="k">' + a + '</div><div class="v ' + cls + '">' + b + '</div>' +
    '<div class="d">' + esc(c2) + '</div></div>').join('');

  $('#chnSay').innerHTML = (d.narrative || []).map(n =>
    '<p class="' + n.k + '">' + esc(n.t) + '</p>').join('');

  const tabs = [['', '全部', k.all], ['late', '逾期', k.late],
    ['unclaimed', '没接手', k.unclaimed], ['unverified', '待验收', k.unverified],
    ['done', '已闭环', k.closed]];
  $('#chnTabs').innerHTML = tabs.map(([v, lb, n]) =>
    '<button data-s="' + v + '" class="' + (CH_STATE === v ? 'on' : '') + '">' +
    lb + '<em>' + n + '</em></button>').join('');

  $('#chnWho').innerHTML = '<option value="">全部人</option>' + (d.people || []).map(p =>
    '<option value="' + esc(p.pid) + '"' + (p.pid === CH_WHO ? ' selected' : '') + '>' +
    esc(p.who) + '</option>').join('');

  $('#chnNote').textContent = d.total + ' / ' + d.all + ' 条 · 窗口 ' + d.window.days +
    ' 天（未闭环的老账不受窗口限制）';

  $('#chnList').innerHTML = (d.chains || []).length
    ? d.chains.map(chainCard).join('')
    : '<p class="chn-empty">这个筛选下没有链。换个窗口，或者点「全部」。</p>';

  $('#chnPeople').innerHTML = (d.people || []).length ? '<table class="tbl chn-ppl"><thead><tr>' +
    '<th>人</th><th style="text-align:right">在手</th><th style="text-align:right">逾期</th>' +
    '<th style="text-align:right">已压</th><th style="text-align:right">最久卡住</th>' +
    '<th style="text-align:right">平均接手</th><th style="text-align:right">平均交付</th>' +
    '<th style="text-align:right">已闭环</th></tr></thead><tbody>' +
    d.people.map(p => '<tr>' +
      '<td><b>' + esc(p.who) + '</b></td>' +
      '<td class="n">' + p.open + '</td>' +
      '<td class="n' + (p.late ? ' red' : '') + '">' + p.late + '</td>' +
      '<td class="n' + (p.late_days ? ' red' : '') + '">' + (p.late_days ? fmtDays(p.late_days) : '—') + '</td>' +
      '<td class="n">' + (p.stuck ? fmtDays(p.stuck) : '—') + '</td>' +
      '<td class="n">' + (p.claim_avg == null ? '—' : fmtDays(p.claim_avg)) + '</td>' +
      '<td class="n">' + (p.deliver_avg == null ? '—' : fmtDays(p.deliver_avg)) + '</td>' +
      '<td class="n">' + p.closed + '</td></tr>').join('') +
    '</tbody></table>' : '<p class="risk-empty">还没有人在链上。</p>';

  const mx = Math.max.apply(null, [0.01].concat(d.bottlenecks.map(b => b.avg_days || 0)));
  // 深链 ?open=<链 id>：把某一条链直接甩给当事人，打开就是展开的那一条
  const op = new URLSearchParams(location.search).get('open');
  if (op) document.querySelectorAll('.chn-item').forEach(el => {
    if (el.dataset.id === op) el.classList.add('open');
  });

  $('#chnStages').innerHTML = d.bottlenecks.map(b => {
    const w = b.avg_days == null ? 0 : Math.max(2, Math.round(100 * b.avg_days / mx));
    return '<div class="stg"><span class="n">' + b.label + '</span>' +
      '<div class="bar"><i style="width:' + w + '%"></i></div>' +
      '<span class="v">' + (b.avg_days == null ? '—' : fmtDays(b.avg_days)) + '</span>' +
      '<span class="o">' + (b.open ? '现在 ' + b.open + ' 条卡在这' : '') + '</span></div>';
  }).join('');
}

/* 一条链能整段发出去：责任说清、时间说清，比在群里问「那个好了吗」有用 */
function chainText(c) {
  const chain = c.steps.map(s => (STAGE_LABEL[s.stage] || s.stage) + ' ' +
    s.who + ' ' + fmtDays(s.days)).join(' → ');
  return '【责任链】' + (c.title || '') + '（' + (c.project || '') + '）\n' +
    '现在：' + c.stage_label + ' · 责任在 ' + c.owner.who + '（' + c.owner.why + '）\n' +
    '承诺：' + (c.due || '未设') + '；' +
    (c.late_days > 0 ? '已逾期 ' + fmtDays(c.late_days) : '未逾期') + '；' +
    '这一环已停 ' + fmtDays(c.stall_days) + '\n' +
    '链路：' + chain;
}

document.addEventListener('click', (e) => {
  const cp = e.target.closest && e.target.closest('.chn-cp');
  if (cp) {
    e.stopPropagation();
    const c = (CH.chains || []).filter(x => String(x.id) === cp.dataset.id)[0];
    if (c) navigator.clipboard.writeText(chainText(c)).then(() => {
      cp.textContent = '已复制';
      setTimeout(() => { cp.textContent = '复制这条链（发给他）'; }, 1600);
    });
    return;
  }
  const t = e.target.closest && e.target.closest('#chnTabs button');
  if (t) { CH_STATE = t.dataset.s || ''; loadChain(); return; }
  const it = e.target.closest && e.target.closest('.chn-item');
  if (it) it.classList.toggle('open');
});
if ($('#chnWho')) $('#chnWho').addEventListener('change', (e) => {
  CH_WHO = e.target.value; loadChain();
});

/* ---------------- 模式：汇报 · 对比 · 追踪 · 考核 ---------------- */
function applyMode(m, keepScroll) {
  MODE = m;
  localStorage.setItem('anlangen.ent.mode', m);
  const y = window.scrollY;
  document.querySelectorAll('section[data-m]').forEach(el => {
    el.hidden = (el.dataset.m || '').split(' ').indexOf(m) < 0;
  });
  document.querySelectorAll('#modes button').forEach(b =>
    b.classList.toggle('on', b.dataset.m === m));
  if (keepScroll) window.scrollTo(0, y); else window.scrollTo(0, 0);
  if (m === 'trace' && DATA) renderTrace();
  if (m === 'chain') loadChain();
}

/* 汇报：把数字读成句子。老板不读表格 */
function renderBrief(d) {
  const arr = d.narrative || [];
  $('#narr').innerHTML = arr.map(n => '<p class="' + n.k + '">' + esc(n.t) + '</p>').join('');
  const items = [['runs', '采集轮次'], ['dispatch', '下达'], ['ack', '确认人次'],
    ['digest', '交付'], ['active', '活跃人数']];
  $('#deltaRow').innerHTML = items.map(function (it) {
    const x = (d.delta || {})[it[0]] || { prev: 0, now: 0, diff: 0, pct: null };
    const cls = x.diff > 0 ? 'up' : x.diff < 0 ? 'down' : 'flat';
    const pct = x.pct == null ? (x.now ? '上期无' : '—')
      : ((x.diff > 0 ? '+' : '') + x.pct + '%');
    return '<div><div class="k">' + it[1] + '</div>' +
      '<div class="v ' + cls + '">' + num(x.now) +
      '<small>上期 ' + num(x.prev) + ' · ' + pct + '</small></div></div>';
  }).join('');
}

/* 对比：同一口径换时间 */
function renderCompare(d) {
  const rows = [['runs', '采集轮次'], ['dispatch', '下达条数'], ['read', '已读人次'],
    ['ack', '确认人次'], ['digest', '交付条数'], ['active', '活跃人数']];
  const max = Math.max(1, ...rows.map(r => {
    const x = (d.delta || {})[r[0]] || {};
    return Math.max(x.prev || 0, x.now || 0);
  }));
  $('#cmpTable').innerHTML = '<table class="cmp"><thead><tr>' +
    '<th>指标</th><th style="text-align:right">上期</th><th style="text-align:right">本期</th>' +
    '<th style="text-align:right">差</th><th style="text-align:center">变化</th><th>规模</th>' +
    '</tr></thead><tbody>' + rows.map(function (r) {
      const x = (d.delta || {})[r[0]] || { prev: 0, now: 0, diff: 0, pct: null };
      const cls = x.diff > 0 ? 'up' : x.diff < 0 ? 'down' : 'flat';
      const pct = x.pct == null ? (x.now ? '新增' : '—')
        : ((x.diff > 0 ? '+' : '') + x.pct + '%');
      const wp = Math.round(100 * (x.prev || 0) / max);
      const wn = Math.round(100 * (x.now || 0) / max);
      return '<tr><td>' + r[1] + '</td>' +
        '<td class="n">' + num(x.prev) + '</td>' +
        '<td class="n"><b>' + num(x.now) + '</b></td>' +
        '<td class="n ' + cls + '">' + (x.diff > 0 ? '+' : '') + num(x.diff) + '</td>' +
        '<td style="text-align:center" class="' + cls + '">' + pct + '</td>' +
        '<td><span class="sparkbar"><i style="width:' + wn + '%"></i></span>' +
        '<span style="font-size:9px;color:var(--ink-2);margin-left:6px">上期 ' + wp + '%</span></td>' +
        '</tr>';
    }).join('') + '</tbody></table>';

  // 项目互比
  $('#cmpProj').innerHTML = (d.projects || []).length ? '<table class="cmp"><thead><tr>' +
    '<th>项目</th><th style="text-align:right">人</th><th style="text-align:right">下达</th>' +
    '<th>完成度</th><th>确认率</th></tr></thead><tbody>' +
    d.projects.map(pj => '<tr><td>' + esc(pj.project || pj.name) + '</td>' +
      '<td class="n">' + (pj.members || []).length + '</td>' +
      '<td class="n">' + (pj.tasks || []).filter(t => t.kind !== 'digest').length + '</td>' +
      '<td><span class="sparkbar"><i style="width:' + (pj.progress || 0) + '%"></i></span>' +
      '<span style="font-size:9px;color:var(--ink-2);margin-left:6px">' + (pj.progress || 0) + '%</span></td>' +
      '<td><span class="sparkbar"><i style="width:' + (pj.ack_rate || 0) + '%"></i></span>' +
      '<span style="font-size:9px;color:var(--ink-2);margin-left:6px">' + (pj.ack_rate || 0) + '%</span></td>' +
      '</tr>').join('') + '</tbody></table>'
    : '<p class="risk-empty">还没有项目。</p>';

  // 人与组均的偏差
  const people = d.people || [];
  const mean = people.length
    ? Math.round(people.reduce((a, p) => a + (p.overall || 0), 0) / people.length) : 0;
  $('#cmpPeople').innerHTML = people.length ? '<table class="cmp"><thead><tr>' +
    '<th>成员</th><th style="text-align:right">综合</th><th style="text-align:right">组均</th>' +
    '<th style="text-align:center">偏差</th><th>相对位置</th></tr></thead><tbody>' +
    people.map(p => {
      const dv = (p.overall || 0) - mean;
      const w = Math.min(48, Math.abs(dv));
      const cls = dv > 0 ? '' : 'neg';
      const side = dv >= 0 ? 'left:50%' : 'right:50%';
      return '<tr><td><b>' + esc(p.shown) + '</b></td>' +
        '<td class="n">' + (p.overall || 0) + '</td>' +
        '<td class="n">' + mean + '</td>' +
        '<td style="text-align:center" class="' + (dv > 0 ? 'up' : dv < 0 ? 'down' : 'flat') + '">' +
        (dv > 0 ? '+' : '') + dv + '</td>' +
        '<td><span class="dev"><span class="dev-bar"><span class="mid"></span>' +
        '<i class="' + cls + '" style="' + side + ';width:' + w + '%"></i></span>' +
        '<span style="font-size:9px;color:var(--ink-2)">' +
        (dv === 0 ? '持中' : dv > 0 ? '高于组均' : '低于组均') + '</span></span></td></tr>';
    }).join('') + '</tbody></table>'
    : '<p class="risk-empty">暂无成员。</p>';
}

/* 追踪：动作流水。时间 → 人 → 动作 → 对象 → 项目 → 备注
   筛在服务端做，前端不先揽全量；人和各类的计数始终是全窗口的，筛完不会缩水 */
async function renderTrace() {
  $('#traceNote').textContent = '载入流水…';
  let d;
  try {
    d = await get('/api/enterprise/trace?days=' + DAYS +
      (TRACE_WHO ? '&who=' + encodeURIComponent(TRACE_WHO) : '') +
      (TRACE_GROUP ? '&group=' + encodeURIComponent(TRACE_GROUP) : ''));
  } catch (e) {
    $('#traceNote').textContent = '流水载入失败：' + e.message;
    return;
  }
  if (TRACE_WHO && !(d.people || []).some(x => x.pid === TRACE_WHO)) TRACE_WHO = '';

  $('#traceWho').innerHTML = '<option value="">全部人 · ' + (d.all || 0) + ' 条</option>' +
    (d.people || []).map(p => '<option value="' + esc(p.pid) + '"' +
      (p.pid === TRACE_WHO ? ' selected' : '') + '>' + esc(p.who) + ' · ' + p.n + '</option>').join('');

  $('#traceKinds').innerHTML = [{ g: '', label: '全部' }].concat(d.kinds || []).map(k =>
    '<button data-g="' + esc(k.g) + '" class="' + (k.g === TRACE_GROUP ? 'on' : '') +
    (k.n ? '' : ' zero') + '">' + esc(k.label) +
    (k.g ? '<i>' + k.n + '</i>' : '') + '</button>').join('');

  const p = (d.people || []).filter(x => x.pid === TRACE_WHO)[0];
  const pv = $('#tracePerson');
  if (p) {
    pv.hidden = false;
    pv.innerHTML = '<b>' + esc(p.who) + '</b>' +
      [['dispatch', '下达'], ['read', '已读'], ['ack', '确认'],
       ['deliver', '交付'], ['collect', '采集']]
        .map(it => '<span>' + it[1] + '<i>' + (p[it[0]] || 0) + '</i></span>').join('') +
      '<em>本窗口共 ' + p.n + ' 个动作，下面是逐条记录</em>';
  } else pv.hidden = true;

  const rows = d.rows || [];
  const q = new URLSearchParams(location.search);
  if (TRACE_WHO) q.set('who', TRACE_WHO); else q.delete('who');
  if (TRACE_GROUP) q.set('group', TRACE_GROUP); else q.delete('group');
  history.replaceState(null, '', location.pathname + '?' + q.toString());
  $('#traceNote').textContent = (d.shown || 0) + ' / ' + (d.total || 0) + ' 条' +
    (d.total > d.shown ? '（只显示最近 ' + d.shown + ' 条，请按人或按类收窄）' : '');
  $('#timeline').innerHTML = rows.length
    ? '<table class="tl"><thead><tr><th>时间</th><th>人</th><th>动作</th>' +
      '<th>对象</th><th>项目</th><th>备注</th></tr></thead><tbody>' +
      rows.map(x => '<tr>' +
        '<td class="ts">' + esc((x.ts || '').replace('T', ' ').slice(5, 16)) + '</td>' +
        '<td class="who"><b>' + esc(x.who) + '</b></td>' +
        '<td class="act"><span class="' + (x.cls || '') + '">' + esc(x.what) + '</span></td>' +
        '<td class="ttl">' + esc((x.title || '').slice(0, 60)) +
        (x.progress != null && x.progress > 0
          ? ' <span class="pg">' + x.progress + '%</span>' : '') + '</td>' +
        '<td class="pj">' + (x.project ? esc(x.project) : '—') + '</td>' +
        '<td class="nt">' + esc(x.note || '') + '</td></tr>').join('') + '</tbody></table>'
    : '<p class="tl-empty">这个筛选下没有动作。</p>';
}

/* ---------------- 载入 ---------------- */
async function refresh(showGate) {
  try {
    const d = await get('/api/enterprise/overview?days=' + DAYS);
    $('#gate').hidden = true; $('#main').hidden = false;
    render(d);
  } catch (e) {
    if (String(e.message) === '403') {
      localStorage.removeItem(LS);
      if (showGate !== false) { $('#gate').hidden = false; $('#main').hidden = true; }
      $('#gateErr').textContent = TOKEN ? '令牌不对或已更换' : '';
    } else {
      $('#sub').textContent = '载入失败：' + e.message;
    }
  }
}

document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('#wins button');
  if (!b) return;
  DAYS = +b.dataset.d || 7;
  try { localStorage.setItem('anlangen.days', String(DAYS)); } catch (err) { /* 隐私模式 */ }
  renderWins();            // 先给反馈，不等接口回来
  refresh(false);
});

/* 手工推进一环。企业台没有登录态，所以「谁点的」由本机记一个名字：
   这一环必须落到人头上，否则手工推进就成了刷进度，追责时查无此人。 */
function entWho() {
  let w = '';
  try { w = localStorage.getItem('anlangen.ent.who') || ''; } catch (e) { /* 隐私模式 */ }
  if (!w) {
    w = (window.prompt('手工推进要记到人头上——填一下你的名字（只存本机）') || '').trim();
    if (w) { try { localStorage.setItem('anlangen.ent.who', w); } catch (e) { /* 忽略 */ } }
  }
  return w;
}

document.addEventListener('click', async (e) => {
  const b = e.target.closest && e.target.closest('[data-adv]');
  if (!b) return;
  const id = +b.dataset.adv;
  const sel = document.querySelector('[data-advsel="' + id + '"]');
  const stage = sel && sel.value;
  if (!stage) return;
  const who = entWho();
  if (!who) return;
  b.disabled = true;
  const old = b.textContent;
  b.textContent = '记入…';
  try {
    const r = await fetch('/api/enterprise/chain/step?token=' + encodeURIComponent(TOKEN), {
      method: 'POST', headers: {'Content-Type': 'application/json'},
      body: JSON.stringify({chain_id: id, stage, person: who, who})
    });
    const j = await r.json();
    if (!j.ok) { b.textContent = j.why || '没记上'; b.disabled = false; return; }
    await loadChain();
  } catch (err) {
    b.textContent = '失败'; b.disabled = false;
    setTimeout(() => { b.textContent = old; }, 1500);
  }
});

$('#btnEnter').addEventListener('click', async () => {
  TOKEN = ($('#token').value || '').trim();
  if (!TOKEN) return;
  $('#gateErr').textContent = '';
  try {
    const d = await get('/api/enterprise/overview?days=' + DAYS);
    localStorage.setItem(LS, TOKEN);
    $('#gate').hidden = true; $('#main').hidden = false;
    render(d);
    if (TIMER) clearInterval(TIMER);
    TIMER = setInterval(() => refresh(false), 60000);
  } catch (e) {
    $('#gateErr').textContent = '令牌不对';
  }
});
$('#token').addEventListener('keydown', (e) => { if (e.key === 'Enter') $('#btnEnter').click(); });

document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('#modes button');
  if (b) applyMode(b.dataset.m);
});
if ($('#traceWho')) $('#traceWho').addEventListener('change', (e) => {
  TRACE_WHO = e.target.value; renderTrace();
});
document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('#traceKinds button');
  if (!b) return;
  TRACE_GROUP = b.dataset.g || '';
  renderTrace();
});
function briefText() {
  if (!DATA) return '';
  const w = DATA.window || {};
  const head = (DATA.org || '企业数据台') + ' · ' + (w.start || '') + ' 至 ' + (w.end || '') +
    '（' + (w.days || 7) + ' 天）';
  return head + '\n\n' + (DATA.narrative || []).map(n => n.t).join('\n');
}
if ($('#btnCopyBrief')) $('#btnCopyBrief').addEventListener('click', async () => {
  const t = briefText();
  try {
    await navigator.clipboard.writeText(t);
    $('#copyNote').textContent = '已复制，可直接贴进周报';
  } catch (e) {
    $('#copyNote').textContent = t.slice(0, 40) + '…（复制失败，手动选）';
  }
});

$('#btnOut').addEventListener('click', () => {
  localStorage.removeItem(LS); TOKEN = '';
  $('#main').hidden = true; $('#gate').hidden = false;
});

/* 组织名：点一下就能改，改完存服务端（客户现场往往是「某某科技」而不是模板名） */
$('#orgName').setAttribute('contenteditable', 'true');
$('#orgName').addEventListener('blur', async () => {
  const name = ($('#orgName').textContent || '').trim().slice(0, 40);
  await fetch('/api/enterprise/org?token=' + encodeURIComponent(TOKEN), {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name }),
  }).catch(() => {});
  if (DATA) DATA.org = name || '企业数据台';
});

/* ---------------- 导出 ---------------- */
function download(name, text, mime) {
  const blob = new Blob(['\ufeff' + text], { type: mime + ';charset=utf-8' });
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 4000);
}
function stamp() {
  const d = new Date(), p = (n) => String(n).padStart(2, '0');
  return `${d.getFullYear()}${p(d.getMonth() + 1)}${p(d.getDate())}-${p(d.getHours())}${p(d.getMinutes())}`;
}

$('#btnCsv').addEventListener('click', () => {
  if (!DATA) return;
  const dims = DATA.dims;
  const head = ['成员', '项目', '身份', '采集轮次', '新增信源', '情报条数', '确认', '未读',
    '进度%', '出勤天', ...dims.map(x => x.label + '分'), '综合分'];
  const q = (v) => '"' + String(v == null ? '' : v).replace(/"/g, '""') + '"';
  const lines = [head.map(q).join(',')].concat((DATA.people || []).map(p => [
    p.shown, p.project, p.role === 'lead' ? '组长' : '组员', p.runs, p.sources, p.intel,
    p.acks, p.unread, p.progress, p.active_days,
    ...dims.map(x => p.score[x.key]), p.overall].map(q).join(',')));
  download(`企业数据台-成员-${DAYS}天-${stamp()}.csv`, lines.join('\r\n'), 'text/csv');
});

$('#btnJson').addEventListener('click', () => {
  if (!DATA) return;
  download(`企业数据台-${DAYS}天-${stamp()}.json`, JSON.stringify(DATA, null, 2), 'application/json');
});
$('#btnPrint').addEventListener('click', () => window.print());

/* ---------------- 启动 ---------------- */
(async function boot() {
  const lb = document.getElementById('linkBrain');
  if (lb && TOKEN) lb.href = '/brain?token=' + encodeURIComponent(TOKEN);
  applyMode(MODE, true);
  if (!TOKEN) { $('#gate').hidden = false; return; }
  await refresh(true);
  if (!$('#main').hidden) TIMER = setInterval(() => refresh(false), 60000);
})();

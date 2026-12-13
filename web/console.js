/* 管理者监控台：只读工作侧的回执与产出，30 秒静默刷新。 */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;'}[c]));
const LS = 'anlangen.admin';
const URL_TOKEN = new URLSearchParams(location.search).get('token') || '';
let TOKEN = URL_TOKEN || localStorage.getItem(LS) || '';
let TIMER = null, DATA = null, DAYS = 7, LAST_LINK = '';

function ago(ts) {
  if (!ts) return '—';
  const t = new Date(String(ts).replace(' ', 'T')).getTime();
  if (!t || isNaN(t)) return String(ts).slice(5, 16);
  const s = Math.max(0, (Date.now() - t) / 1000);
  if (s < 90) return '刚刚';
  if (s < 3600) return Math.round(s / 60) + ' 分钟前';
  if (s < 86400) return Math.round(s / 3600) + ' 小时前';
  return Math.round(s / 86400) + ' 天前';
}

async function get(path) {
  const r = await fetch(path + (path.includes('?') ? '&' : '?') + 'token=' + encodeURIComponent(TOKEN));
  if (r.status === 403) throw new Error('令牌不对');
  return r.json();
}

function pill(text, cls) { return '<span class="pill ' + (cls || '') + '">' + esc(text) + '</span>'; }

function render(d) {
  DATA = d;
  const s = d.stats || {};
  const kpi = [
    ['小组成员', s.people || 0, (d.groups || []).length + ' 个组'],
    ['今日在线', s.active_today || 0, '打开过工作台'],
    ['未读下达', s.unread || 0, '条·人 累计', (s.unread || 0) > 0],
    ['确认率', (s.ack_rate || 0) + '%', '已确认 / 应确认'],
    ['下达总量', s.tasks || 0, '任务 + 文档'],
    ['零产出', s.silent || 0, '没采过也没交过', (s.silent || 0) > 0],
  ];
  $('#kpi').innerHTML = kpi.map(([k, v, dd, warn]) =>
    '<div><div class="k">' + esc(k) + '</div><div class="v' + (warn ? ' warn' : '') + '">' +
    esc(v) + '</div><div class="d">' + esc(dd) + '</div></div>').join('');

  // 窗口：1/3/5/7 天，同一套口径横着看
  const wins = $('#wins');
  if (wins) wins.innerHTML = [1, 3, 5, 7].map(n =>
    '<button data-d="' + n + '" class="' + (n === DAYS ? 'on' : '') + '">近 ' + n + ' 天</button>').join('');

  // 项目树：项目 → 下达 → 每个人
  const projs = d.projects || [];
  $('#projects').innerHTML = projs.length ? projs.map(pj => {
    return '<div class="proj"><div class="proj-head">' +
      '<span class="proj-name">' + esc(pj.project || pj.name) + '</span>' +
      pill((pj.members || []).length + ' 人', '') +
      (pj.share_pool ? pill('共享信源池', 'ok') : '') +
      '<span class="proj-pct">完成度 ' + (pj.progress || 0) + '% · 确认率 ' +
      (pj.ack_rate || 0) + '%</span></div>' +
      (pj.tasks || []).map((t, i) => {
        const total = Math.max(0, t.total || 0);
        const kids = (t.members || []).map(m =>
          '<div class="kid"><span>' + esc(m.shown) + '</span>' +
          '<span class="st">' +
          (m.ack ? '<span class="pill ok">已确认</span>'
            : m.read ? '<span class="pill">已读</span>' : '<span class="pill idle">未读</span>') +
          '<span class="matrix"><i class="' + (m.progress >= 100 ? 'a' : m.progress > 0 ? 'r' : 'n') + '"></i></span>' +
          '<span class="mono">' + (m.progress || 0) + '%</span></span></div>').join('') ||
          '<div class="kid"><span class="mono">还没有组员点开</span></div>';
        return '<div class="proj-branch">' +
          '<div class="branch-line"><span class="mono">└ ' + (i + 1) + '</span>' +
          '<span class="t">' + esc(t.title || '(未命名)') + '</span>' +
          pill(t.kind === 'task' ? '任务' : t.kind === 'doc' ? '文档' : '交付',
               t.kind === 'task' ? 'warn' : 'ok') +
          (t.due ? '<span class="mono">截止 ' + esc(t.due) + '</span>' : '') +
          '<span class="st" style="margin-left:auto;font-size:10px;color:var(--ink-2)">' +
          '读 ' + (t.read || 0) + '/' + total + ' · 确认 ' + (t.ack || 0) + '/' + total +
          ' · ' + (t.progress || 0) + '%</span></div>' +
          '<div class="branch-kids">' + kids + '</div></div>';
      }).join('') + '</div>';
  }).join('') : '<p class="con-note">还没有项目。上面写一件事、点「生成链接并下发」，这里就会长出项目树。</p>';

  // 成员表
  const rows = d.members || [];
  $('#members').innerHTML = rows.length ? '<table class="con-tbl"><thead><tr>' +
    ['成员', '组 / 角色', '最近在线', '采集轮次', '新增信源', '情报条数', '发出', '未读', '确认', '进度', '状态']
      .map(h => '<th>' + h + '</th>').join('') + '</tr></thead><tbody>' +
    rows.map(m => {
      const stale = !m.last_seen || (Date.now() - new Date(String(m.last_seen).replace(' ', 'T')).getTime()) > 86400000 * 3;
      const silent = !m.runs && !m.delivers && !m.posts && !m.intel;
      const touched = m.acks || m.progress || (m.tasks && m.unread === 0);
      const state = silent ? (touched ? pill('只读 · 未产出', 'warn') : pill('还没动过', 'warn'))
        : (!m.runs && !m.intel ? pill('只用协作', 'ok')
          : (m.unread > 2 ? pill('积压 ' + m.unread, 'warn')
            : (stale ? pill('3 天未上线', 'idle') : pill('在用', 'ok'))));
      return '<tr>' +
        '<td><b>' + esc(m.shown || m.person.slice(0, 8)) + '</b> ' +
        '<span class="mono">' + esc((m.person || '').slice(0, 8)) + '</span></td>' +
        '<td>' + esc(m.group || '—') + ' · ' + (m.role === 'lead' ? '组长' : '组员') + '</td>' +
        '<td class="mono">' + ago(m.last_seen) + '</td>' +
        '<td class="n">' + (m.runs || 0) + '</td>' +
        '<td class="n">' + (m.sources || 0) + '</td>' +
        '<td class="n">' + (m.intel || 0) + '</td>' +
        '<td class="n">' + (m.posts || 0) + '</td>' +
        '<td class="n' + (m.unread ? ' red' : '') + '">' + (m.unread || 0) + '</td>' +
        '<td class="n">' + (m.acks || 0) + '</td>' +
        '<td class="n">' + (m.progress || 0) + '%</td>' +
        '<td>' + state + '</td></tr>';
    }).join('') + '</tbody></table>'
    : '<p class="con-note">还没有小组。用户端「小组」标签里建一个，这里就会长出来。</p>';

  // 下达回执矩阵
  const posts = (d.posts || []).filter(p => p.kind === 'task' || p.kind === 'doc' || p.kind === 'digest');
  $('#posts').innerHTML = posts.length ? '<table class="con-tbl"><thead><tr>' +
    ['下达', '类型', '发出', '回执', '未读成员'].map(h => '<th>' + h + '</th>').join('') +
    '</tr></thead><tbody>' + posts.map(p => {
      const total = Math.max(1, (p.total || 1) - 1);
      const readN = (p.read || []).length;
      const ackN = (p.ack || []).length;
      const names = (d.members || []).filter(m => m.gid === p.gid && m.person !== p.sender)
        .filter(m => !(p.read || []).includes(m.person))
        .map(m => m.shown || m.person.slice(0, 6));
      return '<tr>' +
        '<td>' + esc(p.title || '(无标题)') + (p.due ? ' <span class="mono">截止 ' + esc(p.due) + '</span>' : '') + '</td>' +
        '<td>' + pill(p.kind === 'task' ? '任务' : p.kind === 'doc' ? '文档' : '交付',
          p.kind === 'task' ? 'warn' : 'ok') + '</td>' +
        '<td class="mono">' + ago(p.ts) + '</td>' +
        '<td><div class="matrix">' +
        Array.from({length: total}).map((_, i) =>
          '<i class="' + (i < ackN ? 'a' : i < readN ? 'r' : 'n') + '"></i>').join('') +
        '</div><span class="mono">读 ' + readN + ' · 确认 ' + ackN + ' / ' + total + '</span></td>' +
        '<td class="mono">' + (names.length ? esc(names.join('、')) : '全部已读') + '</td>' +
        '</tr>';
    }).join('') + '</tbody></table>'
    : '<p class="con-note">还没有下达。</p>';

  // 使用概览：hit 只是页面访问，不算「动作」，免得把打开页面当成干活
  const u = d.usage || {};
  const NOISE = { hit: 1, identity: 1 };
  const NAME = {
    run_start: '采集', add_source: '加信源', import_sites: '批量导入', deliver: '交付',
    post: '发言', ack: '确认', group_create: '建组', group_join: '入组',
    add_todo: '记待办', add_block: '排日程', plan_ocr: '截图识别', identity: '领身份',
  };
  const counts = {};
  (u.events || []).forEach(k => { if (!NOISE[k.kind]) counts[k.kind] = (counts[k.kind] || 0) + k.n; });
  const kinds = Object.entries(counts).sort((a, b) => b[1] - a[1]).slice(0, 6)
    .map(([k, n]) => esc(NAME[k] || k) + ' ' + n).join('　') || '—';
  // 按天补零成完整 7 根柱，缺的那天不该消失
  const byDay = {};
  (u.daily || []).forEach(x => { byDay[x.d] = x; });
  const days = [];
  for (let i = 6; i >= 0; i--) {
    const dt = new Date(Date.now() - i * 86400000).toISOString().slice(0, 10);
    days.push(byDay[dt] || {d: dt, e: 0, v: 0});
  }
  const maxD = Math.max(1, ...days.map(x => x.e || 0));
  const bars = days.map(x => {
    const h = Math.round(100 * (x.e || 0) / maxD);
    return '<span title="' + esc(x.d) + ' 动作 ' + (x.e || 0) + ' · 设备 ' + (x.v || 0) +
      '" style="display:inline-block;width:16px;height:56px;background:var(--accent-soft);' +
      'position:relative;margin-right:4px"><i style="position:absolute;left:0;right:0;bottom:0;' +
      'height:' + (h || 2) + '%;background:var(--accent);opacity:' + (h ? 1 : .25) + '"></i></span>';
  }).join('');
  const recent = (u.recent || []).filter(r => !NOISE[r.kind]);
  const seen = new Set();
  const recentTxt = recent.filter(r => {
    const k = r.kind + (r.detail || '');        // 同一个人连着刷页面，只留一条
    if (seen.has(k)) return false; seen.add(k); return true;
  }).slice(0, 4).map(r => (NAME[r.kind] || r.kind) + ' · ' + ago(r.ts)).join('　') ||
    (recent.length ? '只有页面访问' : '—');
  $('#usage').innerHTML = '<table class="con-tbl"><tbody>' +
    [['窗口', (d.window_days || 7) + ' 天'],
     ['访问过的设备数', u.visitors ?? '—'],
     ['近 7 天动作', kinds],
     ['按天活跃', bars || '—'],
     ['最近动作', recentTxt]]
      .map(([k, v], i) => '<tr><th style="width:160px">' + esc(k) + '</th><td' +
        (i === 3 ? ' style="padding:8px 8px 4px"' : '') + '>' + v + '</td></tr>')
      .join('') + '</tbody></table>';

  $('#gen').textContent = '更新于 ' + new Date().toLocaleTimeString('zh-CN', {hour12: false}) +
    ' · 每 30 秒自动刷新 · 数据只在本机库里';
}

async function refresh(showErr) {
  try {
    const d = await get('/api/console/overview?days=' + DAYS);
    if (d.error) throw new Error(d.error);
    $('#gate').hidden = true; $('#main').hidden = false;
    render(d);
    $('#clock').textContent = '已连接';
  } catch (e) {
    if (showErr) $('#gateNote').textContent = e.message || '连不上';
    if (_isBad(e)) { $('#gate').hidden = false; $('#main').hidden = true; }
  }
}
function _isBad(e) { return /令牌|403/.test(String(e && e.message)); }

document.addEventListener('click', (e) => {
  const b = e.target.closest && e.target.closest('#wins button');
  if (!b) return;
  DAYS = +b.dataset.d || 7;
  refresh(false);
});

$('#btnDispatch').addEventListener('click', async () => {
  const project = ($('#dProject').value || '').trim();
  const title = ($('#dTitle').value || '').trim();
  if (!title) { $('#dispNote').textContent = '先写清这件事是什么'; $('#dTitle').focus(); return; }
  const r = await fetch('/api/group/dispatch?token=' + encodeURIComponent(TOKEN), {
    method: 'POST', headers: {'Content-Type': 'application/json'},
    body: JSON.stringify({project, title, body: ($('#dBody').value || ''),
                          due: ($('#dDue').value || ''), kind: 'task'}),
  }).then(x => x.json()).catch(() => ({}));
  if (!r.ok) {
    $('#dispNote').textContent = r.error || '下发失败';
    return;
  }
  LAST_LINK = location.origin + r.link;
  const cp = $('#btnDispatchCopy');
  cp.hidden = false;
  $('#dispNote').textContent = '已下发到「' + r.project + '」· 链接：' + LAST_LINK;
  try { await navigator.clipboard.writeText(LAST_LINK); $('#dispNote').textContent += '（已复制）'; }
  catch (e) {}
  $('#dTitle').value = ''; $('#dBody').value = '';
  refresh(false);
});
$('#btnDispatchCopy').addEventListener('click', async () => {
  try { await navigator.clipboard.writeText(LAST_LINK); $('#dispNote').textContent = '已复制：' + LAST_LINK; }
  catch (e) { $('#dispNote').textContent = LAST_LINK; }
});

$('#btnEnter').addEventListener('click', async () => {
  TOKEN = ($('#token').value || '').trim();
  if (!TOKEN) { $('#gateNote').textContent = '先填令牌'; return; }
  localStorage.setItem(LS, TOKEN);
  await refresh(true);
  if (!$('#main').hidden) {
    clearInterval(TIMER);
    TIMER = setInterval(() => refresh(false), 30000);
  }
});
$('#token').addEventListener('keydown', e => { if (e.key === 'Enter') $('#btnEnter').click(); });

function csv() {
  const rows = [['下达', '类型', '发出', '已读', '确认', '应读', '未读成员']];
  (DATA.posts || []).forEach(p => {
    const total = Math.max(0, (p.total || 1) - 1);
    const names = (DATA.members || []).filter(m => m.gid === p.gid && m.person !== p.sender)
      .filter(m => !(p.read || []).includes(m.person)).map(m => m.shown || m.person.slice(0, 6));
    rows.push([p.title || '', p.kind, p.ts, (p.read || []).length, (p.ack || []).length,
               total, names.join('、')]);
  });
  const body = rows.map(r => r.map(c => '"' + String(c ?? '').replace(/"/g, '""') + '"').join(',')).join('\n');
  const a = document.createElement('a');
  a.href = 'data:text/csv;charset=utf-8,' + encodeURIComponent('\ufeff' + body);
  a.download = 'anlangen-回执-' + new Date().toISOString().slice(0, 10) + '.csv';
  a.click();
}
$('#btnCsv').addEventListener('click', csv);
$('#btnJson').addEventListener('click', () => {
  const a = document.createElement('a');
  a.href = 'data:application/json;charset=utf-8,' + encodeURIComponent(JSON.stringify(DATA, null, 2));
  a.download = 'anlangen-监控-' + new Date().toISOString().slice(0, 10) + '.json';
  a.click();
});
$('#btnAdmin').addEventListener('click', () => { location.href = '/admin'; });

(async function boot() {
  if (!TOKEN) { $('#gate').hidden = false; return; }
  $('#token').value = TOKEN;
  if (URL_TOKEN) localStorage.setItem(LS, TOKEN);   // 带 token 的链接进一次就记住
  await refresh(false);
  if (!$('#main').hidden) TIMER = setInterval(() => refresh(false), 30000);
})();

/* 站主看板：只读展示 + 导出。令牌存本机 localStorage，每次请求带上。 */
const $ = (s) => document.querySelector(s);
const esc = (s) => String(s ?? '').replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const LS = 'anlangen.admin';
let TOKEN = localStorage.getItem(LS) || '';
let OV = null;

function q(extra = '') {
  const p = new URLSearchParams({token: TOKEN});
  return '/api/admin/overview?token=' + encodeURIComponent(TOKEN) + extra;
}
async function j(path, opts) {
  const r = await fetch(path, Object.assign({headers: {'X-Anlangen-Admin': TOKEN}}, opts || {}));
  return r.json();
}

function card(label, value, desc) {
  return '<div class="card"><div class="k">' + esc(label) + '</div><div class="v">'
    + esc(value) + '</div><div class="d">' + esc(desc || '') + '</div></div>';
}

function render(ov) {
  OV = ov;
  const m = ov.measured, e = ov.estimate, a = e.assumptions, p = e.parts_minutes;
  $('#gate').hidden = true;
  $('#main').hidden = false;
  $('#gen').textContent = '● 实时（每 30 秒自动刷新）　生成时间 ' + ov.generated_at
    + '　首次记录 ' + (m.first_seen || '—') + '　最近 ' + (m.last_seen || '—')
    + '　数据源：本机 SQLite';

  $('#cards').innerHTML =
      card('独立真人', m.persons, '指纹归并后的真人数量')
    + card('已验证设备', m.signed, '服务端签名令牌')
    + card('一人多设备', m.merged, '换浏览器/清缓存仍归一人')
    + card('近 7 天活跃', m.active_7d, '有操作记录的设备')
    + card('采集任务', m.runs, '按文档限速真实执行')
    + card('提炼情报', m.intel, '最近一轮结果')
    + card('圈定信源', m.sources, '启用中的网站')
    + card('待办完成', m.todos_done + '/' + m.todos, '每日 To Do')
    + card('众包贡献', m.contrib_adds + ' 次', m.contrib_sites + ' 个站被添加')
    + card('动作总数', m.events, '事件流条数');

  $('#estBox').innerHTML =
      '<div class="est-line"><span>每轮采集替代人工翻站</span><span><b>' + a.manual_min_per_run
      + '</b> 分钟 × ' + m.runs + ' 轮 = ' + p.collect + ' 分钟</span></div>'
    + '<div class="est-line"><span>每条情报替代人工通读</span><span><b>' + a.read_min_per_item
      + '</b> 分钟 × ' + m.intel + ' 条 = ' + p.read + ' 分钟</span></div>'
    + '<div class="est-line"><span>每次登记信源替代查找录入</span><span><b>' + a.add_min_per_source
      + '</b> 分钟 × ' + (m.contrib_adds + m.manual_adds) + ' 次 = ' + p.register + ' 分钟</span></div>'
    + '<div class="est-total">≈ ' + e.saved_hours + ' 小时<span>累计估算节省（口径可改，见下）</span></div>'
    + '<div class="actions" style="margin-top:14px">'
    + '<label class="check-label" style="display:flex;gap:6px;align-items:center">采集分钟 <input id="a1" type="number" value="' + a.manual_min_per_run + '" style="width:70px"></label>'
    + '<label class="check-label" style="display:flex;gap:6px;align-items:center">情报分钟 <input id="a2" type="number" value="' + a.read_min_per_item + '" style="width:70px"></label>'
    + '<label class="check-label" style="display:flex;gap:6px;align-items:center">登记分钟 <input id="a3" type="number" value="' + a.add_min_per_source + '" style="width:70px"></label>'
    + '<button class="mini" id="btnSaveA">更新口径</button><span class="note" id="aNote"></span></div>';

  $('#btnSaveA').addEventListener('click', async () => {
    const r = await j('/api/admin/assumptions?token=' + encodeURIComponent(TOKEN), {
      method: 'POST', headers: {'Content-Type': 'application/json', 'X-Anlangen-Admin': TOKEN},
      body: JSON.stringify({manual_min_per_run: +$('#a1').value,
                            read_min_per_item: +$('#a2').value,
                            add_min_per_source: +$('#a3').value}),
    });
    $('#aNote').textContent = r.ok ? '已保存' : (r.error || '失败');
    load();
  });

  $('#ident').innerHTML = '<table class="tbl">'
    + '<tr><th>项</th><th>值</th><th>含义</th></tr>'
    + '<tr><td>独立真人</td><td>' + m.persons + '</td><td>清缓存/换浏览器后仍归为同一人</td></tr>'
    + '<tr><td>设备号</td><td>' + m.devices + '</td><td>人均 ' + m.per_person + ' 个</td></tr>'
    + '<tr><td>签名验证</td><td>' + m.signed + ' / ' + m.devices + '</td><td>未签名老记录 ' + m.legacy + ' 条</td></tr>'
    + '<tr><td>归并人数</td><td>' + m.merged + '</td><td>同一个人用过多个设备号</td></tr>'
    + '<tr><td>出口网络</td><td>' + m.networks + '</td><td>IP 只存单向哈希，不可还原</td></tr>'
    + '<tr><td>篡改尝试</td><td>' + m.tamper + '</td><td>签名校验失败的请求次数</td></tr>'
    + '</table>'
    + '<p class="note">设备号由服务端签名，改一位就验不过；同一个人换设备时用弱指纹（canvas/时区/语言/屏幕/平台）重新归并。'
    + '我们只证明「有一个真实浏览器在使用」，不指认是谁，也不存 IP 原文。</p>';

  const daily = ov.daily || [];
  const max = Math.max(1, ...daily.map(d => d.e || 0));
  $('#spark').innerHTML = daily.length
    ? daily.map(d => '<i style="height:' + Math.round((d.e || 0) / max * 100)
        + '%" title="' + esc(d.d) + '：' + d.e + ' 次 / ' + d.v + ' 台设备"></i>').join('')
    : '<p class="empty">还没有记录。把链接发给朋友，这里就开始长数据。</p>';
  $('#sparkNote').textContent = daily.length
    ? daily[0].d + ' → ' + daily[daily.length - 1].d + '　每根柱一天，悬停看当天动作数与设备数'
    : '';

  $('#kinds').innerHTML = '<table class="tbl"><tr><th>动作</th><th>次数</th></tr>'
    + (ov.by_kind || []).map(k => '<tr><td>' + esc(k.kind) + '</td><td>' + k.n + '</td></tr>').join('')
    + '</table>';

  $('#recent').innerHTML = '<table class="tbl"><tr><th>时间</th><th>设备</th><th>动作</th><th>详情</th></tr>'
    + (ov.recent || []).slice(0, 30).map(r =>
        '<tr><td class="mono">' + esc(r.ts) + '</td><td class="mono">' + esc(r.vid)
        + '</td><td>' + esc(r.kind) + '</td><td>' + esc(r.detail) + '</td></tr>').join('')
    + '</table>';
}

async function load(silent) {
  const ov = await j(q());
  if (ov.error) { localStorage.removeItem(LS); TOKEN = ''; $('#gate').hidden = false; $('#main').hidden = true;
    $('#gateNote').textContent = ov.error; return; }
  render(ov);
  if (!silent) startLive();
}

let LIVE = null;
function startLive() {
  if (LIVE) return;
  // 演示时开着页面就自己在动：每 30 秒拉一次真实数据，不用手点刷新
  LIVE = setInterval(() => {
    if (document.querySelector('#estBox input:focus')) return;   // 别打断正在改口径的人
    if (document.hidden) return;
    load(true);
  }, 30000);
}

function download(fmt) {
  location.href = '/api/admin/export?fmt=' + fmt + '&token=' + encodeURIComponent(TOKEN);
}

$('#btnEnter').addEventListener('click', () => {
  TOKEN = $('#token').value.trim();
  if (!TOKEN) return;
  localStorage.setItem(LS, TOKEN);
  load();
});
$('#token').addEventListener('keydown', e => { if (e.key === 'Enter') $('#btnEnter').click(); });
$('#btnExpHtml').addEventListener('click', () => download('html'));
$('#btnExpMd').addEventListener('click', () => download('md'));
$('#btnExpJson').addEventListener('click', () => download('json'));
$('#btnExpCsv').addEventListener('click', () => download('csv'));

(function init() {
  const fromUrl = new URLSearchParams(location.search).get('token');
  if (fromUrl) { TOKEN = fromUrl; localStorage.setItem(LS, TOKEN); }
  if (TOKEN) load();
})();

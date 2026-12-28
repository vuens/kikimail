/* KikiMail-RS 前端。
 *
 * 跑在 Tauri 里时用 invoke 调 Rust（km-core）；直接用浏览器打开这个文件时
 * 走内置演示数据，方便不编译也能看界面。
 */

const invoke = window.__TAURI__?.core?.invoke ?? null;

const state = {
  accounts: [],
  folders: [],
  rows: [],
  mode: 'sender',              // none / sender / thread
  scope: { kind: 'folder', id: null },   // folder / view
  q: '',                       // 搜索框里的原文，非空时列表走 search 而不是 messages
  group: null,                 // { ids:[], title:'', oldFirst:false }
  current: null,
  extra: null,                 // 当前这封的备注/标签/待办
  speaking: null,              // 正在朗读的邮件 id
  dark: window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false,
};

const $ = (id) => document.getElementById(id);

/* ------------------------------------------------------------------ 工具 */
function esc(s) {
  return String(s ?? '').replace(/[&<>"']/g, (c) => (
    { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]
  ));
}

const AVATAR_COLORS = ['#c8102e', '#1f6feb', '#0f9d58', '#f29900', '#8e44ad', '#e2467a',
  '#12a4a4', '#5b6b7f', '#d9480f', '#2f855a', '#7c3aed', '#b7791f'];

function avatarColor(seed) {
  let h = 0;
  for (const ch of String(seed || '')) h = (h * 31 + ch.codePointAt(0)) >>> 0;
  return AVATAR_COLORS[h % AVATAR_COLORS.length];
}

function fmtDate(ts) {
  if (!ts) return '';
  const d = new Date(ts * 1000);
  const now = new Date();
  const sameDay = d.toDateString() === now.toDateString();
  const p = (n) => String(n).padStart(2, '0');
  if (sameDay) return `${p(d.getHours())}:${p(d.getMinutes())}`;
  if (d.getFullYear() === now.getFullYear()) return `${d.getMonth() + 1}-${p(d.getDate())}`;
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}`;
}

/* -------------------------------------------------------- 数据（Rust / 演示） */
async function api(cmd, args) {
  if (invoke) return invoke(cmd, args);
  return demo(cmd, args);
}

const DEMO_MAILS = [
  { id: 1, from_name: '阿里云', from_addr: 'system@aliyun.com', subject: '【续费提醒】您有 1 台云服务器将于 7 天后到期', snippet: '实例 i-2ze8kq9x 将于 7 天后到期，为避免业务中断请及时续费。', date_ts: 1798431000, seen: 0, flagged: 0, has_attachment: 0 },
  { id: 2, from_name: '阿里云', from_addr: 'system@aliyun.com', subject: '【账单】2026 年 12 月账单已出，共 128.40 元', snippet: '本期账单已生成，金额 128.40 元，将于 3 日后自动扣款。', date_ts: 1798340000, seen: 1, flagged: 0, has_attachment: 0 },
  { id: 3, from_name: '阿里云', from_addr: 'system@aliyun.com', subject: '安全提醒：账号在新设备上登录', snippet: '检测到您的账号在河北联通（新设备）登录，若非本人操作请立即修改口令。', date_ts: 1798250000, seen: 1, flagged: 0, has_attachment: 0 },
  { id: 4, from_name: '阿里云', from_addr: 'system@aliyun.com', subject: '您的域名还有 15 天到期，请及时续费', snippet: '域名 demo.cc 将于 15 天后到期，到期后 30 天内仍可赎回。', date_ts: 1798160000, seen: 1, flagged: 0, has_attachment: 0 },
  { id: 5, from_name: '王工', from_addr: 'wang.gong@example.com', subject: 'OTN 环网割接窗口确认', snippet: '老用户，机房的割接窗口批下来了，周三凌晨 0 点到 4 点。', date_ts: 1798400000, seen: 0, flagged: 1, has_attachment: 1 },
  { id: 6, from_name: '中国移动', from_addr: 'notice@10086.cn', subject: '【北京移动】您的 2026 年 11 月话费账单已送达', snippet: '客户姓名 张*，手机号码 138****0000。', date_ts: 1798060000, seen: 1, flagged: 0, has_attachment: 0 },
];

async function demo(cmd, args) {
  if (cmd === 'tree') {
    return {
      accounts: [
        { id: 1, email: 'demo@example.com', display_name: 'demo@example.com', color: '#1f6feb' },
        { id: 2, email: 'demo.work@example.com', display_name: 'demo.work@example.com', color: '#c8102e' },
      ],
      folders: [
        { id: 11, account_id: 1, name: 'INBOX', display: '收件箱', role: 'inbox', unread: 2, total: 6 },
        { id: 12, account_id: 1, name: 'Sent', display: '已发送', role: 'sent', unread: 0, total: 1 },
        { id: 13, account_id: 1, name: 'Drafts', display: '草稿箱', role: 'drafts', unread: 0, total: 0 },
        { id: 14, account_id: 1, name: 'Archive', display: '归档', role: 'archive', unread: 0, total: 0 },
        { id: 15, account_id: 1, name: 'Junk', display: '垃圾邮件', role: 'junk', unread: 0, total: 0 },
        { id: 16, account_id: 1, name: 'Trash', display: '已删除', role: 'trash', unread: 0, total: 0 },
        { id: 21, account_id: 2, name: 'INBOX', display: '收件箱', role: 'inbox', unread: 0, total: 0 },
      ],
    };
  }
  if (cmd === 'messages') return DEMO_MAILS.slice();
  if (cmd === 'view') {
    const kind = String(args?.kind ?? '');
    if (kind === 'unread_all') return DEMO_MAILS.filter((m) => !m.seen);
    if (kind === 'flagged_all') return DEMO_MAILS.filter((m) => m.flagged);
    if (kind === 'drafts_all' || kind === 'sent_all' || kind === 'trash_all') return [];
    return DEMO_MAILS.slice();
  }
  if (cmd === 'mark_seen' || cmd === 'set_flagged') return (args?.ids ?? []).length;
  if (cmd === 'delete_messages') {
    for (const id of args?.ids ?? []) {
      const i = DEMO_MAILS.findIndex((m) => m.id === id);
      if (i >= 0) DEMO_MAILS.splice(i, 1);
    }
    return (args?.ids ?? []).length;
  }
  if (cmd === 'send_mail') return '已发送';
  if (cmd === 'attachments') return [];
  if (cmd === 'open_attachment' || cmd === 'save_attachment') return null;
  if (cmd === 'add_account') return 1;
  if (cmd === 'refresh_folders') return 3;
  if (cmd === 'sync_folder') return '取回 0 封（浏览器预览）';
  if (cmd === 'search') {
    // 浏览器里预览时用同一套语法的简化版，够看效果就行
    const q = String(args?.q ?? '').toLowerCase().trim();
    if (!q) return DEMO_MAILS.slice();
    return DEMO_MAILS.filter((m) => {
      const hay = `${m.subject} ${m.snippet} ${m.from_name} ${m.from_addr}`.toLowerCase();
      return q.split(/\s+/).every((tok) => {
        if (tok === 'has:attachment') return !!m.has_attachment;
        if (tok === 'is:unread') return !m.seen;
        if (tok === 'is:flagged') return !!m.flagged;
        if (tok.startsWith('from:')) return `${m.from_name} ${m.from_addr}`.toLowerCase().includes(tok.slice(5));
        if (tok.startsWith('subject:')) return String(m.subject).toLowerCase().includes(tok.slice(8));
        return hay.includes(tok);
      });
    });
  }
  if (cmd === 'mail') {
    const m = DEMO_MAILS.find((x) => x.id === Number(args?.id ?? 1)) ?? DEMO_MAILS[0];
    return {
      ...m,
      to_addrs: 'demo@example.com',
      body_html: `<div style="font:14px/1.7 'Microsoft YaHei UI',sans-serif;color:#222">
        <p>你好：</p><p>${esc(m.snippet)}</p>
        <p style="color:#888">— 本邮件由演示数据生成，仅用于界面预览。</p></div>`,
      body_text: m.snippet,
    };
  }
  if (cmd === 'mail_extra') {
    return DEMO_EXTRA[Number(args?.id)] ?? { note: '', labels: '', todo: false, todo_due: 0 };
  }
  if (cmd === 'set_note' || cmd === 'set_todo' || cmd === 'set_labels' || cmd === 'set_snooze') {
    const id = Number(args?.id);
    DEMO_EXTRA[id] = DEMO_EXTRA[id] ?? { note: '', labels: '', todo: false, todo_due: 0 };
    if (cmd === 'set_note') DEMO_EXTRA[id].note = args?.note ?? '';
    if (cmd === 'set_labels') DEMO_EXTRA[id].labels = args?.labels ?? '';
    if (cmd === 'set_todo') DEMO_EXTRA[id].todo = !!args?.todo;
    return null;
  }
  if (cmd === 'view_extra') {
    const kind = String(args?.kind ?? '');
    return DEMO_MAILS.filter((m) => (kind === 'notes' ? !!DEMO_EXTRA[m.id]?.note : !!DEMO_EXTRA[m.id]?.todo));
  }
  if (cmd === 'archive_messages' || cmd === 'move_messages') return (args?.ids ?? []).length;
  if (cmd === 'translate_mail') {
    return { text: '（浏览器预览没有联网翻译）This is a preview translation of the mail body.', target: 'en', cached: false };
  }
  if (cmd === 'speak_mail' || cmd === 'stop_speak') return null;
  if (cmd === 'export_pdf' || cmd === 'export_long_image') return 'D:\\预览\\导出文件';
  if (cmd === 'open_path') return null;
  if (cmd === 'rules_list') return [];
  if (cmd === 'save_rule') return 1;
  if (cmd === 'delete_rule' || cmd === 'toggle_rule') return null;
  if (cmd === 'run_rules_on') return [];
  if (cmd === 'get_settings') return {};
  if (cmd === 'set_settings') return null;
  if (cmd === 'sync_title') return 0;
  if (cmd === 'scan_links') {
    return [
      { url: 'https://www.aliyun.com/notice', host: 'www.aliyun.com', level: 'safe', reasons: [], cloud: '' },
      { url: 'https://bit.ly/x2', host: 'bit.ly', level: 'warn', reasons: ['短链接，点开前看不到真实目标'], cloud: '' },
    ];
  }
  if (cmd === 'dav_list') {
    return [
      { name: '割接窗口说明.txt', is_dir: false, size: 116, modified: 'Sun, 28 Dec 2026 02:00:00 GMT' },
      { name: 'OTN-环网拓扑.png', is_dir: false, size: 384219, modified: 'Sat, 27 Dec 2026 09:12:00 GMT' },
    ];
  }
  if (cmd === 'dav_quota') return { used: 1073741824, available: 3221225472, total: 4294967296 };
  if (cmd === 'dav_test') return '连接正常，目录 KikiMail/ 已就绪';
  if (cmd === 'dav_upload') return '已上传（演示）';
  if (cmd === 'dav_download') return '已保存（演示）';
  if (cmd === 'dav_delete') return null;
  if (cmd === 'attachment_path') return 'C:\\demo\\割接窗口说明.txt';
  if (cmd === 'oauth_start') {
    return {
      device_code: 'demo-device-code',
      user_code: 'K7F2-QP9M',
      verify_url: 'https://microsoft.com/devicelogin',
      expires_in: 900,
      interval: 5,
    };
  }
  if (cmd === 'oauth_poll') return { status: 'pending', email: '', refresh: '', error: '', interval: 5 };
  if (cmd === 'open_url') return null;
  return null;
}

const DEMO_EXTRA = {};


/* -------------------------------------------------------------- 聚合折叠 */
function normSubject(s) {
  return String(s || '').replace(/^((re|fw|fwd|回复|答复|转发)\s*[:：]\s*)+/i, '').trim();
}

function groupRows(rows) {
  if (state.mode === 'none') return rows.map((r) => ({ ...r, ids: [r.id] }));
  const buckets = new Map();
  for (const r of rows) {
    const key = state.mode === 'thread'
      ? normSubject(r.subject).toLowerCase()
      : (r.from_addr || r.from_name || '').toLowerCase();
    if (!buckets.has(key)) buckets.set(key, []);
    buckets.get(key).push(r);
  }
  const out = [];
  for (const list of buckets.values()) {
    list.sort((a, b) => b.date_ts - a.date_ts);
    const head = { ...list[0] };
    head.ids = list.map((r) => r.id);
    head.count = list.length;
    head.unseen = list.filter((r) => !r.seen).length;
    out.push(head);
  }
  out.sort((a, b) => b.date_ts - a.date_ts);
  return out;
}

/* ------------------------------------------------------------------ 侧栏 */
function renderSidebar() {
  const tree = $('tree');
  const groups = new Map();
  for (const f of state.folders) {
    if (!groups.has(f.account_id)) groups.set(f.account_id, []);
    groups.get(f.account_id).push(f);
  }
  const parts = [];
  for (const acc of state.accounts) {
    const folders = (groups.get(acc.id) ?? []).filter((f) => f.role !== 'all');
    const open = true;
    parts.push(`
      <button class="acc" data-acc="${acc.id}">
        <span class="dot" style="background:${esc(acc.color || '#1f6feb')}"></span>
        <span class="mail">${esc(acc.email)}</span>
        <span class="caret">${open ? '▾' : '▸'}</span>
      </button>`);
    if (open) {
      for (const f of folders) {
        parts.push(`
          <button class="folder" data-folder="${f.id}">
            <span>${esc(f.display || f.name)}</span>
            ${f.unread ? `<span class="n">${f.unread}</span>` : ''}
          </button>`);
      }
    }
  }
  tree.innerHTML = parts.join('') || '<div class="empty">还没有账号</div>';

  tree.querySelectorAll('[data-folder]').forEach((el) => {
    el.classList.toggle('on', state.scope.kind === 'folder' && Number(el.dataset.folder) === Number(state.scope.id));
    el.addEventListener('click', () => selectFolder(Number(el.dataset.folder)));
  });

  // 账号名可以拖着排顺序：拖到某条的上/下半区决定插在它前还是后，
  // 松手就把新顺序整包写给后端存进 settings，下次启动还是这个顺序。
  tree.querySelectorAll('[data-acc]').forEach((el) => {
    el.setAttribute('draggable', 'true');
    el.addEventListener('dragstart', (e) => {
      state.dragAcc = Number(el.dataset.acc);
      el.classList.add('dragging');
      if (e.dataTransfer) { e.dataTransfer.effectAllowed = 'move'; e.dataTransfer.setData('text/plain', el.dataset.acc); }
    });
    el.addEventListener('dragend', () => {
      state.dragAcc = null;
      el.classList.remove('dragging');
      tree.querySelectorAll('[data-acc]').forEach((x) => x.classList.remove('dropbefore', 'dropafter'));
    });
    el.addEventListener('dragover', (e) => {
      const from = state.dragAcc;
      if (!from || from === Number(el.dataset.acc)) return;
      e.preventDefault();
      const r = el.getBoundingClientRect();
      const after = e.clientY - r.top > r.height / 2;
      el.classList.toggle('dropafter', after);
      el.classList.toggle('dropbefore', !after);
    });
    el.addEventListener('dragleave', () => el.classList.remove('dropbefore', 'dropafter'));
    el.addEventListener('drop', async (e) => {
      e.preventDefault();
      const from = state.dragAcc ?? Number(e.dataTransfer?.getData('text/plain'));
      const to = Number(el.dataset.acc);
      el.classList.remove('dropbefore', 'dropafter');
      if (!from || from === to) return;
      const r = el.getBoundingClientRect();
      const after = e.clientY - r.top > r.height / 2;
      const order = state.accounts.map((a) => Number(a.id)).filter((id) => id !== from);
      const at = order.indexOf(to);
      order.splice(after ? at + 1 : at, 0, from);
      try {
        await api('set_account_order', { ids: order });
        await loadTree();
        $('listSub').textContent = '账号顺序已保存';
      } catch (err) {
        $('listSub').textContent = `保存顺序失败：${err}`;
      }
    });
  });
}

/* ------------------------------------------------------------------ 列表 */
function rowHtml(r, opts = {}) {
  const unread = opts.unread ?? !r.seen;
  const color = avatarColor(r.from_addr || r.from_name);
  const initial = (r.from_name || r.from_addr || '?').trim().charAt(0).toUpperCase();
  const count = opts.count ?? r.count ?? 0;
  const clip = r.has_attachment ? '<span class="clip">▤</span>' : '';
  const badge = count > 1 ? `<span class="badge">${count}</span>` : '';
  const acct = opts.showAccount ? `<span class="acct">${esc(r.account_email || '')}</span>` : '';
  return `
    <div class="row${unread ? ' unread' : ''}${opts.on ? ' on' : ''}" data-id="${r.id}">
      <div class="avatar" style="background:${color}">${esc(initial)}</div>
      <div class="lines">
        <div class="l1">
          <span class="from">${esc(r.from_name || r.from_addr)}</span>
          ${badge}${clip}
          <span class="subj">${esc(r.subject || '（无主题）')}</span>
        </div>
        <div class="l2">
          <span class="snip">${esc(r.snippet || '')}</span>
          ${acct}
          <span class="date">${fmtDate(r.date_ts)}</span>
        </div>
      </div>
    </div>`;
}

function currentRows() {
  if (state.group) {
    const byId = new Map(state.allRows.map((r) => [r.id, r]));
    const rows = state.group.ids.map((id) => byId.get(id)).filter(Boolean);
    rows.sort((a, b) => (state.group.oldFirst ? a.date_ts - b.date_ts : b.date_ts - a.date_ts));
    return rows.map((r) => ({ ...r, ids: [r.id] }));
  }
  return groupRows(state.allRows);
}

function renderList() {
  const rows = currentRows();
  const list = $('list');
  list.innerHTML = rows.map((r) => rowHtml(r, {
    on: state.current && Number(state.current.id) === Number(r.id),
    showAccount: state.scope.kind === 'view',
  })).join('') || '<div class="empty">这里没有邮件</div>';

  $('listTitle').textContent = state.group ? state.group.title : scopeTitle();
  $('listSub').textContent = state.group
    ? `${rows.length} 封`
    : (state.mode === 'none' ? `${rows.length} 封` : `${rows.length} 组 · ${state.allRows.length} 封`);

  const unseen = rows.filter((r) => !r.seen).length;
  $('listUnread').textContent = unseen ? `${unseen} 封未读` : '';

  // 二级列表专属控件的显隐
  $('btnBack').hidden = !state.group;
  $('btnOrder').hidden = !state.group;
  $('btnMore').hidden = !state.group;
  $('listbar').style.display = state.group ? 'none' : '';
  $('btnOrder').textContent = state.group?.oldFirst ? '新到旧' : '旧到新';

  list.querySelectorAll('.row').forEach((el) => {
    el.addEventListener('click', () => {
      const row = rows.find((x) => Number(x.id) === Number(el.dataset.id));
      if (row) selectRow(row);
    });
    // 右键：不动当前阅读区，只弹这一行的菜单
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      const row = rows.find((x) => Number(x.id) === Number(el.dataset.id));
      if (row) openContextMenu(e, row);
    });
  });
}

function scopeTitle() {
  if (state.scope.kind === 'folder') {
    const f = state.folders.find((x) => Number(x.id) === Number(state.scope.id));
    if (f) {
      const acc = state.accounts.find((a) => Number(a.id) === Number(f.account_id));
      return `${f.display || f.name}${acc ? ' · ' + acc.email : ''}`;
    }
  }
  const labels = {
    inbox_all: '常用收件箱', unread_all: '所有未读', flagged_all: '所有红旗', drafts_all: '所有草稿',
    notes_all: '备注邮件', todos_all: '待办邮件', recent_all: '最近查看',
  };
  return labels[state.scope.id] ?? '邮件';
}

function groupTitle(row) {
  if (state.mode === 'thread') {
    const s = normSubject(row.subject);
    if (s) return `${s} 的所有邮件`;
  }
  const name = (row.from_name || '').trim() || (row.from_addr || '').trim();
  return name ? `${name} 的所有邮件` : '这一组的所有邮件';
}

/* ------------------------------------------------------------------ 交互 */
async function loadTree() {
  const t = await api('tree');
  state.accounts = t?.accounts ?? [];
  state.folders = t?.folders ?? [];
  renderSidebar();
  const inbox = state.folders.find((f) => f.role === 'inbox') ?? state.folders[0];
  if (inbox && !state.scope.id) state.scope = { kind: 'folder', id: Number(inbox.id) };
}

async function loadRows() {
  if (!state.scope.id) { state.allRows = []; renderList(); return; }
  const q = state.q.trim();
  if (state.scope.kind === 'folder') {
    const args = { folderId: Number(state.scope.id), limit: 500 };
    // 有搜索词就不带 folderId：全库搜（跨账号跨文件夹），跟邮箱大师一样
    state.allRows = (q ? await api('search', { q, limit: 500 }) : await api('messages', args)) ?? [];
  } else {
    // 侧栏的固定视图（未读/红旗/草稿/备注/待办…）走 view / view_extra 命令，跨账号跨文件夹查
    const kind = String(state.scope.id);
    state.allRows = kind === 'notes_all' || kind === 'todos_all' || kind === 'recent_all'
      ? (await api('view_extra', { kind: kind.replace('_all', ''), limit: 500 })) ?? []
      : (await api('view', { kind, limit: 500 })) ?? [];
  }
  const accOf = new Map(state.accounts.map((a) => [Number(a.id), a.email]));
  state.allRows.forEach((r) => { r.account_email = accOf.get(Number(r.account_id)) ?? ''; });
  renderList();
  // 注意别用 selectRow：聚合模式下它会顺手打开二级列表，
  // 搜索/切文件夹时用户要的是「先看到列表」，不是被推进去。
  const first = currentRows()[0];
  if (first && !state.current) {
    state.current = first;
    renderList();
    await openMail(first.id);
  }
}

function selectFolder(id) {
  closeGroup(true);
  clearQuick();                       // 从视图切到文件夹，左侧「所有未读」这类高亮要一起收掉
  state.scope = { kind: 'folder', id };
  state.current = null;
  renderSidebar();
  loadRows();
}

function clearQuick() {
  document.querySelectorAll('.qrow').forEach((x) => x.classList.remove('on'));
}

async function selectRow(row) {
  if (!state.group && state.mode !== 'none' && (row.ids?.length ?? 0) > 1) {
    openGroup(row);
    return;
  }
  state.current = row;
  renderList();
  await openMail(row.id);
}

function openGroup(row) {
  state.group = { ids: row.ids.slice(), title: groupTitle(row), oldFirst: false, rowId: row.id };
  renderList();
  const first = currentRows()[0];
  if (first) selectRow(first);
}

function closeGroup(silent = false) {
  if (!state.group) return;
  const backId = state.group.rowId;
  state.group = null;
  // 静默退出也得把标题栏上的 ←、旧到新、⋯ 收回去，
  // 否则搜一下、切个文件夹，标题还挂在「XX 的所有邮件」上，控件也还亮着。
  renderList();
  if (silent) return;
  const back = currentRows().find((r) => Number(r.id) === Number(backId));
  if (back) {
    state.current = back;
    renderList();
  }
}

/* ------------------------------------------------------------------ 读信 */
const LANGS = [['zh-CN', '中文'], ['en', '英文'], ['ja', '日文'], ['ko', '韩文'], ['ru', '俄文']];

async function openMail(id) {
  // dark 交给后端：暗色主题下先把邮件自带的浅色底去掉，不然白底白字看不清
  const m = await api('mail', { id: Number(id), dark: !!state.dark });
  if (!m) return;
  const extra = await api('mail_extra', { id: Number(m.id) }).catch(() => null);
  state.extra = extra;

  // 点开就算读过：本地落库 + 列表里那一行立刻去掉未读态（不用等下一次刷新）
  if (!m.seen) {
    m.seen = true;
    const row = state.allRows.find((r) => Number(r.id) === Number(m.id));
    if (row) row.seen = 1;
    renderList();
    api('mark_seen', { ids: [Number(m.id)], seen: true }).catch(() => {});
    refreshTitle();
  }

  $('subject').textContent = m.subject || '（无主题）';
  const bits = [
    `${m.from_name || ''} <${m.from_addr || ''}>`,
    m.to_addrs ? `收件人 ${m.to_addrs}` : '',
    fmtDate(m.date_ts),
    m.size ? `${Math.round(m.size / 1024)} KB` : '',
  ];
  if (extra?.labels) bits.push(`标签 ${extra.labels}`);
  if (extra?.todo) bits.push('待办');
  $('meta').textContent = bits.filter(Boolean).join(' · ');

  const atts = m.has_attachment ? (await api('attachments', { messageId: Number(m.id) })) ?? [] : [];
  const speaking = state.speaking === Number(m.id);
  const buttons = [
    ['翻译', () => translateCurrent(m)],
    [speaking ? '停止朗读' : '朗读', () => toggleSpeak(m)],
    ['长截图', () => exportCurrent(m, 'image')],
    ['PDF', () => exportCurrent(m, 'pdf')],
    ['回复', () => replyMail(m)],
    ['转发', () => forwardMail(m)],
    [m.flagged ? '★ 已星标' : '☆ 星标', () => toggleFlag(m)],
    ...(m.has_attachment ? [[`附件 ${atts.length || ''}`.trim(), () => showAttachBar(atts, m)]] : []),
    ['更多 ▾', () => openMore(m)],
  ];
  const actions = $('actions');
  actions.innerHTML = '';
  for (const [label, fn] of buttons) {
    const b = document.createElement('button');
    b.textContent = label;
    b.addEventListener('click', fn);
    actions.appendChild(b);
  }

  // 备注单独挂一条，跟附件条同一套「摊开」的做法，不抢正文的地方
  const oldNote = document.getElementById('km-note');
  if (oldNote) oldNote.remove();
  if (extra?.note) {
    const box = document.createElement('div');
    box.id = 'km-note';
    box.className = 'groupbar';
    box.innerHTML = `<span class="sub">备注：${esc(extra.note)}</span>`;
    document.querySelector('.rhead').after(box);
  }

  const body = $('rbody');
  const oldTrans = document.getElementById('km-trans');
  if (oldTrans) oldTrans.remove();
  const html = m.body_html || '';
  if (html.trim()) {
    const frame = document.createElement('iframe');
    frame.setAttribute('sandbox', '');           // 邮件里的脚本一律不跑
    // 暗色下邮件自带的「浅灰小字 / 白卡片」会糊成一片看不清：跟普通版一样，
    // 只做两件事——文字统一成阅读色（链接单独用强调色），浅色底去掉。
    // 绝不整页反色：品牌色、logo、图表都保持原样。
    const darkCss = state.dark ? `
      html, body{background:transparent !important}
      .km-body, .km-body *:not(a):not(a *){color:#e6eaf2 !important}
      .km-body a, .km-body a *{color:#6aa9ff !important}
      .km-body blockquote, .km-body blockquote *{color:#aab6c8 !important}
      .km-body [bgcolor="white"], .km-body [bgcolor="#fff"], .km-body [bgcolor="#ffffff"],
      .km-body [bgcolor="#FFFFFF"], .km-body [bgcolor="#FFF"],
      .km-body [style*="background:#fff"], .km-body [style*="background:#ffffff"],
      .km-body [style*="background-color:#fff"], .km-body [style*="background-color:#ffffff"],
      .km-body [style*="background: #fff"], .km-body [style*="background-color: #fff"],
      .km-body [style*="background: #ffffff"], .km-body [style*="background-color: #ffffff"]{
        background: transparent !important}
    ` : '';
    frame.srcdoc = `<base target="_blank"><style>
      body{font:14px/1.7 "Microsoft YaHei UI",sans-serif;color:${state.dark ? '#e6eaf2' : '#222'};margin:0;background:transparent}
      /* 超宽屏上正文别拉成一整行，读起来累：限宽后居中 */
      .km-wrap{max-width:860px;margin:0 auto}
      img{max-width:100%}
      ${darkCss}
    </style><div class="km-wrap"><div class="km-body">${html}</div></div>`;
    body.innerHTML = '';
    body.appendChild(frame);
  } else {
    body.innerHTML = `<pre style="white-space:pre-wrap;font:13px/1.7 var(--font)">${esc(m.body_text || '（这封没有正文）')}</pre>`;
  }
}

/* --------------------------------------------------- 翻译：贴在正文上方一条 */
async function translateCurrent(m, lang) {
  const pick = lang ?? await askLang();
  if (pick === undefined) return;
  $('listSub').textContent = '正在翻译…';
  try {
    const tr = await api('translate_mail', { id: Number(m.id), lang: pick || '' });
    showTrans(tr);
    $('listSub').textContent = `已译成${langName(tr.target)}${tr.cached ? '（缓存）' : ''}`;
  } catch (e) {
    $('listSub').textContent = `翻译失败：${e}`;
  }
}

function langName(code) {
  return (LANGS.find(([k]) => k === code) ?? [code, code])[1];
}

function showTrans(tr) {
  const old = document.getElementById('km-trans');
  if (old) old.remove();
  const box = document.createElement('div');
  box.id = 'km-trans';
  box.innerHTML = `
    <div class="thead">
      <b>译文 · ${esc(langName(tr.target))}</b>
      <span>${tr.cached ? '本地缓存' : '刚翻的'}</span>
      <span class="grow"></span>
      <button class="tbtn" data-act="copy">复制</button>
      <button class="tbtn" data-act="hide">收起</button>
    </div>
    <div class="ttext">${esc(tr.text)}</div>`;
  box.querySelector('[data-act="copy"]').addEventListener('click', async () => {
    try {
      await navigator.clipboard.writeText(tr.text);
      $('listSub').textContent = '译文已复制';
    } catch {
      $('listSub').textContent = '复制没成功，可以手动选中的';
    }
  });
  box.querySelector('[data-act="hide"]').addEventListener('click', () => box.remove());
  document.querySelector('.rhead').after(box);
}

/* 选目标语言：留空＝自动（中英互译） */
async function askLang() {
  const items = [['自动（中文↔英文）', ''], ...LANGS.map(([k, v]) => [v, k])];
  return pick('翻译成…', items);
}

/* --------------------------------------------------------- 朗读：起/停 */
async function toggleSpeak(m) {
  try {
    if (state.speaking === Number(m.id)) {
      await api('stop_speak');
      state.speaking = null;
      $('listSub').textContent = '朗读已停止';
    } else {
      await api('speak_mail', { id: Number(m.id) });
      state.speaking = Number(m.id);
      $('listSub').textContent = '正在朗读…（再点一次停）';
    }
    await openMail(m.id);
  } catch (e) {
    $('listSub').textContent = `朗读失败：${e}`;
  }
}

/* ----------------------------------------------------- 长截图 / PDF 导出 */
async function exportCurrent(m, kind) {
  const safe = (m.subject || '邮件').replace(/[\\/:*?"<>|]/g, '').slice(0, 40);
  const ext = kind === 'pdf' ? 'pdf' : 'png';
  try {
    const dest = await invoke('plugin:dialog|save', {
      options: { defaultPath: `${safe}.${ext}`, title: kind === 'pdf' ? '导出 PDF' : '导成长图' },
    });
    if (!dest) return;
    $('listSub').textContent = kind === 'pdf' ? '正在导出 PDF…' : '正在渲染长截图…';
    const cmd = kind === 'pdf' ? 'export_pdf' : 'export_long_image';
    const out = await api(cmd, { id: Number(m.id), dest, dark: !!state.dark });
    showExportBar(out, kind);
    $('listSub').textContent = '导出好了';
  } catch (e) {
    $('listSub').textContent = `导出失败：${e}`;
  }
}

function showExportBar(path, kind) {
  const old = document.getElementById('km-exportbar');
  if (old) old.remove();
  const bar = document.createElement('div');
  bar.id = 'km-exportbar';
  bar.className = 'groupbar';
  const label = String(path).split(/[\\/]/).pop();
  bar.innerHTML = `<span class="sub">${kind === 'pdf' ? 'PDF' : '长截图'}：${esc(label)}</span>`;
  const open = document.createElement('button');
  open.textContent = '打开';
  open.addEventListener('click', async () => {
    try {
      await api('open_path', { path });
    } catch (e) {
      $('listSub').textContent = `打不开：${e}`;
    }
  });
  bar.appendChild(open);
  const head = document.getElementById('km-trans') ?? document.getElementById('km-note');
  if (head) head.after(bar); else document.querySelector('.rhead').after(bar);
}

/* --------------------------------------------------------- 更多 ▾ 的操作条 */
function openMore(m) {
  const extra = state.extra ?? { note: '', labels: '', todo: false };
  toggleGroupBar([
    ['标为未读', async () => { await api('mark_seen', { ids: [Number(m.id)], seen: false }); await loadRows(); await openMail(m.id); }],
    ['标为已读', async () => { await api('mark_seen', { ids: [Number(m.id)], seen: true }); await loadRows(); await openMail(m.id); }],
    ['归档', async () => {
      await api('archive_messages', { ids: [Number(m.id)] });
      state.current = null;
      await loadTree();
      await loadRows();
      $('listSub').textContent = '已归档';
    }],
    ['移动到…', async () => { await moveTo([Number(m.id)]); }],
    ['改标签', async () => {
      const v = await ask('标签', extra.labels || '', '多个标签用逗号隔开，留空就清掉');
      if (v === undefined) return;
      await api('set_labels', { id: Number(m.id), labels: v });
      await openMail(m.id);
      $('listSub').textContent = v ? '标签已更新' : '标签已清空';
    }],
    ['写备注', async () => {
      const v = await ask('备注', extra.note || '', '只存在本机，不写进邮件');
      if (v === undefined) return;
      await api('set_note', { id: Number(m.id), note: v });
      await openMail(m.id);
      $('listSub').textContent = v ? '备注已保存' : '备注已清空';
    }],
    [extra.todo ? '移出待办' : '加入待办', async () => {
      await api('set_todo', { id: Number(m.id), todo: !extra.todo });
      await openMail(m.id);
      $('listSub').textContent = extra.todo ? '已移出待办' : '已加入待办';
    }],
    ['稍后处理 1 小时', async () => {
      const until = Math.floor(Date.now() / 1000) + 3600;
      await api('set_snooze', { id: Number(m.id), until });
      $('listSub').textContent = '一小时后提醒（到点回到收件箱）';
    }],
    ['检测链接', () => scanLinks(m)],
  ]);
}

/* 移动到某个文件夹：先选账号里的文件夹 */
async function moveTo(ids) {
  const accId = Number(state.current?.account_id ?? 0);
  const list = state.folders.filter((f) => !accId || Number(f.account_id) === accId);
  if (!list.length) { $('listSub').textContent = '这个账号还没有别的文件夹'; return; }
  const items = list.map((f) => [`${f.display || f.name} · ${state.accounts.find((a) => Number(a.id) === Number(f.account_id))?.email ?? ''}`, Number(f.id)]);
  const fid = await pick('移动到…', items);
  if (fid === undefined) return;
  try {
    await api('move_messages', { ids, folder_id: Number(fid) });
    await loadTree();
    await loadRows();
    $('listSub').textContent = '已移动';
  } catch (e) {
    $('listSub').textContent = `移动失败：${e}`;
  }
}

/* ------------------------------------------------- 通用输入层 / 选择层 */
const askState = { resolve: null };
const pickState = { resolve: null };

function ask(title, value, hint) {
  return new Promise((resolve) => {
    askState.resolve = resolve;
    $('askTitle').textContent = title;
    $('askText').value = value ?? '';
    $('askHint').textContent = hint ?? '';
    $('askDlg').hidden = false;
    setTimeout(() => $('askText').focus(), 30);
  });
}

function askDone(value) {
  $('askDlg').hidden = true;
  const r = askState.resolve;
  askState.resolve = null;
  if (r) r(value);
}

function pick(title, items) {
  return new Promise((resolve) => {
    pickState.resolve = resolve;
    $('pickTitle').textContent = title;
    const box = $('pickList');
    box.innerHTML = '';
    for (const [label, val] of items) {
      const b = document.createElement('button');
      b.innerHTML = `<span>${esc(label)}</span>`;
      b.addEventListener('click', () => pickDone(val));
      box.appendChild(b);
    }
    $('pickDlg').hidden = false;
  });
}

function pickDone(value) {
  $('pickDlg').hidden = true;
  const r = pickState.resolve;
  pickState.resolve = null;
  if (r) r(value);
}

/* ------------------------------------------------------- 链接安全检测 */
async function scanLinks(m) {
  const text = `${m.body_html || ''}\n${m.body_text || ''}`;
  $('listSub').textContent = '正在检测链接…';
  try {
    const rows = (await api('scan_links', { text })) ?? [];
    if (!rows.length) {
      $('listSub').textContent = '这封邮件里没有链接';
      return;
    }
    const bad = rows.filter((r) => r.level === 'risk' || r.level === 'warn');
    showVerdicts(rows);
    $('listSub').textContent = bad.length
      ? `${rows.length} 个链接，${bad.length} 个需要注意`
      : `${rows.length} 个链接，本地规则没发现问题`;
  } catch (e) {
    $('listSub').textContent = `检测失败：${e}`;
  }
}

function showVerdicts(rows) {
  const old = document.getElementById('km-links');
  if (old) old.remove();
  const bar = document.createElement('div');
  bar.id = 'km-links';
  bar.className = 'groupbar linkbar';
  for (const r of rows) {
    const item = document.createElement('span');
    item.className = `lnk ${r.level}`;
    const label = { risk: '有风险', warn: '可疑', safe: '未见异常', unknown: '未检测' }[r.level] ?? r.level;
    const why = [...r.reasons];
    if (r.cloud) why.push(r.cloud);
    item.textContent = `${label} · ${r.host || r.url}`;
    item.title = `${r.url}\n${why.join('\n') || '没有备注'}`;
    bar.appendChild(item);
  }
  const head = document.getElementById('km-note') ?? document.getElementById('km-trans');
  if (head) head.after(bar); else document.querySelector('.rhead').after(bar);
}

/* ------------------------------------------------------------------ 设置 */
const SET_KEYS = {
  theme: 'sTheme', sync_limit: 'sLimit', sync_on_start: 'sSyncStart',
  close_to_tray: 'sCloseTray', proxy_url: 'sProxy', urlsafe_enabled: 'sUrlSafe',
  vt_key: 'sVt', boce_key: 'sBoce',
  webdav_url: 'sDavUrl', webdav_user: 'sDavUser', webdav_pass: 'sDavPass', webdav_folder: 'sDavFolder',
};

async function openSettings() {
  let s = {};
  try {
    s = (await api('get_settings')) ?? {};
  } catch (e) {
    $('sStatus').textContent = `读设置失败：${e}`;
  }
  state.settings = s;
  $('sTheme').value = s.theme ?? 'system';
  $('sLimit').value = s.sync_limit ?? '50';
  $('sSyncStart').checked = s.sync_on_start === '1';
  $('sCloseTray').checked = s.close_to_tray === '1';
  $('sNotifyNew').checked = s.notify_new_mail !== '0';
  $('sProxy').value = s.proxy_url ?? '';
  $('sUrlSafe').checked = s.urlsafe_enabled !== '0';
  $('sVt').value = s.vt_key ?? '';
  $('sBoce').value = s.boce_key ?? '';
  $('sDavUrl').value = s.webdav_url ?? '';
  $('sDavUser').value = s.webdav_user ?? '';
  $('sDavPass').value = s.webdav_pass ?? '';
  $('sDavFolder').value = s.webdav_folder ?? 'KikiMail';
  $('sStatus').textContent = '所有设置只存在本机。';
  $('setDlg').hidden = false;
}

function closeSettings() {
  $('setDlg').hidden = true;
}

async function saveSettings() {
  const values = {
    theme: $('sTheme').value,
    sync_limit: $('sLimit').value.trim() || '50',
    sync_on_start: $('sSyncStart').checked ? '1' : '0',
    close_to_tray: $('sCloseTray').checked ? '1' : '0',
    notify_new_mail: $('sNotifyNew').checked ? '1' : '0',
    proxy_url: $('sProxy').value.trim(),
    urlsafe_enabled: $('sUrlSafe').checked ? '1' : '0',
    vt_key: $('sVt').value.trim(),
    boce_key: $('sBoce').value.trim(),
    webdav_url: $('sDavUrl').value.trim(),
    webdav_user: $('sDavUser').value.trim(),
    webdav_pass: $('sDavPass').value,
    webdav_folder: $('sDavFolder').value.trim() || 'KikiMail',
  };
  $('sStatus').textContent = '正在保存…';
  try {
    await api('set_settings', { values });
    state.settings = { ...(state.settings ?? {}), ...values };
    applyThemeFromSettings();
    $('sStatus').textContent = '已保存';
    setTimeout(closeSettings, 500);
  } catch (e) {
    $('sStatus').textContent = `保存失败：${e}`;
  }
}

function applyThemeFromSettings() {
  const pref = state.settings?.theme ?? 'system';
  state.dark = pref === 'dark' ||
    (pref === 'system' && (window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false));
  applyTheme();
}

/* ------------------------------------------------------------ 云附件（WebDAV） */

/// 用设置窗口里「当前填的」值去连一下，顺便把目录建出来；成功就回写设置
async function testDav() {
  const base = $('sDavUrl').value.trim();
  if (!base) {
    $('sDavStatus').textContent = '先填服务器地址';
    return;
  }
  $('sDavStatus').textContent = '正在连…';
  try {
    const msg = await api('dav_test', {
      base,
      user: $('sDavUser').value.trim(),
      pass: $('sDavPass').value,
      folder: $('sDavFolder').value.trim() || 'KikiMail',
    });
    $('sDavStatus').textContent = msg;
    $('sDavStatus').style.color = 'var(--ok, #2ea44f)';
  } catch (e) {
    $('sDavStatus').textContent = String(e);
    $('sDavStatus').style.color = '#d64545';
  }
}

async function openDav() {
  $('davDlg').hidden = false;
  $('davStatus').textContent = '正在列目录…';
  $('davList').innerHTML = '<div class="sub">正在列目录…</div>';
  $('davQuota').textContent = '';
  // 配额是加分项，服务器不给就算了，不挡列目录
  api('dav_quota')
    .then((q) => {
      $('davQuota').textContent = q && q.total ? `已用 ${fmtSize(q.used)} / 共 ${fmtSize(q.total)}` : '';
    })
    .catch(() => { $('davQuota').textContent = ''; });
  try {
    const list = (await api('dav_list')) ?? [];
    renderDav(list);
    $('davStatus').textContent = list.length ? `${list.length} 个文件` : '目录是空的，可以先「传本地文件」';
  } catch (e) {
    $('davList').innerHTML = `<div class="sub">${esc(String(e))}</div>`;
    $('davStatus').textContent = '列目录失败';
  }
}

function renderDav(list) {
  if (!list.length) {
    $('davList').innerHTML = '<div class="sub">目录是空的。</div>';
    return;
  }
  $('davList').innerHTML = list
    .map(
      (f) => `<div class="davrow" data-name="${esc(f.name)}">
        <span class="ico">${f.is_dir ? '▸' : '▤'}</span>
        <span class="nm" title="${esc(f.name)}">${esc(f.name)}</span>
        <span class="sz">${f.is_dir ? '目录' : fmtSize(f.size)}</span>
        <span class="dt">${esc(davDate(f.modified))}</span>
        <button class="ghost" data-act="dl" ${f.is_dir ? 'disabled' : ''}>下载</button>
        <button class="ghost danger" data-act="del" ${f.is_dir ? 'disabled' : ''}>删除</button>
      </div>`,
    )
    .join('');
}

async function davDownload(name) {
  let save = null;
  try {
    save = await invoke('plugin:dialog|save', { options: { defaultPath: name, title: '保存云附件' } });
  } catch (e) {
    $('davStatus').textContent = `选保存位置失败：${e}`;
    return;
  }
  if (!save) return;
  $('davStatus').textContent = '正在下载…';
  try {
    const msg = await api('dav_download', { name, saveTo: save });
    $('davStatus').textContent = msg;
  } catch (e) {
    $('davStatus').textContent = String(e);
  }
}

/// WebDAV 的 getlastmodified 是 RFC1123（Sun, 28 Dec 2026 02:00:00 GMT），只留日期
function davDate(s) {
  if (!s) return '';
  const d = new Date(s);
  if (Number.isNaN(d.getTime())) return s;
  return `${d.getMonth() + 1}-${String(d.getDate()).padStart(2, '0')}`;
}

async function davDelete(name) {
  if (!(await ask('删除云附件', `确定把 ${name} 从服务器上删掉？`, '删了找不回来。'))) return;
  try {
    await api('dav_delete', { name });
    $('davStatus').textContent = `已删除 ${name}`;
    openDav();
  } catch (e) {
    $('davStatus').textContent = String(e);
  }
}

/// 传本地文件上去（也用于把邮件附件推到云端）
async function davUploadFile(path, name) {
  $('davStatus').textContent = '正在上传…';
  try {
    const msg = await api('dav_upload', { localPath: path, name: name ?? null });
    $('davStatus').textContent = msg;
    if (!$('davDlg').hidden) openDav();
  } catch (e) {
    $('davStatus').textContent = String(e);
    if ($('davDlg').hidden) await ask('上传失败', String(e), '');
  }
}

/* --------------------------------------------------------- 验证码气泡 */
let codeNow = null;

function showCode(hit) {
  if (!hit) return;
  // 同一封邮件只弹一次，别每次启动都糊一遍
  try {
    const done = JSON.parse(localStorage.getItem('km-codes-shown') || '[]');
    if (done.includes(hit.message_id)) return;
    done.push(hit.message_id);
    localStorage.setItem('km-codes-shown', JSON.stringify(done.slice(-60)));
  } catch { /* 存不下就算了 */ }
  codeNow = hit;
  $('cpCode').textContent = hit.code;
  $('cpMeta').textContent = `${hit.from_name || ''} · ${hit.subject || ''}`;
  $('codePop').hidden = false;
  // 12 秒没人理就自己收起来，别一直压着右下角
  clearTimeout(showCode.timer);
  showCode.timer = setTimeout(() => { $('codePop').hidden = true; }, 12000);
}

async function copyCode() {
  if (!codeNow) return;
  try {
    await navigator.clipboard.writeText(codeNow.code);
    $('cpCopy').textContent = '已复制';
    setTimeout(() => { $('cpCopy').textContent = '复制验证码'; }, 1500);
  } catch {
    $('cpCopy').textContent = '复制失败，手选一下';
  }
}

function refreshTitle() {
  api('sync_title').catch(() => {});
}

/* ------------------------------------------------------------- 快捷键 */
function bindShortcuts() {
  document.addEventListener('keydown', (e) => {
    const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target?.tagName);
    const ctrl = e.ctrlKey || e.metaKey;

    if (ctrl && e.key.toLowerCase() === 'n') { e.preventDefault(); openCompose(); return; }
    if (ctrl && e.key.toLowerCase() === 'r') { e.preventDefault(); $('btnSync').click(); return; }
    if (ctrl && e.key.toLowerCase() === 'f') { e.preventDefault(); $('search').focus(); $('search').select(); return; }
    if (ctrl && e.key.toLowerCase() === 'd') { e.preventDefault(); $('btnCompose') && toggleTheme(); return; }
    if (ctrl && e.key === ',') { e.preventDefault(); openSettings(); return; }
    if (ctrl && e.key.toLowerCase() === 'q') { e.preventDefault(); $('quickReply').focus(); return; }
    if (inInput) return;

    if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); stepRow(1); return; }
    if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); stepRow(-1); return; }
    if (e.key === 'Enter') { e.preventDefault(); const r = currentRows()[0]; if (r) selectRow(r); }
  });
}

function stepRow(delta) {
  const rows = currentRows();
  if (!rows.length) return;
  const cur = state.current ? rows.findIndex((r) => Number(r.id) === Number(state.current.id)) : -1;
  const next = Math.max(0, Math.min(rows.length - 1, cur + delta));
  const row = rows[next];
  if (row) selectRow(row);
}

function toggleTheme() {
  state.dark = !state.dark;
  applyTheme();
}



/* --------------------------------------------------------------- 小菜单 */
/* 列表某一行上右键：弹出这一行能干的事（打开、已读、星标、移动、归档、删除、翻译、导出…）。
   网易邮箱大师、普通版都是这么用的。 */
function hideCtxMenu() {
  const m = $('ctxMenu');
  if (m) { m.hidden = true; m.innerHTML = ''; }
}

function showCtxMenu(ev, items, headText) {
  const m = $('ctxMenu');
  m.innerHTML = '';
  if (headText) {
    const h = document.createElement('div');
    h.className = 'ctxhead';
    h.textContent = headText;
    m.appendChild(h);
  }
  for (const it of items) {
    if (it === '-') {
      const s = document.createElement('div');
      s.className = 'ctxsep';
      m.appendChild(s);
      continue;
    }
    const [label, fn, cls] = it;
    const b = document.createElement('button');
    b.textContent = label;
    if (cls) b.className = cls;
    b.addEventListener('click', () => { hideCtxMenu(); fn(); });
    m.appendChild(b);
  }
  m.hidden = false;
  // 先量再贴边：右键点在右下角的时候菜单也不会跑出窗口
  const w = m.offsetWidth;
  const h = m.offsetHeight;
  let x = ev.clientX;
  let y = ev.clientY;
  if (x + w > window.innerWidth - 8) x = window.innerWidth - w - 8;
  if (y + h > window.innerHeight - 8) y = window.innerHeight - h - 8;
  m.style.left = `${Math.max(8, x)}px`;
  m.style.top = `${Math.max(8, y)}px`;
}

function openContextMenu(ev, row) {
  const ids = (row.ids && row.ids.length ? row.ids : [row.id]).map(Number);
  const many = ids.length > 1;
  const after = async (fn) => { await fn(); await loadTree(); await loadRows(); };
  const items = [];
  if (many) {
    items.push(['展开这一组', () => {
      const cur = currentRows().find((x) => Number(x.id) === Number(row.id));
      if (cur) openGroup(cur);
    }]);
  }
  items.push([row.seen ? '标为未读' : '标为已读', async () => {
    await markMany(ids, !row.seen);
    refreshTitle();
  }]);
  items.push([row.flagged ? '取消星标' : '加星标', async () => {
    try {
      await api('set_flagged', { ids, flagged: !row.flagged });
      ids.forEach((id) => { const r = state.allRows.find((x) => Number(x.id) === id); if (r) r.flagged = row.flagged ? 0 : 1; });
      renderList();
    } catch (e) { $('listSub').textContent = `星标失败：${e}`; }
  }]);
  items.push('-');
  items.push(['移动到…', async () => { await moveTo(ids); }]);
  items.push(['归档', async () => {
    try {
      await api('archive_messages', { ids });
      state.current = null;
      await after(() => {});
      $('listSub').textContent = `已归档 ${ids.length} 封`;
    } catch (e) { $('listSub').textContent = `归档失败：${e}`; }
  }]);
  items.push(['删除', async () => {
    const tip = many
      ? `删除这一组里的 ${ids.length} 封邮件？本地直接删掉，之后再收取也不会拉回来。`
      : '删除这封邮件？本地直接删掉，之后再收取也不会拉回来。';
    if (!window.confirm(tip)) return;
    try {
      const done = await api('delete_messages', { ids });
      if (state.current && ids.includes(Number(state.current.id))) state.current = null;
      if (state.group) state.group.ids = state.group.ids.filter((x) => !ids.includes(Number(x)));
      await after(() => {});
      $('listSub').textContent = `已删除 ${done} 封`;
    } catch (e) { $('listSub').textContent = `删除失败：${e}`; }
  }, 'danger']);
  items.push('-');
  items.push(['翻译', async () => { await selectRow(row); await translateCurrent(row); }]);
  items.push(['朗读', async () => { await selectRow(row); await toggleSpeak(row); }]);
  items.push(['长截图', async () => { await selectRow(row); await exportCurrent(row, 'image'); }]);
  items.push(['导出 PDF', async () => { await selectRow(row); await exportCurrent(row, 'pdf'); }]);
  items.push('-');
  items.push([many ? '复制这一组的主题' : '复制主题', async () => {
    try {
      await navigator.clipboard.writeText(String(row.subject || ''));
      $('listSub').textContent = '主题已复制';
    } catch { $('listSub').textContent = '复制没成功，可以手动选中'; }
  }]);
  const head = many ? `${row.from_name || row.from_addr} · ${ids.length} 封` : (row.subject || '（无主题）');
  showCtxMenu(ev, items, head);
}

/* 标题行 ⋯：在列表头下面摊开一条操作条。
   之前试过浮层（fixed / absolute 都试了），WebView2 里那块区域合成得不对、底色总是反的，
   摊成一条既躲开这个坑，也比浮层好点——不用点两次。 */
function toggleGroupBar(items) {
  const old = document.getElementById('km-groupbar');
  if (old) { old.remove(); return; }
  const head = document.querySelector('.listhead');
  const bar = document.createElement('div');
  bar.id = 'km-groupbar';
  bar.className = 'groupbar';
  for (const [label, fn] of items) {
    const b = document.createElement('button');
    b.textContent = label;
    b.addEventListener('click', () => { bar.remove(); fn(); });
    bar.appendChild(b);
  }
  head.after(bar);
}

/* 批量改已读状态：先动本地、再落库，失败就把提示挂在列表副标题上 */
async function markMany(ids, seen) {
  ids.forEach((id) => {
    const r = state.allRows.find((x) => x.id === id);
    if (r) r.seen = seen ? 1 : 0;
  });
  renderList();
  try {
    await api('mark_seen', { ids, seen });
  } catch (e) {
    $('listSub').textContent = `标记失败：${e}`;
  }
}

/* 附件：在标题栏下面摊开一条，每个附件「打开 / 另存」，跟 ⋯ 的批量条同一套做法 */
function showAttachBar(list, m) {
  const old = document.getElementById('km-attachbar');
  if (old) { old.remove(); return; }
  if (!list.length) {
    $('listSub').textContent = '这封邮件没抓到附件本体';
    return;
  }
  const bar = document.createElement('div');
  bar.id = 'km-attachbar';
  bar.className = 'groupbar attbar';
  for (const a of list) {
    const box = document.createElement('span');
    box.className = 'att';
    box.innerHTML = `<span class="aname">▤ ${esc(a.name)}</span><span class="asize">${fmtSize(a.size)}</span>`;
    const open = document.createElement('button');
    open.textContent = '打开';
    open.addEventListener('click', async () => {
      try {
        await api('open_attachment', { id: Number(a.id) });
      } catch (e) {
        $('listSub').textContent = `打开失败：${e}`;
      }
    });
    const save = document.createElement('button');
    save.textContent = '另存';
    save.addEventListener('click', async () => {
      try {
        const dest = await invoke('plugin:dialog|save', {
          options: { defaultPath: a.name, title: '另存附件' },
        });
        if (!dest) return;
        await api('save_attachment', { id: Number(a.id), dest });
        $('listSub').textContent = '已另存';
      } catch (e) {
        $('listSub').textContent = `另存失败：${e}`;
      }
    });
    const up = document.createElement('button');
    up.textContent = '传云';
    up.title = '上传到云附件（WebDAV）';
    up.addEventListener('click', async () => {
      // 附件在本机有落盘副本，直接把它推上去；没配 WebDAV 会报错提示去设置
      try {
        const path = await api('attachment_path', { id: Number(a.id) });
        if (!path) throw new Error('这个附件还没落盘，先点一下「打开」再传');
        await davUploadFile(path, a.name);
      } catch (e) {
        $('listSub').textContent = `传云失败：${e}`;
      }
    });
    box.append(open, save, up);
    bar.appendChild(box);
  }
  document.querySelector('.rhead').after(bar);
  void m;
}

function fmtSize(n) {
  const v = Number(n) || 0;
  if (v < 1024) return `${v} B`;
  if (v < 1024 * 1024) return `${(v / 1024).toFixed(1)} KB`;
  return `${(v / 1024 / 1024).toFixed(2)} MB`;
}

/* 批量删除：本地删行 + 写墓碑（下一轮同步不会又把它们拉回来） */
async function deleteMany(ids) {
  if (!ids.length) return;
  const n = ids.length;
  if (!window.confirm(`删除这 ${n} 封邮件？本地会直接删掉，之后收取也不会再拉回来。`)) return;
  try {
    const done = await api('delete_messages', { ids });
    state.allRows = state.allRows.filter((r) => !ids.includes(r.id));
    if (state.current && ids.includes(Number(state.current.id))) state.current = null;
    closeGroup(true);
    renderList();
    $('listSub').textContent = `已删除 ${done} 封`;
    await loadRows();
  } catch (e) {
    $('listSub').textContent = `删除失败：${e}`;
  }
}

/* --------------------------------------------------------------- 写信 */
const compose = { files: [], replyTo: null };

function splitAddrs(s) {
  return String(s || '')
    .split(/[,;，；\s]+/)
    .map((x) => x.trim())
    .filter((x) => x.includes('@'));
}

function textToHtml(text) {
  // 纯文本按空行分段，行内换行用 <br>，不丢排版
  const paras = String(text).split(/\n{2,}/).map((p) => `<p>${esc(p).replace(/\n/g, '<br>')}</p>`);
  return `<div style="font:14px/1.7 'Microsoft YaHei UI',sans-serif">${paras.join('')}</div>`;
}

function openCompose(init = {}) {
  compose.files = [];
  $('cTitle').textContent = init.title || '写邮件';
  const sel = $('cFrom');
  sel.innerHTML = state.accounts
    .map((a) => `<option value="${a.id}">${esc(a.email)}</option>`)
    .join('');
  if (init.accountId) sel.value = String(init.accountId);
  $('cTo').value = init.to || '';
  $('cCc').value = init.cc || '';
  $('cSubject').value = init.subject || '';
  $('cBody').value = init.body || '';
  $('cStatus').textContent = '';
  $('cFiles').textContent = '';
  compose.replyTo = init.replyTo || null;
  $('compose').hidden = false;
  setTimeout(() => (init.to ? $('cSubject') : $('cTo')).focus(), 30);
}

function closeCompose() {
  $('compose').hidden = true;
  compose.files = [];
  compose.replyTo = null;
}

async function pickAttachments() {
  if (!invoke) {
    $('cStatus').textContent = '浏览器预览模式不能选附件';
    return;
  }
  try {
    const r = await invoke('plugin:dialog|open', {
      options: { multiple: true, title: '选择附件', directory: false },
    });
    const list = Array.isArray(r) ? r : (r ? [r] : []);
    for (const p of list) if (!compose.files.includes(p)) compose.files.push(p);
    $('cFiles').textContent = compose.files.length
      ? `附件 ${compose.files.length} 个：` + compose.files.map((p) => p.split(/[\\/]/).pop()).join('、')
      : '';
  } catch (e) {
    $('cStatus').textContent = `选文件失败：${e}`;
  }
}

async function sendCompose() {
  const accountId = Number($('cFrom').value);
  const to = splitAddrs($('cTo').value);
  const cc = splitAddrs($('cCc').value);
  const subject = $('cSubject').value.trim();
  const raw = $('cBody').value;

  if (!accountId) { $('cStatus').textContent = '先选一个发件邮箱'; return; }
  if (!to.length) { $('cStatus').textContent = '收件人地址不对'; return; }
  if (!subject) { $('cStatus').textContent = '主题不能空'; return; }

  // 写了标签就当 HTML 发，纯文字就按段落转一次，两边都带上
  const isHtml = /<\/?[a-z][\s\S]*>/i.test(raw);
  const bodyHtml = isHtml ? raw : textToHtml(raw);
  const bodyText = isHtml ? raw.replace(/<[^>]+>/g, '') : raw;

  $('cSend').disabled = true;
  $('cStatus').textContent = '正在发送…';
  try {
    await api('send_mail', {
      args: {
        account_id: accountId, to, cc, subject, body_text: bodyText,
        body_html: bodyHtml, attachments: compose.files.slice(),
      },
    });
    $('cStatus').textContent = '已发送';
    closeCompose();
    $('listSub').textContent = '已发送';
  } catch (e) {
    // 服务器原话直接摆出来（554/535 这类错误码对着提示才好排查）
    $('cStatus').textContent = `发送失败：${e}`;
  } finally {
    $('cSend').disabled = false;
  }
}

/* 读信页的 回复 / 转发 / 星标 */
function replyMail(m) {
  openCompose({
    title: '回复',
    accountId: m.account_id,
    to: m.from_addr || '',
    subject: `Re: ${normSubject(m.subject)}`,
    // 引一段原信，前面留空行给用户写话
    body: `\n\n—— 原邮件 ——\n发件人：${m.from_name || ''} <${m.from_addr || ''}>\n时间：${fmtDate(m.date_ts)}\n\n${m.body_text || ''}`,
    replyTo: m.id,
  });
  // 光标放到最前面，别让用户从引用末尾往上敲
  setTimeout(() => {
    const b = $('cBody');
    b.focus();
    b.setSelectionRange(0, 0);
  }, 60);
}

function forwardMail(m) {
  openCompose({
    title: '转发',
    accountId: m.account_id,
    subject: `Fwd: ${normSubject(m.subject)}`,
    body: `\n\n—— 转发的邮件 ——\n发件人：${m.from_name || ''} <${m.from_addr || ''}>\n时间：${fmtDate(m.date_ts)}\n\n${m.body_text || ''}`,
  });
  setTimeout(() => {
    const b = $('cBody');
    b.focus();
    b.setSelectionRange(0, 0);
  }, 60);
}

async function toggleFlag(m) {
  const next = !m.flagged;
  try {
    await api('set_flagged', { ids: [m.id], flagged: next });
    const row = state.allRows.find((r) => Number(r.id) === Number(m.id));
    if (row) row.flagged = next ? 1 : 0;
    state.current = { ...(state.current || {}), flagged: next ? 1 : 0 };
    renderList();
    await openMail(m.id);
    $('listSub').textContent = next ? '已加星标' : '已取消星标';
  } catch (e) {
    $('listSub').textContent = `星标失败：${e}`;
  }
}

/* ------------------------------------------------------------- 添加账号 */
function openAcct() {
  ['aEmail', 'aSecret', 'aName', 'aImapHost', 'aImapPort', 'aSmtpHost', 'aSmtpPort'].forEach((id) => {
    $(id).value = '';
  });
  // OAuth 授权状态每次重开都清干净，免得带着上一位的 refresh_token 存错账号
  state.oauthRefresh = null;
  $('aSecret').disabled = false;
  $('aSecret').placeholder = 'QQ/163 用授权码，Gmail 用应用专用密码';
  $('aOauthBox').hidden = true;
  $('aOauth').disabled = false;
  $('aOauth').textContent = '用微软账号登录（live.com / outlook）';
  $('aSave').disabled = false;
  $('aStatus').textContent = '';
  $('aStatus').dataset.acc = '';
  $('acctDlg').hidden = false;
  setTimeout(() => $('aEmail').focus(), 30);
}

function closeAcct() {
  $('acctDlg').hidden = true;
}

/* ------------------------------------------------------------ 微软 OAuth（设备码） */

/// 点「用微软账号登录」：要码 → 打开浏览器 → 每几秒问一次，拿到就把邮箱填好
async function startOauth() {
  $('aOauth').disabled = true;
  $('aStatus').textContent = '正在向微软要设备码…';
  try {
    const dc = await api('oauth_start');
    $('aOauthBox').hidden = false;
    $('aOauthCode').textContent = dc.user_code;
    $('aOauthUrl').textContent = dc.verify_url;
    $('aOauthMsg').textContent = '等待你在浏览器里输入这串码并同意授权…';
    $('aStatus').textContent = '';
    api('open_url', { url: dc.verify_url }).catch(() => {
      $('aOauthMsg').textContent = '浏览器没打开，手动访问下面的地址输码也行。';
    });
    pollOauth(dc);
  } catch (e) {
    $('aStatus').textContent = `拿设备码失败：${e}`;
    $('aOauth').disabled = false;
  }
}

function pollOauth(dc) {
  let interval = Math.max(3, dc.interval || 5) * 1000;
  const deadline = Date.now() + Math.max(60, dc.expires_in || 900) * 1000;
  const tick = async () => {
    if (Date.now() > deadline) {
      $('aOauthMsg').textContent = '这串码过期了，再点一次「用微软账号登录」';
      $('aOauth').disabled = false;
      return;
    }
    let r = null;
    try {
      r = await api('oauth_poll', { deviceCode: dc.device_code });
    } catch (e) {
      $('aOauthMsg').textContent = `查询授权状态失败：${e}`;
    }
    if (r?.status === 'done') {
      state.oauthRefresh = r.refresh;
      if (r.email) $('aEmail').value = r.email;
      $('aOauthBox').hidden = true;
      $('aSecret').value = '';
      $('aSecret').disabled = true;
      $('aSecret').placeholder = '已用微软账号授权，不需要密码';
      $('aStatus').textContent = `已授权：${r.email || '微软账号'}，点「保存并收取」即可`;
      $('aOauth').disabled = false;
      $('aOauth').textContent = '重新授权';
      return;
    }
    if (r?.status === 'failed') {
      $('aOauthMsg').textContent = `授权失败：${r.error}`;
      $('aOauth').disabled = false;
      return;
    }
    if (r?.interval) interval = r.interval * 1000;
    setTimeout(tick, interval);
  };
  setTimeout(tick, interval);
}

async function saveAcct() {
  const email = $('aEmail').value.trim();
  const secret = $('aSecret').value;
  const oauthRefresh = state.oauthRefresh ?? null;
  if (!email.includes('@')) { $('aStatus').textContent = '邮箱地址不对'; return; }
  if (!secret.trim() && !oauthRefresh) {
    $('aStatus').textContent = '密码/授权码不能空；或者点上面的「用微软账号登录」';
    return;
  }

  const toPort = (v) => (v.trim() ? Number(v.trim()) : null);
  $('aSave').disabled = true;
  $('aStatus').textContent = '正在保存…';
  try {
    const id = await api('add_account', {
      email,
      secret: oauthRefresh ? '' : secret,
      displayName: $('aName').value.trim() || null,
      imapHost: $('aImapHost').value.trim() || null,
      imapPort: toPort($('aImapPort').value),
      smtpHost: $('aSmtpHost').value.trim() || null,
      smtpPort: toPort($('aSmtpPort').value),
      oauthRefresh,
    });
    $('aStatus').textContent = '账号已保存，正在列文件夹…';
    await loadTree();
    try {
      const n = await api('refresh_folders', { accountId: Number(id) });
      $('aStatus').textContent = `已连上服务器，${n} 个文件夹，正在收信…`;
      const inbox = state.folders.find((f) => Number(f.account_id) === Number(id) && f.role === 'inbox');
      if (inbox) {
        state.scope = { kind: 'folder', id: Number(inbox.id) };
        state.current = null;
        renderSidebar();
        await loadRows();
        const r = await api('sync_folder', { folderId: Number(inbox.id) });
        $('listSub').textContent = r ? `同步：${r}` : '';
        await loadRows();
      }
      closeAcct();
    } catch (e) {
      // 账号已经进库了，只是连服务器失败：留在对话框里把原因说清楚
      $('aStatus').textContent = `账号已保存，但连服务器失败：${e}`;
    }
  } catch (e) {
    $('aStatus').textContent = `保存失败：${e}`;
  } finally {
    $('aSave').disabled = false;
  }
}

/* 存草稿：留在本地草稿箱，关窗后还能在侧栏「所有草稿」里找回来 */
async function saveDraft() {
  const accountId = Number($('cFrom').value);
  if (!accountId) { $('cStatus').textContent = '先选一个发件邮箱'; return; }
  const raw = $('cBody').value;
  const isHtml = /<\/?[a-z][\s\S]*>/i.test(raw);
  $('cStatus').textContent = '正在存草稿…';
  try {
    await api('save_draft', {
      accountId,
      to: splitAddrs($('cTo').value),
      cc: splitAddrs($('cCc').value),
      subject: $('cSubject').value.trim(),
      bodyText: isHtml ? raw.replace(/<[^>]+>/g, '') : raw,
      bodyHtml: isHtml ? raw : textToHtml(raw),
    });
    $('cStatus').textContent = '草稿已存到草稿箱';
    await loadTree();
  } catch (e) {
    $('cStatus').textContent = `存草稿失败：${e}`;
  }
}

/* ------------------------------------------------------------------ 主题 */
function applyTheme() {
  document.body.classList.toggle('dark', state.dark);
  document.body.classList.toggle('light', !state.dark);
}

/* ------------------------------------------------------------------ 规则 */
const RULE_FIELDS = [
  ['from', '发件人'], ['to', '收件人'], ['subject', '主题'], ['snippet', '正文摘要'],
  ['account', '收件账号'], ['has_attachment', '带附件'], ['size', '大小(KB)'],
];
const RULE_OPS = [
  ['contains', '包含'], ['not_contains', '不包含'], ['equals', '等于'], ['startswith', '开头是'],
  ['endswith', '结尾是'], ['regex', '正则匹配'], ['gt', '大于'], ['lt', '小于'],
];
const RULE_ACTS = [
  ['mark_read', '标为已读'], ['mark_unread', '标为未读'], ['star', '加星标'], ['unstar', '取消星标'],
  ['label', '加标签'], ['move', '移动到文件夹'], ['junk', '标记为垃圾邮件'], ['delete', '删除'],
  ['notify', '弹出提醒'],
];

function fillSelect(sel, items) {
  sel.innerHTML = items.map(([v, t]) => `<option value="${v}">${t}</option>`).join('');
}

function openRules() {
  fillSelect($('rField'), RULE_FIELDS);
  fillSelect($('rOp'), RULE_OPS);
  fillSelect($('rAct'), RULE_ACTS);
  $('rName').value = '';
  $('rValue').value = '';
  $('rActValue').value = '';
  $('rStatus').textContent = '';
  $('rulesDlg').hidden = false;
  loadRules();
}

function closeRules() {
  $('rulesDlg').hidden = true;
}

async function loadRules() {
  const box = $('ruleList');
  let list = [];
  try {
    list = (await api('rules_list')) ?? [];
  } catch (e) {
    $('rStatus').textContent = `读规则失败：${e}`;
    return;
  }
  if (!list.length) {
    box.innerHTML = '<div class="empty">还没有规则。收信时会按下面的规则自动打标签/归档。</div>';
    return;
  }
  box.innerHTML = '';
  for (const r of list) {
    const row = document.createElement('div');
    row.className = 'rrow';
    row.innerHTML = `<b class="rname">${esc(r.name)}</b><span class="rtext">${esc(r.text)}</span><span class="grow"></span>`;
    const tog = document.createElement('button');
    tog.className = 'rbtn' + (r.enabled ? '' : ' off');
    tog.textContent = r.enabled ? '已启用' : '已停用';
    tog.addEventListener('click', async () => {
      await api('toggle_rule', { id: r.id, enabled: !r.enabled });
      loadRules();
    });
    const del = document.createElement('button');
    del.className = 'rbtn off';
    del.textContent = '删除';
    del.addEventListener('click', async () => {
      if (!window.confirm(`删掉规则「${r.name}」？`)) return;
      await api('delete_rule', { id: r.id });
      loadRules();
    });
    row.append(tog, del);
    box.appendChild(row);
  }
}

async function addRule() {
  const name = $('rName').value.trim();
  const field = $('rField').value;
  const op = $('rOp').value;
  const value = $('rValue').value.trim();
  const act = $('rAct').value;
  const actValue = $('rActValue').value.trim();
  if (!name) { $('rStatus').textContent = '给规则起个名字'; return; }
  if (field !== 'has_attachment' && !value) { $('rStatus').textContent = '条件值不能空'; return; }
  if ((act === 'label' || act === 'move') && !actValue) {
    $('rStatus').textContent = act === 'label' ? '加标签要写标签名' : '移动要写目标文件夹名';
    return;
  }
  const conditions = JSON.stringify([{ field, op, value }]);
  const actions = JSON.stringify([{ type: act, value: actValue }]);
  $('rStatus').textContent = '正在保存…';
  try {
    await api('save_rule', { name, conditions, actions, match_all: true });
    $('rStatus').textContent = '规则已保存，下一封收进来的邮件就会按它处理';
    $('rName').value = '';
    $('rValue').value = '';
    $('rActValue').value = '';
    loadRules();
  } catch (e) {
    $('rStatus').textContent = `保存失败：${e}`;
  }
}

/* ------------------------------------------------------------------ 启动 */
function bind() {
  $('btnBack').addEventListener('click', () => closeGroup(false));
  $('btnOrder').addEventListener('click', () => {
    if (!state.group) return;
    state.group.oldFirst = !state.group.oldFirst;
    renderList();
  });
  $('btnMore').addEventListener('click', () => {
    // 二级列表标题行的 ⋯：批量处理这一组
    if (!state.group) return;
    const ids = state.group.ids.slice();
    toggleGroupBar([
      ['全部标为已读', () => markMany(ids, true)],
      ['全部标为未读', () => markMany(ids, false)],
      ['删除这一组…', () => deleteMany(ids)],
    ]);
  });
  $('btnGroup').addEventListener('click', () => {
    const order = ['none', 'sender', 'thread'];
    state.mode = order[(order.indexOf(state.mode) + 1) % order.length];
    const label = { none: '关', sender: '按发件人', thread: '按会话' }[state.mode];
    $('btnGroup').textContent = `聚合：${label}`;
    closeGroup(true);
    renderList();
  });
  $('btnSync').addEventListener('click', async () => {
    try {
      const r = await api('sync_folder', { folderId: Number(state.scope.id) });
      $('listSub').textContent = r ? `同步：${r}` : '';
      await loadRows();
    } catch (e) {
      $('listSub').textContent = `同步失败：${e}`;
    }
  });
  $('search').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      clearTimeout(state.searchTimer);
      state.q = $('search').value;
      closeGroup(true);
      loadRows();
    }
  });
  $('search').addEventListener('input', () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.q = $('search').value;
      state.current = null;
      closeGroup(true);
      loadRows();
    }, 260);
  });
  $('btnAllRead').addEventListener('click', () => {
    currentRows().forEach((r) => { r.seen = 1; });
    renderList();
  });
  document.querySelectorAll('.qrow').forEach((el) => {
    // 「云附件」这类按钮只是借了快捷视图的行样式，点了不开列表视图
    if (!el.dataset.scope) return;
    el.addEventListener('click', () => {
      clearQuick();
      el.classList.add('on');
      closeGroup(true);
      state.scope = { kind: 'view', id: el.dataset.scope };
      state.current = null;
      renderSidebar();
      loadRows();
    });
  });

  /* -------------------------------------------------------- 写信窗口 */
  $('btnCompose').addEventListener('click', () => openCompose());
  $('cClose').addEventListener('click', closeCompose);
  $('cAttach').addEventListener('click', pickAttachments);
  $('cDraft').addEventListener('click', saveDraft);
  $('cSend').addEventListener('click', sendCompose);
  $('compose').addEventListener('click', (e) => {
    if (e.target === $('compose')) closeCompose();      // 点遮罩关掉，不误发
  });
  document.addEventListener('keydown', (e) => {
    if (!$('compose').hidden) {
      if (e.key === 'Escape') closeCompose();
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); sendCompose(); }
      return;
    }
    if (!$('acctDlg').hidden) {
      if (e.key === 'Escape') closeAcct();
      if (e.key === 'Enter') { e.preventDefault(); saveAcct(); }
      return;
    }
    if (!$('askDlg').hidden) {
      if (e.key === 'Escape') { e.preventDefault(); askDone(undefined); }
      if (e.key === 'Enter' && (e.ctrlKey || e.metaKey)) { e.preventDefault(); askDone($('askText').value); }
      return;
    }
    if (!$('pickDlg').hidden) {
      if (e.key === 'Escape') { e.preventDefault(); pickDone(undefined); }
      return;
    }
    if (!$('rulesDlg').hidden) {
      if (e.key === 'Escape') closeRules();
    }
  });

  /* -------------------------------------------------------- 添加账号 */
  $('btnAccount').addEventListener('click', openAcct);
  $('aOauth').addEventListener('click', startOauth);
  $('aClose').addEventListener('click', closeAcct);
  $('aSave').addEventListener('click', saveAcct);
  $('acctDlg').addEventListener('click', (e) => {
    if (e.target === $('acctDlg')) closeAcct();
  });

  /* -------------------------------------------------------- 通用输入/选择层 */
  $('askOk').addEventListener('click', () => askDone($('askText').value));
  $('askCancel').addEventListener('click', () => askDone(undefined));
  $('askClose').addEventListener('click', () => askDone(undefined));
  $('askDlg').addEventListener('click', (e) => {
    if (e.target === $('askDlg')) askDone(undefined);
  });
  $('pickClose').addEventListener('click', () => pickDone(undefined));
  $('pickDlg').addEventListener('click', (e) => {
    if (e.target === $('pickDlg')) pickDone(undefined);
  });

  /* -------------------------------------------------------- 过滤规则 */
  $('btnRules').addEventListener('click', openRules);
  $('rClose').addEventListener('click', closeRules);
  $('rAdd').addEventListener('click', addRule);
  $('rulesDlg').addEventListener('click', (e) => {
    if (e.target === $('rulesDlg')) closeRules();
  });

  /* 读信页底部的快速回复：直接回到发件人，主题带 Re: */
  $('btnSend').addEventListener('click', () => quickReply());
  $('quickReply').addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); quickReply(); }
  });

  /* -------------------------------------------------------- 设置 */
  $('btnSettings').addEventListener('click', openSettings);
  $('sClose').addEventListener('click', closeSettings);
  $('sSave').addEventListener('click', saveSettings);
  $('sDavTest').addEventListener('click', testDav);
  $('setDlg').addEventListener('click', (e) => {
    if (e.target === $('setDlg')) closeSettings();
  });

  /* -------------------------------------------------------- 云附件 */
  $('btnDav').addEventListener('click', openDav);
  $('davClose').addEventListener('click', () => { $('davDlg').hidden = true; });
  $('davDone').addEventListener('click', () => { $('davDlg').hidden = true; });
  $('davRefresh').addEventListener('click', openDav);
  $('davDlg').addEventListener('click', (e) => {
    if (e.target === $('davDlg')) $('davDlg').hidden = true;
  });
  $('davUploadLocal').addEventListener('click', async () => {
    try {
      const r = await invoke('plugin:dialog|open', { options: { multiple: true, title: '选要上传的文件' } });
      const list = Array.isArray(r) ? r : r ? [r] : [];
      for (const p of list) await davUploadFile(p);
    } catch (e) {
      $('davStatus').textContent = `选文件失败：${e}`;
    }
  });
  $('davList').addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-act]');
    const row = e.target.closest('.davrow');
    if (!btn || !row) return;
    const name = row.dataset.name;
    if (btn.dataset.act === 'dl') davDownload(name);
    if (btn.dataset.act === 'del') davDelete(name);
  });

  /* -------------------------------------------------------- 验证码气泡 */
  $('cpClose').addEventListener('click', () => { $('codePop').hidden = true; });
  $('cpCopy').addEventListener('click', copyCode);
  $('cpOpen').addEventListener('click', async () => {
    if (!codeNow) return;
    $('codePop').hidden = true;
    const row = state.allRows.find((r) => Number(r.id) === Number(codeNow.message_id));
    if (row) selectRow(row); else await openMail(codeNow.message_id);
  });

  bindShortcuts();
}

/* 快速回复：不带引用原文，发完清空输入框 */
async function quickReply() {
  const text = $('quickReply').value.trim();
  const cur = state.current;
  if (!text || !cur) return;
  const accId = Number(cur.account_id ?? state.folders.find((f) => Number(f.id) === Number(cur.folder_id))?.account_id);
  if (!accId) { $('listSub').textContent = '这封邮件找不到所属账号'; return; }
  $('btnSend').disabled = true;
  try {
    await api('send_mail', {
      args: {
        account_id: accId,
        to: [cur.from_addr || ''],
        cc: [],
        subject: `Re: ${normSubject(cur.subject)}`,
        body_text: text,
        body_html: textToHtml(text),
        attachments: [],
      },
    });
    $('quickReply').value = '';
    $('listSub').textContent = '已回复';
  } catch (e) {
    $('listSub').textContent = `回复失败：${e}`;
  } finally {
    $('btnSend').disabled = false;
  }
}

async function main() {
  applyTheme();
  bind();
  // 右键菜单：点别处、滚轮、切窗口、按 Esc 都收起来，别糊在界面上
  document.addEventListener('click', (e) => {
    if (!e.target.closest?.('#ctxMenu')) hideCtxMenu();
  });
  document.addEventListener('contextmenu', (e) => {
    if (!e.target.closest?.('.row')) hideCtxMenu();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideCtxMenu(); });
  window.addEventListener('blur', hideCtxMenu);
  window.addEventListener('resize', hideCtxMenu);
  // 先把本地设置读出来（主题、代理这些），读不到就按默认走
  try {
    state.settings = (await api('get_settings')) ?? {};
    applyThemeFromSettings();
  } catch { /* 浏览器预览里没有设置表，忽略 */ }
  // 收信完成后端会推验证码过来
  try {
    window.__TAURI__?.event?.listen?.('km-codes', (ev) => {
      const hits = ev.payload ?? [];
      if (hits.length) showCode(hits[0]);
    });
    window.__TAURI__?.event?.listen?.('km-sync-inbox', () => {
      $('btnSync').click();
    });
    // 收信落了新邮件：后端顺手发过 Windows 通知了，界面这边把树和列表刷一下
    window.__TAURI__?.event?.listen?.('km-newmail', async () => {
      await loadTree();
      if (state.scope.id) await loadRows();
    });
  } catch { /* 没有事件系统就算了 */ }
  await loadTree();
  await loadRows();
  // 启动时兜底捞一次最近半小时的验证码（正常收信走 km-codes 事件）
  try {
    const hits = await api('recent_codes', { within: 1800 });
    if (hits?.length) showCode(hits[0]);
  } catch { /* 无 */ }
  state.settings?.sync_on_start === '1' && $('btnSync').click();
}

main().catch((e) => {
  $('list').innerHTML = `<div class="empty">启动失败：${esc(e)}</div>`;
});

/* 调试/自动化用的出口：module 作用域里的函数外面调不到，挂一份到 window.km 上 */
window.km = { state, api, showCode, openMail, selectRow, loadTree, loadRows, openSettings, scanLinks, openContextMenu, hideCtxMenu };

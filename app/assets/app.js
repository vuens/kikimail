/* KikiMail-RS 前端。
 *
 * 跑在 Tauri 里时用 invoke 调 Rust（km-core）；直接用浏览器打开这个文件时
 * 走内置演示数据，方便不编译也能看界面。
 */

const invoke = window.__TAURI__?.core?.invoke ?? null;

const state = {
  packSel: '',
  attRows: [],
  davRows: [],
  davSel: '',
  linkRows: [],
  labSel: '',
  linkSel: '',
  accounts: [],
  folders: [],
  rows: [],
  mode: 'sender',              // none / sender / thread
  scope: { kind: 'folder', id: null },   // folder / view
  q: '',                       // 搜索框里的原文，非空时列表走 search 而不是 messages
  loadingMore: false,          // 正在接下一批分页
  noMore: false,               // 已经到底了，别再拉
  group: null,                 // { ids:[], title:'', oldFirst:false }
  filter: null,                // 聚合筛选 { kind:'from'|'subject', value, label }
  current: null,
  extra: null,                 // 当前这封的备注/标签/待办
  speaking: null,              // 正在朗读的邮件 id
  trId: null,                  // 正文已经在原位译过的那封的 id
  trLang: '',                  // 那次译成了哪种语言
  aggFull: new Map(),          // 规则组真正有多少封（按规则查库，60 秒缓存）
  aggRows: null,               // 规则组摊开后补进来的行（不在当前这一页里的）
  dark: window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false,
  // 多选（Ctrl / Shift 点行）：批量已读、删除、移动都靠它
  picked: new Set(),
  pickAnchor: null,
  // 读信区的手动亮/暗（null＝跟全局主题走）
  readerDark: null,
  // 邮件里的远程图片：跟普通版一个口径，默认就加载；关掉设置里的开关才拦
  showImages: true,
  // 用户单独点过「显示图片」的那一封（只放行这一封，不改全局设置）
  revealId: null,
  imgCount: 0,
  // 已经弹过提醒的待办 id，避免每 30 秒重复弹
  todoNotified: new Set(),
  // 「所有邮箱」这一组是展开着的吗（默认合着，跟普通版一样，点开才铺开跨账户视图）
  allOpen: false,
  counts: null,               // 最近一次 view_counts 的结果，给侧栏那些视图行显数字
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
  if (cmd === 'sync_all') return '取回 0 封（浏览器预览）';
  if (cmd === 'sync_full') return '全量收取：拉取 0 封，新增 0 封（浏览器预览）';
  if (cmd === 'speak_running') return false;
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
  if (cmd === 'translate_text') return `（预览译文）${String(args?.text ?? '')}`;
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

/* 某个账户配的聚合规则（邮箱设置 → 聚合 tab 里维护，存在 settings 的 agg_rules.<账户id>）。
   解析一次的 JSON 结果按账户缓存着，保存规则后要把缓存清掉。
   kind：from＝发件人（显示名或邮箱）含、subject＝主题含、any＝发件人或主题含。
   group：同名的几条规则算**一组**（「中国石化」这组里还能加「安徽石化」「XX 石化」），
   没有 group 的旧规则就自己一组。 */
function aggRulesOf(accId) {
  state._aggCache = state._aggCache || new Map();
  const key = String(accId);
  if (state._aggCache.has(key)) return state._aggCache.get(key);
  let rules = [];
  try {
    const raw = state.settings?.[`agg_rules.${accId}`];
    const arr = raw ? JSON.parse(raw) : [];
    if (Array.isArray(arr)) {
      rules = arr.filter((r) => r && r.kw).map((r) => {
        const kind = (r.kind === 'subject' || r.kind === 'any') ? r.kind : 'from';
        const kw = String(r.kw);
        const group = String(r.group ?? '').trim();
        return group ? { kind, kw, group } : { kind, kw };
      });
    }
  } catch { rules = []; }
  state._aggCache.set(key, rules);
  return rules;
}

/* 一条规则属于哪一组：有 group 就按 group 合并，没有的旧规则自己一组 */
function ruleGroupOf(rule) {
  return String(rule?.group ?? '').trim() || String(rule?.kw ?? '');
}

/* 一封邮件先命中哪条规则（按顺序取第一条），没命中返回 null。
   「发件人包含」两个都看：显示名和邮箱地址，写哪个都能命中。 */
function ruleHit(r) {
  const rules = aggRulesOf(r.account_id);
  if (!rules.length) return null;
  const from = `${r.from_addr || ''} ${r.from_name || ''}`.toLowerCase();
  const subj = String(r.subject || '').toLowerCase();
  for (const rule of rules) {
    const kw = rule.kw.toLowerCase();
    if (kw && (rule.kind === 'subject' ? subj.includes(kw)
      : (rule.kind === 'any' ? (from.includes(kw) || subj.includes(kw)) : from.includes(kw)))) {
      return rule;
    }
  }
  return null;
}

/* 规则组的"全量"：主列表一次只加载一页（默认 500 封），更早的邮件不在 rows 里。
   只数已加载的行会把「中国石化」算成 32 封，而库里其实有 137 封——所以规则组的
   角标和点开后的二级列表都按后端全量来。缓存 60 秒，切视图/搜索时 key 不同自然重取。 */

/* 一组规则（「中国石化」这组可能挂着「中国石化」「安徽石化」「XX 石化」好几条）
   在库里一共命中多少封。同样的组、同样的视图只取一次，缓存 60 秒。 */
function aggRulesSig(rules) {
  return rules.map((r) => `${r.kind}:${String(r.kw).toLowerCase()}`).sort().join('|');
}

function aggCacheKey(rules, acc) {
  const folder = state.scope.kind === 'folder' ? Number(state.scope.id) : 'all';
  return `${aggRulesSig(rules)}@${acc ?? ''}:${folder}:${state.q ? 'q' : ''}`;
}

async function aggFullRows(rules, acc) {
  const list = (Array.isArray(rules) ? rules : [rules]).filter((r) => r && r.kw);
  const key = aggCacheKey(list, acc);
  const hit = state.aggFull.get(key);
  if (hit && Date.now() - hit.at < 60000) return hit.rows;
  let rows = [];
  try {
    const parts = await Promise.all(list.map((r) => api('agg_rows', {
      accountId: acc ?? null,
      // 搜索状态和跨账号视图里不按文件夹收窄，跟搜索的"全库"口径一致
      folderId: state.scope.kind === 'folder' && !state.q ? Number(state.scope.id) : null,
      kind: r.kind,
      kw: r.kw,
      limit: 200000,
    }).catch(() => [])));
    const merged = new Map();
    for (const part of parts) {
      for (const r of part ?? []) merged.set(Number(r.id), r);
    }
    rows = [...merged.values()].sort((a, b) => b.date_ts - a.date_ts);
  } catch { rows = []; }
  state.aggFull.set(key, { at: Date.now(), rows });
  return rows;
}

function groupRows(rows) {
  const out = [];
  if (state.mode === 'none') {
    // 「不聚合」就是不聚合：规则也不插手，一封一行
    return rows.map((r) => ({ ...r, ids: [r.id] }));
  }
  const buckets = new Map();
  for (const r of rows) {
    // 配了聚合规则的邮件先按规则归组（跨发件人也收在一起），没命中的才走发件人/主题
    const rule = ruleHit(r);
    const key = rule
      ? `rule:${ruleGroupOf(rule).toLowerCase()}`
      : (state.mode === 'thread'
        ? normSubject(r.subject).toLowerCase()
        : (r.from_addr || r.from_name || '').toLowerCase());
    if (!buckets.has(key)) buckets.set(key, { rule, list: [] });
    buckets.get(key).list.push(r);
  }
  for (const { rule, list } of buckets.values()) {
    list.sort((a, b) => b.date_ts - a.date_ts);
    const head = { ...list[0] };
    head.ids = list.map((r) => r.id);
    head.count = list.length;
    head.unseen = list.filter((r) => !r.seen).length;
    if (rule) {
      // 同组的全部关键词：角标、展开都按它们合起来的全量算
      const groupName = ruleGroupOf(rule);
      head.rule = rule;
      head.ruleGroup = groupName;
      head.aggRules = aggRulesOf(head.account_id).filter((x) => ruleGroupOf(x) === groupName);
      const full = state.aggFull.get(aggCacheKey(head.aggRules, head.account_id));
      if (full && full.rows.length > head.count) head.count = full.rows.length;
    }
    out.push(head);
  }
  out.sort((a, b) => b.date_ts - a.date_ts);
  return out;
}

/* ------------------------------------------------------------------ 侧栏 */
/* 本机隐藏的文件夹（存在 settings.hidden_folders，逗号分隔的 folder id）。
   只是界面不显示，邮件和服务器上的目录都还在。 */
function hiddenFolders() {
  const raw = String(state.settings?.hidden_folders ?? '');
  return new Set(raw.split(',').map((s) => s.trim()).filter(Boolean).map(Number));
}

/* 快捷视图的小图标（普通版每条前面都有个线条图标，这里用内联 SVG 对齐观感） */
const QICONS = {
  inbox_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M1.8 8.6 4 3.2h8l2.2 5.4v4.2H1.8z"/><path d="M1.8 8.6h3.6l.8 1.6h3.6l.8-1.6h3.6"/></svg>',
  unread_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="8" cy="8" r="5.6"/><circle cx="8" cy="8" r="2" fill="currentColor" stroke="none"/></svg>',
  flagged_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4 14V2.4"/><path d="M4 3h7.4l-1.2 2.6 1.2 2.6H4"/></svg>',
  drafts_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M11.2 2.4 13.6 4.8 6 12.4H3.6v-2.4z"/><path d="M9.8 3.8 12.2 6.2"/></svg>',
  notes_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M3.2 2.4h9.6v11.2H3.2z"/><path d="M5.4 5.4h6M5.4 7.8h6M5.4 10.2h4"/></svg>',
  todos_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><rect x="2.6" y="2.6" width="4.4" height="4.4" rx="1"/><path d="M9.4 4.8h4M9.4 11.2h4"/><path d="M3.4 10.4 4.8 11.8 6.8 9.2"/></svg>',
  snoozed_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="8" cy="8" r="5.8"/><path d="M8 4.6V8l2.4 1.6"/></svg>',
  attach_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M10.6 6.2 6.4 10.4a2 2 0 0 0 2.8 2.8l3.6-3.6a3.4 3.4 0 0 0-4.8-4.8L4.2 8.4"/></svg>',
  all_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M2.2 4.2h11.6M2.2 8h11.6M2.2 11.8h11.6"/></svg>',
  junk_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M3.4 4.6h9.2M6.2 4.6V3h3.6v1.6M4.6 4.6l.7 8.6h5.4l.7-8.6"/></svg>',
  trash_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M2.8 5.2h10.4M5.6 5.2V3.2h4.8v2M4.2 5.2l.6 8.2h6.4l.6-8.2"/><path d="M6.8 7.4v4M9.2 7.4v4"/></svg>',
  recent_all: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="8" cy="8" r="5.8"/><path d="M8 8 10.6 5.4M8 8h.01"/></svg>',
  cloud: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M4.6 11.6h6.8a2.6 2.6 0 0 0 .3-5.2 3.4 3.4 0 0 0-6.6-.6 2.9 2.9 0 0 0-.5 5.8z"/></svg>',
  mailbox: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M1.8 4.4h4.4l1.2 1.6h6.8v6.4H1.8z"/><path d="M1.8 4.4V3.2h3.6l.8 1.2"/></svg>',
};

/* 侧栏账户下二级/三级那些行用的短名图标：跟普通版 line_icon 的同一套形状。
   已有的跨账户视图图标直接借过来，别再画一遍。 */
Object.assign(QICONS, {
  inbox: QICONS.inbox_all,
  drafts: QICONS.drafts_all,
  junk: QICONS.junk_all,
  trash: QICONS.trash_all,
  allem: QICONS.all_all,
  sent: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M2.2 8.4 15.4 2.6 10.6 15.2 7.8 10z"/><path d="M7.8 10 15.4 2.6"/></svg>',
  star: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M8 1.9 9.9 6l4.4.4-3.3 2.9 1 4.3L8 11.4 4 13.6l1-4.3L1.7 6.4 6.1 6z"/></svg>',
  important: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><circle cx="8" cy="8" r="5.7"/><path d="M8 4.9v3.7"/><circle cx="8" cy="11" r="0.75" fill="currentColor" stroke="none"/></svg>',
  // 形状照普通版 line_icon 的 folder / label 抠出来（同一套 18 基准等比缩到 16），
  // 两版侧栏的图标必须长得一样，别各画各的
  folder: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M1.8 4.1h4.4l1.3 1.4h6.7v8.2H1.8z"/></svg>',
  labelChip: '<svg viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3"><path d="M3.0 2.8h6.2L13.2 7.1 8.5 12.6H3.0z"/><circle cx="5.7" cy="5.7" r="1" fill="currentColor" stroke="none"/></svg>',
});

/* 「所有邮箱」里面装的那些跨账户视图：名字和顺序照普通版 config.VIEWS，
   第三项是 view_counts 里的字段名（没有就不显数字） */
const ALL_VIEWS = [
  ['unread_all', '所有未读', 'unread'],
  ['all_all', '所有邮件', null],
  ['trash_all', '所有已删除', null],
  ['junk_all', '所有垃圾邮件', null],
  ['snoozed_all', '所有稍后处理', 'snoozed'],
  ['flagged_all', '所有星标', 'flagged'],
  ['todo_all', '所有待办', 'todos'],
  ['attach_all', '所有附件', 'attach'],
];

/* 快捷视图右端的小数字（普通版「常用收件箱 1」「所有未读 3」那种） */
/* 侧栏未读数字的显示规则：>99 收成 99+，跟账号角标、文件夹行一致 */
const fmtBadge = (n) => (Number(n) > 99 ? '99+' : String(Number(n) || ''));

async function refreshQuickCounts() {
  let c = null;
  try { c = await api('view_counts'); } catch { return; }
  if (!c) return;
  const put = (id, n) => {
    const el = $(id);
    if (!el) return;
    // 这一行已经展开（数字改由下一级各邮箱行显示）时，一级行不再挂数字
    if (el.dataset.hide === '1') { el.textContent = ''; el.classList.remove('unreadbadge'); return; }
    const num = Number(n) || 0;
    el.textContent = num ? fmtBadge(num) : '';
    // 只给「未读」这类数字上红胶囊；「所有邮件 / 所有已删除」这种是灰字，
    // 数字从 0 变正数时也要把 class 补回来（首渲染时 num 为空是没有 class 的）
    if (id === 'qInbox' || id === 'qAll' || id === 'vc_unread_all') {
      el.classList.toggle('unreadbadge', num > 0);
    }
  };
  // 「常用收件箱」的数只算设为常用的账户，不能用全量视图的计数
  const pins = new Set(state.accounts.filter((a) => Number(a.pinned)).map((a) => Number(a.id)));
  const pinUnread = pins.size
    ? state.folders.filter((f) => f.role === 'inbox' && pins.has(Number(f.account_id)))
      .reduce((s, f) => s + Number(f.unread || 0), 0)
    : c.inbox;
  state.counts = c;
  put('qInbox', pinUnread);
  // 「所有邮箱」那一行的未读总数（＝所有账户的未读之和，口径同 unread 视图）
  put('qAll', c.unread);
  for (const [key, , ck] of ALL_VIEWS) if (ck) put('vc_' + key, c[ck]);
  // 「视图 × 账户」的细分数字：视图展开后每个邮箱行尾那个灰数字
  try {
    const list = (await api('view_acc_counts')) ?? [];
    const out = {};
    for (const [view, acc, n] of list) {
      (out[view] ||= {})[acc] = Number(n);
    }
    state.accCounts = out;
    // 展开着的那几行要跟着更新（用渲染后重建来读最新数字，别整棵重拉）
    if ((state.openViews?.size ?? 0) > 0) renderSidebar();
  } catch { /* 老库没有这些列时忽略 */ }
}

function initQuickIcons() {
  document.querySelectorAll('#quick .qrow').forEach((b) => {
    if (b.dataset.ico) return;
    b.dataset.ico = '1';
    const key = b.dataset.scope || (b.id === 'btnDav' ? 'cloud' : 'all_all');
    b.insertAdjacentHTML('afterbegin', `<span class="qico">${QICONS[key] ?? QICONS.all_all}</span>`);
  });
}

/* 系统文件夹的中文名与先后顺序都照普通版来：
   收件箱 → 已加星标 → 已发邮件 → 草稿 → 垃圾邮件 → 已删除邮件，自建夹排在后面按名字排 */
const SYS_ORDER = ['inbox', 'starred', 'flagged', 'sent', 'drafts', 'junk', 'spam', 'trash'];
const SYS_LABEL = {
  inbox: '收件箱',
  starred: '已加星标',
  flagged: '已加星标',
  sent: '已发邮件',
  drafts: '草稿',
  junk: '垃圾邮件',
  spam: '垃圾邮件',
  trash: '已删除邮件',
};

/* 账户下直接铺开的「标准文件夹」用的短图标（跟普通版的 line_icon 一一对应），
   以及显示名——名字照网易邮箱大师，其余自建夹收进「我的文件夹」、标签收进「标签」 */
const STD_ICONS = {
  inbox: 'inbox',
  starred: 'star',
  important: 'important',
  sent: 'sent',
  drafts: 'drafts',
  archive: 'allem',
  junk: 'junk',
  spam: 'junk',
  trash: 'trash',
};
const STD_NAMES = {
  inbox: '收件箱',
  starred: '星标邮件',
  important: '重要邮件',
  sent: '已发送',
  drafts: '草稿箱',
  archive: '存档',
  junk: '垃圾邮件',
  spam: '垃圾邮件',
  trash: '已删除',
};

/* 账户下面那棵树：二级＝标准夹（带图标），三级＝「我的文件夹」「标签」两个分组。
   普通版也是这个结构，两边必须长得一样。 */
const STD_ORDER = ['inbox', 'starred', 'flagged', 'important', 'sent', 'drafts', 'archive', 'junk', 'spam', 'trash'];

function accTreeHtml(acc, folders) {
  // 同一个 role 在服务器上可能真有两个文件夹（163 同时有「垃圾邮件」和一个 Junk，
  // 显示名都叫垃圾邮件，侧栏就冒出两行同名）。这里按 role 并成一行、未读合计，
  // 点进去按 role 跨夹看（视图 junk_all 就是 f.role='junk'），两边的信一封都不少。
  const std = [];
  const stdRole = new Map();
  for (const f of folders) {
    const role = String(f.role || '');
    if (!STD_ICONS[role]) continue;
    const head = stdRole.get(role);
    if (!head) {
      const one = { ...f, unread: Number(f.unread || 0), sameRole: [] };
      stdRole.set(role, one);
      std.push(one);
    } else {
      head.unread += Number(f.unread || 0);
      head.sameRole.push(Number(f.id));
    }
  }
  std.sort((a, b) => STD_ORDER.indexOf(a.role) - STD_ORDER.indexOf(b.role));
  const rest = folders.filter((f) => !STD_ICONS[f.role]);
  // Gmail 上「标签」和「文件夹」在服务器是同一个东西，LIST 会把标签也列成文件夹：
  // 同名的已经在下面「标签」分组里，这里不再重复一遍（跟普通版口径一致）
  const _lset0 = new Set(((state.accLabels ?? {})[String(acc.id)] ?? []).map((s) => String(s)));
  const rest2 = _lset0.size
    ? rest.filter((f) => {
      const nm = String(f.display || f.name || '').replace(/^\[Gmail\]\//i, '').trim();
      return !_lset0.has(nm) && !_lset0.has(nm.slice(nm.lastIndexOf('/') + 1).trim());
    })
    : rest;
  const grpOpen = state.grpOpen || (state.grpOpen = new Set());
  const mfKey = `mf:${acc.id}`;
  const lbKey = `lb:${acc.id}`;
  const mfOpen = grpOpen.has(mfKey);
  const lbOpen = grpOpen.has(lbKey);
  const row = (f, pad, icon, name) => `
    <div class="folderrow" style="padding-left:${pad}px">
      <span class="fcaret blank"></span>
      <button class="folder" data-folder="${f.id}"${f.sameRole?.length
        ? ` data-role="${esc(f.role)}" data-roleacc="${acc.id}"` : ''}>
        <span class="fico">${QICONS[icon] ?? ''}</span>
        <span>${esc(name)}</span>
        ${f.unread ? `<span class="n unreadbadge">${f.unread > 99 ? '99+' : f.unread}</span>` : ''}
      </button>
    </div>`;
  let html = std.map((f) => row(f, 30, STD_ICONS[f.role], STD_NAMES[f.role])).join('');

  const grpRow = (key, open, icon, name, kids) => `
    <div class="folderrow grprow" style="padding-left:30px">
      <span class="fcaret" data-grp="${key}">${open ? '▾' : '▸'}</span>
      <button class="folder grpbtn" data-grpbtn="${key}">
        <span class="fico">${QICONS[icon] ?? ''}</span>
        <span>${esc(name)}</span>
      </button>
    </div>
    <div class="subfold${open ? '' : ' shut'}"${open ? '' : ' style="height:0" aria-hidden="true"'}>${kids}</div>`;

  // 我的文件夹：服务器上的自建夹（父/子照样挂成层，缩进从 52px 起）
  // 空组也照样出这一行（三级菜单的形状固定），展开看到一行灰字提示，跟普通版一致
  const hintRow = (text) => `
      <div class="folderrow foldhint" style="padding-left:52px">
        <span class="fcaret blank"></span><span class="foldhint-t">${esc(text)}</span>
      </div>`;
  const mfKids = rest2.length
    ? foldersHtml(rest2).replace(/padding-left:(\d+)px/g,
      (_, n) => `padding-left:${Number(n) + 22}px`)
    : hintRow('还没有自建文件夹');
  html += grpRow(mfKey, mfOpen, 'folder', '我的文件夹', mfKids);

  // 标签：这个账户用过的标签，点了只看带这个标签的邮件（没有标签也给个空组提示）
  const names = (state.accLabels ?? {})[String(acc.id)] ?? [];  const lbKids = names.length ? names.map((nm) => `
      <div class="folderrow" style="padding-left:52px">
        <span class="fcaret blank"></span>
        <button class="folder lbtag${state.scope.kind === 'label' && state.scope.id === nm
          && Number(state.scope.acc) === Number(acc.id) ? ' on' : ''}"
          data-label="${esc(nm)}" data-labelacc="${acc.id}">
          <span class="fico">${QICONS.labelChip ?? ''}</span>
          <span>${esc(nm)}</span>
        </button>
      </div>`).join('') : hintRow('还没有标签');
  html += grpRow(lbKey, lbOpen, 'labelChip', '标签', lbKids);
  return html;
}

function folderLabel(f) {
  if (SYS_LABEL[f.role]) return SYS_LABEL[f.role];
  // 自建夹只显示末段名（跟普通版树一样：父夹一行、子夹缩进一行）
  const nm = String(f.display || f.name || '').replace(/^\[Gmail\]\//i, '');
  const i = nm.lastIndexOf('/');
  return i >= 0 ? nm.slice(i + 1) : nm;
}
function sortFolders(list) {
  const rank = (f) => {
    const i = SYS_ORDER.indexOf(String(f.role || ''));
    return i < 0 ? 99 : i;
  };
  return [...list].sort((a, b) => {
    const ra = rank(a);
    const rb = rank(b);
    if (ra !== rb) return ra - rb;
    if (ra === 99) return String(a.display || a.name).localeCompare(String(b.display || b.name), 'zh');
    return 0;
  });
}

/* 一个账号下的文件夹树（服务器上是 "父/子" 这种名字，这里按层级真铺开）。
   子夹不再直接平铺进父行下面，而是各自装进一个 .subfold 壳里，壳高走 CSS 过渡，
   点三角时才能「滑」出来而不是一下子蹦出来。 */
function foldersHtml(folders) {
  const nodes = new Map();
  for (const f of folders) {
    const nm = String(f.name || '').replace(/^\[Gmail\]\//i, '');
    nodes.set(nm, { f, nm, kids: [] });
  }
  const roots = [];
  for (const n of nodes.values()) {
    const slash = n.nm.lastIndexOf('/');
    const parentNm = slash > 0 ? n.nm.slice(0, slash) : '';
    const parent = parentNm ? nodes.get(parentNm) : null;
    if (parent) parent.kids.push(n); else roots.push(n);
  }
  const collapsed = state.foldCollapsed || (state.foldCollapsed = new Set());
  const one = (n, depth) => {
    const kids = n.kids;
    const shut = collapsed.has(n.nm);
    // 普通版是 QTreeWidget 每级缩进 22px，这里照抄，别自己发明 14px
    const pad = 30 + depth * 22;
    const row = `
      <div class="folderrow${kids.length ? ' haskids' : ''}" style="padding-left:${pad}px">
        ${kids.length
          ? `<span class="fcaret" data-fold="${esc(n.nm)}">${shut ? '▸' : '▾'}</span>`
          : '<span class="fcaret blank"></span>'}
        <button class="folder" data-folder="${n.f.id}">
          <span class="fico">${QICONS.folder}</span>
          <span>${esc(folderLabel(n.f))}</span>
          ${n.f.unread ? `<span class="n unreadbadge">${n.f.unread > 99 ? '99+' : n.f.unread}</span>` : ''}
        </button>
      </div>`;
    if (!kids.length) return row;
    const inner = kids.map((k) => one(k, depth + 1)).join('');
    return row + `<div class="subfold${shut ? ' shut' : ''}"${shut ? ' style="height:0" aria-hidden="true"' : ''}>${inner}</div>`;
  };
  return roots.map((n) => one(n, 0)).join('');
}

/* 高度过渡的通用干活函数：从当前高度滑到目标高度，开完再落回 auto，
   这样后面换内容 / 换字号不会卡在某个写死的像素值上。 */
function slideHeight(el, open, ms = 200) {
  if (!el) return;
  const startH = el.getBoundingClientRect().height;
  el.style.height = 'auto';
  const full = el.offsetHeight;
  el.style.height = startH + 'px';
  void el.offsetHeight;            // 先把起始高度落地，浏览器才会认这次的过渡
  el.style.height = (open ? full : 0) + 'px';
  if (open) {
    if (el._slideTimer) clearTimeout(el._slideTimer);
    el._slideTimer = setTimeout(() => {
      el.style.height = 'auto';
      el.classList.remove('shut');
    }, ms + 40);
    el.removeAttribute('aria-hidden');
  } else {
    el.classList.add('shut');
    el.setAttribute('aria-hidden', 'true');
  }
}

function renderSidebar() {
  // 正在拖账号排序时别重绘：DOM 一换被拖的那行就没了，pointer 序列也断，松手落不进新位置
  if (state.accDrag?.started) { state.sidebarDirty = true; return; }
  const tree = $('tree');
  const groups = new Map();
  for (const f of state.folders) {
    if (!groups.has(f.account_id)) groups.set(f.account_id, []);
    groups.get(f.account_id).push(f);
  }  const hidden = hiddenFolders();
  // 手风琴：同一时间只展开一个账号；开局全部折叠（跟普通版一样，先看账户列表再点开）
  if (state.openAcc === undefined) state.openAcc = null;
  const parts = [];
  // 树顶两条固定行：常用收件箱、所有邮箱（普通版侧栏最上面就是这两行）
  const inboxOn = state.scope.kind === 'view' && state.scope.id === 'inbox_all';
  // 「常用收件箱」右端的未读数：所有设为常用的账户的收件箱未读加起来
  const pinnedIds = new Set(state.accounts.filter((a) => Number(a.pinned)).map((a) => Number(a.id)));
  const inboxUnread = state.folders
    .filter((f) => f.role === 'inbox' && pinnedIds.has(Number(f.account_id)))
    .reduce((s, f) => s + Number(f.unread || 0), 0);
  parts.push(`<button class="qrow${inboxOn ? ' on' : ''}" data-scope="inbox_all">
      <span class="qico">${QICONS.inbox_all}</span>
      <span class="qlabel">常用收件箱</span>
      <em id="qInbox"${inboxUnread ? ' class="unreadbadge"' : ''}>${inboxUnread ? fmtBadge(inboxUnread) : ''}</em>
    </button>`);
  // 「所有邮箱」跟普通版一样只当分组标题：点它开合，展开后铺出那些跨账户视图
  // 当前正在看「所有邮箱」里的某一项时，这一组得自动打开，不然看不见选中项（普通版同此）
  const allOpen = !!state.allOpen
    || (state.scope.kind === 'view' && !state.scope.acc && String(state.scope.id) !== 'inbox_all');
  const cnt = state.counts || {};
  const allUnread = Number(cnt.unread || 0);
  parts.push(`<button class="qrow" id="rowAllMail" title="跨账户的快捷视图都在这里面：点一下展开 / 收起">
      <span class="qico">${QICONS.mailbox}</span>
      <span class="qlabel">所有邮箱</span>
      <em id="qAll"${!allOpen && allUnread ? ' class="unreadbadge"' : ''}${allOpen ? ' data-hide="1"' : ''}>${!allOpen && allUnread ? fmtBadge(allUnread) : ''}</em>
      <span class="caret${allOpen ? ' open' : ''}"></span>
    </button>`);
  if (allOpen) {
    // 「每行可点开看各账户」：普通版每个跨账户视图都能展开成「各邮箱各几封」，
    // 这里一样——点行尾的箭头展开，点行本身还是看全部账户的合集。
    const openViews = state.openViews || (state.openViews = new Set());
    const accCnt = state.accCounts || {};
    for (const [key, label, ck] of ALL_VIEWS) {
      const on = state.scope.kind === 'view' && String(state.scope.id) === key && !state.scope.acc;
      const num = ck && Number(cnt[ck]) ? fmtBadge(cnt[ck]) : '';
      const open = openViews.has(key)
        || (state.scope.kind === 'view' && String(state.scope.id) === key && !!state.scope.acc);
      parts.push(`<button class="qrow qsub${on ? ' on' : ''}" data-scope="${key}">
        <span class="qico">${QICONS[key] ?? QICONS.all_all}</span>
        <span class="qlabel">${label}</span>
        <em id="vc_${key}"${key === 'unread_all' && num && !open ? ' class="unreadbadge"' : ''}${open ? ' data-hide="1"' : ''}>${open ? '' : num}</em>
        <span class="caret${open ? ' open' : ''}" data-viewfold="${key}" title="展开 / 收起各邮箱的细分"></span>
      </button>`);
      if (open) {
        for (const acc of state.accounts) {
          const n = Number((accCnt[key] ?? {})[acc.id] ?? 0);
          const subOn = state.scope.kind === 'view' && String(state.scope.id) === key
            && Number(state.scope.acc) === Number(acc.id);
          parts.push(`<button class="qrow qacc${subOn ? ' on' : ''}" data-scope="${key}" data-acc="${acc.id}"
            title="${esc(acc.email)} · 只在这个邮箱里看「${label}」，共 ${n} 封">
            <span class="qdot" style="background:${esc(acc.color || '#1f6feb')}"></span>
            <span class="qlabel">${esc(acc.email)}</span>
            <em${key === 'unread_all' && n ? ' class="unreadbadge"' : ''}>${n || ''}</em>
          </button>`);
        }
      }
    }
  }
  parts.push('<div class="sep" role="separator"></div>');
  for (const acc of state.accounts) {
    const folders = sortFolders((groups.get(acc.id) ?? []).filter((f) => f.role !== 'all' && !hidden.has(Number(f.id))));
    const open = state.openAll ? true : Number(state.openAcc) === Number(acc.id);
    // 账号行右端的未读角标：把该账号各文件夹的未读加起来（已发送/草稿/已删除/垃圾邮件/标签视图
    // 不算，那些不是「等你去看」的信），任何一个夹子里有未读都会体现在这一格；
    // 收起来的时候才挂角标，展开后细数交给下面的文件夹行
    const SKIP_UNREAD = new Set(['sent', 'drafts', 'trash', 'junk', 'all', 'starred', 'flagged']);
    const accUnread = (groups.get(acc.id) ?? [])
      .filter((f) => !SKIP_UNREAD.has(String(f.role || '')))
      .reduce((s, f) => s + Number(f.unread || 0), 0);
    // 记下来：点账号名展开/收起时是原地动壳高、不重绘，要靠这份数把角标摘掉 / 挂回去
    (state.accUnreadMap || (state.accUnreadMap = {}))[String(acc.id)] = accUnread;
    parts.push(`
      <div class="acc${open ? ' open' : ''}" data-acc="${acc.id}">
        <span class="caret${open ? ' open' : ''}"></span>
        <span class="dot" style="background:${esc(acc.color || '#1f6feb')}"></span>
        <span class="mail">${esc(acc.display_name && acc.display_name !== acc.email ? acc.display_name : acc.email)}</span>
        ${accUnread && !open ? `<span class="accbadge" title="这个邮箱还有 ${accUnread} 封未读">${accUnread > 99 ? '99+' : accUnread}</span>` : ''}
        <span class="accstar${Number(acc.pinned) ? ' on' : ''}" title="设为常用（收件箱进「常用收件箱」）">★</span>
        <span class="accmore" title="这个账户的更多操作">⋯</span>
      </div>`);
    // 子文件夹总是渲染进 .accfold 壳里（收起时壳高 0），点账户名时只动壳高，
    // 不整棵重绘，才能看到滑出来的效果
    parts.push(`<div class="accfold${open ? '' : ' shut'}" data-accfold="${acc.id}"`
      + (open ? '' : ' style="height:0" aria-hidden="true"') + `>${accTreeHtml(acc, folders)}</div>`);
  }
  tree.innerHTML = parts.join('') || '<div class="empty">还没有账号</div>';

  // 树顶「所有邮箱」：点一下把整片账号列表收起 / 放下（跟普通版分组标题一样）
  tree.querySelector('#rowAllMail')?.addEventListener('click', () => {
    state.allOpen = !state.allOpen;
    renderSidebar();
    refreshQuickCounts().catch(() => {});
  });
  // 树顶「常用收件箱」：切到跨账号收件箱视图
  tree.querySelectorAll('[data-scope]').forEach((el) => {
    if (el.id === 'rowAllMail') return;
    el.addEventListener('click', () => {
      closeGroup(true);
      state.filter = null;
      // data-acc 有值＝「某个邮箱里的这个视图」（普通版侧栏的第三级）
      const acc = el.dataset.acc ? Number(el.dataset.acc) : null;
      state.scope = acc ? { kind: 'view', id: el.dataset.scope, acc } : { kind: 'view', id: el.dataset.scope };
      state.current = null;
      renderSidebar();
      loadRows();
    });
  });
  // 视图行尾的箭头：只展开 / 收起各邮箱细分，不切视图
  tree.querySelectorAll('[data-viewfold]').forEach((el) => {
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const key = el.dataset.viewfold;
      const set = state.openViews || (state.openViews = new Set());
      if (set.has(key)) set.delete(key); else set.add(key);
      renderSidebar();
    });
  });

  // 文件夹树的三角：只折叠/展开子夹，不选中。子夹装在 .subfold 壳里，动壳高做动画
  tree.querySelectorAll('[data-fold]').forEach((el) => {
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const nm = el.dataset.fold;
      const set = state.foldCollapsed || (state.foldCollapsed = new Set());
      const shut = set.has(nm);
      if (shut) set.delete(nm); else set.add(nm);
      el.textContent = shut ? '▾' : '▸';
      slideHeight(el.closest('.folderrow')?.nextElementSibling, shut);
    });
  });
  // 账号名：点一下只展开/收起（手风琴），右键才是账户菜单。
  // 这里不重绘整个侧栏，改成原地改 .acc/.caret 状态 + 动 .accfold 壳高，
  // 展开、收起才有过渡；其余账号同时滑回去。
  // 展开后该行的未读角标要摘掉（细数由下面的文件夹行显示），收起时再挂回去
  const setAccBadge = (el, n) => {
    const old = el.querySelector('.accbadge');
    if (old) old.remove();
    if (!n) return;
    const b = document.createElement('span');
    b.className = 'accbadge';
    b.title = `这个邮箱还有 ${n} 封未读`;
    b.textContent = n > 99 ? '99+' : String(n);
    el.querySelector('.accstar')?.before(b) ?? el.append(b);
  };
  tree.querySelectorAll('.acc[data-acc]').forEach((el) => {
    el.addEventListener('click', () => {
      const id = Number(el.dataset.acc);
      const wasOpen = !state.openAll && Number(state.openAcc) === id;
      state.openAll = false;
      if (wasOpen) {
        state.openAcc = null;
        el.classList.remove('open');
        el.querySelector('.caret')?.classList.remove('open');
        slideHeight(tree.querySelector(`.accfold[data-accfold="${id}"]`), false);
        setAccBadge(el, Number((state.accUnreadMap || {})[String(id)] || 0));
        return;
      }
      state.openAcc = id;
      tree.querySelectorAll('.acc[data-acc]').forEach((other) => {
        const oid = Number(other.dataset.acc);
        if (oid !== id) {
          other.classList.remove('open');
          other.querySelector('.caret')?.classList.remove('open');
          slideHeight(tree.querySelector(`.accfold[data-accfold="${oid}"]`), false);
          setAccBadge(other, Number((state.accUnreadMap || {})[String(oid)] || 0));
        }
      });
      el.classList.add('open');
      el.querySelector('.caret')?.classList.add('open');
      // 展开的这一行不挂未读角标（数字看下面各文件夹行）
      setAccBadge(el, 0);
      slideHeight(tree.querySelector(`.accfold[data-accfold="${id}"]`), true);
      // 展开就等于进这个账号的收件箱（跟普通版一致），不再只把夹子拉开、视图还停在别的账户上
      const inbox = (state.folders || []).find((f) => Number(f.account_id) === id && f.role === 'inbox');
      if (inbox) selectFolder(Number(inbox.id));
      // 一个文件夹都没有（OAuth 账号刚授权、或以前列夹失败过）：展开时顺手去服务器拉一次
      const hasFolders = state.folders.some((f) => Number(f.account_id) === id && f.role !== 'all');
      if (!hasFolders) {
        const box = tree.querySelector(`.accfold[data-accfold="${id}"]`);
        if (box) {
          box.innerHTML = '<div class="foldhint">正在列文件夹…</div>';
          slideHeight(box, true);
        }
        api('refresh_folders', { accountId: id })
          .then(async () => {
            await loadTree();
            state.openAcc = id;
            renderSidebar();
          })
          .catch((e) => {
            if (box) box.innerHTML = `<div class="foldhint">列文件夹失败：${esc(String(e))}</div>`;
            slideHeight(box, true);
          });
      }
    });
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      openAccountMenu(e, Number(el.dataset.acc));
    });
    // 行尾那个 ⋯ 跟右键同一份菜单（普通版账户行右端也有）
    el.querySelector('.accmore')?.addEventListener('click', (e) => {
      e.stopPropagation();
      const r = e.currentTarget.getBoundingClientRect();
      openAccountMenu({ clientX: r.left, clientY: r.bottom, preventDefault() {} }, Number(el.dataset.acc));
    });
    // 行尾 ★：点一下＝设为/取消常用（收件箱进上面那格「常用收件箱」）
    el.querySelector('.accstar')?.addEventListener('click', async (e) => {
      e.stopPropagation();
      const id = Number(el.dataset.acc);
      const acc = state.accounts.find((a) => Number(a.id) === id);
      if (!acc) return;
      const on = Number(acc.pinned) === 1;
      try {
        await api('set_account_pinned', { id, pinned: !on });
        // 本地就地改，别整棵重拉（重拉会把刚收完的未读数时序打乱）
        acc.pinned = on ? 0 : 1;
        renderSidebar();
        if (state.scope.kind === 'view' && String(state.scope.id) === 'inbox_all') await loadRows();
        toast(on ? '已取消常用' : '已设为常用，收件箱进了「常用收件箱」');
      } catch (err) { toast(`没设上：${err}`); }
    });
  });
  const expBtn = $('btnExpandAll');
  if (expBtn) expBtn.textContent = state.openAll ? '收起其他账号' : '展开全部账号';

  tree.querySelectorAll('[data-newfolder]').forEach((el) => {
    el.addEventListener('click', () => newFolder(Number(el.dataset.newfolder)));
  });

  tree.querySelectorAll('[data-folder]').forEach((el) => {
    const role = el.dataset.role || '';
    const inRole = !!role && state.scope.kind === 'view' && String(state.scope.id) === `${role}_all`
      && Number(state.scope.acc) === Number(el.dataset.roleacc);
    el.classList.toggle('on', inRole
      || (state.scope.kind === 'folder' && Number(el.dataset.folder) === Number(state.scope.id)));
    el.addEventListener('click', () => {
      // 同名系统夹有两个真文件夹时，点一行就按 role 跨夹看（右键菜单还是对主夹操作）
      if (role) selectRoleView(role, Number(el.dataset.roleacc));
      else selectFolder(Number(el.dataset.folder));
    });
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      openFolderMenu(e, Number(el.dataset.folder));
    });
  });

  // 账户下的「我的文件夹」「标签」两个分组：点箭头或点名字都开合（跟「所有邮箱」一个手感）
  const toggleGrp = (key) => {
    const set = state.grpOpen || (state.grpOpen = new Set());
    if (set.has(key)) set.delete(key); else set.add(key);
    renderSidebar();
    refreshQuickCounts().catch(() => {});
  };
  tree.querySelectorAll('[data-grp]').forEach((el) => {
    el.addEventListener('click', (e) => { e.stopPropagation(); toggleGrp(el.dataset.grp); });
    el.addEventListener('contextmenu', (e) => { e.preventDefault(); openGrpMenu(e, el.dataset.grp); });
  });
  tree.querySelectorAll('[data-grpbtn]').forEach((el) => {
    el.addEventListener('click', (e) => { e.stopPropagation(); toggleGrp(el.dataset.grpbtn); });
    el.addEventListener('contextmenu', (e) => { e.preventDefault(); openGrpMenu(e, el.dataset.grpbtn); });
  });

  // 账户下「标签」里的每一行：只看这个邮箱里带这个标签的邮件
  tree.querySelectorAll('[data-labelacc]').forEach((el) => {
    el.addEventListener('click', () => {
      closeGroup(true);
      state.filter = null;
      state.cat = '';
      state.scope = { kind: 'label', id: el.dataset.label, acc: Number(el.dataset.labelacc) };
      state.current = null;
      renderSidebar();
      loadRows();
    });
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      openLabelMenu(e, el.dataset.label, Number(el.dataset.labelacc));
    });
  });

  // 账号名拖着排顺序：WebView2 的原生 HTML5 拖拽经常起不来（元素被重绘顶掉更拖不动），
  // 所以这里只记下按下的那一行，真正的移动 / 落点交给 initAccDrag() 里的 pointer 逻辑。
  tree.querySelectorAll('.acc[data-acc]').forEach((el) => {
    el.addEventListener('pointerdown', (e) => {
      if (e.button !== 0) return;
      if (e.target.closest('.accstar, .accmore, .caret')) return;
      state.accDrag = { id: Number(el.dataset.acc), el, y0: e.clientY, started: false, target: null };
    });
  });
}

/* 侧栏账号拖动排序：自己算，跟 HTML5 拖拽和 DOM 重绘都解耦 */
function initAccDrag() {
  if (state.accDragBound) return;
  state.accDragBound = true;
  const tree = $('tree');
  const clearMarks = () => {
    tree.querySelectorAll('.acc[data-acc]').forEach((x) => x.classList.remove('dropbefore', 'dropafter'));
  };
  document.addEventListener('pointermove', (e) => {
    const d = state.accDrag;
    if (!d) return;
    if (!d.started) {
      if (Math.abs(e.clientY - d.y0) < 5) return;
      d.started = true;
      d.el.classList.add('dragging');
      document.body.style.userSelect = 'none';
      document.body.style.cursor = 'grabbing';
    }
    e.preventDefault();
    const rows = [...tree.querySelectorAll('.acc[data-acc]')].filter((x) => x !== d.el);
    let hit = null;
    for (const x of rows) {
      const r = x.getBoundingClientRect();
      if (e.clientY >= r.top && e.clientY <= r.bottom) {
        hit = { x, after: e.clientY - r.top > r.height / 2 };
        break;
      }
    }
    clearMarks();
    if (hit) hit.x.classList.add(hit.after ? 'dropafter' : 'dropbefore');
    d.target = hit;
  });
  // 拖动结束顺手把紧随其后的那一下 click 吞掉，不然松手就把账号折叠/展开了
  document.addEventListener('click', (e) => {
    if (Date.now() < (state.accDragMute ?? 0)) {
      e.stopPropagation();
      e.preventDefault();
    }
  }, true);
  document.addEventListener('pointerup', async () => {
    const d = state.accDrag;
    state.accDrag = null;
    if (!d) return;
    d.el.classList.remove('dragging');
    document.body.style.userSelect = '';
    document.body.style.cursor = '';
    clearMarks();
    if (!d.started) return;
    state.accDragMute = Date.now() + 200;
    const flush = () => {
      if (state.sidebarDirty) { state.sidebarDirty = false; renderSidebar(); }
    };
    const from = d.id;
    if (!d.target) return flush();
    const to = Number(d.target.x.dataset.acc);
    if (!from || from === to) return flush();
    const order = state.accounts.map((a) => Number(a.id)).filter((id) => id !== from);
    const at = order.indexOf(to);
    order.splice(d.target.after ? at + 1 : at, 0, from);
    try {
      await api('set_account_order', { ids: order });
      await loadTree();
      toast('账号顺序已保存');
    } catch (err) {
      toast(`保存顺序失败：${err}`);
    }
    flush();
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
  // 标了星标的：日期前面一颗红心（跟读信页那颗心同一个意思）
  const heart = r.flagged ? '<span class="flagheart" title="已加星标">♥</span>' : '';
  // 跨账户视图才标「这封属于哪个邮箱」；文件夹视图和「某邮箱里的视图」都不用标
  const acct = opts.showAccount ? `<span class="acct">${esc(r.account_email || '')}</span>` : '';
  // 普通版把标签显示成主题后面的蓝色 `#订阅`，不是灰底小徽章
  const tags = String(r.labels || '').split(',').map((x) => x.trim()).filter(Boolean)
    .map((x) => `<span class="tag">#${esc(x)}</span>`).join('');
  // 聚合列表里的行更紧凑：头像缩成 18px 塞在标题行开头，不再单占一列
  const avatar = `<div class="avatar${opts.compact ? ' sm' : ''}" style="background:${color}">${esc(initial)}</div>`;
  // 手动并过的组（规则带 group，比如「中国石化」里又收了安徽石化）：发件人那一列显示**组名**，
  // 否则组头会跟着"最新那封是谁发的"变来变去。单关键词的老组还是照旧显示发件人。
  const isRuleHead = !opts.compact && !!r.rule?.group;
  const fromText = isRuleHead ? esc(r.rule.group) : esc(r.from_name || r.from_addr);
  const fromTip = isRuleHead && (r.aggRules?.length ?? 0) > 1
    ? ` title="这组含：${esc(r.aggRules.map((x) => x.kw).join('、'))}"` : '';
  return `
    <div class="row${opts.compact ? ' compact' : ''}${unread ? ' unread' : ''}${opts.on ? ' on' : ''}${opts.pick ? ' pick' : ''}" data-id="${r.id}">
      ${opts.compact ? '' : avatar}
      <div class="lines">
        <div class="l1">
          ${opts.compact ? avatar : ''}
          <span class="from${isRuleHead ? ' gname' : ''}"${fromTip}>${fromText}</span>
          ${clip}
          <span class="subj">${esc(r.subject || '（无主题）')}</span>
          ${tags}
          <span class="grow"></span>
          ${badge}
          ${heart}
          <span class="date">${fmtDate(r.date_ts)}</span>
        </div>
        <div class="l2">
          <span class="snip">${esc(r.snippet || '')}</span>
          ${acct}
        </div>
      </div>
    </div>`;
}

function currentRows() {
  if (state.group) {
    const byId = new Map(state.allRows.map((r) => [r.id, r]));
    // 规则组摊开时是从库里取的整组，里面多数不在当前这一页里，得一并认
    if (state.aggRows) {
      for (const [id, r] of state.aggRows) if (!byId.has(id)) byId.set(id, r);
    }
    const rows = state.group.ids.map((id) => byId.get(id)).filter(Boolean);
    rows.sort((a, b) => (state.group.oldFirst ? a.date_ts - b.date_ts : b.date_ts - a.date_ts));
    return rows.map((r) => ({ ...r, ids: [r.id] }));
  }
  return groupRows(state.allRows);
}

/* 列表行的事件：主列表和聚合层共用一份 */
function bindRows(box, rows) {
  box.querySelectorAll('.row').forEach((el) => {
    el.addEventListener('click', (ev) => {
      const row = rows.find((x) => Number(x.id) === Number(el.dataset.id));
      if (!row) return;
      // 聚合视图下点背景列表（左边缘露出那一列头像）＝退出聚合，回主列表
      if (state.group && box !== $('glist')) { closeGroup(); return; }
      // Ctrl / Cmd 点＝加/减选，Shift 点＝从锚点到这一点整段选
      if (ev.ctrlKey || ev.metaKey) {
        const id = Number(row.id);
        if (state.picked.has(id)) state.picked.delete(id); else state.picked.add(id);
        state.pickAnchor = id;
        renderList();
        return;
      }
      if (ev.shiftKey && state.pickAnchor) {
        const ids = rows.map((x) => Number(x.id));
        const a = ids.indexOf(Number(state.pickAnchor));
        const b = ids.indexOf(Number(row.id));
        if (a >= 0 && b >= 0) {
          for (const id of ids.slice(Math.min(a, b), Math.max(a, b) + 1)) state.picked.add(id);
          renderList();
          return;
        }
      }
      if (state.picked.size) { state.picked.clear(); }
      selectRow(row);
    });
    // 右键：不动当前阅读区，只弹这一行的菜单
    el.addEventListener('contextmenu', (e) => {
      e.preventDefault();
      const row = rows.find((x) => Number(x.id) === Number(el.dataset.id));
      // 右键点在多选集合里的一行：菜单按整批走
      if (row && state.picked.has(Number(row.id)) && state.picked.size > 1) {
        openContextMenu(e, { ...row, ids: [...state.picked] });
        return;
      }
      if (row) openContextMenu(e, row);
    });
  });
}

/* 聚合层的位置：从列表顶部起，左边让出主列表头像那一列（12 padding + 44 头像） */
function placeGlist() {
  const gl = $('glist');
  const col = document.querySelector('.listcol');
  const list = $('list');
  if (!gl || !col || !list || gl.hidden) return;
  const c = col.getBoundingClientRect();
  const l = list.getBoundingClientRect();
  gl.style.top = Math.max(0, Math.round(l.top - c.top)) + 'px';
}

function renderList() {
  const rows = currentRows();
  const list = $('list');
  const gl = $('glist');
  const optsOf = (r) => ({
    on: state.current && Number(state.current.id) === Number(r.id),
    pick: state.picked.has(Number(r.id)),
    // 只看某个邮箱的视图时不用再标所属邮箱（整列都是它的）
    showAccount: state.scope.kind === 'view' && !state.scope.acc,
  });

  if (state.group && gl) {
    // 底下那份主列表不撤，聚合成一层压在它右边，左边缘露出头像
    const under = groupRows(state.allRows);
    list.innerHTML = under.map((r) => rowHtml(r, optsOf(r))).join('') || '<div class="empty">这里没有邮件</div>';
    list.classList.add('behind');
    const keep = gl.scrollTop;
    gl.hidden = false;
    gl.innerHTML = rows.map((r) => rowHtml(r, { ...optsOf(r), compact: true })).join('') || '<div class="empty">这里没有邮件</div>';
    gl.scrollTop = keep;
    bindRows(gl, rows);
    bindRows(list, under);
  } else {
    list.classList.remove('behind');
    if (gl) { gl.hidden = true; gl.innerHTML = ''; }
    // 分页尾巴：正在接下一批 / 已经到底了
    const tail = state.loadingMore
      ? '<div class="listmore">正在接下一批…</div>'
      : (state.noMore && state.allRows.length > pageSize() ? '<div class="listmore">已经到底了</div>' : '');
    list.innerHTML = (rows.map((r) => rowHtml(r, optsOf(r))).join('') || '<div class="empty">这里没有邮件</div>') + tail;
    bindRows(list, rows);
  }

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
  renderPickBar();
  // 规则组的角标要按全量算：先按已加载的量画出来，全量拿回来再刷一次
  if (!state.group) {
    const need = rows.filter((h) => h.rule && !state.aggFull.get(aggCacheKey(h.aggRules, h.account_id)));
    if (need.length) {
      Promise.all(need.map((h) => aggFullRows(h.aggRules, h.account_id))).then((res) => {
        if (state.group) return;
        if (res.some((x) => x && x.length)) renderList();
      });
    }
  }
  // 多选条插在头部下面会把列表往下顶，位置得等它插完再量
  if (state.group) placeGlist();
}

/* 多选时列表头上方那条：已选几封 + 批量动作 */
function renderPickBar() {
  const old = document.getElementById('km-pickbar');
  const n = state.picked.size;
  if (!n) { if (old) old.remove(); return; }
  if (old) { old.querySelector('b').textContent = `已选 ${n} 封`; return; }
  const bar = document.createElement('div');
  bar.id = 'km-pickbar';
  bar.className = 'pickbar';
  const lab = document.createElement('b');
  lab.textContent = `已选 ${n} 封`;
  bar.appendChild(lab);
  const ids = () => [...state.picked].map(Number);
  const acts = [
    ['标为已读', async () => { await markMany(ids(), true); state.picked.clear(); renderList(); }],
    ['标为未读', async () => { await markMany(ids(), false); state.picked.clear(); renderList(); }],
    ['加星标', async () => {
      await api('set_flagged', { ids: ids(), flagged: true });
      ids().forEach((id) => { const r = state.allRows.find((x) => Number(x.id) === id); if (r) r.flagged = 1; });
      state.picked.clear(); renderList();
    }],
    ['移动到…', async () => { const keep = ids(); state.picked.clear(); renderList(); await moveTo(keep); }],
    ['归档', async () => {
      await api('archive_messages', { ids: ids() });
      state.picked.clear(); state.current = null;
      await loadTree(); await loadRows();
    }],
    ['删除…', async () => {
      if (!(await askConfirm(`删除选中的 ${n} 封邮件？本地直接删掉，之后再收取也不会拉回来。`))) return;
      await api('delete_messages', { ids: ids() });
      state.picked.clear(); state.current = null;
      await loadTree(); await loadRows();
    }],
    ['取消选择', () => { state.picked.clear(); renderList(); }],
  ];
  for (const [label, fn] of acts) {
    const b = document.createElement('button');
    b.className = 'ghost';
    b.textContent = label;
    b.addEventListener('click', () => { fn().catch((e) => { $('listSub').textContent = `${label}失败：${e}`; }); });
    bar.appendChild(b);
  }
  document.querySelector('.listhead').after(bar);
}

/* 标签栏：把库里的标签排成一列，点了就只看这个标签的邮件 */
async function renderLabelBar() {
  const bar = $('labelBar');
  if (!bar) return;
  let items = [];
  try {
    items = (await api('labels_list')) ?? [];
  } catch { items = []; }
  if (!items.length) { bar.innerHTML = ''; bar.hidden = true; return; }
  bar.hidden = false;
  bar.innerHTML = items.map((l) => `
    <button class="lrow" data-label="${esc(l.label ?? l.name)}">
      <span>${esc(l.label ?? l.name)}</span><em>${l.count ?? 0}</em>
    </button>`).join('');
  bar.querySelectorAll('[data-label]').forEach((el) => {
    el.classList.toggle('on', state.scope.kind === 'label' && state.scope.id === el.dataset.label);
    el.addEventListener('click', () => {
      clearQuick();
      bar.querySelectorAll('.lrow').forEach((x) => x.classList.remove('on'));
      el.classList.add('on');
      closeGroup(true);
      state.filter = null;
      state.scope = { kind: 'label', id: el.dataset.label };
      state.current = null;
      loadRows();
    });
  });
}

function scopeTitle() {
  if (state.scope.kind === 'folder') {
    const f = state.folders.find((x) => Number(x.id) === Number(state.scope.id));
    if (f) {
      const acc = state.accounts.find((a) => Number(a.id) === Number(f.account_id));
      return `${folderLabel(f)}${acc ? ' · ' + acc.email : ''}`;
    }
  }
  const labels = {
    inbox_all: '常用收件箱', unread_all: '所有未读', flagged_all: '所有红旗', drafts_all: '所有草稿',
    notes_all: '备注邮件', todos_all: '待办邮件', recent_all: '最近查看',
    snoozed_all: '稍后处理', attach_all: '带附件的邮件', all_all: '所有邮件',
    junk_all: '垃圾邮件', trash_all: '已删除邮件',
  };
  if (state.scope.kind === 'label') {
    // 侧栏账户下点进来的标签：标题写「标签 · 订阅 · 邮箱」
    const a = state.scope.acc
      ? state.accounts.find((x) => Number(x.id) === Number(state.scope.acc)) : null;
    return `标签 · ${state.scope.id}${a ? ' · ' + a.email : ''}`;
  }
  const base = labels[state.scope.id] ?? '邮件';
  // 侧栏第三级：只看某个邮箱里的这个视图，标题后面挂上邮箱（普通版同样写「所有未读 · 邮箱」）
  if (state.scope.kind === 'view' && state.scope.acc) {
    const a = state.accounts.find((x) => Number(x.id) === Number(state.scope.acc));
    return a ? `${base} · ${a.email}` : base;
  }
  return base;
}

function groupTitle(row) {
  // 按规则聚起来的组，标题用组名（一组可能挂着好几个关键词，比如「中国石化」这家还收了安徽石化）
  if (row.ruleGroup || row.rule?.kw) {
    const name = row.ruleGroup || row.rule.kw;
    const n = (row.aggRules?.length ?? 0);
    return n > 1 ? `${name} 的邮件（${n} 个关键词）` : `${name} 的邮件`;
  }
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
  // 常用账户（侧栏 ★）：单独一张小表存着，读回来合到账户上
  try {
    const pins = (await api('pinned_accounts')) ?? [];
    const set = new Set(pins.map(Number));
    for (const a of state.accounts) a.pinned = set.has(Number(a.id)) ? 1 : 0;
  } catch { /* 老库还没这列时忽略 */ }
  // 每个账户用过的标签（侧栏「标签」那一组要用）：并行拉一次，别在渲染里现查
  try {
    const lists = await Promise.all(state.accounts.map((a) =>
      api('labels_list', { accountId: Number(a.id) }).catch(() => [])));
    const map = {};
    state.accounts.forEach((a, i) => {
      map[String(a.id)] = (lists[i] ?? []).map((l) => String(l.label ?? l.name ?? '')).filter(Boolean);
    });
    state.accLabels = map;
  } catch { state.accLabels = state.accLabels ?? {}; }
  // 开局落在哪个视图：默认「常用收件箱」（跨账号，只算 ★ 设为常用的账户）。
  // 一个常用账户都没设时它必然是空的，那就退回第一个账户的收件箱。
  // 注意得在 renderSidebar 之前定下来，不然侧栏高亮和列表对不上。
  const inbox = state.folders.find((f) => f.role === 'inbox') ?? state.folders[0];
  if (!state.scope.id) {
    const hasPinned = state.accounts.some((a) => Number(a.pinned));
    state.scope = (hasPinned || !inbox)
      ? { kind: 'view', id: 'inbox_all' }
      : { kind: 'folder', id: Number(inbox.id) };
  }
  renderSidebar();
  renderLabelBar().catch(() => {});
  refreshCats().catch(() => {});
  refreshStatus().catch(() => {});
}

/* 列表分页：一页多少封（设置 → 常规 → 列表每页，默认 500 封）。
   不设上限：想一次看几千封就填几千；只兜住 0 / 负数，最少按 50 封。 */
function clampPageSize(v) {
  const n = Math.round(Number(v) || 0);
  if (!n) return 500;
  return Math.max(50, n);
}
function pageSize() {
  return clampPageSize(state.settings?.page_size ?? 500);
}

async function loadRows(more = false) {
  if (!state.scope.id) { state.allRows = []; renderList(); return; }
  if (more && (state.loadingMore || state.noMore || state.group)) return;
  const fq = state.filter ? `${state.filter.kind}:${state.filter.value}` : '';
  const qt = filterTokens().join(' ');
  const catQ = state.cat ? `label:${state.cat}` : '';
  const kw = state.q.trim();
  const q = [fq, catQ, qt, kw].filter(Boolean).join(' ');
  renderFilterChip();
  applyQuickFilters();
  renderCats();
  // 追加下一页：从当前已有多少封往后取；否则从头取一页
  const limit = pageSize();
  const offset = more ? state.allRows.length : 0;
  if (more) state.loadingMore = true;
  let got = null;
  if (state.scope.kind === 'folder') {
    const fid = Number(state.scope.id);
    // 搜索框里打了字就是全库搜（跨账号跨文件夹）；只是勾筛选/点分类则留在当前文件夹里
    got = (q
      ? await api('search', { ...(kw ? {} : { folderId: fid }), q, limit, offset })
      : await api('messages', { folderId: fid, limit, offset })) ?? [];
  } else if (state.scope.kind === 'label') {
    // 标签视图：标签存在 messages.labels 里（逗号分隔），用搜索语法查；
    // 从侧栏账户下点进来时会带上 acc，只在这个邮箱里查
    const acc = state.scope.acc ? ` acc:${Number(state.scope.acc)}` : '';
    const lq = [`label:${state.scope.id}`, acc.trim(), qt, catQ, kw].filter(Boolean).join(' ');
    got = (await api('search', { q: lq, limit, offset })) ?? [];
  } else {
    // 侧栏的固定视图（未读/红旗/草稿/备注/待办…）走 view / view_extra 命令，跨账号跨文件夹查
    const kind = String(state.scope.id);
    const acc = state.scope.acc ? Number(state.scope.acc) : null;
    got = kind === 'notes_all' || kind === 'todos_all' || kind === 'recent_all'
      ? (await api('view_extra', { kind: kind.replace('_all', ''), limit, offset })) ?? []
      : (await api('view', { kind, ...(acc ? { accountId: acc } : {}), limit, offset })) ?? [];
  }
  state.loadingMore = false;
  if (more) {
    // 收信插进来会让 offset 偏一点，按 id 去个重再追加
    const have = new Set(state.allRows.map((r) => Number(r.id)));
    const add = got.filter((r) => !have.has(Number(r.id)));
    state.allRows = state.allRows.concat(add);
  } else {
    state.allRows = got;
  }
  // 这一批不够一页，说明后面没有了
  state.noMore = got.length < limit;
  const accOf = new Map(state.accounts.map((a) => [Number(a.id), a.email]));
  state.allRows.forEach((r) => { r.account_email = accOf.get(Number(r.account_id)) ?? ''; });
  refreshStatus().catch(() => {});
  renderFilterChip();
  renderList();
  if (more) return;
  const first = currentRows()[0];
  if (state.current && state.current.id && !currentRows().some((r) => Number(r.id) === Number(state.current.id))) {
    // 换了文件夹 / 搜索后，原来选中的那封已经不在列表里了
    state.current = null;
  }
  if (!state.current) {
    // 不再自动选中第一封：一进收件箱就自动打开读信、顺手标已读，用户很反感。
    // 没有选中项时右栏也收起来，默认只留「侧栏 + 中栏」两栏。
    renderList();
    setPaneOpen(false);
  } else {
    renderList();
  }
}

/* 滚到这一批最后一封附近，自动接下一批（每批多少封跟设置里的「列表每页」一致） */
function loadMoreRows() {
  if (state.group || state.loadingMore || state.noMore) return;
  const list = $('list');
  if (!list) return;
  // 列表还没铺满一屏（总共就几封），不必再拉
  if (list.scrollHeight <= list.clientHeight + 8) return;
  const keep = list.scrollTop;
  loadRows(true).then(() => { list.scrollTop = keep; }).catch(() => {});
}
function bindListPaging() {
  const list = $('list');
  if (!list || list.dataset.paged) return;
  list.dataset.paged = '1';
  list.addEventListener('scroll', () => {
    if (state.group) return;
    // 还剩不到一屏的三分之一就开始接，滚动手感不会卡在底部等
    if (list.scrollHeight - list.scrollTop - list.clientHeight < list.clientHeight * 0.35) loadMoreRows();
  });
}

function selectFolder(id) {
  closeGroup(true);
  clearQuick();                       // 从视图切到文件夹，左侧「所有未读」这类高亮要一起收掉
  state.filter = null;                // 换文件夹＝换场景，筛选条一起收掉
  state.scope = { kind: 'folder', id };
  state.current = null;
  renderSidebar();
  loadRows();
}

/* 同 role 的两个真文件夹（163 的「垃圾邮件」＋ Junk）并成一行后点进来：
   走 role 视图（junk_all / trash_all…）＋ 只看这个邮箱，两边夹里的信一起列出来 */
function selectRoleView(role, accId) {
  closeGroup(true);
  clearQuick();
  state.filter = null;
  state.scope = { kind: 'view', id: `${role}_all`, acc: Number(accId) };
  state.current = null;
  renderSidebar();
  loadRows();
}

/* --------------------------------------------- 聚合筛选（只看某个发件人 / 关键词）
   普通版那套「筛选」条：选中条件后列表只剩命中的信，顶上一个可取消的 chip。 */
function setFilter(kind, value, label) {
  const v = String(value ?? '').trim();
  if (!v) return;
  state.filter = { kind, value: v, label: label || v };
  closeGroup(true);
  state.current = null;
  loadRows();
}

function clearFilter() {
  if (!state.filter) return;
  state.filter = null;
  state.current = null;
  loadRows();
}

function renderFilterChip() {
  const chip = $('chipActive');
  if (!chip) return;
  if (!state.filter) { chip.hidden = true; return; }
  chip.hidden = false;
  $('chipActiveText').textContent = `筛选：${state.filter.label}`;
  if (!chip.dataset.bound) {
    chip.dataset.bound = '1';
    chip.addEventListener('click', () => clearFilter());
  }
}

function clearQuick() {
  document.querySelectorAll('.qrow').forEach((x) => x.classList.remove('on'));
}

/* ------------------------------------------------- 列表顶上的分类页签
   普通版那排「全部 / 推广 / 订阅 / 账单」＝「全部」+ 库里用过的标签。
   宽度摆不下的收进「更多 N」，窗口拉宽又自动回到行上。 */
async function refreshCats() {
  try {
    state.catLabels = ((await api('labels_list')) ?? [])
      .map((l) => String(l.label ?? l.name ?? '')).filter(Boolean);
  } catch { state.catLabels = state.catLabels ?? []; }
  renderCats();
}

function setCategory(name) {
  // 跟普通版一样：分类页签只是「在当前范围里再按标签筛一层」，
  // 不动 scope（点「全部」就回到这个文件夹/视图的全部邮件）
  state.cat = String(name || '');
  state.current = null;
  renderCats();
  loadRows();
}

function renderCats() {
  const box = $('cats');
  if (!box) return;
  const cur = String(state.cat || '');
  const names = ['', ...(state.catLabels ?? [])];
  box.innerHTML = names.map((n) => `
    <button class="chip cat${n === cur ? ' on' : ''}" data-cat="${esc(n)}">${esc(n || '全部')}</button>`).join('')
    + '<button class="chip cat" id="catMoreBtn" hidden>更多</button>';
  box.querySelectorAll('button.cat[data-cat]').forEach((b) => {
    b.addEventListener('click', () => setCategory(b.dataset.cat));
  });
  // 刚插进 DOM 时 clientWidth 可能还是 0，等这一帧排好再收一次
  requestAnimationFrame(clipCats);
  setTimeout(clipCats, 60);
}

function clipCats() {
  const box = $('cats');
  if (!box) return;
  // 预算＝整条顶栏减去别的控件（跟普通版 _cat_budget 一个算法），
  // 不能拿 box.clientWidth：它是 flex 项，被挤压后算出来永远装不下
  const bar = box.parentElement;
  const budget = bar ? catBudget(box) : 0;
  const more = $('catMoreBtn');
  if (!more) return;
  const all = [...box.querySelectorAll('button.cat[data-cat]')];
  // 窗口变宽后要把之前收起来的放回来，所以每次都从「全显示」重算
  all.forEach((b) => { b.hidden = false; });
  const pick = (limit) => {
    const rest = [];
    let used = 0;
    for (const b of all) {
      used += b.offsetWidth + 4;
      if (limit && used > limit) { b.hidden = true; rest.push(b.dataset.cat); }
    }
    return rest;
  };
  let rest = pick(budget);
  if (rest.length) {
    // 有「更多 N」这枚按钮时它自己也占地方，按更紧的预算再收一遍
    all.forEach((b) => { b.hidden = false; });
    rest = pick(Math.max(120, budget - 76));
  }
  if (!rest.length) { more.hidden = true; return; }
  more.hidden = false;
  more.textContent = `更多 ${rest.length}`;
  more.onclick = (e) => {
    e.stopPropagation();
    const items = [['全部', () => setCategory('')], ...rest.map((n) => [n, () => setCategory(n)])];
    const r = more.getBoundingClientRect();
    showCtxMenu({ clientX: r.left, clientY: r.bottom + 2, preventDefault() {}, stopPropagation() {} }, items);
  };
}

function catBudget(box) {
  const bar = box.parentElement;
  if (!bar) return 0;
  let fixed = 0;
  for (const el of bar.children) {
    if (el === box) continue;
    if (el.hidden) continue;
    // .grow 是那根撑开剩余空间的弹簧，offsetWidth 等于全部空隙，算进来预算就成 0 了
    if (el.classList && el.classList.contains('grow')) continue;
    const cs = getComputedStyle(el);
    if (cs.display === 'none') continue;
    fixed += el.offsetWidth + 4;
  }
  const cs = getComputedStyle(bar);
  const pad = parseFloat(cs.paddingLeft || 0) + parseFloat(cs.paddingRight || 0);
  return Math.max(140, bar.clientWidth - fixed - pad - 8);
}

window.addEventListener('resize', () => { setTimeout(clipCats, 80); setTimeout(placeGlist, 90); });

/* 普通版那排「筛选 ▾」：仅未读 / 仅红旗 / 含附件 / @我 可以叠着勾，
   勾上几项就在旁边挂一枚「N 项筛选」。 */
const QUICK_FILTERS = [
  ['unread', '仅未读', '只看还没读过的', 'is:unread'],
  ['flagged', '仅红旗', '只看标了星标的', 'is:flagged'],
  ['attach', '含附件', '只看带附件的', 'has:attachment'],
  ['tome', '@我', '只看收件人里带上这个邮箱自己的', null],
];

function filterTokens() {
  const f = state.filters || {};
  const out = [];
  for (const [key, , , tok] of QUICK_FILTERS) {
    if (!f[key]) continue;
    if (key === 'tome') {
      const acc = scopeAccountEmail();
      if (acc) out.push(`to:${acc}`);
      continue;
    }
    out.push(tok);
  }
  return out;
}

function scopeAccountEmail() {
  if (state.scope.kind === 'folder') {
    const fo = state.folders.find((x) => Number(x.id) === Number(state.scope.id));
    const acc = fo && state.accounts.find((a) => Number(a.id) === Number(fo.account_id));
    return acc ? acc.email : '';
  }
  if (state.scope.kind === 'view' && state.scope.id === 'inbox_all') return '';
  return '';
}

function quickFilterCount() {
  const f = state.filters || {};
  return QUICK_FILTERS.filter(([k]) => f[k]).length;
}

function applyQuickFilters() {
  const n = quickFilterCount();
  const badge = $('filterBadge');
  if (!badge) return;
  if (!n) { badge.hidden = true; badge.textContent = ''; return; }
  badge.hidden = false;
  badge.textContent = `${n} 项筛选`;
}

function openChipFilterMenu(anchor) {
  const f = (state.filters ||= {});
  const items = QUICK_FILTERS.map(([key, label, , tok]) => {
    const on = !!f[key];
    const disabled = key === 'tome' && !scopeAccountEmail();
    return [on ? `✓ ${label}` : `  ${label}`, () => {
      if (disabled) { toast('「@我」要先选中某个邮箱的文件夹'); return; }
      f[key] = !f[key];
      applyQuickFilters();
      loadRows();
    }];
  });
  items.push('-');
  items.push(['清空筛选', () => {
    state.filters = {};
    applyQuickFilters();
    loadRows();
  }]);
  const r = anchor.getBoundingClientRect();
  showCtxMenu({ clientX: r.left, clientY: r.bottom + 2, preventDefault() {}, stopPropagation() {} }, items);
}

/* 「收件箱 ▾」：直接从顶上跳到任意账户的常用文件夹，不用回侧栏翻 */
function openChipFolderMenu(anchor) {
  const items = [];
  const order = ['inbox', 'starred', 'sent', 'drafts', 'junk', 'trash'];
  for (const acc of state.accounts) {
    const mine = state.folders.filter((x) => Number(x.account_id) === Number(acc.id));
    if (!mine.length) continue;
    const rows = [];
    for (const role of order) {
      const fo = mine.find((x) => (x.role || '') === role);
      if (!fo) continue;
      const on = state.scope.kind === 'folder' && Number(state.scope.id) === Number(fo.id);
      rows.push([on ? `✓ ${folderLabel(fo)}` : `  ${folderLabel(fo)}`, () => selectFolder(Number(fo.id))]);
    }
    // 自建夹（有子夹时带上缩进）
    for (const fo of mine.filter((x) => !x.role)) {
      const on = state.scope.kind === 'folder' && Number(state.scope.id) === Number(fo.id);
      const pad = '　'.repeat(Math.max(0, Number(fo.depth || 0)));
      rows.push([on ? `✓ ${pad}${folderLabel(fo)}` : `  ${pad}${folderLabel(fo)}`, () => selectFolder(Number(fo.id))]);
    }
    if (!rows.length) continue;
    if (items.length) items.push('-');
    items.push([acc.email, null]);
    items.push(...rows);
  }
  const r = anchor.getBoundingClientRect();
  showCtxMenu({ clientX: r.left, clientY: r.bottom + 2, preventDefault() {}, stopPropagation() {} }, items);
}

async function selectRow(row) {
  if (!state.group && state.mode !== 'none' && (row.ids?.length ?? 0) > 1) {
    openGroup(row);
    return;
  }
  state.current = row;
  renderList();
  setPaneOpen(true);          // 点开一封才把右栏拉出来（窗口往右长，不挤中栏）
  await openMail(row.id);
}

/* 列表换内容时的过渡：进聚合从右推到左，返回主列表反过来。
   直接给元素加一次性的 animation class，animationend 后摘掉，避免下次不重播。 */
function animList(dir = 1, el = null) {
  const target = el ?? $('glist');
  if (!target) return;
  target.classList.remove('slide-in', 'slide-back');
  void target.offsetWidth;             // 强制重排，同样的 class 再来一次也要重播
  target.classList.add(dir >= 0 ? 'slide-in' : 'slide-back');
  const done = () => target.classList.remove('slide-in', 'slide-back');
  target.addEventListener('animationend', done, { once: true });
  setTimeout(done, 400);
}

async function openGroup(row) {
  // 规则组：主列表只加载了一页，组里的老邮件不在内存里，先向后端要全量再摊开
  if (row.rule) {
    $('listSub').textContent = '正在取这一组的全部邮件…';
    const full = await aggFullRows(row.aggRules?.length ? row.aggRules : row.rule, row.account_id);
    if (full.length) {
      state.aggRows = state.aggRows || new Map();
      for (const r of full) state.aggRows.set(Number(r.id), r);
      state.group = { ids: full.map((r) => Number(r.id)), title: groupTitle(row), oldFirst: false, rowId: row.id };
      renderList();
      animList(1, $('glist'));
      return;
    }
  }
  state.group = { ids: row.ids.slice(), title: groupTitle(row), oldFirst: false, rowId: row.id };
  renderList();
  animList(1, $('glist'));
  // 聚合展开只是进二级列表，不自动打开第一封（会顺带标已读），等用户自己点
}

/* 把一组邮件当二级列表打开（不动全局聚合方式）。少于两封就没意义，直接给句话 */
function openLocalGroup(pool, seed, title, emptyMsg) {
  if (pool.length < 2) {
    $('listSub').textContent = emptyMsg;
    return;
  }
  pool.sort((a, b) => b.date_ts - a.date_ts);
  state.group = { ids: pool.map((r) => r.id), title, oldFirst: false, rowId: seed.id };
  state.current = null;
  renderList();
  animList(1, $('glist'));
}

/* 右键「聚合 ▸ 并进已有聚合…」：先挑一个组再加进去（组多了菜单列不下，改成弹选择） */
async function joinAggGroup(row) {
  const selfKw = ((row.from_name || '').trim() || (row.from_addr || '')).toLowerCase();
  const groups = aggGroupsOf(row.account_id)
    .filter((g) => !g.rules.some((r) => String(r.kw || '').toLowerCase() === selfKw));
  if (!groups.length) {
    toast('这个邮箱还没有可并的组，先「聚合这个发件人的所有邮件」建一个');
    return;
  }
  const name = await pick('并进哪一组',
    groups.map((g) => [g.name, g.name, `${g.rules.length} 条关键词`]),
    { grid: true, search: true, searchHint: '搜组名，或组里的任意关键词' });
  if (!name) return;
  const r = await addToAggGroup(row, name);
  if (!r.ok) {
    toast(r.reason || `没能并进「${name}」`);
    return;
  }
  await loadRows();
  toast(`「${r.kw}」已并进「${r.group}」这组`);
}

/* 右键组头「给这组再加个关键词…」：当场敲一个词（比如还没来过邮件的「XX 石化」），
   按发件人或主题含它都算，并进这一组 */
async function addKeywordToGroup(row, groupName) {
  const v = await ask('并进哪一组', '', `输入要并进「${groupName}」这组的发件人或关键词`);
  if (v === undefined) return;
  const kw = String(v).trim();
  if (!kw) return;
  const r = await addToAggGroup(row, groupName, kw, 'any');
  if (!r.ok) {
    toast(r.reason || '没加成');
    return;
  }
  await loadRows();
  toast(`「${kw}」已并进「${groupName}」这组`);
}

/* 把一条聚合规则记进这个账户（settings 的 agg_rules.<账户id>）。同 kind + 同关键词只留一条，
   重复点右键不会越加越多。group 给了就并进那个组（一组可以挂好几个关键词）。 */
async function saveAggRule(accId, kind, kw, group = '') {
  const id = Number(accId);
  if (!id) return false;
  const g = String(group ?? '').trim();
  let arr = [];
  try {
    const raw = state.settings?.[`agg_rules.${id}`];
    const got = raw ? JSON.parse(raw) : [];
    if (Array.isArray(got)) arr = got;
  } catch { arr = []; }
  const low = String(kw).toLowerCase();
  const dup = arr.some((r) => (r?.kind === 'subject' || r?.kind === 'any' ? r.kind : 'from') === kind
    && String(r?.kw ?? '').toLowerCase() === low);
  if (dup) return false;
  arr.push(g ? { kind, kw: String(kw), group: g } : { kind, kw: String(kw) });
  const key = `agg_rules.${id}`;
  await api('set_settings', { values: { [key]: JSON.stringify(arr) } });
  state.settings = { ...(state.settings ?? {}), [key]: JSON.stringify(arr) };
  state._aggCache?.delete(String(id));
  state.aggFull.clear();
  return true;
}

/* 这个账户现有的聚合组（组名 + 组里挂的关键词），「聚合 ▸ 并进某组」的候选；顺序跟规则一致 */
function aggGroupsOf(accId) {
  const out = [];
  const seen = new Set();
  for (const r of aggRulesOf(accId)) {
    const name = ruleGroupOf(r);
    const low = name.toLowerCase();
    if (seen.has(low)) continue;
    seen.add(low);
    out.push({ name, rules: aggRulesOf(accId).filter((x) => ruleGroupOf(x) === name) });
  }
  return out;
}

/* 把一封邮件的条件并进**已有的**聚合组（例：已经有「中国石化」一组，把安徽石化、XX 石化也并进去）。
   新词用发件人显示名（没有显示名就用地址）；这个词原来在别的组里就整个挪过来，不会两边都算。 */
async function addToAggGroup(seed, groupName, kwIn = '', kindIn = 'from') {
  const id = Number(seed?.account_id);
  const g = String(groupName ?? '').trim();
  const kind = (kindIn === 'any' || kindIn === 'subject') ? kindIn : 'from';
  const kw = String(kwIn ?? '').trim()
    || String(seed?.from_name || '').trim() || String(seed?.from_addr || '').trim();
  if (!id || !g || !kw) return { ok: false, reason: '没拿到可用的关键词' };
  let arr = [];
  try {
    const raw = state.settings?.[`agg_rules.${id}`];
    const got = raw ? JSON.parse(raw) : [];
    if (Array.isArray(got)) arr = got;
  } catch { arr = []; }
  // 老规则没写 group：组名就是它自己的关键词，升级成带 group 的，后面才好挂新词
  arr = arr.map((r) => {
    if (!r || !r.kw) return r;
    if (String(r.group ?? '').trim()) return r;
    return String(r.kw).toLowerCase() === g.toLowerCase() ? { ...r, group: g } : r;
  });
  const low = kw.toLowerCase();
  const idx = arr.findIndex((r) => String(r?.kw ?? '').toLowerCase() === low);
  if (idx >= 0) {
    const curGroup = String(arr[idx].group ?? '').trim() || String(arr[idx].kw);
    if (curGroup.toLowerCase() === g.toLowerCase()) return { ok: false, reason: '已经在这组里了', kw };
    arr[idx] = { ...arr[idx], group: g };          // 从原来那组挪过来
  } else {
    arr.push({ kind, kw, group: g });
  }
  const key = `agg_rules.${id}`;
  try {
    await api('set_settings', { values: { [key]: JSON.stringify(arr) } });
  } catch (e) {
    return { ok: false, reason: `规则没存上：${e}`, kw };
  }
  state.settings = { ...(state.settings ?? {}), [key]: JSON.stringify(arr) };
  state._aggCache?.delete(String(id));
  state.aggFull.clear();
  return { ok: true, kw, group: g };
}

/* 右键「聚合」：跟顶部那个全局「聚合」下拉不一样，这是按这一封的条件**存一条聚合规则**——
   存完主列表里命中的邮件就一直合成一组（不是只看一眼就散）。
   只在这一封邮件所在的这个邮箱里生效，不会把别家邮箱的混进来。
   这里的「发件人」指显示名（如 Google、中国石化），同一发件人换过的不同邮箱地址也算一家；
   没有显示名的才退回用邮箱地址。 */
async function groupHere(seed, kind) {
  const acc = Number(seed.account_id) || null;
  const nameOf = (r) => (String(r.from_name || '').trim() || String(r.from_addr || '').trim());
  const kw = kind === 'subject' ? normSubject(seed.subject) : nameOf(seed);
  if (!kw) {
    $('listSub').textContent = '这封邮件没有可用的聚合关键词';
    return;
  }
  let added = false;
  try {
    added = await saveAggRule(acc, kind, kw);
  } catch (e) {
    $('listSub').textContent = `聚合规则没存上：${e}`;
    return;
  }
  // 当前是「不聚合」时规则不参与分组，先切到按发件人，规则才看得见效果
  if (state.mode === 'none') {
    state.mode = 'sender';
    const btn = $('btnGroup');
    if (btn) btn.textContent = '聚合：按发件人';
  }
  await loadRows();
  const title = kind === 'subject'
    ? `${normSubject(seed.subject) || '同一主题'} 的所有邮件`
    : `${kw} 的所有邮件`;
  // 规则生效后主列表已经并成一组了，这里再把这一组当二级列表摊开看（跟原来点完的观感一致）
  // 这一页里可能只命中几封，摊开要按库里全量来
  const full = await aggFullRows({ kind: kind === 'subject' ? 'subject' : 'from', kw }, acc);
  if (full.length >= 2) {
    state.aggRows = state.aggRows || new Map();
    for (const r of full) state.aggRows.set(Number(r.id), r);
    state.group = { ids: full.map((r) => Number(r.id)), title, oldFirst: false, rowId: seed.id };
    state.current = null;
    renderList();
    animList(1, $('glist'));
  } else if (full.length === 1) {
    toast(`「${kw}」在库里只有这一封，先不成组`);
  }
  if (added) toast(`已把「${kw}」加进这个邮箱的聚合规则，以后这些邮件都并成一组`);
}

/* 右键「聚合自定义关键词」：当场输一个词，存成一条 any 规则（发件人或主题含它都算），
   并且先把这一组摊开看一眼 */
async function groupHereByKeyword(seed) {
  const kw = await ask('聚合关键词', '', '发件人或主题里含这个词的邮件合成一组（只在这个邮箱里找）');
  if (kw === undefined) return;
  const v = String(kw).trim();
  if (!v) return;
  const acc = Number(seed.account_id) || null;
  let added = false;
  try {
    added = await saveAggRule(acc, 'any', v);
  } catch (e) {
    $('listSub').textContent = `聚合规则没存上：${e}`;
    return;
  }
  if (state.mode === 'none') {
    state.mode = 'sender';
    const btn = $('btnGroup');
    if (btn) btn.textContent = '聚合：按发件人';
  }
  await loadRows();
  // any 规则＝发件人或主题含这个词，摊开也按库里全量
  const full = await aggFullRows({ kind: 'any', kw: v }, acc);
  if (full.length >= 2) {
    state.aggRows = state.aggRows || new Map();
    for (const r of full) state.aggRows.set(Number(r.id), r);
    state.group = { ids: full.map((r) => Number(r.id)), title: `${v} 的邮件`, oldFirst: false, rowId: seed.id };
    state.current = null;
    renderList();
    animList(1, $('glist'));
  }
  if (added) toast(`已把「${v}」加进这个邮箱的聚合规则`);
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
  animList(-1, $('list'));
}

/* ------------------------------------------------------------------ 读信 */
const LANGS = [['zh-CN', '中文'], ['en', '英文'], ['ja', '日文'], ['ko', '韩文'], ['ru', '俄文']];

async function openMail(id) {
  // 打开某封就一定把右侧栏亮出来（默认两栏，点开才展开）
  if (document.body.classList.contains('reader-off')) setPaneOpen(true);
  // 正文每次都是重新渲染的原文，上一个"这封已翻译"的标记就作废了
  state.trId = null;
  closeTrMenu();

  // dark 交给后端：暗色主题下先把邮件自带的浅色底去掉，不然白底白字看不清。
  // 「亮色 / 暗色阅读」是这一封自己的开关（state.readerDark + state.readerDarkId），
  // 换一封就回到跟随主题。以前它是全局的，一旦切成亮色稿，后面所有邮件都拿深灰字
  // 画在暗底上，整块正文看着就是空的。
  const forced = state.readerDarkId === Number(id) ? state.readerDark : undefined;
  const dark = typeof forced === 'boolean' ? forced : state.dark;
  const m = await api('mail', { id: Number(id), dark });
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

  // 远程图片默认挡掉（不加载＝不发请求、不被追踪），点「显示图片」才真的去拉。
  // 注意这一步必须在拼按钮之前做：按钮上的「显示图片（N）」要用到这里数出来的 N。
  let html = m.body_html || '';
  state.imgCount = 0;
  // 设置里「自动加载邮件里的图片」开着就原样渲染（跟普通版一样，默认开）；
  // 关掉时才把远程图片挡成占位，并给出「显示图片（N）」按钮。
  // 点过「显示图片」的那一封单独放行，不动全局设置。
  const allowImg = state.showImages || state.revealId === Number(m.id);
  if (html.trim() && !allowImg) {
    const r = stripRemoteImages(html);
    html = r.html;
    state.imgCount = r.count;
  }

  // 附件表里有就算（不再只看 has_attachment）：以前「从正文里抓文件」只写 attachments
  // 不写标记，抓成功了重新打开这封还是空条，白抓。
  const atts = (await api('attachments', { messageId: Number(m.id) })) ?? [];
  // 正文用 `cid:xxx` 引用的内嵌图（营销邮件基本都这样）：换成附件本体的 data URL，
  // 否则 iframe 里读不到 cid:，整封只剩几个裂图
  if (/cid:/i.test(html) && atts.some((a) => isImageAtt(a))) {
    html = await inlineCidImages(html, m, atts);
  }
  const speaking = state.speaking === Number(m.id);
  // 一行排下来：回复 / 转发 / 标为已读 / 稍后▾ / 待办▾ / 备注 / 删除 / 其他▾，往右才是图标钮
  const buttons = [
    ...readerRowActions(m, extra),
    [m.flagged ? '♥' : '♡', () => toggleFlag(m), { ico: true, heart: true, on: !!m.flagged, tip: m.flagged ? '取消星标' : '加星标（变成红心）' }],
    // 「译」：点一下在按钮下面弹语言菜单（不是居中的大框），选定后就地替换原文文字
    ['译', (b) => trMenu(b, m), { ico: true, on: state.trId === Number(m.id), tip: '翻译这封：选语言后译文直接落在原文位置上' }],
    [speaking ? '■' : '🔊', () => toggleSpeak(m), { ico: true, on: speaking, tip: speaking ? '停止朗读' : '用系统语音读这封' }],
    [dark ? '☀' : '☾', async () => {
      state.readerDarkId = Number(m.id);
      state.readerDark = !dark;
      await openMail(m.id);
      $('listSub').textContent = state.readerDark ? '正文按暗色显示' : '正文按亮色显示';
    }, { ico: true, tip: dark ? '正文改亮色（只影响这封的正文）' : '正文改暗色（只影响这封的正文）' }],
    ['▤', () => exportCurrent(m, 'image'), { ico: true, tip: '把整封存成一张长图 PNG' }],
    ['PDF', () => exportCurrent(m, 'pdf'), { ico: true, tiny: true, tip: '导出成 PDF' }],
    // 正文里的下载链接（发票 PDF／XML 这类）抓下来变成附件。
    // 跟「附件 N」这些文字按钮同一个样式，别用图标小方格，字会挤成一团
    ['获取', () => fetchBodyFiles(m), { tip: '把正文里的下载链接（发票 PDF／XML 等）抓下来，存进这封的附件' }],
    ...(m.has_attachment
      ? [[`附件 ${atts.length || ''}`.trim(), () => showAttachBar(atts, m), {
        // 数量做成蓝色小气泡，一眼能看出这封带了几个附件
        html: atts.length
          ? `附件<i class="cnt">${atts.length}</i>`
          : '附件',
        tip: `这封有 ${atts.length} 个附件`,
      }]]
      : []),
    // 邮件里的远程图片默认挡着（不加载＝不发请求、不被追踪），点一下才显示
    ...(state.imgCount > 0
      ? [[`显示图片（${state.imgCount}）`, async () => {
        state.revealId = Number(m.id);
        await openMail(m.id);
        $('listSub').textContent = '图片已加载';
      }]]
      : []),
  ];
  const actions = $('actions');
  actions.innerHTML = '';
  for (const [label, fn, opt] of buttons) {
    const b = document.createElement('button');
    // opt.html 用来塞小气泡（「附件」后面那个蓝色数字），其余还是纯文字
    if (opt?.html) b.innerHTML = opt.html; else b.textContent = label;
    if (opt?.ico) {
      b.className = 'ico' + (opt.tiny ? ' tiny' : '') + (opt.heart ? ' heart' : '') + (opt.on ? ' on' : '');
    }
    if (opt?.tip) b.title = opt.tip;
    // 点完别让事件继续冒泡到 document 的「点空白处关菜单」，否则菜单刚弹出来就被关掉
    b.addEventListener('click', (e) => { e.stopPropagation(); fn(b); });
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
  // 有附件的邮件默认把附件条摊开（不用先点「附件 N」），没附件就别留残条
  if (m.has_attachment && atts.length) renderAttachBar(atts, m);
  else document.getElementById('km-attachbar')?.remove();
  // 正文用亮色稿时整块给它铺白底，否则深灰字落在暗底上等于一片空白
  body.classList.toggle('paper-light', !dark);
  const oldTrans = document.getElementById('km-trans');
  if (oldTrans) oldTrans.remove();
  if (html.trim()) {
    const frame = document.createElement('iframe');
    // 脚本照样一律不跑；allow-same-origin 只是让外层能读一下正文的实际宽度，
    // 好判断这封是不是超宽、要不要给「拉宽」按钮（没有它就是个跨源空文档）
    frame.setAttribute('sandbox', 'allow-same-origin');
    // 暗色下邮件自带的「浅灰小字 / 白卡片」会糊成一片看不清：跟普通版一样，
    // 只做两件事——文字统一成阅读色（链接单独用强调色），浅色底去掉。
    // 绝不整页反色：品牌色、logo、图表都保持原样。
    const darkCss = dark ? `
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
      body{font:${Math.max(11, Math.min(22, Number(state.settings?.font_size ?? 14) || 14))}px/1.7 "Microsoft YaHei UI",sans-serif;color:${dark ? '#e6eaf2' : '#222'};margin:0;background:${dark ? 'transparent' : '#fff'}}
      /* 正文跟着右栏一起变宽（右栏拉宽、窗口拉宽都算），只在超宽屏上收一收，别拉成一整行 */
      .km-wrap{max-width:1600px;margin:0 auto}
      img{max-width:100%}
      ${darkCss}
    </style><div class="km-wrap"><div class="km-body">${html}</div></div>`;
    body.innerHTML = '';
    body.appendChild(frame);
    // 正文里的链接交给系统默认浏览器打开（见 bindMailLinks）
    bindMailLinks(frame);
    frame.addEventListener('load', () => bindMailLinks(frame));
    // 正文里横向溢出（宽表格 / 固定宽度的营销邮件）时，右下角给一枚「拉宽」按钮
    mountFitButton(frame, body);
  } else {
    body.innerHTML = `<pre style="white-space:pre-wrap;font:${Math.max(11, Math.min(22, Number(state.settings?.font_size ?? 14) || 14))}px/1.7 var(--font)">${esc(m.body_text || '（这封没有正文）')}</pre>`;
  }
}

/* 超宽邮件（宽表格、固定像素宽的营销邮件）：正文 iframe 里会横向滚出一条滚动条。
   在正文区右下角、压着那条滚动条右端给一枚按钮，点一下把窗口和阅读栏一起拉宽，
   直到不再出横向滚动条；窗口已经顶到屏幕边还装不下，就退一步把正文按比例缩小。 */
/* 正文 iframe 里的链接：一律交给系统默认浏览器（用户反馈点了没反应）。
   正文框是 sandbox="allow-same-origin" 且没给 allow-popups，邮件里 target="_blank" 的
   链接被拦掉，点了什么都不动；这里在文档上抢在浏览器前面接住点击。 */
function bindMailLinks(frame) {
  const d = docOf(frame);
  if (!d || d.__kmLinkHook) return;
  d.__kmLinkHook = 1;
  d.addEventListener('click', (ev) => {
    const a = ev.target && ev.target.closest ? ev.target.closest('a[href]') : null;
    if (!a) return;
    const href = String(a.getAttribute('href') || '').trim();
    if (!href || href.startsWith('#')) return;
    if (/^mailto:/i.test(href)) {
      ev.preventDefault();
      Promise.resolve(openMailto(href)).catch(() => {});
      return;
    }
    if (/^https?:/i.test(href)) {
      ev.preventDefault();
      api('open_url', { url: href }).catch(() => toast(`打不开这个链接：${href}`));
    }
  }, true);
}

function docOf(frame) {
  try { return frame.contentDocument || null; } catch { return null; }
}

/* 内容比可视区宽出多少（CSS px）。zoom 之后要按缩放比例折算，
   否则永远判定"还在溢出"，按钮点不完。 */
function overflowX(frame) {
  const d = docOf(frame);
  if (!d || !d.documentElement) return 0;
  const z = Number(frame.dataset.zoom || 1) || 1;
  return Math.max(0, Math.round(d.documentElement.scrollWidth * z - frame.clientWidth));
}

/* 只缩 iframe 内部文档（外层元素尺寸不变，栏宽/窗口都不用动） */
function setDocZoom(frame, z) {
  const d = docOf(frame);
  if (!d || !d.documentElement) return;
  let st = d.getElementById('km-zoom');
  if (!st) {
    st = d.createElement('style');
    st.id = 'km-zoom';
    (d.head || d.documentElement).appendChild(st);
  }
  st.textContent = `html{zoom:${z} !important}`;
}

/* 按钮状态：已经拉宽过就一直露着（好点回去还原），没拉宽过的只在真溢出时露出来 */
function syncFitBtn(frame, host, btn) {
  const over = overflowX(frame);
  const fitted = btn.dataset.fitted === '1';
  btn.hidden = !fitted && over <= 4;
  host.classList.toggle('has-fit', over > 4 || fitted);
  btn.title = fitted
    ? '还原成原来的宽度（邮件里会再出现横向滚动条）'
    : '把邮件内容拉宽到不出现横向滚动条';
}

function mountFitButton(frame, host) {
  document.getElementById('km-fit')?.remove();
  state.fitPrev = null;
  const btn = document.createElement('button');
  btn.id = 'km-fit';
  btn.type = 'button';
  btn.hidden = true;
  btn.title = '把邮件内容拉宽到不出现横向滚动条';
  // 两个方向各一张图标：没拉宽时箭头朝外（往外撑＝拉宽），
  // 已经拉宽了箭头朝内（往里收＝还原），光是颜色变化不够明显
  btn.innerHTML = '<svg class="ic-out" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">'
    + '<path d="M2 8h12M4.6 5.4 2 8l2.6 2.6M11.4 5.4 14 8l-2.6 2.6"/></svg>'
    + '<svg class="ic-in" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.5">'
    + '<path d="M2 8h12M4 5.6 6.6 8 4 10.4M12 5.6 9.4 8 12 10.4"/></svg>';
  btn.addEventListener('click', (e) => {
    e.stopPropagation();
    fitWiden(frame, host, btn);
  });
  host.appendChild(btn);

  const probe = () => syncFitBtn(frame, host, btn);
  frame.addEventListener('load', () => {
    setTimeout(probe, 40);
    setTimeout(probe, 280);
  });
  setTimeout(probe, 140);
  setTimeout(probe, 560);
}

/* 点一下：已经拉宽过就还原，没拉宽过就按溢出的量把右栏/窗口一起加宽 */
async function fitWiden(frame, host, btn) {
  if (btn.dataset.fitted === '1') {
    await fitRestore(frame, host, btn);
    return;
  }
  const over = overflowX(frame);
  if (over <= 4) {
    btn.hidden = true;
    return;
  }
  const appEl = document.querySelector('.app');
  const cs = getComputedStyle(appEl);
  const curRw = parseFloat(cs.getPropertyValue('--rw')) || READER_W;
  const sw = parseFloat(cs.getPropertyValue('--sw')) || COL_DEF.sw;
  const lw = parseFloat(cs.getPropertyValue('--lw')) || COL_DEF.lw;
  // 记下拉宽之前的宽度，还原时用得上
  state.fitPrev = { rw: Math.round(curRw) };
  // 一次到位：右栏宽 = 现在的宽 + 溢出的那点 + 一点余量
  const want = Math.round(curRw + over + 30);
  btn.classList.add('busy');
  try {
    const rw = await api('layout_panes', {
      open: true, sw, lw, rw: want, dpr: DPR,
      ch: window.innerHeight, scrW: screen.availWidth, scrH: screen.availHeight,
    });
    if (typeof rw === 'number') {
      appEl.style.setProperty('--rw', `${Math.round(Math.max(0, rw))}px`);
    }
    // 右栏宽度是 .22s 过渡，等它走完再量还剩多少
    await new Promise((r) => setTimeout(r, 340));
    let left = overflowX(frame);
    if (left <= 4) {
      $('listSub').textContent = '已把邮件内容拉宽，横向滚动条没了（再点一下能还原）';
      btn.dataset.fitted = '1';
      syncFitBtn(frame, host, btn);
      return;
    }
    // 窗口到屏幕边了、列宽加不动：按剩余量把正文缩一点
    const z0 = Number(frame.dataset.zoom || 1) || 1;
    const ratio = frame.clientWidth / (frame.clientWidth + left);
    const z = Math.max(0.55, Math.floor(z0 * ratio * 100) / 100);
    frame.dataset.zoom = String(z);
    setDocZoom(frame, z);
    await new Promise((r) => setTimeout(r, 240));
    left = overflowX(frame);
    btn.dataset.fitted = '1';
    syncFitBtn(frame, host, btn);
    $('listSub').textContent = left <= 4
      ? `已拉宽并缩到 ${Math.round(z * 100)}%，横向滚动条没了（再点一下能还原）`
      : `窗口已经到屏幕边了，正文先缩到 ${Math.round(z * 100)}%`;
  } catch (e) {
    $('listSub').textContent = `拉宽失败：${e}`;
  } finally {
    btn.classList.remove('busy');
  }
}

/* 还原：右栏宽度回到拉宽之前，缩放也一并清掉 */
async function fitRestore(frame, host, btn) {
  const appEl = document.querySelector('.app');
  const cs = getComputedStyle(appEl);
  const sw = parseFloat(cs.getPropertyValue('--sw')) || COL_DEF.sw;
  const lw = parseFloat(cs.getPropertyValue('--lw')) || COL_DEF.lw;
  const prev = state.fitPrev?.rw;
  btn.classList.add('busy');
  try {
    if (typeof prev === 'number' && prev > 0) {
      const rw = await api('layout_panes', {
        open: true, sw, lw, rw: prev, dpr: DPR,
        ch: window.innerHeight, scrW: screen.availWidth, scrH: screen.availHeight,
      });
      if (typeof rw === 'number') {
        appEl.style.setProperty('--rw', `${Math.round(Math.max(0, rw))}px`);
      }
    }
    delete frame.dataset.zoom;
    setDocZoom(frame, 1);
    await new Promise((r) => setTimeout(r, 360));
    delete btn.dataset.fitted;
    state.fitPrev = null;
    syncFitBtn(frame, host, btn);
    $('listSub').textContent = prev ? '已还原成原来的宽度' : '已还原';
  } catch (e) {
    $('listSub').textContent = `还原失败：${e}`;
  } finally {
    btn.classList.remove('busy');
  }
}

/* 「获取」：正文里给的是下载链接的（京东发票 PDF／XML、美团电子发票那类），
   不用开浏览器再另存，直接抓下来存进这封邮件的附件。 */
async function fetchBodyFiles(m) {
  $('listSub').textContent = '正在从正文里抓文件…';
  let added = 0;
  let note = '';
  try {
    const r = await api('fetch_mail_files', { messageId: Number(m.id) });
    added = r.added?.length ?? 0;
    note = r.note || '';
  } catch (e) {
    $('listSub').textContent = `获取失败：${e}`;
    return;
  }
  // 这次没新抓到、但文件其实早就在附件里了（第二次点「获取」就是这样）也要重开，
  // 不然附件条一直是空的，用户以为没抓到
  const already = /已经在附件里/.test(note);
  if (added || already) {
    state.allRows.forEach((x) => { if (Number(x.id) === Number(m.id)) x.has_attachment = 1; });
    // 重开一次，附件条和工具栏上那枚「附件 N」跟着长出来
    await openMail(m.id);
  }
  if (!added) {
    $('listSub').textContent = note ? `这次没抓到新文件：${note}` : '正文里没找到能直接下载的文件';
    return;
  }
  $('listSub').textContent = note
    ? `抓到 ${added} 个文件，已存进这封的附件（${note}）`
    : `抓到 ${added} 个文件，已存进这封的附件`;
}

/* --------------------------------------------------- 翻译：就地换掉原文文字 */
/* 语言选择挂在「译」按钮下面弹一个小菜单（原来那个居中的大框太碍事） */
let trMenuEl = null;
let trMenuOff = null;

function closeTrMenu() {
  if (trMenuOff) {
    document.removeEventListener('click', trMenuOff, true);
    document.removeEventListener('contextmenu', trMenuOff, true);
    trMenuOff = null;
  }
  if (trMenuEl) { trMenuEl.remove(); trMenuEl = null; }
}

function trMenu(btn, m) {
  closeTrMenu();
  const box = document.createElement('div');
  box.className = 'ctxmenu kmtrmenu';
  box.style.position = 'fixed';
  box.style.zIndex = 80;
  const items = [['自动（中文↔英文）', ''], ...LANGS.map(([k, v]) => [v, k])];
  const added = [];
  for (const [label, code] of items) {
    const b = document.createElement('button');
    b.textContent = label;
    b.addEventListener('click', (e) => {
      e.stopPropagation();
      closeTrMenu();
      translateInPlace(m, code);
    });
    box.appendChild(b);
    added.push(b);
  }
  // 已经译过的，顺手给一条「切回原文」
  if (state.trId === Number(m.id)) {
    const sep = document.createElement('div');
    sep.className = 'ctxsep';
    box.appendChild(sep);
    const back = document.createElement('button');
    back.textContent = '切回原文';
    back.addEventListener('click', (e) => {
      e.stopPropagation();
      closeTrMenu();
      restoreMailText();
    });
    box.appendChild(back);
  }
  document.body.appendChild(box);
  const r = btn.getBoundingClientRect();
  ctxPlace(box, r.left, r.bottom + 4);
  trMenuEl = box;
  // 点别处就收；点在菜单自己身上不算（由那一条自己收）
  trMenuOff = (e) => {
    if (trMenuEl && e.target instanceof Node && trMenuEl.contains(e.target)) return;
    closeTrMenu();
  };
  setTimeout(() => {
    document.addEventListener('click', trMenuOff, true);
    document.addEventListener('contextmenu', trMenuOff, true);
  }, 0);
}

/* 中文判个大概：正文字符里汉字够多就按中文算（决定"自动"往哪个方向翻） */
function looksChinese(s) {
  return (String(s || '').match(/[\u4e00-\u9fa5]/g) || []).length >= 6;
}

/* 正文里所有值得翻的文字节点（script/style 和纯符号数字跳过）。
   逐节点翻译、逐节点写回，这样 DOM 结构、链接、加粗、表格排版全都不动。 */
function textNodesOf(root) {
  const out = [];
  if (!root) return out;
  const w = root.ownerDocument ? root.ownerDocument.createTreeWalker(root, NodeFilter.SHOW_TEXT, null)
    : root.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
  while (w.nextNode()) {
    const n = w.currentNode;
    const t = n.nodeValue || '';
    if (!t.trim() || t.trim().length < 2) continue;
    if (!/[A-Za-z\u4e00-\u9fa5\u3040-\u30ff\uac00-\ud7af\u0400-\u04ff]/.test(t)) continue;
    const p = n.parentElement;
    if (!p) continue;
    const tag = p.tagName.toLowerCase();
    if (tag === 'script' || tag === 'style' || tag === 'title' || tag === 'noscript') continue;
    if (p.closest && p.closest('#km-fit,#km-zoom,#km-trbar')) continue;
    out.push(n);
  }
  return out;
}

/* 在正文原位翻译：把每段文字换成本地译文，版式一点不动。
   逐段调后端 translate_text（4 个一起跑），翻一段就能看到一段。 */
async function translateInPlace(m, lang) {
  const frame = document.getElementById('rbody')?.querySelector('iframe');
  const root = frame ? docOf(frame) : document.getElementById('rbody');
  const nodes = textNodesOf(root);
  if (!nodes.length) {
    $('listSub').textContent = '这封没有可翻的文字';
    return;
  }
  const sample = nodes.slice(0, 60).map((n) => n.nodeValue).join(' ').slice(0, 4000);
  const target = lang || (looksChinese(sample) ? 'en' : 'zh-CN');
  const queue = nodes.slice();
  const total = nodes.length;
  let done = 0;
  const tick = () => { $('listSub').textContent = `正在翻译 ${done}/${total}（译文直接替换原文，版式不动）`; };
  tick();
  let okCount = 0;
  let errCount = 0;
  let firstErr = '';
  let aborted = false;
  const worker = async () => {
    while (queue.length && !aborted) {
      const n = queue.shift();
      if (!n.isConnected) { done += 1; continue; }
      const raw = n.nodeValue || '';
      const core = raw.trim();
      const at = raw.indexOf(core);
      const lead = raw.slice(0, at);
      const tail = raw.slice(at + core.length);
      try {
        const got = await api('translate_text', { text: core, lang: target });
        const txt = String(got || '').trim();
        if (txt) {
          if (n.__kmOrig == null) n.__kmOrig = raw;
          n.nodeValue = lead + txt + tail;
          okCount += 1;
        } else {
          errCount += 1;
          if (!firstErr) firstErr = '翻译服务没给译文';
        }
      } catch (e) {
        errCount += 1;
        if (!firstErr) firstErr = String(e?.message ?? e ?? '');
        /* 这一段翻不了就留着原文，别整封报错 */
      }
      // 开头连着几段都翻不了，说明通道彻底不通，别让四五十段每段都白等十几秒
      if (!aborted && okCount === 0 && errCount >= 3) {
        aborted = true;
        queue.length = 0;
      }
      done += 1;
      if (done % 3 === 0 || done === total) tick();
    }
  };
  await Promise.all(Array.from({ length: Math.min(4, total) }, worker));
  state.trId = Number(m.id);
  state.trLang = target;
  const fail = total - nodes.filter((n) => n.__kmOrig != null).length;
  if (okCount === 0) {
    $('listSub').textContent = `翻译没成：${translateWhy(firstErr)}`;
  } else if (fail > 0) {
    $('listSub').textContent = `已译成${langName(target)}（${fail} 段没翻成，保留原文），点「译」可切回原文`;
  } else {
    $('listSub').textContent = `已译成${langName(target)}，译文就在原文位置上；点「译」可切回原文`;
  }
}

/* 把后端的通道报错翻成人话：用户要知道「为什么没翻成、怎么才能好」 */
function translateWhy(msg) {
  const s = String(msg || '');
  if (/ModelNotOpen|not activated|没开通|InvalidEndpointOrModel/i.test(s)) {
    return 'Key 是对的，但账号还没开通豆包模型。去方舟控制台「开通管理」开通一个（比如 Doubao-Seed-2.1-lite），或在设置里填自己已开通的接入点 ID';
  }
  if (/自建翻译接口 (401|403)|X-API-Key/i.test(s)) {
    return '自建翻译的 Key 不对或被拒（401/403）。设置 → 翻译 → 自建 Key 里填服务端配的 X-API-Key';
  }
  if (/自建翻译接口 (400|404|422)/i.test(s)) {
    return '自建服务没认下这个请求（400/404）。地址要填到 /translate，语言码用 zh / en 这种两字母的';
  }
  if (/连不上自建|自建翻译没回内容/i.test(s)) {
    return '连不上自建翻译服务。看一眼设置 → 翻译 → 自建地址，以及这台机器能不能访问那个域名';
  }
  if (/没填自建地址和豆包 Key|没填豆包|没有 Key|API Key 没填/i.test(s)) {
    return '还没配翻译服务。设置 → 翻译 里填「自建地址」或「豆包 Key」，填一个就够了';
  }
  if (/429|Sorry|限流|too many/i.test(s)) {
    return '免费通道被限流了（谷歌 429）。设置 → 翻译 里填自建地址或豆包 Key，翻译立刻稳';
  }
  if (/MYMEMORY|TRANSLATIONS FOR TODAY/i.test(s)) {
    return '免费额度今天用完了。设置 → 翻译 里填自建地址或豆包 Key 就不受这个限制';
  }
  if (/连不上|error sending request|timed out|超时/i.test(s)) {
    return '网络连不上翻译服务器。免费那几条里微软 Edge 在国内最好使，实在不通就填自建地址或豆包 Key';
  }
  const t = s.replace(/\s+/g, ' ').trim();
  return t ? t.slice(0, 90) : '翻译通道都没通，稍后再试';
}

/* 把正文文字全部还原成原文（结构本来就没动，改回来只是换文字） */
function restoreMailText() {
  const frame = document.getElementById('rbody')?.querySelector('iframe');
  const root = frame ? docOf(frame) : document.getElementById('rbody');
  if (!root) return;
  const doc = root.ownerDocument || root;
  const w = doc.createTreeWalker(root, NodeFilter.SHOW_TEXT, null);
  let n = 0;
  while (w.nextNode()) {
    const t = w.currentNode;
    if (t.__kmOrig != null) {
      t.nodeValue = t.__kmOrig;
      t.__kmOrig = null;
      n += 1;
    }
  }
  state.trId = null;
  $('listSub').textContent = n ? '已切回原文' : '这封现在就是原文';
}

function langName(code) {
  return (LANGS.find(([k]) => k === code) ?? [code, code])[1];
}

/* 右键里的「翻译邮件」：不弹菜单，直接按内容自动定方向翻（常用路径少一步） */
async function translateCurrent(m, lang) {
  await translateInPlace(m, lang);
}

/* --------------------------------------------------------- 朗读：起/停 */
let speakTimer = null;

function watchSpeak() {
  // 后端只负责起进程，念完不会回调前端；不轮询的话按钮永远是「■」，
  // 用户再点一次反而成了「停止」，看着就像朗读点了没反应。
  clearInterval(speakTimer);
  speakTimer = setInterval(async () => {
    if (state.speaking === null) { clearInterval(speakTimer); return; }
    try {
      const alive = await api('speak_running');
      if (!alive) {
        clearInterval(speakTimer);
        state.speaking = null;
        $('listSub').textContent = '朗读结束';
        const cur = state.current;          // state.current 是行对象，不是 id
        if (cur && cur.id) await openMail(cur.id);
      }
    } catch (_) {
      clearInterval(speakTimer);
    }
  }, 600);
}

async function toggleSpeak(m) {
  try {
    if (state.speaking === Number(m.id)) {
      clearInterval(speakTimer);
      await api('stop_speak');
      state.speaking = null;
      $('listSub').textContent = '朗读已停止';
    } else {
      await api('speak_mail', { id: Number(m.id) });
      state.speaking = Number(m.id);
      $('listSub').textContent = '正在朗读…（再点一次停）';
      watchSpeak();
    }
    await openMail(m.id);
  } catch (e) {
    state.speaking = null;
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

/* ------------------------------------------------- 读信区那一行的动作（含下拉菜单）
   顺序按用户定的来：回复、转发、标为已读、稍后▾、待办▾、备注、删除、其他▾，再往右是图标钮 */
function readerMenuContext(m, extra) {
  const id = Number(m.id);
  const now = Math.floor(Date.now() / 1000);
  const snoozed = Number(m.snooze_until || 0) > now;
  const setSnooze = async (until, said) => {
    await api('set_snooze', { id, until });
    $('listSub').textContent = said;
  };
  const askSnooze = async () => {
    const v = await ask('什么时候再看', '', '写「3小时」「明天 08:00」都行');
    if (v === undefined) return;
    const ts = parseWhen(String(v));
    if (!ts) { $('listSub').textContent = '时间没看懂，换个写法试试'; return; }
    await setSnooze(ts, `已稍后到 ${new Date(ts * 1000).toLocaleString('zh-CN')}`);
  };
  const setTodo = async (due, said) => {
    await api('set_todo', { id, todo: true, ...(due ? { due } : {}) });
    await openMail(id);
    $('listSub').textContent = said;
  };
  const askTodo = async () => {
    const v = await ask('什么时候提醒我', '', '写「2小时」「3天」「明天 09:00」或「2026-01-05 14:30」都行');
    if (v === undefined) return;
    const ts = parseWhen(String(v));
    if (!ts) { $('listSub').textContent = '时间没看懂，换个写法试试'; return; }
    await setTodo(ts, `已加入待办，${new Date(ts * 1000).toLocaleString('zh-CN')} 提醒`);
  };
  const snoozeItems = [
    ['1 小时后', () => setSnooze(now + 3600, '一小时后提醒（到点回到收件箱）')],
    ['3 小时后', () => setSnooze(now + 3 * 3600, '三小时后提醒（到点回到收件箱）')],
    ['明天上午 9:00', () => setSnooze(parseWhen('明天 09:00'), '明天上午 9:00 提醒')],
    ['自定义时间…', askSnooze],
  ];
  if (snoozed) snoozeItems.push(['取消稍后处理', () => setSnooze(0, '已取消稍后处理')]);
  const todoItems = [
    [extra?.todo ? '移出待办' : '标为待办（置顶）', async () => {
      await api('set_todo', { id, todo: !extra?.todo });
      await openMail(id);
      $('listSub').textContent = extra?.todo ? '已移出待办' : '已加入待办';
    }],
    ['1 小时后提醒', () => setTodo(now + 3600, '已加入待办，一小时后提醒')],
    ['明天上午 9:00 提醒', () => setTodo(parseWhen('明天 09:00'), '已加入待办，明天上午 9:00 提醒')],
    ['自定义时间…', askTodo],
  ];
  const otherItems = [
    ['标为未读', async () => {
      await api('mark_seen', { ids: [id], seen: false });
      await loadRows();
      await openMail(id);
    }],
    ['归档', async () => {
      await api('archive_messages', { ids: [id] });
      state.current = null;
      await loadTree();
      await loadRows();
      $('listSub').textContent = '已归档';
    }],
    ['移动到…', () => moveTo([id])],
    ['改标签', async () => {
      const v = await ask('标签', extra?.labels || '', '多个标签用逗号隔开，留空就清掉');
      if (v === undefined) return;
      await api('set_labels', { id, labels: v });
      await openMail(id);
      $('listSub').textContent = v ? '标签已更新' : '标签已清空';
    }],
    ['检测链接', () => scanLinks(m)],
  ];
  const markRead = async () => {
    await api('mark_seen', { ids: [id], seen: true });
    await loadRows();
    await openMail(id);
  };
  const note = async () => {
    const v = await ask('备注', extra?.note || '', '只存在本机，不写进邮件');
    if (v === undefined) return;
    await api('set_note', { id, note: v });
    await openMail(id);
    $('listSub').textContent = v ? '备注已保存' : '备注已清空';
  };
  const del = async () => {
    if (!(await askConfirm('删除这封邮件？本地直接删掉，之后再收取也不会拉回来。'))) return;
    try {
      const done = await api('delete_messages', { ids: [id] });
      resetReader();
      await loadTree();
      await loadRows();
      $('listSub').textContent = `已删除 ${done} 封`;
    } catch (e) {
      $('listSub').textContent = `删除失败：${e}`;
    }
  };
  return { id, snoozeItems, todoItems, otherItems, markRead, note, del };
}

/* 读完/删完把阅读区还原成「还没选邮件」的样子 */
function resetReader() {
  state.current = null;
  const sub = $('subject');
  if (sub) sub.textContent = '选择一封邮件';
  const meta = $('meta');
  if (meta) meta.textContent = '';
  const acts = $('actions');
  if (acts) acts.innerHTML = '';
  const body = $('rbody');
  if (body) {
    body.classList.remove('paper-light');
    body.innerHTML = '<div class="empty">左边选一封邮件，或者点「收取」把新邮件拉进来。</div>';
  }
  for (const id of ['km-note', 'km-trans', 'km-exportbar', 'km-attachbar']) {
    const el = document.getElementById(id);
    if (el) el.remove();
  }
}

/* 行内那 6 枚文字钮：前三个直接执行，后面几个点开各自的菜单 */
function readerRowActions(m, extra) {
  const c = readerMenuContext(m, extra);
  return [
    ['回复', () => replyMail(m)],
    ['转发', () => forwardMail(m)],
    ['标为已读', c.markRead],
    ['稍后 ▾', (el) => showMenu('readerSnooze', el, c.snoozeItems)],
    ['待办 ▾', (el) => showMenu('readerTodo', el, c.todoItems)],
    ['备注', c.note],
    ['删除', c.del],
    ['其他 ▾', (el) => showMenu('readerOther', el, c.otherItems)],
  ];
}

/* 右键菜单里的「更多」：就是「其他 ▾」那一份 */
function readerMoreItems(m, extra) {
  return readerMenuContext(m, extra).otherItems;
}

/* 「2小时 / 3天 / 明天 09:00 / 2026-01-05 14:30」→ 秒级时间戳；看不懂就返回 0 */
function parseWhen(text) {
  const s = String(text ?? '').trim();
  if (!s) return 0;
  const now = Date.now();
  let m = s.match(/^(\d+)\s*(分钟|分|min|m)$/i);
  if (m) return Math.floor((now + Number(m[1]) * 60000) / 1000);
  m = s.match(/^(\d+)\s*(小时|时|h|hour)$/i);
  if (m) return Math.floor((now + Number(m[1]) * 3600000) / 1000);
  m = s.match(/^(\d+)\s*(天|d|day)$/i);
  if (m) return Math.floor((now + Number(m[1]) * 86400000) / 1000);
  // 「明天 09:00」「今天 18:00」
  m = s.match(/^(今天|明天|后天)\s*(\d{1,2})[:：](\d{2})$/);
  if (m) {
    const d = new Date();
    d.setSeconds(0, 0);
    d.setHours(Number(m[2]), Number(m[3]), 0, 0);
    if (m[1] === '明天') d.setDate(d.getDate() + 1);
    if (m[1] === '后天') d.setDate(d.getDate() + 2);
    return Math.floor(d.getTime() / 1000);
  }
  // 2026-01-05 14:30 / 2026/1/5 8:00
  m = s.match(/^(\d{4})[-/](\d{1,2})[-/](\d{1,2})(?:\s+(\d{1,2})[:：](\d{2}))?$/);
  if (m) {
    const d = new Date(Number(m[1]), Number(m[2]) - 1, Number(m[3]),
      Number(m[4] ?? 9), Number(m[5] ?? 0), 0, 0);
    return Math.floor(d.getTime() / 1000);
  }
  return 0;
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

/* 通用选择层。默认单列（长文字、项不多的场景）；opts.grid 走多列小卡片，
   opts.search 顶上给一个筛选框——聚合组这类可能几十上百项的东西用它 */
function pick(title, items, opts = {}) {
  return new Promise((resolve) => {
    pickState.resolve = resolve;
    $('pickTitle').textContent = title;
    const dlg = $('pickDlg');
    const box = $('pickList');
    const grid = !!opts.grid;
    dlg.classList.toggle('gridmode', grid);
    box.className = grid ? 'picklist grid' : 'picklist';
    box.innerHTML = '';
    let inp = null;
    if (opts.search) {
      const wrap = document.createElement('div');
      wrap.className = 'picksearch';
      inp = document.createElement('input');
      inp.type = 'search';
      inp.placeholder = opts.searchHint || '输入关键词筛一下';
      wrap.appendChild(inp);
      box.appendChild(wrap);
    }
    for (const [label, val, sub] of items) {
      const b = document.createElement('button');
      b.dataset.key = `${label} ${sub || ''}`.toLowerCase();
      b.innerHTML = sub
        ? `<span class="pname">${esc(label)}</span><span class="psub">${esc(sub)}</span>`
        : `<span>${esc(label)}</span>`;
      b.addEventListener('click', () => pickDone(val));
      box.appendChild(b);
    }
    if (inp) {
      inp.addEventListener('input', () => {
        const q = inp.value.trim().toLowerCase();
        box.querySelectorAll('button').forEach((b) => {
          b.hidden = !!q && !(b.dataset.key || '').includes(q);
        });
      });
      setTimeout(() => inp.focus(), 40);
    }
    dlg.hidden = false;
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

/* ------------------------------------------------------- 链接安全检查弹窗 */
const LK_LABEL = { risk: '有风险', warn: '可疑', safe: '未见异常', unknown: '未检测' };

async function openLinkCheck(m) {
  if (!m) { toast('先选一封邮件'); return; }
  $('linkDlg').hidden = false;
  $('lkHead').textContent = '正在检测链接…';
  $('lkList').innerHTML = '<div class="sub">正在检测链接…</div>';
  $('lkStatus').textContent = '单击一行选中，再打开或复制。';
  state.linkRows = [];
  state.linkSel = '';
  let text = `${m.body_html || ''}\n${m.body_text || ''}`;
  // 列表行不带正文，就按 id 把整封信捞出来再扫
  if (!text.trim() && m.id) {
    try {
      const full = await api('mail', { id: m.id, dark: false });
      if (full) text = `${full.body_html || ''}\n${full.body_text || ''}`;
    } catch (e) { /* 读不到正文就按空扫 */ }
  }
  let rows = [];
  try {
    rows = (await api('scan_links', { text })) ?? [];
  } catch (e) {
    $('lkHead').textContent = `检测失败：${e}`;
    $('lkList').innerHTML = '';
    return;
  }
  state.linkRows = rows;
  state.linkSel = rows.length ? rows[0].url : '';
  if (!rows.length) {
    $('lkHead').textContent = '这封邮件里没有链接';
    $('lkNote').textContent = '正文里没找到可点的网址。';
    $('lkList').innerHTML = '';
    return;
  }
  const bad = rows.filter((r) => r.level === 'risk' || r.level === 'warn');
  $('lkHead').textContent = bad.length
    ? `${rows.length} 个链接，${bad.length} 个有风险`
    : `${rows.length} 个链接，本地规则没发现问题`;
  $('lkNote').textContent = '先按本地规则看域名、跳转和常见钓鱼特征；设置里开了 VirusTotal 或 BOCE，才会去云端查（结论里会写明来源）。';
  $('lkList').innerHTML = rows.map((r, i) => {
    const why = [...(r.reasons || [])];
    if (r.cloud) why.push(r.cloud);
    return `<div class="lkrow ${esc(r.level)}" data-i="${i}" data-url="${esc(r.url)}">
      <span class="lv ${esc(r.level)}">${LK_LABEL[r.level] ?? esc(r.level)}</span>
      <span class="lu"><b>${esc(r.host || '')}</b><span class="uu">${esc(r.url)}</span></span>
      <span class="lw">${esc(why.join('；') || '没有备注')}</span>
    </div>`;
  }).join('');
  const first = $('lkList').querySelector('.lkrow');
  if (first) first.classList.add('on');
  $('lkStatus').textContent = `共 ${rows.length} 个链接 · 单击一行选中，再打开或复制。`;
}

function lkPick(row) {
  if (!row) return;
  $('lkList').querySelectorAll('.lkrow').forEach((el) => el.classList.remove('on'));
  row.classList.add('on');
  state.linkSel = row.dataset.url || '';
}

/* ------------------------------------------------------------------ 设置 */
const SET_KEYS = {
  sync_limit: 'sLimit', sync_on_start: 'sSyncStart',
  new_account_full_sync: 'sNewFull',
  sync_every: 'sSyncEvery', sync_paused: 'sSyncPause',
  close_to_tray: 'sCloseTray', remember_win: 'sRememberWin', autostart: 'sAutoStart',
  notify_new_mail: 'sNotifyNew', notify_only_inbox: 'sNotifyInbox',
  notify_sound: 'sNotifySound', notify_sound_name: 'sNotifySoundName',
  todo_remind: 'sTodoRemind', todo_sound_name: 'sTodoSoundName',
  quiet_from: 'sQuietFrom', quiet_to: 'sQuietTo', dnd: 'sDnd',
  show_images: 'sShowImages', font_size: 'sFontSize',
  page_size: 'sPageSize',
  undo_seconds: 'sUndo', send_sound: 'sSendToast', reply_quote: 'sReplyQuote',
  urlsafe_enabled: 'sUrlSafe', urlsafe_cloud: 'sUrlCloud',
  black_senders: 'sBlack', white_senders: 'sWhite',
  vt_key: 'sVt', boce_key: 'sBoce',
  translate_channel: 'sTransChannel', doubao_ark_key: 'sArkKey', doubao_ark_model: 'sArkModel',
  translate_self_url: 'sSelfUrl', translate_self_key: 'sSelfKey',
  webdav_url: 'sDavUrl', webdav_user: 'sDavUser', webdav_pass: 'sDavPass', webdav_folder: 'sDavFolder',
};

// 密钥类设置：界面上永远不回填明文（只提示「已保存」）。留空＝不动库里那份，填 - 才是清除。
const SECRET_FIELDS = [
  ['translate_self_key', 'sSelfKey'],
  ['doubao_ark_key', 'sArkKey'],
  ['vt_key', 'sVt'],
  ['boce_key', 'sBoce'],
  ['webdav_pass', 'sDavPass'],
];

/* 测速结果落到「测速结果」那格：刚测的、上次存的 JSON、自动测速写进来的，共用一套渲染 */
function renderBenchRows(rows) {
  const box = $('sTransBenchRows');
  if (!box) return;
  if (!Array.isArray(rows) || !rows.length) {
    box.innerHTML = '<div class="benchrow"><span class="bname">还没测</span><span class="bms">—</span><span class="bnote">点上面「测一下各通道速度」，或打开自动测速</span></div>';
    return;
  }
  const kindName = { self: '自建', doubao: '豆包', free: '免费', env: '环境' };
  // 排在最前的可用通道就是「最快通道」接下来优先试的那个，用 ★ 标出来
  const first = rows.find((r) => r.ok);
  box.innerHTML = rows.map((r) => {
    const ms = r.ms >= 1000 ? `${(r.ms / 1000).toFixed(1)} s` : `${r.ms} ms`;
    const tip = `${kindName[r.kind] || r.kind}${r.note ? ' · ' + r.note : ''}`;
    const star = first && r === first ? '★ ' : '';
    return `<div class="benchrow ${r.ok ? 'ok' : 'bad'}" title="${esc(tip)}"><span class="bname">${star}${esc(r.name)}</span><span class="bms">${r.ok ? ms : '不可用'}</span><span class="bnote">${esc(r.note || '')}</span></div>`;
  }).join('');
}

/* 「上次：1/2 15:42（3 分钟前）」；没测过就说还没测 */
function benchAtText(ts) {
  const n = Number(ts || 0);
  if (!n || !isFinite(n)) return '上次：还没测';
  const d = new Date(n * 1000);
  const md = `${d.getMonth() + 1}/${d.getDate()}`;
  const hm = `${String(d.getHours()).padStart(2, '0')}:${String(d.getMinutes()).padStart(2, '0')}`;
  const mins = Math.max(0, Math.floor((Date.now() - n * 1000) / 60000));
  const ago = mins < 1 ? '刚刚' : mins < 60 ? `${mins} 分钟前` : mins < 1440 ? `${Math.floor(mins / 60)} 小时前` : `${Math.floor(mins / 1440)} 天前`;
  return `上次：${md} ${hm}（${ago}）`;
}

function showSetTab(name) {
  const bar = $('sTabs');
  if (bar) bar.querySelectorAll('button').forEach((b) => b.classList.toggle('on', b.dataset.tab === name));
  const panes = $('sPanes');
  if (panes) panes.querySelectorAll('.ppane').forEach((p) => p.classList.toggle('on', p.dataset.tab === name));
  if (panes) panes.scrollTop = 0;
}

async function openSettings() {
  // 每次打开都回到第一个页签，免得停在半截
  showSetTab('general');
  let s = {};
  try {
    s = (await api('get_settings')) ?? {};
  } catch (e) {
    $('sStatus').textContent = `读设置失败：${e}`;
  }
  state.settings = s;
  renderKeySettings();
  $('sVariant').value = s.theme_variant ?? 'classic';
  $('sOpacity').value = s.win_opacity ?? '100';
  $('sOpacityVal').textContent = ($('sOpacity').value || '100') + '%';
  $('sLimit').value = s.sync_limit ?? '50';
  $('sNewFull').checked = s.new_account_full_sync !== '0';
  $('sSyncStart').checked = s.sync_on_start === '1';
  $('sSyncEvery').value = s.sync_every ?? '0';
  $('sQuickSyncEvery').value = s.quick_sync_every ?? '0';
  $('sIdlePush').checked = (s.idle_push ?? '1') !== '0';
  $('sSyncPause').checked = s.sync_paused === '1';
  $('sCloseTray').checked = s.close_to_tray === '1';
  $('sRememberWin').checked = s.remember_win !== '0';
  $('sAutoStart').checked = s.autostart === '1';
  // 默认邮箱客户端看的是注册表真实状态（不是设置表），默认不勾
  try {
    const st = await api('default_mail_state');
    const reg = st?.registered === true;
    $('sDefaultMail').checked = reg;
    const hint = $('sDefMailHint');
    if (hint) {
      hint.textContent = reg
        ? (st?.ours
          ? '已设为默认邮箱客户端'
          : `已登记；Windows 里「邮件」指向 ${st?.current || '别的程序'}，去默认应用里改成 KikiMail 就生效`)
        : '默认不设置，勾上才登记';
    }
  } catch (_) {
    $('sDefaultMail').checked = false;
  }
  $('sNotifyNew').checked = s.notify_new_mail !== '0';
  $('sNotifyInbox').checked = s.notify_only_inbox === '1';
  $('sNotifySound').checked = s.notify_sound !== '0';
  $('sNotifySoundName').value = s.notify_sound_name || 'email';
  $('sTodoRemind').checked = s.todo_remind !== '0';
  $('sTodoSoundName').value = s.todo_sound_name || '';
  $('sDnd').checked = s.dnd === '1';
  $('sQuietFrom').value = s.quiet_from ?? '';
  $('sQuietTo').value = s.quiet_to ?? '';
  $('sShowImages').checked = s.show_images !== '0';
  $('sFontSize').value = s.font_size ?? '14';
  $('sPageSize').value = s.page_size ?? '500';
  $('sUndo').value = s.undo_seconds ?? '5';
  $('sSendToast').checked = s.send_sound !== '0';
  $('sReplyQuote').checked = s.reply_quote !== '0';
  $('sUrlSafe').checked = s.urlsafe_enabled !== '0';
  $('sUrlCloud').checked = s.urlsafe_cloud !== '0';
  $('sBlack').value = s.black_senders ?? '';
  $('sWhite').value = s.white_senders ?? '';
  $('sTransChannel').value = s.translate_channel || 'auto';
  $('sSelfUrl').value = s.translate_self_url ?? '';
  // Key 这类东西只在库里「有没有」，界面上不回填明文：留空＝沿用已保存的，填 - 才真清掉。
  // 免得截图、给别人看电脑、开着开发者工具时把密钥亮出来。
  for (const [k, id] of SECRET_FIELDS) {
    const el = $(id);
    if (!el.dataset.ph) el.dataset.ph = el.placeholder || '';
    const has = String(s[k] ?? '').length > 0;
    el.dataset.saved = has ? '1' : '';
    el.value = '';
    el.placeholder = has ? '已保存 ●●●●●●' : el.dataset.ph;
  }
  $('sArkModel').value = s.doubao_ark_model ?? '';
  // 自动测速：默认开着、30 分钟一次；「最快通道」的排序靠这张表，不自动测就会越用越旧
  $('sBenchAuto').checked = (s.translate_bench_auto ?? '1') !== '0';
  $('sBenchEvery').value = s.translate_bench_every ?? '30';
  $('sBenchAt').textContent = benchAtText(s.translate_bench_at);
  try {
    renderBenchRows(JSON.parse(s.translate_bench || '[]'));
  } catch (_) {
    renderBenchRows([]);
  }
  $('sDavUrl').value = s.webdav_url ?? '';
  $('sDavUser').value = s.webdav_user ?? '';
  $('sDavFolder').value = s.webdav_folder ?? 'KikiMail';
  $('sCloudNote').checked = (s.cloud_note ?? '1') === '1';
  $('sPinState').textContent = (s.pin_enabled ?? '0') === '1' ? '已开启' : '未开启';
  $('sPinEdit').hidden = true;
  $('sStatus').textContent = '所有设置只存在本机。';
  // 记下这一刻每个控件的值，保存时只提交跟它不一样的项
  state.setInit = collectSetValues();
  $('setDlg').hidden = false;
}

function closeSettings() {
  $('setDlg').hidden = true;
}

/* 设置窗里那堆控件的当前值，键名跟保存时提交的一一对应 */
function collectSetValues() {
  return {
    theme: state.settings?.theme ?? 'system',
    theme_variant: $('sVariant').value,
    win_opacity: String($('sOpacity').value || '100'),
    sync_limit: $('sLimit').value.trim() || '50',
    new_account_full_sync: $('sNewFull').checked ? '1' : '0',
    sync_on_start: $('sSyncStart').checked ? '1' : '0',
    sync_every: ($('sSyncEvery').value.trim() || '0').replace(/[^\d]/g, '') || '0',
    quick_sync_every: ($('sQuickSyncEvery').value.trim() || '0'),
    idle_push: $('sIdlePush').checked ? '1' : '0',
    sync_paused: $('sSyncPause').checked ? '1' : '0',
    close_to_tray: $('sCloseTray').checked ? '1' : '0',
    remember_win: $('sRememberWin').checked ? '1' : '0',
    autostart: $('sAutoStart').checked ? '1' : '0',
    notify_new_mail: $('sNotifyNew').checked ? '1' : '0',
    notify_only_inbox: $('sNotifyInbox').checked ? '1' : '0',
    notify_sound: $('sNotifySound').checked ? '1' : '0',
    notify_sound_name: $('sNotifySoundName').value || 'email',
    todo_remind: $('sTodoRemind').checked ? '1' : '0',
    todo_sound_name: $('sTodoSoundName').value || '',
    dnd: $('sDnd').checked ? '1' : '0',
    quiet_from: $('sQuietFrom').value.trim(),
    quiet_to: $('sQuietTo').value.trim(),
    show_images: $('sShowImages').checked ? '1' : '0',
    font_size: ($('sFontSize').value.trim() || '14').replace(/[^\d]/g, '') || '14',
    page_size: String(clampPageSize(($('sPageSize').value || '').replace(/[^\d]/g, ''))),
    undo_seconds: ($('sUndo').value.trim() || '5').replace(/[^\d]/g, '') || '0',
    send_sound: $('sSendToast').checked ? '1' : '0',
    reply_quote: $('sReplyQuote').checked ? '1' : '0',
    // 这里不再管代理：网络代理由「邮箱设置 → 某个邮箱 → 其他」按账户单独填，
    // 没填的账户走 Windows 系统代理
    urlsafe_enabled: $('sUrlSafe').checked ? '1' : '0',
    urlsafe_cloud: $('sUrlCloud').checked ? '1' : '0',
    black_senders: $('sBlack').value.trim(),
    white_senders: $('sWhite').value.trim(),
    vt_key: $('sVt').value.trim(),
    boce_key: $('sBoce').value.trim(),
    translate_channel: $('sTransChannel').value || 'auto',
    translate_self_url: $('sSelfUrl').value.trim(),
    translate_self_key: $('sSelfKey').value.trim(),
    doubao_ark_key: $('sArkKey').value.trim(),
    doubao_ark_model: $('sArkModel').value.trim(),
    translate_bench_auto: $('sBenchAuto').checked ? '1' : '0',
    translate_bench_every: ($('sBenchEvery').value.trim() || '30').replace(/[^\d]/g, '') || '30',
    webdav_url: $('sDavUrl').value.trim(),
    webdav_user: $('sDavUser').value.trim(),
    webdav_pass: $('sDavPass').value,
    webdav_folder: $('sDavFolder').value.trim() || 'KikiMail',
    cloud_note: $('sCloudNote').checked ? '1' : '0',
    keys_json: JSON.stringify(collectKeys()),
  };
}

async function saveSettings() {
  // 一条铁律：只提交「用户真动过」的项。打开设置窗时先记一份 DOM 快照（state.setInit），
  // 保存时跟快照比，没变的一律不下发——这样就算某个框没回填、或是空框，
  // 也绝不会把库里已经存好的地址、Key、密码、名单冲成空。
  const init = state.setInit;
  if (!init) {
    $('sStatus').textContent = '设置页没加载完，先关掉重开一次再保存';
    $('sStatus').style.color = '#d64545';
    return;
  }
  const values = collectSetValues();
  const forced = new Set();
  // 密钥框留空就表示「沿用库里那份」，别拿空串把已保存的 Key 冲掉；填 - 才是清除
  for (const [k, id] of SECRET_FIELDS) {
    const el = $(id);
    const v = String(values[k] ?? '').trim();
    if (v === '-') {
      values[k] = '';
      forced.add(k);
    } else if (v === '' && el?.dataset.saved === '1') delete values[k];
    else values[k] = v;
  }
  // 跟打开时的快照比一遍，只留下改过的
  for (const k of Object.keys(values)) {
    if (forced.has(k)) continue;
    if (String(init[k] ?? '') === String(values[k] ?? '')) delete values[k];
  }
  if (!Object.keys(values).length) {
    $('sStatus').textContent = '没有改动';
    $('sStatus').style.color = '';
    setTimeout(closeSettings, 400);
    return;
  }
  // 时间格式先在界面这一层挡一下，后端只认 「HH:MM」
  for (const k of ['quiet_from', 'quiet_to']) {
    const v = values[k];
    if (v && !/^\d{1,2}[:：]\d{2}$/.test(v)) {
      $('sStatus').textContent = '免打扰时间要写成 22:00 这样的格式';
      $('sStatus').style.color = '#d64545';
      return;
    }
  }
  $('sStatus').textContent = '正在保存…';
  // 保存前记一下跟读信区有关的两项：改了得让当前这封重画，否则要手动切走再点回来才生效
  const prevImages = state.showImages;
  const prevFont = state.settings?.font_size ?? '14';
  const prevPage = String(pageSize());
  try {
    await api('set_settings', { values });
    state.settings = { ...(state.settings ?? {}), ...values };
    applyThemeFromSettings();
    state.showImages = values.show_images === '1';
    if ((prevImages !== state.showImages || prevFont !== values.font_size) && state.current?.id) {
      state.revealId = null;
      openMail(state.current.id).catch(() => {});
    }
    // 开机自启：写/删注册表 Run 项
    await applyAutostart(values.autostart === '1');
    // 默认邮箱客户端：勾了就接管 mailto:，勾掉就还回去
    await applyDefaultMail($('sDefaultMail').checked);
    // 自动收信的节拍器按新设置重排
    scheduleAutoSync();
    // 每页封数改了：列表按新的一页重新从头拉，不用手动切文件夹
    if (prevPage !== String(pageSize()) && state.scope.id) loadRows().catch(() => {});
    // 刚填的 Key 也别留在框里
    for (const [k, id] of SECRET_FIELDS) {
      const el = $(id);
      if (!el) continue;
      if (String(values[k] ?? '') !== '') el.dataset.saved = '1';
      if (values[k] === '') el.dataset.saved = '';
      el.value = '';
      el.placeholder = el.dataset.saved === '1' ? '已保存 ●●●●●●' : (el.dataset.ph || '');
    }
    $('sStatus').textContent = '已保存';
    $('sStatus').style.color = '';
    setTimeout(closeSettings, 500);
  } catch (e) {
    $('sStatus').textContent = `保存失败：${e}`;
    $('sStatus').style.color = '#d64545';
  }
}

/* 开机自启：交给后端写注册表（HKCU\...\Run） */
async function applyAutostart(on) {
  try {
    await api('set_autostart', { on });
  } catch (e) {
    $('sStatus').textContent = `开机自启没设上：${e}`;
  }
}

/* 默认邮箱客户端：跳过后端登记 / 撤销 mailto: 协议（HKCU，不用管理员） */
async function applyDefaultMail(on) {
  try {
    const r = await api('set_default_mail', { on });
    const hint = $('sDefMailHint');
    if (!on) {
      if (hint) hint.textContent = '默认不设置，勾上才登记';
      return;
    }
    if (r?.needs_confirm) {
      // Windows 上「邮件」默认应用还记在别的程序上（UserChoice），协议键会被它盖住
      const who = r.current || '别的程序';
      if (hint) hint.textContent = `已登记；Windows 里「邮件」现在指向 ${who}，需要在默认应用里改成 KikiMail`;
      toast(`已登记。Windows 里「邮件」还指向 ${who}，去「设置 → 默认应用 → 邮件」选 KikiMail 就生效`);
      return;
    }
    if (hint) hint.textContent = '已设为默认邮箱客户端';
    toast('已设为默认邮箱客户端');
  } catch (e) {
    $('sStatus').textContent = `默认邮箱客户端没设上：${e}`;
    $('sStatus').style.color = '#d64545';
  }
}

/* 收到 mailto: 链接：拆字段 → 打开发信窗口并预填 */
async function openMailto(uri) {
  let d = {};
  try {
    d = await api('parse_mailto', { uri: uri || 'mailto:' });
  } catch (e) {
    d = {};
  }
  const cur = state.scope?.acc ?? state.scope?.accountId ?? undefined;
  openCompose({ to: d.to || '', cc: d.cc || '', subject: d.subject || '', body: d.body || '', ...(cur ? { accountId: cur } : {}) });
}

/* 自动收信节拍器：两条各自独立的节奏，用一个 15 秒的 tick 比时间戳
   - 「自动收信间隔」sync_every：全部邮箱（六类角色文件夹）的节奏
   - 「常用收件箱间隔」quick_sync_every：只收 ★ 设为常用的账户的收件箱，通常设得更短
   哪一条设成 0 就表示这一条不自动收；勾了「暂停」则两条都停 */
function scheduleAutoSync() {
  clearInterval(state.syncTimer);
  state.syncTimer = null;
  const s = state.settings ?? {};
  if (s.sync_paused === '1') return;
  const globalMins = Number(s.sync_every ?? 0);
  const quickMins = Number(s.quick_sync_every ?? 0);
  // 开了「即时收取」（IMAP IDLE）时常用收件箱已有秒级推送，轮询退成 5 分钟一次的兜底，
  // 免得同一批信被 IDLE 和 30 秒轮询重复收；用户显式设 0（跟随上面/不自动收）时保持原样
  const idleOn = (s.idle_push ?? '1') !== '0';
  const quickEff = quickMins > 0 && idleOn ? Math.max(quickMins, 5) : quickMins;
  // 全量那条也一样：IDLE 已经盯着常用收件箱了，再来一分钟一轮的全量收信只会跟它抢闸门，
  // 把「几十秒就到」拖成几十秒 + 排队，所以开着 IDLE 时全量至少 5 分钟一次（其余文件夹靠它兜底）
  const globalEff = globalMins > 0 && idleOn ? Math.max(globalMins, 5) : globalMins;
  if (!(globalEff > 0) && !(quickEff > 0)) return;
  // 首次排程时把基准时间放在「现在」，免得一进程序就立刻收一轮
  if (!state.lastAutoSync) state.lastAutoSync = Date.now();
  if (!state.lastQuickSync) state.lastQuickSync = Date.now();
  state.syncTimer = setInterval(() => {
    const now = Date.now();
    if (state.syncingAll) return;      // 上一轮还没回来，这一拍先跳过
    if (quickEff > 0 && now - (state.lastQuickSync || 0) >= quickEff * 60000) {
      state.lastQuickSync = now;
      syncQuickFolders(true).catch(() => {});
      return;
    }
    if (globalEff > 0 && now - (state.lastAutoSync || 0) >= Math.min(globalEff, 240) * 60000) {
      state.lastAutoSync = now;
      syncAllFolders(true).catch(() => {});
    }
  }, 15000);
}

/* 只收常用账户的收件箱（「常用收件箱间隔」那条节拍走这里） */
async function syncQuickFolders(silent = true) {
  if (!state.accounts?.length) return;
  if (!state.accounts.some((a) => Number(a.pinned))) return;
  if (state.syncingAll) return;
  state.syncingAll = true;
  try {
    const r = await api('sync_quick');
    await loadTree();
    if (state.scope.id) await loadRows();
    const sb = $('listSub');
    if (sb && r) sb.textContent = r;
  } catch (e) {
    if (!silent) toast(`常用收件箱收取失败：${e}`);
  } finally {
    state.syncingAll = false;
  }
}

/* 窗口大小/位置：记住就存进设置，下次启动按这个开 */
async function saveWindowState() {
  if ((state.settings?.remember_win ?? '1') === '0') return;
  try {
    const w = window.__TAURI__?.window?.getCurrentWindow?.();
    if (!w) return;
    const size = await w.outerSize?.();
    const pos = await w.outerPosition?.();
    if (!size || !pos) return;
    await api('set_settings', {
      values: {
        win_w: String(size.width ?? size),
        win_h: String(size.height ?? 0),
        win_x: String(pos.x ?? 0),
        win_y: String(pos.y ?? 0),
      },
    });
  } catch { /* 拿不到窗口信息就算了 */ }
}

async function restoreWindowState() {
  if ((state.settings?.remember_win ?? '1') === '0') return;
  const s = state.settings ?? {};
  const w = state.settings?.win_w;
  const h = state.settings?.win_h;
  if (!w || !h) return;
  try {
    const win = window.__TAURI__?.window?.getCurrentWindow?.();
    if (!win) return;
    // outerSize() 给的是物理像素，必须用 PhysicalSize 设回去 ——
    // 以前当 LogicalSize/LogicalPosition 用，150% 缩放下会被放大 1.5 倍，窗口越开越大、越开越偏。
    // 位置一律不恢复（窗口统一由 layout_panes 居中，恢复旧坐标会把它拖到屏幕外）；
    // 宽度也不恢复（宽度由三栏宽度算出来），只沿用记忆里的高度，免得启动时窗口横向闪一下。
    const { PhysicalSize } = window.__TAURI__.window;
    const hh = Number(h);
    if (hh > 600) {
      const cur = await win.outerSize?.();
      const cw = Number(cur?.width) > 400 ? Number(cur.width) : Number(w);
      await win.setSize?.(new PhysicalSize(cw, hh));
    }
  } catch { /* 窗口 API 不可用就算了 */ }
}

function applyThemeFromSettings() {
  const pref = state.settings?.theme ?? 'dark';
  state.dark = pref === 'dark' ||
    (pref === 'system' && (window.matchMedia?.('(prefers-color-scheme: dark)').matches ?? false));
  applyTheme();
  applyWinOpacity(state.settings?.win_opacity ?? '100');
}

/// 窗口透明度：只作用在主窗口根元素上，0% 就是完全看不见（弹窗小窗不受影响）
function applyWinOpacity(v) {
  const n = Math.max(0, Math.min(100, Math.round(Number(v))));
  const val = Number.isFinite(n) ? n : 100;
  document.documentElement.style.opacity = String(val / 100);
  const lb = $('sOpacityVal');
  if (lb) lb.textContent = val + '%';
  const sl = $('sOpacity');
  if (sl && Number(sl.value) !== val) sl.value = String(val);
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
  $('davTip').textContent = '正在列目录…';
  const folder = (state.settings?.webdav_folder || '').trim() || 'KikiMail';
  let list = [];
  try {
    list = (await api('dav_rows')) ?? [];
  } catch (e) {
    $('davList').innerHTML = `<div class="sub">${esc(String(e))}</div>`;
    $('davTip').textContent = '没列出目录，检查「设置 → 云附件」里的地址、账号和应用密码。';
    $('davStatus').textContent = '列目录失败';
    return;
  }
  state.davRows = list;
  if (!list.some((f) => f.name === state.davSel)) state.davSel = list.length ? list[0].name : '';
  const files = list.filter((f) => !f.is_dir);
  const total = files.reduce((a, f) => a + (Number(f.size) || 0), 0);
  $('davTip').textContent = `已上传 ${files.length} 个附件，共 ${fmtSize(total)}。存放位置：${folder}`;
  renderDav(list);
  $('davStatus').textContent = files.length
    ? `共 ${files.length} 个文件 · 单击一行选中，再复制/打开/下载/删除。`
    : '目录是空的，可以先「传本地文件」，或者在邮件右键里把附件放上来。';
}

function renderDav(list) {
  if (!list.length) {
    $('davList').innerHTML = '<div class="sub">目录是空的。</div>';
    return;
  }
  $('davList').innerHTML = list
    .map((f) => `<div class="davrow${f.name === state.davSel ? ' on' : ''}" data-name="${esc(f.name)}"
        data-url="${esc(f.url || '')}">
        <span class="dt">${esc(davDate(f.modified))}</span>
        <span class="nm" title="${esc(f.name)}">${f.is_dir ? '▸ ' : ''}${esc(f.name)}</span>
        <span class="sz">${f.is_dir ? '目录' : fmtSize(f.size)}</span>
        <span class="og" title="${esc(f.origin || '')}">${esc(f.origin || '—')}</span>
        <span class="lk" title="${esc(f.url || '')}">${esc(f.url ? f.url.replace(/^https?:\/\//, '') : '—')}</span>
      </div>`)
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
  // 验证码是「抬头就要看见」的东西，优先在系统右下角开一张独立小窗：
  // 主窗口最小化 / 被别的窗口挡住时也不会漏掉。后端弹不出来才退回窗口内这张卡。
  api('code_pop', {
    code: hit.code || '',
    from: hit.from_name || '',
    subject: hit.subject || '',
    id: Number(hit.message_id) || 0,
  }).then((ok) => {
    if (ok) { $('codePop').hidden = true; return; }
    popCodeInApp();
  }).catch(() => popCodeInApp());
}

/* 桌面小窗弹不出来时的退路：还是画在主窗口右下角 */
function popCodeInApp() {
  if (!codeNow) return;
  $('cpCode').textContent = codeNow.code;
  $('cpMeta').textContent = `${codeNow.from_name || ''} · ${codeNow.subject || ''}`;
  $('codePop').hidden = false;
  // 新邮件卡片也在右下角，两张同时出现时让它往上让一格
  if ($('mailPop') && !$('mailPop').hidden) $('mailPop').classList.add('above');
  // 12 秒没人理就自己收起来，别一直压着右下角；鼠标停在这张卡上就不收，
  // 用户正看的时候不能自己消失
  clearTimeout(showCode.timer);
  autoHidePop($('codePop'), 12000, () => { $('codePop').hidden = true; });
}

/* 右下角那些提示卡（新邮件 / 验证码 / 未读 / 待办）的自动收起：
   到点就收，但鼠标正停在卡片上时不收——用户还在看，自己消失就成了坏事。
   鼠标移开以后再重新计时，不用重新弹一遍。 */
function autoHidePop(el, ms, hide) {
  if (!el) return;
  const arm = () => {
    clearTimeout(el._ah);
    if (el.hidden || el.matches(':hover')) return;   // 藏着的、鼠标还压在上面的，都不计时
    el._ah = setTimeout(hide, ms);
  };
  el._armAutoHide = arm;
  arm();
  if (!el._ahBound) {
    el._ahBound = true;
    el.addEventListener('mouseenter', () => clearTimeout(el._ah));
    el.addEventListener('mouseleave', () => { if (el._armAutoHide) el._armAutoHide(); });
  }
}

/* 新邮件提示：右下角一张应用内卡片（跟界面同款配色），不再用 Windows 系统通知。
   系统通知在新版 Windows 上会挂到启动它的宿主进程名下（这机器上显示成「Windows PowerShell」），
   图标、标题、配色都不归程序管，跟界面完全是两个风格。 */
function beep() {
  try {
    const ctx = new (window.AudioContext || window.webkitAudioContext)();
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.type = 'sine';
    osc.frequency.value = 880;
    gain.gain.value = 0.06;
    osc.connect(gain).connect(ctx.destination);
    osc.start();
    osc.stop(ctx.currentTime + 0.12);
    setTimeout(() => ctx.close().catch(() => {}), 400);
  } catch { /* 没声音就算了 */ }
}

function showNewMail(note) {
  if (!note || !note.show) return;      // 关了通知或正在免打扰时段，就只刷列表不弹
  const pop = $('mailPop');
  if (!pop) return;
  $('mpTitle').textContent = note.title || `${note.count || 0} 封新邮件`;
  const rows = $('mpRows');
  rows.innerHTML = (note.items || []).map((it) => `
    <div class="mrow" data-id="${Number(it.id)}">
      <span class="who">${esc(it.who || '')}</span>
      <span class="subj">${esc(it.subject || '（无主题）')}</span>
    </div>`).join('');
  // 验证码卡片也在右下角，两张同时出现时往上让一格
  pop.classList.toggle('above', $('codePop') && !$('codePop').hidden);
  pop.hidden = false;
  if (note.sound) beep();
  // 9 秒自动收；鼠标停在这张卡上（正在看）就一直留着
  clearTimeout(showNewMail.timer);
  autoHidePop(pop, 9000, () => { pop.hidden = true; });
}

function hideNewMail() {
  const pop = $('mailPop');
  if (pop) pop.hidden = true;
  clearTimeout(showNewMail.timer);
  if (pop) clearTimeout(pop._ah);
}

function initMailPop() {
  const pop = $('mailPop');
  if (!pop) return;
  window.__kmShowNewMail = showNewMail;   // 方便调试时手动弹一张看看样式
  window.__kmAsk = askConfirm;            // 同上：手动弹一次确认框
  $('mpClose')?.addEventListener('click', hideNewMail);
  $('mpOpen')?.addEventListener('click', () => {
    hideNewMail();
    if (state.scope.kind !== 'view' || state.scope.id !== 'inbox_all') {
      const el = document.querySelector('[data-scope="inbox_all"]');
      if (el) el.click();
    }
  });
  // 点卡片里的某一行，直接打开那封
  $('mpRows')?.addEventListener('click', async (e) => {
    const row = e.target.closest('.mrow');
    if (!row) return;
    hideNewMail();
    try { await openMail(Number(row.dataset.id)); } catch { /* 打不开就算了 */ }
  });
}

/* 确认框：把原来 20 来处 window.confirm 全换成本程序的卡片。
   返回 Promise<boolean>，调用处写成 if (!(await askConfirm('...'))) return; */
function askConfirm(msg, opts = {}) {
  const mask = $('askMask');
  if (!mask) return Promise.resolve(window.confirm(msg));   // 老页面兜底
  $('askTitle').textContent = opts.title || '确认操作';
  $('askBody').textContent = msg;
  $('askYes').textContent = opts.ok || '确定';
  $('askNo').textContent = opts.cancel || '取消';
  mask.hidden = false;
  // 危险操作默认落在「取消」上，回车也不至于手滑删掉
  $('askNo').focus();
  return new Promise((resolve) => {
    const done = (val) => {
      mask.hidden = true;
      $('askYes').onclick = null;
      $('askNo').onclick = null;
      mask.onclick = null;
      document.removeEventListener('keydown', onKey, true);
      resolve(val);
    };
    const onKey = (e) => {
      if (e.key === 'Escape') { e.preventDefault(); done(false); }
      else if (e.key === 'Enter') { e.preventDefault(); done(true); }
    };
    $('askYes').onclick = () => done(true);
    $('askNo').onclick = () => done(false);
    mask.onclick = (e) => { if (e.target === mask) done(false); };
    document.addEventListener('keydown', onKey, true);
  });
}

async function copyCode() {  if (!codeNow) return;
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
/* 可改的快捷键：id / 说明 / 默认键 / 动作。存 settings.keys_json（JSON 字符串）。
   单键动作（J K M S Del Enter）保持固定，跟普通版的「常用项都可改」口径一致。 */
const KEYACTIONS = [
  // 跟普通版一样：菜单里带快捷键的动作都能改键，表格按动作名排
  { id: 'compose', label: '写邮件', def: 'Ctrl+N', run: () => openCompose() },
  { id: 'reply', label: '回复', def: 'Ctrl+R', run: () => { if (state.current) replyMail(state.current); } },
  { id: 'reply_all', label: '回复全部', def: 'Ctrl+Shift+R', run: () => { if (state.current) replyAllMail(state.current); } },
  { id: 'forward', label: '转发', def: 'Ctrl+Shift+F', run: () => { if (state.current) forwardMail(state.current); } },
  { id: 'unread', label: '标为未读', def: 'Ctrl+U', run: () => { const ids = curIds(); if (ids.length) markMany(ids, false); } },
  { id: 'flag', label: '添加/取消星标', def: 'S', run: () => { if (state.current) toggleFlag(state.current); } },
  { id: 'archive', label: '归档', def: 'E', run: () => archiveMany() },
  { id: 'del', label: '删除', def: 'Del', run: () => deletePicked() },
  { id: 'next', label: '下一封', def: 'J', run: () => stepRow(1) },
  { id: 'prev', label: '上一封', def: 'K', run: () => stepRow(-1) },
  { id: 'quickreply', label: '快速回复发送', def: 'Ctrl+Enter', run: () => { $('quickReply').focus(); } },
  { id: 'sync_all', label: '收取全部邮件', def: 'F5', run: () => syncAllFolders() },
  { id: 'sync', label: '立即收取', def: 'F5', run: () => $('btnSync').click() },
  { id: 'refresh', label: '刷新列表', def: 'F9', run: () => { loadTree().then(() => loadRows()); } },
  { id: 'settings', label: '系统设置', def: 'Ctrl+,', run: () => openSettings() },
  { id: 'lock', label: '立即锁定', def: 'Ctrl+L', run: () => openLock() },
  { id: 'attach', label: '附件中心', def: 'Ctrl+Shift+A', run: () => openAttCenter() },
  { id: 'search', label: '搜索', def: 'Ctrl+F', run: () => { $('search').focus(); $('search').select(); } },
  { id: 'theme', label: '切亮 / 暗', def: 'Ctrl+Shift+D', run: () => toggleTheme() },
  { id: 'help', label: '快捷键与搜索语法', def: 'F1', run: () => openShortcuts() },
  { id: 'quit', label: '退出程序', def: 'Ctrl+Q', run: () => quitApp() },
];

// 「回复全部」：发件人 + 原来的收件人/抄送，去掉自己这个地址
function replyAllMail(m) {
  const me = String(state.accounts?.find((a) => Number(a.id) === Number(m.account_id))?.email || '').toLowerCase();
  const seen = new Set();
  const list = [];
  for (const raw of [m.from_addr, m.to_addrs, m.cc_addrs]) {
    for (const one of String(raw || '').split(/[;,]/)) {
      const addr = one.trim().replace(/^.*<(.+)>$/, '$1');
      const low = addr.toLowerCase();
      if (!addr || low === me || seen.has(low)) continue;
      seen.add(low);
      list.push(addr);
    }
  }
  const quote = state.settings?.reply_quote !== '0'
    ? `\n\n—— 原邮件 ——\n发件人：${m.from_name || ''} <${m.from_addr || ''}>\n时间：${fmtDate(m.date_ts)}\n\n${m.body_text || ''}`
    : '';
  openCompose({
    title: '回复全部',
    accountId: m.account_id,
    to: list.join(', '),
    subject: `Re: ${normSubject(m.subject)}`,
    body: quote,
    replyTo: m.id,
  });
  setTimeout(() => caretToStart($('cBody')), 60);
}

function archiveMany() {
  const ids = curIds();
  if (!ids.length) return;
  api('archive_messages', { ids }).then(() => {
    state.current = null;
    state.picked.clear();
    return loadTree().then(() => loadRows());
  }).then(() => toast(`已归档 ${ids.length} 封`)).catch((err) => toast(`归档失败：${err}`));
}

async function deletePicked() {
  const ids = curIds();
  if (!ids.length) return;
  if (!(await askConfirm(`删除选中的 ${ids.length} 封邮件？`))) return;
  try {
    await api('delete_messages', { ids });
    state.current = null;
    state.picked.clear();
    await loadTree();
    await loadRows();
    toast(`已删除 ${ids.length} 封`);
  } catch (err) { toast(`删除失败：${err}`); }
}

function keyCombo(e) {
  const named = {
    Enter: 'Enter', Escape: 'Esc', ' ': 'Space', ArrowUp: 'Up', ArrowDown: 'Down',
    ArrowLeft: 'Left', ArrowRight: 'Right', Delete: 'Del', Backspace: 'Backspace', Tab: 'Tab',
  };
  const parts = [];
  if (e.ctrlKey || e.metaKey) parts.push('Ctrl');
  if (e.altKey) parts.push('Alt');
  if (e.shiftKey) parts.push('Shift');
  let k = e.key || '';
  if (!k || ['Control', 'Shift', 'Alt', 'Meta'].includes(k)) return parts.join('+');
  k = named[k] ?? (k.length === 1 ? k.toUpperCase() : k);
  parts.push(k);
  return parts.join('+');
}

function customKeys() {
  try {
    return JSON.parse(state.settings?.keys_json || '{}') ?? {};
  } catch {
    return {};
  }
}

function keyMap() {
  const custom = customKeys();
  const map = new Map();
  for (const a of KEYACTIONS) map.set(String(custom[a.id] || a.def).toLowerCase(), a);
  return map;
}

/* 设置页里的那一列输入框：点住按组合键就记下来，Backspace 恢复默认 */
function renderKeySettings() {
  const box = $('sKeys');
  if (!box) return;
  const custom = customKeys();
  // 两列排：左列前一半、右列后一半，行数按条目数算，一屏放得下就不用滚动条
  const rows = Math.max(1, Math.ceil(KEYACTIONS.length / 2));
  box.style.gridTemplateRows = `repeat(${rows}, minmax(0, auto))`;
  box.innerHTML = KEYACTIONS.map((a) => `<div class="crow"><label>${esc(a.label)}</label>
    <input class="keybox" data-key="${a.id}" readonly value="${esc(custom[a.id] || a.def)}"
      title="默认 ${esc(a.def)}；点一下输入框直接按新组合，Backspace 恢复默认"
      style="max-width:132px"></div>`).join('');
  box.querySelectorAll('.keybox').forEach((el) => {
    el.addEventListener('keydown', (ev) => {
      ev.preventDefault();
      if (ev.key === 'Backspace') {
        const a = KEYACTIONS.find((x) => x.id === el.dataset.key);
        el.value = a ? a.def : '';
        return;
      }
      const c = keyCombo(ev);
      if (c && /[^+]$/.test(c) && !/^(Ctrl|Shift|Alt)$/.test(c)) el.value = c;
    });
  });
}

function collectKeys() {
  const out = {};
  document.querySelectorAll('#sKeys .keybox').forEach((el) => {
    const v = String(el.value || '').trim();
    const a = KEYACTIONS.find((x) => x.id === el.dataset.key);
    if (a && v && v !== a.def) out[a.id] = v;
  });
  return out;
}

function bindShortcuts() {
  document.addEventListener('keydown', (e) => {
    const inInput = ['INPUT', 'TEXTAREA', 'SELECT'].includes(e.target?.tagName);
    const ctrl = e.ctrlKey || e.metaKey;

    // 先查用户改过的键位表；输入框里只让带 Ctrl / Alt 的组合生效
    const combo = keyCombo(e);
    const act = combo && keyMap().get(combo.toLowerCase());
    if (act && (!inInput || ctrl || e.altKey)) {
      e.preventDefault();
      act.run();
      return;
    }
    if (inInput) return;

    if (e.key === 'j' || e.key === 'ArrowDown') { e.preventDefault(); stepRow(1); return; }
    if (e.key === 'k' || e.key === 'ArrowUp') { e.preventDefault(); stepRow(-1); return; }
    // 已读 / 星标 / 删除：直接作用在当前这封（或多选的那几封）上
    if (e.key.toLowerCase() === 'm') { e.preventDefault(); const ids = curIds(); if (ids.length) markMany(ids, e.shiftKey ? false : true); return; }
    if (e.key.toLowerCase() === 's' && !e.shiftKey) {
      e.preventDefault();
      const ids = curIds();
      if (!ids.length) return;
      const on = !(state.current?.flagged);
      api('set_flagged', { ids, flagged: on }).then(() => {
        ids.forEach((id) => { const r = state.allRows.find((x) => Number(x.id) === id); if (r) r.flagged = on ? 1 : 0; });
        if (state.current) state.current.flagged = on ? 1 : 0;
        renderList();
        toast(on ? '已加星标' : '已取消星标');
      }).catch((err) => toast(`星标失败：${err}`));
      return;
    }
    if (e.key === 'Delete') {
      e.preventDefault();
      const ids = curIds();
      if (!ids.length) return;
      // 这里是同步的键盘处理器，用它自己的 then 链，别把整个监听改成 async
      askConfirm(`删除选中的 ${ids.length} 封邮件？`).then((ok) => {
        if (!ok) return;
        api('delete_messages', { ids }).then(async () => {
          state.current = null; state.picked.clear();
          await loadTree(); await loadRows();
          toast(`已删除 ${ids.length} 封`);
        }).catch((err) => toast(`删除失败：${err}`));
      });
      return;
    }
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
  // 正文的深浅是后端按 dark 重写成一套 HTML 的，切主题后当前这封要重新拉一遍，
  // 否则暗色下正文还是白底（普通版切主题正文也跟着变）
  if (state.current?.id) openMail(state.current.id).catch(() => {});
}



/* --------------------------------------------------------------- 小菜单 */
/* 列表某一行上右键：弹出这一行能干的事（打开、已读、星标、移动、归档、删除、翻译、导出…）。
   网易邮箱大师、普通版都是这么用的。 */
/* 二级菜单的收起定时器：鼠标从父项挪到右边子菜单中间要过一条缝，给一点缓冲 */
let ctxSubTimer = 0;

function hideCtxSub() {
  clearTimeout(ctxSubTimer);
  const s = $('ctxSub');
  if (s) { s.hidden = true; s.innerHTML = ''; s._owner = null; }
}

function hideCtxMenu() {
  hideCtxSub();
  const m = $('ctxMenu');
  if (m) { m.hidden = true; m.innerHTML = ''; }
}

/* 把一层菜单项画进某个容器里（主菜单和二级菜单都用这一套） */
function ctxFill(box, items, onPick) {
  box.innerHTML = '';
  for (const it of items) {
    if (it === '-') {
      const d = document.createElement('div');
      d.className = 'ctxsep';
      box.appendChild(d);
      continue;
    }
    const [label, fn, cls] = it;
    const b = document.createElement('button');
    b.textContent = label;
    if (cls) b.className = cls;
    if (Array.isArray(fn)) {
      // 带子菜单的一项：只标出有个 ▸，真正的子菜单在主菜单右侧单独弹
      b.classList.add('has-sub');
      b.textContent = `${label} ▸`;
      b._sub = fn;
      box.appendChild(b);
      continue;
    }
    if (typeof fn !== 'function') {
      b.disabled = true;
      b.classList.add('hint');
      box.appendChild(b);
      continue;
    }
    b.addEventListener('click', (e) => { e.stopPropagation(); hideCtxMenu(); fn(); });
    box.appendChild(b);
  }
}

/* 二级菜单：贴在那一项右边弹出来（右边放不下就翻到左侧），跟网易邮箱大师一样。
   内容里还有 ▸ 的话就接着往右再弹一层，不再把主菜单替换掉。 */
function ctxOpenSub(btn, items) {
  const m = $('ctxMenu');
  const s = $('ctxSub');
  if (!s) return;
  const same = s._owner === btn && !s.hidden;
  if (same) return;               // 已经在它右边开着，别重画
  clearTimeout(ctxSubTimer);
  ctxFill(s, items);
  s.hidden = false;
  const mr = m.getBoundingClientRect();
  const br = btn.getBoundingClientRect();
  const w = s.offsetWidth;
  const h = s.offsetHeight;
  let x = mr.right + 2;
  if (x + w > window.innerWidth - 8) x = mr.left - w - 2;  // 窗口右边不够就翻到左边
  let y = br.top - 5;
  if (y + h > window.innerHeight - 8) y = window.innerHeight - h - 8;
  if (y < 8) y = 8;
  s.style.left = `${Math.max(8, x)}px`;
  s.style.top = `${y}px`;
  s._owner = btn;
  // 子菜单里再带 ▸ 的，同样滑过去就往右再弹一层
  s.querySelectorAll('button.has-sub').forEach((sb) => {
    sb.addEventListener('mouseenter', () => ctxOpenSubDeep(sb, sb._sub));
    sb.addEventListener('click', (e) => { e.stopPropagation(); ctxOpenSubDeep(sb, sb._sub); });
  });
  btn.classList.add('sub-on');
}

/* 菜单里嵌的一层：内容就直接画在这个按钮的父容器右边（目前只有主菜单一层，
   这里做成跟随父容器，够用且不会互相盖住） */
function ctxOpenSubDeep(btn, items) {
  btn.classList.add('sub-on');
  // 简单起见：第三层以后不再往右弹，直接复用二级菜单面板
  ctxOpenSub(btn, items);
}

/* 菜单太长/太宽时把它夹回窗口里 */
function ctxPlace(m, x, y) {
  // 高度按内容给足：多数菜单能一屏装下，就不该再露出滚动条；
  // 只有窗口特别矮、内容真的放不下时才让它在视口内滚（条子已隐藏，靠滚轮翻）。
  m.style.maxHeight = 'none';
  const full = m.offsetHeight;
  const avail = window.innerHeight - 16;
  m.style.maxHeight = `${Math.max(120, Math.min(full, avail))}px`;
  const w = m.offsetWidth;
  const h = m.offsetHeight;
  let nx = x;
  let ny = y;
  if (nx + w > window.innerWidth - 8) nx = window.innerWidth - w - 8;
  if (ny + h > window.innerHeight - 8) ny = window.innerHeight - h - 8;
  m.style.left = `${Math.max(8, nx)}px`;
  m.style.top = `${Math.max(8, ny)}px`;
}

/* 主菜单画一层：带 ▸ 的项滑过去就在右侧弹子菜单，点它也一样 */
function ctxPaint(m) {
  ctxFill(m, m._items ?? [], null);
  if (m._head) {
    const h = document.createElement('div');
    h.className = 'ctxhead';
    h.textContent = m._head;
    m.prepend(h);
  }
  // 刚弹出来的这一小会儿别响应「滑过去就展开」：光标本来就压在某一项上，
  // 不然菜单一出来就直接跳到右边的子菜单里去了
  const bornAt = (m._bornAt = Date.now());
  for (const b of m.querySelectorAll('button.has-sub')) {
    b.addEventListener('mouseenter', () => {
      if (Date.now() - bornAt < 205) return;
      ctxOpenSub(b, b._sub);
    });
    b.addEventListener('mouseleave', () => {
      clearTimeout(ctxSubTimer);
      ctxSubTimer = setTimeout(() => {
        const s = $('ctxSub');
        if (s && s._owner === b && !s.matches(':hover')) hideCtxSub();
      }, 260);
    });
    b.addEventListener('click', (e) => { e.stopPropagation(); ctxOpenSub(b, b._sub); });
  }
  // 滑到普通项上就把右边那层收掉（跟系统菜单一样，一次只开一个）
  for (const b of m.querySelectorAll('button:not(.has-sub)')) {
    b.addEventListener('mouseenter', () => { clearTimeout(ctxSubTimer); hideCtxSub(); });
  }
  // 鼠标挪进右侧子菜单就别收，离开子菜单再收
  const s = $('ctxSub');
  if (s) {
    s.onmouseenter = () => clearTimeout(ctxSubTimer);
    s.onmouseleave = () => {
      clearTimeout(ctxSubTimer);
      ctxSubTimer = setTimeout(() => hideCtxSub(), 260);
    };
  }
  // 鼠标整个离开菜单（也没进子菜单）就收起右边那层
  m.onmouseleave = () => {
    clearTimeout(ctxSubTimer);
    ctxSubTimer = setTimeout(() => {
      const sub = $('ctxSub');
      if (sub && !sub.matches(':hover')) hideCtxSub();
    }, 260);
  };
}
/* 列表某一行上右键：弹出这一行能干的事（打开、已读、星标、移动、归档、删除、翻译、导出…）。
   item 写成 [文字, 函数] 或 [文字, [子项…]]；item 为 '-' 是分隔线；函数位写 null 就是一行灰字提示。
   带子菜单的那些：鼠标滑过去就在这份菜单右边再弹一层（不替换主菜单）。 */
function showCtxMenu(ev, items, headText) {
  const m = $('ctxMenu');
  hideCtxSub();
  m._items = items;
  m._head = headText || '';
  ctxPaint(m);
  m.hidden = false;
  // 先量再贴边：右键点在右下角的时候菜单也不会跑出窗口
  ctxPlace(m, ev.clientX, ev.clientY);
}
async function openContextMenu(ev, row) {
  const ids = (row.ids && row.ids.length ? row.ids : [row.id]).map(Number);
  const many = ids.length > 1;
  const after = async (fn) => { await fn(); await loadTree(); await loadRows(); };
  const say = (t) => { $('listSub').textContent = t; };

  // 已有的标签（「添加标签 ▸」和自动打标签都用它）
  let labelNames = [];
  try {
    labelNames = ((await api('labels_list')) ?? []).map((l) => String(l.label || '')).filter(Boolean);
  } catch { /* 没标签就当空表 */ }

  const extraNow = async () => (await api('mail_extra', { id: Number(row.id) }).catch(() => null)) ?? { labels: '', note: '', todo: 0 };

  // —— 已读 / 星标 ——
  const setSeen = async (seen) => { await markMany(ids, seen); refreshTitle(); };
  const setFlag = async (next) => {
    try {
      await api('set_flagged', { ids, flagged: next });
      ids.forEach((id) => { const r = state.allRows.find((x) => Number(x.id) === id); if (r) r.flagged = next ? 1 : 0; });
      renderList();
    } catch (e) { say(`星标失败：${e}`); }
  };

  // —— 稍后处理 / 待办 ——
  const snoozeTo = async (ts, text) => {
    try {
      await api('set_snooze', { id: Number(row.id), until: ts });
      say(text);
      await loadRows();
    } catch (e) { say(`没设上：${e}`); }
  };
  const snoozeAsk = async () => {
    const v = await ask('什么时候再看', '', '写「3小时」「明天 08:00」都行');
    if (v === undefined) return;
    const ts = parseWhen(String(v));
    if (!ts) return say('时间没看懂，换个写法试试');
    await snoozeTo(ts, `已稍后到 ${new Date(ts * 1000).toLocaleString('zh-CN')}`);
  };
  const tomorrow9 = () => { const d = new Date(); d.setDate(d.getDate() + 1); d.setHours(9, 0, 0, 0); return Math.floor(d.getTime() / 1000); };
  const today18 = () => { const d = new Date(); d.setHours(18, 0, 0, 0); return Math.floor(d.getTime() / 1000); };
  const nextMon9 = () => {
    const d = new Date();
    const add = (8 - d.getDay()) % 7 || 7;
    d.setDate(d.getDate() + add); d.setHours(9, 0, 0, 0);
    return Math.floor(d.getTime() / 1000);
  };
  const todoOn = async () => { await api('set_todo', { id: Number(row.id), todo: true }); say('已加入待办'); await loadRows(); };
  const todoOff = async () => { await api('set_todo', { id: Number(row.id), todo: false }); say('已移出待办'); await loadRows(); };
  const todoDue = async () => {
    const v = await ask('什么时候提醒我', '', '写「2小时」「3天」「明天 09:00」或「2026-01-05 14:30」都行');
    if (v === undefined) return;
    const ts = parseWhen(String(v));
    if (!ts) return say('时间没看懂，换个写法试试');
    await api('set_todo', { id: Number(row.id), todo: true, due: ts });
    say(`已加入待办，${new Date(ts * 1000).toLocaleString('zh-CN')} 提醒`);
    await loadRows();
  };

  // —— 删除 / 归档 ——
  const archive = async () => {
    try {
      await api('archive_messages', { ids });
      state.current = null;
      await after(() => {});
      say(`已归档 ${ids.length} 封`);
    } catch (e) { say(`归档失败：${e}`); }
  };
  const del = async () => {
    const tip = many
      ? `删除这一组里的 ${ids.length} 封邮件？本地直接删掉，之后再收取也不会拉回来。`
      : '删除这封邮件？本地直接删掉，之后再收取也不会拉回来。';
    if (!(await askConfirm(tip))) return;
    try {
      const done = await api('delete_messages', { ids });
      if (state.current && ids.includes(Number(state.current.id))) state.current = null;
      if (state.group) state.group.ids = state.group.ids.filter((x) => !ids.includes(Number(x)));
      await after(() => {});
      say(`已删除 ${done} 封`);
    } catch (e) { say(`删除失败：${e}`); }
  };

  // —— 标签 / 备注 ——
  const addLabel = async (name) => {
    const ex = await extraNow();
    const mine = String(ex.labels || '').split(',').map((x) => x.trim()).filter(Boolean);
    if (!mine.includes(name)) mine.push(name);
    try {
      await api('set_labels', { id: Number(row.id), labels: mine.join(',') });
      row.labels = mine.join(',');
      if (state.current && Number(state.current.id) === Number(row.id)) openMail(row.id).catch(() => {});
      renderList();
      say(`已加标签「${name}」`);
    } catch (e) { say(`标签没存上：${e}`); }
  };
  const addNote = async () => {
    const ex = await extraNow();
    const v = await ask('备注', ex?.note || '', '只存在本机，不写进邮件');
    if (v === undefined) return;
    try {
      await api('set_note', { id: Number(row.id), note: String(v) });
      if (state.current && Number(state.current.id) === Number(row.id)) await openMail(row.id);
      say(v ? '备注已保存' : '备注已清空');
    } catch (e) { say(`备注没存上：${e}`); }
  };

  // —— 自动打标签（子菜单里选已有标签，或新建一个） ——
  const autoLabelByFrom = async (name) => {
    try {
      await api('save_rule', {
        name: `自动标签：${row.from_addr || name}`,
        conditions: JSON.stringify([{ field: 'from', op: 'contains', value: row.from_addr || '' }]),
        actions: JSON.stringify([{ type: 'label', value: name }]),
        matchAll: true,
      });
      const hits = (await api('run_rules_on', { id: Number(row.id) })) ?? [];
      await loadTree(); await loadRows();
      toast(hits.length ? `规则已建好，这封已贴「${name}」` : '规则已建好（这封没命中）');
    } catch (e) { toast(`建规则失败：${e}`); }
  };
  const autoLabelBySubject = async () => {
    const kw = await ask('主题里带哪个词', '', '填一个关键词，比如「发票」');
    const word = String(kw ?? '').trim();
    if (!word) return;
    const label = await ask('打到哪个标签', word, '以后主题里带这个词的邮件自动贴这个标签');
    const name = String(label ?? '').trim() || word;
    try {
      await api('save_rule', {
        name: `自动标签：主题含「${word}」`,
        conditions: JSON.stringify([{ field: 'subject', op: 'contains', value: word }]),
        actions: JSON.stringify([{ type: 'label', value: name }]),
        matchAll: true,
      });
      toast(`已建规则：主题含「${word}」→ 贴「${name}」`);
    } catch (e) { toast(`建规则失败：${e}`); }
  };

  // —— 移动 / 导出 / 云附件 ——
  const moveToFolder = async (fid) => {
    try {
      await api('move_messages', { ids, folder_id: Number(fid) });
      state.current = null;
      await after(() => {});
      say(`已移动 ${ids.length} 封`);
    } catch (e) { say(`移动失败：${e}`); }
  };
  const folderItems = state.folders
    .filter((f) => !state.current || Number(f.account_id) === Number(state.current.account_id ?? row.account_id))
    .filter((f) => !['all'].includes(f.role))
    .map((f) => [String(f.display || f.name), () => moveToFolder(Number(f.id))]);
  const attachList = (() => {
    const names = String(row.attach_names || '').split(/[;；,，]/).map((x) => x.trim()).filter(Boolean);
    return names;
  })();
  const pushAttachToDav = async () => {
    try {
      const list = (await api('attachments', { messageId: Number(row.id) })) ?? [];
      if (!list.length) return say('这封邮件没抓到附件本体，放不上去');
      let n = 0;
      for (const a of list) {
        try { await api('dav_upload', { localPath: a.path, name: a.name }); n += 1; } catch { /* 单个失败跳过 */ }
      }
      say(n ? `已把 ${n} 个附件放到云附件空间` : '一个都没传上去');
    } catch (e) { say(`上传失败：${e}`); }
  };

  // —— 不重要 / 翻译 ——
  const low = String(row.labels || '').split(',').map((x) => x.trim()).includes('不重要');
  const toggleLow = async () => {
    try {
      const ex = await extraNow();
      const mine = String(ex.labels || '').split(',').map((x) => x.trim()).filter(Boolean);
      const next = low ? mine.filter((x) => x !== '不重要') : [...mine.filter((x) => x !== '不重要'), '不重要'];
      await api('set_labels', { id: Number(row.id), labels: next.join(',') });
      row.labels = next.join(',');
      renderList();
      say(low ? '已取消「不重要」' : '已标为不重要');
    } catch (e) { say(`没改成：${e}`); }
  };

  const clearLabels = async () => {
    try {
      await api('set_labels', { id: Number(row.id), labels: '' });
      row.labels = '';
      if (state.current && Number(state.current.id) === Number(row.id)) openMail(row.id).catch(() => {});
      renderList();
      say('已清空这封的标签');
    } catch (e) { say(`清空失败：${e}`); }
  };
  const hasMine = String(row.labels || '').split(',').some((x) => x.trim());
  const labelSub = labelNames.length
    ? [...labelNames.map((n) => [String(n), () => addLabel(n)]),
      '-',
      ['新建标签…', () => (window.km?.openLabMgr ? window.km.openLabMgr() : toast('去 工具 → 标签管理 里新建'))],
      ...(hasMine ? ['-', ['清空这封的标签', clearLabels]] : [])]
    : [['还没有标签，先去建一个…', () => (window.km?.openLabMgr ? window.km.openLabMgr() : toast('去 工具 → 标签管理 里新建'))]];

  const autoFromSub = labelNames.length
    ? [...labelNames.map((n) => [String(n), () => autoLabelByFrom(n)]),
      '-',
      ['用新标签…', async () => {
        const v = await ask('打什么标签', '', '以后这个发件人的来信自动贴这个标签');
        const name = String(v ?? '').trim();
        if (!name) return;
        await autoLabelByFrom(name);
      }]]
    : [['用新标签…', async () => {
      const v = await ask('打什么标签', '', '以后这个发件人的来信自动贴这个标签');
      const name = String(v ?? '').trim();
      if (!name) return;
      await autoLabelByFrom(name);
    }]];

  const items = [];
  // 标为已读 / 标为未读：两条都常驻，放在菜单最顶端（不按当前状态只留一条）
  items.push(['标为已读', () => setSeen(true)]);
  items.push(['标为未读', () => setSeen(false)]);
  items.push('-');
  if (many) {
    items.push(['展开这一组', () => {
      const cur = currentRows().find((x) => Number(x.id) === Number(row.id));
      if (cur) openGroup(cur);
    }]);
    items.push('-');
  }
  items.push(['回复', () => replyMail(row)]);
  items.push(['回复全部', () => {
    const others = [...splitAddrs(row.to_addrs), ...splitAddrs(row.cc_addrs)]
      .filter((a) => !String(row.from_addr || '').toLowerCase().includes(a.toLowerCase()));
    openCompose({
      title: '回复全部',
      accountId: row.account_id,
      to: row.from_addr || '',
      cc: others.join(', '),
      subject: `Re: ${normSubject(row.subject)}`,
      body: state.settings?.reply_quote !== '0'
        ? `\n\n—— 原邮件 ——\n发件人：${row.from_name || ''} <${row.from_addr || ''}>\n时间：${fmtDate(row.date_ts)}\n\n${row.body_text || ''}`
        : '',
      replyTo: row.id,
    });
  }]);
  items.push(['转发', () => forwardMail(row)]);
  items.push([row.flagged ? '取消星标' : '加星标', () => setFlag(!row.flagged)]);
  items.push('-');
  items.push(['稍后处理', [
    ['1 小时后', () => snoozeTo(Math.floor(Date.now() / 1000) + 3600, '一小时后提醒（到点回到收件箱）')],
    ['今天 18:00', () => snoozeTo(today18(), '今天 18:00 提醒')],
    ['明天 09:00', () => snoozeTo(tomorrow9(), '明天 09:00 提醒')],
    ['下周一 09:00', () => snoozeTo(nextMon9(), '下周一 09:00 提醒')],
    '-',
    ['自己定个时间…', snoozeAsk],
    // 已经在稍后处理里的才给「取消」，跟普通版一样按当前状态出现
    ...(Number(row.snooze_until || 0) > Math.floor(Date.now() / 1000)
      ? ['-', ['取消稍后处理', () => snoozeTo(0, '已取消稍后处理，回到收件箱')]]
      : []),
  ]]);
  items.push(['待办', [
    ['加入待办', todoOn],
    ['待办定时间…', todoDue],
    ['移出待办', todoOff],
    '-',
    // 普通版这两项在待办子菜单里：待办邮件的附件能落到本机一个固定目录，随时打开看
    ['打开待办附件目录', async () => {
      try {
        const dir = await api('collect_todo_attachments');
        await api('open_path', { path: dir });
        say(`待办附件都在 ${dir}`);
      } catch (e) { say(`打开失败：${e}`); }
    }],
  ]]);
  items.push('-');
  items.push(['归档', archive]);
  items.push(['删除', del, 'danger']);
  if (many) {
    items.push([`删除聚合内所有（${ids.length} 封）`, async () => {
      if (!(await askConfirm(`把这一组里的 ${ids.length} 封邮件全部删掉？删的是本地副本，之后不再拉回来。`))) return;
      try {
        const done = await api('delete_messages', { ids });
        state.current = null;
        if (state.group) state.group.ids = [];
        await after(() => {});
        say(`已删除聚合内 ${done} 封`);
      } catch (e) { say(`删除失败：${e}`); }
    }, 'danger']);
  }
  items.push('-');
  items.push(['添加标签', labelSub]);
  items.push('-');
  items.push(['添加备注…', addNote]);
  items.push(['自动为该发件人打标签', autoFromSub]);
  items.push(['自动为特定主题关键词打标签', autoLabelBySubject]);
  items.push(['移动到', folderItems.length ? folderItems : [['这个账号只有收件箱，没别的文件夹', null]]]);
  // 网易邮箱大师那套：右键某一封 → 把同一发件人（或同一主题）的邮件聚合成一组看，
  // 只在这个邮箱里聚，别家邮箱的不混进来
  {
    const who = ((row.from_name || '').trim() || (row.from_addr || '').trim()).slice(0, 14);
    const sub = [
      [`聚合${who ? `${who}的` : '这个发件人的'}所有邮件`, () => groupHere(row, 'from')],
      ['聚合相同主题的邮件', () => groupHere(row, 'subject')],
      ['聚合自定义关键词的邮件…', () => groupHereByKeyword(row)],
    ];
    // 已经有组了：把这封（或这个词）**并进**原来那组，别另起一组。
    // 例：已经聚了「中国石化」，安徽石化、XX 石化的发票也并进这一组里看。
    // 组可能有几十个，菜单里不列组名，点一下弹选择框（可搜）。
    const selfKw = ((row.from_name || '').trim() || (row.from_addr || '')).toLowerCase();
    const groups = aggGroupsOf(row.account_id)
      .filter((g) => !g.rules.some((r) => String(r.kw || '').toLowerCase() === selfKw));
    if (groups.length) {
      sub.push('-');
      sub.push([`并进已有聚合…（${groups.length} 个组）`, () => joinAggGroup(row)]);
    }
    if (row.ruleGroup) {
      sub.push('-');
      sub.push([`给「${row.ruleGroup}」再加个关键词…`, () => addKeywordToGroup(row, row.ruleGroup)]);
    }
    items.push(['聚合', sub]);
  }
  items.push(['导出·分享', [
    ['长截图', async () => { await selectRow(row); await exportCurrent(row, 'image'); }],
    ['导出 PDF', async () => { await selectRow(row); await exportCurrent(row, 'pdf'); }],
    ['导出邮件（.eml）…', async () => { await selectRow(row); await exportEml(row); }],
    ['打印…', async () => { await selectRow(row); await printCurrent(row); }],
  ]]);
  items.push(['云附件（WebDAV）', [
    [`把附件放到云附件空间${attachList.length ? `（${attachList.length} 个）` : ''}`, pushAttachToDav],
    ['打开云附件空间…', () => openDav()],
  ]]);
  items.push(['链接安全检查…', async () => { await selectRow(row); await openLinkCheck(row); }]);
  items.push(['把当前邮件转成过滤规则…', async () => { await openRuleFrom(row); }]);
  items.push('-');
  items.push([low ? '取消「不重要」' : '标为不重要', toggleLow]);
  items.push(['翻译邮件', async () => { await selectRow(row); await translateCurrent(row); }]);
  items.push('-');
  items.push(['更多', [
    ['朗读', async () => { await selectRow(row); await toggleSpeak(row); }],
    ['加入通讯录', async () => { await addContactFrom(row); }],
    ['查看与他的往来邮件', () => peerMails(row)],
    ['只看这个发件人的邮件', () => {
      const addr = row.from_addr || (String(row.from_name || '').match(/[\w.+-]+@[\w.-]+/) ?? [''])[0];
      if (!addr) return toast('这封没解析出发件人地址');
      setFilter('from', addr, addr);
    }],
    ['按主题关键词筛选…', async () => {
      const kw = await ask('按主题关键词筛选', '', '列表只剩主题里带这个词的邮件');
      const v = String(kw ?? '').trim();
      if (!v) return;
      setFilter('subject', v, `主题含「${v}」`);
    }],
    ['稍后处理 / 待办面板…', async () => {
      await selectRow(row);
      const ex = await extraNow();
      state.extra = ex;
      showMenu('readerMore', document.getElementById('listTitle') || document.body, readerMoreItems(row, ex));
    }],
    [many ? '复制这一组的主题' : '复制主题', async () => {
      try { await navigator.clipboard.writeText(String(row.subject || '')); say('主题已复制'); }
      catch { say('复制没成功，可以手动选中'); }
    }],
  ]]);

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

/* 附件：在标题栏下面摊开一条，每个附件「打开 / 另存」，跟 ⋯ 的批量条同一套做法。
   有附件的邮件打开时默认就是摊开状态（renderAttachBar），工具栏那枚「附件 N」只管折叠/再展开。 */
// 拖附件出去时跟着鼠标的那张小图（1px 透明 PNG，系统会用文件图标兜底）
const DRAG_ICON = 'iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg==';

/* 附件名前面那枚小图标：按扩展名从离线内置的文件类型图标库（iconfont cid=48707）里取，
   每种格式一张（pdf 红、word 蓝、excel 绿、压缩包 黄…），认不出来就退回通用文件图标。 */
const FI_ALIAS = {
  jpeg: 'jpg', jpe: 'jpg', jfif: 'jpg', heif: 'heic', tif: 'tiff',
  htm: 'html', mpeg: 'mpg', m4v: 'mp4', xhtml: 'html',
  docm: 'docx', dotx: 'docx', dot: 'doc',
  xlsm: 'xlsx', xlsb: 'xlsx', et: 'xls', ett: 'xls',
  dps: 'pptx', pptm: 'pptx', potx: 'pptx', pps: 'ppt', ppsx: 'pptx',
  ofd: 'pdf', ceb: 'pdf', pdax: 'pdf',
  tgz: 'gz', tbz2: 'bz2', tbz: 'bz2', txz: 'xz',
  eml: 'msg', mbox: 'msg', ics: 'txt', vcf: 'txt', dif: 'csv',
  ipynb: 'json', yaml: 'yml', vue: 'html',
  m2ts: 'mts', weba: 'webm',
};
function fileExtOf(name) {
  const m = /\.([A-Za-z0-9_+#-]{1,12})$/.exec(String(name ?? '').trim());
  return m ? m[1].toLowerCase() : '';
}
function fileIconHtml(name) {
  const FI = window.KM_FI || {};
  let ext = fileExtOf(name);
  if (FI_ALIAS[ext]) ext = FI_ALIAS[ext];
  const d = FI[ext] || window.KM_FI_GENERIC || '';
  // 这套图标是「一张白卡片 + 背后一抹彩色」，卡片本身在 1024 画布里偏右、彩块还溢到卡片左侧外。
  // 视框裁到卡片这一块（102..1024 × 0..1024），卡片正好铺满方块、溢出的彩块被切掉，看着才居中。
  return d ? `<svg class="ficon" viewBox="102 0 922 1024" aria-hidden="true">${d}</svg>` : '';
}
function renderAttachBar(list, m) {
  const old = document.getElementById('km-attachbar');
  if (old) old.remove();
  if (!list.length) {
    $('listSub').textContent = '这封邮件没抓到附件本体';
    return null;
  }
  const bar = document.createElement('div');
  bar.id = 'km-attachbar';
  bar.className = 'groupbar attbar';
  for (const a of list) {
    const box = document.createElement('span');
    box.className = 'att';
    box.innerHTML = `<span class="aname">${fileIconHtml(a.name)}<span class="atext">${esc(a.name)}</span></span><span class="asize">${fmtSize(a.size)}</span>`;
    // 附件名按住往桌面/文件夹里一拖，就等于把那封邮件的附件存到那儿（真文件拖出，不是下载）
    const nameEl = box.querySelector('.aname');
    if (nameEl) {
      nameEl.title = '按住拖到文件夹里就能存下来';
      nameEl.style.cursor = 'grab';
      nameEl.addEventListener('mousedown', async (e) => {
        if (e.button !== 0 || !invoke) return;
        e.preventDefault();
        try {
          const path = await api('attachment_path', { id: Number(a.id) });
          await invoke('plugin:drag|start_drag', {
            item: [path],
            image: DRAG_ICON,
            options: { mode: 'copy' },
            onEvent: new (window.__TAURI__.core.Channel)(),
          });
        } catch (err) {
          $('listSub').textContent = `拖动没成：${err}`;
        }
      });
    }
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
        $('listSub').textContent = `已上传 ${a.name} 到云附件`;
        // 普通版的口径：传完把链接写进这封邮件的备注，日后服务器附件过期也能找回
        if ((state.settings?.cloud_note ?? '1') === '1' && m?.id) {
          const base = String(state.settings?.webdav_url ?? '').replace(/\/+$/, '');
          const folder = String(state.settings?.webdav_folder ?? 'KikiMail').replace(/^\/+|\/+$/g, '');
          if (base) {
            const url = `${base}/${folder}/${encodeURIComponent(a.name)}`;
            try {
              const extra = await api('mail_extra', { id: Number(m.id) });
              const note = String(extra?.note ?? '');
              if (!note.includes(url)) {
                await api('set_note', { id: Number(m.id), note: `${note ? `${note}\n` : ''}${a.name}：${url}` });
                $('listSub').textContent = `已上传 ${a.name}，链接已写进邮件备注`;
              }
            } catch { /* 备注写不上不影响上传 */ }
          }
        }
      } catch (e) {
        $('listSub').textContent = `传云失败：${e}`;
      }
    });
    const down = document.createElement('button');
    down.textContent = '取回';
    down.title = '从云附件取回（服务器上的附件过期了也能拿）';
    down.addEventListener('click', async () => {
      try {
        const dest = await invoke('plugin:dialog|save', {
          options: { defaultPath: a.name, title: `从云附件取回 ${a.name}` },
        });
        if (!dest) return;
        const msg = await api('dav_download', { name: a.name, saveTo: dest });
        $('listSub').textContent = msg;
      } catch (e) {
        $('listSub').textContent = `取回失败：${e}`;
      }
    });
    box.append(open, save, up, down);
    // 压缩包补一个「解压」（跟附件中心同一个命令，解出来的东西留在选定目录）
    if (/\.(zip|tar|gz|tgz|7z|rar)$/i.test(String(a.name || ''))) {
      const un = document.createElement('button');
      un.textContent = '解压';
      un.title = '把这个压缩包解开（取消＝解到临时目录）';
      un.addEventListener('click', async () => {
        try {
          const dir = await invoke('plugin:dialog|open', {
            options: { directory: true, title: `把 ${a.name} 解压到哪个文件夹（取消＝临时目录）` },
          }).catch(() => null);
          const r = await api('extract_attachment', { id: Number(a.id), target: dir || null });
          $('listSub').textContent = `已解压 ${r.files} 个文件到 ${r.dir}`;
        } catch (e) {
          $('listSub').textContent = `解压失败：${e}`;
        }
      });
      box.appendChild(un);
    }
    bar.appendChild(box);
  }
  if (list.length > 1) {
    // 多个附件：先给「全部下载」（一次选个文件夹，全部存进去），再是「全部传云」
    const downAll = document.createElement('button');
    downAll.textContent = `全部下载（${list.length}）`;
    downAll.title = '把这封邮件的附件一次存到一个文件夹（取消＝存到「下载」）';
    downAll.addEventListener('click', async () => {
      let dir = null;
      try {
        dir = await invoke('plugin:dialog|open', {
          options: { directory: true, title: '附件存到哪个文件夹（取消＝存到「下载」）' },
        });
      } catch { dir = null; }
      try {
        const r = await api('save_attachments_to_dir', { messageId: Number(m?.id), dir: dir || null });
        $('listSub').textContent = r.fail
          ? `已下载 ${r.ok} 个到 ${r.dir}，${r.fail} 个没存成`
          : `已下载 ${r.ok} 个到 ${r.dir}`;
      } catch (e) {
        $('listSub').textContent = `全部下载失败：${e}`;
      }
    });
    bar.appendChild(downAll);

    const all = document.createElement('button');
    all.textContent = `全部传云（${list.length}）`;
    all.title = '把这封邮件的附件挨个传上去，链接一起写进备注';
    all.addEventListener('click', async () => {
      let ok = 0;
      const lines = [];
      const base = String(state.settings?.webdav_url ?? '').replace(/\/+$/, '');
      const folder = String(state.settings?.webdav_folder ?? 'KikiMail').replace(/^\/+|\/+$/g, '');
      for (const a of list) {
        try {
          const path = await api('attachment_path', { id: Number(a.id) });
          if (!path) continue;
          await api('dav_upload', { localPath: path, name: a.name });
          ok += 1;
          if (base) lines.push(`${a.name}：${base}/${folder}/${encodeURIComponent(a.name)}`);
        } catch { /* 单个失败跳过 */ }
      }
      if (lines.length && (state.settings?.cloud_note ?? '1') === '1' && m?.id) {
        try {
          const extra = await api('mail_extra', { id: Number(m.id) });
          const note = String(extra?.note ?? '');
          const add = lines.filter((l) => !note.includes(l));
          if (add.length) {
            await api('set_note', { id: Number(m.id), note: `${note ? `${note}\n` : ''}${add.join('\n')}` });
          }
        } catch { /* 备注写不上不影响上传 */ }
      }
      $('listSub').textContent = `已上传 ${ok} 个附件到云`;
    });
    bar.appendChild(all);
  }
  document.querySelector('.rhead').after(bar);
  void m;
  return bar;
}

/* 工具栏那枚「附件 N」：已经摊开就收起来，收起状态下再点就摊开 */
function showAttachBar(list, m) {
  const bar = document.getElementById('km-attachbar');
  if (bar) { bar.remove(); return; }
  renderAttachBar(list, m);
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
  if (!(await askConfirm(`删除这 ${n} 封邮件？本地会直接删掉，之后收取也不会再拉回来。`))) return;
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
const compose = { files: [], replyTo: null, pending: null };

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

/* 正文编辑区是富文本（普通版的写信窗口也能加粗 / 改字号 / 插链接），
   这里统一拼一份「正文 + 分隔线 + 签名」的 HTML。 */
function sigBlock(sign) {
  if (!sign) return '';
  return `<div class="sigsep" contenteditable="false" style="margin:14px 0 0;padding-top:8px;border-top:1px solid #ccc;color:#888">--</div><div class="sigpart">${signToHtml(sign)}</div>`;
}

function composeHtml(userBody, sign) {
  const head = /<\/?[a-z][\s\S]*>/i.test(String(userBody || ''))
    ? String(userBody || '')
    : textToHtml(String(userBody || ''));
  return head + sigBlock(sign);
}

/* 光标放到正文最前面（回复时别让用户从引用末尾往上敲） */
function caretToStart(el) {
  if (!el) return;
  el.focus();
  const r = document.createRange();
  r.selectNodeContents(el);
  r.collapse(true);
  const s = window.getSelection();
  s.removeAllRanges();
  s.addRange(r);
}

function openCompose(init = {}) {
  compose.files = [];
  $('cTitle').textContent = init.title || '写邮件';
  const sel = $('cFrom');
  sel.innerHTML = state.accounts
    .map((a) => `<option value="${a.id}">${esc(a.email)}</option>`)
    .join('');
  if (init.accountId) sel.value = String(init.accountId);
  // 换发件人时签名跟着换（普通版也是这个行为）：把旧的签名块摘掉换成新账户的
  if (!sel.dataset.boundSign) {
    sel.dataset.boundSign = '1';
    sel.addEventListener('change', () => {
      const ed = $('cBody');
      ed.querySelectorAll('.sigsep, .sigpart').forEach((x) => x.remove());
      const next = String(state.accounts.find((a) => Number(a.id) === Number(sel.value))?.signature ?? '').trim();
      state.composeSign = next;
      if (next) ed.insertAdjacentHTML('beforeend', sigBlock(next));
    });
  }
  $('cTo').value = init.to || '';
  $('cCc').value = init.cc || '';
  $('cSubject').value = init.subject || '';
  // 账户资料里配了签名就自动加到正文末尾（跟普通版一样），格式原样带过去
  const sign = String(state.accounts.find((a) => Number(a.id) === Number(sel.value))?.signature ?? '').trim();
  state.composeSign = sign;
  $('cBody').innerHTML = composeHtml(init.body || '', sign);
  bindComposeTools();
  $('cStatus').textContent = '';
  $('cFiles').textContent = '';
  compose.replyTo = init.replyTo || null;
  $('compose').hidden = false;
  setTimeout(() => (init.to ? $('cSubject') : $('cTo')).focus(), 30);
}

function closeCompose() {
  // 关窗口时如果还在「撤销发送」倒计时里，就当撤销：没发出去的东西不该悄悄发掉
  if (compose.pending) cancelUndoSend(true);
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
  if (compose.pending) return;          // 正在倒计时，别重复点
  const accountId = Number($('cFrom').value);
  const to = splitAddrs($('cTo').value);
  const cc = splitAddrs($('cCc').value);
  const subject = $('cSubject').value.trim();
  const ed = $('cBody');
  const html_ = String(ed.innerHTML || '').trim();
  const plain = String(ed.innerText || '').trim();

  if (!accountId) { $('cStatus').textContent = '先选一个发件邮箱'; return; }
  if (!to.length) { $('cStatus').textContent = '收件人地址不对'; return; }
  if (!subject) { $('cStatus').textContent = '主题不能空'; return; }
  if (!plain) { $('cStatus').textContent = '正文是空的'; return; }

  // 编辑区本来就是 HTML：签名块、加粗、字号、链接都已经在里面了，原样发出去
  const bodyHtml = /<\/?[a-z][\s\S]*>/i.test(html_) ? html_ : textToHtml(html_);
  const bodyText = plain;
  const payload = {
    account_id: accountId, to, cc, subject, body_text: bodyText,
    body_html: bodyHtml, attachments: compose.files.slice(),
  };

  // 撤销发送：跟普通版一样给几秒后悔时间（设置项 undo_seconds，0＝直接发）
  const secs = Math.max(0, Math.min(30, Number(state.settings?.undo_seconds ?? 5) || 0));
  if (secs > 0) {
    compose.pending = { payload, left: secs, timer: null };
    $('cSend').classList.add('danger');
    tickUndoSend();
    return;
  }
  await doSendCompose(payload);
}

/* 倒计时：按钮上直接写着还剩几秒，点一下就是撤销 */
function tickUndoSend() {
  const p = compose.pending;
  if (!p) return;
  const btn = $('cSend');
  if (p.left <= 0) {
    btn.textContent = '发送中…';
    doSendCompose(p.payload);
    return;
  }
  btn.textContent = `撤销发送（${p.left}）`;
  $('cStatus').textContent = `${p.left} 秒后发送，这期间可以点「撤销发送」`;
  p.left -= 1;
  p.timer = setTimeout(tickUndoSend, 1000);
}

function cancelUndoSend(silent = false) {
  const p = compose.pending;
  if (!p) return;
  clearTimeout(p.timer);
  compose.pending = null;
  const btn = $('cSend');
  btn.textContent = '发送';
  btn.classList.remove('danger');
  if (!silent) $('cStatus').textContent = '已撤销发送，内容还在，改完可以再点「发送」';
}

async function doSendCompose(payload) {
  if (compose.pending) clearTimeout(compose.pending.timer);
  compose.pending = null;
  const btn = $('cSend');
  btn.textContent = '发送';
  btn.classList.remove('danger');
  btn.disabled = true;
  $('cStatus').textContent = '正在发送…';
  try {
    await api('send_mail', { args: payload });
    $('cStatus').textContent = '已发送';
    // 发送成功提示：列表副标题也留一句，别关掉窗口就什么都没了
    toast('已发送');
    if (state.settings?.send_sound !== '0') notifyDesktop('已发送', payload.subject || '（无主题）');
    closeCompose();
  } catch (e) {
    // 服务器原话直接摆出来（554/535 这类错误码对着提示才好排查）
    $('cStatus').textContent = `发送失败：${e}`;
  } finally {
    btn.disabled = false;
  }
}

/* 读信页的 回复 / 转发 / 星标 */
function replyMail(m) {
  // 「回复时自动引原文」是设置项；关掉就只给一个空正文，直接写就行
  const quote = state.settings?.reply_quote !== '0'
    ? `\n\n—— 原邮件 ——\n发件人：${m.from_name || ''} <${m.from_addr || ''}>\n时间：${fmtDate(m.date_ts)}\n\n${m.body_text || ''}`
    : '';
  openCompose({
    title: '回复',
    accountId: m.account_id,
    to: m.from_addr || '',
    subject: `Re: ${normSubject(m.subject)}`,
    body: quote,
    replyTo: m.id,
  });
  // 光标放到最前面，别让用户从引用末尾往上敲
  setTimeout(() => {
    caretToStart($('cBody'));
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
    caretToStart($('cBody'));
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

/// 各服务商的服务器参数（与后端 km-core 的 NewAccount::with_defaults 对齐；126 / yeah 用自家域名）
const DOMAIN_INFO = {
  'gmail.com': { imap: 'imap.gmail.com', iPort: 993, smtp: 'smtp.gmail.com', sPort: 465 },
  'googlemail.com': { imap: 'imap.gmail.com', iPort: 993, smtp: 'smtp.gmail.com', sPort: 465 },
  'qq.com': { imap: 'imap.qq.com', iPort: 993, smtp: 'smtp.qq.com', sPort: 465 },
  'foxmail.com': { imap: 'imap.qq.com', iPort: 993, smtp: 'smtp.qq.com', sPort: 465 },
  '163.com': { imap: 'imap.163.com', iPort: 993, smtp: 'smtp.163.com', sPort: 465 },
  '126.com': { imap: 'imap.126.com', iPort: 993, smtp: 'smtp.126.com', sPort: 465 },
  'yeah.net': { imap: 'imap.yeah.net', iPort: 993, smtp: 'smtp.yeah.net', sPort: 465 },
  'live.com': { imap: 'outlook.office365.com', iPort: 993, smtp: 'smtp.office365.com', sPort: 587 },
  'hotmail.com': { imap: 'outlook.office365.com', iPort: 993, smtp: 'smtp.office365.com', sPort: 587 },
  'outlook.com': { imap: 'outlook.office365.com', iPort: 993, smtp: 'smtp.office365.com', sPort: 587 },
  'msn.com': { imap: 'outlook.office365.com', iPort: 993, smtp: 'smtp.office365.com', sPort: 587 },
  'outlook.cn': { imap: 'outlook.office365.com', iPort: 993, smtp: 'smtp.office365.com', sPort: 587 },
  'yahoo.com': { imap: 'imap.mail.yahoo.com', iPort: 993, smtp: 'smtp.mail.yahoo.com', sPort: 465 },
  'icloud.com': { imap: 'imap.mail.me.com', iPort: 993, smtp: 'smtp.mail.me.com', sPort: 587 },
  'me.com': { imap: 'imap.mail.me.com', iPort: 993, smtp: 'smtp.mail.me.com', sPort: 587 },
};

const MS_DOMAINS = ['live.com', 'hotmail.com', 'outlook.com', 'msn.com', 'outlook.cn'];

function emailDomain(v) {
  const s = String(v || '').trim().toLowerCase();
  const at = s.lastIndexOf('@');
  return at >= 0 ? s.slice(at + 1).trim() : '';
}

function isMsMailbox(v) { return MS_DOMAINS.includes(emailDomain(v)); }
function isGmailBox(v) { const d = emailDomain(v); return d === 'gmail.com' || d === 'googlemail.com'; }

/// 邮箱一变就同步三件事：服务器地址与端口、微软登录按钮、Gmail 专用提示。
/// 手改过的字段打上 data-touched，之后不再被自动覆盖；把它清空又回到跟随状态。
function syncDomainHints() {
  const dom = emailDomain($('aEmail')?.value);
  const info = DOMAIN_INFO[dom] || null;
  // 这里拿到的已经是域名，别再套一层 emailDomain（那会把它当成完整地址吃掉）
  const ms = MS_DOMAINS.includes(dom);
  const gm = dom === 'gmail.com' || dom === 'googlemail.com';

  const fill = (id, val) => {
    const el = $(id);
    if (!el || el.dataset.touched === '1') return;
    el.value = val == null ? '' : String(val);
  };
  fill('aImapHost', info ? info.imap : '');
  fill('aImapPort', info ? info.iPort : '');
  fill('aSmtpHost', info ? info.smtp : '');
  fill('aSmtpPort', info ? info.sPort : '');
  const enc = $('aEnc');
  if (enc && info && enc.dataset.touched !== '1') enc.value = String(info.sPort === 587 ? 587 : 465);

  const oauthRow = $('aOauthRow');
  if (oauthRow) oauthRow.hidden = !ms;
  const gmailRow = $('aGmailRow');
  if (gmailRow) gmailRow.hidden = !gm;

  // 「授权登录」这个 tab 只对微软系和 Gmail 有意义：别的邮箱连这个 tab 都不露，
  // 正停在该 tab 上时自动退回「账号」，不然只剩一片空白
  const authTab = $('aAuthTab');
  if (authTab) {
    authTab.hidden = !(ms || gm);
    if (authTab.hidden && authTab.classList.contains('on')) switchTab($('aTabs'), 'account');
  }

  const sec = $('aSecret');
  if (sec) {
    sec.placeholder = gm
      ? 'Gmail 应用专用密码（16 位，粘贴时可带空格）'
      : ms
        ? '可以留空：点上面的「用微软账号登录」'
        : dom
          ? 'QQ / 163 填授权码，其它邮箱填登录密码'
          : 'QQ/163 用授权码，Gmail 用应用专用密码';
  }
}

/// 邮箱设置（编辑账户）里照着域名来：微软系给「用微软账号登录」，Gmail 给「获取密码」，
/// 其它邮箱这两样和「授权登录」tab 都不露。
function syncEditHints() {
  const email = String($('eEmailView')?.value ?? '').trim();
  const ms = isMsMailbox(email);
  const gm = isGmailBox(email);

  const row = $('ePwdRow');
  if (row) row.hidden = !(ms || gm);
  const how = $('eHowPwd');
  if (how) how.hidden = !gm;
  const oauthBtn = $('eOauthBtn');
  if (oauthBtn) oauthBtn.hidden = !ms;
  const hint = $('ePwdHint');
  if (hint) {
    hint.textContent = gm
      ? 'Gmail 要填 16 位应用专用密码，不是登录密码；点左边按钮看获取步骤，粘贴时带空格也行。'
      : ms
        ? '可以直接用「用微软账号登录」免密码；也可以填应用专用密码。'
        : '';
  }
  const authTab = $('eAuthTab');
  if (authTab) {
    authTab.hidden = !(ms || gm);
    if (authTab.hidden && authTab.classList.contains('on')) switchTab($('eTabs'), 'account');
  }
}

function openAcct() {
  ['aEmail', 'aSecret', 'aName', 'aImapHost', 'aImapPort', 'aSmtpHost', 'aSmtpPort', 'aMiscNote', 'aProxy'].forEach((id) => {
    const el = $(id);
    if (el) el.value = '';
  });
  // 手改标记每次重开都清掉，不然上一次改过的服务器地址会挡住自动填充
  ['aImapHost', 'aImapPort', 'aSmtpHost', 'aSmtpPort', 'aEnc'].forEach((id) => {
    const el = $(id);
    if (el) delete el.dataset.touched;
  });
  $('aEnc').value = '465';
  $('aRange').value = '30';
  $('aSign').value = '';
  $('aColors').querySelectorAll('.sw').forEach((s, i) => s.classList.toggle('on', i === 0));
  switchTab($('aTabs'), 'account');
  // OAuth 授权状态每次重开都清干净，免得带着上一位的 refresh_token 存错账号
  state.oauthRefresh = null;
  $('aSecret').disabled = false;
  $('aSecret').placeholder = 'QQ/163 用授权码，Gmail 用应用专用密码';
  $('aOauthBox').hidden = true;
  $('aOauth').disabled = false;
  $('aOauth').textContent = '用微软账号登录';
  $('aSave').disabled = false;
  $('aStatus').textContent = '密码只存本机数据库，不上传任何服务器。';
  $('aStatus').dataset.acc = '';
  syncDomainHints();
  $('acctDlg').hidden = false;
  setTimeout(() => $('aEmail').focus(), 30);
}

/// 对话框里的 tab 条：点哪个就只留对应的页
function switchTab(bar, key) {
  if (!bar) return;
  const root = bar.closest('.cwin');
  const tabs = Array.from(bar.querySelectorAll('.tab'));
  // 被藏起来的 tab（比如非微软/非 Gmail 时的「授权登录」）不能停在那儿，落到第一个可见的
  const want = tabs.find((b) => b.dataset.t === key);
  const use = want && !want.hidden ? key : (tabs.find((b) => !b.hidden)?.dataset.t || key);
  tabs.forEach((b) => b.classList.toggle('on', b.dataset.t === use));
  root?.querySelectorAll('.tabpage').forEach((p) => p.classList.toggle('on', p.dataset.p === use));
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
      syncDomainHints();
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
    $('aStatus').textContent = isMsMailbox(email)
      ? '密码不能空；或者点上面的「用微软账号登录」'
      : '密码 / 授权码不能空';
    return;
  }

  const toPort = (v) => (v.trim() ? Number(v.trim()) : null);
  // 自动带出来的地址不回传：让后端按域名认服务商（只要传了非空 host，后端就会记成 custom）
  const touchedHost = (id) => {
    const el = $(id);
    if (!el || el.dataset.touched !== '1') return null;
    return el.value.trim() || null;
  };
  const encPort = Number($('aEnc')?.value ?? 465) || 465;
  const color = $('aColors')?.querySelector('.sw.on')?.dataset.c ?? null;
  $('aSave').disabled = true;
  $('aStatus').textContent = '正在保存…';
  try {
    const id = await api('add_account', {
      email,
      secret: oauthRefresh ? '' : secret,
      displayName: $('aName').value.trim() || null,
      imapHost: touchedHost('aImapHost'),
      imapPort: toPort($('aImapPort').value),
      smtpHost: touchedHost('aSmtpHost'),
      smtpPort: toPort($('aSmtpPort').value) ?? encPort,
      oauthRefresh,
      proxy: $('aProxy')?.value.trim() ?? '',
    });
    const sign = $('aSign')?.value.trim() ?? '';
    if (id != null && (color || sign)) {
      await api('account_update', {
        id: Number(id),
        color: color ?? '#2f6fed',
        signature: sign,
      }).catch(() => {});
    }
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
  const raw = String($('cBody').innerHTML || '').trim();
  const plain = String($('cBody').innerText || '').trim();
  $('cStatus').textContent = '正在存草稿…';
  try {
    await api('save_draft', {
      accountId,
      to: splitAddrs($('cTo').value),
      cc: splitAddrs($('cCc').value),
      subject: $('cSubject').value.trim(),
      bodyText: plain,
      bodyHtml: /<\/?[a-z][\s\S]*>/i.test(raw) ? raw : textToHtml(plain),
    });
    $('cStatus').textContent = '草稿已存到草稿箱';
    await loadTree();
  } catch (e) {
    $('cStatus').textContent = `存草稿失败：${e}`;
  }
}

/* ------------------------------------------------------------------ 主题 */
const VARIANTS = [
  ['classic', '经典蓝'], ['violet', '紫罗兰'], ['teal', '松石绿'], ['amber', '琥珀橙'], ['rose', '玫瑰红'],
];

function applyTheme() {
  document.body.classList.toggle('dark', state.dark);
  document.body.classList.toggle('light', !state.dark);
  const v = String(state.settings?.theme_variant ?? 'classic');
  document.body.dataset.variant = ['classic', 'violet', 'teal', 'amber', 'rose'].includes(v) ? v : 'classic';
}

/* 外观风格：明亮 / 暗黑 / 跟随系统（写进 settings.theme，跟普通版同一口径） */
async function setThemeMode(mode) {
  state.settings = { ...(state.settings ?? {}), theme: mode };
  applyThemeFromSettings();
  try { await api('set_settings', { values: { theme: mode } }); } catch (e) { toast(`主题没存上：${e}`); }
  if (state.current?.id) openMail(state.current.id).catch(() => {});
  toast(`外观已切到${({ light: '明亮', dark: '暗黑', system: '跟随系统' })[mode] ?? mode}`);
}

/* 视图菜单里直接换配色（普通版是「视图 → 外观风格 → 配色方案」） */
async function setVariant(v) {
  state.settings = { ...(state.settings ?? {}), theme_variant: v };
  applyTheme();
  try { await api('set_settings', { values: { theme_variant: v } }); } catch (e) { toast(`配色没存上：${e}`); }
  const label = VARIANTS.find((x) => x[0] === v)?.[1] ?? v;
  toast(`配色已切到${label}`);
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
  state.rulesSel = null;
  $('rStatus').textContent = '';
  $('rulesDlg').hidden = false;
  loadRules();
}

function closeRules() {
  $('rulesDlg').hidden = true;
}

/* 规则列表：一行一条，序号 + 名称 + 来源包 + 条件→动作摘要；点一下选中，双击进编辑 */
/* ------------------------------------------------------------ 导出 .eml / 打印 */
async function exportEml(row) {
  try {
    const name = await api('eml_name', { id: row.id });
    const dest = await invoke('plugin:dialog|save', {
      options: { defaultPath: name, title: '导出邮件', filters: [{ name: '邮件文件', extensions: ['eml'] }] },
    });
    if (!dest) return;
    const msg = await api('export_eml', { id: row.id, dest });
    toast(msg);
  } catch (e) {
    toast(`导出失败：${e}`);
  }
}

async function printCurrent(row) {
  try {
    toast('正在准备打印页…');
    const msg = await api('print_mail', { id: row.id });
    toast(msg);
  } catch (e) {
    toast(`打印失败：${e}`);
  }
}

/* ------------------------------------------------------------------ 通讯录 */
async function openContacts() {
  $('ctSearch').value = '';
  $('ctStatus').textContent = '双击一行就给这个人写邮件。';
  $('ctDlg').hidden = false;
  await loadContacts();
}

function closeContacts() {
  $('ctDlg').hidden = true;
}

async function loadContacts() {
  const box = $('ctList');
  const like = $('ctSearch').value.trim();
  let list = [];
  try {
    list = (await api('contacts_list', { like })) || [];
  } catch (e) {
    box.innerHTML = `<div class="sub">读通讯录失败：${esc(String(e))}</div>`;
    return;
  }
  if (!list.length) {
    box.innerHTML = '<div class="empty">还没有联系人。右键邮件 →「加入通讯录」就能存一条。</div>';
    return;
  }
  box.innerHTML = '';
  for (const c of list) {
    const row = document.createElement('div');
    row.className = 'rrow';
    row.innerHTML = `<b class="rname">${esc(c.name || c.email)}</b>`
      + `<span class="rtext">${esc(c.name ? c.email : '')}</span><span class="grow"></span>`;
    row.addEventListener('dblclick', () => {
      closeContacts();
      openCompose({ to: c.email });
    });
    const del = document.createElement('button');
    del.className = 'rbtn off';
    del.textContent = '删除';
    del.addEventListener('click', async () => {
      if (!(await askConfirm(`从通讯录里删掉 ${c.email}？`))) return;
      await api('contact_delete', { email: c.email });
      await loadContacts();
    });
    row.append(del);
    box.append(row);
  }
}

async function addContactFrom(row) {
  try {
    const addr = row?.from_addr || state.current?.from_addr || '';
    if (!addr) return toast('这封邮件没有发件人地址');
    const fresh = await api('contact_add', { email: addr, name: row?.from_name || '' });
    toast(fresh ? `已把 ${addr} 加入通讯录` : `${addr} 已经在通讯录里了`);
  } catch (e) {
    toast(`加入失败：${e}`);
  }
}

/* 「查看与他的往来邮件」：直接走搜索语法，来件 + 去件一起看 */
function peerMails(row) {
  const addr = row?.from_addr || state.current?.from_addr || '';
  if (!addr) return toast('这封邮件没有发件人地址');
  // 来件按 from、去件按 to 各查一遍，合成「往来」；这里先用发件人过滤
  $('search').value = `from:${addr}`;
  state.q = `from:${addr}`;
  loadRows().then(() => toast(`已按 ${addr} 过滤（清空搜索框就看全部）`));
}

/* -------------------------------------------------------------- 备份与恢复 */

/* 真退出：关窗口只是回托盘，这个才结束进程 */
async function quitApp() {
  try {
    await api('app_exit');
  } catch {
    const w = window.__TAURI__?.window?.getCurrentWindow?.();
    if (w?.close) w.close(); else window.close();
  }
}

async function openBackup() {
  $('bkStatus').textContent = '备份只装库和附件，不含账号密码。';
  $('bkStatus').style.color = '';
  $('bkDlg').hidden = false;
  loadBackupSettings();
  // 手动备份也要能落到云附件：这里把真实的 WebDAV 目录写出来，
  // 用户一眼就知道「传一份到云」会存到哪，不是只能选本地路径。
  const base = String(state.settings?.webdav_url ?? '').replace(/\/+$/, '');
  const folder = String(state.settings?.webdav_folder ?? 'KikiMail').replace(/^\/+|\/+$/g, '') || 'KikiMail';
  const el = $('bkCloudPath');
  if (el) {
    if (base) {
      el.textContent = `云附件位置：${base}/${folder}/`;
      el.style.color = '';
      $('bkCloud').disabled = false;
      $('bkCloud').title = '';
    } else {
      el.textContent = '还没配 WebDAV：设置 → 云与同步 里填地址后就能传到云';
      el.style.color = '#c98a00';
      $('bkCloud').disabled = true;
      $('bkCloud').title = '先配 WebDAV 账号';
    }
  }
}

/// 手动把一份备份传到云附件目录（跟自动备份走同一条路，只是不看间隔）
async function backupToCloud() {
  const st = $('bkStatus');
  st.style.color = '';
  st.textContent = '正在打包并上传，稍等…';
  $('bkCloud').disabled = true;
  try {
    const msg = await api('backup_auto_now');
    st.textContent = msg || '已传到云附件';
    state.settings = (await api('get_settings')) ?? state.settings;
    loadBackupSettings();
  } catch (e) {
    st.textContent = `传云失败：${e}`;
    st.style.color = '#d64545';
  } finally {
    const base = String(state.settings?.webdav_url ?? '');
    $('bkCloud').disabled = !base;
  }
}

function closeBackup() {
  $('bkDlg').hidden = true;
}

function loadBackupSettings() {
  const s = state.settings ?? {};
  $('bkAutoOn').checked = s.backup_auto === '1';
  $('bkAutoEvery').value = s.backup_every_hours ?? '24';
  $('bkAutoKeep').value = s.backup_keep ?? '5';
  const last = Number(s.backup_last ?? 0);
  const err = s.backup_last_error ?? '';
  if (err) {
    $('bkLastInfo').textContent = `上次没成功：${err}`;
    $('bkLastInfo').style.color = '#d64545';
  } else if (last) {
    $('bkLastInfo').textContent = `上次：${new Date(last * 1000).toLocaleString()}　${s.backup_last_name ?? ''}`;
    $('bkLastInfo').style.color = '';
  } else {
    $('bkLastInfo').textContent = '还没传过';
    $('bkLastInfo').style.color = '';
  }
}

async function backupNow() {
  try {
    const name = `KikiMail-${new Date().toISOString().slice(0, 19).replace(/[:T]/g, '-')}.zip`;
    // 默认就存进程序目录的 data\backups，别散落到“上次打开过的文件夹”
    let defPath = name;
    try {
      const dir = await api('data_dir');
      if (dir) defPath = `${dir}\\backups\\${name}`;
    } catch (_) {}
    const dest = await invoke('plugin:dialog|save', {
      options: { defaultPath: defPath, title: '备份到', filters: [{ name: '备份包', extensions: ['zip'] }] },
    });
    if (!dest) return;
    $('bkStatus').textContent = '正在打包…';
    const msg = await api('backup_export', { dest });
    $('bkStatus').textContent = msg;
  } catch (e) {
    $('bkStatus').textContent = `备份失败：${e}`;
    $('bkStatus').style.color = '#d64545';
  }
}

async function restoreNow() {
  try {
    const r = await invoke('plugin:dialog|open', {
      options: { multiple: false, title: '选一个备份包', filters: [{ name: '备份包', extensions: ['zip'] }] },
    });
    const src = Array.isArray(r) ? r[0] : r;
    if (!src) return;
    let info = null;
    try {
      info = await api('backup_peek', { src });
    } catch (e) {
      return ($('bkStatus').textContent = `这个包不对：${e}`);
    }
    const when = new Date((info.created || 0) * 1000).toLocaleString();
    if (!(await askConfirm(`备份打于 ${when}，共 ${info.messages} 封邮件、${info.attachments} 个附件。\n恢复会覆盖当前数据库（旧库会改名留底），继续？`))) return;
    $('bkStatus').textContent = '正在恢复…';
    const msg = await api('backup_restore', { src });
    $('bkStatus').textContent = msg;
  } catch (e) {
    $('bkStatus').textContent = `恢复失败：${e}`;
    $('bkStatus').style.color = '#d64545';
  }
}

async function saveBackupSettings() {
  const every = Math.max(1, Math.min(168, Number($('bkAutoEvery').value.replace(/[^\d]/g, '')) || 24));
  const keep = Math.max(1, Math.min(30, Number($('bkAutoKeep').value.replace(/[^\d]/g, '')) || 5));
  const values = {
    backup_auto: $('bkAutoOn').checked ? '1' : '0',
    backup_every_hours: String(every),
    backup_keep: String(keep),
  };
  try {
    await api('set_settings', { values });
    state.settings = { ...(state.settings ?? {}), ...values };
    $('bkStatus').textContent = $('bkAutoOn').checked
      ? `已开启：每 ${every} 小时往云附件目录传一份，云端只留最近 ${keep} 份`
      : '已关闭自动备份';
  } catch (e) {
    $('bkStatus').textContent = `保存失败：${e}`;
  }
}

/* 立刻把本地删除推到服务器（不用等下次收信） */
async function pushDeletesNow() {
  toast('正在把本地删除推到服务器…');
  try {
    const msg = await api('push_deletes', {});
    toast(msg);
    await loadTree();
    await loadRows();
  } catch (e) {
    toast(`同步失败：${e}`);
  }
}

/* ------------------------------------------------------------------ 启动锁 */
function openLock() {
  $('lockDlg').hidden = false;
  $('lockPin').value = '';
  $('lockHint').textContent = '输入 PIN 继续';
  $('lockHint').style.color = '';
  setTimeout(() => $('lockPin').focus(), 60);
}

async function submitLock() {
  const pin = $('lockPin').value;
  if (!pin) return;
  try {
    const ok = await api('pin_check', { pin });
    if (!ok) {
      $('lockHint').textContent = 'PIN 不对，再试一次';
      $('lockHint').style.color = '#d64545';
      $('lockPin').value = '';
      return;
    }
    $('lockDlg').hidden = true;
  } catch (e) {
    $('lockHint').textContent = `校验失败：${e}`;
  }
}

async function setPin(on) {
  try {
    if (!on) {
      const old = $('sPinOld').value.trim();
      if (!old) return toast('取消 PIN 要先填现在的 PIN');
      await api('pin_clear', { pin: old });
      $('sPinOld').value = '';
      $('sPinNew').value = '';
      await api('set_settings', { values: { pin_enabled: '0' } });
      $('sPinState').textContent = '未开启';
      $('sPinEdit').hidden = true;
      toast('启动锁已取消');
      return;
    }
    const p = $('sPinNew').value.trim();
    if (p.length < 4) return toast('PIN 至少 4 位');
    await api('pin_set', { pin: p });
    await api('set_settings', { values: { pin_enabled: '1' } });
    $('sPinOld').value = '';
    $('sPinNew').value = '';
    $('sPinEdit').hidden = true;
    $('sPinState').textContent = '已开启';
    toast('启动锁已设置，下次启动要输 PIN');
  } catch (e) {
    toast(`没设上：${e}`);
  }
}

/* ----------------------------------------------------------- 规则包 */
async function openPacks() {
  $('pkStatus').textContent = '规则包里的规则改动会在下次更新时被覆盖，要自定就整包停用后自己建。';
  $('pkStatus').style.color = '';
  $('packDlg').hidden = false;
  let st = {};
  try { st = (await api('get_settings')) ?? {}; } catch (e) { st = state.settings ?? {}; }
  state.settings = { ...(state.settings ?? {}), ...st };
  $('pkAuto').checked = (st.rulepacks_auto ?? '1') !== '0';
  await loadPacks();
}

function closePacks() {
  $('packDlg').hidden = true;
}

/* 秒级时间戳 → 「2026-12-29 10:12」，跟普通版 time.strftime('%Y-%m-%d %H:%M') 一个口径 */
function fmtClock(sec) {
  const n = Number(sec) || 0;
  if (!n) return '—';
  const d = new Date(n * 1000);
  const p = (x) => String(x).padStart(2, '0');
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
}

async function loadPacks() {
  const box = $('pkList');
  const last = Number(state.settings?.rulepack_last || 0);
  $('pkLast').textContent = last
    ? `上次检查：${fmtClock(last)}`
    : '上次检查：还没检查过';
  let list = [];
  try {
    list = (await api('rulepack_state')) ?? [];
  } catch (e) {
    box.innerHTML = `<div class="sub">读规则包失败：${esc(String(e))}</div>`;
    return;
  }
  if (!list.length) {
    box.innerHTML = '<div class="sub">还没有装任何规则包。点「检查更新」从仓库下载。</div>';
    state.packSel = '';
    return;
  }
  if (!list.some((p) => p.id === state.packSel)) state.packSel = list[0].id;
  box.innerHTML = list.map((p) => {
    const on = p.count > 0 && p.enabled > 0;
    const name = `${p.name || p.id}（${p.id}）`;
    return `<div class="pkrow${p.id === state.packSel ? ' on' : ''}" data-id="${esc(p.id)}" data-on="${on ? 1 : 0}">
      <span class="pn" title="${esc(p.desc || '')}">${esc(name)}</span>
      <span class="pv">${esc(p.version || '—')}</span>
      <span class="pc">${p.count}</span>
      <span class="ps${on ? '' : ' off'}">${on ? '已启用' : '已停用'}</span>
    </div>`;
  }).join('');
}

async function syncPacks() {
  $('pkStatus').textContent = '正在从仓库拉规则包…';
  $('pkStatus').style.color = '';
  $('pkSync').disabled = true;
  try {
    const r = (await api('rulepack_sync')) ?? {};
    if (!r.ok) {
      $('pkStatus').textContent = `没拉到：${r.error || '网络不可用'}（已装的规则照常生效）`;
      $('pkStatus').style.color = '#d64545';
    } else {
      const bad = (r.packs ?? []).filter((p) => p.error);
      $('pkStatus').textContent = `已更新 ${(r.packs ?? []).length - bad.length} 个包，共 ${r.total_rules ?? 0} 条规则`
        + (r.source ? `（源：${r.source}）` : '')
        + (bad.length ? `；${bad.length} 个失败` : '');
    }
    try {
      const st = (await api('get_settings')) ?? {};
      state.settings = { ...(state.settings ?? {}), ...st };
    } catch (e) { /* 读不到设置就按旧的显示 */ }
    await loadPacks();
  } catch (e) {
    $('pkStatus').textContent = `没拉到：${e}`;
    $('pkStatus').style.color = '#d64545';
  } finally {
    $('pkSync').disabled = false;
  }
}

/* 停用选中包：把这一包带来的规则全关掉，不动别的包 */
async function disableSelectedPack() {
  const id = state.packSel;
  if (!id) { $('pkStatus').textContent = '先在表里选一个规则包。'; return; }
  const row = $('pkList').querySelector(`.pkrow[data-id="${id}"]`);
  if (row && row.dataset.on === '0') { $('pkStatus').textContent = '这个包已经是停用状态。'; return; }
  try {
    const n = await api('rulepack_toggle', { id, enabled: false });
    $('pkStatus').textContent = `已停用 ${n} 条规则（${id}）`;
    await loadPacks();
  } catch (e) {
    $('pkStatus').textContent = `改动失败：${e}`;
  }
}

async function setPacksAuto(on) {
  try {
    await api('set_settings', { values: { rulepacks_auto: on ? '1' : '0' } });
    state.settings = { ...(state.settings ?? {}), rulepacks_auto: on ? '1' : '0' };
    toast(on ? '规则包会自动更新' : '不再自动更新规则包');
  } catch (e) {
    toast(`没设上：${e}`);
  }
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
  state.rules = list;
  if (!list.length) {
    box.innerHTML = '<div class="empty">还没有规则。点下面「新建规则」加一条，或者从「规则包…」里装现成的。</div>';
    return;
  }
  box.innerHTML = '';
  list.forEach((r, i) => {
    const row = document.createElement('div');
    const sel = Number(state.rulesSel) === Number(r.id);
    row.className = `rtrow${sel ? ' on' : ''}`;
    const src = String(r.source || '');
    const pack = src.startsWith('pack:') ? src.slice(5) : '';
    const text = String(r.text || '').replace(/[（(]已启用[）)]/g, '');
    row.innerHTML = `<div class="rtname"><b>${i + 1}. ${esc(r.name)}</b>`
      + `${pack ? `<span class="pkg">[${esc(pack)}]</span>` : ''}`
      + `${r.enabled ? '' : '<span class="off">已停用</span>'}</div>`
      + `<div class="rtext">当 ${esc(text)}</div>`;
    row.addEventListener('click', () => {
      state.rulesSel = Number(r.id);
      loadRules();
    });
    row.addEventListener('dblclick', () => openRuleEditor({ id: r.id, name: r.name, conditions: r.conditions, actions: r.actions }));
    box.appendChild(row);
  });
}

function selRule() {
  return (state.rules ?? []).find((r) => Number(r.id) === Number(state.rulesSel)) ?? null;
}

/* 新建 / 编辑规则：同一个弹窗，state.ruleEditId 有值就是编辑 */
function openRuleEditor(init = {}) {
  state.ruleEditId = init.id ? Number(init.id) : null;
  $('ruTitle').textContent = '过滤规则';
  state.ruleCond = [];
  state.ruleActs = [];
  try {
    const c = JSON.parse(init.conditions || '[]');
    if (Array.isArray(c)) state.ruleCond = c.map((x) => ({ field: x.field || 'from', op: x.op || 'contains', value: x.value ?? '' }));
  } catch { state.ruleCond = []; }
  try {
    const a = JSON.parse(init.actions || '[]');
    if (Array.isArray(a)) state.ruleActs = a.map((x) => ({ type: x.type || x.kind || 'label', value: x.value ?? '' }));
  } catch { state.ruleActs = []; }
  if (!state.ruleCond.length) state.ruleCond = [{ field: 'from', op: 'contains', value: '' }];
  if (!state.ruleActs.length) state.ruleActs = [{ type: 'label', value: '' }];
  $('ruName').value = init.name || '';
  $('ruEnabled').checked = init.enabled === undefined ? true : !!Number(init.enabled) || init.enabled === true;
  $('ruPriority').value = String(init.priority || 100);
  $('ruMatch').value = init.match_all === 0 || init.match_all === false ? '0' : '1';
  fillAcctSelect();
  $('ruAcct').value = init.account_id ? String(init.account_id) : '';
  $('ruStatus').textContent = '';
  renderRuleRows();
  $('ruleDlg').hidden = false;
  setTimeout(() => $('ruName').focus(), 40);
}

function fillAcctSelect() {
  const sel = $('ruAcct');
  const accts = state.accounts ?? [];
  sel.innerHTML = '<option value="">全部账户</option>'
    + accts.map((a) => `<option value="${a.id}">${esc(a.email)}</option>`).join('');
}

function condRowHtml(c, i) {
  const attach = c.field === 'has_attachment';
  const fields = RULE_FIELDS.map(([k, v]) => `<option value="${k}"${k === c.field ? ' selected' : ''}>${v}</option>`).join('');
  const ops = RULE_OPS.map(([k, v]) => `<option value="${k}"${k === c.op ? ' selected' : ''}>${v}</option>`).join('');
  const val = attach
    ? `<select data-k="value" data-i="${i}"><option value="1"${String(c.value) !== '0' ? ' selected' : ''}>有附件</option><option value="0"${String(c.value) === '0' ? ' selected' : ''}>无附件</option></select>`
    : `<input data-k="value" data-i="${i}" value="${esc(c.value ?? '')}" placeholder="${c.field === 'size' ? 'KB，例如 500' : '要匹配的内容'}">`;
  return `<div class="rrow">
    <select data-k="field" data-i="${i}" style="flex:2 1 0">${fields}</select>
    <select data-k="op" data-i="${i}" style="flex:2 1 0"${attach ? ' disabled' : ''}>${ops}</select>
    <div style="flex:3 1 0;display:flex">${val}</div>
    <button class="iconbtn" data-del="cond" data-i="${i}" title="删掉这条">✕</button>
  </div>`;
}

function actRowHtml(a, i) {
  const need = a.type === 'label' || a.type === 'move';
  const acts = RULE_ACTS.map(([k, v]) => `<option value="${k}"${k === a.type ? ' selected' : ''}>${v}</option>`).join('');
  return `<div class="rrow">
    <select data-k="type" data-i="${i}" style="flex:2 1 0">${acts}</select>
    <div style="flex:4 1 0;display:flex">${need
      ? `<input data-k="value" data-i="${i}" value="${esc(a.value ?? '')}" placeholder="文件夹名或标签名">`
      : ''}</div>
    <button class="iconbtn" data-del="act" data-i="${i}" title="删掉这条">✕</button>
  </div>`;
}

function renderRuleRows() {
  $('ruConds').innerHTML = state.ruleCond.map(condRowHtml).join('');
  $('ruActs').innerHTML = state.ruleActs.map(actRowHtml).join('');
  refreshRulePreview();
}

const RF_LABEL = Object.fromEntries(RULE_FIELDS);
const RO_LABEL = Object.fromEntries(RULE_OPS);
const RA_LABEL = Object.fromEntries(RULE_ACTS);

function refreshRulePreview() {
  const joiner = $('ruMatch').value === '1' ? ' 且 ' : ' 或 ';
  const conds = state.ruleCond
    .filter((c) => c.field === 'has_attachment' || String(c.value ?? '').trim())
    .map((c) => (c.field === 'has_attachment'
      ? `${RF_LABEL[c.field]}${String(c.value) === '0' ? '无' : '有'}`
      : `${RF_LABEL[c.field]} ${RO_LABEL[c.op]} “${String(c.value ?? '').trim()}”`));
  const acts = state.ruleActs.map((a) => (a.value ? `${RA_LABEL[a.type]}（${a.value}）` : RA_LABEL[a.type]));
  const condText = conds.length ? conds.join(joiner) : '（未设置条件）';
  $('ruPreview').textContent = `预览：当 ${condText} → ${acts.length ? acts.join('、') : '（未设置动作）'}`;
}

function bindRuleRows() {
  const onEdit = (e) => {
    const el = e.target.closest('[data-k]');
    if (!el) return;
    const i = Number(el.dataset.i);
    const k = el.dataset.k;
    if (e.target.closest('#ruConds')) {
      state.ruleCond[i][k] = el.value;
      if (k === 'field') {
        if (el.value === 'has_attachment') {
          state.ruleCond[i].op = 'equals';
          state.ruleCond[i].value = state.ruleCond[i].value === '0' ? '0' : '1';
        }
        renderRuleRows();
        return;
      }
    } else if (e.target.closest('#ruActs')) {
      state.ruleActs[i][k] = el.value;
      if (k === 'type') {
        if (el.value !== 'label' && el.value !== 'move') state.ruleActs[i].value = '';
        renderRuleRows();
        return;
      }
    }
    refreshRulePreview();
  };
  $('ruConds').addEventListener('input', onEdit);
  $('ruConds').addEventListener('change', onEdit);
  $('ruActs').addEventListener('input', onEdit);
  $('ruActs').addEventListener('change', onEdit);
  const onDel = (e) => {
    const b = e.target.closest('[data-del]');
    if (!b) return;
    const i = Number(b.dataset.i);
    if (b.dataset.del === 'cond') {
      state.ruleCond.splice(i, 1);
      if (!state.ruleCond.length) state.ruleCond.push({ field: 'from', op: 'contains', value: '' });
    } else {
      state.ruleActs.splice(i, 1);
      if (!state.ruleActs.length) state.ruleActs.push({ type: 'label', value: '' });
    }
    renderRuleRows();
  };
  $('ruConds').addEventListener('click', onDel);
  $('ruActs').addEventListener('click', onDel);
  $('ruAddCond').addEventListener('click', () => { state.ruleCond.push({ field: 'subject', op: 'contains', value: '' }); renderRuleRows(); });
  $('ruAddAct').addEventListener('click', () => { state.ruleActs.push({ type: 'star', value: '' }); renderRuleRows(); });
  $('ruMatch').addEventListener('change', refreshRulePreview);
}

async function saveRule() {
  const id = state.ruleEditId;
  const name = $('ruName').value.trim() || '未命名规则';
  const conds = state.ruleCond.filter((c) => c.field === 'has_attachment' || String(c.value ?? '').trim());
  if (!conds.length) { $('ruStatus').textContent = '至少添加一个条件'; return; }
  const acts = state.ruleActs
    .filter((a) => (a.type === 'label' || a.type === 'move' ? String(a.value ?? '').trim() : true))
    .map((a) => (a.type === 'label' || a.type === 'move' ? { type: a.type, value: String(a.value).trim() } : { type: a.type }));
  if (!acts.length) { $('ruStatus').textContent = '至少添加一个动作'; return; }
  const payload = {
    name,
    conditions: JSON.stringify(conds),
    actions: JSON.stringify(acts),
    matchAll: $('ruMatch').value === '1',
    enabled: $('ruEnabled').checked,
    priority: Math.max(1, Math.min(999, Number($('ruPriority').value) || 100)),
    accountId: $('ruAcct').value ? Number($('ruAcct').value) : null,
  };
  try {
    $('ruStatus').textContent = '正在保存…';
    if (id) {
      await api('rule_update_full', { id, ...payload });
      $('ruleDlg').hidden = true;
      await loadRules();
      toast('规则已更新');
    } else {
      const nid = await api('rule_save_full', payload);
      const done = await api('run_rules_on', { id: nid }).catch(() => []);
      $('ruleDlg').hidden = true;
      await loadTree();
      await loadRows();
      toast(`规则已保存${Array.isArray(done) && done.length ? `，已按它处理 ${done.length} 封` : ''}`);
    }
  } catch (e) {
    $('ruStatus').textContent = `保存失败：${e}`;
  }
}

/* ------------------------------------------------- 顶部菜单（按普通版六菜单逐项对齐） */
function menuDefs() {
  const ids = curIds();
  const n = ids.length;
  const cur = state.current;
  const flagged = !!cur?.flagged;
  const autostart = (state.settings?.autostart ?? '0') === '1';
  const paused = (state.settings?.sync_paused ?? '0') === '1';
  return {
    account: [
      ['添加账户…', () => openAcct()],
      ['查看账户设置…', () => {
        const accId = state.scope.kind === 'account' ? Number(state.scope.id) : Number(state.accounts[0]?.id);
        if (!accId) return toast('还没有账户，先添加一个');
        openAccEdit(accId);
      }],
      '-',
      ['收取全部邮件', () => syncAllFolders(), 'F5'],
      ['全量收取（全部历史邮件）…', () => syncFull()],
      [`${autostart ? '✓ ' : ''}开机自动启动`, async () => {
        try {
          await applyAutostart(!autostart);
          state.settings = { ...(state.settings ?? {}), autostart: autostart ? '0' : '1' };
          toast(autostart ? '已取消开机自启' : '已设为开机自启');
        } catch (e) {
          toast(`开机自启没设上：${e}`);
        }
      }],
    ],
    settings: [
      ['系统设置…', () => openSettings(), 'Ctrl+,'],
      '-',
      ['管理过滤规则…', () => openRules()],
      ['规则包…', () => openPacks()],
      ['立即收取并应用', () => syncAllFolders()],
      '-',
      ['附件中心…', () => openAttCenter(), 'Ctrl+Shift+A'],
      ['最近查看的邮件…', () => goView('recent_all')],
      ['云附件空间…', () => openDav()],
      ['链接安全检查…', () => (cur ? scanLinks(cur) : toast('先选一封邮件'))],
      ['恢复隐藏的文件夹…', () => restoreHiddenFolders()],
      ['把本地删除同步到服务器…', () => pushDeletesNow()],
      ['立即锁定', () => openLock(), 'Ctrl+L'],
      '-',
      sub('聚合方式', [
        [`${state.mode === 'thread' ? '✓ ' : ''}按会话`, () => setGroupMode('thread')],
        [`${state.mode === 'sender' ? '✓ ' : ''}按发件人`, () => setGroupMode('sender')],
        [`${state.mode === 'none' ? '✓ ' : ''}不聚合`, () => setGroupMode('none')],
      ]),
      sub('外观风格', [
        [`${(state.settings?.theme ?? 'system') === 'light' ? '✓ ' : ''}明亮`, () => setThemeMode('light')],
        [`${(state.settings?.theme ?? 'system') === 'dark' ? '✓ ' : ''}暗黑`, () => setThemeMode('dark')],
        [`${(state.settings?.theme ?? 'system') === 'system' ? '✓ ' : ''}跟随系统`, () => setThemeMode('system')],
        '-',
        sub('配色方案', VARIANTS.map(([v, label]) => [
          `${(state.settings?.theme_variant ?? 'classic') === v ? '✓ ' : ''}${label}`, () => setVariant(v),
        ])),
        '-',
        ['恢复默认窗口布局', () => resetWindowLayout()],
      ]),
      '-',
      ['刷新列表', async () => { await loadTree(); await loadRows(); toast('已刷新'); }, 'F9'],
      [`${paused ? '✓ ' : ''}暂停自动收信`, async () => {
        await api('set_settings', { values: { sync_paused: paused ? '0' : '1' } });
        state.settings = (await api('get_settings')) ?? state.settings;
        scheduleAutoSync();
        toast(paused ? '已恢复自动收信' : '已暂停自动收信（手动收取不受影响）');
      }],
      '-',
      ['退出', () => quitApp(), 'Ctrl+Q'],
    ],
    help: [
      ['快捷键与搜索语法…', () => openShortcuts(), 'F1'],
      ['关于 KikiMail…', () => openAbout()],
    ],
  };
}

/* 把「待办」邮件里已落盘的附件拷到一个固定目录，然后用资源管理器打开 */
async function openTodoDir() {
  // 先把反馈挂出去：待办附件多的时候拷贝要几秒，不然看着像没点动
  toast('正在整理待办邮件的附件…');
  try {
    const dir = await api('collect_todo_attachments');
    await api('open_path', { path: dir });
    toast('已打开待办附件目录');
  } catch (e) {
    toast(`打不开：${e}`);
  }
}

/* 从菜单直接跳到某个快捷视图（「最近查看的邮件…」这类入口用） */
function goView(id) {
  const el = document.querySelector(`.qrow[data-scope="${id}"]`);
  if (!el) return toast('这个视图没找到');
  el.click();
}

function setGroupMode(mode) {
  state.mode = mode;
  const label = { none: '关', sender: '按发件人', thread: '按会话' }[mode];
  const btn = $('btnGroup');
  if (btn) btn.textContent = `聚合：${label}`;
  if (typeof closeGroup === 'function') closeGroup(true);
  renderList();
}

/* 全部收取：所有账号、所有常规文件夹并发收一遍（收多少由「每次收取」决定） */
async function syncAllFolders(silent = false) {
  if (!state.accounts.length) { if (!silent) toast('还没有账号'); return; }
  // 定时器每分钟来一次，大邮箱一轮要跑一分多钟：上一轮没回来就跳过，
  // 否则取信会一轮压一轮地叠，越叠越卡（后端也有闸门，这里先拦住多余的调用）
  if (state.syncingAll) return;
  state.syncingAll = true;
  const sb = $('listSub');
  if (sb) sb.textContent = '正在收取…';
  try {
    const r = await api('sync_all');
    await loadTree();
    if (state.scope.id) await loadRows();
    if (sb) sb.textContent = r || '就绪';
    // 定时自动收信不弹提示（每分钟弹一个「取回 N 封」很吵），只在手动点的时候弹
    if (!silent) toast(r || '收取完成');
  } catch (e) {
    if (sb) sb.textContent = `收取失败：${e}`;
    if (!silent) toast(`收取失败：${e}`);
  } finally {
    state.syncingAll = false;
  }
}

/* 全量收取：不管「每次收取」设了多少，把服务器上本地还没有的邮件全补下来。 */
async function syncFull() {
  if (!state.accounts.length) return toast('还没有账号');
  const ok = await askConfirm(
    '会把服务器上全部历史邮件下载到本地（只拉本地还没有的那些）。第一次收几千封可能要几分钟，期间可以照常看信。现在开始吗？',
    { title: '全量收取', ok: '开始收取', cancel: '算了' },
  );
  if (!ok) return;
  const sb = $('listSub');
  if (sb) sb.textContent = '全量收取中…（历史邮件多时会慢一些，可以继续用）';
  try {
    const r = await api('sync_full');
    await loadTree();
    if (state.scope.id) await loadRows();
    if (sb) sb.textContent = r || '就绪';
    toast(r || '全量收取完成');
  } catch (e) {
    if (sb) sb.textContent = `全量收取失败：${e}`;
    toast(`全量收取失败：${e}`);
  }
}

/* 菜单下拉：点菜单名弹，挪到别的菜单名上换内容，点别处收起来 */
let menuOpen = null;

function hideMenu() {
  document.getElementById('mDrop')?.remove();
  document.querySelectorAll('.sidefoot .mico.on').forEach((x) => x.classList.remove('on'));
  menuOpen = null;
}

/* 菜单里的一项：可以是 [label, fn, key]，也可以是子菜单 { label, items:[...] } */
function sub(label, items) {
  return { label, items };
}

function menuItemLabel(it) {
  return Array.isArray(it) ? it[0] : it.label;
}

/* 递归渲染一层菜单项：数组项＝可点的动作，对象项＝带 ▸ 的子菜单 */
function fillMenu(d, items, depth = 0) {
  for (const it of items) {
    if (it === '-') {
      const s = document.createElement('div');
      s.className = 'msep';
      d.appendChild(s);
      continue;
    }
    const b = document.createElement('button');
    const l = document.createElement('span');
    l.textContent = menuItemLabel(it);
    b.appendChild(l);
    if (Array.isArray(it)) {
      const [, fn, key] = it;
      if (key) {
        const k = document.createElement('span');
        k.className = 'k';
        k.textContent = key;
        b.appendChild(k);
      }
      b.addEventListener('click', async () => {
        hideMenu();
        try {
          await fn();
        } catch (e) {
          toast(`操作失败：${e}`);
        }
      });
    } else {
      b.classList.add('has-sub');
      const arrow = document.createElement('span');
      arrow.className = 'subarrow';
      arrow.textContent = '▸';
      b.appendChild(arrow);
      const open = () => {
        const old = d.querySelector(':scope > .mdrop.sub');
        if (old) old.remove();
        const s = document.createElement('div');
        s.className = 'mdrop sub';
        fillMenu(s, it.items, depth + 1);
        d.appendChild(s);
        s.style.left = `${d.offsetWidth - 4}px`;
        s.style.top = `${b.offsetTop - 5}px`;
      };
      b.addEventListener('mouseenter', open);
      b.addEventListener('click', (e) => {
        e.stopPropagation();
        open();
      });
    }
    d.appendChild(b);
  }
}

function showMenu(name, anchorEl, items) {
  hideMenu();
  const defs = items ?? menuDefs()[name] ?? [];
  const d = document.createElement('div');
  d.className = 'mdrop';
  d.id = 'mDrop';
  fillMenu(d, defs);
  document.body.appendChild(d);
  const r = anchorEl.getBoundingClientRect();
  const w = d.offsetWidth;
  const h = d.offsetHeight;
  // 入口在侧栏底部，菜单要往上弹，否则整块掉到窗口外面看不见
  const up = r.top + r.height / 2 > window.innerHeight / 2;
  const left = Math.max(6, Math.min(r.left, window.innerWidth - w - 8));
  const top = up ? Math.max(6, r.top - h - 4) : r.bottom + 3;
  d.style.left = `${left}px`;
  d.style.top = `${top}px`;
  anchorEl.classList.add('on');
  menuOpen = name;
}

/* ------------------------------------------------- 状态栏 / 选择 / 正文图片 */
function toast(text) {
  const t = String(text ?? '');
  const ms = $('mStatus');
  if (ms) ms.textContent = t;
  $('listSub').textContent = t;
  const sb = $('sbLeft');
  if (sb) sb.textContent = t || '就绪';
}

/* 底部状态栏右边：库里一共多少封、多少未读（版本号不显示在界面上了） */
async function refreshStatus() {
  const right = $('sbRight');
  if (!right) return;
  if (typeof refreshQuickCounts === 'function') refreshQuickCounts();
  try {
    const s = await api('mail_stats');
    right.textContent = `全部邮箱 ${s.total} 封（不含已删除）· 未读 ${s.unread}`;
  } catch {
    right.textContent = '';
  }
}

/* 当前要操作的那几封：多选优先，否则当前这封（聚合组算整批） */
function curIds() {
  if (state.picked.size) return [...state.picked].map(Number);
  const c = state.current;
  if (!c) return [];
  return (c.ids && c.ids.length ? c.ids : [c.id]).map(Number);
}

/* 邮件正文里的远程图片：把 src 挪到 data-kmsrc 留占位，点「显示图片」再拉 */
function stripRemoteImages(html) {
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  let count = 0;
  tpl.content.querySelectorAll('img').forEach((img) => {
    const src = img.getAttribute('src') || '';
    if (!src || src.startsWith('data:') || src.startsWith('cid:')) return;
    img.setAttribute('data-kmsrc', src);
    img.removeAttribute('src');
    img.setAttribute('alt', img.getAttribute('alt') || '图片已挡住');
    img.setAttribute('style',
      'display:inline-block;min-width:72px;max-width:100%;height:20px;border:1px dashed #9aa4b2;'
      + 'border-radius:4px;background:#eef1f5');
    count += 1;
  });
  return { html: tpl.innerHTML, count };
}

function countImages(html) {
  const tpl = document.createElement('template');
  tpl.innerHTML = html;
  return tpl.content.querySelectorAll('img').length;
}

/* 这张附件能不能当正文里的图用（ctype 常记错，扩展名更靠得住） */
function isImageAtt(a) {
  const n = String(a?.name || '').toLowerCase();
  const c = String(a?.ctype || '').toLowerCase();
  return /^image\//.test(c) || /\.(png|jpe?g|gif|webp|bmp|svg|ico|avif)$/.test(n);
}

/* 正文里的 `cid:xxx` → 图片附件的 data URL。
   匹配顺序：cid 里带着附件名（`cid:image001.png@01D…` 这种）先用名字对上；
   对不上就按正文里 <img> 的出现顺序，一张一张发给图片附件（邮件生成器就是按这个顺序塞的）。 */
async function inlineCidImages(html, m, atts) {
  let imgs = [];
  try {
    imgs = (await api('message_images', { messageId: Number(m.id) })) ?? [];
  } catch { return html; }
  if (!imgs.length) return html;
  const used = new Set();
  const memo = new Map();
  const pick = (cid) => {
    const low = String(cid || '').toLowerCase();
    // 同一个 cid 在正文里可能出现好几次（页头页脚同一张 logo）：复用同一张
    if (memo.has(low)) return memo.get(low);
    // 1) cid 里就有附件名（`cid:image001.png@01D…` 这种）
    let got = null;
    for (const it of imgs) {
      const name = String(it.name || '').toLowerCase();
      if (used.has(it.id) || !name) continue;
      if (low.includes(name) || low.includes(name.replace(/\.[a-z0-9]+$/, ''))) {
        got = it;
        break;
      }
    }
    // 2) 对不上就按顺序发（邮件生成器是按正文里的顺序塞图片的）
    if (!got) got = imgs.find((it) => !used.has(it.id)) || null;
    if (got) used.add(got.id);
    memo.set(low, got);
    return got;
  };
  return html.replace(/(\bsrc\s*=\s*)(["']?)cid:([^"'>\s]+)\2/gi, (all, head, q, cid) => {
    const it = pick(cid);
    return it ? `${head}${q}${it.data_url}${q}` : all;
  });
}

/* --------------------------------------------------------- 附件中心 */
async function openAttCenter() {
  $('attDlg').hidden = false;
  await loadAttachments();
}

async function loadAttachments() {
  const q = ($('attSearch')?.value ?? '').trim();
  $('attList').innerHTML = '<div class="sub">正在读附件…</div>';
  let list = [];
  try {
    list = (await api('attachments_all', { q, limit: 300 })) ?? [];
  } catch (e) {
    $('attList').innerHTML = `<div class="sub">读附件失败：${esc(e)}</div>`;
    return;
  }
  if (!list.length) {
    $('attList').innerHTML = `<div class="sub">${q ? '没有匹配的附件' : '还没有收到带附件的邮件'}</div>`;
    $('attStatus').textContent = '附件都在本机，双击行直接打开。';
    return;
  }
  $('attList').innerHTML = list.map((a) => `
    <div class="attrow" data-id="${a.id}" data-mid="${a.message_id}">
      <span class="an">${esc(a.name || '（无名附件）')}</span>
      <span class="as">${fmtSize(a.size)}</span>
      <span class="grow"></span>
      <span class="at" title="${esc(a.subject)}">${esc(a.subject || '（无主题）')}</span>
      <span class="as">${esc(a.from_name || a.from_addr)}</span>
      <span class="as">${fmtDate(a.date_ts)}</span>
      <button class="ghost" data-act="open">打开</button>
      <button class="ghost" data-act="save">另存…</button>
      <button class="ghost" data-act="extract">解压…</button>
      <button class="ghost" data-act="goto">看邮件</button>
    </div>`).join('');
  $('attStatus').textContent = `${list.length} 个附件 · 双击行直接打开`;
}

async function attAction(act, id, mid) {
  try {
    if (act === 'open') {
      await api('open_attachment', { id });
      $('attStatus').textContent = '已交给系统打开';
    } else if (act === 'save') {
      const path = await api('attachment_path', { id });
      const name = String(path).split(/[\\/]/).pop();
      const dest = await invoke('plugin:dialog|save', { options: { defaultPath: name, title: '附件另存为' } });
      if (!dest) return;
      await api('save_attachment', { id, dest });
      $('attStatus').textContent = '已另存';
    } else if (act === 'extract') {
      const dir = await invoke('plugin:dialog|open', {
        options: { directory: true, title: '把附件解压到哪个文件夹（取消＝解到临时目录）' },
      }).catch(() => null);
      const r = await api('extract_attachment', { id, target: dir || null });
      $('attStatus').textContent = `已解压 ${r.files} 个文件到 ${r.dir}`;
      toast(`解压完成：${r.files} 个文件`);
    } else if (act === 'goto') {
      $('attDlg').hidden = true;
      const row = state.allRows.find((r) => Number(r.id) === Number(mid));
      if (row) await selectRow(row); else await openMail(mid);
    }
  } catch (e) {
    $('attStatus').textContent = `操作失败：${e}`;
  }
}

/* --------------------------------------------------------- 把邮件转成规则 */
async function openRuleFrom(row) {
  const addr = String(row.from_addr || row.from_name || '').trim();
  const field = addr ? 'from' : 'subject';
  const value = addr || String(row.subject || '').slice(0, 40);
  $('ruTitle').textContent = '过滤规则';
  state.ruleEditId = null;
  state.ruleCond = [{ field, op: 'contains', value }];
  state.ruleActs = [{ type: 'label', value: '' }];
  $('ruName').value = addr ? `发件人 ${addr}` : '按主题过滤';
  $('ruEnabled').checked = true;
  $('ruPriority').value = '100';
  $('ruMatch').value = '1';
  fillAcctSelect();
  $('ruAcct').value = '';
  $('ruStatus').textContent = '';
  renderRuleRows();
  $('ruleDlg').hidden = false;
  setTimeout(() => { $('ruValue')?.focus(); }, 40);
}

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

function bind() {
  $('btnBack')?.addEventListener('click', () => closeGroup(false));
  $('btnOrder')?.addEventListener('click', () => {
    if (!state.group) return;
    state.group.oldFirst = !state.group.oldFirst;
    renderList();
  });
  $('btnMore')?.addEventListener('click', () => {
    // 二级列表标题行的 ⋯：批量处理这一组
    if (!state.group) return;
    const ids = state.group.ids.slice();
    toggleGroupBar([
      ['全部标为已读', () => markMany(ids, true)],
      ['全部标为未读', () => markMany(ids, false)],
      ['删除这一组…', () => deleteMany(ids)],
    ]);
  });
  $('btnGroup')?.addEventListener('click', () => {
    const order = ['none', 'sender', 'thread'];
    state.mode = order[(order.indexOf(state.mode) + 1) % order.length];
    const label = { none: '关', sender: '按发件人', thread: '按会话' }[state.mode];
    $('btnGroup').textContent = `聚合：${label}`;
    closeGroup(true);
    renderList();
  });
  $('btnSync')?.addEventListener('click', async () => {
    try {
      // 文件夹态就同步那一个夹子；「所有邮件」这类视图态没有单夹子可收，
      // 直接走 sync_all 把所有夹子并发收一遍（以前这里 Number('inbox_all') 会变成 null，后端直接报错）
      const folderId = state.scope?.kind === 'folder' ? Number(state.scope.id) : 0;
      let r;
      $('listSub').textContent = '正在收取…';
      if (folderId > 0) {
        r = await api('sync_folder', { folderId });
      } else {
        r = await api('sync_all');
      }
      await loadTree();
      await loadRows();
      // 先刷列表再写结果：loadRows 会覆盖 listSub，写早了看不到收取结果
      $('listSub').textContent = r ? `同步：${r}` : '';
    } catch (e) {
      $('listSub').textContent = `同步失败：${e}`;
    }
  });
  $('btnFullSync')?.addEventListener('click', () => syncFull());
  $('search')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      clearTimeout(state.searchTimer);
      state.q = $('search').value;
      closeGroup(true);
      loadRows();
    }
  });
  $('search')?.addEventListener('input', () => {
    clearTimeout(state.searchTimer);
    state.searchTimer = setTimeout(() => {
      state.q = $('search').value;
      state.current = null;
      closeGroup(true);
      loadRows();
    }, 260);
  });
  $('btnAllRead')?.addEventListener('click', () => {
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
      state.filter = null;
      state.scope = { kind: 'view', id: el.dataset.scope };
      state.current = null;
      renderSidebar();
      loadRows();
    });
  });

  /* 阅读区右上角那颗按钮：手动收起 / 展开右侧栏。
     平时默认两栏（侧栏 + 中栏），点开某封才自动把右栏拉出来 */
  $('btnPanel')?.addEventListener('click', () => {
    setPaneOpen(document.body.classList.contains('reader-off'));
  });
  if ($('btnPanel')) $('btnPanel').title = '展开右侧栏';

  /* 列表操作条上的「＋ 新建分类」「⚙ 设置自动分类规则」（跟普通版同一排的两个小按钮） */
  $('btnCatAdd')?.addEventListener('click', () => { newLabelForPicked(); });
  $('btnCatRule')?.addEventListener('click', () => openRules());

  /* 展开 / 收起全部账号：手风琴的临时例外，点某个账号名就回到单展开。
     只绑一次，renderSidebar 只负责改文案（重复绑定会让一次点击 toggle 两回） */
  const expBtn = $('btnExpandAll');
  if (expBtn) {
    if (!expBtn.dataset.bound) {
      expBtn.dataset.bound = '1';
      expBtn.addEventListener('click', () => {
        state.openAll = !state.openAll;
        if (state.openAll) state.openAcc = null;
        else state.openAcc = state.accounts.length ? Number(state.accounts[0].id) : null;
        renderSidebar();
      });
    }
  }
  renderSidebar();

  /* 标签栏：跟普通版一样把标签排成一列，点了就只看这个标签的邮件（函数在顶层） */
  renderLabelBar().catch(() => {});

  /* -------------------------------------------------------- 写信窗口 */
  $('btnCompose')?.addEventListener('click', () => openCompose());
  $('cClose')?.addEventListener('click', closeCompose);
  $('cAttach')?.addEventListener('click', pickAttachments);
  $('cDraft')?.addEventListener('click', saveDraft);
  $('cSend')?.addEventListener('click', () => {
    // 倒计时里这个按钮就是「撤销发送」，点一下停下；否则才是真发
    if (compose.pending) cancelUndoSend();
    else sendCompose();
  });
  $('compose')?.addEventListener('click', (e) => {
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
  $('btnAccount')?.addEventListener('click', openAcct);
  $('aOauth')?.addEventListener('click', startOauth);
  $('aClose')?.addEventListener('click', closeAcct);
  $('aSave')?.addEventListener('click', saveAcct);
  $('acctDlg')?.addEventListener('click', (e) => {
    if (e.target === $('acctDlg')) closeAcct();
  });

  /* -------------------------------------------------------- 通用输入/选择层 */
  $('askOk')?.addEventListener('click', () => askDone($('askText').value));
  $('askCancel')?.addEventListener('click', () => askDone(undefined));
  $('askClose')?.addEventListener('click', () => askDone(undefined));
  $('askDlg')?.addEventListener('click', (e) => {
    if (e.target === $('askDlg')) askDone(undefined);
  });
  $('pickClose')?.addEventListener('click', () => pickDone(undefined));
  $('pickDlg')?.addEventListener('click', (e) => {
    if (e.target === $('pickDlg')) pickDone(undefined);
  });

  /* -------------------------------------------------------- 过滤规则（入口在顶部「规则」菜单） */
  $('rClose')?.addEventListener('click', closeRules);
  // 规则包：整包更新 / 停用
  $('pkClose')?.addEventListener('click', closePacks);
  $('pkDone')?.addEventListener('click', closePacks);
  $('pkSync')?.addEventListener('click', syncPacks);
  $('pkAuto')?.addEventListener('change', () => setPacksAuto($('pkAuto').checked));
  $('packDlg')?.addEventListener('click', (e) => { if (e.target === $('packDlg')) closePacks(); });

  // 通讯录 / 备份 / 启动锁
  $('ctClose')?.addEventListener('click', closeContacts);
  $('ctDone')?.addEventListener('click', closeContacts);
  $('ctSearch')?.addEventListener('input', () => {
    clearTimeout(state.ctTimer);
    state.ctTimer = setTimeout(loadContacts, 220);
  });
  $('ctDlg')?.addEventListener('click', (e) => { if (e.target === $('ctDlg')) closeContacts(); });
  $('bkClose')?.addEventListener('click', closeBackup);
  $('bkDone')?.addEventListener('click', closeBackup);
  $('bkNow')?.addEventListener('click', backupNow);
  $('bkCloud')?.addEventListener('click', backupToCloud);
  $('bkRestore')?.addEventListener('click', restoreNow);
  $('bkSave')?.addEventListener('click', saveBackupSettings);
  $('bkAutoNow')?.addEventListener('click', async () => {
    $('bkStatus').textContent = '正在打备份并上传…';
    $('bkStatus').style.color = '';
    try {
      const msg = await api('backup_auto_now');
      $('bkStatus').textContent = msg;
      state.settings = (await api('get_settings')) ?? state.settings;
      loadBackupSettings();
    } catch (e) {
      $('bkStatus').textContent = `传失败：${e}`;
      $('bkStatus').style.color = '#d64545';
    }
  });
  $('bkDlg')?.addEventListener('click', (e) => { if (e.target === $('bkDlg')) closeBackup(); });
  $('sPinSet')?.addEventListener('click', () => setPin(true));
  $('sPinOff')?.addEventListener('click', () => setPin(false));
  $('lockOk')?.addEventListener('click', submitLock);
  $('lockPin')?.addEventListener('keydown', (e) => { if (e.key === 'Enter') submitLock(); });
  document.querySelectorAll('#rulesDlg .primary').forEach((b) => {
    if (!b.id) b.addEventListener('click', closeRules);
  });
  $('rulesDlg')?.addEventListener('click', (e) => {
    if (e.target === $('rulesDlg')) closeRules();
  });

  /* 读信页底部的快速回复：直接回到发件人，主题带 Re: */
  $('btnSend')?.addEventListener('click', () => quickReply());
  $('quickReply')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); quickReply(); }
  });

  /* -------------------------------------------------------- 设置 */
  $('btnSettings')?.addEventListener('click', openSettings);
  $('sClose')?.addEventListener('click', closeSettings);
  $('sSave')?.addEventListener('click', saveSettings);
  // 提示音试听：直接让后端放一声（跟真收信走同一条放音路径，网页关着也准）
  $('sNotifySoundTest')?.addEventListener('click', () => {
    const name = $('sNotifySoundName')?.value || 'email';
    const hint = $('sNotifySoundHint');
    api('preview_sound', { name }).catch(() => {});
    if (hint) hint.textContent = '放了一声，没听到就看下右下角音量/耳机';
  });
  // 待办提示音也能单独试听：选了「跟新邮件提示音」就直接放上面那一声
  $('sTodoSoundTest')?.addEventListener('click', () => {
    const name = $('sTodoSoundName')?.value || $('sNotifySoundName')?.value || 'email';
    const hint = $('sTodoSoundHint');
    api('preview_sound', { name }).catch(() => {});
    if (hint) hint.textContent = '放了一声，没听到就看下右下角音量/耳机';
  });
  // 透明度是「边拖边看」的：拖动实时生效，松手后才写进设置
  $('sOpacity')?.addEventListener('input', (e) => applyWinOpacity(e.target.value));
  $('sOpacity')?.addEventListener('change', async (e) => {
    const v = String(e.target.value || '100');
    state.settings = { ...(state.settings ?? {}), win_opacity: v };
    try { await api('set_settings', { values: { win_opacity: v } }); } catch (err) { toast(`透明度没存上：${err}`); }
  });
  $('sDavTest')?.addEventListener('click', testDav);
  // 「自动测速」改了间隔/开关就顺手把上次时间刷新一下（真正的测速在后端线程里跑）
  $('sBenchAuto')?.addEventListener('change', () => {
    $('sBenchAt').textContent = benchAtText(state.settings?.translate_bench_at);
  });
  // 翻译页「通道测速」：同时发一句，能用的按快慢排前面，失败的在后面写明原因
  $('sTransBench')?.addEventListener('click', async () => {
    const box = $('sTransBenchRows');
    const hint = $('sTransBenchHint');
    const btn = $('sTransBench');
    if (!box || btn?.disabled) return;
    // 免费接口都有分钟级限流，连点只会把通道全打进冷却：测一次先歇 60 秒
    let left = 60;
    let busy = true;
    let lastNote = '';
    if (btn) btn.disabled = true;
    const tick = setInterval(() => {
      left -= 1;
      if (left <= 0) {
        clearInterval(tick);
        if (btn) btn.disabled = false;
        if (hint) hint.textContent = '可以再测一次';
        return;
      }
      if (!busy && hint) hint.textContent = `${lastNote} · 歇 ${left} 秒再测`;
    }, 1000);
    box.innerHTML = '<div class="benchrow"><span class="bname">正在测…</span><span class="bms">—</span><span class="bnote">一批 3 个，慢慢试</span></div>';
    if (hint) hint.textContent = '正在测，十几秒';
    try {
      const rows = await api('translate_bench', { lang: '' });
      if (!rows || !rows.length) {
        box.innerHTML = '<div class="benchrow bad"><span class="bname">一个通道都没回话</span><span class="bms">不可用</span><span class="bnote">看看网络或代理</span></div>';
        return;
      }
      renderBenchRows(rows);
      // 后端已经把这次结果连同时间戳写进设置表了，界面这份同步一下，重开设置窗也能看到
      const nowTs = Math.floor(Date.now() / 1000);
      state.settings = { ...(state.settings ?? {}), translate_bench: JSON.stringify(rows), translate_bench_at: String(nowTs) };
      $('sBenchAt').textContent = benchAtText(nowTs);
      const okN = rows.filter((r) => r.ok).length;
      lastNote = `${okN}/${rows.length} 个可用`;
      busy = false;
      if (hint) hint.textContent = `${lastNote} · 歇 ${left} 秒再测`;
    } catch (err) {
      box.innerHTML = `<div class="benchrow bad"><span class="bname">测速失败</span><span class="bms">不可用</span><span class="bnote">${esc(String(err))}</span></div>`;
      busy = false;
      if (hint) hint.textContent = '歇一会儿再测';
    }
  });
  // 「恢复默认窗口布局」：拖乱了栏宽/窗口大小，一键回出厂
  $('sResetLayout')?.addEventListener('click', () => { resetWindowLayout(); });
  // 默认邮件那行的「打开 Windows 默认应用设置」：Windows 不让程序静默改邮件默认，只能把人送过去
  $('sWinDefault')?.addEventListener('click', async () => {
    try {
      await api('open_default_apps');
    } catch (e) {
      $('sStatus').textContent = `打不开设置页：${e}`;
    }
  });
  $('setDlg')?.addEventListener('click', (e) => {
    if (e.target === $('setDlg')) closeSettings();
  });

  /* -------------------------------------------------------- 云附件 */
  $('btnDav')?.addEventListener('click', openDav);
  $('davClose')?.addEventListener('click', () => { $('davDlg').hidden = true; });
  $('davDone')?.addEventListener('click', () => { $('davDlg').hidden = true; });
  $('davRefresh')?.addEventListener('click', openDav);
  $('davDlg')?.addEventListener('click', (e) => {
    if (e.target === $('davDlg')) $('davDlg').hidden = true;
  });
  $('davUploadLocal')?.addEventListener('click', async () => {
    try {
      const r = await invoke('plugin:dialog|open', { options: { multiple: true, title: '选要上传的文件' } });
      const list = Array.isArray(r) ? r : r ? [r] : [];
      for (const p of list) await davUploadFile(p);
    } catch (e) {
      $('davStatus').textContent = `选文件失败：${e}`;
    }
  });
  $('davList')?.addEventListener('click', (e) => {
    const btn = e.target.closest('button[data-act]');
    const row = e.target.closest('.davrow');
    if (!btn || !row) return;
    const name = row.dataset.name;
    if (btn.dataset.act === 'dl') davDownload(name);
    if (btn.dataset.act === 'del') davDelete(name);
  });

  /* -------------------------------------------------------- 验证码气泡 */
  const closeCode = () => { clearTimeout($('codePop')?._ah); $('codePop').hidden = true; };
  $('cpClose')?.addEventListener('click', closeCode);
  $('cpCopy')?.addEventListener('click', copyCode);
  $('cpOpen')?.addEventListener('click', async () => {
    if (!codeNow) return;
    closeCode();
    const row = state.allRows.find((r) => Number(r.id) === Number(codeNow.message_id));
    if (row) selectRow(row); else await openMail(codeNow.message_id);
  });

  bindShortcuts();
  bindExtra();
  bindExtra2();
  initAccDrag();
}

/* ------------------------------------------------------- 三栏分界线拖动
   普通版三栏是 QSplitter，线能拖；这边用两条绝对定位的把手改 CSS 变量，
   宽度记在 localStorage，双击把手恢复默认。
   中栏 / 右栏是「窗口跟着走」：右栏开合时窗口宽度由后端调（见 setPaneOpen）。
   注意单位：用户按屏幕上的实际像素说的「中栏 1000、右栏 1280」，
   这台机器 150% 缩放下 1 CSS 像素 = 1.5 物理像素，所以要换算成 CSS 值再用。 */
const DPR = window.devicePixelRatio || 1;
/* 中栏 1000、右栏 1280 都按物理像素算，换算成 CSS 像素 */
const COL_DEF = { sw: 262, lw: 1000 / DPR, rw: 1280 / DPR };

/* 右侧栏开合：展开＝窗口往右长（中栏宽度不动），收起＝窗口缩回去。
   READER_W 是右栏默认宽度（物理像素），屏幕装不下时后端会返回一个更小的实际值。 */
const READER_W = 1280 / DPR;
/* 默认窗高（CSS 逻辑像素）：跟 tauri.conf.json 的 height 一致（900），
   这样「恢复默认窗口布局」后的窗口与刚启动时一样高。 */
const WIN_H_DEF = 900;
let paneOpen = false;
/* 用户定过的栏宽（拖过分界线才会存），没存过就用默认值 */
function savedCols() {
  try { return JSON.parse(localStorage.getItem('kmrs.cols2') || 'null') || {}; } catch { return {}; }
}
async function setPaneOpen(open, force = false, chOverride = null) {
  const want = !!open;
  document.body.classList.toggle('reader-off', !want);
  const b = $('btnPanel');
  if (b) b.title = want ? '关闭右侧栏' : '展开右侧栏';
  if (paneOpen === want && !force) return;
  paneOpen = want;
  try {
    const s = savedCols();
    const sw = Number(s.sw) > 0 ? Number(s.sw) : COL_DEF.sw;
    const lw = Number(s.lw) > 0 ? Number(s.lw) : COL_DEF.lw;
    // 高度默认沿用页面当前高（用户自己拉过就保持）；复位时传 chOverride 强制回默认档
    const ch = chOverride != null ? chOverride : window.innerHeight;
    // Tauri 2 命令参数默认按 camelCase 反序列化，scr_w/scr_h 必须写成 scrW/scrH
    const rw = await api('layout_panes', { open: want, sw, lw, rw: READER_W, dpr: DPR, ch, scrW: screen.availWidth, scrH: screen.availHeight });
    const appEl = document.querySelector('.app');
    if (appEl && typeof rw === 'number') {
      appEl.style.setProperty('--rw', `${Math.round(Math.max(0, rw))}px`);
    }
  } catch { /* 浏览器预览里没这个命令，忽略 */ }
}

/* 一键把窗口布局恢复默认：侧栏 262 + 中栏 1000（物理），右栏收起，窗口退回默认尺寸/位置。
   设置里「窗口与外观 → 窗口布局」和菜单「外观风格 → 恢复默认窗口布局」都走这里。 */
async function resetWindowLayout() {
  try {
    localStorage.removeItem('kmrs.cols2');
    localStorage.removeItem('kmrs.cols');
    localStorage.removeItem('kmrs.readerOff');
    localStorage.removeItem('kmrs.sideOff');
  } catch {}
  // 左栏拉回来（品牌、侧栏底栏搬回原位只有 initSideCollapse 会做）
  try { window.__kmSideOff?.(false); } catch {}
  // 最大化 / 全屏状态下 set_size 不生效，先退回来
  try {
    const w = window.__TAURI__?.window?.getCurrentWindow?.();
    if (w) {
      if (await w.isMaximized?.()) await w.unmaximize?.();
      if (await w.isFullscreen?.()) await w.setFullscreen?.(false);
    }
  } catch {}
  setColWidths(COL_DEF);
  document.body.classList.remove('reader-off');
  // 高度也一起归到默认档：只复位栏宽、高度留着用户拖出来的值，窗口会"换个位置居中"，看着像又跳走了
  await setPaneOpen(false, true, WIN_H_DEF);
  // 顺手清掉「记住的窗口大小/位置」，不然下次启动又回到拖乱的那一份
  try {
    await api('set_settings', { values: { win_w: '', win_h: '', win_x: '', win_y: '' } });
    if (state.settings) {
      state.settings.win_w = '';
      state.settings.win_h = '';
      state.settings.win_x = '';
      state.settings.win_y = '';
    }
  } catch { /* 存不上也不影响这次复位 */ }
  toast(`窗口布局已恢复默认：侧栏 ${COL_DEF.sw} · 中栏 1000 · 右栏收起`);
}

function colWidths() {
  const app = document.querySelector('.app');
  const cs = getComputedStyle(app);
  return {
    sw: parseFloat(cs.getPropertyValue('--sw')) || COL_DEF.sw,
    lw: parseFloat(cs.getPropertyValue('--lw')) || COL_DEF.lw,
    rw: parseFloat(cs.getPropertyValue('--rw')) || COL_DEF.rw,
  };
}
function setColWidths(w) {
  const app = document.querySelector('.app');
  if (!app) return;
  app.style.setProperty('--sw', `${Math.round(w.sw)}px`);
  app.style.setProperty('--lw', `${Math.round(w.lw)}px`);
  if (w.rw != null) app.style.setProperty('--rw', `${Math.round(w.rw)}px`);
}

function initColSplits() {
  const app = document.querySelector('.app');
  if (!app) return;
  // 上次拖出来的宽度：别每开一次都回到默认。
  // 键名换成 kmrs.cols2：老版本存的 lw 是按旧布局算出来的（会被窗口挤小），别沿用它
  try {
    const saved = JSON.parse(localStorage.getItem('kmrs.cols2') || 'null');
    if (saved && saved.sw && saved.lw) setColWidths(saved);
    else setColWidths(COL_DEF);
  } catch { setColWidths(COL_DEF); }
  const grips = [...document.querySelectorAll('.vsplit')];
  let drag = null;
  grips.forEach((g) => {
    g.addEventListener('mousedown', (e) => {
      if (e.button !== 0) return;
      e.preventDefault();
      const w = colWidths();
      drag = { key: g.dataset.key, startX: e.clientX, start: w[g.dataset.key], g };
      g.classList.add('drag');
      document.body.style.cursor = 'col-resize';
      document.body.style.userSelect = 'none';
    });
    g.addEventListener('dblclick', () => {
      setColWidths(COL_DEF);
      try { localStorage.removeItem('kmrs.cols2'); } catch {}
    });
  });
  window.addEventListener('mousemove', (e) => {
    if (!drag) return;
    const w = colWidths();
    const dx = e.clientX - drag.startX;
    const total = app.clientWidth;
    if (drag.key === 'sw') {
      // 侧栏 180~460，且要给列表留出至少 640
      w.sw = Math.max(180, Math.min(Math.min(460, total - 640), drag.start + dx));
    } else {
      // 中栏：至少 340，右边（右栏）至少留 320
      const readerOpen = !document.body.classList.contains('reader-off');
      w.lw = Math.max(340, Math.min(Math.max(340, total - w.sw - (readerOpen ? 320 : 0)), drag.start + dx));
    }
    setColWidths(w);
  });
  window.addEventListener('mouseup', () => {
    if (!drag) return;
    const key = drag.key;
    drag.g.classList.remove('drag');
    drag = null;
    document.body.style.cursor = '';
    document.body.style.userSelect = '';
    const w = colWidths();
    try { localStorage.setItem('kmrs.cols2', JSON.stringify({ sw: w.sw, lw: w.lw })); } catch {}
    // 右栏开着的时候动了分界线：按新的中栏宽度重新定窗口宽度，别让右栏被挤变形
    if (key === 'lw' && !document.body.classList.contains('reader-off')) setPaneOpen(true, true);
    if (key === 'sw' && !document.body.classList.contains('reader-off')) setPaneOpen(true, true);
  });
}

async function main() {
  applyTheme();
  initQuickIcons();
  initColSplits();
  // 启动默认「两栏」：侧栏 + 中栏（中栏 1000），右栏收着；点开某封才把它拉出来
  document.body.classList.add('reader-off');
  setPaneOpen(false, true);
  bind();
  // 右键菜单：点别处、滚轮、切窗口、按 Esc 都收起来，别糊在界面上
  document.addEventListener('click', (e) => {
    if (!e.target.closest?.('#ctxMenu, #ctxSub')) hideCtxMenu();
  });
  document.addEventListener('contextmenu', (e) => {
    if (!e.target.closest?.('.row, .acc, .folder')) hideCtxMenu();
  });
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideCtxMenu(); });
  window.addEventListener('blur', hideCtxMenu);
  window.addEventListener('resize', hideCtxMenu);
  // 先把本地设置读出来（主题、代理这些），读不到就按默认走
  try {
    state.settings = (await api('get_settings')) ?? {};
    applyThemeFromSettings();
    state.showImages = state.settings?.show_images !== '0';
  } catch { /* 浏览器预览里没有设置表，忽略 */ }
  // 收信完成后端会推验证码过来
  try {
    window.__TAURI__?.event?.listen?.('km-codes', (ev) => {
      const hits = ev.payload ?? [];
      if (hits.length) showCode(hits[0]);
    });
    window.__TAURI__?.event?.listen?.('km-sync-inbox', () => {
      $('btnSync')?.click();
    });
    // 设成默认邮箱客户端后，系统 / 第二个实例把 mailto: 链接递过来
    window.__TAURI__?.event?.listen?.('km-mailto', (ev) => {
      openMailto(String(ev.payload ?? 'mailto:')).catch(() => {});
    });
    // 全量收取的进度：后端每收一批（200 封）和一个文件夹推一次，写到底部状态栏
    window.__TAURI__?.event?.listen?.('km-sync-progress', (ev) => {
      const p = ev.payload ?? {};
      const sb = $('listSub');
      if (!sb) return;
      const total = Number(p.total) || 0;
      const done = Number(p.done) || 0;
      const step = Math.min(total, done + (p.running ? 1 : 0));
      sb.textContent = `全量收取 ${step}/${total}：${p.folder ?? ''}（已拉 ${p.fetched ?? 0} 封）`;
    });
    window.__TAURI__?.event?.listen?.('km-sync-done', async (ev) => {
      const p = ev.payload ?? {};
      if (!p.full) return;
      await loadTree();
      if (state.scope.id) await loadRows();
      const sb = $('listSub');
      if (sb) sb.textContent = `全量收取完成：拉取 ${p.fetched ?? 0} 封，新增 ${p.inserted ?? 0} 封`;
      toast(`全量收取完成：新增 ${p.inserted ?? 0} 封`);
    });
    // 新加账号后那轮自动全量收取的结果：成了就说收了多少，败了就把原因摆出来，
    // 别让人看着「拉取完了」却是 0 封、回头还得自己点收取才发现报错
    window.__TAURI__?.event?.listen?.('km-acct-fullsync', async (ev) => {
      const msg = String(ev.payload?.msg ?? '');
      if (!msg) return;
      const st = $('aStatus');
      if (st && !$('acctDlg').hidden) st.textContent = msg;
      const sb = $('listSub');
      if (sb) sb.textContent = msg;
      toast(msg);
      if (!msg.includes('失败')) {
        await loadTree();
        if (state.scope.id) await loadRows();
      }
    });
    window.__TAURI__?.event?.listen?.('km-newmail', async (ev) => {
      await loadTree();
      if (state.scope.id) await loadRows();
      // 载荷里带着标题和三行发件人，直接画成应用内卡片；没有载荷（旧后端）就只刷列表
      if (ev?.payload && typeof ev.payload === 'object' && 'title' in ev.payload) {
        showNewMail(ev.payload);
      }
    });
    initMailPop();
    // 点在桌面右下角小窗里的某封邮件 / 「去看看」：小窗那边会先把主窗口叫到前面，再发这两条
    window.__TAURI__?.event?.listen?.('km-open-mail', async (ev) => {
      const id = Number(ev.payload);
      if (!Number.isFinite(id)) return;
      try { await openMail(id); } catch { /* 这封可能已经不在了 */ }
    });
    window.__TAURI__?.event?.listen?.('km-open-inbox', async () => {
      const el = document.querySelector('[data-scope="inbox_all"]');
      if (el) el.click();
    });
    // 在小窗里直接把某封标了已读：这边的列表和角标跟着刷
    window.__TAURI__?.event?.listen?.('km-mails-changed', async () => {
      await loadTree();
      if (state.scope.id) await loadRows();
    });
    // 后台自动测速跑完了：设置窗开着就把「上次」和排序刷成新的（标题栏 ★ 也跟着换）
    window.__TAURI__?.event?.listen?.('km-bench', (ev) => {
      const rows = Array.isArray(ev.payload) ? ev.payload : [];
      if (!rows.length || $('setDlg')?.hidden) return;
      const ts = Math.floor(Date.now() / 1000);
      state.settings = { ...(state.settings ?? {}), translate_bench: JSON.stringify(rows), translate_bench_at: String(ts) };
      renderBenchRows(rows);
      $('sBenchAt').textContent = benchAtText(ts);
    });
    // 待办到点的小窗里点「去看看待办」：切到侧栏的待办视图
    window.__TAURI__?.event?.listen?.('km-open-todo', () => {
      const el = document.querySelector('[data-scope="todo_all"]');
      if (el) el.click();
    });
    // 托盘菜单里点了「提示音 / 勿扰模式」，把结果回一句到状态栏
    window.__TAURI__?.event?.listen?.('km-tray-notify', (ev) => {
      const text = String(ev.payload ?? '');
      if (text) toast(text);
    });
  } catch { /* 没有事件系统就算了 */ }
  await loadTree();
  bindListPaging();
  await loadRows();
  renderFilterChip();
  // 启动时带了 mailto:（系统点邮件链接直接拉开本程序）：页面 ready 后补一次
  try {
    const pending = await api('take_pending_mailto');
    if (pending) openMailto(String(pending)).catch(() => {});
  } catch { /* 没有这个命令就算了 */ }
  // 设过启动锁就先挡住：解锁前列表内容也不给看
  try {
    if (await api('pin_enabled')) openLock();
  } catch { /* 读不到就当没设锁 */ }
  // 启动时兜底捞一次最近半小时的验证码（正常收信走 km-codes 事件）
  try {
    const hits = await api('recent_codes', { within: 1800 });
    if (hits?.length) showCode(hits[0]);
  } catch { /* 无 */ }
  if (state.settings?.sync_on_start === '1') $('btnSync')?.click();
  // 窗口位置/大小恢复 + 自动收信节拍器
  await restoreWindowState();
  scheduleAutoSync();
  let winTimer = null;
  const bumpWin = () => {
    clearTimeout(winTimer);
    winTimer = setTimeout(() => { saveWindowState().catch(() => {}); }, 900);
  };
  window.addEventListener('resize', bumpWin);
  window.addEventListener('beforeunload', () => { saveWindowState().catch(() => {}); });
}

main().catch((e) => {
  $('list').innerHTML = `<div class="empty">启动失败：${esc(e)}</div>`;
});

/* --------------------------------------------------- 最近查看的邮件（普通版 RecentDialog 的样子） */
async function openRecent(limit = 200) {
  $('recentDlg').hidden = false;
  $('rcTip').textContent = '正在读最近查看…';
  await loadRecent(limit);
}

async function loadRecent(limit = 200) {
  $('rcList').innerHTML = '<div class="sub">正在读最近查看…</div>';
  let rows = [];
  try {
    rows = (await api('recent_viewed', { limit })) ?? [];
  } catch (e) {
    $('rcList').innerHTML = `<div class="sub">读最近查看失败：${esc(e)}</div>`;
    $('rcTip').textContent = '读失败了，稍后再试。';
    return;
  }
  $('rcTip').textContent = '查看时间 / 主题 / 发件人 / 邮箱 / 备注——双击一行跳到那封邮件。';
  if (!rows.length) {
    $('rcList').innerHTML = '<div class="sub">还没有查看记录。点开一封信之后，这里就会多一行。</div>';
    $('rcStatus').textContent = '0 条记录';
    return;
  }
  const fmt = (ts) => {
    const n = Number(ts || 0);
    if (!n) return '—';
    const d = new Date(n * 1000);
    const p = (x) => String(x).padStart(2, '0');
    return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())} ${p(d.getHours())}:${p(d.getMinutes())}`;
  };
  $('rcList').innerHTML = rows.map((r) => `
    <div class="rcrow" data-id="${r.id}">
      <span>${fmt(r.viewed_at)}</span>
      <span class="rcsub" title="${esc(r.subject)}">${esc(r.subject || '（无主题）')}</span>
      <span title="${esc(r.from_addr)}">${esc(r.from_name || r.from_addr)}</span>
      <span>${esc(r.account || '')}</span>
      <span>${esc(r.note || '')}</span>
    </div>`).join('');
  $('rcStatus').textContent = `${rows.length} 条记录 · 双击一行跳到那封邮件`;
}

/* --------------------------------------------------- 小工具：测试连接 / 链接 / 快捷键保存 */

/* 测试代理：拿这一行里填的代理，去打通这台邮箱自己的 IMAP 端口。
   只在代理这一层建隧道，不登录——能通就说明是账号/密码的问题，不通就是代理的问题。 */
async function proxyTest(proxyId, hostId, portId, hintId, btnId) {
  const hint = $(hintId);
  const btn = $(btnId);
  const px = String($(proxyId)?.value ?? '').trim();
  if (!px) {
    if (hint) hint.textContent = '先把代理地址填上，比如 http://127.0.0.1:7890';
    return;
  }
  const host = String($(hostId)?.value ?? '').trim() || 'imap.gmail.com';
  const port = Number(String($(portId)?.value ?? '').replace(/[^\d]/g, '')) || 993;
  if (btn) btn.disabled = true;
  if (hint) hint.textContent = `正在经 ${px} 连 ${host}:${port} …`;
  try {
    const msg = await api('probe_proxy', { proxy: px, host, port });
    if (hint) hint.textContent = msg;
  } catch (e) {
    if (hint) hint.textContent = `连不上：${e}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

async function acctTest() {
  const email = ($('aEmail')?.value ?? '').trim();
  const host = ($('aImapHost')?.value ?? '').trim();
  const portRaw = ($('aImapPort')?.value ?? '').replace(/[^\d]/g, '');
  const port = portRaw ? Number(portRaw) : 993;
  const pass = ($('aSecret')?.value ?? '').trim();
  const st = $('aStatus');
  // 用户名就是邮箱，界面上没有单独的字段，别再要它
  const miss = [];
  if (!email) miss.push('邮箱地址');
  if (!host) miss.push('IMAP 服务器');
  if (!pass && !state.oauthRefresh) miss.push('密码 / 授权码');
  if (miss.length) {
    if (st) st.textContent = `还差：${miss.join('、')}`;
    return;
  }
  if (!pass) {
    if (st) st.textContent = '这个账号走微软授权，用不上密码；点「保存」会真连一次验证。';
    return;
  }
  const btn = $('aTest');
  if (btn) btn.disabled = true;
  if (st) st.textContent = `正在连 ${host}:${port} …（慢的话等十几秒）`;
  try {
    const msg = await api('probe_imap', {
      email, secret: pass, imapHost: host, imapPort: port,
      proxy: $('aProxy')?.value.trim() || null,
    });
    if (st) st.textContent = msg;
  } catch (e) {
    if (st) st.textContent = `连不上：${e}`;
  } finally {
    if (btn) btn.disabled = false;
  }
}

function accEditTest() {
  const host = ($('eImapHost')?.value ?? '').trim();
  const port = ($('eImapPort')?.value ?? '').trim();
  const st = $('eStatus');
  if (!host || !port) { if (st) st.textContent = '先填 IMAP 服务器和端口'; return; }
  if (st) st.textContent = `将连接 ${host}:${port}；保存时统一验证（改密码也一样）。`;
}

function davPicked() {
  return String(state.davSel || '').trim();
}

function davUrlOf(name) {
  const base = String(state.settings?.webdav_url || '').replace(/\/+$/, '');
  const folder = String(state.settings?.webdav_folder || 'KikiMail');
  return base ? `${base}/${folder}/${encodeURIComponent(name)}` : '';
}

function davCopy() {
  const name = davPicked();
  if (!name) return toast('先在列表里选一个文件');
  const url = davUrlOf(name);
  if (!url) return toast('还没配 WebDAV 地址');
  navigator.clipboard?.writeText(url).then(() => toast('链接已复制'), () => toast(url));
}

function davOpenLink() {
  const name = davPicked();
  if (!name) return toast('先在列表里选一个文件');
  const url = davUrlOf(name);
  if (!url) return toast('还没配 WebDAV 地址');
  api('open_url', { url }).catch(() => toast(url));
}

function lkOpenPicked() {
  const url = String(state.linkSel || '').trim();
  if (!url) return toast('先选一行链接');
  api('open_url', { url }).catch(() => toast(url));
}

function lkCopyPicked() {
  const url = String(state.linkSel || '').trim();
  if (!url) return toast('先选一行链接');
  navigator.clipboard?.writeText(url).then(() => toast('链接已复制'), () => toast(url));
}

async function saveShortcuts() {
  const draft = state.keysDraft || {};
  const out = {};
  for (const [act, key] of Object.entries(draft)) {
    if (key !== undefined) out[act] = key;
  }
  try {
    await api('set_settings', { values: { keys_json: JSON.stringify(out) } });
    if ($('scStatus')) $('scStatus').textContent = '已保存。';
    toast('快捷键已保存');
  } catch (e) {
    if ($('scStatus')) $('scStatus').textContent = `保存失败：${e}`;
  }
}

/* --------------------------------------------------- 补齐弹窗按钮绑定 */
function bindExtra2() {
  const on = (id, ev, fn) => { $(id)?.addEventListener(ev, fn); };

  /* 写邮件 / 列表操作条 / 顶部胶囊 */
  // 必须 stopPropagation：document 上那个「点别处就收起菜单」的监听器排在后面，
  // 不拦住的话菜单刚弹出来就被自己这次点击关掉了（点「筛选」「收件箱▾」一闪没）
  $('chipFolder')?.addEventListener('click', (e) => { e.stopPropagation(); openChipFolderMenu(e.currentTarget); });
  $('chipFilter')?.addEventListener('click', (e) => { e.stopPropagation(); openChipFilterMenu(e.currentTarget); });

  /* 添加账户 */
  on('aCancel', 'click', () => closeAcct());
  on('aOauth2', 'click', () => startOauth());
  on('aGmailHelp', 'click', () => {
    api('open_url', { url: 'https://myaccount.google.com/apppasswords' }).catch(() => {});
    toast('已打开 Google 应用专用密码页（要先开两步验证）');
  });
  on('aGmailBtn', 'click', () => {
    api('open_url', { url: 'https://myaccount.google.com/apppasswords' }).catch(() => {});
    toast('已打开 Google 应用专用密码页（要先开两步验证）');
  });
  // 账号弹窗的 tab：账号 / 写信 / 收信 / 其他 / 授权登录
  $('aTabs')?.addEventListener('click', (e) => {
    const t = e.target.closest('.tab');
    if (t && !t.hidden) switchTab($('aTabs'), t.dataset.t);
  });
  // 邮箱一变就把服务器参数带出来：微软系才露微软登录，Gmail 才露专用密码指引
  on('aEmail', 'input', () => syncDomainHints());
  on('aEmail', 'change', () => syncDomainHints());
  ['aImapHost', 'aSmtpHost', 'aImapPort', 'aSmtpPort'].forEach((id) => {
    on(id, 'input', (e) => {
      const el = e.currentTarget;
      if (el.value.trim()) el.dataset.touched = '1';
      else { delete el.dataset.touched; syncDomainHints(); }
    });
  });
  on('aEnc', 'change', (e) => { e.currentTarget.dataset.touched = '1'; });
  on('aTest', 'click', () => acctTest());
  on('aProxyTest', 'click', () => proxyTest('aProxy', 'aImapHost', 'aImapPort', 'aProxyHint', 'aProxyTest'));

  /* 通用输入层 */

  /* 过滤规则列表 */
  on('rDone', 'click', () => closeRules());
  on('rNew', 'click', () => openRuleEditor({}));
  on('rEdit', 'click', () => {
    const r = selRule();
    if (!r) return toast('先在列表里选一条规则');
    openRuleEditor({ id: r.id, name: r.name, conditions: r.conditions, actions: r.actions, enabled: r.enabled, priority: r.priority, match_all: r.match_all, account_id: r.account_id });
  });
  on('rDelSel', 'click', async () => {
    const r = selRule();
    if (!r) return toast('先在列表里选一条规则');
    if (!(await askConfirm(`删掉规则「${r.name}」？`))) return;
    await api('delete_rule', { id: Number(r.id) });
    state.rulesSel = null;
    await loadRules();
    toast('规则已删除');
  });
  on('rUp', 'click', async () => {
    const r = selRule();
    if (!r) return toast('先在列表里选一条规则');
    await api('rule_move', { id: Number(r.id), delta: -1 });
    await loadRules();
  });
  on('rDown', 'click', async () => {
    const r = selRule();
    if (!r) return toast('先在列表里选一条规则');
    await api('rule_move', { id: Number(r.id), delta: 1 });
    await loadRules();
  });
  on('rPacks', 'click', () => openPacks());
  on('rApply', 'click', async () => {
    const list = state.rules ?? [];
    if (!list.length) return toast('还没有规则');
    $('rStatus').textContent = '正在把规则跑一遍历史邮件…';
    const hit = await api('run_rules_all', {}).catch((e) => { toast(`跑规则失败：${e}`); return 0; });
    await loadTree();
    await loadRows();
    $('rStatus').textContent = `跑完了：命中 ${hit} 封`;
    toast(`规则已应用到收件箱，命中 ${hit} 封`);
  });

  /* 规则编辑弹窗 */
  on('ruClose', 'click', () => { $('ruleDlg').hidden = true; });
  on('ruCancel', 'click', () => { $('ruleDlg').hidden = true; });
  on('ruSave', 'click', () => saveRule());
  on('ruleDlg', 'click', (e) => { if (e.target === $('ruleDlg')) $('ruleDlg').hidden = true; });

  /* 规则包 */
  on('pkOff', 'click', () => disableSelectedPack());

  /* 通讯录 / 备份 */

  /* 启动锁 */
  on('lockPin', 'keydown', (e) => { if (e.key === 'Enter') submitLock(); });

  /* 系统设置 */
  on('sCancel', 'click', () => closeSettings());
  $('sTabs')?.querySelectorAll('button').forEach((b) => b.addEventListener('click', () => showSetTab(b.dataset.tab)));
  on('sDavOpen', 'click', () => openDav());
  on('sContacts', 'click', () => openContacts());
  on('sBackup', 'click', () => openBackup());
  on('sLabels', 'click', () => openLabMgr());
  on('sTodoDir', 'click', () => openTodoDir());
  on('sPinSet2', 'click', async () => {
    const pin = $('sPinNew').value.trim();
    if (pin.length < 4) { toast('PIN 至少 4 位'); return; }
    try {
      await api('pin_set', { pin });
      $('sPinNew').value = '';
      $('sPinEdit').hidden = true;
      toast('启动锁已设置');
    } catch (e) { toast(`设置失败：${e}`); }
  });

  /* 邮箱设置（多账户） */
  on('eDone', 'click', () => { $('accEditDlg').hidden = true; });
  on('eClose', 'click', () => { $('accEditDlg').hidden = true; });
  on('eSave', 'click', () => saveAccEdit());
  on('eAddAcc', 'click', () => { $('accEditDlg').hidden = true; openAcct(); });
  document.querySelectorAll('.accsplit .tabs').forEach((bar) => {
    bar.addEventListener('click', (e) => {
      const t = e.target.closest('[data-p]');
      if (t) switchTab(bar, t.dataset.p);
    });
  });

  /* 标签管理 */
  on('labClose', 'click', () => { $('labDlg').hidden = true; });
  on('labDone', 'click', () => { $('labDlg').hidden = true; });
  on('labRename', 'click', () => labRename());
  on('labDelete', 'click', () => labDelete());
  $('labList')?.addEventListener('click', (e) => {
    const row = e.target.closest('.labrow');
    if (!row) return;
    state.labSel = row.dataset.label || '';
    $('labList').querySelectorAll('.labrow').forEach((x) => x.classList.toggle('sel', x === row));
  });

  /* 快捷键 / 关于 */
  on('scClose', 'click', () => { $('scDlg').hidden = true; });
  on('scCancel', 'click', () => { $('scDlg').hidden = true; });
  on('scReset', 'click', () => { state.keysDraft = null; renderShortcuts(); toast('已恢复默认，记得点保存'); });
  on('scSave', 'click', () => saveShortcuts());
  on('abClose', 'click', () => { $('aboutDlg').hidden = true; });

  /* 云附件 */
  on('davCopy', 'click', () => davCopy());
  on('davOpenLink', 'click', () => davOpenLink());
  on('davDown', 'click', () => { const n = davPicked(); if (n) davDownload(n); else toast('先在列表里选一个文件'); });
  on('davDel', 'click', () => { const n = davPicked(); if (n) davDelete(n); else toast('先在列表里选一个文件'); });
  on('davQuotaBtn', 'click', async () => {
    try {
      const q = await api('dav_quota');
      $('davStatus').textContent = `服务器已用 ${fmtSize(q.used)} / 共 ${fmtSize(q.total)}，可用 ${fmtSize(q.available)}`;
    } catch (e) { $('davStatus').textContent = `查空间失败：${e}`; }
  });

  /* 附件中心 */
  on('attClose', 'click', () => { $('attDlg').hidden = true; });
  on('attDone', 'click', () => { $('attDlg').hidden = true; });
  on('attSearch', 'input', () => { clearTimeout(state.attTimer); state.attTimer = setTimeout(loadAttachments, 240); });
  $('attList')?.addEventListener('click', (e) => {
    const row = e.target.closest('.attrow');
    if (!row) return;
    const btn = e.target.closest('button[data-act]');
    if (btn) attAction(btn.dataset.act, Number(row.dataset.id), Number(row.dataset.mid));
  });
  $('attList')?.addEventListener('dblclick', (e) => {
    const row = e.target.closest('.attrow');
    if (row) attAction('open', Number(row.dataset.id), Number(row.dataset.mid));
  });

  /* 最近查看 */
  on('rcClose', 'click', () => { $('recentDlg').hidden = true; });
  on('rcDone', 'click', () => { $('recentDlg').hidden = true; });
  on('rcClear', 'click', async () => {
    if (!(await askConfirm('清空「最近查看」记录？邮件本身不动。'))) return;
    const done = await api('clear_recent');
    await loadRecent();
    toast(`已清空 ${done} 条记录`);
  });
  $('rcList')?.addEventListener('dblclick', (e) => {
    const row = e.target.closest('.rcrow');
    if (!row) return;
    $('recentDlg').hidden = true;
    const id = Number(row.dataset.id);
    const hit = state.allRows.find((r) => Number(r.id) === id);
    if (hit) selectRow(hit); else openMail(id);
  });

  /* 链接安全检查 */
  on('lkClose', 'click', () => { $('linkDlg').hidden = true; });
  on('lkDone', 'click', () => { $('linkDlg').hidden = true; });
  on('lkOpen', 'click', () => lkOpenPicked());
  on('lkCopy', 'click', () => lkCopyPicked());
  $('lkList')?.addEventListener('click', (e) => {
    const row = e.target.closest('.lkrow');
    if (!row) return;
    lkPick(row);
  });

  /* 验证码气泡 */
}


const saveRuleFrom = saveRule;
/* --------------------------------------------------------- 标签管理 */
async function openLabMgr() {
  $('labDlg').hidden = false;
  $('labStatus').textContent = '';
  state.labSel = '';
  await loadLabels();
}

async function loadLabels() {
  $('labList').innerHTML = '<div class="sub">正在读标签…</div>';
  let list = [];
  try {
    list = (await api('labels_list')) ?? [];
  } catch (e) {
    $('labList').innerHTML = `<div class="sub">读标签失败：${esc(e)}</div>`;
    return;
  }
  if (!list.length) {
    $('labList').innerHTML = '<div class="sub">还没有标签。右键任意邮件 →「新建标签…」就能建一个。</div>';
    return;
  }
  if (!list.some((x) => x.label === state.labSel)) state.labSel = list[0].label;
  $('labList').innerHTML = list.map((x) => `
    <div class="labrow${x.label === state.labSel ? ' sel' : ''}" data-label="${esc(x.label)}">
      <span class="ln">${esc(x.label)}</span>
      <span class="grow"></span>
      <span class="lc">${x.count} 封</span>
    </div>`).join('');
}

async function labRename() {
  const label = state.labSel;
  if (!label) { $('labStatus').textContent = '先在上面选一个标签'; return; }
  const to = await ask(`标签「${label}」改成`, label, '新名字；改完作用到所有邮件');
  if (to === undefined) return;
  const nn = String(to).trim();
  if (!nn || nn === label) return;
  try {
    const n = await api('label_rename', { from: label, to: nn });
    state.labSel = nn;
    await loadLabels();
    await loadRows();
    $('labStatus').textContent = `「${label}」→「${nn}」，改了 ${n} 封邮件`;
  } catch (e) {
    $('labStatus').textContent = `改名失败：${e}`;
  }
}

async function labDelete() {
  const label = state.labSel;
  if (!label) { $('labStatus').textContent = '先在上面选一个标签'; return; }
  if (!(await askConfirm(`把所有邮件上的标签「${label}」都摘掉？`))) return;
  try {
    const n = await api('label_delete', { name: label });
    state.labSel = '';
    await loadLabels();
    await loadRows();
    $('labStatus').textContent = `从 ${n} 封邮件上摘掉了「${label}」`;
  } catch (e) {
    $('labStatus').textContent = `删除失败：${e}`;
  }
}

/* 标签管理里的「新建标签…」：给当前选中的邮件贴一个新标签 */
async function newLabelForPicked() {
  // 跟普通版一样：有选中就顺手贴上，没选中就只是多一枚页签
  const ids = curIds();
  const name = await ask('新建分类', '', '分类名（就是一个标签，只在本机）');
  const label = String(name ?? '').trim();
  if (!label) return;
  let n = 0;
  try {
    for (const id of ids) {
      const ex = await api('mail_extra', { id }).catch(() => null);
      const mine = String(ex?.labels || '').split(',').map((x) => x.trim()).filter(Boolean);
      if (mine.includes(label)) continue;
      mine.push(label);
      await api('set_labels', { id, labels: mine.join(',') });
      n += 1;
    }
    await loadLabels().catch(() => {});
    await refreshCats();
    if (n) await loadRows();
    toast(n ? `已新建分类「${label}」，并给 ${n} 封邮件贴上` : `已新建分类「${label}」`);
    setCategory(label);
  } catch (e) {
    toast(`新建分类失败：${e}`);
  }
}

async function labAction(act, label) {  try {
    if (act === 'rename') {
      const to = await ask(`标签「${label}」改成`, label, '留空等于删掉这个标签');
      if (to === undefined) return;
      const n = await api('label_rename', { from: label, to: String(to).trim() });
      await loadLabels();
      await loadRows();
      $('labStatus').textContent = `已改 ${n} 封邮件上的标签`;
    } else if (act === 'del') {
      if (!(await askConfirm(`把「${label}」这个标签从所有邮件上摘掉？邮件本身不动。`))) return;
      const n = await api('label_delete', { name: label });
      await loadLabels();
      await loadRows();
      $('labStatus').textContent = `已从 ${n} 封邮件上摘掉`;
    }
  } catch (e) {
    $('labStatus').textContent = `操作失败：${e}`;
  }
}

/* --------------------------------------------------------- 帮助 / 关于 */
/* 快捷键说明：前面那几条读当前设置（用户改过就显示改后的），单键动作固定 */
function shortcutRows() {
  const custom = customKeys();
  const rows = KEYACTIONS.map((a) => [a.label, String(custom[a.id] || a.def).replace(/\+/g, ' + ')]);
  return rows.concat([
    ['下一封 / 上一封', '↓ / ↑ 或 J / K'],
    ['标为已读 / 未读', 'M / Shift + M'],
    ['加星标', 'S'],
    ['删除', 'Delete'],
    ['多选', 'Ctrl 点行；Shift 点选一段'],
    ['改键位', '设置 → 快捷键'],
  ]);
}

const SEARCH_SYNTAX = [
  ['from:某人', '发件人里含这个名字'],
  ['to:me@x.com', '收件人里含这个地址'],
  ['subject:关键字', '主题里含这个词'],
  ['has:attachment', '只看带附件的'],
  ['is:unread / is:read', '未读 / 已读'],
  ['is:flagged', '只看红旗'],
  ['label:账单', '带这个标签的'],
  ['before:2026-01-01 / after:2026-06-01', '按日期卡范围'],
  ['body:续费', '正文里含这个词'],
  ['上面几条用空格连起来', '就是「并且」'],
];

function openHelp(kind) {
  if (kind === 'keys') openShortcuts();
  else openAbout();
}

/* 快捷键与搜索语法（普通版 ShortcutsDialog）：点按键格直接录新组合，Backspace 清空，
   保存时整份 keys_json 写回 settings；冲突就在提示行里点名。 */
function openShortcuts() {
  state.keysDraft = { ...customKeys() };
  state.keySel = null;
  renderShortcuts();
  $('scDlg').hidden = false;
}

function renderShortcuts() {
  const draft = state.keysDraft || {};
  const keyRows = [...KEYACTIONS].sort((a, b) => String(a.label).localeCompare(String(b.label), 'zh'));
  $('scKeyList').innerHTML = keyRows.map((a) => {
    const k = draft[a.id] ?? a.def;
    const sel = state.keySel === a.id;
    return `<div class="scrow" data-key="${a.id}">
      <span class="scact">${esc(a.label)}</span>
      <span class="scell${sel ? ' rec' : ''}" data-key="${a.id}">${esc(sel ? '按下新组合…' : String(k).replace(/\+/g, ' + '))}</span>
    </div>`;
  }).join('');
  $('scSynList').innerHTML = SEARCH_SYNTAX.map(([k, v]) => `<div class="scrow"><code>${esc(k)}</code><span class="scell2">${esc(v)}</span></div>`).join('');
  // 冲突：同一个组合被两个动作占用，普通版也是这么提示的（⚠ 快捷键 F5 被多个动作占用：…）
  const byCombo = new Map();
  for (const a of KEYACTIONS) {
    const k = String(draft[a.id] ?? a.def).trim();
    if (!k) continue;
    const low = k.toLowerCase();
    if (!byCombo.has(low)) byCombo.set(low, { key: k, names: [] });
    byCombo.get(low).names.push(a.label);
  }
  const clash = [...byCombo.values()].filter((g) => g.names.length > 1);
  const warn = $('scWarn');
  if (clash.length) {
    warn.hidden = false;
    warn.textContent = clash
      .map((g) => `⚠ 快捷键 ${g.key} 被多个动作占用：${g.names.join('、')}（保存前先改掉）`)
      .join('　');
  } else {
    warn.hidden = true;
  }
}

function pickKey(e) {
  e.preventDefault();
  e.stopPropagation();
  const id = state.keySel;
  if (!id) return;
  if (e.key === 'Escape') { state.keySel = null; renderShortcuts(); return; }
  if (e.key === 'Backspace') {
    // 清空 = 回到默认
    delete state.keysDraft[id];
    const act = KEYACTIONS.find((a) => a.id === id);
    if (act) state.keysDraft[id] = act.def;
    state.keySel = null;
    renderShortcuts();
    return;
  }
  const combo = keyCombo(e);
  if (!combo) return;
  state.keysDraft[id] = combo;
  state.keySel = null;
  renderShortcuts();
}

async function openAbout() {
  // 版本号只认后端 app_version（来自 Cargo.toml），前端不写死：
  // 以前这里读的是 index.html 里硬编码的 "RS 1.3.17"，程序已经是 1.3.19，
  // 关于页却一直报 1.3.17，看着像自启跑的是旧版。
  let v = '';
  try { v = String((await api('app_version')) || '').trim(); } catch { v = ''; }
  if (!v) v = String($('ver').textContent || '').replace(/^RS\s*/, '').trim();
  $('abVer').textContent = `版本 ${v || '—'}（Tauri 2 + 纯 Rust）`;
  $('aboutDlg').hidden = false;
}

/* --------------------------------------------------------- 待办到点提醒 */
async function checkDueTodos() {
  if (state.settings?.todo_remind === '0') return;
  let list = [];
  try {
    list = (await api('due_todos', { within: 60, limit: 20 })) ?? [];
  } catch { return; }
  const fresh = list.filter((t) => !state.todoNotified.has(Number(t.id)));
  if (!fresh.length) return;
  fresh.forEach((t) => state.todoNotified.add(Number(t.id)));
  // 用程序自己的右下角小窗（跟新邮件同一套配色和按钮），不用 Windows 系统通知：
  // 系统通知会把标题挂成宿主进程名（这台机器上显示成「Windows PowerShell」），图标样式都不归程序管
  const items = fresh.slice(0, 3).map((t) => ({
    id: Number(t.id),
    who: '待办',
    subject: (t.subject || '（无主题）').slice(0, 80),
    code: '',
  }));
  try {
    await api('toast_todo', { items });
  } catch { /* 小窗弹不出来就只留下面这句话 */ }
  toast(`待办到点：${fresh.length} 项`);
}

/* ------------------------------------------------------- 账户 / 文件夹管理 */

/* 侧栏账号行上右键：收这个账号、编辑、新建文件夹、删账号 */
function openAccountMenu(ev, accId) {
  const acc = state.accounts.find((a) => Number(a.id) === Number(accId));
  if (!acc) return;
  const inbox = state.folders.find((f) => Number(f.account_id) === Number(accId) && f.role === 'inbox');
  const pinned = Number(acc.pinned) === 1;
  const syncInbox = async () => {
    if (!inbox) return toast('这个账号没有收件箱');
    toast('正在收取…');
    try {
      const r = await api('sync_folder', { folderId: Number(inbox.id) });
      await loadTree();
      if (state.scope.id) await loadRows();
      toast(r || '收完了');
    } catch (e) { toast(`收取失败：${e}`); }
  };
  // 顺序和旁边文案都照普通版的账户右键来
  showCtxMenu(ev, [
    ['收新邮件', syncInbox],
    ['收取历史邮件…', async () => {
      if (!inbox) return toast('这个账号没有收件箱');
      const v = await ask('拉多少历史', String(acc.sync_days ?? 30), '写天数，比如 365（只往回收，不会删信）');
      if (v === undefined) return;
      const days = Number(String(v).trim());
      if (!days || days < 1) return toast('天数写得不对');
      try {
        await api('account_update', {
          id: Number(acc.id),
          displayName: acc.display_name || acc.email,
          color: acc.color || '#2f6fed',
          signature: acc.signature || '',
          syncDays: days,
        });
        toast(`已设为回 ${days} 天，正在收取…`);
        await syncInbox();
      } catch (e) { toast(`收取失败：${e}`); }
    }],
    ['把本地删除同步到服务器…', () => pushDeletesNow()],
    '-',
    [`${pinned ? '✓ ' : ''}设为常用（收件箱进「常用收件箱」）`, async () => {
      try {
        await api('set_account_pinned', { id: Number(acc.id), pinned: !pinned });
        acc.pinned = pinned ? 0 : 1;
        renderSidebar();
        if (state.scope.kind === 'view' && String(state.scope.id) === 'inbox_all') await loadRows();
        toast(pinned ? '已取消常用' : '已设为常用');
      } catch (e) { toast(`没设上：${e}`); }
    }],
    '-',
    ['复制邮箱地址', async () => {
      try { await navigator.clipboard.writeText(acc.email); toast('邮箱地址已复制'); }
      catch { toast('复制没成功，手动选一下'); }
    }],
    ['修改备注名…', async () => {
      const v = await ask('这个账号叫什么', acc.display_name && acc.display_name !== acc.email ? acc.display_name : '', '随便起个名，比如「工作 · 主号」。留空＝跟邮箱地址一样');
      if (v === undefined) return;
      try {
        await api('account_update', {
          id: Number(acc.id),
          displayName: String(v).trim() || acc.email,
          color: acc.color || '#2f6fed',
          signature: acc.signature || '',
          syncDays: Number(acc.sync_days ?? 30),
        });
        await loadTree();
        toast('备注名已改');
      } catch (e) { toast(`改名失败：${e}`); }
    }],
    '-',
    ['上移', () => moveAccount(Number(acc.id), -1)],
    ['下移', () => moveAccount(Number(acc.id), 1)],
    ['（也可以直接拖动邮箱名排序）', null],
    '-',
    ['新建文件夹…', () => newFolder(Number(acc.id))],
    ['邮件批量删除…', async () => {
      const rows = (await api('messages', { folderId: Number(inbox?.id ?? 0), limit: 500 })) ?? [];
      const seenOnly = await pick(`删哪些（收件箱 ${rows.length} 封）`, [
        ['只删已读的', 'read'],
        ['删 30 天以前的', 'old30'],
        ['整个收件箱全删', 'all'],
      ]);
      if (!seenOnly) return;
      let ids = rows.map((r) => Number(r.id));
      if (seenOnly === 'read') ids = rows.filter((r) => r.seen).map((r) => Number(r.id));
      if (seenOnly === 'old30') {
        const cut = Math.floor(Date.now() / 1000) - 30 * 86400;
        ids = rows.filter((r) => Number(r.date_ts) < cut).map((r) => Number(r.id));
      }
      if (!ids.length) return toast('没有符合条件的邮件');
      if (!(await askConfirm(`确认删除 ${ids.length} 封？本地删掉，服务器上的不动。`))) return;
      await api('delete_messages', { ids });
      await loadTree(); await loadRows();
      toast(`已删除 ${ids.length} 封`);
    }],
    '-',
    ['这个邮箱的设置…', () => openAccEdit(Number(acc.id))],
    ['删除这个账户…', async () => {
      if (!(await askConfirm(`删除账号「${acc.email}」？\n这个账号在本地收下来的邮件、文件夹、附件都会一起清掉，服务器上的邮件不动。`))) return;
      try {
        const n = await api('account_delete', { id: Number(acc.id) });
        state.current = null;
        state.openAcc = null;
        await loadTree();
        await loadRows();
        toast(`账号已删除（连 ${n} 封本地邮件一起清了）`);
      } catch (e) { toast(`删除失败：${e}`); }
    }],
  ], acc.email);
}

/* 账号上下移动：写进 settings 的 account_order，下次启动还是这个顺序 */
async function moveAccount(id, dir) {
  const order = state.accounts.map((a) => Number(a.id));
  const i = order.indexOf(Number(id));
  const j = i + dir;
  if (i < 0 || j < 0 || j >= order.length) return;
  const tmp = order[i];
  order[i] = order[j];
  order[j] = tmp;
  try {
    await api('set_account_order', { ids: order });
    await loadTree();
    toast('顺序已保存');
  } catch (e) { toast(`改顺序失败：${e}`); }
}

/* 侧栏文件夹行上右键：收这个夹、全标已读、本机隐藏、删文件夹 */
function openFolderMenu(ev, fid) {
  const f = state.folders.find((x) => Number(x.id) === Number(fid));
  if (!f) return;
  const sys = ['inbox', 'sent', 'drafts', 'trash', 'junk'].includes(f.role);
  const notifyOff = String(state.settings?.notify_off ?? '').split(',').filter(Boolean).map(Number);
  const muted = notifyOff.includes(Number(fid));
  const markAllRead = async () => {
    const rows = (await api('messages', { folderId: Number(fid), limit: 500 })) ?? [];
    if (!rows.length) return toast('这个文件夹里没有邮件');
    await api('mark_seen', { ids: rows.map((r) => Number(r.id)), seen: true });
    await loadTree();
    if (state.scope.kind === 'folder' && Number(state.scope.id) === Number(fid)) await loadRows();
    toast(`已标已读 ${rows.length} 封`);
  };
  const mkChild = async () => {
    const sub = await ask('子文件夹叫什么', '', `会建在「${f.display || f.name}」下面（服务器上也一样）`);
    const name = String(sub ?? '').trim();
    if (!name) return;
    try {
      const full = `${f.name}/${name}`;
      const id = await api('folder_create', { accountId: Number(f.account_id), name: full, display: name });
      await loadTree();
      selectFolder(Number(id));
      toast(`已建好「${name}」`);
    } catch (e) { toast(`建不了：${e}`); }
  };
  const mkSibling = async () => {
    const nm = await ask('文件夹叫什么', '', '跟当前这个文件夹平级（建在账户最上层）');
    const name = String(nm ?? '').trim();
    if (!name) return;
    try {
      const id = await api('folder_create', { accountId: Number(f.account_id), name, display: name });
      await loadTree();
      selectFolder(Number(id));
      toast(`已建好「${name}」`);
    } catch (e) { toast(`建不了：${e}`); }
  };
  const toggleNotify = async () => {
    const next = muted ? notifyOff.filter((x) => x !== Number(fid)) : [...notifyOff, Number(fid)];
    const list = next.join(',');
    try {
      await api('set_settings', { values: { notify_off: list } });
      state.settings = { ...(state.settings ?? {}), notify_off: list };
      toast(muted ? '这个文件夹的新邮件会提醒了' : '这个文件夹的新邮件不再提醒');
    } catch (e) { toast(`没改上：${e}`); }
  };
  const batchDelete = async () => {
    const rows = (await api('messages', { folderId: Number(fid), limit: 500 })) ?? [];
    if (!rows.length) return toast('这个文件夹里没有邮件');
    const how = await pick(`删哪些（这里 ${rows.length} 封）`, [
      ['只删已读的', 'read'],
      ['删 30 天以前的', 'old30'],
      ['全部删掉', 'all'],
    ]);
    if (!how) return;
    let ids = rows.map((r) => Number(r.id));
    if (how === 'read') ids = rows.filter((r) => r.seen).map((r) => Number(r.id));
    if (how === 'old30') {
      const cut = Math.floor(Date.now() / 1000) - 30 * 86400;
      ids = rows.filter((r) => Number(r.date_ts) < cut).map((r) => Number(r.id));
    }
    if (!ids.length) return toast('没有符合条件的邮件');
    if (!(await askConfirm(`确认删除 ${ids.length} 封？本地删掉，服务器上的不动（工具 → 把本地删除同步到服务器 才会推上去）。`))) return;
    await api('delete_messages', { ids });
    await loadTree();
    if (state.scope.kind === 'folder' && Number(state.scope.id) === Number(fid)) await loadRows();
    toast(`已删除 ${ids.length} 封`);
  };
  const runRules = async () => {
    // 走 run_rules_all：整批在 Rust 里跑完再回话，比逐封 invoke 快一个量级
    const hits = await api('run_rules_all', { folderId: Number(fid) }).catch((e) => { toast(`跑规则失败：${e}`); return 0; });
    await loadTree();
    if (state.scope.kind === 'folder' && Number(state.scope.id) === Number(fid)) await loadRows();
    toast(hits ? `规则命中 ${hits} 封` : '这一批没有命中任何规则');
  };
  const del = async () => {
    if (!(await askConfirm(`删除文件夹「${f.display || f.name}」？\n服务器上的这个目录和里面的邮件都会被删掉。`))) return;
    try {
      const n = await api('folder_delete', { folderId: Number(fid) });
      if (state.scope.kind === 'folder' && Number(state.scope.id) === Number(fid)) { state.scope = { kind: 'view', id: 'inbox_all' }; }
      await loadTree();
      await loadRows();
      toast(`文件夹已删除（本地连带 ${n} 封邮件）`);
    } catch (e) { toast(`删除失败：${e}`); }
  };
  const renameFolder = async () => {
    const leaf = String(f.display || f.name).split('/').pop();
    const nm = await ask('文件夹改个名', leaf, '服务器上的目录名一起改，子文件夹跟着走');
    const clean = String(nm ?? '').trim();
    if (!clean || clean === leaf) return;
    try {
      const shown = await api('folder_rename', { folderId: Number(fid), newName: clean });
      await loadTree();
      await loadRows();
      toast(`已改名「${shown}」`);
    } catch (e) { toast(`改名失败：${e}`); }
  };
  // 顺序照普通版文件夹右键：全标已读 → 新建/子文件夹 → 新邮件提醒 → 批量删除 → 设规则/执行规则 → 删除/隐藏
  showCtxMenu(ev, [
    ['全标已读', markAllRead],
    '-',
    ['新建文件夹…', mkSibling],
    ['在这个文件夹下新建子文件夹…', mkChild],
    '-',
    [`${muted ? '' : '✓ '}新邮件提醒`, toggleNotify],
    '-',
    ['邮件批量删除…', batchDelete],
    '-',
    ['设置自动分类规则…', () => openRules()],
    ['执行自动分类规则', runRules],
    '-',
    ...(sys ? [] : [['给这个文件夹改个名…', renameFolder]]),
    ...(sys ? [] : [['删除这个文件夹…', del, 'danger']]),
    ['只在本机隐藏（不动服务器）', () => hideFolders([Number(fid)])],
  ], f.display || f.name);
}

/* 标签行右键：改名 / 删除 / 把这个标签下的邮件移动或标已读 / 整批推到服务器 */
function openLabelMenu(ev, name, accId) {
  const rowsOf = async () =>
    (await api('search', { q: `label:${name} acc:${Number(accId)}`, limit: 500 })) ?? [];
  const markRead = async () => {
    const rows = await rowsOf();
    if (!rows.length) return toast('这个标签下没有邮件');
    await api('mark_seen', { ids: rows.map((r) => Number(r.id)), seen: true });
    await loadTree();
    if (state.scope.kind === 'label') await loadRows();
    toast(`已标已读 ${rows.length} 封`);
  };
  const moveTo = async () => {
    const rows = await rowsOf();
    if (!rows.length) return toast('这个标签下没有邮件');
    const items = state.folders
      .filter((f) => Number(f.account_id) === Number(accId))
      .map((f) => [f.display || f.name, Number(f.id)]);
    const fid = await pick(`把「${name}」下 ${rows.length} 封移到`, items);
    if (!fid) return;
    await api('move_messages', { ids: rows.map((r) => Number(r.id)), folderId: Number(fid) });
    await loadTree();
    await loadRows();
    toast('已移动');
  };
  const renameLabel = async () => {
    const to = await ask(`「${name}」改成什么`, name, '本地和服务器一起改');
    const clean = String(to ?? '').trim();
    if (!clean || clean === name) return;
    try {
      await api('label_rename', { from: name, to: clean });
      if (state.scope.kind === 'label' && state.scope.id === name) state.scope = { ...state.scope, id: clean };
      await loadTree();
      await loadRows();
      toast(`已改名为「${clean}」`);
    } catch (e) { toast(`改名失败：${e}`); }
  };
  const dropLabel = async () => {
    if (!(await askConfirm(`删除标签「${name}」？\n邮件本身不动，服务器上也会一起摘掉。`))) return;
    try {
      await api('label_delete', { name });
      if (state.scope.kind === 'label' && state.scope.id === name) state.scope = { kind: 'view', id: 'inbox_all' };
      await loadTree();
      await loadRows();
      toast('标签已删除');
    } catch (e) { toast(`删除失败：${e}`); }
  };
  const pushAll = async () => {
    try {
      const n = await api('labels_sync', { accountId: Number(accId) });
      toast(n ? `正在把这个邮箱 ${n} 封的标签推到服务器…` : '这个邮箱还没有标签');
    } catch (e) { toast(`同步失败：${e}`); }
  };
  showCtxMenu(ev, [
    ['只看这个标签的邮件', () => {
      state.scope = { kind: 'label', id: name, acc: Number(accId) };
      state.current = null;
      renderSidebar();
      loadRows();
    }],
    '-',
    ['把这个标签的邮件全标已读', markRead],
    ['把这个标签的邮件移动到…', moveTo],
    '-',
    ['标签改名…（本地+服务器）', renameLabel],
    ['删除这个标签…（本地+服务器）', dropLabel, 'danger'],
    '-',
    ['把这个邮箱的标签全推到服务器', pushAll],
  ], name);
}

/* 三级分组行（我的文件夹 / 标签）右键 */
function openGrpMenu(ev, key) {
  const [kind, accId] = String(key).split(':');
  if (kind === 'mf') {
    showCtxMenu(ev, [['新建文件夹…', () => newFolder(Number(accId))]], '我的文件夹');
    return;
  }
  showCtxMenu(ev, [
    ['新建标签…', () => (window.km?.openLabMgr ? window.km.openLabMgr() : toast('去 工具 → 标签管理 里新建'))],
    ['把本地标签同步到服务器',
      async () => {
        try {
          const n = await api('labels_sync', { accountId: Number(accId) });
          toast(n ? `正在推 ${n} 封的标签…` : '这个邮箱还没有标签');
        } catch (e) { toast(`同步失败：${e}`); }
      }],
  ], '标签');
}

/* 隐藏文件夹：只是界面不显示，写进 settings 的 hidden_folders */
async function hideFolders(ids) {
  const cur = hiddenFolders();
  ids.forEach((id) => cur.add(Number(id)));
  const list = [...cur].join(',');
  try {
    await api('set_settings', { values: { hidden_folders: list } });
    state.settings = { ...(state.settings ?? {}), hidden_folders: list };
    await loadTree();
    toast('已在本机隐藏（工具 → 恢复隐藏文件夹 能找回）');
  } catch (e) { toast(`隐藏失败：${e}`); }
}

/* 恢复隐藏文件夹：把隐藏清单列出来，点哪个恢复哪个 */
async function restoreHiddenFolders() {
  const cur = hiddenFolders();
  if (!cur.size) return toast('现在没有被隐藏的文件夹');
  const items = [...cur].map((id) => {
    const f = state.folders.find((x) => Number(x.id) === Number(id));
    const acc = state.accounts.find((a) => Number(a.id) === Number(f?.account_id));
    return [`${f ? (f.display || f.name) : `（已不存在 #${id}）`} · ${acc?.email ?? ''}`, Number(id)];
  });
  const pickId = await pick('恢复哪个文件夹', items);
  if (pickId === undefined) return;
  cur.delete(Number(pickId));
  const list = [...cur].join(',');
  try {
    await api('set_settings', { values: { hidden_folders: list } });
    state.settings = { ...(state.settings ?? {}), hidden_folders: list };
    await loadTree();
    toast('已恢复');
  } catch (e) { toast(`恢复失败：${e}`); }
}

/* 新建文件夹：名字用输入框，服务器建成功才落本地 */
async function newFolder(accId) {
  const name = await ask('新建文件夹', '', '写个名字就行，比如「项目 A」');
  const clean = String(name ?? '').trim();
  if (!clean) return;
  toast('正在服务器上建目录…');
  try {
    await api('folder_create', { accountId: Number(accId), name: clean });
    await loadTree();
    toast(`已新建「${clean}」`);
  } catch (e) { toast(`新建失败：${e}`); }
}

/* 编辑账户：显示名 / 颜色 / 签名 / 同步天数 */
let editAccId = null;

/* ------------------------------------------------------------ 签名编辑器 */
/* 签名沿用账户 signature 那一列：带标签就当富文本，纯文字就当纯文本（跟普通版一个口径，
   老数据照旧能显示）。这里把「可视化编辑」的那一排按钮接上 execCommand。 */
function signToHtml(s) {
  const t = String(s || '');
  if (!t.trim()) return '';
  if (/<\/?[a-z][\s\S]*>/i.test(t)) return t;
  return t.split(/\n/).map((x) => esc(x)).join('<br>');
}

function signPlain(s) {
  return String(s || '')
    .replace(/<br\s*\/?>/gi, '\n')
    .replace(/<\/(p|div)>/gi, '\n')
    .replace(/<[^>]+>/g, '')
    .replace(/&nbsp;/g, ' ')
    .replace(/&amp;/g, '&')
    .replace(/&lt;/g, '<')
    .replace(/&gt;/g, '>')
    .replace(/&quot;/g, '"')
    .replace(/\n{3,}/g, '\n\n')
    .trim();
}

function signFromEditor() {
  const el = $('eSign');
  if (!el) return '';
  const html = String(el.innerHTML || '').trim();
  if (!html || html === '<br>' || !el.textContent.trim()) return '';
  // 一个标签都没有就当纯文本存（老签名、只打几行字的都走这条）
  if (!/<[a-z/][\s\S]*>/i.test(html)) return el.textContent.trim();
  return html;
}

function bindSignTools() {
  const box = $('eSign')?.parentElement;
  if (!box || box.dataset.bound) return;
  box.dataset.bound = '1';
  // 点工具条别把编辑区的选区抢走，否则 execCommand 作用不到正文上
  box.querySelector('.signtools')?.addEventListener('mousedown', (e) => {
    if (e.target.closest('button')) e.preventDefault();
  });
  box.querySelectorAll('.signtools [data-cmd]').forEach((b) => {
    b.addEventListener('click', () => {
      $('eSign').focus();
      document.execCommand(b.dataset.cmd, false, null);
    });
  });
  $('eSignSize')?.addEventListener('change', (e) => {
    $('eSign').focus();
    document.execCommand('fontSize', false, e.target.value);
  });
  $('eSignColor')?.addEventListener('input', (e) => {
    $('eSign').focus();
    document.execCommand('foreColor', false, e.target.value);
  });
  $('eSignLink')?.addEventListener('click', async () => {
    const url = await ask('链接地址', 'https://', '选中要加链接的文字，再插地址');
    if (!url) return;
    $('eSign').focus();
    document.execCommand('createLink', false, url);
  });
  $('eSignClear')?.addEventListener('click', () => {
    $('eSign').focus();
    document.execCommand('removeFormat', false, null);
    document.execCommand('unlink', false, null);
  });
}

/* 写信正文的富文本工具条（普通版写信窗口也能加粗 / 改字号 / 插链接） */
function bindComposeTools() {
  const box = document.querySelector('.cbodybox');
  if (!box || box.dataset.bound) return;
  box.dataset.bound = '1';
  box.querySelector('.signtools')?.addEventListener('mousedown', (e) => {
    if (e.target.closest('button')) e.preventDefault();
  });
  box.querySelectorAll('.signtools [data-cmd]').forEach((b) => {
    b.addEventListener('click', () => {
      $('cBody').focus();
      document.execCommand(b.dataset.cmd, false, null);
    });
  });
  $('cSize')?.addEventListener('change', (e) => {
    $('cBody').focus();
    document.execCommand('fontSize', false, e.target.value);
  });
  $('cColor')?.addEventListener('input', (e) => {
    $('cBody').focus();
    document.execCommand('foreColor', false, e.target.value);
  });
  $('cLink')?.addEventListener('click', async () => {
    const url = await ask('链接地址', 'https://', '选中要加链接的文字，再插地址');
    if (!url) return;
    $('cBody').focus();
    document.execCommand('createLink', false, url);
  });
  $('cClearFmt')?.addEventListener('click', () => {
    $('cBody').focus();
    document.execCommand('removeFormat', false, null);
    document.execCommand('unlink', false, null);
  });
}

/* 邮箱设置 → 聚合 tab：这个账户的聚合规则清单。
   规则按**组**摆：同一组（「中国石化」这组里还挂着安徽石化之类）框在一起，
   组头能改名、能看这一组命中多少封，组里的每条关键词仍然单独上移/下移/删除/移出组。
   规则还没保存前也先在界面上看得到，点「保存」才落库。 */
/* 规则种类的说法（界面上到处在用，收一处） */
function aggKindLabel(rule) {
  return rule.kind === 'subject' ? '主题包含'
    : (rule.kind === 'any' ? '发件人或主题包含' : '发件人包含');
}

function renderAggRules(accId) {
  const box = $('eAggList');
  if (!box) return;
  const rules = aggRulesOf(accId);
  fillAggGroupSelect(accId);
  box.innerHTML = '';
  if (!rules.length) {
    box.innerHTML = '<div class="sub" style="padding:4px 2px">还没配规则：下面填个关键词加一条，命中的邮件在聚合视图里会收成一组。</div>';
    return;
  }
  // 按组归拢：组的先后按规则顺序，组内保持原来的上下顺序
  const groups = [];
  const byName = new Map();
  rules.forEach((rule, i) => {
    const name = ruleGroupOf(rule);
    if (!byName.has(name)) {
      const g = { name, items: [] };
      byName.set(name, g);
      groups.push(g);
    }
    byName.get(name).items.push({ rule, i });
  });
  // 组多的时候靠搜索找：搜组名，也搜组里任意一条关键词
  const q = String(state._aggQ || '').trim().toLowerCase();
  const shown = q
    ? groups.filter((g) => g.name.toLowerCase().includes(q)
      || g.items.some((x) => String(x.rule.kw).toLowerCase().includes(q)))
    : groups;
  if (!shown.length) {
    box.innerHTML = `<div class="sub" style="padding:4px 2px">没有匹配「${esc(state._aggQ)}」的组或关键词</div>`;
    return;
  }
  state._aggOpen = state._aggOpen || new Set();
  for (const g of shown) {
    const multi = g.items.length > 1;
    const open = multi && state._aggOpen.has(g.name);
    const wrap = document.createElement('div');
    wrap.className = `agggroup${multi ? ' multi' : ''}${open ? ' open' : ''}`;
    wrap.dataset.gname = g.name;
    const line = document.createElement('div');
    line.className = 'gline';
    line.innerHTML = `<button class="iconbtn tri" title="${multi ? (open ? '收起这组的关键词' : '展开这组的关键词') : '只有一条关键词'}">${multi ? (open ? '▾' : '▸') : '·'}</button>`
      + `<span class="gname" title="${esc(g.name)}">${esc(g.name)}</span>`
      + (multi
        ? `<span class="sub">${g.items.length} 条</span>`
        : `<span class="sub">${aggKindLabel(g.items[0].rule)}</span>`)
      + '<span class="sub gcount" title="这一组在库里命中多少封">…</span>'
      + '<span class="grow"></span>'
      + '<button class="iconbtn gedit" title="改这个组的名字">✎</button>'
      + '<button class="iconbtn gmerge" title="把整组并进另一个组">⇥</button>';
    const tri = line.querySelector('.tri');
    tri.disabled = !multi;
    tri.addEventListener('click', () => {
      if (!multi) return;
      if (state._aggOpen.has(g.name)) state._aggOpen.delete(g.name);
      else state._aggOpen.add(g.name);
      renderAggRules(accId);
    });
    line.querySelector('.gedit').addEventListener('click', () => renameAggGroup(accId, g.name));
    line.querySelector('.gmerge').addEventListener('click', () => mergeAggGroup(accId, g.name));
    wrap.appendChild(line);
    // 多条才把组里的关键词摊开；一条的组这一行本身就写清了
    if (multi && open) {
      const body = document.createElement('div');
      body.className = 'gbody';
      for (const { rule, i } of g.items) {
        const row = document.createElement('div');
        row.className = 'aggrow';
        row.innerHTML = `<span class="k">${aggKindLabel(rule)} <b>“${esc(rule.kw)}”</b></span>`
          + '<button class="iconbtn" title="上移">↑</button>'
          + '<button class="iconbtn" title="下移">↓</button>'
          + (rule.group ? '<button class="iconbtn" title="从这组里移出，自成一组">↗</button>' : '')
          + '<button class="iconbtn" title="删除这条">✕</button>';
        const btns = [...row.querySelectorAll('button')];
        const [up, down] = btns;
        up.disabled = i === 0;
        down.disabled = i === rules.length - 1;
        up.addEventListener('click', () => {
          const a = rules.slice();
          [a[i - 1], a[i]] = [a[i], a[i - 1]];
          persistAggRules(accId, a);
        });
        down.addEventListener('click', () => {
          const a = rules.slice();
          [a[i], a[i + 1]] = [a[i + 1], a[i]];
          persistAggRules(accId, a);
        });
        if (rule.group) {
          btns[2].addEventListener('click', () => {
            const a = rules.slice();
            const { group, ...rest } = a[i];      // eslint-disable-line no-unused-vars
            a[i] = rest;
            persistAggRules(accId, a);
          });
        }
        btns[btns.length - 1].addEventListener('click', () => persistAggRules(accId, rules.filter((_, j) => j !== i)));
        body.appendChild(row);
      }
      wrap.appendChild(body);
    }
    box.appendChild(wrap);
  }
  // 命中封数一次算全（几十上百组也只走一次 IPC），回来再填
  aggCountsFor(accId, shown).then((nums) => {
    [...box.querySelectorAll('.agggroup')].forEach((el) => {
      const idx = shown.findIndex((g) => g.name === el.dataset.gname);
      const c = el.querySelector('.gcount');
      if (c && idx >= 0 && nums[idx] != null) c.textContent = `共 ${nums[idx]} 封`;
    });
  });
}

/* 这些组在库里各命中多少封（组内多关键词按邮件去重）。同账户同规则集 60 秒内只算一次 */
async function aggCountsFor(accId, groups) {
  const sig = groups.map((g) => aggRulesSig(g.items.map((x) => x.rule))).join('#');
  state._aggCnt = state._aggCnt || new Map();
  const c = state._aggCnt.get(String(accId));
  if (c && c.sig === sig && Date.now() - c.at < 60000) return c.nums;
  try {
    const nums = (await api('agg_counts', {
      accountId: Number(accId) || null,
      folderId: null,
      groups: groups.map((g) => g.items.map((x) => ({ kind: x.rule.kind, kw: x.rule.kw }))),
    })) ?? [];
    state._aggCnt.set(String(accId), { sig, at: Date.now(), nums });
    return nums;
  } catch { return []; }
}

/* 改组名：把组里每条规则的 group 一起改名（没写 group 的老规则顺带补上，组才立得住） */
async function renameAggGroup(accId, oldName) {
  const v = await ask('聚合组的名字', oldName, '同一个名字的关键词在聚合视图里并成一行');
  if (v === undefined) return;
  const name = String(v).trim();
  if (!name || name === oldName) return;
  const rules = aggRulesOf(accId).map((r) => (ruleGroupOf(r) === oldName ? { ...r, group: name } : r));
  persistAggRules(accId, rules);
}

/* 把整组并进另一个组：两组的关键词挂到同一个组名下，列表上就只剩一组 */
async function mergeAggGroup(accId, fromName) {
  const others = aggGroupsOf(accId).map((x) => x.name).filter((n) => n !== fromName);
  if (!others.length) {
    toast('这个邮箱还没有别的组可以并');
    return;
  }
  const t = await pick(`把「${fromName}」并进哪一组`, others.map((n) => [n, n]),
    { grid: true, search: true, searchHint: '搜组名' });
  if (!t || t === fromName) return;
  const rules = aggRulesOf(accId).map((r) => (ruleGroupOf(r) === fromName ? { ...r, group: t } : r));
  persistAggRules(accId, rules);
  toast(`「${fromName}」已经并进「${t}」`);
}

/* 「添加规则」那行的组下拉：默认自成一组，也可以直接并进已有组 */
function fillAggGroupSelect(accId) {
  const sel = $('eAggGroup');
  if (!sel) return;
  const keep = sel.value;
  sel.innerHTML = '<option value="">自成一组</option>'
    + aggGroupsOf(accId).map((g) => `<option value="${esc(g.name)}" title="并进「${esc(g.name)}」这组">并进「${esc(g.name)}」</option>`).join('');
  if ([...sel.options].some((o) => o.value === keep)) sel.value = keep;
}

/* 改规则：先写进内存里的 settings 值（界面上立刻反映），保存账户时才真正落库 */
function persistAggRules(accId, rules) {
  state.settings = state.settings || {};
  state.settings[`agg_rules.${accId}`] = JSON.stringify(rules);
  state._aggCache?.delete(String(accId));
  renderAggRules(accId);
  renderList();
  if ($('eAggHint')) $('eAggHint').textContent = `当前 ${rules.length} 条关键词、${aggGroupsOf(accId).length} 组；点「保存」后生效。`;
  if ($('eStatus')) $('eStatus').textContent = '改完点保存，下次写信就生效。';
}

function openAccEdit(accId) {
  const acc = state.accounts.find((a) => Number(a.id) === Number(accId));
  if (!acc) return;
  editAccId = Number(accId);
  $('eTitle').textContent = '邮箱设置 · KikiMail';
  // 左边把所有账户列一遍，点哪个切哪个（跟普通版一样在这里切账户）
  const box = $('eAccList');
  if (box) {
    box.innerHTML = '';
    for (const a of state.accounts) {
      const row = document.createElement('button');
      row.className = `accrow${Number(a.id) === Number(accId) ? ' on' : ''}`;
      row.innerHTML = `<i class="dot" style="background:${a.color || '#2f6fed'}"></i><span>${esc(a.display_name || a.email)}</span>`;
      row.addEventListener('click', () => openAccEdit(a.id));
      box.appendChild(row);
    }
  }
  if ($('eEmailView')) $('eEmailView').value = acc.email ?? '';
  syncEditHints();
  $('eName').value = acc.display_name && acc.display_name !== acc.email ? acc.display_name : '';
  $('eDays').value = String(acc.sync_days ?? 30);
  $('eSign').innerHTML = signToHtml(acc.signature || '');
  $('eSecret').value = '';
  $('ePinned').checked = Number(acc.pinned || 0) === 1;
  switchTab($('eTabs'), 'account');
  // 颜色色板跟着账户当前颜色走
  const cur = /^#[0-9a-f]{6}$/i.test(acc.color || '') ? acc.color : '#2f6fed';
  $('eColor').value = cur;
  $('eColors')?.querySelectorAll('.sw').forEach((s) => s.classList.toggle('on', String(s.dataset.c).toLowerCase() === cur.toLowerCase()));
  // 自动转发 / 自动回复是账户级设置：键名带 .账户id，没单独设过就继承全局
  const per = (k) => {
    const own = state.settings?.[`${k}.${editAccId}`];
    return (own ?? state.settings?.[k] ?? '').toString();
  };
  $('eFwdOn').checked = per('auto_forward_on') === '1';
  $('eFwdTo').value = per('auto_forward_to');
  $('eArOn').checked = per('autoreply_on') === '1';
  $('eArSubject').value = per('autoreply_subject');
  $('eArBody').value = per('autoreply_body');
  $('eStatus').textContent = '改完点保存，下次写信就生效。';
  bindSignTools();
  // 换邮箱时把上一个邮箱的搜索词、展开状态清掉，别互相串
  state._aggQ = '';
  state._aggOpen = new Set();
  if ($('eAggFilter')) $('eAggFilter').value = '';
  renderAggRules(Number(accId));
  if ($('eAggHint')) $('eAggHint').textContent = '组多的时候上面搜一下；▸ 展开一组看里面的关键词，✎ 改名，⇥ 并组，保存后生效';
  if ($('eAggKw')) $('eAggKw').value = '';
  // 连接参数 / 加密 / 授权状态从库里取（列表行里没有这些）
  api('account_detail', { id: Number(accId) }).then((d) => {
    if (!d) return;
    $('eImapHost').value = d.imap_host || '';
    $('eImapPort').value = String(d.imap_port || 993);
    $('eSmtpHost').value = d.smtp_host || '';
    $('eSmtpPort').value = String(d.smtp_port || 465);
    $('eEnc').value = d.starttls ? '587' : (d.smtp_ssl ? '465' : '25');
    if ($('eProxy')) $('eProxy').value = d.proxy || '';
    $('eAuthState').textContent = d.oauth ? '已授权（refresh_token 在本机）' : '没有授权，正在用密码/授权码登录';
    $('eAuthNow').textContent = d.oauth ? '重新授权（微软账号）' : '用微软账号登录';
  }).catch(() => {});
  $('accEditDlg').hidden = false;
}

async function saveAccEdit() {
  if (!editAccId) return;
  const acc = state.accounts.find((a) => Number(a.id) === Number(editAccId));
  const name = $('eName').value.trim();
  const days = Math.max(0, Math.min(3650, Number($('eDays').value.replace(/[^\d]/g, '')) || 30));
  $('eStatus').textContent = '正在保存…';
  const enc = $('eEnc').value;
  try {
    await api('account_update_full', {
      id: Number(editAccId),
      displayName: name || acc?.email || '',
      color: $('eColor').value,
      signature: signFromEditor(),
      syncDays: days,
      imapHost: $('eImapHost').value.trim(),
      imapPort: Number($('eImapPort').value.replace(/[^\d]/g, '')) || 993,
      smtpHost: $('eSmtpHost').value.trim(),
      smtpPort: Number($('eSmtpPort').value.replace(/[^\d]/g, '')) || Number(enc) || 465,
      smtpSsl: enc !== '587' && enc !== '25',
      starttls: enc === '587',
      secret: $('eSecret').value,
      proxy: $('eProxy')?.value.trim() ?? '',
    });
    // 这三块是账户级设置，单独写进 settings（键名带账户 id）
    const aid = Number(editAccId);
    await api('set_settings', {
      values: {
        [`auto_forward_on.${aid}`]: $('eFwdOn').checked ? '1' : '0',
        [`auto_forward_to.${aid}`]: $('eFwdTo').value.trim(),
        [`autoreply_on.${aid}`]: $('eArOn').checked ? '1' : '0',
        [`autoreply_subject.${aid}`]: $('eArSubject').value.trim(),
        [`autoreply_body.${aid}`]: $('eArBody').value.trim(),
        // 聚合规则（邮箱设置 → 聚合 tab）也是账户级的，跟上面几项一起落库
        [`agg_rules.${aid}`]: JSON.stringify(aggRulesOf(aid)),
      },
    });
    state._aggCache?.delete(String(aid));
    renderList();
    if ($('ePinned').checked !== (Number(acc?.pinned || 0) === 1)) {
      await api('set_account_pinned', { id: aid, pinned: $('ePinned').checked });
    }
    $('accEditDlg').hidden = true;
    await loadTree();
    toast('账户资料已保存');
  } catch (e) {
    $('eStatus').textContent = `保存失败：${e}`;
  }
}

/* ------------------------------------------------------------- 绑定 */
function bindExtra() {
  // 三个菜单入口现在挂在侧栏底部，是三个图标按钮（第四颗「侧栏开合」不弹菜单，单独绑）
  document.querySelectorAll('.sidefoot .mico').forEach((el) => {
    if (el.dataset.menu === 'side') return;
    el.addEventListener('click', (e) => {
      e.stopPropagation();
      const name = el.dataset.menu;
      if (menuOpen === name) { hideMenu(); return; }
      showMenu(name, el);
    });
    el.addEventListener('mouseenter', () => {
      if (menuOpen && menuOpen !== el.dataset.menu) showMenu(el.dataset.menu, el);
    });
  });
  document.addEventListener('click', (e) => {
    if (!e.target.closest?.('#mDrop') && !e.target.closest?.('.mico')) hideMenu();
  });
  window.addEventListener('blur', hideMenu);
  document.addEventListener('keydown', (e) => { if (e.key === 'Escape') hideMenu(); });

  /* 侧栏底部第四颗：收起 / 展开左侧栏，状态记在本地。
     收起以后，那条底下四颗图标（账户/设置/帮助/侧栏）整个搬到状态栏最左，
     品牌（logo + 应用名）搬到中栏「收取」前面——搜索框是 flex:1，会自动变短。 */
  const sideEl = document.querySelector('.side');
  const sfEl = $('sidefoot');
  const brandEl = document.querySelector('.brand');
  const topbarEl = document.querySelector('.listcol .topbar');
  const sbEl = document.querySelector('.statusbar');
  const applySideOff = (off) => {
    const on = !!off;
    document.body.classList.toggle('side-off', on);
    if (!sideEl || !sfEl || !brandEl || !topbarEl || !sbEl) return;
    if (on) {
      sbEl.insertBefore(sfEl, sbEl.firstChild);
      brandEl.classList.add('brand-mini');
      // 插进 .topbar 内部第一位，跟「收取」同一行（插在 .topbar 前面会多出一条独立行）
      topbarEl.insertBefore(brandEl, topbarEl.firstChild);
    } else {
      if (sfEl.parentNode !== sideEl) sideEl.appendChild(sfEl);
      brandEl.classList.remove('brand-mini');
      if (brandEl.parentNode !== sideEl) sideEl.insertBefore(brandEl, sideEl.firstChild);
    }
  };
  applySideOff(localStorage.getItem('kmrs.sideOff') === '1');
  const syncSideTitle = () => {
    const off = document.body.classList.contains('side-off');
    document.querySelectorAll('.sidefoot .mico-side').forEach((b) => {
      b.title = off ? '展开左侧栏' : '收起左侧栏';
    });
  };
  const toggleSide = () => {
    const off = !document.body.classList.contains('side-off');
    applySideOff(off);
    try { localStorage.setItem('kmrs.sideOff', off ? '1' : '0'); } catch {}
    syncSideTitle();
    // 栏宽得按新模式再夹一次（收起时 sw 不再参与）
    try { window.dispatchEvent(new Event('resize')); } catch {}
  };
  syncSideTitle();
  // 对外留个口子：「恢复默认窗口布局」要把左栏强行拉回来（品牌/底栏的搬移只有这里懂）
  window.__kmSideOff = (off) => {
    applySideOff(off);
    try { localStorage.setItem('kmrs.sideOff', off ? '1' : '0'); } catch {}
    syncSideTitle();
    try { window.dispatchEvent(new Event('resize')); } catch {}
  };
  document.querySelectorAll('.sidefoot .mico-side').forEach((el) => {
    el.addEventListener('click', (e) => { e.stopPropagation(); toggleSide(); });
  });

  // 附件中心
  $('lkClose').addEventListener('click', () => { $('linkDlg').hidden = true; });
  $('lkDone').addEventListener('click', () => { $('linkDlg').hidden = true; });
  $('linkDlg').addEventListener('click', (e) => { if (e.target === $('linkDlg')) $('linkDlg').hidden = true; });
  $('lkList').addEventListener('click', (e) => lkPick(e.target.closest('.lkrow')));
  $('lkOpen').addEventListener('click', () => {
    if (!state.linkSel) return;
    api('open_url', { url: state.linkSel }).catch((e) => { $('lkStatus').textContent = `打不开：${e}`; });
    $('lkStatus').textContent = '已交给系统浏览器打开。';
  });
  $('lkCopy').addEventListener('click', async () => {
    if (!state.linkSel) return;
    try {
      await navigator.clipboard.writeText(state.linkSel);
      $('lkStatus').textContent = '完整链接已复制。';
    } catch (e) {
      $('lkStatus').textContent = `复制失败：${e}`;
    }
  });
  $('rcClose').addEventListener('click', () => { $('recentDlg').hidden = true; });
  $('rcDone').addEventListener('click', () => { $('recentDlg').hidden = true; });
  $('recentDlg').addEventListener('click', (e) => { if (e.target === $('recentDlg')) $('recentDlg').hidden = true; });
  $('rcClear').addEventListener('click', async () => {
    try {
      const n = await api('clear_recent');
      $('rcStatus').textContent = `已清空 ${n} 条查看记录。`;
      await loadRecent();
    } catch (e) {
      $('rcStatus').textContent = `清空失败：${e}`;
    }
  });
  $('rcList').addEventListener('dblclick', async (e) => {
    const row = e.target.closest('.rcrow');
    if (!row) return;
    $('recentDlg').hidden = true;
    const id = Number(row.dataset.id);
    const hit = state.allRows.find((r) => Number(r.id) === id);
    if (hit) await selectRow(hit); else await openMail(id);
  });
  $('attClose').addEventListener('click', () => { $('attDlg').hidden = true; });
  $('attDone').addEventListener('click', () => { $('attDlg').hidden = true; });
  $('attRefresh').addEventListener('click', loadAttachments);
  $('attSearch').addEventListener('input', () => {
    clearTimeout(state.attTimer);
    state.attTimer = setTimeout(loadAttachments, 260);
  });
  $('attDlg').addEventListener('click', (e) => { if (e.target === $('attDlg')) $('attDlg').hidden = true; });
  $('attList').addEventListener('click', (e) => {
    const row = e.target.closest('.attrow');
    const btn = e.target.closest('button[data-act]');
    if (!row) return;
    if (!btn) return;
    attAction(btn.dataset.act, Number(row.dataset.id), Number(row.dataset.mid));
  });
  $('attList').addEventListener('dblclick', (e) => {
    const row = e.target.closest('.attrow');
    if (row) attAction('open', Number(row.dataset.id), Number(row.dataset.mid));
  });

  // 标签管理
  $('labClose').addEventListener('click', () => { $('labDlg').hidden = true; });
  $('labDone').addEventListener('click', () => { $('labDlg').hidden = true; });
  $('labDlg').addEventListener('click', (e) => { if (e.target === $('labDlg')) $('labDlg').hidden = true; });
  $('labRename').addEventListener('click', labRename);
  $('labDelete').addEventListener('click', labDelete);
  $('labList').addEventListener('click', (e) => {
    const row = e.target.closest('.labrow');
    if (row) {
      state.labSel = row.dataset.label || '';
      $('labList').querySelectorAll('.labrow').forEach((x) => x.classList.toggle('sel', x === row));
    }
    const btn = e.target.closest('button[data-act]');
    if (!btn || !row) return;
    labAction(btn.dataset.act, row.dataset.label);
  });

  // 转成规则
  $('ruClose').addEventListener('click', () => { $('ruleDlg').hidden = true; });
  $('ruCancel').addEventListener('click', () => { $('ruleDlg').hidden = true; });
  $('ruSave').addEventListener('click', () => { saveRule(); });
  bindRuleRows();
  $('ruleDlg').addEventListener('click', (e) => { if (e.target === $('ruleDlg')) $('ruleDlg').hidden = true; });

  // 帮助
  $('scClose').addEventListener('click', () => { $('scDlg').hidden = true; });
  $('scCancel').addEventListener('click', () => { $('scDlg').hidden = true; });
  $('scDlg').addEventListener('click', (e) => { if (e.target === $('scDlg')) $('scDlg').hidden = true; });
  // 点按键格开始录，之后这一窗里的按键都当「新组合」吃下来
  $('scKeyList').addEventListener('click', (e) => {
    const cell = e.target.closest('.scell');
    if (!cell) return;
    state.keySel = cell.dataset.key;
    renderShortcuts();
  });
  $('scDlg').addEventListener('keydown', (e) => { if (state.keySel) pickKey(e); }, true);
  $('scReset').addEventListener('click', () => {
    state.keysDraft = {};
    state.keySel = null;
    renderShortcuts();
  });
  $('scSave').addEventListener('click', async () => {
    const draft = state.keysDraft || {};
    const clash = [];
    const seen = new Set();
    for (const a of KEYACTIONS) {
      const k = String(draft[a.id] ?? a.def).toLowerCase();
      if (seen.has(k)) clash.push(a.label);
      seen.add(k);
    }
    if (clash.length) { toast('快捷键有重复，先改掉再保存'); return; }
    const values = { keys_json: JSON.stringify(draft) };
    try {
      await api('set_settings', { values });
      state.settings = { ...(state.settings || {}), ...values };
      $('scDlg').hidden = true;
      toast('快捷键已保存');
    } catch (err) { toast(`保存失败：${err}`); }
  });
  $('abClose').addEventListener('click', () => { $('aboutDlg').hidden = true; });
  $('abDone').addEventListener('click', () => { $('aboutDlg').hidden = true; });
  $('aboutDlg').addEventListener('click', (e) => { if (e.target === $('aboutDlg')) $('aboutDlg').hidden = true; });

  // 编辑账户
  const closeEdit = () => { $('accEditDlg').hidden = true; };
  $('eClose').addEventListener('click', closeEdit);
  $('eDone').addEventListener('click', closeEdit);
  $('eSave').addEventListener('click', saveAccEdit);
  // 5 个 tab：跟添加账户窗一样的分段切换
  $('eTabs').addEventListener('click', (e) => {
    const t = e.target.closest('.tab');
    if (t) switchTab($('eTabs'), t.dataset.t);
  });
  $('eAddAcc').addEventListener('click', () => { closeEdit(); openAcct(); });
  $('eColors').addEventListener('click', (e) => {
    const sw = e.target.closest('.sw');
    if (!sw) return;
    $('eColors').querySelectorAll('.sw').forEach((x) => x.classList.remove('on'));
    sw.classList.add('on');
    $('eColor').value = sw.dataset.c;
  });
  // 测试代理：只验代理能不能打通到这台邮箱的 IMAP 端口（不登录）
  $('eProxyTest')?.addEventListener('click', () => proxyTest('eProxy', 'eImapHost', 'eImapPort', 'eProxyHint', 'eProxyTest'));
  // 测试连接：真去连一次 IMAP，成功就把文件夹数报出来（失败把原因原样写出来）
  $('eTest').addEventListener('click', async () => {
    const st = $('eStatus');
    if (!editAccId) {
      // 还没选账户（比如刚点「添加账户」）：只体检一下表单
      const host = ($('eImapHost')?.value ?? '').trim();
      const port = ($('eImapPort')?.value ?? '').trim();
      if (st) st.textContent = !host || !port ? '先填 IMAP 服务器和端口' : `将连接 ${host}:${port}；保存时统一验证。`;
      return;
    }
    if (st) st.textContent = '正在连接服务器…';
    try {
      const n = await api('refresh_folders', { accountId: Number(editAccId) });
      if (st) st.textContent = `连接成功，服务器上有 ${n} 个文件夹。`;
      // 列出来的夹子要马上进侧栏，不然用户以为没生效
      await loadTree();
      state.openAcc = Number(editAccId);
      renderSidebar();
    } catch (err) {
      if (st) st.textContent = `连接失败：${err}`;
    }
  });
  $('eHowPwd').addEventListener('click', () => openHelp('about'));
  // 聚合 tab：搜组名/关键词、全部展开或收起
  $('eAggFilter')?.addEventListener('input', (e) => {
    state._aggQ = e.target.value;
    if (editAccId) renderAggRules(Number(editAccId));
  });
  $('eAggFoldAll')?.addEventListener('click', () => {
    if (!editAccId) return;
    state._aggOpen = new Set();
    renderAggRules(Number(editAccId));
  });
  $('eAggUnfoldAll')?.addEventListener('click', () => {
    if (!editAccId) return;
    state._aggOpen = new Set(aggGroupsOf(Number(editAccId))
      .filter((g) => g.rules.length > 1).map((g) => g.name));
    renderAggRules(Number(editAccId));
  });
  // 聚合 tab：加一条规则（先记在界面上，点保存才落库）
  $('eAggAdd')?.addEventListener('click', () => {
    if (!editAccId) return;
    const kw = ($('eAggKw')?.value ?? '').trim();
    if (!kw) { if ($('eAggHint')) $('eAggHint').textContent = '先填个关键词再加'; return; }
    const kindV = $('eAggKind')?.value;
    const kind = kindV === 'subject' ? 'subject' : (kindV === 'any' ? 'any' : 'from');
    // 选了「并进某组」就挂到那一组下面，不然自成一组
    const group = ($('eAggGroup')?.value ?? '').trim();
    const list = aggRulesOf(editAccId).slice();
    if (list.some((r) => r.kind === kind && r.kw.toLowerCase() === kw.toLowerCase())) {
      if ($('eAggHint')) $('eAggHint').textContent = '这条规则已经有了';
      return;
    }
    list.push(group ? { kind, kw, group } : { kind, kw });
    persistAggRules(editAccId, list);
    if ($('eAggKw')) $('eAggKw').value = '';
    if ($('eAggHint')) {
      $('eAggHint').textContent = group
        ? `已加到「${group}」这组；点保存后生效。`
        : '同一组的关键词并成一行；↑↓ 调序，✕ 删，✎ 改名，⇥ 并组，保存后生效';
    }
  });
  $('eAggKw')?.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') { e.preventDefault(); $('eAggAdd')?.click(); }
  });
  $('eOauthBtn').addEventListener('click', () => { switchTab($('eTabs'), 'auth'); });
  $('eAuthNow').addEventListener('click', () => { closeEdit(); openAcct(); switchTab($('aTabs'), 'auth'); });
  $('ePurge').addEventListener('click', () => { closeEdit(); pushDeletesNow(); });
  $('accEditDlg').addEventListener('click', (e) => { if (e.target === $('accEditDlg')) closeEdit(); });

  // 待办每 30 秒问一次后端，到点就弹一次（同一封只弹一次）
  setInterval(() => { checkDueTodos().catch(() => {}); }, 30000);
  setTimeout(() => { checkDueTodos().catch(() => {}); }, 4000);

  bindWinControls();
}

/* ------------------------------------------------- 无系统标题栏的窗控 */
function tauriWin() {
  try { return window.__TAURI__?.window?.getCurrentWindow?.() ?? null; } catch { return null; }
}

async function syncMaxState() {
  const w = tauriWin();
  let max = false;
  try { max = w ? await w.isMaximized() : false; } catch { max = false; }
  document.querySelector('.shell')?.classList.toggle('max', !!max);
  const b = $('wMax');
  if (b) b.textContent = max ? '❐' : '▢';
  if (b) b.title = max ? '还原' : '最大化';
}

function bindWinControls() {
  const w = tauriWin();
  const toggle = async () => {
    if (!w) return;
    let max = false;
    try { max = await w.isMaximized(); } catch {}
    try { max ? await w.unmaximize() : await w.maximize(); } catch {}
    setTimeout(() => { syncMaxState().catch(() => {}); }, 120);
  };
  $('wMin')?.addEventListener('click', () => { w?.minimize?.(); });
  $('wMax')?.addEventListener('click', toggle);
  $('wClose')?.addEventListener('click', () => { w?.close?.(); });
  // 顶部拖拽带（以及侧栏 Logo 那一条）双击 = 最大化/还原，跟普通标题栏一样
  const dblTargets = [$('.topstrip'), $('.side .brand')].filter(Boolean);
  dblTargets.forEach((el) => el.addEventListener('dblclick', (e) => {
    if (e.target.closest('.mico') || e.target.closest('.wctrl')) return;
    toggle();
  }));
  try { w?.onResized?.(() => { syncMaxState().catch(() => {}); }); } catch {}
  syncMaxState().catch(() => {});
}

/* 调试/自动化用的出口：module 作用域里的函数外面调不到，挂一份到 window.km 上 */
window.km = {
  bindExtra2,
  attAction,
  countImages,
  stripRemoteImages,
  refreshStatus,
  state, api, showCode, openMail, selectRow, loadTree, loadRows, openSettings, scanLinks,
  resetWindowLayout,
  openContextMenu, hideCtxMenu,
  // 这一批新加的：菜单、工具面板、多选
  menuDefs, showMenu, hideMenu, toast, curIds, renderList,
  openRecent, loadRecent, openLinkCheck,
  openAttCenter, loadAttachments, openLabMgr, loadLabels, labRename, labDelete, openHelp, openShortcuts, openAbout, checkDueTodos,
  syncAllFolders, setGroupMode,
  openRuleFrom, saveRuleFrom, saveRule, openRuleEditor, newLabelForPicked, openTodoDir,
  openPacks, loadPacks, syncPacks, setPacksAuto,
  exportEml, printCurrent, openContacts, loadContacts, addContactFrom, peerMails,
  openBackup, backupNow, backupToCloud, restoreNow, saveBackupSettings, pushDeletesNow,
  openLock, submitLock, setPin, quitApp,
  replyMail, forwardMail, quickReply, applyAutostart, applyDefaultMail, openMailto,
  // 账户 / 文件夹管理
  openAccountMenu, openFolderMenu, openAccEdit, saveAccEdit, newFolder,
  selectFolder, selectRoleView,
  restoreHiddenFolders, hiddenFolders, hideFolders,
  openAcct, openCompose, openDav, openRules, switchTab, renderSidebar,
};

/* 弹窗叠放顺序：所有 .compose 都是 z-index:50，谁盖住谁全看 DOM 里谁在后面。
   设置窗口（#setDlg）在 HTML 里排在通讯录/备份前面，于是从「设置 → 云与同步 →
   其他入口」点「通讯录…」「备份与恢复…」时，新窗口开在设置窗口底下，
   看起来就是点了没反应（只有排在后面的「标签管理」能正常露出来）。
   这里在任一层显示出来的那一刻把它提到当前最高之上：最后打开的一定在最上面。 */
let _zComposeTop = 50;
function liftCompose(el) {
  if (!el || el.nodeType !== 1) return;
  if (!el.classList || !el.classList.contains('compose') || el.hidden) return;
  _zComposeTop += 1;
  el.style.zIndex = String(_zComposeTop);
}
new MutationObserver((muts) => {
  for (const m of muts) liftCompose(m.target);
}).observe(document.body, { attributes: true, attributeFilter: ['hidden'], subtree: true });
document.querySelectorAll('.compose').forEach(liftCompose);
/* 调试/自动化截图用：模块作用域里的验证码卡挂到 window 上，方便外部触发一次 */
window.__kmShowCode = showCode;
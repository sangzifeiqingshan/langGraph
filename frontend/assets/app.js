/* 应用入口：路由、布局（Sidebar/Topbar）、登录页 */
import { api, getMe, getToken, setMe, clearToken } from './api.js';
import { el } from './ui.js';
import { renderDashboard } from './pages/dashboard.js';
import { renderChat } from './pages/chat.js';
import { renderOrders, renderAftersales } from './pages/business.js';
import { renderApprovals, renderKb, renderAnalytics, renderAdmin } from './pages/misc.js';
import { renderTickets } from './pages/tickets.js';

const root = document.getElementById('root');
const MENU = [
  { hash: '#/dashboard', ico: '▦', label: '工作台', perm: null },
  { hash: '#/chat', ico: '💬', label: '智能客服', perm: 'conversation:create' },
  { hash: '#/orders', ico: '🛒', label: '订单管理', perm: 'order:read:self' },
  { hash: '#/aftersales', ico: '📋', label: '售后管理', perm: 'aftersales:create:self' },
  { hash: '#/tickets', ico: '🎫', label: '工单管理', perm: 'conversation:create' },
  { hash: '#/approvals', ico: '✓', label: '审批中心', perm: 'approval:decide:tier1' },
  { hash: '#/kb', ico: '📚', label: '知识库', perm: null },
  { hash: '#/analytics', ico: '📈', label: '数据分析', perm: null },
  { hash: '#/admin', ico: '⚙', label: '系统管理', perm: 'audit:read' },
];

const TITLES = {
  '#/dashboard': ['工作台', '运营数据、业务趋势、待办任务'],
  '#/chat': ['智能客服', 'LangGraph 多轮对话 · SSE 流式'],
  '#/orders': ['订单管理', '订单查询与明细'],
  '#/aftersales': ['售后管理', '申请、审核、执行与状态流转'],
  '#/approvals': ['审批中心', '待审批任务与决策'],
  '#/tickets': ['工单管理', '客服工单：分配、处理、关闭'],
  '#/kb': ['知识库', '文档与检索'],
  '#/analytics': ['数据分析', '业务趋势与 Agent 运行指标'],
  '#/admin': ['系统管理', '用户、审计、规则配置'],
};

export function hasPerm(perm) {
  const me = getMe();
  if (!me) return false;
  return !perm || me.permissions.includes(perm);
}

function toast(msg, kind = 'warn') {
  const t = el('div', { class: `toast ${kind}` }, [msg]);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), 4000);
}
export { toast };

function currentHash() {
  return location.hash || '#/dashboard';
}

function renderShell(activeHash) {
  const me = getMe();
  root.replaceChildren(el('div', { class: 'app' }, [
    el('aside', { class: 'sidebar', id: 'sidebar' }, [
      el('div', { class: 'brand' }, [
        el('div', { class: 'logo' }, ['E']), el('div', { class: 'name' }, ['SmartService']),
      ]),
      el('nav', { class: 'nav', id: 'nav' }, MENU.map(m => {
        if (m.perm && !me.permissions.includes(m.perm)) return null;
        return el('a', { href: m.hash, class: m.hash === activeHash ? 'active' : '' }, [
          el('span', { class: 'ico' }, [m.ico]), m.label,
        ]);
      }).filter(Boolean)),
      el('div', { class: 'me' }, [
        el('div', {}, [me.nickname]),
        el('div', { class: 'role' }, [me.roles.join(', ')]),
        el('button', { class: 'btn ghost sm', style: 'margin-top:8px',
                       onclick: logout }, ['退出登录']),
      ]),
    ]),
    el('div', {}, [
      el('div', { class: 'topbar' }, [
        el('button', { class: 'ibtn menu-toggle', title: '菜单',
                       onclick: () => document.getElementById('sidebar')
                         .classList.toggle('open') }, ['☰']),
        el('div', { class: 'title' }, [TITLES[activeHash]?.[0] || 'SmartService']),
        el('div', { class: 'spacer' }),
        el('button', { class: 'ibtn', title: '深浅色切换',
                       onclick: toggleTheme }, ['🌗']),
      ]),
      el('div', { class: 'content', id: 'content' }),
    ]),
  ]));
  // 移动端：点击导航项后自动收起抽屉
  document.querySelectorAll('#nav a').forEach(a =>
    a.addEventListener('click', () => document.getElementById('sidebar')
      ?.classList.remove('open')));
}

function toggleTheme() {
  const cur = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
  document.documentElement.dataset.theme = cur;
  localStorage.setItem('svc_theme', cur);
}

function logout() {
  clearToken(); setMe(null);
  location.hash = '#/login';
  render();
}

function renderLogin() {
  root.replaceChildren(el('div', { class: 'login-wrap' }, [
    el('div', { class: 'login-card' }, [
      el('div', { class: 'logo' }, ['E']),
      el('div', { class: 'brand-line' }, [
        el('b', {}, ['Enterprise SmartService']),
        el('div', { style: 'color:var(--fg-sub); font-size:12.5px; margin-top:2px' },
           ['AI 智能客服与售后运营管理平台']),
      ]),
      el('label', {}, ['手机号']),
      el('input', { id: 'loginPhone', placeholder: '13800000001' }),
      el('label', {}, ['密码']),
      el('input', { id: 'loginPass', type: 'password', placeholder: 'Passw0rd!' }),
      el('div', { id: 'loginErr', style: 'color:var(--err); font-size:12.5px; min-height:18px; margin-top:6px' }),
      el('button', { class: 'btn', style: 'width:100%; justify-content:center',
                     id: 'doLogin' }, ['登 录']),
      el('div', { style: 'color:var(--fg-faint); font-size:11.5px; margin-top:12px; text-align:center' },
         ['演示账号 13800000001 顾客 / 13800000002 主管 · 密码 Passw0rd!']),
    ]),
  ]));
  const submit = async () => {
    const phone = document.getElementById('loginPhone').value.trim();
    const pass = document.getElementById('loginPass').value;
    const errBox = document.getElementById('loginErr');
    errBox.textContent = '';
    if (!/^1\d{10}$/.test(phone)) { errBox.textContent = '请输入 11 位手机号'; return; }
    if (!pass) { errBox.textContent = '请输入密码'; return; }
    const btn = document.getElementById('doLogin');
    btn.disabled = true; btn.textContent = '登录中…';
    try {
      const r = await api.post('/auth/login', { phone, password: pass });
      localStorage.setItem('svc_token', r.access_token);
      const me = await api.get('/auth/me');
      setMe(me);
      location.hash = '#/dashboard';
      render();
    } catch (e) {
      errBox.textContent = e.message;
    } finally {
      btn.disabled = false; btn.textContent = '登 录';
    }
  };
  document.getElementById('doLogin').addEventListener('click', submit);
  for (const id of ['loginPhone', 'loginPass'])
    document.getElementById(id).addEventListener('keydown', (e) => {
      if (e.key === 'Enter') submit();
    });
}

const PAGES = {
  '#/dashboard': renderDashboard,
  '#/chat': renderChat,
  '#/orders': renderOrders,
  '#/aftersales': renderAftersales,
  '#/tickets': renderTickets,
  '#/approvals': renderApprovals,
  '#/kb': renderKb,
  '#/analytics': renderAnalytics,
  '#/admin': renderAdmin,
};

function render() {
  const me = getMe();
  const hash = currentHash();
  if (!getToken()) {
    if (hash !== '#/login') { location.hash = '#/login'; renderLogin(); return; }
    renderLogin(); return;
  }
  // token 有效但用户信息缺失（F5 刷新后 sessionStorage 清空）：
  // 异步拉取 /auth/me 恢复会话，而不是把用户踢回登录页
  if (!me) {
    if (hash === '#/login') { location.hash = '#/dashboard'; }
    root.replaceChildren(el('div', { class: 'login-wrap' }, [
      el('div', { class: 'login-card' }, [el('div', { style: 'text-align:center' }, ['会话恢复中…'])]),
    ]));
    api.get('/auth/me')
      .then((m) => { setMe(m); render(); })
      .catch(() => { clearToken(); setMe(null); renderLogin(); });
    return;
  }
  if (hash === '#/login') { location.hash = '#/dashboard'; return render(); }
  const page = PAGES[hash] || renderDashboard;
  const target = (hash === '#/login' || !PAGES[hash]) ? '#/dashboard' : hash;
  renderShell(target);
  const content = document.getElementById('content');
  content.replaceChildren();
  Promise.resolve(page(content, me)).catch((e) => {
    content.replaceChildren(el('div', { class: 'card' }, [
      el('h3', {}, ['页面加载失败']),
      el('p', { style: 'color:var(--err); font-size:13px' }, [e.message]),
    ]));
  });
}

window.addEventListener('hashchange', render);
if (localStorage.getItem('svc_theme') === 'dark')
  document.documentElement.dataset.theme = 'dark';
render();

/* 工单管理工作台：列表（我的/全部）+ 状态筛选 + 详情抽屉（事件流/回复/内部备注/转派/关闭） */
import { api } from '../api.js';
import { el, dataTable, statusTag, drawer, pageHeader, emptyState } from '../ui.js';

const STATUSES = ["", "new", "assigned", "in_progress", "waiting_customer",
                  "resolved", "closed"];
const LABELS = { new: "新建", assigned: "已分配", in_progress: "处理中",
                 waiting_customer: "等待客户", resolved: "已解决", closed: "已关闭",
                 reopened: "重新打开" };

export async function renderTickets(root) {
  root.append(pageHeader("工单管理", "客服工单：创建/分配/处理/关闭（售后退款流程见审批中心）"));
  const mineToggle = el('button', { class: 'btn ghost sm', id: 'mineBtn' }, ['我的工单']);
  const filter = el('div', { class: 'tools' }, [
    el('select', { id: 'tkStatus' }, STATUSES.map(v =>
      el('option', { value: v }, [v ? LABELS[v] : '全部状态']))),
    mineToggle,
    el('button', { class: 'btn sm', id: 'tkQuery' }, ['查询']),
    el('button', { class: 'btn sm', id: 'tkNew' }, ['+ 新建工单']),
  ]);
  const listBox = el('div', {});
  /* SLA 统计条（真实接口 GET /tickets/sla/stats；无权限时静默隐藏） */
  const slaBar = el('div', { class: 'card', style: 'margin-bottom:14px' });
  root.append(slaBar, el('div', { class: 'card' }, [filter, listBox]));
  (async () => {
    try {
      const s = await api.get('/tickets/sla/stats');
      slaBar.replaceChildren(el('div', { class: 'tools' }, [
        el('span', { class: 'badge', style: s.overdue ? 'background:var(--err-weak); color:var(--err)' : '' },
          [`已超时 ${s.overdue}`]),
        el('span', { class: 'badge', style: 'background:var(--warn-weak); color:var(--warn)' },
          [`即将超时 ${s.due_soon}`]),
        el('span', { class: 'badge', style: 'background:var(--ok-weak); color:var(--ok)' },
          [`已解决 ${s.resolved_total}`]),
        el('span', { style: 'color:var(--fg-faint); font-size:12px' },
          [s.overdue_tickets?.length ? '超时：' + s.overdue_tickets.join('、') : '当前无超时工单']),
      ]));
    } catch { slaBar.remove(); }   // customer 无 audit:read → 隐藏
  })();
  let mine = 0;

  async function load() {
    const q = new URLSearchParams({ limit: '50' });
    const st = root.querySelector('#tkStatus').value;
    if (st) q.set('status', st);
    if (mine) q.set('mine', '1');
    listBox.replaceChildren(emptyState('加载中…'));
    try {
      const d = await api.get('/tickets?' + q.toString());
      listBox.replaceChildren(dataTable([
        { label: '工单号', render: r => el('a', { href: '#/tickets',
            onclick: (e) => { e.preventDefault(); showDetail(r.ticket_no); } }, [r.ticket_no]) },
        { label: '标题', key: 'title' },
        { label: '优先级', render: r => statusTag(r.priority === 'urgent' ? 'err' :
            r.priority === 'high' ? 'warn' : 'info') },
        { label: '状态', render: r => statusTag(r.status) },
        { label: 'SLA 截止', render: r => (r.sla_due_at || '').slice(0, 16).replace('T', ' ') },
      ], d.items));
    } catch (e) { listBox.replaceChildren(emptyState('加载失败: ' + e.message)); }
  }
  root.querySelector('#tkQuery').addEventListener('click', load);
  mineToggle.addEventListener('click', () => {
    mine = mine ? 0 : 1;
    mineToggle.classList.toggle('btn', !!mine);
    load();
  });
  root.querySelector('#tkNew').addEventListener('click', () => {
    const title = prompt('工单标题：');
    if (!title) return;
    api.post('/tickets', { title, description: '手动创建', priority: 'normal' })
      .then(() => load())
      .catch((e) => alert('创建失败: ' + e.message));
  });
  await load();

  async function showDetail(no) {
    try {
      const d = await api.get('/tickets/' + no);
      const events = el('div', { class: 'card', style: 'margin-top:10px; max-height:260px; overflow-y:auto' });
      events.append(dataTable([
        { label: '类型', key: 'type' },
        { label: '内容', key: 'content' },
        { label: '操作者', key: 'operator_type' },
        { label: '时间', render: r => (r.at || '').slice(0, 19).replace('T', ' ') },
      ], d.events));
      const statusSel = el('select', {}, STATUSES.filter(Boolean).map(v =>
        el('option', { value: v }, [LABELS[v]])));
      const noteBox = el('input', { placeholder: '回复/内部备注内容' });
      const internalChk = el('input', { type: 'checkbox' });
      drawer('工单 ' + d.ticket_no, [
        el('div', {}, [statusTag(d.status), el('span', { style: 'margin-left:10px; color:var(--fg-sub); font-size:12.5px' },
          [d.title + ' · 优先级 ' + d.priority])]),
        el('div', { class: 'card', style: 'margin-top:10px; font-size:13px' }, [
          el('div', {}, [d.description]),
          el('div', { style: 'color:var(--fg-faint); margin-top:4px' },
            [`SLA: ${d.sla_due_at || '-'} · 结果: ${d.result || '-'}`]),
        ]),
        events,
        el('div', { class: 'card', style: 'margin-top:12px' }, [
          el('label', {}, ['状态流转']),
          el('div', { class: 'row' }, [statusSel,
            el('button', { class: 'btn sm', onclick: async () => {
              try { await api.post(`/tickets/${no}/status`,
                { status: statusSel.value, reason: '工作台操作' }); showDetail(no); }
              catch (e) { alert(e.message); }
            } }, ['流转'])]),
          el('label', {}, ['回复 / 勾选=内部备注']),
          noteBox,
          el('div', { class: 'row', style: 'align-items:center' }, [
            el('label', { style: 'display:flex; align-items:center; gap:6px; margin:6px 0' },
              [internalChk, '内部备注']),
            el('button', { class: 'btn sm', onclick: async () => {
              try { await api.post(`/tickets/${no}/notes`,
                { content: noteBox.value, internal: internalChk.checked });
                noteBox.value = ''; showDetail(no); }
              catch (e) { alert(e.message); }
            } }, ['提交']),
          ]),
        ]),
      ]);
    } catch (e) { alert(e.message); }
  }
}

/* 工作台首页 */
import { api } from '../api.js';
import { el, statCard, dataTable, emptyState } from '../ui.js';

export async function renderDashboard(root) {
  root.append(el('h1', { style: 'font-size:20px; margin:0 0 14px' }, ['工作台']));
  const grid = el('div', { class: 'grid cols-4' });
  root.append(grid);
  for (let i = 0; i < 4; i++) grid.append(el('div', { class: 'card skel' }));

  const d = await api.get('/stats/dashboard');
  grid.replaceChildren(
    statCard('今日咨询量', d.today_chats, '基于 conversations 表'),
    statCard('待处理售后', d.pending_aftersales, '进行中的售后单', d.pending_aftersales ? 'warn' : ''),
    statCard('待审批任务', d.pending_approvals, 'pending 审批记录', d.pending_approvals ? 'warn' : ''),
    statCard('AI 自动处理率', d.ai_auto_rate === null ? '—' : `${d.ai_auto_rate}%`,
             `共 ${d.ai_auto_total} 张售后单（tier0 自动通过占比）`, 'ok'),
  );

  const row = el('div', { class: 'grid cols-2', style: 'margin-top:14px' });
  const orderCard = el('div', { class: 'card' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['最近订单']),
    d.recent_orders.length
      ? dataTable([
          { label: '订单号', key: 'order_no' },
          { label: '状态', key: 'status' },
          { label: '金额', key: 'paid_amount' },
        ], d.recent_orders)
      : emptyState(),
  ]);
  const asCard = el('div', { class: 'card' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['最近售后申请']),
    d.recent_aftersales.length
      ? dataTable([
          { label: '单号', key: 'request_no' },
          { label: '类型', key: 'type' },
          { label: '状态', key: 'status' },
          { label: '金额', key: 'amount' },
        ], d.recent_aftersales)
      : emptyState(),
  ]);
  row.append(orderCard, asCard);
  root.append(row);

  const chatCard = el('div', { class: 'card', style: 'margin-top:14px' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['最近 AI 会话']),
    d.recent_chats.length
      ? dataTable([
          { label: '会话', key: 'conversation_id' },
          { label: '渠道', key: 'channel' },
          { label: '开始时间', key: 'started_at' },
        ], d.recent_chats.map(c => ({ ...c, conversation_id: c.conversation_id.slice(0, 13) + '…' })))
      : emptyState('暂无会话'),
  ]);
  root.append(chatCard);

  /* SLA 与工单运营（真实接口 GET /tickets/sla/stats，需 audit:read） */
  const slaRow = el('div', { class: 'grid cols-4', style: 'margin-top:14px' });
  root.append(el('div', { class: 'card', style: 'margin-top:14px' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['工单 SLA 运营']),
    slaRow,
    el('div', { id: 'slaEmpty', style: 'margin-top:8px' }),
  ]));
  const slaEmpty = root.querySelector('#slaEmpty');
  try {
    const s = await api.get('/tickets/sla/stats');
    slaRow.replaceChildren(
      statCard('超时工单', s.overdue, '已超 SLA 截止未关闭', s.overdue ? 'err' : 'ok'),
      statCard('即将超时', s.due_soon, '2 小时内到期', s.due_soon ? 'warn' : 'ok'),
      statCard('已解决工单', s.resolved_total, 'resolved 累计', 'ok'),
      statCard('风险工单', s.overdue + s.due_soon, '超时+即将超时合计',
               (s.overdue + s.due_soon) ? 'warn' : 'ok'),
    );
    if (s.overdue_tickets?.length)
      slaEmpty.textContent = '超时工单：' + s.overdue_tickets.join('、');
    else slaEmpty.textContent = '当前无超时工单';
  } catch {
    slaEmpty.textContent = 'SLA 统计需要客服权限（audit:read）';
  }
}

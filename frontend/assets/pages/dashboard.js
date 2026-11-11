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
}

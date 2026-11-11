/* 业务页面：订单管理 / 售后管理 / 审批中心 */
import { api } from '../api.js';
import { el, dataTable, statusTag, drawer, pageHeader, confirmDialog, emptyState } from '../ui.js';

/* ---------- 订单管理 ---------- */
export async function renderOrders(root) {
  root.append(pageHeader('订单管理', '订单查询与明细'));
  const filter = el('div', { class: 'tools' }, [
    el('input', { id: 'ordSearch', placeholder: '订单号前缀…', style: 'width:220px' }),
    el('select', { id: 'ordStatus' }, [
      el('option', { value: '' }, ['全部状态']),
      el('option', { value: 'delivered' }, ['已签收']),
      el('option', { value: 'shipped' }, ['运输中']),
      el('option', { value: 'pending' }, ['待处理']),
      el('option', { value: 'paid' }, ['已支付']),
    ]),
    el('button', { class: 'btn sm', id: 'ordQuery' }, ['查询']),
  ]);
  const listBox = el('div', {});
  root.append(el('div', { class: 'card' }, [filter, listBox]));

  async function load() {
    const q = new URLSearchParams();
    const s = root.querySelector('#ordStatus').value;
    if (s) q.set('status', s);
    q.set('limit', '50');
    listBox.replaceChildren(emptyState('加载中…'));
    try {
      const d = await api.get('/orders?' + q.toString());
      const termLike = root.querySelector('#ordSearch').value.trim();
      const rows = termLike
        ? d.items.filter(x => x.order_no.includes(termLike)) : d.items;
      listBox.replaceChildren(dataTable([
        { label: '订单号', render: r => el('a', { href: '#/orders',
            onclick: (e) => { e.preventDefault(); showDetail(r.order_no); } }, [r.order_no]) },
        { label: '状态', render: r => statusTag(r.status) },
        { label: '商品数', key: 'items' },
        { label: '实付金额', render: r => '¥' + r.paid_amount },
        { label: '下单时间', render: r => (r.placed_at || '').slice(0, 19).replace('T', ' ') },
      ], rows));
      if (termLike) termLike && listBox.append(el('div', { class: 'empty' },
        [`本地过滤: ${rows.length}/${d.items.length} 条 (total=${d.total})`]));
    } catch (e) { listBox.replaceChildren(emptyState('加载失败: ' + e.message)); }
  }
  root.querySelector('#ordQuery').addEventListener('click', load);
  await load();

  async function showDetail(orderNo) {
    try {
      const d = await api.get('/orders/' + orderNo);
      drawer('订单详情 ' + d.order_no, [
        el('div', { class: 'grid cols-2' }, [
          el('div', {}, [statusTag(d.status)]),
          el('div', { style: 'color:var(--fg-sub); font-size:12.5px' }, [`version=${d.version}`]),
        ]),
        el('div', { class: 'card', style: 'margin-top:10px' }, [
          el('div', {}, [`实付: ¥${d.paid_amount}（含运费 ¥${d.shipping_fee}）`]),
          el('div', {}, [`签收时间: ${d.delivered_at || '-'}`]),
        ]),
        el('h3', { style: 'font-size:13px; margin:12px 0 6px' }, ['商品明细']),
        dataTable([
          { label: '商品', render: r => r.title },
          { label: '数量', key: 'quantity' },
          { label: '实付', render: r => '¥' + r.item_paid_amount },
          { label: '已退', render: r => '¥' + r.refunded_amount },
          { label: '售后状态', render: r => statusTag(r.after_sales_status) },
        ], d.items),
      ]);
    } catch (e) { toastErr(e.message); }
  }
  window.__showOrderDetail = showDetail;   // 供列表锚点调用
}

function toastErr(msg) {
  import('../ui.js').then(({ el }) => {
    const t = el('div', { class: 'toast err' }, [msg]);
    document.getElementById('toasts').append(t);
    setTimeout(() => t.remove(), 4000);
  });
}

/* ---------- 售后管理 ---------- */
const AS_FILTERS = [
  ['', '全部'], ['pending_review', '待审核'], ['approved', '已批准'], ['refunding', '退款中'],
  ['refunded', '已退款'], ['execution_failed', '执行失败'], ['rejected', '已拒绝'],
];

export async function renderAftersales(root) {
  root.append(pageHeader('售后管理', '申请、审核、执行与状态流转'));

  // 申请售后面板（产品功能：旧版遗漏，本轮补齐）
  const applyBox = el('div', { class: 'card', style: 'margin-bottom:14px' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:8px' }, ['申请售后']),
    el('div', { class: 'tools' }, [
      el('input', { id: 'asOrderNo', placeholder: '订单号 ORD…', value: 'ORD20261101000001', style: 'width:200px' }),
      el('select', { id: 'asType2' }, [
        el('option', { value: 'refund_only' }, ['仅退款']),
        el('option', { value: 'return_refund' }, ['退货退款']),
        el('option', { value: 'exchange' }, ['换货']),
        el('option', { value: 'repair' }, ['维修']),
      ]),
      el('input', { id: 'asReason', value: 'no_reason', style: 'width:120px', title: '原因代码' }),
      el('input', { id: 'asQty', type: 'number', value: '1', min: '1', style: 'width:70px', title: '数量' }),
      el('button', { class: 'btn sm', id: 'btnAS' }, ['提交申请']),
    ]),
    el('div', { id: 'asResult', style: 'font-size:12.5px; color:var(--fg-sub)' }),
  ]);
  root.append(applyBox);
  applyBox.querySelector('#btnAS').addEventListener('click', async () => {
    const resBox = applyBox.querySelector('#asResult');
    const btn = applyBox.querySelector('#btnAS');
    btn.disabled = true;
    try {
      const d = await api.post('/aftersales', {
        order_no: applyBox.querySelector('#asOrderNo').value.trim(),
        type: applyBox.querySelector('#asType2').value,
        reason_code: applyBox.querySelector('#asReason').value.trim(),
        scope: 'item', quantity: +(applyBox.querySelector('#asQty').value || 1),
        order_item_id: +(applyBox.querySelector('#asQty').value ? 1 : null) || null,
        responsibility: ['quality', 'damaged'].includes(applyBox.querySelector('#asReason').value) ? 'merchant' : 'buyer',
        is_quality_issue: ['quality', 'damaged'].includes(applyBox.querySelector('#asReason').value),
        client_msg_id: 'as-' + Date.now(),
      });
      resBox.textContent = `单号 ${d.request_no || '-'} · 结果 ${d.result} · 金额 ¥${d.amount} · 状态 ${d.status}`;
      if (d.approval_id) resBox.textContent += ` · 需 tier${d.tier} 审批 (approval_id=${d.approval_id})`;
      await load(root.querySelector('#tkStatus') ? '' : '');
    } catch (e) {
      resBox.textContent = '申请失败: ' + e.message;
    } finally { btn.disabled = false; }
  });

  const filter = el('div', { class: 'tools' }, AS_FILTERS.map(([v, label]) =>
    el('button', { class: 'btn ghost sm', 'data-v': v,
                   onclick: (e) => load(v, e.target) }, [label])));
  filter.querySelector('[data-v=""]').classList.add('btn');
  const listBox = el('div', {});
  root.append(el('div', { class: 'card' }, [filter, listBox]));
  let activeBtn = filter.querySelector('[data-v=""]');
  if (activeBtn) activeBtn.style.background = 'var(--primary-weak)';

  async function load(status, btn) {
    if (btn) { filter.querySelectorAll('button').forEach(b => b.style.background = '');
               btn.style.background = 'var(--primary-weak)'; }
    const q = new URLSearchParams({ limit: '50' });
    if (status) q.set('status', status);
    listBox.replaceChildren(emptyState('加载中…'));
    try {
      const d = await api.get('/aftersales?' + q.toString());
      listBox.replaceChildren(dataTable([
        { label: '售后单号', render: r => el('a', { href: '#/aftersales',
            onclick: (e) => { e.preventDefault(); showDetail(r.request_no); } }, [r.request_no]) },
        { label: '类型', key: 'type' },
        { label: '状态', render: r => statusTag(r.status) },
        { label: '金额', render: r => '¥' + r.amount },
        { label: '审批', key: 'tier' },
        { label: '申请时间', render: r => (r.created_at || '').slice(0, 19).replace('T', ' ') },
      ], d.items));
    } catch (e) { listBox.replaceChildren(emptyState('加载失败: ' + e.message)); }
  }
  await load('');

  async function showDetail(no) {
    try {
      const d = await api.get('/aftersales/' + no);
      const nodes = [
        el('div', {}, [statusTag(d.status), el('span', { style: 'margin-left:10px; font-size:12.5px; color:var(--fg-sub)' },
          [`类型 ${d.type} · 原因 ${d.reason_code}`])]),
        el('div', { class: 'card', style: 'margin-top:10px' }, [
          el('div', {}, [`申请金额: ¥${d.applied_amount}`]),
          el('div', {}, [`批准金额: ¥${d.approved_amount ?? '-'}`]),
          el('div', {}, [`已退金额: ¥${d.refunded_amount}`]),
        ]),
      ];
      if (d.events?.length) {
        nodes.push(el('h3', { style: 'font-size:13px; margin:12px 0 6px' }, ['状态流转']));
        nodes.push(dataTable([
          { label: '流转', render: r => `${r.from ?? '∅'} → ${r.to}` },
          { label: '操作者', key: 'operator' },
          { label: '备注', key: 'remark' },
          { label: '时间', render: r => (r.at || '').slice(0, 19).replace('T', ' ') },
        ], d.events));
      }
      drawer('售后详情 ' + d.request_no, nodes);
    } catch (e) { toastErr(e.message); }
  }
}

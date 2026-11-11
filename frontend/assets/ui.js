/* 公共组件（无构建、函数式创建 DOM） */
export function el(tag, attrs = {}, children = []) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs)) {
    if (k === 'class') node.className = v;
    else if (k === 'html') node.innerHTML = v;
    else if (k.startsWith('on') && typeof v === 'function') node.addEventListener(k.slice(2), v);
    else if (v !== undefined && v !== null) node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    node.append(c instanceof Node ? c : document.createTextNode(String(c ?? '')));
  }
  return node;
}

export function statusTag(status) {
  const map = {
    delivered: ['ok', '已签收'], shipped: ['info', '运输中'], pending: ['warn', '待处理'],
    paid: ['ok', '已支付'],
    pending_review: ['warn', '待审核'], approved: ['info', '已批准'],
    refunding: ['info', '退款中'], refunded: ['ok', '已退款'],
    execution_failed: ['err', '执行失败'], rejected: ['err', '已拒绝'],
    completed: ['ok', '已完成'], closed: ['dim', '已关闭'],
    succeeded: ['ok', '成功'], processing: ['info', '处理中'],
    unknown: ['warn', '结果未知'], failed: ['err', '失败'],
    not_sent: ['dim', '未发送'], cancelled: ['dim', '已取消'],
    running: ['info', '运行中'], interrupted: ['warn', '待审批'],
    escalated: ['err', '已升级'], active: ['ok', '启用'],
  };
  const [cls, label] = map[status] || ['dim', status || '-'];
  return el('span', { class: `tag ${cls}` }, [label]);
}

export function statCard(label, value, sub, valueClass = '') {
  return el('div', { class: 'card stat' }, [
    el('div', { class: 'label' }, [label]),
    el('div', { class: `value ${valueClass}` }, [value]),
    sub ? el('div', { class: 'sub' }, [sub]) : null,
  ]);
}

export function dataTable(columns, rows) {
  const wrap = el('div', { class: 'table-wrap' });
  const table = el('table', { class: 'dt' });
  table.append(el('thead', {}, [el('tr', {}, columns.map(c =>
    el('th', {}, [c.label])))]));
  const tbody = el('tbody', {});
  if (!rows.length) {
    tbody.append(el('tr', {}, [el('td', { colspan: String(columns.length), class: 'empty' },
      ['暂无数据'])]));
  }
  for (const row of rows) {
    const tr = el('tr', {});
    for (const c of columns) {
      tr.append(el('td', {}, [c.render ? c.render(row) : String(row[c.key] ?? '-')]));
    }
    tbody.append(tr);
  }
  table.append(tbody);
  wrap.append(table);
  return wrap;
}

export function confirmDialog(title, message, okLabel = '确认') {
  return new Promise((resolve) => {
    const mask = el('div', { class: 'modal-mask' });
    const box = el('div', { class: 'modal' }, [
      el('h3', {}, [title]),
      el('p', { style: 'color:var(--fg-sub); font-size:13px' }, [message]),
      el('div', { style: 'display:flex; gap:8px; justify-content:flex-end' }, [
        el('button', { class: 'btn ghost', onclick: () => { mask.remove(); resolve(false); } }, ['取消']),
        el('button', { class: 'btn danger', onclick: () => { mask.remove(); resolve(true); } }, [okLabel]),
      ]),
    ]);
    mask.append(box);
    document.body.append(mask);
  });
}

export function emptyState(text = '暂无数据') {
  return el('div', { class: 'empty' }, [text]);
}

export function pageHeader(title, sub, actions = []) {
  return el('div', { style: 'display:flex; align-items:flex-start; gap:12px; margin-bottom:14px' }, [
    el('div', { style: 'flex:1' }, [
      el('h1', { style: 'font-size:20px' }, [title]),
      sub ? el('div', { style: 'color:var(--fg-sub); font-size:12.5px; margin-top:2px' }, [sub]) : null,
    ]),
    el('div', { style: 'display:flex; gap:8px' }, actions),
  ]);
}

export function drawer(title, contentNodes) {
  const mask = el('div', { class: 'modal-mask', style: 'place-items:stretch; justify-content:flex-end' });
  const box = el('div', { class: 'drawer' }, [
    el('div', { style: 'display:flex; align-items:center; justify-content:space-between; margin-bottom:12px' }, [
      el('h3', {}, [title]),
      el('button', { class: 'btn ghost sm', onclick: () => mask.remove() }, ['关闭']),
    ]),
    ...contentNodes,
  ]);
  mask.append(box);
  mask.addEventListener('click', (e) => { if (e.target === mask) mask.remove(); });
  document.body.append(mask);
  return mask;
}

export function loading() {
  return el('div', {}, [
    el('div', { class: 'skel' }), el('div', { class: 'skel', style: 'margin-top:10px' }),
  ]);
}

/* 审批中心 + 知识库 + 数据分析 + 系统管理 */
import { api, getMe } from '../api.js';
import { el, dataTable, statusTag, confirmDialog, pageHeader, emptyState } from '../ui.js';
import { lineChart, barChart, donutChart } from '../charts.js';

/* ---------- 审批中心 ---------- */
export async function renderApprovals(root) {
  root.append(pageHeader('审批中心', '待审批任务与决策'));
  const list = el('div', {});
  const card = el('div', { class: 'card' }, [list]);
  root.append(card);

  async function load() {
    list.replaceChildren(emptyState('加载中…'));
    try {
      const d = await api.get('/approvals?status=pending');
      list.replaceChildren(dataTable([
        { label: '审批 ID', key: 'id' },
        { label: '审批单号', key: 'approval_no' },
        { label: '金额', render: r => '¥' + r.amount },
        { label: '级别', render: r => `tier${r.tier}` },
        { label: '风险分', key: 'risk_score' },
        { label: '状态', render: r => statusTag(r.status) },
      ], d.items));
    } catch (e) { list.replaceChildren(emptyState('加载失败: ' + e.message)); }
  }

  async function decide(id, approve) {
    const comment = approve ? '凭证齐全，同意退款' : '凭证不足，驳回';
    const ok = await confirmDialog(approve ? '通过审批' : '驳回审批',
      `确认对审批 #${id} 执行「${approve ? '通过' : '驳回'}」？操作将触发退款执行且不可撤销。`,
      approve ? '通过' : '驳回');
    if (!ok) return;
    try {
      const d = await api.post(`/approvals/${id}/decide`, { approve, comment });
      toastOk(`审批 #${id} 完成: ${JSON.stringify(d.execution || d.status)}`);
      await load();
    } catch (e) { toastErr(e.message); }
  }
  void decide;
  await load();

  // 决策交互放详情行内（点击行弹出确认）
  list.addEventListener('click', async (e) => {
    const tr = e.target.closest('tr');
    if (!tr) return;
    const idCell = tr.querySelector('td');
    if (!idCell) return;
    const id = parseInt(idCell.textContent, 10);
    if (!id) return;
    await decide(id, true);
  });
}

/* ---------- 知识库 ---------- */
export async function renderKb(root) {
  root.append(pageHeader('知识库', '文档列表与检索测试'));
  const listBox = el('div', {});
  const searchBox = el('div', { class: 'card', style: 'margin-bottom:14px' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['检索测试']),
    el('div', { class: 'tools' }, [
      el('input', { id: 'kbQ', placeholder: '输入检索关键词…', style: 'width:280px' }),
      el('button', { class: 'btn sm', id: 'kbGo' }, ['search']),
    ]),
    el('div', { id: 'kbResult' }),
  ]);
  root.append(searchBox, el('div', { class: 'card' }, [listBox]));

  /* 上传与管理面板（需 kb:manage 权限；接口真实：POST /kb/documents/upload） */
  let canManage = false;
  try { canManage = (getMe()?.permissions || []).includes('kb:manage'); } catch { /* 忽略 */ }
  if (canManage) {
    const uploadBox = el('div', { class: 'card', style: 'margin-bottom:14px' }, [
      el('h3', { style: 'font-size:14px; margin-bottom:8px' }, ['上传文档']),
      el('div', { style: 'color:var(--fg-faint); font-size:12px; margin-bottom:8px' },
        ['支持 TXT / Markdown / PDF / DOCX，最大 5MB；解析后自动分块并（embedding 可用时）建立向量索引']),
      el('div', { class: 'tools' }, [
        el('input', { id: 'kbFile', type: 'file', accept: '.txt,.md,.pdf,.docx',
                     style: 'font-size:12.5px' }),
        el('input', { id: 'kbTitle', placeholder: '文档标题（可选）', style: 'width:180px' }),
        el('button', { class: 'btn sm', id: 'kbUp' }, ['上传']),
      ]),
      el('div', { id: 'kbUpResult', style: 'font-size:12.5px; color:var(--fg-sub)' }),
    ]);
    root.append(uploadBox);
    uploadBox.querySelector('#kbUp').addEventListener('click', async () => {
      const input = uploadBox.querySelector('#kbFile');
      const file = input.files?.[0];
      const resBox = uploadBox.querySelector('#kbUpResult');
      const btn = uploadBox.querySelector('#kbUp');
      if (!file) { resBox.textContent = '请选择文件'; return; }
      if (file.size > 5 * 1024 * 1024) { resBox.textContent = '超过 5MB 限制'; return; }
      btn.disabled = true;
      resBox.textContent = '上传解析中…';
      try {
        const fd = new FormData();
        fd.append('file', file);
        if (uploadBox.querySelector('#kbTitle').value.trim())
          fd.append('title', uploadBox.querySelector('#kbTitle').value.trim());
        const token = localStorage.getItem('svc_token');
        const resp = await fetch('/api/v1/kb/documents/upload', {
          method: 'POST', headers: { Authorization: 'Bearer ' + token }, body: fd });
        const d = await resp.json();
        if (!resp.ok) { resBox.textContent = '上传失败: ' + (d?.error?.message || resp.status); return; }
        resBox.textContent = `✓ ${d.doc_no} · ${d.chunks} 个分块 · 索引 ${d.index_status}`;
        input.value = '';
        await loadDocs();
      } catch (e) { resBox.textContent = '上传失败: ' + e.message; }
      finally { btn.disabled = false; }
    });
  }

  async function loadDocs() {
    try {
      const d = await api.get('/kb/documents');
      listBox.replaceChildren(dataTable([
        { label: '文档号', key: 'doc_no' },
        { label: '标题', key: 'title' },
        { label: '分类', key: 'category' },
        { label: '分块数', key: 'chunk_count' },
        ...(canManage ? [{ label: '操作', render: r => el('div', { class: 'tools' }, [
          el('button', { class: 'btn ghost sm', onclick: async () => {
            if (!await confirmDialog('停用文档', `停用 ${r.doc_no} 后检索不可见，确认？`, '停用')) return;
            try { await api.post(`/kb/documents/${r.doc_no}/archive`, {}); await loadDocs(); }
            catch (e) { alert(e.message); }
          } }, ['停用']),
          el('button', { class: 'btn ghost sm', onclick: async () => {
            if (!await confirmDialog('删除文档', `永久删除 ${r.doc_no} 及其分块，确认？`, '删除')) return;
            try { await api.delete(`/kb/documents/${r.doc_no}`); await loadDocs(); }
            catch (e) { alert(e.message); }
          } }, ['删除']),
          el('button', { class: 'btn ghost sm', onclick: async () => {
            try {
              const d2 = await api.post(`/kb/documents/${r.doc_no}/reindex`, {});
              alert(`重建完成: ${d2.index_status || ('indexed ' + (d2.indexed ?? ''))}`);
            } catch (e) { alert(e.message); }
          } }, ['重建索引']),
        ]) }] : []),
      ], d.items));
    } catch (e) { listBox.replaceChildren(emptyState('加载失败: ' + e.message)); }
  }
  root.querySelector('#kbGo').addEventListener('click', async () => {
    const q = root.querySelector('#kbQ').value.trim();
    if (!q) return;
    const box = root.querySelector('#kbResult');
    box.replaceChildren(emptyState('检索中…'));
    try {
      const d = await api.post('/kb/search', { query: q, top_k: 5 });
      if (!d.items.length) {
        box.replaceChildren(el('div', { class: 'empty' }, [
          `无命中（${d.degraded || 'no_match'}）——检索能力边界如实返回`,
        ]));
        return;
      }
      box.replaceChildren(dataTable([
        { label: '文档', key: 'doc_no' },
        { label: '标题', key: 'title' },
        { label: '片段', key: 'snippet' },
      ], d.items));
    } catch (e) { box.replaceChildren(emptyState('检索失败: ' + e.message)); }
  });
  await loadDocs();
}

/* ---------- 数据分析 ---------- */
export async function renderAnalytics(root) {
  root.append(pageHeader('数据分析', '业务趋势与 Agent 运行指标（真实聚合数据）'));
  const box = el('div', {}, [emptyState('加载中…')]);
  root.append(box);
  const d = await api.get('/stats/analytics?days=7');
  const labels = Object.keys(d.trend.chats);
  box.replaceChildren(
    el('div', { class: 'grid cols-3', style: 'margin-bottom:14px' }, [
      statCardX('Agent 运行', d.agent_runs.total, `成功率 ${d.agent_runs.success_rate ?? '-'}%`),
      statCardX('会话总数', labels.reduce((s, k) => s + d.trend.chats[k], 0), `${d.days} 天`),
      statCardX('售后申请', labels.reduce((s, k) => s + d.trend.aftersales[k], 0), `${d.days} 天`),
    ]),
    el('div', { class: 'card', style: 'margin-bottom:14px' }, [
      el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['业务趋势（近 7 天）']),
      lineChart(labels, [
        { name: '会话', points: labels.map(k => ({ y: d.trend.chats[k] })) },
        { name: '售后', points: labels.map(k => ({ y: d.trend.aftersales[k] })) },
        { name: '订单', points: labels.map(k => ({ y: d.trend.orders[k] })) },
      ]),
    ]),
    el('div', { class: 'grid cols-2' }, [
      el('div', { class: 'card' }, [
        el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['工具调用统计']),
        Object.keys(d.tools).length
          ? barChart(Object.entries(d.tools).map(([k, v]) => ({ label: k, value: v.total })))
          : emptyState('暂无工具调用记录'),
      ]),
      el('div', { class: 'card' }, [
        el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['退款结果分布']),
        Object.keys(d.refunds).length
          ? donutChart(Object.entries(d.refunds).map(([k, v]) => ({ label: k, value: v })))
          : emptyState('暂无退款记录'),
      ]),
    ]),
  );
}

function statCardX(label, value, sub) {
  return el('div', { class: 'card stat' }, [
    el('div', { class: 'label' }, [label]),
    el('div', { class: 'value' }, [String(value)]),
    el('div', { class: 'sub' }, [sub]),
  ]);
}

/* ---------- 系统管理 ---------- */
export async function renderAdmin(root, me) {
  root.append(pageHeader('系统管理', '用户、审计、规则配置'));
  const tabs = el('div', { class: 'tools' }, ['用户', '审计日志', '规则配置'].map((t, i) =>
    el('button', { class: 'btn ghost sm', 'data-tab': String(i) }, [t])));
  const box = el('div', { class: 'card' });
  root.append(tabs, box);

  async function show(tab) {
    tabs.querySelectorAll('button').forEach((b, i) => b.style.background = i === tab ? 'var(--primary-weak)' : '');
    box.replaceChildren(emptyState('加载中…'));
    try {
      if (tab === 0) {
        const d = await api.get('/admin/users');
        box.replaceChildren(dataTable([
          { label: '工号', key: 'user_no' }, { label: '昵称', key: 'nickname' },
          { label: '手机号', key: 'phone' },
          { label: '角色', render: r => r.roles.join(', ') || '-' },
          { label: '状态', render: r => statusTag(r.status) },
        ], d.items));
      } else if (tab === 1) {
        const d = await api.get('/admin/audit?limit=30');
        box.replaceChildren(dataTable([
          { label: '操作', key: 'action' },
          { label: '对象', render: r => `${r.resource_type}:${r.resource_id}` },
          { label: '结果', render: r => statusTag(r.result === 'success' ? 'ok' : 'err') },
          { label: '时间', render: r => (r.at || '').slice(0, 19).replace('T', ' ') },
        ], d.items));
      } else {
        const d = await api.get('/admin/rules');
        box.replaceChildren(dataTable([
          { label: '规则', key: 'rule_code' },
          { label: '参数', render: r => JSON.stringify(r.params) },
        ], d.items));
      }
    } catch (e) { box.replaceChildren(emptyState('加载失败: ' + e.message + (e.status === 403 ? '（需要 audit:read / rule:manage 权限）' : ''))); }
  }
  tabs.addEventListener('click', (e) => {
    if (e.target.dataset.tab !== undefined) show(+e.target.dataset.tab);
  });
  await show(0);
  void me;
}

function toastOk(msg) {
  const t = el('div', { class: 'toast ok' }, [msg]);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), 4000);
}
function toastErr(msg) {
  const t = el('div', { class: 'toast err' }, [msg]);
  document.getElementById('toasts').append(t);
  setTimeout(() => t.remove(), 4000);
}

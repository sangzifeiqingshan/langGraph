/* 智能客服工作台：会话列表 + 聊天（真实 LangGraph + SSE） */
import { api, chatStream, getToken } from '../api.js';
import { el, emptyState } from '../ui.js';

const authHeaders = (extra = {}) => getToken()
  ? { Authorization: 'Bearer ' + getToken(), ...extra } : extra;

let convId = localStorage.getItem('svc_conv') || '';
let msgSeq = 0;

export async function renderChat(root) {
  const grid = el('div', { class: 'chat-grid' });

  /* 左：会话列表 */
  const convPanel = el('div', { class: 'card' }, [
    el('h3', { style: 'font-size:14px; margin-bottom:10px' }, ['会话']),
    el('button', { class: 'btn sm', style: 'width:100%; margin-top:0',
                   onclick: () => { convId = ''; renderConvArea(); term('已切换到新会话'); } }, ['+ 新建会话']),
    el('div', { class: 'conv-list', id: 'convList' }, [emptyState('加载中…')]),
  ]);

  /* 中：聊天 */
  const chatPanel = el('div', { class: 'card chat-box' }, [
    el('div', { style: 'display:flex; align-items:center; justify-content:space-between; margin-bottom:10px' }, [
      el('h3', { style: 'font-size:14px; margin:0' }, ['AI 对话']),
      el('button', { class: 'btn ghost sm', id: 'btnHuman' }, ['转人工']),
    ]),
    el('div', { class: 'chat-scroll', id: 'chatScroll' }),
    el('div', { class: 'chat-input' }, [
      el('input', { id: 'chatMsg', placeholder: '输入消息，Enter 发送',
                    onkeydown: (e) => { if (e.key === 'Enter') $('btnSend2').click(); } }),
      el('button', { class: 'btn', id: 'btnSend2' }, ['发送']),
    ]),
  ]);

  root.append(convPanel, chatPanel);

  // 转人工快捷入口（与输入"转人工"等价的确定性规则路径；创建工单由后端完成）
  chatPanel.querySelector('#btnHuman').addEventListener('click', () => {
    const input = chatPanel.querySelector('#chatMsg');
    input.value = '转人工客服';
    $('btnSend2').click();
  });

  const scroll = chatPanel.querySelector('#chatScroll');
  const addBubble = (role, text) => {
    const b = el('div', { class: `bubble ${role}` }, [text]);
    if (role === 'ai' && text) {
      const copy = el('button', { class: 'btn ghost sm',
                                  style: 'display:block; margin-top:6px; font-size:11px',
                                  title: '复制本条回答' }, ['复制']);
      copy.addEventListener('click', () => {
        navigator.clipboard?.writeText(b.textContent.replace('复制', '')).then(
          () => { copy.textContent = '已复制'; setTimeout(() => { copy.textContent = '复制'; }, 1500); },
          () => {});
      });
      b.append(copy);
    }
    scroll.append(b);
    scroll.scrollTop = scroll.scrollHeight;
    return b;
  };

  function term(text) { addBubble('ai', text); }

  async function loadConversations() {
    try {
      const d = await api.get('/chat/conversations?limit=20');
      const list = convPanel.querySelector('#convList');
      list.replaceChildren();
      if (!d.items.length) { list.append(emptyState('暂无会话')); return; }
      for (const c of d.items) {
        list.append(el('div', {
          class: 'conv-item' + (c.conversation_id === convId ? ' active' : ''),
          onclick: () => { convId = c.conversation_id;
                           localStorage.setItem('svc_conv', convId);
                           renderConvArea(); loadMessages(c.conversation_id); },
        }, [
          el('div', {}, [c.conversation_id.slice(0, 13) + '…']),
          el('div', { style: 'color:var(--fg-faint); font-size:11px' },
             [`${c.channel} · ${c.messages} 条 · ${c.last_message_at ? c.last_message_at.slice(5, 16) : c.started_at.slice(5, 16)}`]),
        ]));
      }
    } catch { convPanel.querySelector('#convList').replaceChildren(emptyState('加载失败')); }
  }

  async function loadMessages(cid) {
    try {
      const d = await api.get(`/chat/conversations/${cid}/messages?limit=50`);
      scroll.replaceChildren();
      for (const m of (d.items || [])) addBubble(m.role === 'user' ? 'user' : 'ai', m.content);
    } catch { scroll.replaceChildren(emptyState('加载失败')); }
  }

  async function send() {
    const input = chatPanel.querySelector('#chatMsg');
    const text = input.value.trim();
    if (!text) return;
    input.value = '';
    addBubble('user', text);
    const streamBubble = addBubble('ai', '');
    const btn = chatPanel.querySelector('#btnSend2');
    btn.disabled = true;
    try {
      await chatStream({
        message: text, conversationId: convId || null,
        clientMsgId: 'c-' + Date.now(),
        onEvent: (ev, d) => {
          if (ev === 'node' && d.status === 'done')
            addBubble('ai', `[route] ${d.route} (graph: ${d.graph_route})`);
          if (ev === 'token') { streamBubble.textContent += d.delta || '';
                                scroll.scrollTop = scroll.scrollHeight; }
          if (ev === 'meta' && d.degraded) streamBubble.textContent += '\n[模板降级模式]';
          if (ev === 'error') termError(`[${d.code}] ${d.message}`);
          if (ev === 'done') { convId = d.conversation_id;
                               localStorage.setItem('svc_conv', convId); }
        },
      });
      if (!streamBubble.textContent) streamBubble.textContent = '（无回复）';
      loadConversations();
    } catch (e) {
      streamBubble.textContent += '\n[连接中断: ' + e.message + ']';
      termError('SSE 失败: ' + e.message);
    } finally { btn.disabled = false; }
  }
  function termError(t) { addBubble('ai', '✗ ' + t); }
  chatPanel.querySelector('#btnSend2').addEventListener('click', send);

  await loadConversations();
  if (convId) await loadMessages(convId);
  else scroll.replaceChildren(el('div', { class: 'empty' }, ['开始新对话吧']));
  void msgSeq;
}

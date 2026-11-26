/* 统一 API 封装：认证、错误信封、401 处理 */
const BASE = (location.origin.includes(':8180') ? 'http://localhost:8100' : '') + '/api/v1';

export const getToken = () => localStorage.getItem('svc_token') || '';
export const setToken = (t) => localStorage.setItem('svc_token', t);
export const clearToken = () => localStorage.removeItem('svc_token');

export const getMe = () => JSON.parse(sessionStorage.getItem('svc_me') || 'null');
export const setMe = (me) => sessionStorage.setItem('svc_me', JSON.stringify(me));

export class ApiError extends Error {
  constructor(code, message, status) {
    super(message); this.code = code; this.status = status;
  }
}

async function request(method, path, data) {
  const headers = {};
  if (getToken()) headers.Authorization = 'Bearer ' + getToken();
  if (data !== undefined) headers['Content-Type'] = 'application/json';
  const res = await fetch(BASE + path, {
    method, headers,
    body: data === undefined ? undefined : JSON.stringify(data),
  });
  const body = await res.json().catch(() => null);
  if (res.status === 401) {
    clearToken(); setMe(null);
    throw new ApiError(body?.error?.code || 'UNAUTHORIZED',
                       body?.error?.message || '登录已过期，请重新登录', 401);
  }
  if (!res.ok) {
    throw new ApiError(body?.error?.code || 'HTTP_' + res.status,
                       body?.error?.message || ('HTTP ' + res.status), res.status);
  }
  return body;
}

export const api = {
  get: (p) => request('GET', p),
  post: (p, d) => request('POST', p, d ?? {}),
  put: (p, d) => request('PUT', p, d ?? {}),
  delete: (p) => request('DELETE', p),
};

/** SSE 流式对话；onEvent(event, data) 回调。支持 abort。 */
export async function chatStream({ message, conversationId, clientMsgId, onEvent, signal }) {
  const headers = { 'Content-Type': 'application/json' };
  if (getToken()) headers.Authorization = 'Bearer ' + getToken();
  const res = await fetch(BASE + '/chat/stream', {
    method: 'POST', signal, headers,
    body: JSON.stringify({ message, conversation_id: conversationId || null,
                           client_msg_id: clientMsgId }),
  });
  const reader = res.body.getReader();
  const dec = new TextDecoder('utf-8');
  let buf = '';
  while (true) {
    const { value, done } = await reader.read();
    if (done) break;
    buf += dec.decode(value, { stream: true });
    const frames = buf.split('\n\n'); buf = frames.pop();
    for (const frame of frames) {
      const evLine = frame.split('\n').find(l => l.startsWith('event:'));
      const dataLine = frame.split('\n').find(l => l.startsWith('data:'));
      if (!dataLine) continue;
      let payload = {}; try { payload = JSON.parse(dataLine.slice(5).trim()); } catch {}
      onEvent((evLine || '').slice(6).trim(), payload);
    }
  }
}

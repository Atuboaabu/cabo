/**
 * Hub Auth API client. Same-origin `/v1` requests are proxied to the hub
 * backend by the dev server; the session token stays in an HttpOnly cookie.
 */
const NETWORK_ERROR = {
  code: 'NETWORK_ERROR',
  message: '无法连接服务器，请稍后再试'
};

const MESSAGES = {
  INVALID_CREDENTIALS: '邮箱或密码不正确',
  SESSION_INVALID: '登录状态已失效，请重新登录',
  INVALID_VERIFICATION_CODE: '验证码错误或已过期',
  DISPLAY_NAME_TAKEN: '该昵称已被使用',
  EMAIL_ALREADY_REGISTERED: '该邮箱已注册，请直接登录',
  RATE_LIMITED: '操作过于频繁，请稍后再试',
  INVALID_RETURN_TARGET: '返回地址不受信任',
  UNTRUSTED_ORIGIN: '请求来源不受信任',
  INVALID_REQUEST: '填写内容不符合要求，请检查昵称、邮箱、密码和验证码格式',
  SERVICE_UNAUTHORIZED: '服务凭证无效'
};

function messageFor(code, detail) {
  return MESSAGES[code] || detail || '请求失败，请稍后再试';
}

async function call(path, { method = 'GET', body } = {}) {
  let response;
  try {
    response = await fetch(path, {
      method,
      credentials: 'include',
      headers: body === undefined ? undefined : { 'Content-Type': 'application/json' },
      body: body === undefined ? undefined : JSON.stringify(body)
    });
  } catch {
    return { ok: false, status: 0, error: NETWORK_ERROR };
  }

  let data = null;
  if (response.status !== 204) {
    try { data = await response.json(); } catch { data = null; }
  }

  if (response.ok) {
    return { ok: true, status: response.status, data };
  }

  const code = data && typeof data.code === 'string' ? data.code : 'REQUEST_FAILED';
  const detail = data && typeof data.message === 'string' ? data.message : undefined;
  return {
    ok: false,
    status: response.status,
    error: { code, message: messageFor(code, detail) }
  };
}

function toSession(user) {
  if (!user || typeof user.id !== 'string' || typeof user.display_name !== 'string') {
    return null;
  }
  return { id: user.id, displayName: user.display_name };
}

export function createApiAuthService() {
  return {
    mode: 'api',

    async session() {
      const result = await call('/v1/auth/me');
      return result.ok ? toSession(result.data) : null;
    },

    async requestCode(email) {
      return call('/v1/auth/verification-codes', {
        method: 'POST',
        body: { email_address: email, purpose: 'registration' }
      });
    },

    async register({ displayName, email, code, password }) {
      return call('/v1/auth/register', {
        method: 'POST',
        body: {
          display_name: displayName,
          email,
          password,
          verification_code: code
        }
      });
    },

    async login({ email, password }) {
      const result = await call('/v1/auth/login', {
        method: 'POST',
        body: { email, password }
      });
      if (result.ok) {
        result.session = toSession(result.data.user);
      }
      return result;
    },

    async logout() {
      return call('/v1/auth/logout', { method: 'POST' });
    },

    async continueTo(returnTo) {
      const query = returnTo ? `?return_to=${encodeURIComponent(returnTo)}` : '';
      const result = await call(`/v1/auth/continue${query}`);
      return result.ok
        ? { ok: true, redirectTo: result.data.redirect_to }
        : result;
    }
  };
}

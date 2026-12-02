/**
 * Browser-only mock of the future hub Auth API.
 * Demo only: accounts and the active session live in localStorage on this
 * browser. Never use this as a security boundary or with real credentials.
 */
export const ACCOUNTS_KEY = 'hub.accounts';
export const SESSION_KEY = 'hub.session';

export function safeLocalStorage() {
  try {
    const storage = globalThis.localStorage;
    storage.getItem(SESSION_KEY);
    return storage;
  } catch {
    const memory = new Map();
    return {
      getItem: (key) => (memory.has(key) ? memory.get(key) : null),
      setItem: (key, value) => { memory.set(key, String(value)); },
      removeItem: (key) => { memory.delete(key); }
    };
  }
}

export function isEmail(value) {
  return /^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(value);
}

function fail(code, message) {
  return { ok: false, error: { code, message } };
}

export function createMockAuth(storage) {
  if (!storage || typeof storage.getItem !== 'function') {
    throw new TypeError('createMockAuth requires a storage implementation');
  }

  function readJson(key, fallback) {
    try {
      const raw = storage.getItem(key);
      return raw === null ? fallback : JSON.parse(raw);
    } catch { return fallback; }
  }

  function readAccounts() {
    const list = readJson(ACCOUNTS_KEY, []);
    if (!Array.isArray(list)) return [];
    return list.filter((account) =>
      account && typeof account.nickname === 'string' &&
      typeof account.email === 'string' && typeof account.password === 'string');
  }

  return {
    session() {
      const session = readJson(SESSION_KEY, null);
      if (!session || typeof session.nickname !== 'string' || typeof session.email !== 'string') return null;
      return { nickname: session.nickname, email: session.email };
    },

    register({ nickname, email, code, password, confirmPassword } = {}) {
      const name = String(nickname ?? '').trim();
      const mail = String(email ?? '').trim().toLowerCase();
      if (!name) return fail('INVALID_NICKNAME', '请填写用户昵称');
      if (!isEmail(mail)) return fail('INVALID_EMAIL', '邮箱格式不正确');
      if (!/^\d{6}$/.test(String(code ?? ''))) return fail('INVALID_CODE', '请输入 6 位数字验证码');
      if (!String(password ?? '')) return fail('INVALID_PASSWORD', '请设置密码');
      if (String(password) !== String(confirmPassword ?? '')) {
        return fail('PASSWORD_MISMATCH', '两次输入的密码不一致');
      }
      const accounts = readAccounts();
      if (accounts.some((account) => account.email === mail)) {
        return fail('EMAIL_TAKEN', '该邮箱已注册，请直接登录');
      }
      if (accounts.some((account) => account.nickname.toLowerCase() === name.toLowerCase())) {
        return fail('NICKNAME_TAKEN', '该昵称已被使用');
      }
      accounts.push({ nickname: name, email: mail, password: String(password) });
      storage.setItem(ACCOUNTS_KEY, JSON.stringify(accounts));
      return { ok: true };
    },

    login({ email, password } = {}) {
      const mail = String(email ?? '').trim().toLowerCase();
      const account = readAccounts().find((item) =>
        item.email === mail && item.password === String(password ?? ''));
      if (!account) return fail('BAD_CREDENTIALS', '邮箱或密码不正确');
      const session = { nickname: account.nickname, email: account.email };
      storage.setItem(SESSION_KEY, JSON.stringify(session));
      return { ok: true, session };
    },

    logout() {
      storage.removeItem(SESSION_KEY);
    }
  };
}

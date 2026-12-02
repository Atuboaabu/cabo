/**
 * Demo-only adapter exposing the same async surface as the real Auth API.
 * Used when the page is opened with `?mock=1` and no hub backend is running.
 */
import { createMockAuth, isEmail } from './mock-auth.js';

function fail(code, message) {
  return { ok: false, error: { code, message } };
}

export function createMockAuthService(storage, { hubOrigin = 'http://localhost:4321' } = {}) {
  const auth = createMockAuth(storage);
  const hubUrl = new URL(hubOrigin);

  return {
    mode: 'mock',

    async session() {
      const session = auth.session();
      return session
        ? { id: session.email, displayName: session.nickname, email: session.email }
        : null;
    },

    async requestCode(email) {
      return isEmail(String(email ?? '').trim())
        ? { ok: true }
        : fail('INVALID_REQUEST', '请先填写有效邮箱');
    },

    async register(payload) {
      const result = auth.register({
        nickname: payload.displayName,
        email: payload.email,
        code: payload.code,
        password: payload.password,
        confirmPassword: payload.confirmPassword
      });
      return result.ok ? { ok: true } : result;
    },

    async login({ email, password }) {
      const result = auth.login({ email, password });
      if (!result.ok) return result;
      return {
        ok: true,
        session: {
          id: result.session.email,
          displayName: result.session.nickname,
          email: result.session.email
        }
      };
    },

    async logout() {
      auth.logout();
      return { ok: true };
    },

    async continueTo(returnTo) {
      if (!returnTo) return { ok: true, redirectTo: './index.html' };
      let target;
      try {
        target = new URL(returnTo, hubUrl);
      } catch {
        return fail('INVALID_RETURN_TARGET', '返回地址不受信任');
      }
      if (target.origin !== hubUrl.origin) {
        return fail('INVALID_RETURN_TARGET', '返回地址不受信任');
      }
      return { ok: true, redirectTo: target.href };
    }
  };
}

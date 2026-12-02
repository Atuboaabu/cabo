/**
 * Hub single-sign-on session client.
 * The browser owns the HttpOnly Hub session cookie; JavaScript only reads the
 * public account projection that CABO derives from the verified Hub identity.
 *
 * Configure in the page before loading app.js:
 *   window.CABO_API_BASE_URL = 'http://localhost:8000';
 */
export const DEFAULT_AUTH_API_BASE_URL = 'http://localhost:8000';

export function getAuthApiBaseUrl(scope = globalThis) {
  const value = scope?.CABO_API_BASE_URL;
  if (value == null || value === '') return DEFAULT_AUTH_API_BASE_URL;
  if (typeof value !== 'string') throw new TypeError('API 地址配置无效');
  let url;
  try { url = new URL(value); } catch { throw new TypeError('API 地址配置无效'); }
  if (!['http:', 'https:'].includes(url.protocol) || url.username || url.password ||
      url.search || url.hash || url.pathname !== '/') {
    throw new TypeError('API 地址必须是 http(s) 服务根地址，不能包含凭据、路径、查询或片段');
  }
  return url.origin;
}

export class AuthApiError extends Error {
  constructor(message, status = 0, code = 'UNKNOWN_ERROR') {
    super(message);
    this.name = 'AuthApiError';
    this.status = status;
    this.code = code;
  }
}

function sanitizeCode(code) {
  return typeof code === 'string' && /^[A-Z][A-Z0-9_]{0,63}$/.test(code)
    ? code : 'HTTP_ERROR';
}

export function createAuthApi({ baseUrl = getAuthApiBaseUrl(), fetchImpl = globalThis.fetch } = {}) {
  // Validate explicit base URL as well, not only the global setting.
  const apiRoot = getAuthApiBaseUrl({ CABO_API_BASE_URL: baseUrl });
  if (typeof fetchImpl !== 'function') throw new TypeError('浏览器不支持网络请求');

  return {
    async getMe() {
      let response;
      try {
        response = await fetchImpl(apiRoot + '/auth/me', {
          method: 'GET',
          headers: { Accept: 'application/json' },
          credentials: 'include',
          cache: 'no-store'
        });
      } catch {
        // Never surface fetch error objects: they may contain target or request info.
        throw new AuthApiError('认证服务暂不可用，请检查网络后重试。', 0, 'NETWORK_ERROR');
      }
      if (response.status !== 200) {
        let code = 'HTTP_ERROR';
        try { code = sanitizeCode((await response.json())?.code); }
        catch { /* HTTP status still determines the fallback. */ }
        if (response.status === 401) {
          throw new AuthApiError('未登录或登录已过期。', 401, code);
        }
        if (response.status === 403) {
          throw new AuthApiError('请求来源不被允许，请检查访问地址。', 403, code);
        }
        throw new AuthApiError(
          response.status >= 500 ? '认证服务暂不可用，请稍后再试。' : '认证请求未完成，请稍后再试。',
          response.status, code
        );
      }
      let account;
      try { account = await response.json(); }
      catch { throw new AuthApiError('账号信息读取失败，请重试。', 200, 'INVALID_RESPONSE'); }
      if (!account || typeof account.id !== 'string' || typeof account.username !== 'string' ||
          typeof account.created_at !== 'string') {
        throw new AuthApiError('账号信息不完整，请重试。', 200, 'INVALID_RESPONSE');
      }
      // Return strictly public Account fields. Never read Set-Cookie or tokens.
      return { id: account.id, username: account.username, created_at: account.created_at };
    }
  };
}

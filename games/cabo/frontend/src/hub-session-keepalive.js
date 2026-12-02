// Hub owns authentication; game-side verification never renews the session
// idle window. While the CABO page is visible, ping the Hub browser endpoint
// so an active player is not signed out after the Hub idle timeout.
export const HUB_KEEPALIVE_INTERVAL_MS = 10 * 60 * 1000;

export function createHubSessionKeepalive({
  url = '/v1/auth/me',
  intervalMs = HUB_KEEPALIVE_INTERVAL_MS,
  fetchImpl = globalThis.fetch,
  setIntervalFn = globalThis.setInterval,
  clearIntervalFn = globalThis.clearInterval,
  documentRef = globalThis.document
} = {}) {
  let timer = null;
  const active = () => !documentRef || documentRef.visibilityState !== 'hidden';
  async function ping() {
    if (!active()) return false;
    try {
      const response = await fetchImpl(url, {
        method: 'GET',
        headers: { Accept: 'application/json' },
        credentials: 'include',
        cache: 'no-store'
      });
      return response.status === 200;
    } catch {
      return false;
    }
  }
  function onVisibility() {
    if (active()) void ping();
  }
  return {
    ping,
    start() {
      if (timer !== null) return;
      timer = setIntervalFn(() => { void ping(); }, intervalMs);
      documentRef?.addEventListener?.('visibilitychange', onVisibility);
      void ping();
    },
    stop() {
      if (timer === null) return;
      clearIntervalFn(timer);
      timer = null;
      documentRef?.removeEventListener?.('visibilitychange', onVisibility);
    }
  };
}

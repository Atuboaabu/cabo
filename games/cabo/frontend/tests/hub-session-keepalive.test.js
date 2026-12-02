import test from 'node:test';
import assert from 'node:assert/strict';
import { createHubSessionKeepalive, HUB_KEEPALIVE_INTERVAL_MS } from '../src/hub-session-keepalive.js';

const flush = async () => { for (let i = 0; i < 8; i++) await new Promise(resolve => setImmediate(resolve)); };

function fakeDocument(state = 'visible') {
  const listeners = {};
  return {
    visibilityState: state,
    addEventListener(type, fn) { (listeners[type] ??= []).push(fn); },
    removeEventListener(type, fn) { listeners[type] = (listeners[type] || []).filter(f => f !== fn); },
    fire(type) { (listeners[type] || []).slice().forEach(fn => fn()); },
    listenerCount(type) { return (listeners[type] || []).length; }
  };
}

function harness({ state = 'visible', status = 200, throws = false } = {}) {
  const calls = [];
  const timers = [];
  const doc = fakeDocument(state);
  const keepalive = createHubSessionKeepalive({
    fetchImpl: async (url, options) => {
      calls.push({ url, options });
      if (throws) throw Error('network');
      return { status };
    },
    setIntervalFn: (fn, ms) => { const timer = { fn, ms, cleared: false }; timers.push(timer); return timer; },
    clearIntervalFn: timer => { timer.cleared = true; },
    documentRef: doc
  });
  return { keepalive, calls, timers, doc };
}

test('ping renews the Hub session with a same-origin credentialed GET', async () => {
  const { keepalive, calls } = harness();
  assert.equal(await keepalive.ping(), true);
  assert.equal(calls.length, 1);
  assert.equal(calls[0].url, '/v1/auth/me');
  assert.equal(calls[0].options.method, 'GET');
  assert.equal(calls[0].options.credentials, 'include');
  assert.equal(calls[0].options.cache, 'no-store');
});

test('a hidden page or a failing Hub never throws and never renews', async () => {
  const hidden = harness({ state: 'hidden' });
  assert.equal(await hidden.keepalive.ping(), false);
  assert.equal(hidden.calls.length, 0, 'hidden pages do not ping the Hub');

  const failing = harness({ throws: true });
  assert.equal(await failing.keepalive.ping(), false);

  const expired = harness({ status: 401 });
  assert.equal(await expired.keepalive.ping(), false);
});

test('start renews now and every interval while visible, stop cleans up', async () => {
  const { keepalive, calls, timers, doc } = harness();
  keepalive.start();
  await flush();
  assert.equal(calls.length, 1, 'start renews immediately');
  assert.equal(timers.length, 1);
  assert.equal(timers[0].ms, HUB_KEEPALIVE_INTERVAL_MS);

  keepalive.start();
  assert.equal(timers.length, 1, 'start is idempotent');

  timers[0].fn();
  await flush();
  assert.equal(calls.length, 2, 'the interval renews the session');

  doc.visibilityState = 'hidden';
  doc.fire('visibilitychange');
  await flush();
  assert.equal(calls.length, 2, 'hidden transitions do not ping');

  doc.visibilityState = 'visible';
  doc.fire('visibilitychange');
  await flush();
  assert.equal(calls.length, 3, 'returning to the tab renews immediately');

  keepalive.stop();
  assert.equal(timers[0].cleared, true);
  assert.equal(doc.listenerCount('visibilitychange'), 0);
});

test('stop before start is a no-op and ping failures stay silent', async () => {
  const { keepalive, timers } = harness();
  keepalive.stop();
  assert.equal(timers.length, 0);
  assert.equal(await keepalive.ping(), true);
});

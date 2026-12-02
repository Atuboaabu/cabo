import assert from 'node:assert/strict';
import test from 'node:test';

import { createMockAuthService } from '../src/mock-auth-service.js';

function memoryStorage() {
  const data = new Map();
  return {
    getItem: (key) => (data.has(key) ? data.get(key) : null),
    setItem: (key, value) => { data.set(key, String(value)); },
    removeItem: (key) => { data.delete(key); }
  };
}

function createService(origin = 'http://localhost:4321') {
  return createMockAuthService(memoryStorage(), { hubOrigin: origin });
}

async function registerAlice(auth) {
  return auth.register({
    displayName: 'Alice',
    email: 'alice@example.com',
    code: '123456',
    password: 'password123',
    confirmPassword: 'password123'
  });
}

test('mock service mirrors the async auth surface', async () => {
  const auth = createService();
  assert.equal(auth.mode, 'mock');

  assert.equal(await auth.session(), null);
  assert.equal((await registerAlice(auth)).ok, true);
  assert.equal(await auth.session(), null);

  const login = await auth.login({ email: 'alice@example.com', password: 'password123' });
  assert.equal(login.ok, true);
  assert.deepEqual(login.session, {
    id: 'alice@example.com',
    displayName: 'Alice',
    email: 'alice@example.com'
  });
  assert.deepEqual(await auth.session(), login.session);

  await auth.logout();
  assert.equal(await auth.session(), null);
});

test('mock service validates verification code requests', async () => {
  const auth = createService();
  assert.equal((await auth.requestCode('not-an-email')).ok, false);
  assert.equal((await auth.requestCode('alice@example.com')).ok, true);
});

test('mock continueTo only accepts the hub origin', async () => {
  const auth = createService();
  assert.deepEqual(await auth.continueTo(''), {
    ok: true,
    redirectTo: './index.html'
  });
  assert.deepEqual(await auth.continueTo('/index.html'), {
    ok: true,
    redirectTo: 'http://localhost:4321/index.html'
  });
  assert.equal((await auth.continueTo('https://evil.example.com/')).ok, false);
});

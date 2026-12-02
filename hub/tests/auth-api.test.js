import assert from 'node:assert/strict';
import test from 'node:test';

import { createApiAuthService } from '../src/auth-api.js';

function jsonResponse(status, body) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { 'content-type': 'application/json' }
  });
}

function stubFetch(handler) {
  const original = globalThis.fetch;
  const calls = [];
  globalThis.fetch = async (url, options = {}) => {
    calls.push({ url, options });
    return handler(url, options);
  };
  return {
    calls,
    restore() { globalThis.fetch = original; }
  };
}

test('session returns null when the server reports SESSION_INVALID', async () => {
  const stub = stubFetch(() =>
    jsonResponse(401, { code: 'SESSION_INVALID', detail: 'expired' })
  );
  try {
    const auth = createApiAuthService();
    assert.equal(await auth.session(), null);
    assert.equal(stub.calls[0].options.credentials, 'include');
  } finally {
    stub.restore();
  }
});

test('session maps the hub user shape', async () => {
  const stub = stubFetch(() =>
    jsonResponse(200, { id: 'user-1', display_name: 'Alice' })
  );
  try {
    const auth = createApiAuthService();
    assert.deepEqual(await auth.session(), { id: 'user-1', displayName: 'Alice' });
  } finally {
    stub.restore();
  }
});

test('login posts JSON and returns the session', async () => {
  const stub = stubFetch(() =>
    jsonResponse(200, { user: { id: 'user-1', display_name: 'Alice' } })
  );
  try {
    const auth = createApiAuthService();
    const result = await auth.login({ email: 'alice@example.com', password: 'secret123' });

    assert.equal(result.ok, true);
    assert.deepEqual(result.session, { id: 'user-1', displayName: 'Alice' });

    const { url, options } = stub.calls[0];
    assert.equal(url, '/v1/auth/login');
    assert.equal(options.method, 'POST');
    assert.equal(options.credentials, 'include');
    assert.deepEqual(JSON.parse(options.body), {
      email: 'alice@example.com',
      password: 'secret123'
    });
  } finally {
    stub.restore();
  }
});

test('error codes are translated for the form messages', async () => {
  const stub = stubFetch(() =>
    jsonResponse(401, { code: 'INVALID_CREDENTIALS', detail: 'Email or password is incorrect' })
  );
  try {
    const auth = createApiAuthService();
    const result = await auth.login({ email: 'alice@example.com', password: 'nope' });
    assert.equal(result.ok, false);
    assert.equal(result.error.code, 'INVALID_CREDENTIALS');
    assert.equal(result.error.message, '邮箱或密码不正确');
  } finally {
    stub.restore();
  }
});

test('network failures are reported without throwing', async () => {
  const stub = stubFetch(() => {
    throw new TypeError('fetch failed');
  });
  try {
    const auth = createApiAuthService();
    const result = await auth.requestCode('alice@example.com');
    assert.equal(result.ok, false);
    assert.equal(result.error.code, 'NETWORK_ERROR');
  } finally {
    stub.restore();
  }
});

test('register sends the contract field names', async () => {
  const stub = stubFetch(() =>
    jsonResponse(201, { id: 'user-1', display_name: 'Alice' })
  );
  try {
    const auth = createApiAuthService();
    const result = await auth.register({
      displayName: 'Alice',
      email: 'alice@example.com',
      code: '123456',
      password: 'password123'
    });
    assert.equal(result.ok, true);

    const payload = JSON.parse(stub.calls[0].options.body);
    assert.deepEqual(payload, {
      display_name: 'Alice',
      email: 'alice@example.com',
      password: 'password123',
      verification_code: '123456'
    });
  } finally {
    stub.restore();
  }
});

test('continueTo encodes return_to and unwraps redirect_to', async () => {
  const stub = stubFetch(() =>
    jsonResponse(200, { redirect_to: 'http://localhost:5173/room/ABC' })
  );
  try {
    const auth = createApiAuthService();
    const result = await auth.continueTo('http://localhost:5173/room/ABC?x=1');
    assert.equal(result.ok, true);
    assert.equal(result.redirectTo, 'http://localhost:5173/room/ABC');
    assert.match(stub.calls[0].url, /return_to=http%3A%2F%2Flocalhost%3A5173%2Froom%2FABC%3Fx%3D1/);
  } finally {
    stub.restore();
  }
});

import test from 'node:test';
import assert from 'node:assert/strict';
import {
  createMockAuth, isEmail, ACCOUNTS_KEY, SESSION_KEY
} from '../src/mock-auth.js';

function memoryStorage() {
  const map = new Map();
  return {
    getItem: (key) => (map.has(key) ? map.get(key) : null),
    setItem: (key, value) => { map.set(key, String(value)); },
    removeItem: (key) => { map.delete(key); }
  };
}

const registration = {
  nickname: '小林',
  email: 'Lin@Example.com',
  code: '123456',
  password: 'demo-pass',
  confirmPassword: 'demo-pass'
};

test('registration stores a normalized account but does not create a session', () => {
  const storage = memoryStorage();
  const auth = createMockAuth(storage);
  const result = auth.register(registration);
  assert.deepEqual(result, { ok: true });
  assert.equal(auth.session(), null);
  const accounts = JSON.parse(storage.getItem(ACCOUNTS_KEY));
  assert.deepEqual(accounts, [{ nickname: '小林', email: 'lin@example.com', password: 'demo-pass' }]);
});

test('duplicate email and nickname are rejected case-insensitively', () => {
  const auth = createMockAuth(memoryStorage());
  auth.register(registration);
  const email = auth.register({ ...registration, nickname: '另一个', email: 'LIN@example.COM' });
  assert.equal(email.ok, false);
  assert.equal(email.error.code, 'EMAIL_TAKEN');
  const nickname = auth.register({ ...registration, nickname: '小林', email: 'other@example.com' });
  assert.equal(nickname.ok, false);
  assert.equal(nickname.error.code, 'NICKNAME_TAKEN');
});

test('login normalizes email and creates a session without secrets', () => {
  const storage = memoryStorage();
  const auth = createMockAuth(storage);
  auth.register(registration);
  const result = auth.login({ email: '  LIN@example.com ', password: 'demo-pass' });
  assert.deepEqual(result, { ok: true, session: { nickname: '小林', email: 'lin@example.com' } });
  assert.deepEqual(auth.session(), { nickname: '小林', email: 'lin@example.com' });
  assert.ok(!storage.getItem(SESSION_KEY).includes('demo-pass'));
});

test('wrong password and unknown email share one error to avoid account enumeration', () => {
  const auth = createMockAuth(memoryStorage());
  auth.register(registration);
  const wrongPassword = auth.login({ email: 'lin@example.com', password: 'nope' });
  const unknownEmail = auth.login({ email: 'ghost@example.com', password: 'demo-pass' });
  assert.equal(wrongPassword.ok, false);
  assert.equal(unknownEmail.ok, false);
  assert.equal(wrongPassword.error.code, 'BAD_CREDENTIALS');
  assert.equal(unknownEmail.error.code, 'BAD_CREDENTIALS');
  assert.equal(wrongPassword.error.message, unknownEmail.error.message);
  assert.equal(auth.session(), null);
});

test('registration validates nickname, email, code, password and confirmation', () => {
  const auth = createMockAuth(memoryStorage());
  const cases = [
    [{ ...registration, nickname: '   ' }, 'INVALID_NICKNAME'],
    [{ ...registration, email: 'not-an-email' }, 'INVALID_EMAIL'],
    [{ ...registration, code: '12345' }, 'INVALID_CODE'],
    [{ ...registration, code: 'abcdef' }, 'INVALID_CODE'],
    [{ ...registration, password: '' }, 'INVALID_PASSWORD'],
    [{ ...registration, confirmPassword: 'different' }, 'PASSWORD_MISMATCH']
  ];
  for (const [input, code] of cases) {
    const result = auth.register(input);
    assert.equal(result.ok, false, `expected failure for ${code}`);
    assert.equal(result.error.code, code);
  }
  assert.equal(auth.session(), null);
});

test('logout clears the session; corrupted storage is treated as signed out', () => {
  const storage = memoryStorage();
  const auth = createMockAuth(storage);
  auth.register(registration);
  auth.login({ email: 'lin@example.com', password: 'demo-pass' });
  assert.ok(auth.session());
  auth.logout();
  assert.equal(auth.session(), null);

  storage.setItem(SESSION_KEY, '{not json');
  assert.equal(auth.session(), null);
  storage.setItem(SESSION_KEY, JSON.stringify({ nickname: '小林' }));
  assert.equal(auth.session(), null);
});

test('isEmail accepts typical addresses and rejects malformed input', () => {
  assert.ok(isEmail('a@b.co'));
  assert.ok(!isEmail('a@b'));
  assert.ok(!isEmail('a b@c.com'));
  assert.ok(!isEmail(''));
});

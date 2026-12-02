import test from 'node:test';
import assert from 'node:assert/strict';
import { createServer } from 'node:http';
import { spawn } from 'node:child_process';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const hubRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');

function listen(server) {
  return new Promise((resolvePort, reject) => {
    server.once('error', reject);
    server.listen(0, '127.0.0.1', () => {
      server.off('error', reject);
      resolvePort(server.address().port);
    });
  });
}

async function findPort() {
  const server = createServer();
  const port = await listen(server);
  await new Promise(done => server.close(done));
  return port;
}

async function startHub(port, caboBackendUrl) {
  const child = spawn(process.execPath, ['server.mjs'], {
    cwd: hubRoot,
    env: { ...process.env, PORT: String(port), HUB_BACKEND_URL: 'http://127.0.0.1:9', CABO_BACKEND_URL: caboBackendUrl },
    stdio: ['ignore', 'pipe', 'pipe']
  });
  await Promise.race([
    new Promise((resolveStart, reject) => {
      child.stdout.on('data', chunk => {
        if (chunk.toString().includes('Omaiga hub:')) resolveStart();
      });
      child.once('exit', code => reject(Error('Hub server terminated: ' + code)));
    }),
    new Promise((_, reject) => setTimeout(() => reject(Error('Hub start timeout')), 5000))
  ]);
  return child;
}

test('hub proxy forwards the exact /rooms create route and keeps /v1/internal private', async t => {
  const received = [];
  const cabo = createServer(async (req, res) => {
    const chunks = [];
    for await (const chunk of req) chunks.push(chunk);
    received.push({
      method: req.method,
      path: req.url,
      origin: req.headers.origin,
      cookie: req.headers.cookie,
      body: Buffer.concat(chunks).toString()
    });
    res.writeHead(201, { 'Content-Type': 'application/json' });
    res.end(JSON.stringify({ ok: true }));
  });
  const caboPort = await listen(cabo);
  t.after(() => new Promise(done => cabo.close(done)));

  const port = await findPort();
  const child = await startHub(port, 'http://127.0.0.1:' + caboPort);
  t.after(() => { child.kill(); });

  const base = 'http://127.0.0.1:' + port;
  const created = await fetch(base + '/rooms', {
    method: 'POST',
    headers: { Origin: 'http://localhost:4321', Cookie: 'hub_session_token=opaque', 'Content-Type': 'application/json' },
    body: JSON.stringify({ request_id: '123e4567-e89b-12d3-a456-426614174000' })
  });
  assert.equal(created.status, 201);
  assert.deepEqual(await created.json(), { ok: true });
  assert.equal(received.length, 1);
  assert.equal(received[0].method, 'POST');
  assert.equal(received[0].path, '/rooms');
  assert.equal(received[0].origin, 'http://localhost:4321');
  assert.equal(received[0].cookie, 'hub_session_token=opaque');
  assert.deepEqual(JSON.parse(received[0].body), { request_id: '123e4567-e89b-12d3-a456-426614174000' });

  const joined = await fetch(base + '/rooms/join', {
    method: 'POST',
    headers: { Origin: 'http://localhost:4321', Cookie: 'hub_session_token=opaque', 'Content-Type': 'application/json' },
    body: JSON.stringify({ room_code: 'ABC234' })
  });
  assert.equal(joined.status, 201);
  assert.equal(received.at(-1).path, '/rooms/join');

  for (const path of ['/v1/internal/sessions/verify', '/v1/games', '/roomsX']) {
    const answer = await fetch(base + path, { method: 'POST' });
    assert.notEqual(answer.status, 201, path);
  }
  assert.equal(received.length, 2, 'non-CABO routes must not reach the game backend');
});

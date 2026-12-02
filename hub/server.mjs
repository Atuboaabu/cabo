/**
 * Omaiga hub development server: static frontend plus a same-origin `/v1`
 * proxy to the hub backend. Only browser-facing auth/catalog routes are
 * proxied; `/v1/internal/*` is never exposed. Never prints request bodies.
 */
import { createServer } from 'node:http';
import { connect } from 'node:net';
import { readFile, stat } from 'node:fs/promises';
import { dirname, extname, resolve, sep } from 'node:path';
import { fileURLToPath } from 'node:url';
import { buildHub } from './scripts/build.mjs';

const hubRoot = resolve(dirname(fileURLToPath(import.meta.url)));
// The hub is served from a startup build so every process start produces
// fresh content-hashed JS/CSS; old hashed files stay on disk for pages
// loaded before a rolling deploy.
const webRoot = resolve(hubRoot, 'dist');
buildHub();
const host = process.env.HOST || '127.0.0.1';
const port = Number(process.env.PORT || 4321);
const backendBase = new URL(process.env.HUB_BACKEND_URL || 'http://127.0.0.1:4322');
const caboRoot = resolve(hubRoot, '..', 'games', 'cabo', 'frontend', 'dist');
const caboBackend = new URL(process.env.CABO_BACKEND_URL || 'http://127.0.0.1:4323');
const MAX_BODY_BYTES = 64 * 1024;

const mime = {
  '.html': 'text/html; charset=utf-8',
  '.js': 'text/javascript; charset=utf-8',
  '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8',
  '.svg': 'image/svg+xml',
  '.jpg': 'image/jpeg',
  '.jpeg': 'image/jpeg',
  '.png': 'image/png',
  '.webp': 'image/webp',
  '.ico': 'image/x-icon'
};
const noStore = { 'Cache-Control': 'no-store', 'X-Content-Type-Options': 'nosniff' };
// Static assets change only on deploy; let the browser reuse them briefly
// without letting the CDN edge pin a stale copy for hours (private bypasses
// edge caching while still permitting a short browser TTL). HTML stays
// no-store so a deploy is picked up on the next navigation.
const assetCache = { 'Cache-Control': 'private, max-age=300', 'X-Content-Type-Options': 'nosniff' };
// Content-hashed build output never changes under the same URL, so both the
// browser and the CDN edge may keep it for as long as they like.
const immutableCache = { 'Cache-Control': 'public, max-age=31536000, immutable', 'X-Content-Type-Options': 'nosniff' };
// Images and fonts are not fingerprinted yet; a day keeps the edge warm while
// bounding staleness after a redeploy.
const mediaCache = { 'Cache-Control': 'public, max-age=86400', 'X-Content-Type-Options': 'nosniff' };
const HASHED_ASSET = /\.[0-9a-f]{8}\.(?:js|css)$/;
const MEDIA_ASSET = /\.(?:png|jpe?g|webp|svg|ico|woff2?|ttf)$/i;

function cacheHeadersFor(type, relative) {
  if (type.startsWith('text/html')) return noStore;
  if (HASHED_ASSET.test(relative)) return immutableCache;
  if (MEDIA_ASSET.test(relative)) return mediaCache;
  return assetCache;
}

function fail(res, code, message) {
  res.writeHead(code, { ...noStore, 'Content-Type': 'application/json; charset=utf-8' });
  res.end(JSON.stringify({ code: 'HUB_DEV_ERROR', detail: message }));
}

function isProxiedPath(pathname) {
  return pathname === '/v1/games' || pathname.startsWith('/v1/auth/');
}

// CABO API keeps its own root paths (/auth, /rooms, /games, /ws, /health);
// the hub reserves /v1 for portal endpoints, so there is no overlap.
function isCaboApiPath(pathname) {
  return pathname === '/health' || pathname.startsWith('/health/')
    || pathname === '/rooms' || pathname.startsWith('/rooms/')
    || pathname.startsWith('/auth/')
    || pathname.startsWith('/games/')
    || pathname.startsWith('/ws/');
}

async function readBody(req) {
  const chunks = [];
  let size = 0;
  for await (const chunk of req) {
    size += chunk.length;
    if (size > MAX_BODY_BYTES) throw new Error('body too large');
    chunks.push(chunk);
  }
  return Buffer.concat(chunks);
}

async function proxy(req, res, url, base = backendBase) {
  const target = new URL(url.pathname + url.search, base);
  const headers = {};
  for (const name of ['content-type', 'origin', 'cookie', 'accept']) {
    const value = req.headers[name];
    if (value) headers[name] = value;
  }

  // Only the Cloudflare tunnel can reach this server in production; the edge
  // overwrites CF-Connecting-IP, and uvicorn trusts X-Forwarded-For from 127.0.0.1.
  const clientIp = req.headers['cf-connecting-ip'];
  if (typeof clientIp === 'string' && clientIp) {
    headers['x-forwarded-for'] = clientIp;
  }

  let body;
  if (!['GET', 'HEAD'].includes(req.method)) {
    try {
      body = await readBody(req);
    } catch {
      fail(res, 413, 'Request body too large');
      return;
    }
    headers['content-length'] = String(body.length);
  }

  let upstream;
  try {
    upstream = await fetch(target, {
      method: req.method,
      headers,
      body,
      redirect: 'manual'
    });
  } catch {
    fail(res, 502, 'Hub backend is not reachable');
    return;
  }

  const responseHeaders = {
    ...noStore,
    'Content-Type': upstream.headers.get('content-type') || 'application/json; charset=utf-8'
  };
  const setCookie = upstream.headers.getSetCookie();
  if (setCookie.length) responseHeaders['Set-Cookie'] = setCookie;

  res.writeHead(upstream.status, responseHeaders);
  if (req.method === 'HEAD' || upstream.status === 204) {
    res.end();
    return;
  }
  res.end(Buffer.from(await upstream.arrayBuffer()));
}

async function serveStatic(req, res, root, pathname) {
  if (!['GET', 'HEAD'].includes(req.method)) {
    fail(res, 405, 'GET required');
    return;
  }

  let relative;
  try {
    relative = decodeURIComponent(pathname === '/' ? '/index.html' : pathname);
  } catch {
    fail(res, 400, 'Invalid path');
    return;
  }

  const full = resolve(root, '.' + relative);
  if (!(full === root || full.startsWith(root + sep))) {
    fail(res, 403, 'Forbidden');
    return;
  }

  try {
    if (!(await stat(full)).isFile()) throw Error('Not a file');
    const bytes = await readFile(full);
    const type = mime[extname(full)] || 'application/octet-stream';
    res.writeHead(200, {
      ...cacheHeadersFor(type, relative),
      'Content-Type': type
    });
    res.end(req.method === 'HEAD' ? undefined : bytes);
  } catch {
    fail(res, 404, 'Not found');
  }
}

const server = createServer(async (req, res) => {
  let url;
  try {
    url = new URL(req.url, 'http://localhost');
  } catch {
    fail(res, 400, 'Invalid path');
    return;
  }

  if (url.pathname.startsWith('/v1/')) {
    if (url.pathname.startsWith('/v1/internal') || !isProxiedPath(url.pathname)) {
      fail(res, 404, 'Not found');
      return;
    }
    if (!['GET', 'HEAD', 'POST'].includes(req.method)) {
      fail(res, 405, 'Method not allowed');
      return;
    }
    await proxy(req, res, url);
    return;
  }

  if (isCaboApiPath(url.pathname)) {
    if (!['GET', 'HEAD', 'POST', 'PUT'].includes(req.method)) {
      fail(res, 405, 'Method not allowed');
      return;
    }
    await proxy(req, res, url, caboBackend);
    return;
  }

  if (url.pathname === '/cabo') {
    res.writeHead(301, { ...noStore, Location: '/cabo/' });
    res.end();
    return;
  }

  if (url.pathname.startsWith('/cabo/')) {
    await serveStatic(req, res, caboRoot, url.pathname.slice('/cabo'.length));
    return;
  }

  await serveStatic(req, res, webRoot, url.pathname);
});

// CABO realtime: pass WebSocket upgrades through to the API process.
server.on('upgrade', (req, socket, head) => {
  let url;
  try {
    url = new URL(req.url, 'http://localhost');
  } catch {
    socket.destroy();
    return;
  }
  if (!(url.pathname.startsWith('/ws/rooms/') || url.pathname.startsWith('/ws/games/'))) {
    socket.destroy();
    return;
  }

  const upstream = connect(Number(caboBackend.port || 80), caboBackend.hostname, () => {
    const headers = {};
    for (const name of ['connection', 'upgrade', 'sec-websocket-key', 'sec-websocket-version',
      'sec-websocket-protocol', 'sec-websocket-extensions', 'origin', 'cookie', 'user-agent',
      'accept-language']) {
      const value = req.headers[name];
      if (value) headers[name] = value;
    }
    const clientIp = req.headers['cf-connecting-ip'];
    if (typeof clientIp === 'string' && clientIp) headers['x-forwarded-for'] = clientIp;
    headers.host = `${caboBackend.hostname}:${caboBackend.port}`;

    const raw = `${req.method} ${req.url} HTTP/1.1\r\n`
      + Object.entries(headers).map(([name, value]) => `${name}: ${value}`).join('\r\n')
      + '\r\n\r\n';
    upstream.write(raw);
    if (head && head.length) upstream.write(head);
    upstream.pipe(socket);
    socket.pipe(upstream);
  });
  upstream.on('error', () => socket.destroy());
  socket.on('error', () => upstream.destroy());
});

server.listen(port, host, () => {
  console.info(`Omaiga hub: http://${host}:${port} (API proxy -> ${backendBase.origin})`);
});

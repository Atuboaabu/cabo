import test from 'node:test';
import assert from 'node:assert/strict';
import { existsSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
import { GAMES, filterGames } from '../src/games.js';

const hubRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');

test('catalog ids are unique and statuses are renderable', () => {
  const ids = GAMES.map((game) => game.id);
  assert.equal(new Set(ids).size, ids.length);
  for (const game of GAMES) {
    assert.ok(['live', 'soon'].includes(game.status), `unexpected status: ${game.status}`);
    assert.ok(game.cover.startsWith('./assets/'), `cover must be a local asset: ${game.cover}`);
    assert.ok(game.title && game.description && game.players);
  }
});

test('filter "all" returns a copy of the catalog', () => {
  const all = filterGames(GAMES, 'all');
  assert.deepEqual(all, GAMES);
  assert.notEqual(all, GAMES);
});

test('filters by status and keeps catalog order', () => {
  assert.deepEqual(filterGames(GAMES, 'live').map((game) => game.id), ['cabo']);
  assert.deepEqual(filterGames(GAMES, 'soon').map((game) => game.id), ['splendor']);
});

test('unknown filter yields an empty list instead of everything', () => {
  assert.deepEqual(filterGames(GAMES, 'retired'), []);
});

test('rules links point at hub pages that exist', () => {
  for (const game of GAMES) {
    if (!game.rulesHref) continue;
    assert.match(game.rulesHref, /^\.\/[\w.-]+\.html$/);
    assert.ok(existsSync(resolve(hubRoot, game.rulesHref.slice(2))), `${game.id}: ${game.rulesHref}`);
  }
  assert.equal(GAMES.find((game) => game.id === 'cabo').rulesHref, './cabo-rules.html');
});

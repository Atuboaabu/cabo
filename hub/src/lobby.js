import { GAMES, filterGames } from './games.js';
import { createAuthService } from './auth-service.js';
import { initTheme } from './theme.js';
import { mountAccountNav } from './account-nav.js';
import { showToast } from './toast.js';

const escapeHtml = (value) => String(value).replace(/[&<>"']/g, (ch) => ({
  '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;'
}[ch]));

function placeholderCta(className, label, message) {
  return `<a class="btn ${className}" href="#" data-placeholder="${escapeHtml(message)}">${label}</a>`;
}

function renderCta(game) {
  const playIcon = '<svg class="icon icon-sm" aria-hidden="true"><use href="#i-play"/></svg>';
  if (game.status === 'soon') {
    return '<button class="btn btn--ghost btn--small" type="button" aria-disabled="true" disabled>敬请期待</button>';
  }
  const launch = game.launchHref
    ? `<a class="btn btn--primary btn--small" href="${escapeHtml(game.launchHref)}">${playIcon}创建牌桌</a>`
    : placeholderCta('btn--primary btn--small', `${playIcon}创建牌桌`,
        `入口演示：${game.title} 的游戏地址待接入`);
  const rules = game.rulesHref
    ? `<a class="btn btn--ghost btn--small" href="${escapeHtml(game.rulesHref)}">查看规则</a>`
    : placeholderCta('btn--ghost btn--small', '查看规则',
        `入口演示：${game.title} 的规则页待接入`);
  return launch + rules;
}

function renderGameCard(game) {
  const card = document.createElement('article');
  card.className = 'game-card';
  card.dataset.status = game.status;
  card.dataset.gameId = game.id;
  card.innerHTML = `
    <div class="cover cover--${escapeHtml(game.id)}" aria-hidden="true">
      <span class="badge badge--${game.status === 'live' ? 'live' : 'soon'}">${escapeHtml(game.statusLabel)}</span>
      <img class="cover-img" src="${escapeHtml(game.cover)}" alt="" loading="lazy" />
    </div>
    <div class="game-body">
      <div class="game-title">
        <h3>${escapeHtml(game.title)}</h3>
        <span class="game-tag">${escapeHtml(game.tag)}</span>
      </div>
      <p class="game-desc">${escapeHtml(game.description)}</p>
      <ul class="meta">
        <li><svg class="icon" aria-hidden="true"><use href="#i-users"/></svg>${escapeHtml(game.players)}</li>
        <li><svg class="icon" aria-hidden="true"><use href="#i-clock"/></svg>${escapeHtml(game.duration)}</li>
        <li><svg class="icon" aria-hidden="true"><use href="#i-strategy"/></svg>${escapeHtml(game.weight)}</li>
      </ul>
      <div class="game-cta">${renderCta(game)}</div>
    </div>`;
  return card;
}

function mountGames() {
  const grid = document.getElementById('games');
  const moreCard = document.getElementById('moreCard');
  GAMES.forEach((game) => grid.insertBefore(renderGameCard(game), moreCard));

  const chips = document.querySelectorAll('[data-filter]');
  chips.forEach((chip) => {
    chip.addEventListener('click', () => {
      chips.forEach((other) => {
        const active = other === chip;
        other.classList.toggle('is-active', active);
        other.setAttribute('aria-pressed', String(active));
      });
      const visible = new Set(filterGames(GAMES, chip.dataset.filter).map((game) => game.id));
      grid.querySelectorAll('.game-card[data-status]').forEach((card) => {
        card.hidden = !visible.has(card.dataset.gameId);
      });
    });
  });
}

function mountPlaceholders() {
  document.addEventListener('click', (event) => {
    const target = event.target.closest('[data-placeholder]');
    if (!target) return;
    event.preventDefault();
    showToast(target.dataset.placeholder || '入口演示：功能待接入');
  });
}

initTheme();
mountAccountNav(document.getElementById('accountNav'), createAuthService());
mountGames();
mountPlaceholders();

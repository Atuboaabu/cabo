/**
 * Lobby account area: signed-out links or a signed-in dropdown.
 * Identity comes from the hub session; names are only ever inserted with
 * textContent.
 */
import { showToast } from './toast.js';

const SVG_NS = 'http://www.w3.org/2000/svg';

function icon(href, className) {
  const svg = document.createElementNS(SVG_NS, 'svg');
  svg.setAttribute('class', className);
  svg.setAttribute('aria-hidden', 'true');
  const use = document.createElementNS(SVG_NS, 'use');
  use.setAttribute('href', href);
  svg.append(use);
  return svg;
}

function buildSignedOut() {
  const login = document.createElement('a');
  login.className = 'btn btn--ghost btn--small';
  login.href = './auth.html#login';
  login.textContent = '登录';

  const register = document.createElement('a');
  register.className = 'btn btn--primary btn--small';
  register.href = './auth.html#register';
  register.textContent = '注册';

  return [login, register];
}

function buildSignedIn(session, onLogout) {
  const wrap = document.createElement('div');
  wrap.className = 'account';

  const button = document.createElement('button');
  button.type = 'button';
  button.className = 'account-btn';
  button.setAttribute('aria-haspopup', 'true');
  button.setAttribute('aria-expanded', 'false');
  button.setAttribute('aria-label', `账号菜单：${session.displayName}`);

  const avatar = document.createElement('span');
  avatar.className = 'avatar';
  avatar.setAttribute('aria-hidden', 'true');
  avatar.textContent = Array.from(session.displayName)[0] ?? '?';

  const name = document.createElement('span');
  name.className = 'account-name';
  name.textContent = session.displayName;

  button.append(avatar, name, icon('#i-chevron', 'icon icon-sm'));

  const menu = document.createElement('div');
  menu.className = 'account-menu';
  menu.hidden = true;

  const head = document.createElement('p');
  head.className = 'account-menu-head';
  head.textContent = session.email || '奥乐账号已登录';

  const logout = document.createElement('button');
  logout.type = 'button';
  logout.className = 'menu-item';
  logout.textContent = '退出登录';

  menu.append(head, logout);
  wrap.append(button, menu);

  function closeMenu() {
    menu.hidden = true;
    button.setAttribute('aria-expanded', 'false');
  }
  function openMenu() {
    menu.hidden = false;
    button.setAttribute('aria-expanded', 'true');
    logout.focus();
  }

  button.addEventListener('click', () => {
    if (menu.hidden) openMenu(); else closeMenu();
  });
  logout.addEventListener('click', async () => {
    logout.disabled = true;
    await onLogout();
  });

  return wrap;
}

export function mountAccountNav(container, auth) {
  let session = null;
  let loading = true;

  function render() {
    container.textContent = '';
    if (loading) return;
    if (!session) {
      container.append(...buildSignedOut());
      return;
    }
    container.append(buildSignedIn(session, handleLogout));
  }

  async function handleLogout() {
    try {
      await auth.logout();
    } catch { /* fall through to signed-out state */ }
    session = null;
    render();
    showToast('已退出登录');
  }

  async function refresh() {
    try {
      session = await auth.session();
    } catch {
      session = null;
    }
    loading = false;
    render();
  }

  document.addEventListener('click', (event) => {
    container.querySelectorAll('.account-menu').forEach((menu) => {
      if (menu.hidden || menu.contains(event.target)) return;
      const pill = menu.closest('.account');
      if (pill && pill.contains(event.target)) return;
      menu.hidden = true;
      pill?.querySelector('.account-btn')?.setAttribute('aria-expanded', 'false');
    });
  });
  document.addEventListener('keydown', (event) => {
    if (event.key !== 'Escape') return;
    const menu = container.querySelector('.account-menu:not([hidden])');
    if (!menu) return;
    menu.hidden = true;
    const button = menu.closest('.account')?.querySelector('.account-btn');
    button?.setAttribute('aria-expanded', 'false');
    button?.focus();
  });

  render();
  refresh();
}

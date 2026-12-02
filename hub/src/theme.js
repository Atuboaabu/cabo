const THEME_KEY = 'hub-theme';

function storedTheme() {
  try {
    const value = localStorage.getItem(THEME_KEY);
    return value === 'light' || value === 'dark' ? value : null;
  } catch { return null; }
}

export function initTheme() {
  const root = document.documentElement;
  const query = new URLSearchParams(location.search).get('theme');
  const hash = location.hash;
  const initial =
    (hash === '#light' || hash === '#dark') ? hash.slice(1) :
    (query === 'light' || query === 'dark') ? query :
    storedTheme();
  if (initial) root.dataset.theme = initial;

  const toggle = document.getElementById('themeToggle');
  if (!toggle) return;
  toggle.setAttribute('aria-pressed', String(root.dataset.theme === 'light'));
  toggle.addEventListener('click', () => {
    const next = root.dataset.theme === 'light' ? 'dark' : 'light';
    root.dataset.theme = next;
    toggle.setAttribute('aria-pressed', String(next === 'light'));
    try { localStorage.setItem(THEME_KEY, next); } catch { /* storage unavailable */ }
  });
}

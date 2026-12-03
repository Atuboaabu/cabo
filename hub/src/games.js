/**
 * Hub game catalog.
 * Adding a game to the hub = adding an entry here (plus its cover asset).
 * Launch/rules targets stay null until the game exposes a hub-compatible URL.
 */
export const GAMES = [
  {
    id: 'cabo',
    title: 'CABO',
    status: 'live',
    statusLabel: '已上线',
    tag: '记忆 · 虚张声势',
    description: '记住手牌，虚张声势地换牌，抢在所有人之前喊出 CABO。',
    players: '2–4 人',
    duration: '30–45 分钟',
    weight: '轻度策略',
    cover: './assets/cabo-cover.jpg',
    launchHref: './cabo/',
    rulesHref: './cabo-rules.html'
  },
  {
    id: 'splendor',
    title: '宝石商人',
    status: 'soon',
    statusLabel: '即将上线',
    tag: '资源经营 · 引擎构筑',
    description: '收集宝石、购买矿卡、积攒声望的经典策略桌游，在线版正在打磨中。',
    players: '2–4 人',
    duration: '约 30 分钟',
    weight: '中度策略',
    cover: './assets/splendor-cover.png',
    launchHref: null,
    rulesHref: null
  }
];

export function filterGames(games, filter) {
  return filter === 'all' ? games.slice() : games.filter((game) => game.status === filter);
}

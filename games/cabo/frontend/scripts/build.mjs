import { mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const src = resolve(root, 'src');
const out = resolve(root, 'dist');
const outSrc = resolve(out, 'src');

rmSync(out, { recursive: true, force: true });
mkdirSync(outSrc, { recursive: true });

const names = readdirSync(src);
const digest = name => createHash('sha256').update(readFileSync(resolve(src, name))).digest('hex').slice(0, 8);
const emitted = name => name.replace(/\.(js|css)$/, `.${digest(name)}.$1`);
const byName = new Map(names.map(name => [name, emitted(name)]));

for (const name of names) {
  const body = readFileSync(resolve(src, name), 'utf8');
  const rewritten = name.endsWith('.js')
    ? body.replace(/from(\s*)(['"])\.\/([\w-]+\.js)\2/g, (match, gap, quote, dep) =>
      byName.has(dep) ? `from${gap}${quote}./${byName.get(dep)}${quote}` : match)
    : body;
  writeFileSync(resolve(outSrc, byName.get(name)), rewritten);
}

let html = readFileSync(resolve(root, 'index.html'), 'utf8')
  .replace('./src/style.css', `./src/${byName.get('style.css')}`)
  .replace('./src/app.js', `./src/${byName.get('app.js')}`);
// One preload wave instead of the import waterfall: at ~1.5s per tunnel
// round trip, every import depth level costs a full request latency.
const preloads = names.filter(name => name.endsWith('.js'))
  .map(name => `<link rel="modulepreload" href="./src/${byName.get(name)}" />`)
  .join('');
html = html.replace('<script type="module"', `${preloads}<script type="module"`);

const apiBase = (process.env.CABO_API_BASE_URL || '').trim();
if (apiBase) {
  html = html.replace('<script type="module"',
    `<script>window.CABO_API_BASE_URL = ${JSON.stringify(apiBase)};</script>\n<script type="module"`);
}

writeFileSync(resolve(out, 'index.html'), html);
console.log(`CABO static build written to ${out}`);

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
const bodies = new Map(names.map(name => [name, readFileSync(resolve(src, name), 'utf8')]));
const outputs = new Map();
const emittedNames = new Map();
const inProgress = new Set();
const moduleImport = /from(\s*)(['"])\.\/([\w-]+\.js)\2/g;

// Name each file by its emitted content so a dependency change also changes
// every importer's hash; cached entry points then never reference stale modules.
function emittedFor(name) {
  if (emittedNames.has(name)) return emittedNames.get(name);
  if (inProgress.has(name)) throw new Error(`Circular import involving ${name}`);
  const body = bodies.get(name);
  if (body == null) throw new Error(`Missing module ${name}`);
  inProgress.add(name);
  const rewritten = name.endsWith('.js')
    ? body.replace(moduleImport, (match, gap, quote, dep) =>
      bodies.has(dep) ? `from${gap}${quote}./${emittedFor(dep)}${quote}` : match)
    : body;
  inProgress.delete(name);
  const hash = createHash('sha256').update(rewritten).digest('hex').slice(0, 8);
  const emitted = name.replace(/\.(js|css)$/, `.${hash}.$1`);
  emittedNames.set(name, emitted);
  outputs.set(name, rewritten);
  return emitted;
}

for (const name of names) emittedFor(name);
for (const name of names) writeFileSync(resolve(outSrc, emittedNames.get(name)), outputs.get(name));

let html = readFileSync(resolve(root, 'index.html'), 'utf8')
  .replace('./src/style.css', `./src/${emittedNames.get('style.css')}`)
  .replace('./src/app.js', `./src/${emittedNames.get('app.js')}`);
// One preload wave instead of the import waterfall: at ~1.5s per tunnel
// round trip, every import depth level costs a full request latency.
const preloads = names.filter(name => name.endsWith('.js'))
  .map(name => `<link rel="modulepreload" href="./src/${emittedNames.get(name)}" />`)
  .join('');
html = html.replace('<script type="module"', `${preloads}<script type="module"`);

const apiBase = (process.env.CABO_API_BASE_URL || '').trim();
if (apiBase) {
  html = html.replace('<script type="module"',
    `<script>window.CABO_API_BASE_URL = ${JSON.stringify(apiBase)};</script>\n<script type="module"`);
}

writeFileSync(resolve(out, 'index.html'), html);
console.log(`CABO static build written to ${out}`);

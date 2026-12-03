/**
 * Omaiga hub static build: content-hash JS/CSS so CDN edges can cache them
 * immutably while every deploy still ships new URLs.
 *
 * Unlike a hash-the-source build, each JS module is hashed over its already
 * rewritten output, so a change in a dependency also changes the importer's
 * filename and every HTML reference. Old hashed files are kept on rebuild so
 * pages served before a rolling deploy can still load their assets.
 *
 * Usage: node scripts/build.mjs [--clean]
 */
import { cpSync, mkdirSync, readFileSync, readdirSync, rmSync, writeFileSync } from 'node:fs';
import { createHash } from 'node:crypto';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';

const hubRoot = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const srcDir = resolve(hubRoot, 'src');
const distDir = resolve(hubRoot, 'dist');
const PAGES = ['index.html', 'auth.html', 'cabo-rules.html'];
const IMPORT_RE = /((?:from|import)\s*)(['"])\.\/([\w.-]+\.js)\2/g;
const HTML_SRC_RE = /\.\/src\/([\w.-]+\.js)/g;

const hash = body => createHash('sha256').update(body).digest('hex').slice(0, 8);
const emittedName = (name, digest) => name.replace(/\.(js|css)$/, `.${digest}.$1`);

export function buildHub({ clean = false } = {}) {
  const modules = readdirSync(srcDir).filter(name => name.endsWith('.js'));
  const known = new Set(modules);

  const deps = new Map();
  for (const name of modules) {
    const body = readFileSync(resolve(srcDir, name), 'utf8');
    const found = new Set();
    for (const match of body.matchAll(IMPORT_RE)) {
      if (known.has(match[3])) found.add(match[3]);
    }
    deps.set(name, found);
  }

  if (clean) rmSync(distDir, { recursive: true, force: true });
  mkdirSync(resolve(distDir, 'src'), { recursive: true });

  const emitted = new Map();
  const visiting = new Set();
  const emit = name => {
    if (emitted.has(name)) return emitted.get(name);
    if (visiting.has(name)) throw new Error(`hub build: import cycle at ${name}`);
    visiting.add(name);
    for (const dep of deps.get(name)) emit(dep);

    const source = readFileSync(resolve(srcDir, name), 'utf8');
    const body = source.replace(IMPORT_RE, (match, lead, quote, dep) => {
      if (!emitted.has(dep)) return match;
      return `${lead}${quote}./${emitted.get(dep).name}${quote}`;
    });
    const out = { name: emittedName(name, hash(body)), body };
    emitted.set(name, out);
    visiting.delete(name);
    writeFileSync(resolve(distDir, 'src', out.name), body);
    return out;
  };
  for (const name of modules) emit(name);

  const cssSource = readFileSync(resolve(hubRoot, 'styles.css'));
  const cssName = emittedName('styles.css', hash(cssSource));
  writeFileSync(resolve(distDir, cssName), cssSource);

  for (const page of PAGES) {
    let html = readFileSync(resolve(hubRoot, page), 'utf8')
      .replace('./styles.css', `./${cssName}`)
      .replace(HTML_SRC_RE, (match, name) => {
        if (!emitted.has(name)) throw new Error(`hub build: ${page} references unknown module ${name}`);
        return `./src/${emitted.get(name).name}`;
      });
    if (html.includes('./styles.css') || /\.\/src\/(?![\w.-]+\.[0-9a-f]{8}\.js)/.test(html)) {
      throw new Error(`hub build: unresolved asset reference left in ${page}`);
    }
    writeFileSync(resolve(distDir, page), html);
  }

  cpSync(resolve(hubRoot, 'assets'), resolve(distDir, 'assets'), { recursive: true });

  return {
    css: cssName,
    modules: Object.fromEntries([...emitted].map(([name, out]) => [name, out.name]))
  };
}

if (process.argv[1] === fileURLToPath(import.meta.url)) {
  const { css, modules } = buildHub({ clean: process.argv.includes('--clean') });
  console.log(`Hub build written to ${distDir} (${Object.keys(modules).length} modules, styles.css -> ${css})`);
}

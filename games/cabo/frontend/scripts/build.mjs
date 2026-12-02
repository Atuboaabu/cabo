import { cpSync, mkdirSync, rmSync, copyFileSync, readFileSync, writeFileSync } from 'node:fs';
import { fileURLToPath } from 'node:url';
import { dirname, resolve } from 'node:path';
const root = resolve(dirname(fileURLToPath(import.meta.url)), '..');
const out = resolve(root, 'dist');
rmSync(out, { recursive: true, force: true });
mkdirSync(out, { recursive: true });
copyFileSync(resolve(root, 'index.html'), resolve(out, 'index.html'));
cpSync(resolve(root, 'src'), resolve(out, 'src'), { recursive: true });
const apiBase = (process.env.CABO_API_BASE_URL || '').trim();
if (apiBase) {
  const file = resolve(out, 'index.html');
  const html = readFileSync(file, 'utf8').replace(
    '<script type="module"',
    `<script>window.CABO_API_BASE_URL = ${JSON.stringify(apiBase)};</script>\n<script type="module"`
  );
  writeFileSync(file, html);
}
console.log(`CABO static build written to ${out}`);

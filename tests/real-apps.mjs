// Real-world check: convert + open every Mac app in a folder, report what happened.
//   node tests/real-apps.mjs <folder> [name-filter]
// Uses LUMENWING_HOME=.test-home so nothing lands on the Desktop.
import fs from 'fs';
import path from 'path';
import { spawn, execFileSync } from 'child_process';
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const HERE = path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, '$1'));
process.env.LUMENWING_HOME = process.env.LUMENWING_HOME || path.join(HERE, '..', '.test-home');
const engine = require('../src/engine/index.js');

const [dir, filter] = process.argv.slice(2);
const files = fs.readdirSync(dir).filter((f) => /\.(dmg|zip|pkg|xip|tar\.gz|tgz)$/i.test(f) && (!filter || f.includes(filter)));
const ps = (cmd) => { try { return execFileSync('powershell.exe', ['-NoProfile', '-Command', cmd], { encoding: 'utf8', windowsHide: true }).trim(); } catch (e) { return ''; } };
const results = [];

for (const f of files) {
  const file = path.join(dir, f);
  const row = { app: f.replace(/\.[^.]+$/, '') };
  process.stdout.write(`\n== ${row.app}\n`);
  try {
    const { report, result } = await engine.convert(file, { onLog: (m) => process.stdout.write(`   ${m}\n`) });
    row.engine = result.engine || report.engineLabel;
    row.notes = result.notes || [];
    if (!result.exe || result.kind === 'native') { row.verdict = `not runnable: ${result.outlook ? result.outlook.reason : result.reason || result.kind}`; results.push(row); continue; }
    const appDir = result.dir;
    const log = path.join(appDir, 'macrun-run.log');
    const out = fs.openSync(log, 'w');
    const child = spawn(result.exe, result.args || [], { cwd: result.cwd, detached: true, stdio: ['ignore', out, out], env: { ...process.env, ELECTRON_ENABLE_LOGGING: '1' } });
    child.unref();
    await new Promise((r) => setTimeout(r, 20000));
    const q = appDir.replace(/'/g, "''");
    const procs = ps(`Get-Process | Where-Object { $_.Path -like '${q}\\*' } | ForEach-Object { "$($_.Id)|$($_.MainWindowTitle)" }`).split(/\r?\n/).filter(Boolean);
    row.alive = procs.length > 0;
    row.windows = [...new Set(procs.map((p) => p.split('|')[1]).filter(Boolean))];
    const text = fs.readFileSync(log, 'utf8');
    row.errors = [...new Set((text.match(/^.*(Uncaught|Error:|TypeError|ReferenceError|Cannot find module|is not a function).*$/gm) || []).map((l) => l.trim().slice(0, 180)))].slice(0, 4);
    row.verdict = !row.alive ? 'exited' : row.windows.includes('Error') ? 'crash dialog' : row.windows.length ? 'window open' : 'running (no window: tray / menu-bar app)';
    if (process.env.KEEP_OPEN !== row.app) ps(`Get-Process | Where-Object { $_.Path -like '${q}\\*' } | Stop-Process -Force`);
  } catch (e) {
    row.verdict = `conversion failed: ${e.message}`;
  }
  results.push(row);
  console.log(`   -> ${row.verdict}${row.windows && row.windows.length ? ` [${row.windows.join(' | ')}]` : ''}`);
  for (const e of row.errors || []) console.log(`      ! ${e}`);
}
fs.writeFileSync(path.join(HERE, '..', '.test-home', 'real-apps.json'), JSON.stringify(results, null, 1));
console.log('\nSUMMARY');
for (const r of results) console.log(`${r.app.padEnd(22)} ${String(r.engine || '').padEnd(16)} ${r.verdict}`);

#!/usr/bin/env node
'use strict';
// macrun <file>            convert and run
// macrun inspect <file>    only report what's inside
// macrun list              converted apps
const path = require('path');
const engine = require('./engine');

const log = (m) => process.stderr.write(`  ${m}\n`);

async function main() {
  const [cmd, ...rest] = process.argv.slice(2);
  if (!cmd || cmd === '-h' || cmd === '--help') {
    console.log('Usage:\n  macrun <app.dmg|.zip|.pkg|.app> [--no-run] [--shortcut]\n  macrun inspect <file>\n  macrun list');
    return;
  }
  if (cmd === 'list') { for (const a of engine.installed()) console.log(`${a.name}\t${a.engine}\t${a.exe}`); return; }
  if (cmd === 'inspect') {
    const { report, apps } = await engine.inspect(path.resolve(rest[0]), log);
    console.log(JSON.stringify({ apps, name: report.name, id: report.id, version: report.version, engine: report.engine, detail: report.detail, native: report.native }, (k, v) => (k === 'info' ? undefined : v), 2));
    return;
  }
  const file = path.resolve(cmd);
  const flags = new Set(rest);
  const { report, result } = await engine.convert(file, { onLog: log, shortcut: flags.has('--shortcut') });
  console.log(`\n${report.name} (${report.engineLabel})`);
  for (const n of result.notes || []) console.log(`  note: ${n}`);
  if (result.kind === 'unsupported') { console.log(`  ${result.reason}`); process.exitCode = 2; return; }
  if (result.kind === 'cli') {
    console.log(`  Ready: ${result.wrapper}`);
    console.log(`  Use it like any command (add ${result.binDir} to PATH to call it from anywhere).`);
    return;
  }
  if (result.kind === 'native' && !result.exe) {
    console.log(`  Native Mac app. Translation layer outlook: ${result.outlook.level} — ${result.outlook.reason}`);
    if (result.needsDarling) console.log('  The translation layer (Darling) is not set up yet: run  macrun-setup-darling');
    for (const w of result.windows) console.log(`  A Windows app with the same name: ${w.name}  (winget install --id ${w.id} -e) — check it's the same product`);
    process.exitCode = 3;
    return;
  }
  console.log(`  Ready: ${result.exe === "wscript.exe" ? "native Mac app via the translation layer (" + result.args[0] + ")" : result.exe}`);
  if (!flags.has('--no-run')) { await engine.launch(result); console.log('  Launched.'); }
}

main().catch((e) => { console.error(`macrun: ${e.message}`); process.exitCode = 1; });

'use strict';
// Native Cocoa apps. Two routes, tried in order:
//  1. Darling (macOS translation layer) inside WSL, if it is installed.
//  2. The vendor's own Windows version, found through winget.
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const { promisify } = require('util');
const run = promisify(execFile);
const { dirs, slug } = require('../store');
const { toWsl } = require('./engines');

const DISTRO = process.env.LUMENWING_WSL || 'Ubuntu-24.04';

async function wsl(args, opts = {}) {
  // Darling is installed system-wide and its Mac prefix lives under root.
  return run('wsl.exe', ['-d', opts.distro || DISTRO, '-u', 'root', '--', ...args], { encoding: 'utf8', windowsHide: true, timeout: opts.timeout || 60000, maxBuffer: 16 * 1024 * 1024 });
}

async function darlingStatus() {
  try {
    const { stdout } = await wsl(['bash', '-lc', 'command -v darling || true']);
    return { wsl: true, darling: !!stdout.trim(), path: stdout.trim() || null };
  } catch { return { wsl: false, darling: false }; }
}

/**
 * Apple frameworks Darling actually ships, read once from its install and cached.
 * null when Darling isn't installed.
 */
let fwCache = null;
async function darlingFrameworks() {
  if (fwCache) return fwCache;
  const file = path.join(dirs.work, 'darling-frameworks.json');
  try { const c = JSON.parse(fs.readFileSync(file, 'utf8')); if (Date.now() - c.at < 7 * 864e5) return (fwCache = new Set(c.list)); } catch {}
  try {
    const { stdout } = await wsl(['bash', '-c', 'ls /usr/local/libexec/darling/System/Library/Frameworks /usr/local/libexec/darling/System/Library/PrivateFrameworks 2>/dev/null']);
    const list = stdout.split(/\r?\n/).filter((l) => /\.framework$/.test(l)).map((l) => l.replace(/\.framework$/, ''));
    if (!list.length) return null;
    fs.writeFileSync(file, JSON.stringify({ at: Date.now(), list }));
    return (fwCache = new Set(list));
  } catch { return null; }
}

/**
 * How this native app will fare, in words a person understands.
 * Measured 2026-11-02: Darling runs Mac command-line tools, but window apps
 * (even a classic 2017 Objective-C one with every library present) never show a
 * window here, so they're reported as not runnable instead of attempted.
 */
function darlingOutlook(native, available) {
  if (!native) return { level: 'unknown', reason: 'Not a Mac program.' };
  if (native.encrypted) return { level: 'no', reason: 'App Store encryption: the code is locked to Apple devices.' };
  if (native.arm64Only) return { level: 'no', reason: 'Built only for Apple chips; this PC has an Intel/AMD processor.' };
  const missing = available ? native.frameworks.filter((f) => !available.has(f)) : [];
  if (native.toolkit === 'cli') {
    if (missing.length) return { level: 'low', reason: `Command-line program, but it needs ${missing.join(', ')}, which the translation layer doesn't have.`, missing };
    return { level: 'good', reason: 'Command-line program.', missing };
  }
  if (missing.length) {
    return { level: 'no', reason: `Native Mac window app that needs ${missing.slice(0, 4).join(', ')}${missing.length > 4 ? '…' : ''}, which the translation layer doesn't have yet.`, missing };
  }
  // Every framework it uses exists in the translation layer: worth trying.
  // (convert() then checks individual functions before promising anything.)
  return { level: 'low', reason: 'Native Mac window app: runs through the translation layer; some features may not work.', missing };
}

async function wingetSearch(report) {
  const queries = [report.name, report.id].filter(Boolean);
  const seen = new Map();
  for (const q of queries) {
    try {
      const { stdout } = await run('winget', ['search', '--query', q, '--accept-source-agreements', '--disable-interactivity'], { encoding: 'utf8', windowsHide: true, timeout: 45000, maxBuffer: 8 * 1024 * 1024 });
      const lines = stdout.split(/\r?\n/);
      const hdr = lines.findIndex((l) => /^Name\s+Id\s+Version/i.test(l.trim()));
      if (hdr < 0) continue;
      const h = lines[hdr];
      const idCol = h.indexOf('Id'), verCol = h.indexOf('Version');
      for (const l of lines.slice(hdr + 2)) {
        if (!l.trim()) continue;
        const name = l.slice(0, idCol).trim();
        const id = l.slice(idCol, verCol).trim().split(/\s+/)[0];
        if (id && !seen.has(id)) seen.set(id, { name, id });
      }
    } catch {}
  }
  const want = report.name.toLowerCase().replace(/[^a-z0-9]/g, '');
  const scored = [...seen.values()].map((c) => {
    const n = c.name.toLowerCase().replace(/[^a-z0-9]/g, '');
    // Only the same name counts (allowing a suffix like "for Windows"): a loose
    // match points people at unrelated apps (Stats -> "RIGStats").
    let close = n === want || (n.startsWith(want) && /^(app|desktop|forwindows|windows|pc)?$/.test(n.slice(want.length)));
    // "Microsoft Visual Studio Code" (Microsoft.VisualStudioCode): a leading word is
    // fine only when it's the publisher from the package id, never another word
    // ("Sheet Stats" is Japplis.SheetStats, a different app).
    if (!close && n.endsWith(want) && n.length > want.length) {
      const prefix = n.slice(0, n.length - want.length);
      const publisher = String(c.id).split('.')[0].toLowerCase().replace(/[^a-z0-9]/g, '');
      close = publisher.length > 1 && prefix === publisher;
    }
    // Package-manager ids (Publisher.Name) before Store ids, which are opaque codes.
    return { ...c, score: close ? (/\./.test(c.id) ? 2 : 1) : 0 };
  }).filter((c) => c.score > 0).sort((a, b) => b.score - a.score);
  return scored.slice(0, 2);
}

// macrun's helper scripts for the translation layer (wsl/*.sh), copied into WSL.
const WSL_SCRIPTS = ['run-mac-app.sh', 'install-mac-app.sh', 'missing-symbols.sh', 'native-launch.py'];
async function installScripts(distro = DISTRO) {
  const dir = path.join(__dirname, '..', '..', '..', 'wsl');
  for (const s of WSL_SCRIPTS) {
    if (!fs.existsSync(path.join(dir, s))) continue;
    await wsl(['python3', '-c', 'import pathlib,sys; p=pathlib.Path(sys.argv[2]); p.write_bytes(pathlib.Path(sys.argv[1]).read_bytes().replace(bytes([13,10]),bytes([10]))); p.chmod(0o755)', toWsl(path.join(dir, s)), `/root/${s}`], { distro });
  }
}

/** Symbols the app needs that the translation layer lacks, as { library: [symbols] }. */
async function missingSymbols(name) {
  const { stdout } = await wsl(['bash', '/root/missing-symbols.sh', name], { timeout: 15 * 60 * 1000 });
  const out = {};
  for (const line of stdout.split(/\r?\n/)) {
    const m = /^(\S+)\s+(\d+):\s*(.*)$/.exec(line.trim());
    // libSystem entries are re-exports the checker can't see (strlen, memcpy...): not real gaps.
    if (m && m[1] !== 'libSystem') out[m[1]] = m[3].split(/\s+/).filter(Boolean);
  }
  return out;
}

async function convert(report, onLog, input) {
  const native = report.native;
  const status = await darlingStatus();
  const outlook = darlingOutlook(native, status.darling ? await darlingFrameworks() : null);
  const result = { kind: 'native', outlook, darling: status, windows: [], notes: [], engine: 'macOS translation layer (Darling)' };

  onLog('Looking for an official Windows version');
  result.windows = await wingetSearch(report);

  // Native window apps: install into the translation layer from the original
  // archive (keeps framework symlinks), check every function it imports, and only
  // offer a launcher when nothing is missing.
  if (status.darling && outlook.level !== 'no' && native && native.toolkit !== 'cli') {
    const name = slug(report.name).replace(/[^\w.-]+/g, '_');
    onLog('Setting up the translation layer');
    await installScripts();
    const source = input && /\.(zip|dmg)$/i.test(input) ? input : report.app;
    onLog('Copying the app into the translation layer');
    await wsl(['bash', '/root/install-mac-app.sh', name, toWsl(source)], { timeout: 10 * 60 * 1000 });
    onLog('Checking every function the app needs');
    const gaps = await missingSymbols(name);
    const libs = Object.keys(gaps);
    if (libs.length) {
      const count = libs.reduce((n, l) => n + gaps[l].length, 0);
      result.outlook = { level: 'no', reason: `Native Mac window app: it needs ${count} function${count === 1 ? '' : 's'} the translation layer doesn't provide yet (${libs.slice(0, 4).join(', ')}${libs.length > 4 ? '…' : ''}).`, gaps };
      return result;
    }
    // Launch hidden (no console window): wscript runs the translation layer in WSL.
    const binDir = path.join(path.dirname(dirs.apps), 'bin');
    fs.mkdirSync(binDir, { recursive: true });
    const vbs = path.join(binDir, `${name}.vbs`);
    const appDir = path.join(dirs.apps, slug(report.name));
    fs.mkdirSync(appDir, { recursive: true });
    const monitor = path.join(__dirname, '..', 'native-launcher.js');
    const config = path.join(appDir, 'macrun.json');
    const vq = (s) => String(s).replace(/"/g, '""');
    const command = `"${process.execPath}" "${monitor}" "${config}"`;
    fs.writeFileSync(vbs, `Set launcher = CreateObject("WScript.Shell")\r\nlauncher.Environment("Process")("ELECTRON_RUN_AS_NODE") = "1"\r\nlauncher.Run "${vq(command)}", 0, False\r\n`);
    const ico = report.icon ? require('../icon').icnsToIco(report.icon, path.join(appDir, 'app.ico')) : null;
    Object.assign(result, { kind: 'cmd', exe: 'wscript.exe', args: [vbs], cwd: binDir, dir: appDir, ico, nativeApp: { name, distro: DISTRO, crashlog: false } });
    result.notes.push('Native Mac app: runs through the translation layer (Darling in WSL); some features may not work.');
    return result;
  }

  if (status.darling && outlook.level !== 'no') {
    onLog('Copying the app into the translation layer');
    const name = slug(report.name).replace(/\s+/g, '_');
    const linuxDir = `/root/macrun-apps/${name}`;
    await wsl(['bash', '-lc', `mkdir -p '${linuxDir}' && rm -rf '${linuxDir}/'* && cp -r '${toWsl(report.app)}' '${linuxDir}/' && chmod -R u+rwX,+x '${linuxDir}'`], { timeout: 10 * 60 * 1000 });
    const exeRel = path.relative(report.app, report.exe).replace(/\\/g, '/');
    const inside = `/Volumes/SystemRoot${linuxDir}/${path.basename(report.app)}/${exeRel}`;
    result.kind = 'cmd';
    result.exe = 'wsl.exe';
    result.args = ['-d', DISTRO, '-u', 'root', '--', 'darling', 'shell', inside];
    result.cwd = dirs.apps;
    result.dir = dirs.apps;
    result.engine = 'macOS translation layer (Darling)';
    if (native && native.toolkit === 'cli') {
      // Command-line tools: a Windows command that forwards arguments, stdin and
      // stdout, so `name ...` works from any terminal once %LOCALAPPDATA%\macrun\bin
      // is on PATH.
      const binDir = path.join(path.dirname(dirs.apps), 'bin');
      fs.mkdirSync(binDir, { recursive: true });
      const cmdName = path.basename(report.exe).replace(/[^\w.-]/g, '_');
      const wrapper = path.join(binDir, `${cmdName}.cmd`);
      fs.writeFileSync(wrapper, `@echo off\r\nrem ${report.name}: macOS command-line tool, run through Darling by macrun\r\nwsl.exe -d ${DISTRO} -u root -- darling shell "${inside}" %*\r\n`);
      result.wrapper = wrapper;
      result.binDir = binDir;
      result.kind = 'cli';
      result.dir = binDir;
      result.notes.push(`Command-line tool: run it as "${cmdName}" (wrapper in ${binDir})`);
    }
  } else if (!status.darling && outlook.level !== 'no') {
    result.needsDarling = true;
  }
  return result;
}

async function copyLog(nativeApp) {
  const name = nativeApp.name;
  if (!/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(name)) throw new Error('Invalid native app name.');
  const logDir = path.join(dirs.root, 'logs');
  fs.mkdirSync(logDir, { recursive: true });
  const file = path.join(logDir, `${name}.log`);
  try {
    const { stdout } = await run('wsl.exe', ['-d', nativeApp.distro || DISTRO, '-u', 'root', '--', 'cat', `/tmp/macrun-${name}.log`], { encoding: 'utf8', windowsHide: true, timeout: 10000 });
    fs.writeFileSync(file, stdout);
  } catch (e) { fs.writeFileSync(file, `Could not read app log: ${e.message}\n`); }
  return file;
}

async function launchNative(result) {
  const nativeApp = result.nativeApp;
  if (!nativeApp || !/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(nativeApp.name)) throw new Error('Invalid native app identity.');
  await installScripts(nativeApp.distro || DISTRO);
  let stdout = '';
  try {
    ({ stdout } = await run('wsl.exe', ['-d', nativeApp.distro || DISTRO, '-u', 'root', '--', 'env', `LUMENWING_CRASHLOG=${nativeApp.crashlog ? '1' : ''}`, 'python3', '/root/native-launch.py', nativeApp.name], { encoding: 'utf8', windowsHide: true, timeout: 150000, maxBuffer: 1024 * 1024 }));
  } catch (e) { stdout = e.stdout || ''; }
  const events = stdout.split(/\r?\n/).filter((s) => s.startsWith('{')).map((s) => { try { return JSON.parse(s); } catch { return null; } }).filter(Boolean);
  const last = events[events.length - 1];
  if (!last || last.state !== 'ready') {
    const log = await copyLog(nativeApp);
    throw new Error(`${last && last.error || 'The translation layer could not start the app.'}\nLog: ${log}`);
  }
  return last;
}

async function removeNative(nativeApp) {
  if (!/^[A-Za-z0-9_][A-Za-z0-9_.-]*$/.test(nativeApp.name)) throw new Error('Invalid native app identity.');
  await installScripts(nativeApp.distro || DISTRO);
  const script = `import pathlib, shutil, sys, runpy
name=sys.argv[1]
helper=runpy.run_path('/root/native-launch.py')
try:
    app, executable=helper['app_info'](name)
    if helper['visible_windows'](executable): raise RuntimeError('Quit this native app before removing it.')
except ValueError:
    pass
root=pathlib.Path('/root/macrun-apps').resolve()
target=root/name
if target.is_symlink() or target.resolve().parent != root: raise ValueError('App path escapes the installation folder')
if target.exists(): shutil.rmtree(target)
`;
  await run('wsl.exe', ['-d', nativeApp.distro || DISTRO, '-u', 'root', '--', 'python3', '-c', script, nativeApp.name], { encoding: 'utf8', windowsHide: true, timeout: 30000 });
  fs.rmSync(path.join(dirs.root, 'bin', `${nativeApp.name}.vbs`), { force: true });
  fs.rmSync(path.join(dirs.root, 'logs', `${nativeApp.name}.log`), { force: true });
}

module.exports = { convert, darlingStatus, darlingOutlook, darlingFrameworks, wingetSearch, launchNative, copyLog, removeNative, DISTRO };

'use strict';
// One call: file in -> Windows app out (or the clearest possible reason why not).
const fs = require('fs');
const path = require('path');
const { spawn, execFile } = require('child_process');
const { unpack } = require('./extract');
const { analyze } = require('./analyze');
const { dirs, hashOf, slug } = require('./store');
const macho = require('./macho');

const RUNNERS = {
  electron: () => require('./runners/electron').convert,
  nwjs: () => require('./runners/engines').nwjs,
  java: () => require('./runners/engines').java,
  python: () => require('./runners/engines').python,
  love: () => require('./runners/engines').love,
  godot: () => require('./runners/engines').godot,
  script: () => require('./runners/engines').script,
  native: () => require('./runners/native').convert,
};

const ENGINE_LABEL = {
  electron: 'Electron', nwjs: 'NW.js', java: 'Java', python: 'Python', love: 'LÖVE', godot: 'Godot', script: 'Script', native: 'Native macOS', unknown: 'Unknown',
};

/** Pick the main app when a disk image holds several (e.g. an uninstaller beside the app). */
function pickApp(apps) {
  if (apps.length <= 1) return apps[0];
  const score = (p) => (/uninstall|remove|helper|updater/i.test(path.basename(p)) ? -1 : 0);
  return apps.slice().sort((a, b) => score(b) - score(a))[0];
}

async function inspect(input, onLog = () => {}) {
  const work = path.join(dirs.work, hashOf(input));
  const { apps, loose } = await unpack(input, work, onLog);
  if (!apps.length && loose.length) {
    const exe = loose[0];
    const p = macho.parse(exe);
    const fake = { app: path.dirname(exe), name: path.basename(exe), id: null, version: null, exe, icon: null, info: {}, engine: 'native', detail: {} };
    fake.native = require('./analyze').nativeProfile(exe, path.dirname(exe));
    fake.detail = fake.native || {};
    return { report: fake, apps: [], loose, slices: p && p.slices.map((s) => s.arch) };
  }
  if (!apps.length) throw new Error('No Mac app was found inside this file.');
  const app = pickApp(apps);
  onLog(`Found ${path.basename(app)}`);
  return { report: analyze(app), apps, loose: [] };
}

async function convert(input, { onLog = () => {}, shortcut = false, shortcuts = null } = {}) {
  const { report } = await inspect(input, onLog);
  onLog(`${report.name}: ${ENGINE_LABEL[report.engine] || report.engine} app`);
  const runner = RUNNERS[report.engine];
  if (!runner) {
    return { report: slim(report), result: { kind: 'unsupported', reason: 'This doesn\'t look like a program macrun knows how to run.' } };
  }
  const result = await runner()(report, onLog, input);
  // Every route that produces its own .exe gets the app's name and icon stamped in.
  // (Electron and LÖVE stamp their own: a fused LÖVE exe carries the game after the
  // PE image, and rewriting resources afterwards would cut it off.)
  if (result.kind === 'app' && result.exe && !['electron', 'love'].includes(report.engine)) {
    await require('./runners/electron').setExeInfo(result.exe, result.ico, report);
  }
  if (result.exe && result.dir && result.kind !== 'native') {
    const manifest = { name: report.name, id: report.id, version: report.version, engine: result.engine, exe: result.exe, args: result.args, cwd: result.cwd, dir: result.dir, ico: result.ico, nativeApp: result.nativeApp, source: path.resolve(input), created: new Date().toISOString() };
    const want = shortcuts || (shortcut ? { desktop: true, start: true } : null);
    if (want) { try { result.shortcuts = await makeShortcut(report.name, result, want); } catch (e) { onLog(`Could not make shortcuts: ${e.message}`); } }
    manifest.shortcuts = result.shortcuts || [];
    fs.writeFileSync(path.join(result.dir === dirs.apps ? dirs.work : result.dir, 'macrun.json'), JSON.stringify(manifest, null, 2));
  }
  return { report: slim(report), result };
}

function slim(r) {
  return { name: r.name, id: r.id, version: r.version, engine: r.engine, engineLabel: ENGINE_LABEL[r.engine], icon: r.icon, native: r.native, detail: { version: r.detail.version, toolkit: r.native && r.native.toolkit } };
}

function launch(result) {
  if (!result || !result.exe) throw new Error('Nothing to launch.');
  if (result.nativeApp) return require('./runners/native').launchNative(result);
  const child = spawn(result.exe, result.args || [], { cwd: result.cwd || undefined, detached: true, stdio: 'ignore', windowsHide: false });
  child.unref();
  return child.pid;
}

/**
 * Shortcuts so the converted app behaves like any installed program:
 * on the Desktop and in Start > Mac apps. Returns the .lnk paths made.
 */
function makeShortcut(name, result, { desktop = true, start = true } = {}) {
  const q = (s) => String(s).replace(/'/g, "''");
  const args = (result.args || []).map((a) => (/\s/.test(a) ? `"${a}"` : a)).join(' ');
  const file = `${slug(name)}.lnk`;
  const startDir = path.join(process.env.APPDATA, 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Mac apps');
  const targets = [];
  if (start) { fs.mkdirSync(startDir, { recursive: true }); targets.push(`'${q(path.join(startDir, file))}'`); }
  if (desktop) targets.push(`(Join-Path ([Environment]::GetFolderPath('Desktop')) '${q(file)}')`);
  if (!targets.length) return Promise.resolve([]);
  const ps = `$w=New-Object -ComObject WScript.Shell; foreach($l in @(${targets.join(',')})){ $s=$w.CreateShortcut($l);$s.TargetPath='${q(result.exe)}';$s.Arguments='${q(args)}';$s.WorkingDirectory='${q(result.cwd || '')}';$s.Description='${q(name)} (Mac app, via macrun)';${result.ico ? `$s.IconLocation='${q(result.ico)}';` : ''}$s.Save(); $l }`;
  return new Promise((res, rej) => execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', ps], { windowsHide: true, encoding: 'utf8' }, (e, out) => (e ? rej(e) : res(out.split('\n').map((l) => l.trim()).filter(Boolean)))));
}

function desktopDir() {
  try { return require('child_process').execFileSync('powershell.exe', ['-NoProfile', '-Command', "[Environment]::GetFolderPath('Desktop')"], { encoding: 'utf8', windowsHide: true }).trim(); } catch { return path.join(require('os').homedir(), 'Desktop'); }
}

function installed() {
  const out = [];
  for (const d of fs.readdirSync(dirs.apps)) {
    const m = path.join(dirs.apps, d, 'macrun.json');
    if (fs.existsSync(m)) { try { out.push(JSON.parse(fs.readFileSync(m, 'utf8'))); } catch {} }
  }
  return out.sort((a, b) => (a.created < b.created ? 1 : -1));
}

async function remove(name) {
  const d = path.join(dirs.apps, slug(name));
  const relative = path.relative(dirs.apps, d);
  if (!relative || relative.startsWith('..') || path.isAbsolute(relative) || path.dirname(relative) !== '.') throw new Error('Invalid installed app directory.');
  let manifest;
  try { manifest = JSON.parse(fs.readFileSync(path.join(d, 'macrun.json'), 'utf8')); } catch {}
  if (manifest && manifest.nativeApp) await require('./runners/native').removeNative(manifest.nativeApp);
  fs.rmSync(d, { recursive: true, force: true });
  fs.rmSync(path.join(process.env.APPDATA, 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'Mac apps', `${slug(name)}.lnk`), { force: true });
  fs.rmSync(path.join(desktopDir(), `${slug(name)}.lnk`), { force: true });
}

module.exports = { inspect, convert, launch, makeShortcut, installed, remove, ENGINE_LABEL };

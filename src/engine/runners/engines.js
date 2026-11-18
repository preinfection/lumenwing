'use strict';
// The other cross-platform engines: Java, Python (py2app), LÖVE, Godot,
// NW.js and script apps. Each one: fetch the Windows build of the engine,
// point it at the Mac app's (portable) game/program data.
const fs = require('fs');
const path = require('path');
const { execFile, execFileSync } = require('child_process');
const { promisify } = require('util');
const run = promisify(execFile);
const { dirs, slug, runtime } = require('../store');
const { icnsToIco } = require('../icon');

function which(cmd) {
  try {
    const out = execFileSync('where', [cmd], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] });
    return out.split(/\r?\n/).find((l) => l.trim() && !/WindowsApps\\python/i.test(l)) || null;
  } catch { return null; }
}

function appDirFor(report) {
  const dir = path.join(dirs.apps, slug(report.name));
  fs.rmSync(dir, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  fs.mkdirSync(dir, { recursive: true });
  return dir;
}

function copyResources(report, dir) {
  const dest = path.join(dir, 'Resources');
  fs.cpSync(report.detail.resources, dest, { recursive: true, dereference: true });
  return dest;
}

/* ---------------------------------------------------------------- Java -- */
async function javaHome(onLog) {
  const sys = which('javaw.exe') || which('java.exe');
  if (sys) return { javaw: sys.replace(/java\.exe$/i, 'javaw.exe').trim(), java: sys.replace(/javaw\.exe$/i, 'java.exe').trim() };
  onLog('No Java found; fetching a Java runtime');
  const rt = await runtime('temurin-jre-21', 'https://api.adoptium.net/v3/binary/latest/21/ga/windows/x64/jre/hotspot/normal/eclipse?project=jdk', onLog);
  return { javaw: path.join(rt, 'bin', 'javaw.exe'), java: path.join(rt, 'bin', 'java.exe') };
}

async function java(report, onLog) {
  const d = report.detail;
  const dir = appDirFor(report);
  onLog('Copying the Java program');
  const res = copyResources(report, dir);
  const libDir = path.join(dir, 'lib');
  fs.mkdirSync(libDir, { recursive: true });
  const jars = d.jars.filter((j) => fs.existsSync(j)).map((j) => { const t = path.join(libDir, path.basename(j)); fs.copyFileSync(j, t); return t; });
  // jpackage: copy the rest of Contents/app (config, native libs that may be cross-platform)
  const jh = await javaHome(onLog);
  const opts = (d.jvmOptions || [])
    .map((o) => String(o).replace(/\$APP_ROOT|\$\{?APP_ROOT\}?/g, dir).replace(/\$JAVAROOT/g, libDir))
    .filter((o) => !/^-Xdock|^-XstartOnFirstThread|^-Dapple\.|^-Dcom\.apple\./.test(o));
  const args = [...opts];
  if (d.mainClass) args.push('-cp', jars.join(';'), d.mainClass);
  else if (jars.length) args.push('-jar', jars[0]);
  else throw new Error('No jar files were found inside this Java app.');
  args.push(...(d.args || []));
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  return { kind: 'cmd', exe: jh.javaw, args, cwd: res, dir, ico, notes: [], engine: 'Java' };
}

/* -------------------------------------------------------------- Python -- */
async function python(report, onLog) {
  const d = report.detail;
  const dir = appDirFor(report);
  onLog('Copying the Python program');
  const res = copyResources(report, dir);
  const want = d.pythonVersion;
  let exe = null;
  const notes = [];
  if (want) {
    try { exe = execFileSync('py', [`-${want}`, '-c', 'import sys;print(sys.executable)'], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }).trim(); } catch {}
  }
  if (!exe) {
    exe = which('python.exe');
    if (exe) {
      const have = execFileSync(exe, ['-c', 'import sys;print("%d.%d"%sys.version_info[:2])'], { encoding: 'utf8' }).trim();
      if (want && have !== want) notes.push(`Built for Python ${want}; running on ${have}. Installing Python ${want} from python.org makes it more likely to work.`);
    }
  }
  if (!exe) throw new Error(`Python ${want || '3'} is needed. Install it from python.org and drop the app again.`);
  const pyw = exe.replace(/python\.exe$/i, 'pythonw.exe');
  const rel = (p) => p && path.join(res, path.relative(d.resources, p));
  const boot = `# macrun bootstrap for a py2app bundle
import os, sys, runpy
here = os.path.dirname(os.path.abspath(__file__))
res = os.path.join(here, 'Resources')
os.environ['RESOURCEPATH'] = res
os.environ['ARGVZERO'] = sys.argv[0]
extra = ${JSON.stringify([rel(d.pyZip), rel(d.pyDir) && path.join(rel(d.pyDir), 'site-packages.zip'), rel(d.pyDir) && path.join(rel(d.pyDir), 'site-packages'), res].filter(Boolean))}
for p in extra:
    if os.path.exists(p) and p not in sys.path:
        sys.path.append(p)   # after the Windows stdlib, so Mac builds of it never win
os.chdir(res)
script = ${JSON.stringify(rel(d.script) || '')}
sys.argv[0] = script
runpy.run_path(script, run_name='__main__')
`;
  fs.writeFileSync(path.join(dir, 'macrun_boot.py'), boot);
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  return { kind: 'cmd', exe: fs.existsSync(pyw) ? pyw : exe, args: [path.join(dir, 'macrun_boot.py')], cwd: res, dir, ico, notes, engine: `Python ${want || ''}`.trim() };
}

/* ---------------------------------------------------------------- LÖVE -- */
async function love(report, onLog) {
  const d = report.detail;
  const v = d.version || '11.5';
  const rt = await runtime(`love-${v}`, `https://github.com/love2d/love/releases/download/${v}/love-${v}-win64.zip`, onLog);
  const dir = appDirFor(report);
  for (const f of fs.readdirSync(rt)) if (/\.dll$|license/i.test(f)) fs.copyFileSync(path.join(rt, f), path.join(dir, f));
  // Fuse the game onto love.exe — LÖVE's own way to ship a Windows game.
  const exe = path.join(dir, `${slug(report.name)}.exe`);
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  // Name + icon go into love.exe FIRST; fusing appends the game after the PE image,
  // and editing resources afterwards would drop it.
  const base = path.join(dir, 'love-base.exe');
  fs.copyFileSync(path.join(rt, 'love.exe'), base);
  await require('./electron').setExeInfo(base, ico, report);
  fs.writeFileSync(exe, Buffer.concat([fs.readFileSync(base), fs.readFileSync(d.game)]));
  fs.rmSync(base, { force: true });
  return { kind: 'app', exe, args: [], cwd: dir, dir, ico, notes: [], engine: `LÖVE ${v}` };
}

/* --------------------------------------------------------------- Godot -- */
async function godot(report, onLog) {
  const d = report.detail;
  if (!d.version) throw new Error('Could not tell which Godot version this game was made with.');
  const tag = `${d.version}-${d.flavour || 'stable'}`;
  const file = d.mono ? `Godot_v${tag}_mono_win64.zip` : `Godot_v${tag}_win64.exe.zip`;
  const rt = await runtime(`godot-${tag}${d.mono ? '-mono' : ''}`, `https://github.com/godotengine/godot/releases/download/${tag}/${file}`, onLog);
  const dir = appDirFor(report);
  const godotExe = fs.readdirSync(rt).find((f) => /\.exe$/i.test(f) && !/console/i.test(f));
  fs.cpSync(rt, dir, { recursive: true });
  fs.rmSync(path.join(dir, '.ok'), { force: true });
  const pck = path.join(dir, `${slug(report.name)}.pck`);
  fs.copyFileSync(d.pack, pck);
  // C# games keep their assemblies beside the pck.
  for (const n of fs.readdirSync(d.resources)) if (/^data_/i.test(n)) fs.cpSync(path.join(d.resources, n), path.join(dir, n.replace(/macos|osx/i, 'windows')), { recursive: true });
  const exe = path.join(dir, `${slug(report.name)}.exe`);
  fs.renameSync(path.join(dir, godotExe), exe); // same base name as the .pck -> Godot loads it automatically
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  return { kind: 'app', exe, args: ['--main-pack', pck], cwd: dir, dir, ico, notes: d.mono ? ['C# (Mono) Godot game: the scripts are portable, but native plugins are not.'] : [], engine: `Godot ${tag}` };
}

/* --------------------------------------------------------------- NW.js -- */
async function nwjs(report, onLog) {
  const d = report.detail;
  let v = d.version;
  if (!v) { const j = await (await fetch('https://nwjs.io/versions.json')).json(); v = j.latest.replace(/^v/, ''); onLog(`NW.js version unknown; using ${v}`); }
  const rt = await runtime(`nwjs-${v}`, `https://dl.nwjs.io/v${v}/nwjs-v${v}-win-x64.zip`, onLog);
  const dir = appDirFor(report);
  fs.cpSync(rt, dir, { recursive: true });
  fs.rmSync(path.join(dir, '.ok'), { force: true });
  const app = d.appPath || path.join(d.resources, 'app.nw');
  fs.cpSync(app, path.join(dir, 'package.nw'), { recursive: true, dereference: true }); // nw.exe loads ./package.nw by itself
  const exe = path.join(dir, `${slug(report.name)}.exe`);
  fs.renameSync(path.join(dir, 'nw.exe'), exe);
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  return { kind: 'app', exe, args: [], cwd: dir, dir, ico, notes: [], engine: `NW.js ${v}` };
}

/* -------------------------------------------------------------- Script -- */
function toWsl(p) {
  const m = /^([A-Za-z]):\\(.*)$/.exec(path.resolve(p));
  return m ? `/mnt/${m[1].toLowerCase()}/${m[2].replace(/\\/g, '/')}` : p.replace(/\\/g, '/');
}

async function script(report, onLog) {
  const d = report.detail;
  const dir = appDirFor(report);
  const res = copyResources(report, dir);
  const scriptPath = path.join(dir, 'script-main');
  fs.copyFileSync(d.script, scriptPath);
  const ico = report.icon ? icnsToIco(report.icon, path.join(dir, 'app.ico')) : null;
  const base = { cwd: res, dir, ico, notes: [], engine: `${d.interpreter} script` };
  switch (d.interpreter) {
    case 'python': { const py = which('pythonw.exe') || which('python.exe'); if (!py) throw new Error('This app is a Python script; install Python first.'); return { ...base, kind: 'cmd', exe: py.trim(), args: [scriptPath] }; }
    case 'node': return { ...base, kind: 'cmd', exe: process.execPath.endsWith('node.exe') ? process.execPath : 'node', args: [scriptPath] };
    case 'applescript': throw new Error('This app is an AppleScript. AppleScript only exists on macOS.');
    default:
      return { ...base, kind: 'cmd', exe: 'wsl.exe', args: ['--cd', toWsl(res), '--', d.interpreter === 'shell' ? 'bash' : d.interpreter, toWsl(scriptPath)], notes: ['Runs in WSL (Linux), since it is a Unix script.'] };
  }
}

module.exports = { java, python, love, godot, nwjs, script, which, toWsl };

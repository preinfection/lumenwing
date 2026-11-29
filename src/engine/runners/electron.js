'use strict';
// Electron apps: the JavaScript is cross-platform, only the Electron binary is
// Mac. Swap in the Windows Electron of the same version, keep the app's
// resources, rebuild native .node modules for Windows, add the shim.
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const { promisify } = require('util');
const run = promisify(execFile);
// npm/.cmd tools need a shell on Windows, and a shell splits unquoted paths at
// spaces ("Chroma Explorer"): quote every argument that has one.
const shq = (a) => (/[\s&()^|<>]/.test(String(a)) && !/^".*"$/.test(String(a)) ? `"${a}"` : String(a));
const runShell = (cmd, args, opts) => run(shq(cmd), args.map(shq), Object.assign({}, opts, { shell: true }));
const { downloadArtifact } = require('@electron/get');
const asar = require('@electron/asar');
const { dirs, slug, runtime } = require('../store');
const { extractWith7z } = require('../extract');
const { isMachO } = require('../macho');

async function resolveVersion(version, onLog) {
  if (version && /^\d+\.\d+\.\d+/.test(version)) return version.match(/^\d+\.\d+\.\d+(?:-[\w.]+)?/)[0];
  onLog('Electron version not found in the app; using the newest stable Electron');
  const res = await fetch('https://releases.electronjs.org/releases.json');
  const list = await res.json();
  return list.find((r) => !/-/.test(r.version)).version;
}

async function electronRuntime(version, onLog) {
  const dir = path.join(dirs.runtimes, `electron-${version}`);
  if (fs.existsSync(path.join(dir, '.ok'))) return dir;
  onLog(`Downloading Windows Electron ${version}`);
  let zip;
  try {
    zip = await downloadArtifact({ version, platform: 'win32', arch: 'x64', artifactName: 'electron', cacheRoot: dirs.downloads });
  } catch (e) {
    // Same major, newest patch: the API is stable within a major.
    const major = version.split('.')[0];
    const list = await (await fetch('https://releases.electronjs.org/releases.json')).json();
    const alt = list.find((r) => r.version.startsWith(major + '.') && !/-/.test(r.version));
    if (!alt) throw e;
    onLog(`Electron ${version} unavailable, using ${alt.version}`);
    return electronRuntime(alt.version, onLog);
  }
  fs.rmSync(dir, { recursive: true, force: true });
  await extractWith7z(zip, dir, onLog);
  fs.writeFileSync(path.join(dir, '.ok'), version);
  return dir;
}

function walkFiles(dir, pred, out = []) {
  let entries;
  try { entries = fs.readdirSync(dir, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    const p = path.join(dir, e.name);
    if (e.isDirectory()) walkFiles(p, pred, out);
    else if (pred(p)) out.push(p);
  }
  return out;
}

/** Nearest package.json above a file inside node_modules. */
function owningPackage(file) {
  let d = path.dirname(file);
  for (let i = 0; i < 8; i++) {
    const pj = path.join(d, 'package.json');
    if (fs.existsSync(pj)) {
      try { const p = JSON.parse(fs.readFileSync(pj, 'utf8')); if (p.name && p.version) return { name: p.name, version: p.version, dir: d }; } catch {}
    }
    const up = path.dirname(d);
    if (up === d) break;
    d = up;
  }
  return null;
}

/** Re-fetch native modules built for Windows + this Electron, and drop them in place. */
async function fixNativeModules(resDir, electronVersion, onLog) {
  const unpacked = path.join(resDir, 'app.asar.unpacked');
  const roots = [unpacked, path.join(resDir, 'app-real')].filter((p) => fs.existsSync(p));
  const natives = roots.flatMap((r) => walkFiles(r, (p) => /\.(node|dylib|so)$/i.test(p) && isMachO(p)));
  const report = { fixed: [], failed: [], removed: [] };
  if (!natives.length) return report;
  const pkgs = new Map();
  const isMacPlatformPkg = (n) => /(^|[\/-])(darwin|macos|osx|mac)(-|$)/.test(n);
  for (const f of natives) {
    const o = owningPackage(f);
    if (o && isMacPlatformPkg(o.name)) { report.platform = (report.platform || []).concat(o.name); continue; }
    if (!o) { report.failed.push(path.basename(f)); continue; }
    const key = `${o.name}@${o.version}`;
    if (!pkgs.has(key)) pkgs.set(key, { ...o, files: [] });
    pkgs.get(key).files.push(f);
  }
  const npmCmd = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  for (const [key, p] of pkgs) {
    onLog(`Rebuilding ${key} for Windows`);
    const tmp = path.join(dirs.work, 'native', key.replace(/[\/@]/g, '_'));
    fs.rmSync(tmp, { recursive: true, force: true });
    fs.mkdirSync(tmp, { recursive: true });
    fs.writeFileSync(path.join(tmp, 'package.json'), '{"name":"macrun-native","version":"1.0.0","private":true}');
    const env = {
      ...process.env,
      npm_config_runtime: 'electron', npm_config_target: electronVersion, npm_config_disturl: 'https://electronjs.org/headers',
      npm_config_arch: 'x64', npm_config_target_arch: 'x64', npm_config_build_from_source: 'false', npm_config_platform: 'win32',
    };
    try {
      // Install without lifecycle scripts (npm may refuse them anyway), then fetch the
      // Windows binary ourselves the way the package's own install step would.
      await runShell(npmCmd, ['install', key, '--ignore-scripts', '--no-audit', '--no-fund', '--no-save', '--loglevel=error'], { cwd: tmp, env, shell: true, windowsHide: true, timeout: 10 * 60 * 1000, maxBuffer: 32 * 1024 * 1024 });
      const built = path.join(tmp, 'node_modules', ...p.name.split('/'));
      const bpkg = JSON.parse(fs.readFileSync(path.join(built, 'package.json'), 'utf8'));
      const installScript = (bpkg.scripts && (bpkg.scripts.install || bpkg.scripts.postinstall)) || '';
      const binDir = path.join(tmp, 'node_modules', '.bin');
      const hasPrebuilds = fs.existsSync(path.join(built, 'prebuilds', 'win32-x64'));
      // First choice: the package's own install steps, run for Windows + this Electron.
      // That's what a normal `npm install` would do, and it fetches extras a bare
      // prebuild misses (sharp 0.32 downloads its libvips DLLs this way).
      let ownOk = false;
      const steps = ['preinstall', 'install', 'postinstall'].filter((sc) => bpkg.scripts && bpkg.scripts[sc]);
      if (steps.length && !hasPrebuilds) {
        try {
          for (const sc of steps) await runShell(npmCmd, ['run', sc], { cwd: built, env, windowsHide: true, timeout: 10 * 60 * 1000, maxBuffer: 32 * 1024 * 1024 });
          ownOk = walkFiles(built, (f) => /\.node$/i.test(f) && !isMachO(f)).length > 0;
          if (ownOk) onLog(`Ran ${key}'s own Windows setup`);
        } catch (e) { /* fall back to the routes below */ }
      }
      if (ownOk) {
        // done: the binary folders are copied over below
      } else if (/prebuild-install/.test(installScript) || (bpkg.dependencies && bpkg.dependencies['prebuild-install'])) {
        const pb = (args) => runShell(path.join(binDir, 'prebuild-install.cmd'), [...args, '--arch', 'x64', '--platform', 'win32'], { cwd: built, env, shell: true, windowsHide: true, timeout: 5 * 60 * 1000 });
        try {
          await pb(['--runtime', 'electron', '--target', electronVersion]);
        } catch (e) {
          // N-API modules work in every Electron version: any napi prebuild will do.
          const napi = (bpkg.binary && bpkg.binary.napi_versions) || (bpkg.napi_versions) || null;
          if (!napi && !/napi/.test(JSON.stringify(bpkg.scripts || {}) + JSON.stringify(bpkg.binary || {}))) throw e;
          const versions = (napi || [3]).slice().sort((a, b) => b - a);
          let ok = false;
          for (const v of versions) { try { await pb(['--runtime', 'napi', '--target', String(v)]); ok = true; break; } catch {} }
          if (!ok) throw e;
          onLog(`Using the N-API build of ${key}`);
        }
      } else if (hasPrebuilds) {
        // prebuildify/node-gyp-build: the right binary is picked at run time from prebuilds/.
        fs.cpSync(path.join(built, 'prebuilds'), path.join(p.dir, 'prebuilds'), { recursive: true, force: true });
      } else if (/node-gyp|cmake-js/.test(installScript) || fs.existsSync(path.join(built, 'binding.gyp'))) {
        onLog(`Compiling ${key} from source`);
        await runShell(npmCmd, ['exec', '--yes', '--', 'node-gyp', 'rebuild', `--target=${electronVersion}`, '--arch=x64', '--dist-url=https://electronjs.org/headers'], { cwd: built, env, shell: true, windowsHide: true, timeout: 15 * 60 * 1000, maxBuffer: 32 * 1024 * 1024 });
      }
      const fresh = walkFiles(built, (f) => /\.node$/i.test(f) && !isMachO(f));
      let ok = 0;
      for (const f of p.files) {
        const rel = path.relative(p.dir, f);
        const same = path.join(built, rel);
        const match = (fs.existsSync(same) && !isMachO(same) && same) || fresh.find((x) => path.basename(x) === path.basename(f)) || (fresh.length === 1 && fresh[0]);
        if (match) { fs.copyFileSync(match, f.replace(/\.(dylib|so)$/i, '.node')); if (!/\.node$/i.test(f)) fs.rmSync(f); ok++; }
      }
      // Windows builds can have other file names (sharp-win32-x64.node next to DLLs):
      // bring over the whole binary folders, not just same-named files.
      for (const sub of ['build', 'vendor', 'prebuilds', 'bin', path.join('lib', 'binding')]) {
        const from = path.join(built, sub);
        if (fs.existsSync(from)) { fs.cpSync(from, path.join(p.dir, sub), { recursive: true, force: true }); ok = ok || p.files.length; }
      }
      // Some packages ship prebuilds in a different folder layout; copy the whole built package then.
      if (!ok && fresh.length) {
        fs.cpSync(built, p.dir, { recursive: true, force: true });
        ok = p.files.length;
      }
      if (ok) report.fixed.push(key); else report.failed.push(key);
    } catch (e) {
      onLog(`Could not rebuild ${key}: ${String(e.stderr || e.message).split('\n').filter(Boolean).pop()}`);
      report.failed.push(key);
    }
  }
  // Leftover Mac binaries (helpers, dylibs) can't load; rename so require() fails cleanly instead of crashing.
  // Mac binaries that are left stay in place: loading one fails, and the shim's
  // native-stub turns that failure into a stand-in (lookup helpers like `bindings`
  // still find the file, which they wouldn't if it were renamed).
  for (const f of natives) if (fs.existsSync(f) && isMachO(f)) report.removed.push(path.basename(f));
  return report;
}

/**
 * Packages like @vscode/ripgrep, esbuild, sharp or @swc/core ship one npm
 * package per platform as optionalDependencies, and a Mac build only carries
 * the darwin one. Install the win32-x64 twin into resources/node_modules, which
 * Node's lookup reaches from inside the app's asar.
 */
async function addWindowsPlatformPackages(resDir, target, onLog) {
  const manifests = [];
  if (target === 'app.asar') {
    const file = path.join(resDir, 'app.asar');
    let list = [];
    try { list = asar.listPackage(file, { isPack: false }); } catch {}
    for (const f of list) {
      if (!/[\\/]node_modules[\\/](@[^\\/]+[\\/])?[^\\/]+[\\/]package\.json$/.test(f) && !/^[\\/]package\.json$/.test(f)) continue;
      try { manifests.push(JSON.parse(asar.extractFile(file, f.replace(/^[\\/]/, '')).toString('utf8'))); } catch {}
    }
  }
  const real = path.join(resDir, 'app-real');
  for (const root of [real, path.join(resDir, 'app.asar.unpacked')]) {
    if (!fs.existsSync(root)) continue;
    for (const pj of walkFiles(root, (p) => path.basename(p) === 'package.json' && !/[\\/]test[\\/]/.test(p))) {
      try { manifests.push(JSON.parse(fs.readFileSync(pj, 'utf8'))); } catch {}
    }
  }
  const want = new Map();
  const isWin = (n) => /(^|[/-])(win32|windows|win)-x64/.test(n) && !/arm64/.test(n);
  const isMac = (n) => /darwin|macos|mac-|-mac\b|osx/.test(n);
  for (const m of manifests) {
    const opt = m.optionalDependencies || {};
    const names = Object.keys(opt);
    if (!names.some(isMac)) continue;
    for (const n of names.filter(isWin)) {
      const spec = opt[n];
      if (!want.has(n)) want.set(n, `${n}@${/^[\d^~]/.test(spec) ? spec.replace(/^[\^~]/, '') : spec}`);
    }
  }
  if (!want.size) return [];
  const have = (n) => fs.existsSync(path.join(resDir, 'node_modules', ...n.split('/'), 'package.json'));
  const todo = [...want].filter(([n]) => !have(n)).map(([, s]) => s);
  if (!todo.length) return [];
  onLog(`Adding Windows parts: ${todo.map((s) => s.replace(/@[^@]+$/, '')).join(', ')}`);
  const npmCmd = process.platform === 'win32' ? 'npm.cmd' : 'npm';
  if (!fs.existsSync(path.join(resDir, 'package.json'))) fs.writeFileSync(path.join(resDir, 'package.json'), '{"name":"macrun-platform","version":"1.0.0","private":true}');
  const added = [];
  for (const spec of todo) {
    try {
      await runShell(npmCmd, ['install', spec, '--prefix', resDir, '--ignore-scripts', '--no-audit', '--no-fund', '--no-save', '--no-package-lock', '--loglevel=error'], { cwd: resDir, shell: true, windowsHide: true, timeout: 5 * 60 * 1000, maxBuffer: 32 * 1024 * 1024 });
      added.push(spec);
    } catch (e) { onLog(`Could not add ${spec}: ${String(e.stderr || e.message).split('\n').filter(Boolean).pop()}`); }
  }
  return added;
}

/**
 * extractAll, one entry at a time: a single bad entry (e.g. a symlink to a file on
 * the developer's own Mac, baked in by mistake) must not sink the whole app.
 * Unpacked entries are read from <archive>.unpacked by extractFile itself.
 * Returns the entries that couldn't be written.
 */
function extractAsarLenient(archive, dest) {
  const skipped = [];
  fs.mkdirSync(dest, { recursive: true });
  for (const f of asar.listPackage(archive, { isPack: false })) {
    const rel = f.replace(/^[\\/]/, '');
    const out = path.join(dest, rel);
    let st;
    try { st = asar.statFile(archive, rel, false); } catch { skipped.push(rel); continue; }
    if (st.files) { fs.mkdirSync(out, { recursive: true }); continue; }
    try {
      let data;
      if (st.link) {
        // Links inside the app: copy the target's bytes. Links pointing outside: skip.
        const target = path.join(path.dirname(rel), st.link);
        data = asar.extractFile(archive, path.normalize(target));
      } else {
        data = asar.extractFile(archive, rel);
      }
      fs.mkdirSync(path.dirname(out), { recursive: true });
      fs.writeFileSync(out, data);
      if (st.executable) { try { fs.chmodSync(out, 0o755); } catch {} }
    } catch { skipped.push(rel); }
  }
  return skipped;
}

/**
 * Mac apps often bundle command-line tools (ffmpeg, ffprobe, yt-dlp) as Mac
 * executables, and on Windows look for `<name>.exe` in the same place. Put the
 * Windows build of each known tool there, or a copy already installed on this PC.
 */
const TOOL_SOURCES = {
  ffmpeg: { npm: '@ffmpeg-installer/win32-x64', file: 'ffmpeg.exe' },
  ffprobe: { npm: '@ffprobe-installer/win32-x64', file: 'ffprobe.exe' },
  'yt-dlp': { url: 'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe' },
  'youtube-dl': { url: 'https://github.com/yt-dlp/yt-dlp/releases/latest/download/yt-dlp.exe' },
};
/** Path to the Windows build of a known tool (downloaded once), or one installed on this PC. */
async function windowsTool(name, onLog) {
  const cache = path.join(dirs.work, 'tools');
  fs.mkdirSync(cache, { recursive: true });
  const src = TOOL_SOURCES[name.toLowerCase()];
  let win = null;
  try {
    if (src && src.npm) {
      const dir = path.join(cache, name);
      const found = walkFiles(dir, (x) => path.basename(x).toLowerCase() === src.file);
      if (!found.length) {
        fs.mkdirSync(dir, { recursive: true });
        if (!fs.existsSync(path.join(dir, 'package.json'))) fs.writeFileSync(path.join(dir, 'package.json'), '{"name":"macrun-tool","version":"1.0.0","private":true}');
        onLog(`Getting ${name} for Windows`);
        await runShell(process.platform === 'win32' ? 'npm.cmd' : 'npm', ['install', src.npm, '--ignore-scripts', '--no-audit', '--no-fund', '--loglevel=error'], { cwd: dir, windowsHide: true, timeout: 10 * 60 * 1000 });
      }
      win = walkFiles(dir, (x) => path.basename(x).toLowerCase() === src.file)[0] || null;
    } else if (src && src.url) {
      const file = path.join(cache, `${name}.exe`);
      if (!fs.existsSync(file)) { onLog(`Getting ${name} for Windows`); await require('../store').download(src.url, file, onLog); }
      win = file;
    }
    if (!win) {
      // Not a tool we know: use one installed on this PC, if any.
      try { win = require('child_process').execFileSync('where', [`${name}.exe`], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }).split(/\r?\n/)[0].trim() || null; } catch {}
    }
  } catch (e) { onLog(`Could not get ${name} for Windows: ${String(e.message).split('\n')[0]}`); }
  return win && fs.existsSync(win) ? win : null;
}

async function addWindowsTools(outDir, onLog) {
  const macExes = walkFiles(path.join(outDir, 'resources'), (f) => {
    const base = path.basename(f);
    if (/\.[a-z0-9]{1,5}$/i.test(base) && !/^[\w.-]+$/.test(base.replace(/\.[^.]+$/, ''))) return false;
    if (!isMachO(f)) return false;
    try { const p = require('../macho').parse(f); return p && p.slices.some((s) => s.type === 'executable'); } catch { return false; }
  });
  const added = [];
  for (const f of macExes) {
    const name = path.basename(f).replace(/\.[^.]+$/, '');
    const dest = path.join(path.dirname(f), `${name}.exe`);
    if (fs.existsSync(dest)) continue;
    const win = await windowsTool(name, onLog);
    if (win) { fs.copyFileSync(win, dest); added.push(name); }
  }
  return added;
}

async function setExeInfo(exe, ico, info) {
  try {
    const mod = require('rcedit');
    const rcedit = typeof mod === 'function' ? mod : mod.rcedit;
    const opts = { 'version-string': { ProductName: info.name, FileDescription: info.name, CompanyName: info.id || '', OriginalFilename: path.basename(exe) } };
    if (info.version && /^\d+(\.\d+){0,3}$/.test(info.version)) { opts['product-version'] = info.version; opts['file-version'] = info.version; }
    if (ico) opts.icon = ico;
    await rcedit(exe, opts);
  } catch (e) { if (process.env.LUMENWING_DEBUG) console.error('rcedit:', e.message); }
}

/**
 * Convert. Returns { exe, dir, notes: [] }.
 */
async function convert(report, onLog) {
  const d = report.detail;
  const version = await resolveVersion(d.version, onLog);
  const rt = await electronRuntime(version, onLog);
  const outDir = path.join(dirs.apps, slug(report.name));
  onLog('Building the Windows app');
  fs.rmSync(outDir, { recursive: true, force: true, maxRetries: 10, retryDelay: 300 });
  fs.cpSync(rt, outDir, { recursive: true });
  fs.rmSync(path.join(outDir, '.ok'), { force: true });
  const resDir = path.join(outDir, 'resources');
  fs.rmSync(path.join(resDir, 'default_app.asar'), { force: true });

  // Copy the Mac app's Resources (skip Mac-only bits that are just weight).
  for (const name of fs.readdirSync(d.resources)) {
    if (/\.lproj$/i.test(name) && name !== 'en.lproj') continue;
    if (/^(electron\.icns|Electron\.icns)$/.test(name)) continue;
    fs.cpSync(path.join(d.resources, name), path.join(resDir, name === 'app' ? 'app-real' : name), { recursive: true, dereference: true });
  }
  // Unpack the app's archive into a plain folder. An asar keeps a fixed list of
  // its files, so Windows binaries added next to it (sharp-win32-x64.node, a
  // platform package) would stay invisible to the app; in a folder they're found.
  if (fs.existsSync(path.join(resDir, 'app.asar'))) {
    onLog('Unpacking the app');
    const skipped = extractAsarLenient(path.join(resDir, 'app.asar'), path.join(resDir, 'app-real'));
    if (skipped.length) onLog(`Skipped ${skipped.length} broken entr${skipped.length === 1 ? 'y' : 'ies'} in the app archive`);
    fs.rmSync(path.join(resDir, 'app.asar'), { force: true });
    fs.rmSync(path.join(resDir, 'app.asar.unpacked'), { recursive: true, force: true });
  }
  const target = 'app-real';

  const native = await fixNativeModules(resDir, version, onLog);
  const platformPkgs = await addWindowsPlatformPackages(resDir, target, onLog);
  const tools = await addWindowsTools(outDir, onLog);
  // Apps that record the screen through `aperture` get macrun's recorder, which
  // needs ffmpeg: give them one if they don't ship their own.
  if (fs.existsSync(path.join(resDir, 'app-real', 'node_modules', 'aperture')) && !walkFiles(resDir, (f) => /ffmpeg\.exe$/i.test(f)).length) {
    const ff = await windowsTool('ffmpeg', onLog);
    if (ff) { fs.mkdirSync(path.join(resDir, 'macrun-tools'), { recursive: true }); fs.copyFileSync(ff, path.join(resDir, 'macrun-tools', 'ffmpeg.exe')); tools.push('ffmpeg (screen recording)'); }
  }
  if (tools.length) platformPkgs.push(...tools.map((t) => `${t}@tool`));

  // Code that builds paths like resourcesPath/app.asar.unpacked/... keeps working:
  // both old names point at the unpacked folder.
  for (const alias of ['app.asar.unpacked']) {
    try { fs.symlinkSync(path.join(resDir, 'app-real'), path.join(resDir, alias), 'junction'); } catch (e) { /* not fatal */ }
  }
  const realTarget = target;
  const shimDir = path.join(resDir, 'app');
  fs.mkdirSync(shimDir, { recursive: true });
  fs.copyFileSync(path.join(__dirname, '..', 'shim', 'electron-shim.js'), path.join(shimDir, 'shim.js'));
  fs.copyFileSync(path.join(__dirname, '..', 'shim', 'native-stub.js'), path.join(shimDir, 'native-stub.js'));
  fs.copyFileSync(path.join(__dirname, '..', 'shim', 'touchbar.js'), path.join(shimDir, 'touchbar.js'));
  fs.copyFileSync(path.join(__dirname, '..', 'shim', 'aperture-windows.js'), path.join(shimDir, 'aperture-windows.js'));
  fs.copyFileSync(path.join(__dirname, '..', 'shim', 'osascript.js'), path.join(shimDir, 'osascript.js'));
  fs.writeFileSync(path.join(shimDir, 'package.json'), JSON.stringify({ name: 'macrun-shim', main: 'shim.js', version: report.version || '1.0.0' }));
  // App-specific engine swaps (an Apple-only engine program -> a Windows replacement).
  const swaps = await require('../swaps').applySwaps(report, outDir, onLog);
  fs.writeFileSync(path.join(shimDir, 'macrun.json'), JSON.stringify({ target: realTarget, name: report.name, version: report.version, appId: report.id, redirects: swaps.redirects }));

  // Exe name + icon.
  const exe = path.join(outDir, `${slug(report.name)}.exe`);
  fs.renameSync(path.join(outDir, 'electron.exe'), exe);
  let ico = null;
  if (report.icon) ico = require('../icon').icnsToIco(report.icon, path.join(outDir, 'app.ico'));
  await setExeInfo(exe, ico, report);

  const notes = [];
  notes.push(...swaps.notes);
  if (platformPkgs.length) notes.push(`Added Windows parts: ${platformPkgs.map((s) => s.replace(/@[^@]+$/, '')).join(', ')}`);
  if (native.fixed.length) notes.push(`Rebuilt for Windows: ${native.fixed.join(', ')}`);
  if (native.failed.length) notes.push(`Turned off (Mac-only parts that couldn't be rebuilt): ${native.failed.join(', ')}`);
  return { kind: 'app', exe, args: [], cwd: outDir, dir: outDir, ico, notes, engine: `Electron ${version}` };
}

module.exports = { convert, fixNativeModules, electronRuntime, setExeInfo };

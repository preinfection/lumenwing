// Builds realistic Mac app fixtures in tests/fixtures/ (zipped .app bundles,
// laid out the way real Mac apps ship). Run once: node tests/make-fixtures.mjs
import fs from 'fs';
import path from 'path';
import { execFileSync } from 'child_process';
import { createRequire } from 'module';
const require = createRequire(import.meta.url);
const { downloadArtifact } = require('@electron/get');
const asar = require('@electron/asar');
const { sevenZip } = require('../src/engine/extract.js');

const HERE = path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, '$1'));
const SRC = path.join(HERE, 'fixtures-src');
const OUT = path.join(HERE, 'fixtures');
const TMP = path.join(HERE, '.fixture-tmp');
fs.mkdirSync(OUT, { recursive: true });
if (!process.env.KEEP) fs.rmSync(TMP, { recursive: true, force: true });
fs.mkdirSync(TMP, { recursive: true });
const SZ = sevenZip();
const only = process.argv[2];

const plist = (o) => `<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
${dict(o)}
</plist>
`;
function dict(o) {
  const val = (v) => Array.isArray(v) ? `<array>${v.map(val).join('')}</array>` : typeof v === 'object' ? dict(v) : typeof v === 'boolean' ? (v ? '<true/>' : '<false/>') : typeof v === 'number' ? `<integer>${v}</integer>` : `<string>${String(v).replace(/&/g, '&amp;').replace(/</g, '&lt;')}</string>`;
  return `<dict>${Object.entries(o).map(([k, v]) => `<key>${k}</key>${val(v)}`).join('')}</dict>`;
}
function zipApp(appDir, zipName) {
  const z = path.join(OUT, zipName);
  fs.rmSync(z, { force: true });
  try { execFileSync(SZ, ['a', '-tzip', z, appDir], { stdio: 'ignore' }); } catch (e) { if (e.status !== 1) throw e; }
  console.log('made', zipName);
}
// A minimal valid x86_64 Mach-O "executable" header so detection treats it as a real launcher.
function fakeMachO(libs = ['/usr/lib/libSystem.B.dylib']) {
  const cmds = libs.map((l) => {
    const name = Buffer.from(l + '\0');
    const size = Math.ceil((24 + name.length) / 8) * 8;
    const b = Buffer.alloc(size);
    b.writeUInt32LE(0xc, 0); b.writeUInt32LE(size, 4); b.writeUInt32LE(24, 8); name.copy(b, 24);
    return b;
  });
  const body = Buffer.concat(cmds);
  const h = Buffer.alloc(32);
  h.writeUInt32LE(0xfeedfacf, 0); h.writeUInt32LE(0x01000007, 4); h.writeUInt32LE(3, 8); h.writeUInt32LE(2, 12);
  h.writeUInt32LE(cmds.length, 16); h.writeUInt32LE(body.length, 20); h.writeUInt32LE(0x85, 24);
  return Buffer.concat([h, body, Buffer.alloc(64)]);
}
// Real icns: one PNG (ic07) entry.
function icns() {
  const png = Buffer.from('iVBORw0KGgoAAAANSUhEUgAAAIAAAACACAIAAABMXPacAAAAQ0lEQVR4nO3BAQ0AAADCoPdPbQ8HFAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAeDSIgAAB7dNaVwAAAABJRU5ErkJggg==', 'base64');
  const entry = Buffer.alloc(8); entry.write('ic07', 0, 'latin1'); entry.writeUInt32BE(8 + png.length, 4);
  const head = Buffer.alloc(8); head.write('icns', 0, 'latin1'); head.writeUInt32BE(16 + png.length, 4);
  return Buffer.concat([head, entry, png]);
}

/* ------------------------------------------------ Electron (real Mac Electron) */
if (!only || only === 'electron') {
  const version = '38.8.6';
  const zip = await downloadArtifact({ version, platform: 'darwin', arch: 'x64', artifactName: 'electron' });
  const dir = path.join(TMP, 'electron');
  try { execFileSync(SZ, ['x', '-y', `-o${dir}`, zip], { stdio: 'ignore' }); } catch (e) { if (e.status !== 2) throw e; } // symlinks
  const app = path.join(dir, 'Hello Mac.app');
  fs.renameSync(path.join(dir, 'Electron.app'), app);
  const info = path.join(app, 'Contents', 'Info.plist');
  let text = fs.readFileSync(info, 'utf8');
  text = text.replace(/(<key>CFBundleName<\/key>\s*<string>)[^<]*/, '$1Hello Mac')
    .replace(/(<key>CFBundleDisplayName<\/key>\s*<string>)[^<]*/, '$1Hello Mac')
    .replace(/(<key>CFBundleIdentifier<\/key>\s*<string>)[^<]*/, '$1com.example.hellomac')
    .replace(/(<key>CFBundleShortVersionString<\/key>\s*<string>)[^<]*/, '$12.3.4');
  fs.writeFileSync(info, text);
  const res = path.join(app, 'Contents', 'Resources');
  fs.rmSync(path.join(res, 'default_app.asar'), { force: true });
  // electron-builder style: app.asar with native modules unpacked
  const stage = path.join(TMP, 'electron-app');
  fs.cpSync(path.join(SRC, 'hello-electron'), stage, { recursive: true });
  fs.rmSync(path.join(stage, 'package-lock.json'), { force: true });
  await asar.createPackageWithOptions(stage, path.join(res, 'app.asar'), { unpack: '*.node' });
  await new Promise((r) => setTimeout(r, 1500)); // let the asar file handle close before zipping
  zipApp(app, 'hello-electron.zip');
}

/* ---------------------------------------------------------------- Java */
if (!only || only === 'java') {
  const app = path.join(TMP, 'Hello Java.app');
  const C = path.join(app, 'Contents');
  fs.mkdirSync(path.join(C, 'Java'), { recursive: true });
  fs.mkdirSync(path.join(C, 'MacOS'), { recursive: true });
  fs.mkdirSync(path.join(C, 'Resources'), { recursive: true });
  const src = path.join(TMP, 'java-src');
  fs.mkdirSync(path.join(src, 'demo'), { recursive: true });
  fs.writeFileSync(path.join(src, 'demo', 'Hello.java'), `package demo;
public class Hello {
  public static void main(String[] a) throws Exception {
    String out = System.getenv("LUMENWING_TEST_OUT");
    String s = "{\\"java\\":\\"" + System.getProperty("java.version") + "\\",\\"os\\":\\"" + System.getProperty("os.name") + "\\",\\"opt\\":\\"" + System.getProperty("macrun.opt") + "\\"}";
    java.nio.file.Files.writeString(java.nio.file.Path.of(out), s);
  }
}
`);
  const wsl = (p) => '/mnt/' + p[0].toLowerCase() + p.slice(2).replace(/\\/g, '/');
  execFileSync('wsl.exe', ['-d', 'Ubuntu-24.04', '--', 'bash', '-lc', `cd '${wsl(src)}' && javac --release 11 demo/Hello.java && jar cf '${wsl(path.join(C, 'Java', 'hello.jar'))}' demo/Hello.class`], { stdio: 'inherit' });
  fs.writeFileSync(path.join(C, 'Info.plist'), plist({ CFBundleName: 'Hello Java', CFBundleExecutable: 'JavaAppLauncher', CFBundleIdentifier: 'com.example.hellojava', CFBundleShortVersionString: '1.0', CFBundleIconFile: 'hello', JVMMainClassName: 'demo.Hello', JVMOptions: ['-Dmacrun.opt=yes', '-Xdock:name=Hello', '-Dapple.laf.useScreenMenuBar=true'] }));
  fs.writeFileSync(path.join(C, 'MacOS', 'JavaAppLauncher'), fakeMachO(['/System/Library/Frameworks/Cocoa.framework/Versions/A/Cocoa', '/usr/lib/libSystem.B.dylib']));
  fs.writeFileSync(path.join(C, 'Resources', 'hello.icns'), icns());
  zipApp(app, 'hello-java.zip');
}

/* --------------------------------------------------------------- Python */
if (!only || only === 'python') {
  const app = path.join(TMP, 'Hello Python.app');
  const C = path.join(app, 'Contents');
  const R = path.join(C, 'Resources');
  fs.mkdirSync(path.join(R, 'lib', 'python3.11'), { recursive: true });
  fs.mkdirSync(path.join(C, 'MacOS'), { recursive: true });
  fs.writeFileSync(path.join(R, '__boot__.py'), `def _run():\n    global __file__\n    import os, site\n    sys.frozen = 'macosx_app'\n    base = os.environ['RESOURCEPATH']\n    argv0 = os.path.basename(os.environ['ARGVZERO'])\n    script = SCRIPT_MAP.get(argv0, DEFAULT_SCRIPT)\nDEFAULT_SCRIPT='hello.py'\nSCRIPT_MAP={}\n_run()\n`);
  fs.writeFileSync(path.join(R, 'hello.py'), `import os, sys, json\nimport helperlib\njson.dump({"py": "%d.%d" % sys.version_info[:2], "res": bool(os.environ.get("RESOURCEPATH")), "helper": helperlib.VALUE}, open(os.environ["LUMENWING_TEST_OUT"], "w"))\n`);
  const sp = path.join(R, 'lib', 'python3.11', 'site-packages');
  fs.mkdirSync(sp, { recursive: true });
  fs.writeFileSync(path.join(sp, 'helperlib.py'), 'VALUE = 7\n');
  fs.writeFileSync(path.join(C, 'Info.plist'), plist({ CFBundleName: 'Hello Python', CFBundleExecutable: 'Hello Python', CFBundleIdentifier: 'org.pythonmac.unspecified.hello', CFBundleShortVersionString: '0.1', PyMainFileNames: ['__boot__'] }));
  fs.writeFileSync(path.join(C, 'MacOS', 'Hello Python'), fakeMachO());
  zipApp(app, 'hello-python.zip');
}

/* --------------------------------------------------------------- Script */
if (!only || only === 'script') {
  const app = path.join(TMP, 'Hello Script.app');
  const C = path.join(app, 'Contents');
  fs.mkdirSync(path.join(C, 'MacOS'), { recursive: true });
  fs.mkdirSync(path.join(C, 'Resources'), { recursive: true });
  fs.writeFileSync(path.join(C, 'MacOS', 'Hello Script'), '#!/bin/bash\n# Platypus-style launcher\necho "{\\"shell\\":\\"$(uname -s)\\"}" > "$LUMENWING_TEST_OUT_WSL"\n');
  fs.writeFileSync(path.join(C, 'Info.plist'), plist({ CFBundleName: 'Hello Script', CFBundleExecutable: 'Hello Script', CFBundleIdentifier: 'com.example.helloscript' }));
  zipApp(app, 'hello-script.zip');
}

/* --------------------------------------------- Native Cocoa (analysis only) */
if (!only || only === 'native') {
  const app = path.join(TMP, 'Hello Native.app');
  const C = path.join(app, 'Contents');
  fs.mkdirSync(path.join(C, 'MacOS'), { recursive: true });
  fs.writeFileSync(path.join(C, 'Info.plist'), plist({ CFBundleName: 'Visual Studio Code', CFBundleExecutable: 'Hello', CFBundleIdentifier: 'com.example.native' }));
  fs.writeFileSync(path.join(C, 'MacOS', 'Hello'), fakeMachO(['/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit', '/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI', '/System/Library/Frameworks/Foundation.framework/Versions/C/Foundation', '/usr/lib/libSystem.B.dylib']));
  zipApp(app, 'hello-native.zip');
}

async function fetchTo(url, file) {
  if (fs.existsSync(file)) return file;
  const res = await fetch(url, { redirect: 'follow' });
  if (!res.ok) throw new Error(`${res.status} ${url}`);
  fs.writeFileSync(file, Buffer.from(await res.arrayBuffer()));
  return file;
}
const CACHE = path.join(HERE, '.fixture-cache');
fs.mkdirSync(CACHE, { recursive: true });
const unzip = (zip, dir) => { try { execFileSync(SZ, ['x', '-y', `-o${dir}`, zip], { stdio: 'ignore' }); } catch (e) { if (e.status !== 2 && e.status !== 1) throw e; } };

/* ------------------------------------- LÖVE (official Mac LÖVE + a .love game) */
if (!only || only === 'love') {
  const zip = await fetchTo('https://github.com/love2d/love/releases/download/11.5/love-11.5-macos.zip', path.join(CACHE, 'love-11.5-macos.zip'));
  const dir = path.join(TMP, 'love');
  unzip(zip, dir);
  const app = path.join(dir, 'Hello Love.app');
  fs.renameSync(path.join(dir, 'love.app'), app);
  const info = path.join(app, 'Contents', 'Info.plist');
  fs.writeFileSync(info, fs.readFileSync(info, 'utf8')
    .replace(/(<key>CFBundleName<\/key>\s*<string>)[^<]*/, '$1Hello Love')
    .replace(/(<key>CFBundleIdentifier<\/key>\s*<string>)[^<]*/, '$1com.example.hellolove'));
  const game = path.join(TMP, 'love-game');
  fs.mkdirSync(game, { recursive: true });
  fs.writeFileSync(path.join(game, 'main.lua'), `function love.load()
  local major, minor = love.getVersion()
  local f = io.open(os.getenv("LUMENWING_TEST_OUT"), "w")
  f:write(string.format('{"love":"%d.%d","os":"%s"}', major, minor, love.system.getOS()))
  f:close()
  love.event.quit()
end
`);
  const love = path.join(app, 'Contents', 'Resources', 'hello.love');
  execFileSync(SZ, ['a', '-tzip', love, path.join(game, '*')], { stdio: 'ignore' });
  zipApp(app, 'hello-love.zip');
}

/* -------------------------------------- NW.js (official Mac NW.js + package.nw) */
if (!only || only === 'nwjs') {
  const v = (await (await fetch('https://nwjs.io/versions.json')).json()).latest;
  const zip = await fetchTo(`https://dl.nwjs.io/${v}/nwjs-${v}-osx-x64.zip`, path.join(CACHE, `nwjs-${v}-osx-x64.zip`));
  const dir = path.join(TMP, 'nwjs');
  unzip(zip, dir);
  const inner = fs.readdirSync(dir).map((n) => path.join(dir, n)).find((p) => fs.existsSync(path.join(p, 'nwjs.app'))) || dir;
  const app = path.join(dir, 'Hello NW.app');
  fs.renameSync(path.join(inner, 'nwjs.app'), app);
  const nw = path.join(app, 'Contents', 'Resources', 'app.nw');
  fs.mkdirSync(nw, { recursive: true });
  fs.writeFileSync(path.join(nw, 'package.json'), JSON.stringify({ name: 'hello-nw', main: 'index.html', window: { show: false } }));
  fs.writeFileSync(path.join(nw, 'index.html'), `<!doctype html><title>hello nw</title><script>
const fs = require('fs');
fs.writeFileSync(process.env.LUMENWING_TEST_OUT, JSON.stringify({ platform: process.platform, nw: process.versions.nw }));
nw.App.quit();
</script>`);
  const info = path.join(app, 'Contents', 'Info.plist');
  fs.writeFileSync(info, fs.readFileSync(info, 'utf8').replace(/(<key>CFBundleName<\/key>\s*<string>)[^<]*/, '$1Hello NW'));
  zipApp(app, 'hello-nwjs.zip');
}

if (!process.env.KEEP) fs.rmSync(TMP, { recursive: true, force: true });

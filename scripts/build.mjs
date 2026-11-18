// Builds macrun.exe (dist/macrun-win32-x64) and, with --install, installs it
// for this user: %LOCALAPPDATA%\Programs\macrun, Desktop + Start shortcuts,
// and "Run on Windows" in the right-click menu of .dmg / .pkg / .xip / .app.
//   node scripts/build.mjs [--install]
//   node scripts/build.mjs --uninstall
import fs from 'fs';
import path from 'path';
import { execFileSync } from 'child_process';
import { createRequire } from 'module';
const require = createRequire(import.meta.url);

const ROOT = path.resolve(path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, '$1')), '..');
const DEST = path.join(process.env.LOCALAPPDATA, 'Programs', 'macrun');
const EXE = path.join(DEST, 'macrun.exe');
const args = new Set(process.argv.slice(2));

const ps = (cmd) => execFileSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', cmd], { encoding: 'utf8', windowsHide: true }).trim();
const reg = (...a) => execFileSync('reg.exe', a, { stdio: 'ignore', windowsHide: true });
const q = (s) => s.replace(/'/g, "''");

const MENU_KEYS = [
  ...['.dmg', '.pkg', '.mpkg', '.xip'].map((e) => `HKCU\\Software\\Classes\\SystemFileAssociations\\${e}\\shell\\macrun`),
  'HKCU\\Software\\Classes\\Directory\\shell\\macrun',
];
const SHORTCUTS = () => [
  path.join(ps("[Environment]::GetFolderPath('Desktop')"), 'macrun.lnk'),
  path.join(process.env.APPDATA, 'Microsoft', 'Windows', 'Start Menu', 'Programs', 'macrun.lnk'),
];

function uninstall() {
  for (const k of MENU_KEYS) { try { reg('delete', k, '/f'); } catch {} }
  for (const l of SHORTCUTS()) fs.rmSync(l, { force: true });
  fs.rmSync(DEST, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
  console.log('macrun removed (converted apps in %LOCALAPPDATA%\\macrun were kept).');
}

if (args.has('--uninstall')) { uninstall(); process.exit(0); }

/* ------------------------------------------------------------------ build */
const { packager } = require('@electron/packager');
const electronVersion = require(path.join(ROOT, 'node_modules', 'electron', 'package.json')).version;
const [out] = await packager({
  dir: ROOT,
  name: 'macrun',
  executableName: 'macrun',
  platform: 'win32',
  arch: 'x64',
  electronVersion,
  asar: false, // macrun reads Mac apps' .asar files as plain files (process.noAsar)
  icon: path.join(ROOT, 'src', 'gui', 'icon.ico'),
  out: path.join(ROOT, 'dist'),
  overwrite: true,
  prune: true,
  appCopyright: 'macrun',
  win32metadata: { ProductName: 'macrun', FileDescription: 'Run Mac apps on Windows', CompanyName: 'macrun' },
  ignore: [/^\/tests($|\/)/, /^\/\.test-home($|\/)/, /^\/dist($|\/)/, /^\/scripts($|\/)/, /^\/macrun\.cmd$/],
});
console.log('built', out);

if (!args.has('--install')) process.exit(0);

/* ---------------------------------------------------------------- install */
try { ps("Get-Process macrun -EA SilentlyContinue | Stop-Process -Force"); } catch {}
fs.rmSync(DEST, { recursive: true, force: true, maxRetries: 5, retryDelay: 300 });
fs.mkdirSync(path.dirname(DEST), { recursive: true });
fs.cpSync(out, DEST, { recursive: true });

for (const l of SHORTCUTS()) {
  ps(`$s=(New-Object -ComObject WScript.Shell).CreateShortcut('${q(l)}');$s.TargetPath='${q(EXE)}';$s.WorkingDirectory='${q(DEST)}';$s.Description='Run Mac apps on Windows';$s.IconLocation='${q(EXE)},0';$s.Save()`);
}

for (const k of MENU_KEYS) {
  reg('add', k, '/ve', '/d', 'Run on Windows (macrun)', '/f');
  reg('add', k, '/v', 'Icon', '/d', `"${EXE}",0`, '/f');
  reg('add', `${k}\\command`, '/ve', '/d', `"${EXE}" "%1"`, '/f');
}
// Folders: only ones named *.app
reg('add', MENU_KEYS[MENU_KEYS.length - 1], '/v', 'AppliesTo', '/d', 'System.FileName:"*.app"', '/f');

console.log(`installed to ${DEST}`);

'use strict';
// macrun window: drop a Mac app, get a Windows app.
// Mac apps carry .asar archives; Electron's fs would treat them as folders
// (and lock them). macrun handles them as plain files.
process.noAsar = true;
const { app, BrowserWindow, ipcMain, dialog, shell, nativeTheme, Menu } = require('electron');
const path = require('path');
const fs = require('fs');
const { execFile, spawn } = require('child_process');
const engine = require('../engine');
const { largestPng, icnsToIco } = require('../engine/icon');
const { dirs } = require('../engine/store');

let win;
let last = null; // last conversion result

function create() {
  nativeTheme.themeSource = 'dark';
  win = new BrowserWindow({
    width: 560, height: 520, minWidth: 460, minHeight: 460,
    backgroundColor: '#0c0c0f', title: 'macrun', show: false,
    titleBarStyle: 'hidden', titleBarOverlay: { color: '#0c0c0f', symbolColor: '#a1a1aa', height: 36 },
    icon: path.join(__dirname, 'icon.png'),
    webPreferences: { preload: path.join(__dirname, 'preload.js'), contextIsolation: true, sandbox: false, backgroundThrottling: false },
  });
  win.removeMenu();
  win.loadFile(path.join(__dirname, 'index.html'));
  win.once('ready-to-show', () => {
    if (process.env.LUMENWING_SNAP) { win.setPosition(-4000, 0); win.showInactive(); } else win.show();
  });
}

// Test hook: LUMENWING_SNAP=<png> captures the window once it settles, then quits.
ipcMain.handle('snap', async (e, tag) => {
  if (!process.env.LUMENWING_SNAP) return;
  await new Promise((r) => setTimeout(r, 900));
  const img = await win.webContents.capturePage();
  fs.writeFileSync(process.env.LUMENWING_SNAP.replace(/\.png$/i, `-${tag}.png`), img.toPNG());
  if (tag === process.env.LUMENWING_SNAP_LAST) app.quit();
});

function iconData(file) {
  if (!file) return null;
  if (/\.ico$/i.test(file) && fs.existsSync(file)) return `data:image/x-icon;base64,${fs.readFileSync(file).toString('base64')}`;
  const png = /\.icns$/i.test(file) ? largestPng(file) : /\.png$/i.test(file) && fs.existsSync(file) ? fs.readFileSync(file) : null;
  return png ? `data:image/png;base64,${png.toString('base64')}` : null;
}

ipcMain.handle('convert', async (e, file) => {
  const send = (msg, extra = {}) => win.webContents.send('log', { msg, ...extra });
  try {
    const shortcuts = process.env.LUMENWING_SNAP ? null : { desktop: true, start: true };
    const { report, result } = await engine.convert(file, { onLog: send, shortcuts });
    last = result;
    return {
      ok: true,
      name: report.name, version: report.version, engine: report.engineLabel, engineFull: result.engine,
      icon: iconData(report.icon), kind: result.kind, notes: result.notes || [],
      runnable: !!result.exe && result.kind !== 'cli', cli: result.kind === 'cli' ? { wrapper: result.wrapper, binDir: result.binDir, name: require('path').basename(result.wrapper, '.cmd') } : null, outlook: result.outlook || null, windows: result.windows || [],
      needsDarling: !!result.needsDarling, reason: result.reason || null, onDesktop: !!(result.shortcuts && result.shortcuts.length),
      native: report.native ? { toolkit: report.native.toolkit, archs: report.native.archs, frameworks: report.native.frameworks } : null,
    };
  } catch (err) {
    return { ok: false, error: err.message };
  }
});

async function openApp(result) {
  try { if (result) await engine.launch(result); }
  catch (error) { dialog.showErrorBox("Couldn't start the app", error.message); }
}
ipcMain.handle('open', async () => openApp(last));
ipcMain.handle('shortcut', async (e, name) => { if (last) return engine.makeShortcut(name, last); });
ipcMain.handle('folder', async () => { if (last && last.dir) shell.openPath(last.dir); });
ipcMain.handle('choose', async () => {
  const r = await dialog.showOpenDialog(win, { properties: ['openFile'], filters: [{ name: 'Mac apps', extensions: ['dmg', 'zip', 'pkg', 'app', 'tar', 'gz', 'tgz', 'xip', '7z'] }, { name: 'All files', extensions: ['*'] }] });
  return r.canceled ? null : r.filePaths[0];
});
ipcMain.handle('installed', async () => engine.installed().map((a) => ({ name: a.name, engine: a.engine, icon: iconData(a.ico) })));
ipcMain.handle('launchInstalled', async (e, name) => {
  const a = engine.installed().find((x) => x.name === name);
  if (a) await openApp(a);
});
ipcMain.handle('removeInstalled', async (e, name) => engine.remove(name));
ipcMain.handle('appMenu', async (e, name) => {
  const installed = engine.installed().find((a) => a.name === name);
  if (!installed) return;
  const items = [{ label: 'Open', click: () => openApp(installed) }];
  if (installed.nativeApp) {
    items.push({ label: 'Show log', click: async () => {
      try { await shell.openPath(await require('../engine/runners/native').copyLog(installed.nativeApp)); }
      catch (error) { dialog.showErrorBox('Could not open log', error.message); }
    }});
    items.push({ label: 'Crash logging', type: 'checkbox', checked: !!installed.nativeApp.crashlog, click: (item) => {
      const file = path.join(dirs.apps, require('../engine/store').slug(name), 'macrun.json');
      installed.nativeApp.crashlog = item.checked;
      fs.writeFileSync(file, JSON.stringify(installed, null, 2));
    }});
  }
  items.push({ type: 'separator' }, { label: 'Remove', click: async () => {
    try { await engine.remove(name); win.webContents.send('shelfChanged'); }
    catch (error) { dialog.showErrorBox('Could not remove app', error.message); }
  }});
  Menu.buildFromTemplate(items).popup({ window: win });
});
ipcMain.handle('winget', async (e, id) => {
  // Opens a visible terminal so the person sees the official installer run.
  spawn('cmd.exe', ['/c', 'start', 'winget', 'install', '--id', id, '-e'], { detached: true, stdio: 'ignore' }).unref();
});
ipcMain.handle('setupDarling', async () => {
  const script = path.join(__dirname, '..', '..', 'wsl', 'build-darling.sh');
  spawn('cmd.exe', ['/c', 'start', 'wsl.exe', '-d', 'Ubuntu-24.04', '-u', 'root', '--', 'bash', '-lc', `sed 's/\\r$//' '${toWsl(script)}' > /root/build-darling.sh && bash /root/build-darling.sh; exec bash`], { detached: true, stdio: 'ignore' }).unref();
});
function toWsl(p) { return '/mnt/' + p[0].toLowerCase() + p.slice(2).replace(/\\/g, '/'); }

// A file passed on the command line (e.g. "Open with macrun") converts at start.
const argFile = process.argv.slice(app.isPackaged ? 1 : 2).find((a) => !a.startsWith('-') && fs.existsSync(a) && path.resolve(a) !== path.resolve(app.getAppPath()));
ipcMain.handle('argFile', () => argFile || null);

// One window: opening another file (right-click > Run on Windows) while macrun
// is open sends it to the existing window.
if (!process.env.LUMENWING_SNAP && !app.requestSingleInstanceLock()) app.quit();
app.on('second-instance', (e, argv) => {
  const f = argv.slice(1).find((a) => !a.startsWith('-') && fs.existsSync(a) && path.resolve(a) !== path.resolve(app.getAppPath()));
  if (win) { if (win.isMinimized()) win.restore(); win.focus(); if (f) win.webContents.send('openFile', f); }
});
app.whenReady().then(create);
app.on('window-all-closed', () => app.quit());

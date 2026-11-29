// Test app: a Mac-only-style Electron app. Reports what it sees, then quits.
const { app, BrowserWindow, systemPreferences } = require('electron');
const fs = require('fs');
const path = require('path');
const out = process.env.LUMENWING_TEST_OUT || path.join(require('os').tmpdir(), 'macrun-electron-test.json');
app.whenReady().then(async () => {
  const r = { platform: process.platform, version: app.getVersion(), name: app.getName(), appPath: app.getAppPath() };
  try {
    // Mac-only calls a Mac-only app would make without checking.
    app.dock.setBadge('1');
    systemPreferences.getUserDefault('AppleInterfaceStyle', 'string');
    systemPreferences.subscribeNotification('AppleInterfaceThemeChangedNotification', () => {});
    r.macApis = 'ok';
  } catch (e) { r.macApis = String(e); }
  try {
    const w = new BrowserWindow({ show: false, titleBarStyle: 'hiddenInset', vibrancy: 'sidebar', trafficLightPosition: { x: 10, y: 10 } });
    await w.loadFile(path.join(__dirname, 'index.html'));
    r.title = await w.webContents.executeJavaScript('document.title');
  } catch (e) { r.title = 'ERR ' + e; }
  try {
    // Touch Bar: a label that changes after a moment, and a button whose click must reach us.
    const { TouchBar, BrowserWindow: BW } = require('electron');
    let clicked = false;
    const live = new TouchBar.TouchBarButton({ label: 'price: ...' });
    const btn = new TouchBar.TouchBarButton({ label: 'Tap me', click: () => { clicked = true; } });
    const w2 = new BrowserWindow({ width: 500, height: 300, show: true });
    w2.setTouchBar(new TouchBar({ items: [live, new TouchBar.TouchBarSpacer({ size: 'small' }), btn] }));
    setTimeout(() => { live.label = 'price: $42'; }, 300);
    await new Promise((res) => setTimeout(res, 2500));
    const bar = BW.getAllWindows().find((w) => w.getTitle() === 'Touch Bar');
    if (!bar) r.touchBar = 'no bar window';
    else {
      r.touchBar = await bar.webContents.executeJavaScript('document.getElementById("bar").innerText');
      await bar.webContents.executeJavaScript('document.querySelectorAll(".btn")[1].click()');
      await new Promise((res) => setTimeout(res, 800));
      r.touchBarClick = clicked;
    }
  } catch (e) { r.touchBar = 'ERR ' + e.message; }
  try {
    const Database = require('better-sqlite3');
    const db = new Database(':memory:');
    r.sqlite = db.prepare('select 40 + 2 as x').get().x;
  } catch (e) { r.sqlite = 'ERR ' + e.message; }
  fs.writeFileSync(out, JSON.stringify(r));
  app.quit();
});

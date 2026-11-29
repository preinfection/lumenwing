'use strict';
// Loaded by Electron before the Mac app's own code (resources/app is searched
// before resources/app.asar). It papers over macOS-only Electron APIs, so a
// Mac-only build doesn't crash on Windows, then hands over to the real app.
const path = require('path');
const fs = require('fs');
const Module = require('module');
const electron = require('electron');
const { app } = electron;

const cfg = JSON.parse(fs.readFileSync(path.join(__dirname, 'macrun.json'), 'utf8'));
const realRoot = path.join(process.resourcesPath, cfg.target); // app.asar or app-real
const pkg = JSON.parse(fs.readFileSync(path.join(realRoot, 'package.json'), 'utf8'));

// Identity: the app should see its own path/name/version, not the shim's.
app.getAppPath = () => realRoot;
try { app.setName(pkg.productName || pkg.name || cfg.name); } catch (_e) {}
const realVersion = pkg.version || cfg.version || '0.0.0';
app.getVersion = () => realVersion;
if (process.platform === 'win32') { try { app.setAppUserModelId(cfg.appId || `macrun.${pkg.name || cfg.name}`); } catch (_e) {} }

// A function-shaped object where every property is a no-op that returns undefined.
function noop() {
  const fn = function () { return undefined; };
  return new Proxy(fn, {
    get: (t, k) => (k === 'then' ? undefined : k === Symbol.toPrimitive ? () => '' : noop()),
    apply: () => undefined,
  });
}

// Electron locks some properties (on Windows `app.dock` is a fixed `undefined`),
// so they can't be patched in place, and a Proxy over the real object can't lie
// about them either (Proxy invariants). Instead the Mac app gets a stand-in
// object that forwards everything to the real one, except what we override.
function standIn(real, overrides) {
  const target = Object.create(Object.getPrototypeOf(real));
  return new Proxy(target, {
    get(_, k) {
      if (Object.prototype.hasOwnProperty.call(overrides, k)) return overrides[k];
      const v = Reflect.get(real, k, real);
      return typeof v === 'function' && !/^[A-Z]/.test(String(k)) ? v.bind(real) : v;
    },
    set(_, k, v) { try { real[k] = v; } catch (_e) {} if (!(k in real) || real[k] !== v) overrides[k] = v; return true; },
    has(_, k) { return k in overrides || k in real; },
    // Bundlers' interop helpers (__toESM, _interopNamespace) copy the module's own
    // keys one by one, so the stand-in has to list and describe them.
    ownKeys() { return [...new Set([...Reflect.ownKeys(real), ...Reflect.ownKeys(overrides)])]; },
    getOwnPropertyDescriptor(_, k) {
      if (!(k in overrides) && !Object.prototype.hasOwnProperty.call(real, k)) return undefined;
      const self = this;
      return { configurable: true, enumerable: true, get() { return self.get(_, k); }, set(v) { self.set(_, k, v); } };
    },
  });
}

const appOverrides = {};
if (!app.dock) {
  appOverrides.dock = {
    bounce: () => 0, cancelBounce() {}, downloadFinished() {}, setBadge() {}, getBadge: () => '',
    hide() {}, show: () => Promise.resolve(), isVisible: () => false, setMenu() {}, getMenu: () => null, setIcon() {},
  };
}
for (const k of ['setAboutPanelOptions', 'hide', 'show', 'setActivationPolicy', 'isInApplicationsFolder', 'moveToApplicationsFolder', 'setSecureKeyboardEntryEnabled', 'isSecureKeyboardEntryEnabled', 'invalidateCurrentActivity', 'resignCurrentActivity', 'setUserActivity', 'updateCurrentActivity']) {
  if (typeof app[k] !== 'function') appOverrides[k] = k === 'isInApplicationsFolder' ? () => true : k === 'moveToApplicationsFolder' ? () => false : () => undefined;
}
appOverrides.getAppPath = () => realRoot;
appOverrides.getVersion = () => realVersion;

const sp = electron.systemPreferences;
const spOverrides = {};
if (sp) {
  const stubs = {
    getUserDefault: () => undefined, setUserDefault() {}, removeUserDefault() {}, registerDefaults() {},
    subscribeNotification: () => 0, unsubscribeNotification() {}, subscribeLocalNotification: () => 0, unsubscribeLocalNotification() {},
    subscribeWorkspaceNotification: () => 0, unsubscribeWorkspaceNotification() {}, postNotification() {}, postLocalNotification() {}, postWorkspaceNotification() {},
    isTrustedAccessibilityClient: () => true, askForMediaAccess: () => Promise.resolve(true),
    getMediaAccessStatus: () => 'granted', canPromptTouchID: () => false, promptTouchID: () => Promise.reject(new Error('Touch ID is not available on Windows')),
    getEffectiveAppearance: () => (electron.nativeTheme && electron.nativeTheme.shouldUseDarkColors ? 'dark' : 'light'),
    isSwipeTrackingFromScrollEventsEnabled: () => false, getSystemColor: () => '#000000',
  };
  for (const k of Object.keys(stubs)) if (typeof sp[k] !== 'function') spOverrides[k] = stubs[k];
  // Mac system color names (control-background, label, separator...) throw on
  // Windows. Answer with matching light/dark values instead.
  const dark = () => !!(electron.nativeTheme && electron.nativeTheme.shouldUseDarkColors);
  const MAC_COLORS = {
    'control-background': ['#ffffff', '#1e1e1e'], 'window-background': ['#ececec', '#323232'], 'under-page-background': ['#e5e5e5', '#282828'],
    'text-background': ['#ffffff', '#1e1e1e'], 'control': ['#ffffff', '#3c3c3c'], 'grid': ['#e6e6e6', '#1a1a1a'],
    'text': ['#000000', '#ffffff'], 'label': ['#000000', '#ffffffd9'], 'control-text': ['#000000', '#ffffffd9'], 'window-frame-text': ['#000000', '#ffffffd9'],
    'secondary-label': ['#0000007f', '#ffffff8c'], 'tertiary-label': ['#00000042', '#ffffff3f'], 'quaternary-label': ['#00000019', '#ffffff19'],
    'placeholder-text': ['#0000003f', '#ffffff3f'], 'disabled-control-text': ['#0000003f', '#ffffff3f'], 'separator': ['#0000001a', '#ffffff1a'],
    'selected-content-background': ['#0063e1', '#0058d0'], 'unemphasized-selected-content-background': ['#dcdcdc', '#464646'],
    'selected-text-background': ['#b3d7ff', '#3f638b'], 'selected-text': ['#000000', '#ffffff'], 'selected-control': ['#b3d7ff', '#3f638b'],
    'selected-menu-item-text': ['#ffffff', '#ffffff'], 'keyboard-focus-indicator': ['#0067f43f', '#1aa9ff4c'], 'link': ['#0068da', '#419cff'],
    'find-highlight': ['#ffff00', '#ffff00'], 'header-text': ['#000000d8', '#ffffffd9'], 'shadow': ['#000000', '#000000'],
    'alternate-selected-control-text': ['#ffffff', '#ffffff'], 'scrubber-textured-background': ['#ffffff', '#ffffff'],
  };
  if (typeof sp.getColor === 'function') {
    const realGetColor = sp.getColor.bind(sp);
    spOverrides.getColor = (name) => {
      try { return realGetColor(name); } catch (_e) { const c = MAC_COLORS[name]; return c ? c[dark() ? 1 : 0] : (dark() ? '#3c3c3c' : '#ffffff'); }
    };
  } else {
    spOverrides.getColor = (name) => { const c = MAC_COLORS[name]; return c ? c[dark() ? 1 : 0] : '#808080'; };
  }
  if (typeof sp.getAccentColor !== 'function') spOverrides.getAccentColor = () => '0063e1ff';
  // Renderers reach the REAL systemPreferences through `remote`, bypassing the
  // stand-in: put the same answers on the real object wherever Electron allows it.
  for (const k of Object.keys(spOverrides)) {
    try { Object.defineProperty(sp, k, { value: spOverrides[k], configurable: true, writable: true }); } catch (_e) { try { sp[k] = spOverrides[k]; } catch (_e2) {} }
  }
}

// Windows-only quirk: mac apps often quit only from the menu bar. Keep the default
// Windows behaviour (quit when the last window closes) unless the app overrides it.
let sawAllClosedHandler = false;
const origOn = app.on.bind(app);
app.on = (ev, fn) => { if (ev === 'window-all-closed') sawAllClosedHandler = true; return origOn(ev, fn); };
app.once('ready', () => setTimeout(() => {
  if (!sawAllClosedHandler) origOn('window-all-closed', () => app.quit());
}, 0));

// BrowserWindow options that only mean something on macOS: drop the ones that
// break layout on Windows (hidden title bars without a frame look like a bug).
const { BrowserWindow } = electron;
const mapOptions = (o = {}) => {
  o = Object.assign({}, o);
  if (o.titleBarStyle && o.titleBarStyle !== 'default' && !o.titleBarOverlay && o.frame !== false) {
    o.titleBarOverlay = { color: '#00000000', symbolColor: o.darkTheme ? '#ffffff' : undefined, height: 32 };
  }
  delete o.vibrancy; delete o.visualEffectState; delete o.trafficLightPosition;
  return o;
};
// Menu-bar apps place their window just under the tray icon, because the Mac
// menu bar is at the top. On Windows the tray is at the bottom, so that lands
// off-screen: keep every window inside the visible work area.
function clampToScreen(win) {
  try {
    if (!electron.screen || win.isDestroyed()) return;
    const b = win.getBounds();
    const wa = electron.screen.getDisplayMatching(b).workArea;
    const x = Math.min(Math.max(b.x, wa.x), wa.x + Math.max(0, wa.width - b.width));
    const y = Math.min(Math.max(b.y, wa.y), wa.y + Math.max(0, wa.height - b.height));
    if (x !== b.x || y !== b.y) BrowserWindow.prototype.setPosition.call(win, Math.round(x), Math.round(y));
  } catch (_e) {}
}
class MacrunWindow extends BrowserWindow {
  constructor(opts) { super(mapOptions(opts)); this.on('show', () => clampToScreen(this)); }
  setPosition() { const r = super.setPosition.apply(this, arguments); clampToScreen(this); return r; }
  setBounds() { const r = super.setBounds.apply(this, arguments); clampToScreen(this); return r; }
  setVibrancy() {}
  setWindowButtonVisibility() {}
  setTrafficLightPosition() {}
  setSheetOffset() {}
  setRepresentedFilename() {}
  setDocumentEdited() {}
  // Touch Bar -> a floating bar under the window (see touchbar.js).
  setTouchBar(tb) { try { require(path.join(__dirname, 'touchbar.js')).attach(this, tb, electron, BrowserWindow); } catch (e) { logError('touch bar', e); } }
}
// Keep each TouchBar's items so the floating bar can draw them on any Electron.
const RealTouchBar = electron.TouchBar;
let MacrunTouchBar = RealTouchBar;
if (RealTouchBar) {
  MacrunTouchBar = class extends RealTouchBar {
    constructor(opts) {
      super(opts);
      this.__macrunItems = Array.isArray(opts) ? opts : (opts && Array.isArray(opts.items) ? opts.items : null);
    }
  };
}
// Menu-bar apps live in the tray. Mac menu-bar icons are tiny black "template"
// images that vanish on a dark Windows taskbar, so they're inverted for a dark
// taskbar. LUMENWING_TRAY_CLICK=1 (tests only) clicks the icon from inside the app
// so its window can be captured without touching the real mouse.
const shimState = { trayMade: false };
const { Tray, nativeImage } = electron;
let MacrunTray = Tray;
if (Tray) {
  MacrunTray = class extends Tray {
    constructor(image) {
      const rest = Array.prototype.slice.call(arguments, 1);
      let img = image;
      try {
        const ni = typeof image === 'string' ? nativeImage.createFromPath(image) : image;
        if (ni && ni.isTemplateImage && (ni.isTemplateImage() || /Template(@\dx)?\.png$/i.test(String(image)))) {
          const bmp = ni.toBitmap(); const size = ni.getSize();
          for (let i = 0; i < bmp.length; i += 4) { bmp[i] = 255 - bmp[i]; bmp[i + 1] = 255 - bmp[i + 1]; bmp[i + 2] = 255 - bmp[i + 2]; }
          img = nativeImage.createFromBitmap(bmp, { width: size.width, height: size.height });
        }
      } catch (_e) { img = image; }
      super(img, ...rest);
      shimState.trayMade = true;
      this.__macrunTip = '';
      if (process.env.LUMENWING_TRAY_CLICK) {
        setTimeout(() => {
          const b = typeof this.getBounds === 'function' ? this.getBounds() : { x: 0, y: 0, width: 16, height: 16 };
          this.emit('click', { altKey: false, shiftKey: false, ctrlKey: false, metaKey: false }, b);
        }, 5000);
      }
    }
    // The Mac menu bar shows tray text next to the icon (live prices, timers);
    // Windows trays have no text slot, so it goes into the hover tooltip.
    setTitle(title) {
      this.__macrunTitle = String(title || '');
      try { super.setToolTip(this.__macrunTitle ? (this.__macrunTip ? `${this.__macrunTip}: ${this.__macrunTitle}` : this.__macrunTitle) : this.__macrunTip); } catch (_e) {}
    }
    getTitle() { return this.__macrunTitle || ''; }
    setToolTip(tip) {
      this.__macrunTip = String(tip || '');
      try { super.setToolTip(this.__macrunTitle ? `${this.__macrunTip}: ${this.__macrunTitle}` : this.__macrunTip); } catch (_e) {}
    }
    setHighlightMode() {}
    setPressedImage() {}
  };
}
const appStandIn = standIn(app, appOverrides);
const electronStandIn = standIn(electron, {
  app: appStandIn,
  systemPreferences: sp ? standIn(sp, spOverrides) : sp,
  BrowserWindow: MacrunWindow,
  Tray: MacrunTray,
  TouchBar: MacrunTouchBar,
});
electronStandIn.default = electronStandIn;
const origLoad = Module._load;
// Packages Mac apps use to refuse anything that isn't macOS. They report a recent
// macOS, so the app gets past its start-up check and only features that truly
// need macOS fail (and are caught) later.
const FAKE_MACOS = '15.0.0';
const macosVersion = (() => {
  const v = () => FAKE_MACOS;
  const yes = () => true;
  const noop = () => {};
  const api = function () { return FAKE_MACOS; };
  Object.assign(api, {
    isMacOS: true, isMacOs: true, getVersion: v, version: FAKE_MACOS,
    is: yes, isGreaterThanOrEqualTo: yes, assert: noop, assertGreaterThanOrEqualTo: noop, assertMacOS: noop, assertMacOs: noop,
  });
  api.default = api;
  return api;
})();
// Mac screen recorders: our recorder in place of `aperture`, and the macOS
// screen-recording permission (there's no such prompt on Windows) as granted.
const screenPermissions = { hasScreenCapturePermission: () => true, hasPromptedForPermission: () => true, resetPermissions: () => true, openSystemPreferences: () => Promise.resolve() };
const VERSION_GUARDS = { 'macos-version': macosVersion, 'mac-screen-capture-permissions': screenPermissions };
Object.defineProperty(VERSION_GUARDS, 'aperture', { enumerable: true, get: () => require(path.join(__dirname, 'aperture-windows.js')) });
Module._load = function (request, parent, isMain) {
  if (request === 'electron' || request === 'electron/main') return electronStandIn;
  if (VERSION_GUARDS[request]) return VERSION_GUARDS[request];
  return origLoad.apply(this, arguments);
};

// Mac-only native modules that couldn't be rebuilt become harmless stand-ins,
// here and in every renderer that has Node access.
const stubFile = path.join(__dirname, 'native-stub.js');
require(stubFile);
const addPreload = (ses) => {
  try {
    if (typeof ses.registerPreloadScript === 'function') ses.registerPreloadScript({ type: 'frame', filePath: stubFile, id: 'macrun-native-stub' });
    else if (typeof ses.setPreloads === 'function') ses.setPreloads([...ses.getPreloads(), stubFile]);
  } catch (_e) {}
};
app.on('session-created', addPreload);
// app.whenReady() only exists since Electron 2; 'ready' works everywhere.
const onReady = (fn) => (app.isReady() ? fn() : app.once('ready', fn));
onReady(() => { if (electron.session) addPreload(electron.session.defaultSession); });

// Mac apps run tools by their macOS paths (/usr/local/bin/x, /opt/homebrew/bin/x)
// or use Mac-only commands. Point those at the Windows equivalent, and make a
// tool that doesn't exist here an error the app can handle instead of a crash.
const cp = require('child_process');
const MAC_DIR = /^\/(usr\/local\/bin|opt\/homebrew\/bin|opt\/local\/bin|usr\/bin|bin|usr\/sbin|sbin)\//;
const whereCache = {};
const which = (name) => {
  if (name in whereCache) return whereCache[name];
  let found = null;
  try { found = cp.execFileSync('where', [name], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }).split(/\r?\n/).filter(Boolean)[0] || null; } catch (_e) {}
  return (whereCache[name] = found);
};
const MAC_COMMANDS = {
  open: (args) => ['cmd.exe', ['/c', 'start', '""'].concat(args.filter((a) => !/^-[a-zA-Z]$/.test(a)))],
  pbcopy: () => ['clip.exe', []],
  pbpaste: () => ['powershell.exe', ['-NoProfile', '-Command', 'Get-Clipboard']],
  say: (args) => ['powershell.exe', ['-NoProfile', '-Command', `Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak('${args.filter((a) => !a.startsWith('-')).join(' ').replace(/'/g, "''")}')`]],
};
// wmic was removed from Windows 11, but older apps (and the Windows code paths
// of libraries they bundle) still call it. Answer the common forms through CIM:
//   wmic [/namespace:\\root\x] <alias | path Class> [where "..."] get a,b [/value | /format:csv]
const WMIC_ALIAS = { os: 'Win32_OperatingSystem', cpu: 'Win32_Processor', computersystem: 'Win32_ComputerSystem', bios: 'Win32_BIOS', baseboard: 'Win32_BaseBoard', logicaldisk: 'Win32_LogicalDisk', diskdrive: 'Win32_DiskDrive', process: 'Win32_Process', memorychip: 'Win32_PhysicalMemory', nic: 'Win32_NetworkAdapter', nicconfig: 'Win32_NetworkAdapterConfiguration', path: null, csproduct: 'Win32_ComputerSystemProduct', desktopmonitor: 'Win32_DesktopMonitor', useraccount: 'Win32_UserAccount', service: 'Win32_Service', startup: 'Win32_StartupCommand', volume: 'Win32_Volume' };
function wmicToPowerShell(args) {
  let ns = 'root\\cimv2', cls = null, where = null, props = ['*'], fmt = 'table', delim = ',';
  const a = args.slice();
  for (let i = 0; i < a.length; i++) {
    const x = String(a[i]); const lx = x.toLowerCase();
    if (lx.startsWith('/namespace:')) ns = x.slice(11).replace(/'/g, '').replace(/^[\\/]+/, '').replace(/\//g, '\\');
    else if (lx.startsWith('/format:') || lx.startsWith('/format')) { fmt = /csv/.test(lx) ? 'csv' : /list|value/.test(lx) ? 'value' : 'table'; const d = /delimiter=([^'"]+)/i.exec(x); if (d) delim = d[1]; }
    else if (lx === '/value') fmt = 'value';
    else if (lx.startsWith('/')) continue; // /node, /user, /password, /locale...
    else if (lx === 'path') cls = a[++i];
    else if (lx === 'where') where = String(a[++i]).replace(/^"|"$/g, '').replace(/^\(|\)$/g, '');
    else if (lx === 'get') props = String(a[++i] || '*').split(',').map((p) => p.trim()).filter(Boolean);
    else if (lx === 'call' || lx === 'list') { if (lx === 'list') { fmt = 'value'; } }
    else if (!cls && WMIC_ALIAS[lx]) cls = WMIC_ALIAS[lx];
    else if (!cls) cls = x;
  }
  if (!cls) cls = 'Win32_OperatingSystem';
  const q = (s) => String(s).replace(/'/g, "''");
  const sel = props[0] === '*' ? '*' : props.map((p) => `'${q(p)}'`).join(',');
  const filter = where ? ` -Filter '${q(where)}'` : '';
  const head = `$ErrorActionPreference='Stop'; $r = @(Get-CimInstance -Namespace '${q(ns)}' -ClassName '${q(cls)}'${filter}); $p = @(${sel === '*' ? "$r[0].CimInstanceProperties.Name" : sel}); `;
  let body;
  if (fmt === 'csv') body = `''; 'Node${q(delim)}' + ($p -join '${q(delim)}'); foreach ($o in $r) { $env:COMPUTERNAME + '${q(delim)}' + (($p | ForEach-Object { $o.$_ }) -join '${q(delim)}') }`;
  else if (fmt === 'value') body = `foreach ($o in $r) { ''; foreach ($n in $p) { $n + '=' + $o.$n } }`;
  else body = `$r | Select-Object $p | Format-Table -AutoSize | Out-String -Width 4096`;
  return ['powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', head + body]];
}
const WIN_FALLBACKS = { wmic: wmicToPowerShell };

function translate(file, args) {
  if (typeof file !== 'string') return null;
  // Engine swaps: the app's Apple-only engine program -> macrun's Windows replacement,
  // run on this Electron's own Node (ELECTRON_RUN_AS_NODE).
  const norm = file.replace(/\\/g, '/');
  for (const r of cfg.redirects || []) {
    if (norm.endsWith(r.match)) return [process.execPath, [r.script].concat(args || []), Object.assign({ ELECTRON_RUN_AS_NODE: '1' }, r.env || {})];
  }
  const winBase = file.replace(/^.*[\\/]/, '').replace(/\.exe$/i, '').toLowerCase();
  if (WIN_FALLBACKS[winBase] && !which(winBase)) return WIN_FALLBACKS[winBase](args || []);
  const base = file.replace(MAC_DIR, '');
  const isMacPath = base !== file || file.startsWith('/Applications/');
  // AppleScript: macrun's own osascript (osascript.js beside this shim)
  if (base === 'osascript' && (isMacPath || !which('osascript'))) {
    return [process.execPath, [path.join(__dirname, 'osascript.js')].concat(args || []), { ELECTRON_RUN_AS_NODE: '1', LUMENWING_APP_NAME: String(cfg.name || '') }];
  }
  if (MAC_COMMANDS[base] && (isMacPath || !which(base))) return MAC_COMMANDS[base](args || []);
  if (!isMacPath) return null;
  const win = which(base) || which(base + '.exe') || which(base + '.cmd');
  return win ? [win, args || []] : ['__missing__', file];
}
const guard = (child, file) => {
  // Same behaviour as a missing tool on a Mac, minus the crash when the app has no handler.
  if (child && typeof child.on === 'function' && child.listenerCount && child.listenerCount('error') === 0) {
    child.on('error', (e) => { try { process.emitWarning(`macrun: ${file} isn't available on Windows (${e.code || e.message})`); } catch (_e) {} });
  }
  return child;
};
for (const fnName of ['spawn', 'execFile']) {
  const orig = cp[fnName];
  cp[fnName] = function (file, args) {
    const rest = Array.prototype.slice.call(arguments, 1);
    const hasArgs = Array.isArray(args);
    const t = translate(file, hasArgs ? args : []);
    if (!t) return guard(orig.apply(this, arguments), file); // also: Windows tools that are gone (wmic on Windows 11)
    if (t[0] === '__missing__') return guard(orig.apply(this, arguments), file);
    const tail = hasArgs ? rest.slice(1) : rest;
    let opts = tail[0] && typeof tail[0] === 'object' ? Object.assign({ windowsHide: true }, tail[0]) : null;
    if (t[2]) { // engine swap: extra environment for our replacement program
      const extra = tail[0] && typeof tail[0] === 'object' ? tail.slice(1) : tail;
      opts = Object.assign({ windowsHide: true }, opts || {});
      opts.env = Object.assign({}, process.env, opts.env || {}, t[2]);
      return guard(orig.apply(this, [t[0], t[1], opts].concat(extra)), file);
    }
    return guard(orig.apply(this, [t[0], t[1]].concat(opts ? [opts].concat(tail.slice(1)) : tail)), file);
  };
}
// Options for a translated command that brings its own environment (engine
// swaps, osascript): the env must reach the child, or Electron starts as an app.
const withEnv = (opts, env) => {
  const o = Object.assign({ windowsHide: true }, opts && typeof opts === 'object' ? opts : {});
  delete o.shell; // exec's POSIX shell option means nothing to execFile here
  o.env = Object.assign({}, process.env, o.env || {}, env);
  return o;
};
// POSIX shell words for a simple command line (quotes and escapes only), or
// null if it uses pipes, redirection, variables or other shell syntax.
function shellWords(cmd) {
  const out = [];
  let cur = null;
  let i = 0;
  while (i < cmd.length) {
    const c = cmd[i];
    if (c === ' ' || c === '\t' || c === '\n') { if (cur !== null) { out.push(cur); cur = null; } i++; continue; }
    if (c === "'") { const j = cmd.indexOf("'", i + 1); if (j < 0) return null; cur = (cur || '') + cmd.slice(i + 1, j); i = j + 1; continue; }
    if (c === '"') {
      let s = '';
      i++;
      while (i < cmd.length && cmd[i] !== '"') {
        if (cmd[i] === '\\' && i + 1 < cmd.length && '"\\$`\n'.indexOf(cmd[i + 1]) !== -1) { s += cmd[i + 1]; i += 2; } else if (cmd[i] === '$' || cmd[i] === '`') return null; else s += cmd[i++];
      }
      if (i >= cmd.length) return null;
      i++;
      cur = (cur || '') + s;
      continue;
    }
    if (c === '\\' && i + 1 < cmd.length) { cur = (cur || '') + cmd[i + 1]; i += 2; continue; }
    if ('|&;<>()$`'.indexOf(c) !== -1 || (cur === null && '*?[{~#'.indexOf(c) !== -1)) return null;
    cur = (cur || '') + c;
    i++;
  }
  if (cur !== null) out.push(cur);
  return out;
}
// A command string whose program translates to one needing its own env
// (osascript -e '...'): run it directly, without cmd.exe (which can't read
// the POSIX quoting Mac apps write).
const directRoute = (command) => {
  if (typeof command !== 'string') return null;
  const words = shellWords(command);
  if (!words || !words.length) return null;
  const t = translate(words[0], words.slice(1));
  return t && t[0] !== '__missing__' && t[2] ? t : null;
};
const origExec = cp.exec;
cp.exec = function (command) {
  const direct = directRoute(command);
  if (direct) {
    const opts = arguments[1] && typeof arguments[1] === 'object' ? arguments[1] : null;
    const cb = typeof arguments[arguments.length - 1] === 'function' ? arguments[arguments.length - 1] : undefined;
    return guard(cp.execFile(direct[0], direct[1], withEnv(opts, direct[2]), cb), command);
  }
  if (typeof command === 'string') {
    const m = /^\s*("?)(\/[^\s"]+)\1(.*)$/.exec(command);
    if (m) {
      const t = translate(m[2], []);
      if (t && t[0] !== '__missing__') arguments[0] = `"${t[0]}"${t[1].length ? ' ' + t[1].map((a) => `"${a}"`).join(' ') : ''}${m[3]}`;
    } else {
      const first = command.trim().split(/\s+/)[0];
      if (MAC_COMMANDS[first] && !which(first)) {
        const t = MAC_COMMANDS[first](command.trim().split(/\s+/).slice(1));
        arguments[0] = `"${t[0]}" ${t[1].map((a) => `"${a}"`).join(' ')}`;
      }
    }
  }
  return guard(origExec.apply(this, arguments), command);
};
// Synchronous forms: same translation (a missing tool still throws, as it would on a Mac).
for (const fnName of ['execFileSync', 'spawnSync']) {
  const orig = cp[fnName];
  if (typeof orig !== 'function') continue;
  cp[fnName] = function (file, args) {
    const hasArgs = Array.isArray(args);
    const t = translate(file, hasArgs ? args : []);
    if (!t || t[0] === '__missing__') return orig.apply(this, arguments);
    const rest = Array.prototype.slice.call(arguments, hasArgs ? 2 : 1);
    if (t[2]) return orig.apply(this, [t[0], t[1], withEnv(rest[0], t[2])].concat(rest.slice(rest[0] && typeof rest[0] === 'object' ? 1 : 0)));
    return orig.apply(this, [t[0], t[1]].concat(rest));
  };
}
const origExecSync = cp.execSync;
cp.execSync = function (command) {
  const direct = directRoute(command);
  if (direct) return cp.execFileSync(direct[0], direct[1], withEnv(arguments[1], direct[2]));
  if (typeof command === 'string') {
    const parts = command.trim().split(/\s+/);
    const t = translate(parts[0], parts.slice(1));
    if (t && t[0] !== '__missing__') arguments[0] = `"${t[0]}" ${t[1].map((a) => `"${String(a).replace(/"/g, '\\"')}"`).join(' ')}`;
  }
  return origExecSync.apply(this, arguments);
};

// Safety net. A Mac app's main process often throws in a macOS-only code path
// (a Mac API, a Mac file path) that has nothing to do with its window. Electron's
// default is a blocking error box. Instead: log it and keep the app running.
// If the app never manages to show anything, say so plainly instead of sitting
// invisible.
const logDir = path.join(process.env.LOCALAPPDATA || require('os').tmpdir(), 'macrun', 'logs');
const logFile = path.join(logDir, `${String(cfg.name || 'app').replace(/[^\w.-]+/g, '_')}.log`);
const errors = [];
function logError(kind, e) {
  const text = (e && e.stack) || String(e);
  errors.push(text.split('\n')[0]);
  // Old Node has no recursive mkdir and throws EEXIST: keep it apart from the write.
  try { fs.mkdirSync(logDir, { recursive: true }); } catch (_e) {}
  try { fs.appendFileSync(logFile, `[${new Date().toISOString()}] ${kind}: ${text}\n`); } catch (_e) {}
  try { process.emitWarning(`macrun caught ${kind}: ${text.split('\n')[0]}`); } catch (_e) {}
}
try { fs.mkdirSync(logDir, { recursive: true }); } catch (_e) {}
try { fs.writeFileSync(logFile, `[${new Date().toISOString()}] start ${cfg.name} ${cfg.version || ''} on Electron ${process.versions.electron}\n`); } catch (_e) {}
process.on('uncaughtException', (e) => logError('error', e));
process.on('unhandledRejection', (e) => logError('promise rejection', e));
onReady(() => setTimeout(() => {
  const wins = electron.BrowserWindow.getAllWindows ? electron.BrowserWindow.getAllWindows() : [];
  if (wins.length || shimState.trayMade || !errors.length) return;
  try {
    const choice = electron.dialog.showMessageBoxSync
      ? electron.dialog.showMessageBoxSync({ type: 'error', title: cfg.name, message: `${cfg.name} couldn't start on Windows`, detail: `${errors[0]}\n\nThe full log is in:\n${logFile}`, buttons: ['Open log', 'Close'], defaultId: 1 })
      : 1;
    if (choice === 0) electron.shell.openPath ? electron.shell.openPath(logFile) : electron.shell.openItem(logFile);
  } catch (_e) {}
  app.quit();
}, 15000));

// Run the real app as if Electron had loaded it directly.
const main = path.join(realRoot, pkg.main || 'index.js');
// Packaged apps get argv = [exe, ...files]; leave it as is, or the app treats its own path as a file to open.
const isESM = /\.mjs$/i.test(main) || (pkg.type === 'module' && !/\.cjs$/i.test(main));
// Kept out of the parser: Electron 1.x (Node 6) can't read import().
const dynamicImport = (file) => new Function('u', 'return import(u)')(require('url').pathToFileURL(file).href);

if (isESM) {
  // ES-module apps: `import ... from "electron"` doesn't pass through Module._load,
  // so on Node versions with in-thread hooks (Electron 34+), serve them the same
  // stand-in electron object through a tiny generated module.
  global.__macrunElectron = electronStandIn;
  try {
    const nodeModule = require('module');
    if (typeof nodeModule.registerHooks === 'function') {
      const keys = Object.keys(electron).filter((k) => /^[A-Za-z_$][\w$]*$/.test(k) && k !== 'default');
      const NL = String.fromCharCode(10);
      const src = ['const e = globalThis.__macrunElectron;', 'export default e;']
        .concat(keys.map((k) => `export const ${k} = e[${JSON.stringify(k)}];`)).join(NL);
      nodeModule.registerHooks({
        resolve(specifier, context, nextResolve) {
          if ((specifier === 'electron' || specifier === 'electron/main') && context.parentURL && !/macrun-electron/.test(context.parentURL)) {
            return { url: 'macrun-electron:stand-in', format: 'module', shortCircuit: true };
          }
          return nextResolve(specifier, context);
        },
        load(url, context, nextLoad) {
          if (url === 'macrun-electron:stand-in') return { format: 'module', source: src, shortCircuit: true };
          return nextLoad(url, context);
        },
      });
    }
  } catch (e) { logError('setup', e); }
  dynamicImport(main).catch((e) => { logError('error', e); });
} else {
  const m = new Module(main, null);
  m.filename = main;
  m.paths = Module._nodeModulePaths(path.dirname(main));
  process.mainModule = m;
  require.main = m;
  Module._cache[main] = m;
  try {
    m.load(main);
  } catch (e) {
    if (e && (e.code === 'ERR_REQUIRE_ESM' || e.code === 'ERR_REQUIRE_ASYNC_MODULE')) dynamicImport(main).catch((err) => logError('error', err));
    else logError('error', e);
  }
}

'use strict';
// macrun's Touch Bar for Windows. A Mac app hands a window a TouchBar (buttons,
// labels, sliders, segmented controls...); on a Mac that strip lives above the
// keyboard. Here it becomes a small dark bar floating just under the app's
// window: same items, kept in sync with the app, clicks sent back to it.
// Original code; ES2016 so it runs in Electron back to 1.6 (first Touch Bar API).

const bars = new Map(); // BrowserWindow -> state
let ipcReady = false;
let seq = 0;

const PAGE = `<!doctype html><html><head><meta charset="utf-8"><title>Touch Bar</title><style>
html,body{margin:0;height:100%;background:#1c1c1e;color:#f2f2f7;font:13px/1 -apple-system,"Segoe UI Variable Text","Segoe UI",sans-serif;-webkit-user-select:none;user-select:none;overflow:hidden}
#bar{display:flex;align-items:center;gap:6px;height:100%;padding:0 10px;white-space:nowrap}
.btn,.seg button{height:30px;padding:0 14px;border:0;border-radius:7px;background:#3a3a3c;color:inherit;font:inherit;cursor:pointer}
.btn:hover,.seg button:hover{filter:brightness(1.18)}
.btn:active{filter:brightness(.9)}
.lbl{padding:0 6px}
.sp-small{width:8px}.sp-large{width:24px}.sp-flexible{flex:1}
.seg{display:flex;gap:2px}.seg button.on{background:#636366}
.sld{display:flex;align-items:center;gap:8px}.sld input{width:160px;accent-color:#0a84ff}
img{height:18px;vertical-align:middle}
</style></head><body><div id="bar"></div><script>
const { ipcRenderer } = require('electron');
const BAR = location.hash.slice(1);
const send = (path, value) => ipcRenderer.send('macrun-touchbar', { bar: BAR, path, value });
function el(tag, cls, text) { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; }
function draw(items, parent, prefix) {
  items.forEach((it, i) => {
    const path = prefix.concat(i);
    let e;
    if (it.type === 'spacer') e = el('div', 'sp-' + (it.size || 'small'));
    else if (it.type === 'label') { e = el('span', 'lbl', it.label || ''); if (it.textColor) e.style.color = it.textColor; }
    else if (it.type === 'button') {
      e = el('button', 'btn'); if (it.icon) { const im = el('img'); im.src = it.icon; e.appendChild(im); }
      if (it.label) e.appendChild(document.createTextNode((it.icon ? ' ' : '') + it.label));
      if (it.textColor) e.style.color = it.textColor; if (it.backgroundColor) e.style.background = it.backgroundColor;
      e.onclick = () => send(path);
    } else if (it.type === 'slider') {
      e = el('label', 'sld'); if (it.label) e.appendChild(el('span', '', it.label));
      const r = el('input'); r.type = 'range'; r.min = it.minValue || 0; r.max = it.maxValue == null ? 100 : it.maxValue; r.value = it.value || 0;
      r.oninput = () => send(path, Number(r.value)); e.appendChild(r);
    } else if (it.type === 'segmented_control') {
      e = el('div', 'seg');
      (it.segments || []).forEach((s, j) => { const b = el('button', j === it.selectedIndex ? 'on' : '', s.label || ''); b.onclick = () => send(path, j); e.appendChild(b); });
    } else if (it.type === 'group' || it.type === 'popover' || it.type === 'scrubber') {
      e = el('div', 'seg'); draw(it.children || [], e, path);
    } else if (it.type === 'colorpicker') {
      e = el('input'); e.type = 'color'; e.value = it.selectedColor || '#ffffff'; e.oninput = () => send(path, e.value);
    } else return;
    parent.appendChild(e);
  });
}
ipcRenderer.on('macrun-touchbar-render', (ev, items) => {
  const bar = document.getElementById('bar'); bar.textContent = ''; draw(items, bar, []);
  ipcRenderer.send('macrun-touchbar-size', { bar: BAR, width: Math.ceil(bar.scrollWidth) + 4 });
});
ipcRenderer.send('macrun-touchbar-ready', { bar: BAR });
</script></body></html>`;

function itemsOf(tb) {
  if (!tb) return [];
  if (Array.isArray(tb.__macrunItems)) return tb.__macrunItems;
  const o = tb.orderedItems || tb.ordereredItems; // (sic) older Electron spelled it that way
  if (Array.isArray(o)) return o;
  if (tb.items) return Array.isArray(tb.items) ? tb.items : Object.keys(tb.items).map((k) => tb.items[k]);
  return [];
}

function iconUrl(icon) {
  try { return icon && typeof icon.toDataURL === 'function' && !icon.isEmpty() ? icon.toDataURL() : null; } catch (e) { return null; }
}

// Plain data for the page (and for change detection).
function describe(items) {
  return items.map((it) => {
    if (!it) return { type: 'spacer' };
    const d = { type: it.type, label: it.label, textColor: it.textColor, backgroundColor: it.backgroundColor, size: it.size };
    if (it.type === 'button') d.icon = iconUrl(it.icon);
    if (it.type === 'slider') { d.value = it.value; d.minValue = it.minValue; d.maxValue = it.maxValue; }
    if (it.type === 'segmented_control') { d.segments = (it.segments || []).map((s) => ({ label: s.label })); d.selectedIndex = it.selectedIndex; }
    if (it.type === 'colorpicker') d.selectedColor = it.selectedColor;
    if (it.type === 'group') d.children = describe(itemsOf(it.items));
    if (it.type === 'popover') d.children = describe(itemsOf(it.items)).concat(it.label ? [] : []);
    if (it.type === 'scrubber') d.children = (it.items || []).map((s) => ({ type: 'button', label: s.label, icon: iconUrl(s.icon) }));
    return d;
  });
}

function itemAt(items, path) {
  let list = items, it = null;
  for (let i = 0; i < path.length; i++) {
    it = list[path[i]];
    if (!it) return null;
    if (i < path.length - 1) list = it.type === 'scrubber' ? (it.items || []) : itemsOf(it.items);
  }
  return it;
}

// Tell the app its item was used, the way Electron's Touch Bar would.
function interact(state, path, value) {
  const top = itemAt(itemsOf(state.tb), path.slice(0, 1));
  const it = itemAt(itemsOf(state.tb), path);
  if (!it) return;
  let details;
  if (top && top.type === 'scrubber') {
    const idx = path[1];
    details = idx; if (typeof top.select === 'function') top.select(idx);
    if (typeof top.onSelect === 'function') top.onSelect(idx); else if (top.emit) top.emit('select', idx);
    return;
  }
  if (it.type === 'slider') { it.value = value; details = { value }; }
  else if (it.type === 'segmented_control') { it.selectedIndex = value; details = { selectedIndex: value, isSelected: true }; }
  else if (it.type === 'colorpicker') { it.selectedColor = value; details = { color: value }; }
  if (typeof it.onInteraction === 'function') it.onInteraction(details);
  else if (typeof it.emit === 'function') { it.emit('interaction', details); if (it.type === 'button') it.emit('click'); }
  if (it.type === 'button' && typeof it._click === 'function') it._click();
}

function position(state) {
  const { win, bar } = state;
  if (bar.isDestroyed() || win.isDestroyed()) return;
  if (!win.isVisible() || win.isMinimized() || !state.items.length) { bar.hide(); return; }
  const b = win.getBounds();
  const w = Math.max(120, Math.min(state.width || 400, 1100));
  let x = Math.round(b.x + (b.width - w) / 2), y = b.y + b.height + 6;
  try {
    const wa = state.electron.screen.getDisplayMatching(b).workArea;
    if (y + 44 > wa.y + wa.height) y = b.y + b.height - 50; // no room below: sit on the window's bottom edge
    x = Math.min(Math.max(x, wa.x), wa.x + wa.width - w);
  } catch (e) {}
  bar.setBounds({ x, y, width: w, height: 44 });
  if (!bar.isVisible()) bar.showInactive();
}

function setupIpc(electron) {
  if (ipcReady) return; ipcReady = true;
  const find = (id) => { let s = null; bars.forEach((v) => { if (v.id === id) s = v; }); return s; };
  electron.ipcMain.on('macrun-touchbar-ready', (e, m) => { const s = find(m.bar); if (s) { s.ready = true; s.last = null; tick(s); } });
  electron.ipcMain.on('macrun-touchbar-size', (e, m) => { const s = find(m.bar); if (s) { s.width = m.width; position(s); } });
  electron.ipcMain.on('macrun-touchbar', (e, m) => { const s = find(m.bar); if (s) { interact(s, m.path, m.value); tick(s); } });
}

function tick(state) {
  if (!state.ready || state.bar.isDestroyed()) return;
  state.items = itemsOf(state.tb);
  const snap = JSON.stringify(describe(state.items));
  if (snap !== state.last) { state.last = snap; state.bar.webContents.send('macrun-touchbar-render', JSON.parse(snap)); }
  position(state);
}

/** win.setTouchBar(tb) on Windows. */
function attach(win, tb, electron, BaseWindow) {
  setupIpc(electron);
  let state = bars.get(win);
  if (!tb) { if (state) { clearInterval(state.timer); if (!state.bar.isDestroyed()) state.bar.destroy(); bars.delete(win); } return; }
  if (!state) {
    const bar = new BaseWindow({
      width: 400, height: 44, show: false, frame: false, resizable: false, movable: false, minimizable: false, maximizable: false,
      fullscreenable: false, skipTaskbar: true, alwaysOnTop: true, focusable: false, backgroundColor: '#1c1c1e', title: 'Touch Bar',
      webPreferences: { nodeIntegration: true, contextIsolation: false, sandbox: false },
    });
    state = { win, bar, tb, id: `tb${++seq}`, electron, items: [], ready: false, last: null, width: 0 };
    bars.set(win, state);
    bar.loadURL('data:text/html;charset=utf-8,' + encodeURIComponent(PAGE) + '#' + state.id);
    const follow = () => position(state);
    ['move', 'resize', 'show', 'hide', 'minimize', 'restore', 'maximize', 'unmaximize'].forEach((ev) => win.on(ev, follow));
    win.on('closed', () => { clearInterval(state.timer); if (!bar.isDestroyed()) bar.destroy(); bars.delete(win); });
    state.timer = setInterval(() => tick(state), 400); // labels change by assignment; poll for them
  }
  state.tb = tb;
  state.last = null;
  tick(state);
}

module.exports = { attach, describe, itemsOf };

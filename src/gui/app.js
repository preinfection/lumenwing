'use strict';
const $ = (id) => document.getElementById(id);
const stage = $('stage');
const set = (s) => { stage.dataset.state = s; };

const ICONS = {
  play: '<svg viewBox="0 0 24 24"><path d="M7 5v14l11-7z" fill="currentColor"/></svg>',
  pin: '<svg viewBox="0 0 24 24"><path d="M4 4h7v7H4zM13 4h7v7h-7zM4 13h7v7H4zM16.5 13v7M13 16.5h7" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>',
  check: '<svg viewBox="0 0 24 24"><path d="M5 12.5l4.5 4.5L19 7.5" fill="none" stroke="currentColor" stroke-width="2.2" stroke-linecap="round" stroke-linejoin="round"/></svg>',
  folder: '<svg viewBox="0 0 24 24"><path d="M3 7a2 2 0 0 1 2-2h4l2 2h8a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>',
  windows: '<svg viewBox="0 0 24 24"><path d="M3 5.5l7.5-1v7H3zM12 4.3L21 3v8.5h-9zM3 13h7.5v7L3 19zM12 13h9v8l-9-1.3z" fill="currentColor"/></svg>',
  layers: '<svg viewBox="0 0 24 24"><path d="M12 3l9 5-9 5-9-5zM3 13l9 5 9-5" fill="none" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/></svg>',
};

function btn(label, icon, onClick, primary = false) {
  const b = document.createElement('button');
  b.className = 'btn' + (primary ? ' primary' : '');
  b.innerHTML = `${ICONS[icon] || ''}<span>${label}</span>`;
  b.addEventListener('click', () => onClick(b));
  return b;
}
function chip(text, tone = '') {
  const c = document.createElement('span');
  c.className = 'chip ' + tone;
  c.innerHTML = `<i></i>${text}`;
  return c;
}
function iconInto(el, src, name) {
  el.innerHTML = '';
  if (src) { const i = new Image(); i.src = src; i.alt = ''; el.appendChild(i); }
  else { el.innerHTML = `<span style="font-size:32px;font-weight:600;color:var(--muted)">${(name || '?').trim()[0] || '?'}</span>`; }
}

/* ---------------------------------------------------------------- flow */
let busy = false;
async function convert(file) {
  if (busy || !file) return;
  busy = true;
  set('working');
  $('w-name').textContent = file.split(/[\\/]/).pop().replace(/\.(dmg|zip|pkg|app|tar\.gz|tgz|xip)$/i, '');
  $('w-icon').innerHTML = '<span class="spinner"></span>';
  $('w-log').textContent = '';
  const fill = $('w-fill'); fill.classList.remove('determinate'); fill.style.width = '';
  const r = await window.macrun.convert(file);
  busy = false;
  render(r);
  await refreshShelf();
  window.macrun.snap('done');
}

window.macrun.onLog(({ msg, progress }) => {
  $('w-log').textContent = msg;
  const m = /^(.+?): (.+) app$/.exec(msg);
  if (m) $('w-name').textContent = m[1];
  const fill = $('w-fill');
  if (typeof progress === 'number') { fill.classList.add('determinate'); fill.style.width = progress + '%'; }
  else if (!/Downloading/.test(msg)) { fill.classList.remove('determinate'); fill.style.width = ''; }
});

function render(r) {
  const chips = $('d-chips'), actions = $('d-actions'), notes = $('d-notes');
  chips.innerHTML = ''; actions.innerHTML = ''; notes.innerHTML = '';
  if (!r.ok) {
    iconInto($('d-icon'), null, '!');
    $('d-name').textContent = "Couldn't open that";
    chips.append(chip(r.error, 'bad'));
    set('done');
    return;
  }
  iconInto($('d-icon'), r.icon, r.name);
  $('d-name').textContent = r.name;
  if (r.version) chips.append(chip(`v${r.version}`));

  if (r.cli) {
    chips.append(chip('Mac command-line tool · Darling', 'ok'));
    actions.append(btn('Show files', 'folder', () => window.macrun.folder()));
    const li = document.createElement('li'); li.textContent = `Run it as "${r.cli.name}" in any terminal (wrapper in ${r.cli.binDir}).`; notes.append(li);
    set('done');
    return;
  }
  if (r.runnable) {
    chips.append(chip(r.engineFull || r.engine, 'ok'));
    actions.append(
      btn('Open', 'play', () => window.macrun.open(), true),
      r.onDesktop
        ? btn('Show files', 'folder', () => window.macrun.folder())
        : btn('Add to Desktop', 'pin', async (b) => { await window.macrun.shortcut(r.name); b.innerHTML = `${ICONS.check}<span>Added</span>`; b.classList.add('done'); }),
    );
    if (r.onDesktop) { const li = document.createElement('li'); li.textContent = 'Added to your Desktop and Start menu'; notes.append(li); }
    for (const n of r.notes) { const li = document.createElement('li'); li.textContent = n; notes.append(li); }
    window.macrun.open(); // the point of dropping it: it runs
  } else if (r.kind === 'native') {
    const tone = { good: 'ok', low: 'warn', no: 'bad' }[r.outlook && r.outlook.level] || 'warn';
    const TK = { cocoa: 'AppKit', swiftui: 'SwiftUI', catalyst: 'Catalyst', qt: 'Qt', flutter: 'Flutter', unity: 'Unity', tauri: 'Tauri', sdl: 'SDL', wx: 'wxWidgets', cli: 'Command line' };
    chips.append(chip(r.native ? `Native · ${TK[r.native.toolkit] || r.native.toolkit}` : 'Native', tone));
    if (r.outlook) { const li = document.createElement('li'); li.textContent = r.outlook.reason; notes.append(li); }
    for (const w of r.windows.slice(0, 1)) actions.append(btn('Same-name app', 'windows', () => window.macrun.winget(w.id), true));
    if (r.needsDarling) actions.append(btn('Set up layer', 'layers', (b) => { window.macrun.setupDarling(); b.innerHTML = `${ICONS.check}<span>Started</span>`; b.classList.add('done'); }));
    if (r.windows[0]) { const li = document.createElement('li'); li.textContent = `A Windows app with the same name exists: ${r.windows[0].name}`; notes.append(li); }
  } else {
    chips.append(chip(r.reason || 'Not a program macrun can run', 'bad'));
  }
  set('done');
}

/* --------------------------------------------------------------- shelf */
async function refreshShelf() {
  const list = await window.macrun.installed();
  const shelf = $('shelf');
  shelf.innerHTML = '';
  for (const a of list.slice(0, 14)) {
    const t = document.createElement('button');
    t.className = 'tile';
    t.dataset.name = a.name;
    t.setAttribute('aria-label', `Open ${a.name}`);
    if (a.icon) { const i = new Image(); i.src = a.icon; i.alt = ''; t.append(i); }
    else t.innerHTML = `<span>${a.name[0]}</span>`;
    t.addEventListener('click', () => window.macrun.launchInstalled(a.name));
    t.addEventListener('contextmenu', (event) => { event.preventDefault(); window.macrun.appMenu(a.name); });
    shelf.append(t);
  }
}
window.macrun.onShelfChanged(refreshShelf);

/* --------------------------------------------------------- drag & drop */
let depth = 0;
addEventListener('dragenter', (e) => { e.preventDefault(); depth++; document.body.classList.add('dragging'); });
addEventListener('dragleave', () => { if (--depth <= 0) { depth = 0; document.body.classList.remove('dragging'); } });
addEventListener('dragover', (e) => e.preventDefault());
addEventListener('drop', (e) => {
  e.preventDefault(); depth = 0; document.body.classList.remove('dragging');
  const f = e.dataTransfer.files[0];
  if (f) convert(window.macrun.pathOf(f));
});
$('drop').addEventListener('click', async () => convert(await window.macrun.choose()));
$('again').addEventListener('click', () => set('idle'));

refreshShelf().then(() => window.macrun.snap('idle'));
window.macrun.argFile().then((f) => f && convert(f));
window.macrun.onOpenFile((f) => convert(f));

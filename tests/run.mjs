// macrun tests. Unit checks always; end-to-end conversions when tests/fixtures exists
// (build them with node tests/make-fixtures.mjs). Uses its own MACRUN_HOME.
import fs from 'fs';
import path from 'path';
import os from 'os';
import { createRequire } from 'module';
const HERE = path.dirname(new URL(import.meta.url).pathname.replace(/^\/(\w:)/, '$1'));
process.env.MACRUN_HOME = process.env.MACRUN_HOME || path.join(HERE, '..', '.test-home');
const require = createRequire(import.meta.url);
const macho = require('../src/engine/macho.js');
const plist = require('../src/engine/plist.js');
const icon = require('../src/engine/icon.js');
const engine = require('../src/engine/index.js');
const { darlingOutlook } = require('../src/engine/runners/native.js');

let pass = 0, fail = 0;
const check = (ok, name, extra = '') => { if (ok) { pass++; console.log(`ok    ${name}`); } else { fail++; console.log(`FAIL  ${name} ${extra}`); } };
const only = process.argv[2];

/* ------------------------------------------------------------------ units */
{
  // Synthetic universal binary: x86_64 + arm64 slices, AppKit + a weak lib + build version.
  const thin = (cpu, libs) => {
    const cmds = libs.map(([l, weak]) => { const n = Buffer.from(l + '\0'); const s = Math.ceil((24 + n.length) / 8) * 8; const b = Buffer.alloc(s); b.writeUInt32LE(weak ? 0x80000018 : 0xc, 0); b.writeUInt32LE(s, 4); b.writeUInt32LE(24, 8); n.copy(b, 24); return b; });
    const bv = Buffer.alloc(24); bv.writeUInt32LE(0x32, 0); bv.writeUInt32LE(24, 4); bv.writeUInt32LE(1, 8); bv.writeUInt32LE((11 << 16) | (3 << 8), 12);
    const body = Buffer.concat([...cmds, bv]);
    const h = Buffer.alloc(32); h.writeUInt32LE(0xfeedfacf, 0); h.writeUInt32LE(cpu, 4); h.writeUInt32LE(2, 12); h.writeUInt32LE(cmds.length + 1, 16); h.writeUInt32LE(body.length, 20);
    return Buffer.concat([h, body]);
  };
  const a = thin(0x01000007, [['/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit'], ['/usr/lib/libz.1.dylib', true]]);
  const b = thin(0x0100000c, [['/System/Library/Frameworks/AppKit.framework/Versions/C/AppKit']]);
  const fatHdr = Buffer.alloc(8 + 40); fatHdr.writeUInt32BE(0xcafebabe, 0); fatHdr.writeUInt32BE(2, 4);
  const offA = 4096, offB = 8192;
  [[0x01000007, offA, a.length], [0x0100000c, offB, b.length]].forEach(([cpu, off, len], i) => { const p = 8 + i * 20; fatHdr.writeUInt32BE(cpu, p); fatHdr.writeUInt32BE(3, p + 4); fatHdr.writeUInt32BE(off, p + 8); fatHdr.writeUInt32BE(len, p + 12); fatHdr.writeUInt32BE(12, p + 16); });
  const fat = Buffer.alloc(offB + b.length); fatHdr.copy(fat, 0); a.copy(fat, offA); b.copy(fat, offB);
  const r = macho.parse(fat);
  check(r && r.fat && r.slices.length === 2, 'universal binary: two slices');
  check(r && r.slices[0].arch === 'x86_64' && r.slices[1].arch === 'arm64', 'universal binary: archs read');
  check(r && r.slices[0].libs[0].includes('AppKit') && r.slices[0].weakLibs[0] === '/usr/lib/libz.1.dylib', 'load commands: strong and weak libraries');
  check(r && r.slices[0].minOS === '11.3' && r.slices[0].platform === 'macos', 'build version: macOS 11.3');
  const cls = Buffer.alloc(16); cls.writeUInt32BE(0xcafebabe, 0); cls.writeUInt32BE(52, 4);
  check(macho.parse(cls) === null, 'a Java .class file is not mistaken for a universal binary');
  check(macho.frameworkName('/System/Library/Frameworks/SwiftUI.framework/Versions/A/SwiftUI') === 'SwiftUI', 'framework name from load path');
  const arm = darlingOutlook({ arm64Only: true, hard: [], toolkit: 'cocoa' });
  check(arm.level === 'no', 'Apple-chip-only native apps are reported honestly');
}
{
  const x = plist.parse(Buffer.from(`<?xml version="1.0"?><plist version="1.0"><dict><key>CFBundleName</key><string>A &amp; B</string><key>N</key><integer>4</integer><key>T</key><true/><key>L</key><array><string>x</string><string>y</string></array><key>D</key><dict><key>k</key><string>v</string></dict><key>E</key><string/></dict></plist>`));
  check(x.CFBundleName === 'A & B' && x.N === 4 && x.T === true && x.L.join() === 'x,y' && x.D.k === 'v' && x.E === '', 'XML plist: strings, numbers, bools, arrays, dicts, entities');
}
{
  const png = Buffer.from('89504e470d0a1a0a0000000d49484452000000800000008008020000004c5cf69c', 'hex');
  const entry = Buffer.alloc(8); entry.write('ic07', 0, 'latin1'); entry.writeUInt32BE(8 + png.length, 4);
  const head = Buffer.alloc(8); head.write('icns', 0, 'latin1'); head.writeUInt32BE(16 + png.length, 4);
  const pngs = icon.pngsFromIcns(Buffer.concat([head, entry, png]));
  check(pngs.length === 1 && pngs[0].size === 128, 'icns: PNG entry found with its size');
  const ico = icon.buildIco(pngs);
  check(ico.readUInt16LE(2) === 1 && ico.readUInt16LE(4) === 1 && ico[6] === 128, 'ico: header and directory');
}

{
  // The shim runs inside whatever Electron the Mac app shipped, back to 1.x (Node 6):
  // it must parse as ES2016 (no catch {}, no {...obj}, no import()).
  const acorn = require('acorn');
  for (const f of ['electron-shim.js', 'native-stub.js', 'osascript.js']) {
    let ok = true, msg = '';
    try { acorn.parse(fs.readFileSync(path.join(HERE, '..', 'src', 'engine', 'shim', f), 'utf8'), { ecmaVersion: 2016, sourceType: 'script' }); } catch (e) { ok = false; msg = e.message; }
    check(ok, `shim: ${f} loads in 2016-era Electron (ES2016)`, msg);
  }
  const src = fs.readFileSync(path.join(HERE, '..', 'src', 'engine', 'shim', 'electron-shim.js'), 'utf8');
  const wmic = new Function(src.slice(src.indexOf('const WMIC_ALIAS'), src.indexOf('const WIN_FALLBACKS')) + '; return wmicToPowerShell;')();
  const BS = String.fromCharCode(92);
  const [exe, a] = wmic(['/namespace:' + BS + BS + 'root' + BS + 'WMI', 'path', 'WmiMonitorBrightness', 'get', 'CurrentBrightness', "/FORMAT:'lib/csv.xsl':'delimiter=|'"]);
  const cmd = a[a.length - 1];
  check(exe === 'powershell.exe' && cmd.includes("-Namespace 'root" + BS + "WMI'") && cmd.includes("'WmiMonitorBrightness'") && cmd.includes("'Node|'"), 'wmic stand-in: namespace, class and csv delimiter carried over', cmd.slice(0, 200));
  const out = require('child_process').execFileSync(...wmic(['os', 'get', 'locale']), { encoding: 'utf8' });
  check(/^\s*locale/im.test(out) && /[0-9a-f]{4}/i.test(out), 'wmic stand-in: "wmic os get locale" answers like wmic did', out.trim().slice(0, 80));

  // exec("osascript -e '...'") is POSIX-quoted: the shim splits it itself (cmd.exe can't)
  const shellWords = new Function(src.slice(src.indexOf('function shellWords'), src.indexOf('// A command string whose')) + '; return shellWords;')();
  const sw = shellWords(`osascript -e 'tell application "Spotify" to set player position to 42.5'`);
  check(sw && sw.length === 3 && sw[2] === 'tell application "Spotify" to set player position to 42.5', 'shim: POSIX-quoted osascript command split into words', JSON.stringify(sw));
  check(shellWords('osascript -e "x" | grep y') === null && shellWords('echo $HOME') === null, 'shim: pipes and variables are left to the shell');
}

{
  // macrun's osascript: dry-run mode prints the Windows action instead of doing it
  // (no music paused, no keys sent, no toasts on the user's screen).
  const OSA = path.join(HERE, '..', 'src', 'engine', 'shim', 'osascript.js');
  const osa = (args, input, extraEnv) => {
    const r = require('child_process').spawnSync(process.execPath, [OSA].concat(args), { encoding: 'utf8', input, env: Object.assign({}, process.env, { MACRUN_OSASCRIPT_DRYRUN: '1', MACRUN_OSASCRIPT_PROCESSES: 'Spotify,explorer' }, extraEnv || {}) });
    return { out: r.stdout, err: r.stderr, code: r.status };
  };
  let r = osa(['-e', 'tell application "Spotify" to playpause']);
  check(r.code === 0 && r.out === '' && /media playpause -> Spotify/.test(r.err), 'osascript: Spotify playpause -> Windows media controls, no output', r.err);
  r = osa(['-e', 'tell application "Spotify" to set player position to 42.5']);
  check(r.code === 0 && /media position 42.5 -> Spotify/.test(r.err) && r.out === '42.5\n', 'osascript: set player position (prints the value, like osascript)', r.out + r.err);
  r = osa(['-e', 'tell application "Spotify" to set shuffling to true']);
  const r2 = osa(['-e', 'tell application "Spotify" to set repeating to false']);
  const r3 = osa(['-e', 'tell application "Spotify" to next track']);
  check(/media shuffle true/.test(r.err) && /media repeat false/.test(r2.err) && /media next -> Spotify/.test(r3.err), 'osascript: shuffling, repeating, next track', r.err + r2.err + r3.err);
  r = osa(['-e', 'tell application "Spotify" to name of current track & " - " & artist of current track']);
  check(r.out === 'Dry Run Song - Dry Run Artist\n', 'osascript: current track properties and & concatenation', r.out + r.err);
  r = osa(['-e', 'tell application "Spotify"', '-e', 'if player state is paused then play', '-e', 'end tell']);
  check(/media play -> Spotify/.test(r.err), 'osascript: tell block with if / constant comparison', r.err);
  r = osa(['-e', 'set x to 2 + 3', '-e', 'x * 2']);
  const rs = osa(['-ss', '-e', '{1, "a", true, {b:2.5}}']);
  const rh = osa(['-e', '{1, "a", true, {b:2.5}}']);
  check(r.out === '10\n' && rs.out === '{1, "a", true, {b:2.5}}\n' && rh.out === '1, a, true, b:2.5\n', 'osascript: results print in human (-s h) and source (-s s) form', r.out + rs.out + rh.out);
  r = osa(['-e', 'foo']);
  check(r.code === 1 && /execution error: The variable foo is not defined\. \(-2753\)/.test(r.err), 'osascript: errors look like osascript\'s, exit code 1', r.err);
  r = osa(['-e', 'tell application "System Events" to keystroke "v" using command down']);
  check(/sendkeys \^v/.test(r.err), 'osascript: keystroke with Command maps to Ctrl', r.err);
  r = osa(['-e', 'display notification "Saved" with title "T" subtitle "S"']);
  check(/notification \{"title":"T","subtitle":"S","message":"Saved"\}/.test(r.err), 'osascript: display notification -> toast', r.err);
  r = osa(['-e', 'set r to display dialog "Name?" default answer "Bob"', '-e', 'text returned of r']);
  check(r.out === 'Bob\n', 'osascript: display dialog record result', r.out + r.err);
  r = osa(['-e', 'on run argv', '-e', 'return item 2 of argv', '-e', 'end run', 'a', 'b']);
  const rt = osa(['-e', 'set AppleScript\'s text item delimiters to ","', '-e', 'text items of "a,b,c"']);
  check(r.out === 'b\n' && rt.out === 'a, b, c\n', 'osascript: run handler arguments and text item delimiters', r.out + rt.out + r.err + rt.err);
  r = osa(['-ss'], 'tell application "Spotify" to previous track');
  check(r.code === 0 && /media previous/.test(r.err), 'osascript: script on stdin (node "applescript" module style)', r.err);

  const rc = osa(['-e', 'set the clipboard to "copied"', '-e', 'the clipboard'], undefined, { MACRUN_OSASCRIPT_DRY_CLIPBOARD: 'copied' });
  const ro = osa(['-e', 'open location "https://example.com/mac"', '-e', 'tell application "Spotify" to activate', '-e', 'tell application "Spotify" to quit']);
  const rp = osa(['-e', 'tell application "System Events" to set p to name of every process', '-e', '{application "Spotify" is running, application "Safari" is running, p}']);
  check(rc.out === 'copied\n' && /clipboard set "copied"/.test(rc.err) && /open https:\/\/example\.com\/mac/.test(ro.err) && /activate Spotify/.test(ro.err) && /quit Spotify/.test(ro.err) && rp.out === 'true, false, Spotify, explorer\n', 'osascript: clipboard, open location, app lifecycle and System Events processes', rc.out + rc.err + ro.err + rp.out);

  const rk = osa(['-e', 'tell application "System Events" to key code 36', '-e', 'tell application "System Events" to keystroke "a+b" using {option down, shift down}']);
  const rkb = osa(['-e', 'tell application "System Events" to key code 999']);
  const rdc = osa(['-e', 'try', '-e', 'display dialog "Confirm?"', '-e', 'on error m number n', '-e', '(n as text) & ": " & m', '-e', 'end try'], undefined, { MACRUN_OSASCRIPT_DRY_BUTTON: 'Cancel' });
  check(/sendkeys \{ENTER\}/.test(rk.err) && /sendkeys %\+\(a\{\+\}b\)/.test(rk.err) && rkb.code === 1 && /\(-1728\)/.test(rkb.err) && rdc.out === '-128: User canceled.\n', 'osascript: key code mapping, SendKeys escaping and try / Cancel (-128)', rk.err + rkb.err + rdc.out + rdc.err);

  const rsh = osa(['-e', 'set a to do shell script "echo x&echo y"', '-e', 'set b to do shell script "echo x&echo y" without altering line endings', '-e', 'set dp to POSIX path of (path to desktop)', '-e', '{ascii number (character 2 of a), ascii number (character 2 of b), quoted form of "a\'b", dp contains "Desktop", round 2.5, round 3.5}'], undefined, { MACRUN_OSASCRIPT_SHELL: 'cmd' });
  check(rsh.code === 0 && rsh.out === "13, 10, 'a'\\''b', true, 2, 4\n", 'osascript: do shell script line endings, POSIX path / quoted form and banker\'s round', rsh.out + rsh.err);

  const rjxa = osa(['-l', 'JavaScript', '-e', '1+1']);
  const rso = osa(['-so', '-e', 'nope']);
  const scpt = path.join(os.tmpdir(), `macrun-test-${Date.now()}.scpt`);
  fs.writeFileSync(scpt, Buffer.from('FasdUAS \x00\x01', 'latin1'));
  const rscpt = osa([scpt]);
  fs.rmSync(scpt, { force: true });
  const shimSrc = fs.readFileSync(path.join(HERE, '..', 'src', 'engine', 'shim', 'electron-shim.js'), 'utf8');
  const shimDir = path.join(HERE, '..', 'src', 'engine', 'shim');
  const directRoute = new Function('path', '__dirname', 'cfg', 'which', shimSrc.slice(shimSrc.indexOf('const MAC_DIR'), shimSrc.indexOf('const whereCache')) + '\n' + shimSrc.slice(shimSrc.indexOf('const MAC_COMMANDS'), shimSrc.indexOf('const guard')) + '\n' + shimSrc.slice(shimSrc.indexOf('function shellWords'), shimSrc.indexOf('const origExec')) + '; return directRoute;')(path, shimDir, { name: 'Baritone', redirects: [] }, () => null);
  const dr = directRoute(`osascript -e 'tell application "Spotify" to playpause'`);
  check(rjxa.code === 1 && /JavaScript for Automation/.test(rjxa.err) && rso.code === 1 && /execution error/.test(rso.out) && rso.err === '' && rscpt.code === 1 && /compiled scripts/.test(rscpt.err) && dr && dr[0] === process.execPath && dr[1][0] === OSA && dr[2].ELECTRON_RUN_AS_NODE === '1' && dr[2].MACRUN_APP_NAME === 'Baritone', 'osascript: -l JavaScript, compiled .scpt rejection and shim redirect env', JSON.stringify({ jxa: rjxa.err, so: rso.out, scpt: rscpt.err, dr }));
}

{
  // Darling additions: exercise wsl/apply-darling-additions.sh against a disposable
  // synthetic Darling tree in WSL /tmp (never touches /root/darling) plus recently-landed C stubs.
  const testSh = path.join(HERE, 'darling-additions-test.sh');
  const testShWsl = '/mnt/' + testSh[0].toLowerCase() + testSh.slice(2).replace(/\\/g, '/');
  const probe = require('child_process').spawnSync('wsl.exe', ['-e', 'bash', '-c', 'command -v python3 >/dev/null && command -v gcc >/dev/null && echo ok'], { encoding: 'utf8', windowsHide: true });
  if (probe.status !== 0 || !/^ok/.test(probe.stdout || '')) {
    console.log('skip  darling-additions (WSL python3/gcc not available)');
  } else {
    const wr = require('child_process').spawnSync('wsl.exe', ['-e', 'bash', testShWsl], { encoding: 'utf8', windowsHide: true, timeout: 30000 });
    const wout = (wr.stdout || '') + (wr.stderr || '');
    check(/STEP1_OK/.test(wout), 'darling-additions: apply-darling-additions.sh --no-build patches all 17 components', wout);
    check(/STEP2_OK/.test(wout), 'darling-additions: re-running is idempotent and preserves .macrun-orig backups', wout);
    check(/STEP3_OK/.test(wout), 'darling-additions: build/install loop writes outputs and keeps .bak-macrun once', wout);
    check(wr.status === 0 && /STEP4_OK/.test(wout), 'darling-additions: C stubs (xar_get_safe_path, AX trust, hot-key stack, CATransform3D, drbg, os_log)', wout);
  }
}

/* ------------------------------------------------------------- end to end */
const FIX = path.join(HERE, 'fixtures');
async function e2e(name, file, verify, { timeout = 120000, env = {}, noRun = false } = {}) {
  if (only && only !== name) return;
  const zip = path.join(FIX, file);
  if (!fs.existsSync(zip)) { console.log(`skip  ${name} (no fixture)`); return; }
  const out = path.join(os.tmpdir(), `macrun-test-${name}-${Date.now()}.json`);
  const logs = [];
  try {
    const { report, result } = await engine.convert(zip, { onLog: (m) => logs.push(m) });
    if (verify.convert) { verify.convert(report, result); }
    if (!result.exe || noRun) return;
    process.env.MACRUN_TEST_OUT = out;
    process.env.MACRUN_TEST_OUT_WSL = '/mnt/' + out[0].toLowerCase() + out.slice(2).replace(/\\/g, '/');
    process.env.WSLENV = 'MACRUN_TEST_OUT_WSL';
    Object.assign(process.env, env);
    engine.launch(result);
    const t0 = Date.now();
    while (!fs.existsSync(out) && Date.now() - t0 < timeout) await new Promise((r) => setTimeout(r, 500));
    if (!fs.existsSync(out)) { check(false, `${name}: the converted app ran`, `(no output after ${timeout / 1000}s)\n${logs.join('\n')}`); return; }
    await new Promise((r) => setTimeout(r, 300));
    const got = JSON.parse(fs.readFileSync(out, 'utf8'));
    check(true, `${name}: the converted app ran`);
    verify.ran(got, result);
  } catch (e) {
    check(false, `${name}: conversion`, `${e.stack}\n${logs.join('\n')}`);
  } finally {
    fs.rmSync(out, { force: true });
    // A converted app that didn't quit (e.g. after a failure) would lock its folder for the next run.
    try { require('child_process').execFileSync('powershell.exe', ['-NoProfile', '-Command', `Get-Process | Where-Object { $_.Path -like '${process.env.MACRUN_HOME.replace(/'/g, "''")}\\*' } | Stop-Process -Force`], { stdio: 'ignore', windowsHide: true }); } catch {}
  }
}

await e2e('electron', 'hello-electron.zip', {
  convert: (rep, res) => {
    check(rep.engine === 'electron' && rep.detail.version === '38.8.6', 'electron: engine and exact version detected');
    check(path.basename(res.exe) === 'Hello Mac.exe', 'electron: Windows exe named after the app');
    check(res.notes.some((n) => /better-sqlite3/.test(n) && /Rebuilt/.test(n)), 'electron: Mac native module rebuilt for Windows', JSON.stringify(res.notes));
  },
  ran: (g) => {
    check(g.platform === 'win32', 'electron: runs as a Windows process');
    check(g.version === '2.3.4' && g.name === 'Hello Mac', 'electron: app keeps its own name and version', JSON.stringify(g));
    check(/app-real$/.test(g.appPath), 'electron: getAppPath points at the real app (through the shim)', g.appPath);
    check(g.macApis === 'ok', 'electron: macOS-only APIs do not crash', g.macApis);
    check(g.title === 'hello from mac', 'electron: window loads the app UI', g.title);
    check(g.sqlite === 42, 'electron: native module works', String(g.sqlite));
    check(/price: \$42/.test(g.touchBar || '') && /Tap me/.test(g.touchBar || ''), 'touch bar: shown on Windows and kept in sync with the app', String(g.touchBar));
    check(g.touchBarClick === true, 'touch bar: a click on the bar reaches the app', String(g.touchBarClick));
  },
});
await e2e('java', 'hello-java.zip', {
  convert: (rep, res) => check(rep.engine === 'java' && !res.args.some((a) => /Xdock|apple\./.test(a)), 'java: detected; Mac-only JVM flags dropped'),
  ran: (g) => check(/Windows/.test(g.os) && g.opt === 'yes', 'java: runs on Windows with its JVM options', JSON.stringify(g)),
});
await e2e('python', 'hello-python.zip', {
  convert: (rep) => check(rep.engine === 'python', 'python: py2app bundle detected'),
  ran: (g) => check(g.py === '3.11' && g.res && g.helper === 7, 'python: runs on the matching Python with its bundled packages', JSON.stringify(g)),
});
await e2e('script', 'hello-script.zip', {
  convert: (rep) => check(rep.engine === 'script', 'script: shell-script app detected'),
  ran: (g) => check(g.shell === 'Linux', 'script: runs through WSL', JSON.stringify(g)),
}, { timeout: 60000 });
await e2e('love', 'hello-love.zip', {
  convert: (rep, res) => check(rep.engine === 'love' && /Hello Love\.exe$/.test(res.exe), 'love: LÖVE game detected and fused into an exe'),
  ran: (g) => check(g.os === 'Windows' && g.love === '11.5', 'love: game runs on Windows LÖVE', JSON.stringify(g)),
});
await e2e('nwjs', 'hello-nwjs.zip', {
  convert: (rep) => check(rep.engine === 'nwjs', 'nwjs: NW.js app detected'),
  ran: (g) => check(g.platform === 'win32' && !!g.nw, 'nwjs: runs on Windows NW.js', JSON.stringify(g)),
});
// Native route through Darling, with a real Mac binary (the official macOS jq).
// Skipped when Darling isn't installed in WSL.
if (!only || only === 'darling') {
  const { darlingStatus } = require('../src/engine/runners/native.js');
  const st = await darlingStatus();
  if (!st.darling) console.log('skip  darling (not installed in WSL)');
  else {
    const dir = path.join(HERE, '.fixture-cache', 'jq-macos');
    const bin = path.join(dir, 'jq');
    fs.mkdirSync(dir, { recursive: true });
    if (!fs.existsSync(bin)) fs.writeFileSync(bin, Buffer.from(await (await fetch('https://github.com/jqlang/jq/releases/download/jq-1.7.1/jq-macos-amd64')).arrayBuffer()));
    try {
      const { report, result } = await engine.convert(bin, { onLog: () => {} });
      check(report.engine === 'native' && result.kind === 'cli' && fs.existsSync(result.wrapper), 'darling: a Mac command-line tool gets a Windows command');
      const run = (args, input) => require('child_process').execFileSync('cmd.exe', ['/c', result.wrapper, ...args], { input, encoding: 'utf8', timeout: 180000 }).replace(/^libEGL.*$/gm, '').trim();
      check(run(['--version']) === 'jq-1.7.1', 'darling: the macOS jq runs and reports its version');
      check(run(['-c', '.a | map(. * 10)'], '{"a":[1,2,3]}') === '[10,20,30]', 'darling: stdin and stdout pass through');
    } catch (e) { check(false, 'darling: native route', e.message); }
  }
}
await e2e('native', 'hello-native.zip', {
  convert: (rep, res) => {
    check(rep.engine === 'native' && rep.native.toolkit === 'swiftui', 'native: SwiftUI app identified');
    check(res.outlook.level === 'no' && /window app/.test(res.outlook.reason), 'native: honest outlook', JSON.stringify(res.outlook));
    check(res.windows.some((w) => w.id === 'Microsoft.VisualStudioCode'), 'native: official Windows version found', JSON.stringify(res.windows));
  },
  ran: () => {},
}, { noRun: true }); // a fake binary: analysis only, nothing to run

console.log(`\n${pass} passed, ${fail} failed`);
process.exitCode = fail ? 1 : 0;

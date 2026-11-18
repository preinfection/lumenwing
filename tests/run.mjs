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

{
  // UI latency suite: event-driven inotify input bridge (arm64_window_input_fast.py)
  // and eager background framework warm-loader (framework_warm_load.py).
  const repoWsl = '/mnt/' + path.resolve(HERE, '..')[0].toLowerCase() + path.resolve(HERE, '..').slice(2).replace(/\\/g, '/');
  const pyProbe = require('child_process').spawnSync('wsl.exe', ['-u', 'root', '-e', 'python3', '-c', 'print("ok")'], { encoding: 'utf8', windowsHide: true });
  if (pyProbe.status !== 0 || !/^ok/.test(pyProbe.stdout || '')) {
    console.log('skip  ui-latency (WSL root python3 not available)');
  } else {
    const pyTest = [
      'import importlib.util, json, os, pathlib, shutil, struct, subprocess, sys, tempfile, time',
      'from types import SimpleNamespace',
      `REPO = pathlib.Path(${JSON.stringify(repoWsl)})`,
      'sys.path.insert(0, str(REPO / "wsl"))',
      'import arm64_window_input as wi',
      'import arm64_window_input_fast as wif',
      'import framework_warm_load as fwl',
      'import dyld_cache',
      '',
      'class FakeServer:',
      '    def __init__(self):',
      '        self.windows = {7: dict(endpoint=5)}',
      '        self.connections = {3: dict(endpoints=[5])}',
      '        self.posted = []',
      '    def post_mouse_event(self, owner, event, x, y, window, **extra):',
      '        self.posted.append((owner, event, x, y, window, extra)); return len(self.posted)',
      '    def post_key_event(self, owner, event, code, chars, window, flags=0):',
      '        self.posted.append((owner, event, code, chars, window, flags))',
      '    def post_scroll_event(self, owner, window, x, y, delta):',
      '        self.posted.append(("wheel", owner, window, x, y, delta))',
      '',
      'def make_kernel():',
      '    ev = []',
      '    return SimpleNamespace(launchd=SimpleNamespace(windowserver=FakeServer()), record=ev.append, events=ev)',
      '',
      '# 1. Event-driven click delivery without stat/exists/listdir polling + latency_ms logging',
      'tmp = pathlib.Path(tempfile.mkdtemp(prefix="macrun-ui-lat-"))',
      'try:',
      '    inp = tmp / "input"; commits = tmp / "ca-commits"',
      '    inp.mkdir(); commits.mkdir()',
      '    os.environ["MACRUN_INPUT_DIR"] = str(inp)',
      '    os.environ.pop("MACRUN_DISABLE_INOTIFY", None)',
      '    assert wif.is_inotify_available(), "inotify must be available on Linux"',
      '    k = make_kernel()',
      '    assert wi.poll_input(k) == 0',
      '    orig_listdir, orig_exists = os.listdir, os.path.exists',
      '    listdir_calls = []',
      '    os.listdir = lambda p: (listdir_calls.append(p), orig_listdir(p))[1]',
      '    try:',
      '        for _ in range(200):',
      '            assert wi.poll_input(k) == 0',
      '        assert len(listdir_calls) == 0, f"unexpected listdir calls: {listdir_calls}"',
      '        t_click = time.time()',
      '        (inp / "0001.tmp").write_text(json.dumps(dict(event="left-down", x=12, y=34, window=7, at=t_click)))',
      '        os.replace(inp / "0001.tmp", inp / "0001.json")',
      '        k.input_next_poll = 0',
      '        assert wi.poll_input(k) == 1',
      '        assert len(listdir_calls) == 0, "delivery used listdir instead of inotify"',
      '    finally:',
      '        os.listdir, os.path.exists = orig_listdir, orig_exists',
      '    log_entry = json.loads((inp / wi.LOG_NAME).read_text().splitlines()[-1])',
      '    assert log_entry["action"] == "delivered" and "latency_ms" in log_entry and log_entry["queued_at"] == t_click',
      '    print("UILAT_1_OK")',
      '',
      '    # 2. guest-watch.txt and *-commit.json tracking via inotify',
      '    watcher = wif.get_watcher(str(inp))',
      '    (tmp / "guest-watch.txt").write_text("12:00:00 os_log ready\\n")',
      '    (commits / "0-commit.json").write_text("{}")',
      '    (commits / "5-commit.json").write_text("{}")',
      '    (commits / "capture-format.json").write_text("{\\"version\\":1}")',
      '    watcher.drain()',
      '    snap = watcher.snapshot()',
      '    assert snap["guest_watch_exists"] and snap["guest_watch_seq"] >= 1, snap',
      '    assert snap["latest_commit_index"] == 5 and snap["commit_count"] == 2 and snap["capture_format_seq"] >= 1, snap',
      '    print("UILAT_2_OK")',
      '',
      '    # 3. One-line fallback when inotify is unavailable + public API preservation',
      '    for attr in ("MOUSE_TYPES", "KEY_TYPES", "MAC_KEYCODES", "STALE_SECONDS", "LOG_NAME", "log_input", "poll_input_trace", "install_input_trace", "dump_threads", "poll_input"):',
      '        assert hasattr(wi, attr), f"missing public API {attr}"',
      '    os.environ["MACRUN_DISABLE_INOTIFY"] = "1"',
      '    assert not wif.is_inotify_available()',
      '    (inp / "0002.json").write_text(json.dumps(dict(event="key-down", vk=65, chars="a", flags=0, window=7, at=time.time())))',
      '    k2 = make_kernel()',
      '    assert wi.poll_input(k2) == 1 and k2.launchd.windowserver.posted[0][:4] == (3, 10, 0, "a")',
      '    os.environ.pop("MACRUN_DISABLE_INOTIFY", None)',
      '    os.environ.pop("MACRUN_INPUT_DIR", None)',
      '    wif.close_all_watchers()',
      '    print("UILAT_3_OK")',
      '',
      '    # 4. apply-darling-additions.sh manifest emission',
      '    add_tmp = tmp / "darling-add"; inst_tmp = tmp / "darling-inst"; inst_tmp.mkdir()',
      '    env_m = dict(os.environ, MACRUN_DARLING_ADD=str(add_tmp), MACRUN_DARLING_INST=str(inst_tmp), MACRUN_DARLING_WIN=str(REPO / "wsl/darling-additions"))',
      '    subprocess.run(["bash", str(REPO / "wsl/apply-darling-additions.sh"), "--manifest-only"], env=env_m, check=True)',
      '    manifest = json.loads((add_tmp / "manifest.json").read_text())',
      '    comps = {s["component"]: s for s in manifest["stubs"]}',
      '    assert len(comps) == 17 and "_xar_get_safe_path" in comps["xar"]["symbols"] and "_OBJC_CLASS_$_SMAppService" in comps["ServiceManagement"]["symbols"], manifest',
      '    print("UILAT_4_OK")',
      '',
      '    # 5. framework_warm_load background worker + warm ExportTrie O(1) hits',
      '    fw_dir = tmp / "Frameworks/SampleKit.framework/Versions/A"; fw_dir.mkdir(parents=True)',
      '    trie = b"\\x00\\x01_warm_toolbar_symbol\\x00\\x18\\x03\\x00\\x80\\x04\\x00"',
      '    macho_buf = bytearray(4096)',
      '    struct.pack_into("<8I", macho_buf, 0, 0xfeedfacf, 0x0100000c, 0, 6, 2, 88, 0, 0)',
      '    struct.pack_into("<II16sQQQQIIII", macho_buf, 32, 0x19, 72, b"__TEXT", 0, 4096, 0, 4096, 5, 5, 0, 0)',
      '    struct.pack_into("<IIII", macho_buf, 104, 0x80000033, 16, 512, len(trie))',
      '    macho_buf[512:512 + len(trie)] = trie',
      '    fw_bin = fw_dir / "SampleKit"; fw_bin.write_bytes(macho_buf)',
      '    fwl.reset_for_testing()',
      '    os.environ["MACRUN_WARM_FRAMEWORKS"] = "1"',
      '    os.environ["MACRUN_WARM_NO_CACHE"] = "1"',
      '    os.environ["MACRUN_DARLING_MANIFEST"] = str(add_tmp / "manifest.json")',
      '    os.environ["MACRUN_XCODE_FRAMEWORKS"] = str(tmp / "Frameworks")',
      '    st = fwl.wait_until_warm(10.0)',
      '    assert st["completed"] and st["xcode_frameworks_warmed"] == 1 and st["darling_components"] == 17, st',
      '    assert fwl.lookup_warm_path_symbol(fw_bin, "_warm_toolbar_symbol") == (0, 0x200, None)',
      '    padded_trie = trie + bytes(64)',
      '    et = dyld_cache.ExportTrie(padded_trie, 0x100000)',
      '    assert et.get("_warm_toolbar_symbol")["address"] == 0x100200',
      '    assert et.get("_absent_symbol") is None',
      '    st2 = fwl.stats()',
      '    assert st2["warm_trie_hits"] >= 1 and st2["warm_trie_negative_hits"] >= 1, st2',
      '    bad_et = dyld_cache.ExportTrie(b"\\x00\\x01x\\x00\\x00", 0)',
      '    try:',
      '        bad_et.get("x"); raise AssertionError("expected cyclic ValueError")',
      '    except ValueError:',
      '        pass',
      '    print("UILAT_5_OK")',
      '',
      '    # 6. arm64-experiment.py MACRUN_WARM_FRAMEWORKS=1 default-on and =0 disable toggle',
      '    exp_path = str(REPO / "wsl/arm64-experiment.py")',
      '    for env_val, expected in ((None, True), ("0", False)):',
      '        sub_env = dict(os.environ, MACRUN_XCODE_FRAMEWORKS=str(tmp / "Frameworks"), MACRUN_DARLING_MANIFEST=str(add_tmp / "manifest.json"))',
      '        if env_val is None: sub_env.pop("MACRUN_WARM_FRAMEWORKS", None)',
      '        else: sub_env["MACRUN_WARM_FRAMEWORKS"] = env_val',
      '        out = subprocess.check_output(["python3", "-c", "import importlib.util, sys; s=importlib.util.spec_from_file_location(\'exp\', sys.argv[1]); m=importlib.util.module_from_spec(s); s.loader.exec_module(m); print(m.WARM_FRAMEWORKS)", exp_path], env=sub_env, text=True).strip()',
      '        assert (out == "True") == expected, (env_val, out)',
      '    print("UILAT_6_OK")',
      'finally:',
      '    shutil.rmtree(tmp, ignore_errors=True)',
    ].join('\n');
    const ur = require('child_process').spawnSync('wsl.exe', ['-u', 'root', '-e', 'python3', '-'], { input: pyTest, encoding: 'utf8', windowsHide: true, timeout: 45000 });
    const uout = (ur.stdout || '') + (ur.stderr || '');
    check(/UILAT_1_OK/.test(uout), 'input-fast: inotify delivers clicks with latency_ms and zero listdir polling', uout);
    check(/UILAT_2_OK/.test(uout), 'input-fast: inotify tracks guest-watch.txt and *-commit.json manifests', uout);
    check(/UILAT_3_OK/.test(uout), 'input-fast: preserves public API and falls back cleanly when inotify is disabled', uout);
    check(/UILAT_4_OK/.test(uout), 'warm-load: apply-darling-additions.sh emits stub manifest with symbols and targets', uout);
    check(/UILAT_5_OK/.test(uout), 'warm-load: worker pre-expands Mach-O export tries for O(1) warm dlsym lookups', uout);
    check(ur.status === 0 && /UILAT_6_OK/.test(uout), 'warm-load: arm64-experiment.py defaults MACRUN_WARM_FRAMEWORKS=1 and honors =0', uout);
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
    const gapStubs = ['CoreFoundation', 'libobjc', 'libswiftDarwin', 'OSLog', 'SoftLinking', 'libMobileGestalt'];
    for (const stub of gapStubs) {
      const libName = stub === 'CoreFoundation' ? 'libcf_additions.so' : (stub === 'libobjc' ? 'libobjc_additions.so' : `${stub}_additions.so`);
      const libPath = path.join(HERE, '..', 'wsl', 'gap-stubs', stub, libName);
      if (fs.existsSync(libPath)) {
        try {
          const { execSync } = require('child_process');
          execSync(`wsl -d Ubuntu-24.04 -u root bash -c "nm -D /mnt/c/Users/ekfb2/projects/macrun/wsl/gap-stubs/${stub}/${libName} | grep -q ' T ' || exit 1"`);
          check(true, `gap-stubs: ${stub} loads and exports symbols`);
        } catch (e) {
          check(false, `gap-stubs: ${stub} failed check`, e.message);
        }
      } else {
        check(false, `gap-stubs: ${stub} missing`, libPath);
      }
    }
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

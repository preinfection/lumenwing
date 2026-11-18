'use strict';
// Looks inside a .app bundle and decides HOW it can run on Windows.
// Every Mac app is one of: an engine whose code is cross-platform (Electron,
// NW.js, Java, Python, LÖVE, Godot, scripts), which we re-host on the
// Windows build of the same engine, or a native Cocoa binary, which needs
// the Darling translation layer (or the vendor's own Windows version).
const fs = require('fs');
const path = require('path');
const macho = require('./macho');
const plist = require('./plist');

/** 7-Zip writes symlinks it cannot create as tiny text files holding the target. Follow those. */
function resolveLinks(p, hops = 0) {
  try {
    const st = fs.lstatSync(p);
    if (st.isSymbolicLink()) return resolveLinks(path.resolve(path.dirname(p), fs.readlinkSync(p)), hops + 1);
    if (st.isFile() && st.size > 0 && st.size < 512 && hops < 8) {
      const t = fs.readFileSync(p, 'utf8');
      if (!/[\0\n]/.test(t) && !t.startsWith('#!')) {
        const target = path.resolve(path.dirname(p), t.trim());
        if (target !== p && fs.existsSync(target)) return resolveLinks(target, hops + 1);
      }
    }
  } catch {}
  return p;
}

/** Join path pieces, following text-symlinks at every step. */
function walk(base, ...parts) {
  let p = base;
  for (const part of parts) {
    p = resolveLinks(path.join(p, part));
    if (!fs.existsSync(p)) return null;
  }
  return p;
}

function ls(dir) {
  try { return fs.readdirSync(dir); } catch { return []; }
}

function readHead(file, n = 256) {
  try {
    const fd = fs.openSync(file, 'r');
    const b = Buffer.alloc(n);
    const got = fs.readSync(fd, b, 0, n, 0);
    fs.closeSync(fd);
    return b.subarray(0, got);
  } catch { return Buffer.alloc(0); }
}

/** Search a (possibly large) binary for an ASCII pattern; returns first capture. */
function grepBinary(file, re, maxBytes = 200 * 1024 * 1024) {
  try {
    const size = fs.statSync(file).size;
    if (size > maxBytes) return null;
    const m = re.exec(fs.readFileSync(file).toString('latin1'));
    return m ? m[1] : null;
  } catch { return null; }
}

const GUI_FRAMEWORKS = ['AppKit', 'Cocoa', 'SwiftUI', 'UIKit', 'Metal', 'MetalKit', 'QuartzCore', 'WebKit', 'SpriteKit', 'SceneKit', 'RealityKit', 'AVKit', 'MapKit'];
const HARD_FRAMEWORKS = ['SwiftUI', 'UIKit', 'Metal', 'MetalKit', 'RealityKit', 'SceneKit', 'SpriteKit', 'MapKit', 'StoreKit', 'CloudKit'];

function detectEngine(app, info, exe) {
  const C = path.join(app, 'Contents');
  const res = walk(C, 'Resources') || path.join(C, 'Resources');
  const fw = walk(C, 'Frameworks');
  const fwNames = ls(fw);
  const resNames = ls(res);

  // Electron
  const electronFw = fwNames.find((n) => /^Electron Framework\.framework$/i.test(n));
  const asar = resNames.includes('app.asar') ? path.join(res, 'app.asar') : null;
  const appDir = resNames.includes('app') && fs.existsSync(path.join(res, 'app', 'package.json')) ? path.join(res, 'app') : null;
  if (electronFw || asar || appDir) {
    let version = null;
    const fwInfo = walk(fw || C, electronFw || 'x', 'Resources', 'Info.plist') || (electronFw && walk(fw, electronFw, 'Versions', 'A', 'Resources', 'Info.plist'));
    if (fwInfo) { const p = plist.read(fwInfo); version = p && (p.CFBundleVersion || p.CFBundleShortVersionString); }
    if (!version && electronFw) {
      const bin = walk(fw, electronFw, 'Versions', 'A', 'Electron Framework') || walk(fw, electronFw, 'Electron Framework');
      if (bin) version = grepBinary(bin, /Electron\/(\d+\.\d+\.\d+)/);
    }
    return { engine: 'electron', version, asar, appDir, resources: res };
  }

  // NW.js
  const nwFw = fwNames.find((n) => /^nwjs Framework\.framework$/i.test(n));
  if (nwFw || resNames.includes('app.nw')) {
    let version = null;
    const fwInfo = nwFw && (walk(fw, nwFw, 'Resources', 'Info.plist') || walk(fw, nwFw, 'Versions', 'A', 'Resources', 'Info.plist'));
    if (fwInfo) { const p = plist.read(fwInfo); version = p && (p.CFBundleShortVersionString || p.CFBundleVersion); }
    // nwjs Framework version is the Chromium version; real NW version lives in the binary.
    const nwBin = nwFw && (walk(fw, nwFw, 'Versions', 'A', 'nwjs Framework') || walk(fw, nwFw, 'nwjs Framework'));
    const nwVer = nwBin && grepBinary(nwBin, /nwjs\/(\d+\.\d+\.\d+)/);
    const pkg = resNames.includes('app.nw') ? path.join(res, 'app.nw') : null;
    return { engine: 'nwjs', version: nwVer || null, chromium: version, appPath: pkg, resources: res };
  }

  // LÖVE
  const love = resNames.find((n) => /\.love$/i.test(n));
  if (love) return { engine: 'love', version: info.CFBundleShortVersionString && /^\d+\.\d+/.test(info.CFBundleShortVersionString) && info.CFBundleIdentifier === 'org.love2d.love' ? info.CFBundleShortVersionString : null, game: path.join(res, love), resources: res };

  // Godot
  const pck = resNames.find((n) => /\.pck$/i.test(n));
  if (pck && exe) {
    const v = grepBinary(exe, /Godot Engine v(\d+\.\d+(?:\.\d+)?)\.(?:stable|rc\d*|beta\d*)/) ;
    const flavour = grepBinary(exe, /Godot Engine v\d+\.\d+(?:\.\d+)?\.(stable|rc\d*|beta\d*)/);
    const mono = fwNames.some((n) => /GodotSharp|mono/i.test(n)) || resNames.some((n) => /data_.*_macos|GodotSharp/i.test(n));
    return { engine: 'godot', version: v, flavour: flavour || 'stable', mono, pack: path.join(res, pck), resources: res };
  }

  // Java (classic Info.plist "Java" dict, jpackage, or a bare jar)
  const javaDirs = [walk(C, 'Java'), walk(C, 'app'), walk(C, 'Resources', 'Java')].filter(Boolean);
  const jars = javaDirs.flatMap((d) => ls(d).filter((n) => /\.jar$/i.test(n)).map((n) => path.join(d, n)));
  if (jars.length || info.Java || info.JavaX || info.JVMMainClassName) {
    let mainClass = info.JVMMainClassName || (info.Java && info.Java.MainClass) || (info.JavaX && info.JavaX.MainClass) || null;
    let jvmOptions = info.JVMOptions || (info.Java && info.Java.VMOptions) || [];
    if (typeof jvmOptions === 'string') jvmOptions = jvmOptions.split(/\s+/).filter(Boolean);
    let args = info.JVMArguments || [];
    // jpackage writes Contents/app/<Name>.cfg
    const cfgDir = walk(C, 'app');
    const cfg = cfgDir && ls(cfgDir).find((n) => /\.cfg$/i.test(n));
    let classpath = jars;
    if (cfg) {
      const text = fs.readFileSync(path.join(cfgDir, cfg), 'utf8');
      const mc = /app\.mainclass=(.+)/.exec(text); if (mc) mainClass = mc[1].trim();
      const cps = [...text.matchAll(/app\.classpath=(.+)/g)].map((m) => m[1].trim().replace(/\$APPDIR/g, cfgDir));
      if (cps.length) classpath = cps.flatMap((c) => c.split(/[:;]/)).filter(Boolean);
      const jo = [...text.matchAll(/java-options=(.+)/g)].map((m) => m[1].trim().replace(/\$APPDIR/g, cfgDir));
      jvmOptions = jvmOptions.concat(jo);
      const mj = /app\.mainjar=(.+)/.exec(text); if (mj && !mainClass) classpath = [path.join(cfgDir, mj[1].trim())];
    }
    return { engine: 'java', jars: classpath, mainClass, jvmOptions, args, workDir: javaDirs[0] || res, resources: res };
  }

  // Python (py2app)
  if (resNames.includes('__boot__.py')) {
    const libDir = walk(res, 'lib');
    const pyDir = libDir && ls(libDir).find((n) => /^python\d\.\d+$/.test(n));
    const pyZip = libDir && ls(libDir).find((n) => /^python\d+\.zip$/.test(n));
    const boot = fs.readFileSync(path.join(res, '__boot__.py'), 'utf8');
    const m = /_run\(\)|DEFAULT_SCRIPTS\s*=\s*\[([^\]]*)\]/.exec(boot);
    let script = null;
    const scr = /\[['"]([^'"]+\.py)['"]\]/.exec(boot);
    if (scr) script = scr[1];
    if (!script) script = resNames.find((n) => /\.py$/i.test(n) && !/^__/.test(n)) || null;
    return { engine: 'python', pythonVersion: pyDir ? pyDir.replace('python', '') : null, libDir, pyDir: pyDir && path.join(libDir, pyDir), pyZip: pyZip && path.join(libDir, pyZip), script: script && path.join(res, path.basename(script)), resources: res, _m: !!m };
  }

  // Script-based app (Platypus, AppleScript-free shell wrappers)
  if (exe) {
    const head = readHead(exe, 200).toString('latin1');
    if (head.startsWith('#!')) {
      const line = head.split('\n')[0];
      const interp = /python/.test(line) ? 'python' : /node/.test(line) ? 'node' : /ruby/.test(line) ? 'ruby' : /perl/.test(line) ? 'perl' : /osascript/.test(line) ? 'applescript' : 'shell';
      // Platypus keeps the real script in Resources/script
      const realScript = resNames.includes('script') ? path.join(res, 'script') : exe;
      return { engine: 'script', interpreter: interp, shebang: line, script: realScript, resources: res };
    }
  }
  return null;
}

function nativeProfile(exe, app) {
  const parsed = exe && macho.parse(exe);
  if (!parsed) return null;
  const archs = parsed.slices.map((s) => s.arch);
  const best = parsed.slices.find((s) => s.arch === 'x86_64') || parsed.slices.find((s) => s.arch === 'arm64') || parsed.slices[0];
  const libs = [...new Set([...(best.libs || []), ...(best.weakLibs || [])])];
  const frameworks = [...new Set(libs.filter((l) => /\/System\/Library\/(Private)?Frameworks\//.test(l)).map(macho.frameworkName))].sort();
  const bundled = libs.filter((l) => /^@(rpath|executable_path|loader_path)/.test(l)).map(macho.frameworkName);
  const swift = libs.some((l) => /libswift/.test(l)) || bundled.some((b) => /^libswift/.test(b));
  const fwDir = path.join(app, 'Contents', 'Frameworks');
  const fwNames = ls(fwDir);
  let toolkit = 'cocoa';
  if (fwNames.some((n) => /^Qt\w+\.framework$/.test(n)) || bundled.some((b) => /^Qt/.test(b))) toolkit = 'qt';
  else if (fwNames.includes('FlutterMacOS.framework')) toolkit = 'flutter';
  else if (fs.existsSync(path.join(app, 'Contents', 'Frameworks', 'UnityPlayer.dylib')) || fwNames.some((n) => /^Unity/.test(n))) toolkit = 'unity';
  else if (frameworks.includes('UIKit') || best.platform === 'maccatalyst') toolkit = 'catalyst';
  else if (frameworks.includes('SwiftUI')) toolkit = 'swiftui';
  else if (!frameworks.some((f) => GUI_FRAMEWORKS.includes(f))) toolkit = 'cli';
  else if (grepBinary(exe, /(tauri)[_:]/i, 80 * 1024 * 1024)) toolkit = 'tauri';
  else if (fwNames.some((n) => /^SDL2?\.framework$/.test(n)) || bundled.some((b) => /SDL/.test(b))) toolkit = 'sdl';
  else if (fwNames.some((n) => /wxWidgets|libwx/.test(n)) || bundled.some((b) => /libwx/.test(b))) toolkit = 'wx';
  const hard = frameworks.filter((f) => HARD_FRAMEWORKS.includes(f));
  return {
    archs, x86: archs.includes('x86_64'), arm64Only: !archs.includes('x86_64') && !archs.includes('i386'),
    platform: best.platform, minOS: best.minOS, encrypted: parsed.slices.some((s) => s.encrypted),
    frameworks, swift, toolkit, hard, libsCount: libs.length,
  };
}

/** Bundle -> full report. */
function analyze(app) {
  const C = path.join(app, 'Contents');
  const infoFile = walk(C, 'Info.plist');
  const info = (infoFile && plist.read(infoFile)) || {};
  const execName = info.CFBundleExecutable || path.basename(app, '.app');
  const exe = walk(C, 'MacOS', execName) || (ls(walk(C, 'MacOS') || '').map((n) => path.join(C, 'MacOS', n)).find((p) => fs.statSync(p).isFile()) || null);
  const name = info.CFBundleDisplayName || info.CFBundleName || path.basename(app, '.app');
  let iconFile = info.CFBundleIconFile ? String(info.CFBundleIconFile) : null;
  if (iconFile && !/\.icns$/i.test(iconFile)) iconFile += '.icns';
  const res = walk(C, 'Resources');
  let icon = iconFile && res && walk(res, iconFile);
  if (!icon && res) { const any = ls(res).find((n) => /\.icns$/i.test(n) && !/electron|document|doc\b/i.test(n)); if (any) icon = path.join(res, any); }
  if (!icon && res && info.CFBundleIconName) icon = walk(res, info.CFBundleIconName + '.icns');

  const engine = detectEngine(app, info, exe);
  const native = exe && macho.isMachO(exe) ? nativeProfile(exe, app) : null;
  return {
    app, name: String(name), id: info.CFBundleIdentifier || null,
    version: info.CFBundleShortVersionString || info.CFBundleVersion || null,
    exe, icon: icon || null, info,
    engine: engine ? engine.engine : native ? 'native' : 'unknown',
    detail: engine || native || {},
    native,
  };
}

module.exports = { analyze, resolveLinks, walk, nativeProfile, detectEngine };

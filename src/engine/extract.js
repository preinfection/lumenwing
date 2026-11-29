'use strict';
// Unpacks whatever a Mac app ships in (.dmg, .zip, .pkg, .tar.*, .xip, .app
// folder) down to the .app bundles inside. Uses 7-Zip, which reads HFS+,
// APFS, xar, cpio and the usual archives; Apple's "pbzx" payloads are
// unwrapped here first because 7-Zip doesn't know them.
const fs = require('fs');
const path = require('path');
const { execFile } = require('child_process');
const { promisify } = require('util');
const run = promisify(execFile);

const SEVEN_CANDIDATES = [
  process.env.LUMENWING_7Z,
  'C:\\Program Files\\7-Zip\\7z.exe',
  'C:\\Program Files (x86)\\7-Zip\\7z.exe',
  path.join(__dirname, '..', '..', 'vendor', '7z.exe'),
].filter(Boolean);

function sevenZip() {
  for (const p of SEVEN_CANDIDATES) if (fs.existsSync(p)) return p;
  return '7z';
}

const ARCHIVE_EXT = /\.(dmg|zip|pkg|mpkg|xip|tar|tgz|tbz|tbz2|txz|gz|bz2|xz|7z|rar|hfs|hfsx|apfs|img|iso|cpio|sparseimage|sparsebundle)$/i;
const RAW_PARTITION = /^\d+\.(hfs|hfsx|apfs)$/i;

async function sz(args, onLog) {
  const exe = sevenZip();
  try {
    const { stdout } = await run(exe, args, { maxBuffer: 64 * 1024 * 1024, windowsHide: true });
    return stdout;
  } catch (e) {
    // 7-Zip exits 2 on "some files could not be created" (e.g. symlinks) — the rest is still there.
    if (e.code === 2 || e.code === 1) { onLog && onLog(`7-Zip warning: ${String(e.stderr || '').trim().split('\n').pop()}`); return e.stdout || ''; }
    throw new Error(`7-Zip failed on ${args[args.length - 1]}: ${(e.stderr || e.message).toString().trim()}`);
  }
}

async function extractWith7z(file, outDir, onLog) {
  fs.mkdirSync(outDir, { recursive: true });
  await sz(['x', '-y', '-aou', `-o${outDir}`, file], onLog);
}

/** Apple pbzx stream -> concatenated raw payload (usually a cpio archive). */
async function unpbzx(file, outFile, workDir, onLog) {
  const buf = fs.readFileSync(file);
  if (buf.toString('latin1', 0, 4) !== 'pbzx') return false;
  let off = 12;
  const parts = [];
  let i = 0;
  while (off + 16 <= buf.length) {
    const len = Number(buf.readBigUInt64BE(off + 8));
    off += 16;
    const chunk = buf.subarray(off, off + len);
    off += len;
    if (chunk[0] === 0xfd && chunk.toString('latin1', 1, 5) === '7zXZ') {
      const xz = path.join(workDir, `pbzx-${i}.xz`);
      fs.writeFileSync(xz, chunk);
      const dir = path.join(workDir, `pbzx-${i}`);
      await extractWith7z(xz, dir, onLog);
      for (const f of fs.readdirSync(dir)) parts.push(fs.readFileSync(path.join(dir, f)));
      fs.rmSync(xz, { force: true });
      fs.rmSync(dir, { recursive: true, force: true });
    } else {
      parts.push(chunk);
    }
    i++;
  }
  fs.writeFileSync(outFile, Buffer.concat(parts));
  return true;
}

function isAppDir(p) {
  return /\.app$/i.test(p) && fs.existsSync(path.join(p, 'Contents'));
}

/** Find .app bundles (not ones nested inside another .app). */
function findApps(root, depth = 0, out = []) {
  if (depth > 8) return out;
  let entries;
  try { entries = fs.readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    if (!e.isDirectory()) continue;
    const p = path.join(root, e.name);
    if (isAppDir(p)) out.push(p);
    else if (!/^__MACOSX$/.test(e.name)) findApps(p, depth + 1, out);
  }
  return out;
}

function findNested(root, depth = 0, out = []) {
  if (depth > 6) return out;
  let entries;
  try { entries = fs.readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    const p = path.join(root, e.name);
    if (e.isDirectory()) {
      if (/\.app$/i.test(e.name) || e.name === '__MACOSX') continue;
      findNested(p, depth + 1, out);
    } else if (ARCHIVE_EXT.test(e.name) || e.name === 'Payload' || RAW_PARTITION.test(e.name)) {
      out.push(p);
    }
  }
  return out;
}

/** Find loose Mach-O command-line tools when there is no .app at all. */
function findLooseBinaries(root, isMachO, out = [], depth = 0) {
  if (depth > 6 || out.length > 50) return out;
  let entries;
  try { entries = fs.readdirSync(root, { withFileTypes: true }); } catch { return out; }
  for (const e of entries) {
    const p = path.join(root, e.name);
    if (e.isDirectory()) findLooseBinaries(p, isMachO, out, depth + 1);
    else if (isMachO(p)) out.push(p);
  }
  return out;
}

/**
 * Unpack `input` into `workDir`. Returns { apps: [...], root, loose: [...] }.
 */
async function unpack(input, workDir, onLog = () => {}) {
  const { isMachO } = require('./macho');
  const stat = fs.statSync(input);
  if (stat.isDirectory()) {
    if (isAppDir(input)) return { apps: [input], root: path.dirname(input), loose: [] };
    const apps = findApps(input);
    if (apps.length) return { apps, root: input, loose: [] };
  } else if (isMachO(input)) {
    return { apps: [], root: path.dirname(input), loose: [input] };
  }

  fs.mkdirSync(workDir, { recursive: true });
  const root = path.join(workDir, 'unpacked');
  fs.rmSync(root, { recursive: true, force: true });
  if (stat.isDirectory()) fs.cpSync(input, root, { recursive: true });
  else {
    onLog(`Unpacking ${path.basename(input)}`);
    await extractWith7z(input, root, onLog);
  }

  const done = new Set();
  for (let round = 0; round < 6; round++) {
    const apps = findApps(root);
    if (apps.length) return { apps, root, loose: [] };
    const nested = findNested(root).filter((p) => !done.has(p));
    if (!nested.length) break;
    for (const n of nested) {
      done.add(n);
      const dest = n + '.d';
      if (path.basename(n) === 'Payload') {
        const raw = n + '.raw';
        if (await unpbzx(n, raw, workDir, onLog)) { done.add(raw); onLog('Unwrapping Apple payload'); await extractWith7z(raw, dest, onLog); continue; }
      }
      onLog(`Opening ${path.basename(n)}`);
      try { await extractWith7z(n, dest, onLog); } catch (e) { onLog(e.message); }
    }
  }
  const apps = findApps(root);
  return { apps, root, loose: apps.length ? [] : findLooseBinaries(root, isMachO) };
}

module.exports = { unpack, findApps, sevenZip, extractWith7z, unpbzx };

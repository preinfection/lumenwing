'use strict';
// Reads Mach-O executables (thin or universal) without any Apple tools:
// which CPUs it was built for, which libraries/frameworks it links, the
// minimum macOS, and whether it is App Store-encrypted.
const fs = require('fs');

const CPU = {
  0x00000007: 'i386',
  0x01000007: 'x86_64',
  0x0000000c: 'arm',
  0x0100000c: 'arm64',
  0x0200000c: 'arm64_32',
  0x00000012: 'ppc',
  0x01000012: 'ppc64',
};
const FILETYPE = { 1: 'object', 2: 'executable', 6: 'dylib', 7: 'dyld', 8: 'bundle', 0xb: 'dsym' };
const PLATFORM = { 1: 'macos', 2: 'ios', 3: 'tvos', 4: 'watchos', 6: 'maccatalyst', 7: 'iossimulator', 11: 'visionos' };

const LC_LOAD_DYLIB = 0xc;
const LC_LOAD_WEAK_DYLIB = 0x80000018;
const LC_REEXPORT_DYLIB = 0x8000001f;
const LC_LAZY_LOAD_DYLIB = 0x20;
const LC_LOAD_UPWARD_DYLIB = 0x80000023;
const LC_ENCRYPTION_INFO = 0x21;
const LC_ENCRYPTION_INFO_64 = 0x2c;
const LC_VERSION_MIN_MACOSX = 0x24;
const LC_BUILD_VERSION = 0x32;
const LC_MAIN = 0x80000028;

function version(v) {
  return `${v >>> 16}.${(v >> 8) & 0xff}${v & 0xff ? '.' + (v & 0xff) : ''}`;
}

function cstr(buf, start, end) {
  let e = start;
  while (e < end && buf[e] !== 0) e++;
  return buf.toString('utf8', start, e);
}

/** Parse one thin Mach-O image that starts at `base` in `buf`. */
function parseThin(buf, base = 0) {
  if (buf.length < base + 28) return null;
  const m = buf.readUInt32LE(base);
  let is64;
  if (m === 0xfeedfacf) is64 = true;
  else if (m === 0xfeedface) is64 = false;
  else return null; // big-endian (PowerPC) images are reported but not walked
  const cputype = buf.readUInt32LE(base + 4);
  const filetype = buf.readUInt32LE(base + 12);
  const ncmds = buf.readUInt32LE(base + 16);
  const sizeofcmds = buf.readUInt32LE(base + 20);
  let off = base + (is64 ? 32 : 28);
  const end = Math.min(buf.length, off + sizeofcmds);
  const out = {
    arch: CPU[cputype] || `cpu-0x${cputype.toString(16)}`,
    type: FILETYPE[filetype] || `type-${filetype}`,
    libs: [],
    weakLibs: [],
    minOS: null,
    platform: null,
    encrypted: false,
    hasMain: false,
  };
  for (let i = 0; i < ncmds && off + 8 <= end; i++) {
    const cmd = buf.readUInt32LE(off);
    const size = buf.readUInt32LE(off + 4);
    if (size < 8) break;
    switch (cmd) {
      case LC_LOAD_DYLIB:
      case LC_REEXPORT_DYLIB:
      case LC_LAZY_LOAD_DYLIB:
      case LC_LOAD_UPWARD_DYLIB:
      case LC_LOAD_WEAK_DYLIB: {
        const nameOff = buf.readUInt32LE(off + 8);
        const name = cstr(buf, off + nameOff, off + size);
        (cmd === LC_LOAD_WEAK_DYLIB ? out.weakLibs : out.libs).push(name);
        break;
      }
      case LC_ENCRYPTION_INFO:
      case LC_ENCRYPTION_INFO_64:
        if (buf.readUInt32LE(off + 16) !== 0) out.encrypted = true;
        break;
      case LC_VERSION_MIN_MACOSX:
        out.platform = 'macos';
        out.minOS = version(buf.readUInt32LE(off + 8));
        break;
      case LC_BUILD_VERSION:
        out.platform = PLATFORM[buf.readUInt32LE(off + 8)] || 'unknown';
        out.minOS = version(buf.readUInt32LE(off + 12));
        break;
      case LC_MAIN:
        out.hasMain = true;
        break;
    }
    off += size;
  }
  return out;
}

/**
 * Parse a whole file (or buffer). Returns null when it is not Mach-O.
 * { fat: bool, slices: [{arch, type, libs, ...}] }
 */
function parse(input) {
  const buf = Buffer.isBuffer(input) ? input : fs.readFileSync(input);
  if (buf.length < 8) return null;
  const be = buf.readUInt32BE(0);
  if (be === 0xcafebabe || be === 0xcafebabf) {
    const n = buf.readUInt32BE(4);
    // Java class files share 0xCAFEBABE; their "count" is a version number (>= 45).
    if (n === 0 || n > 30) return null;
    const wide = be === 0xcafebabf;
    const slices = [];
    for (let i = 0; i < n; i++) {
      const p = 8 + i * (wide ? 32 : 20);
      if (p + 20 > buf.length) break;
      const cputype = buf.readUInt32BE(p);
      const offset = wide ? Number(buf.readBigUInt64BE(p + 8)) : buf.readUInt32BE(p + 8);
      const thin = parseThin(buf, offset);
      slices.push(thin || { arch: CPU[cputype] || `cpu-0x${cputype.toString(16)}`, type: 'unknown', libs: [], weakLibs: [] });
    }
    return { fat: true, slices };
  }
  const thin = parseThin(buf, 0);
  if (thin) return { fat: false, slices: [thin] };
  // Big-endian thin images (PowerPC era).
  if (be === 0xfeedface || be === 0xfeedfacf) {
    return { fat: false, slices: [{ arch: CPU[buf.readUInt32BE(4)] || 'ppc', type: 'unknown', libs: [], weakLibs: [] }] };
  }
  return null;
}

/** Cheap check: does this file start like a Mach-O? (reads 8 bytes) */
function isMachO(file) {
  try {
    const fd = fs.openSync(file, 'r');
    const b = Buffer.alloc(8);
    const n = fs.readSync(fd, b, 0, 8, 0);
    fs.closeSync(fd);
    if (n < 8) return false;
    const le = b.readUInt32LE(0);
    const be = b.readUInt32BE(0);
    if (le === 0xfeedfacf || le === 0xfeedface || be === 0xfeedface || be === 0xfeedfacf) return true;
    if (be === 0xcafebabe || be === 0xcafebabf) { const c = b.readUInt32BE(4); return c > 0 && c <= 30; }
    return false;
  } catch { return false; }
}

/** Framework name from a load path, e.g. ".../AppKit.framework/..." -> "AppKit". */
function frameworkName(p) {
  const m = /([^/]+)\.framework\//.exec(p);
  if (m) return m[1];
  const d = /\/([^/]+?)(?:\.[\d.]+)?\.dylib$/.exec(p);
  return d ? d[1] : p;
}

module.exports = { parse, parseThin, isMachO, frameworkName, CPU };

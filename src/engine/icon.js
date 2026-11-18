'use strict';
// .icns -> .ico. Modern icns files carry PNGs (ic07..ic14); an .ico may hold
// PNG entries directly, so no image library is needed.
const fs = require('fs');

const PNG_TYPES = { ic07: 128, ic08: 256, ic09: 512, ic10: 1024, ic11: 32, ic12: 64, ic13: 256, ic14: 512, icp4: 16, icp5: 32, icp6: 64 };
const PNG_SIG = Buffer.from([0x89, 0x50, 0x4e, 0x47]);

function pngsFromIcns(buf) {
  // Some build tools write a plain PNG and just name it .icns.
  if (buf.subarray(0, 4).equals(PNG_SIG)) {
    const w = buf.readUInt32BE(16), h = buf.readUInt32BE(20);
    return [{ type: 'png', size: Math.max(w, h), data: buf }];
  }
  if (buf.toString('latin1', 0, 4) !== 'icns') return [];
  const out = [];
  let off = 8;
  while (off + 8 <= buf.length) {
    const type = buf.toString('latin1', off, off + 4);
    const len = buf.readUInt32BE(off + 4);
    if (len < 8) break;
    const data = buf.subarray(off + 8, off + len);
    if (data.subarray(0, 4).equals(PNG_SIG)) {
      const w = data.readUInt32BE(16), h = data.readUInt32BE(20);
      out.push({ type, size: Math.max(w, h) || PNG_TYPES[type] || 0, data });
    }
    off += len;
  }
  return out;
}

function buildIco(pngs) {
  const header = Buffer.alloc(6);
  header.writeUInt16LE(0, 0); header.writeUInt16LE(1, 2); header.writeUInt16LE(pngs.length, 4);
  const dir = Buffer.alloc(16 * pngs.length);
  let offset = 6 + dir.length;
  pngs.forEach((p, i) => {
    const b = i * 16;
    dir[b] = p.size >= 256 ? 0 : p.size;
    dir[b + 1] = p.size >= 256 ? 0 : p.size;
    dir.writeUInt16LE(1, b + 4);
    dir.writeUInt16LE(32, b + 6);
    dir.writeUInt32LE(p.data.length, b + 8);
    dir.writeUInt32LE(offset, b + 12);
    offset += p.data.length;
  });
  return Buffer.concat([header, dir, ...pngs.map((p) => p.data)]);
}

/** Write an .ico next to `out`; returns the path, or null if the icns had no PNGs. */
function icnsToIco(icnsFile, out) {
  try {
    const pngs = pngsFromIcns(fs.readFileSync(icnsFile));
    if (!pngs.length) return null;
    // One per size; prefer the plain types over retina duplicates.
    const bySize = new Map();
    for (const p of pngs) if (!bySize.has(p.size)) bySize.set(p.size, p);
    const picked = [...bySize.values()].sort((a, b) => a.size - b.size);
    // Keep <=256 entries plus, if nothing reaches 256, the next larger one.
    let chosen = picked.filter((p) => p.size <= 256);
    if (!chosen.some((p) => p.size >= 256)) { const big = picked.find((p) => p.size > 256); if (big) chosen.push(big); }
    if (!chosen.length) chosen = [picked[picked.length - 1]];
    fs.writeFileSync(out, buildIco(chosen));
    return out;
  } catch { return null; }
}

/** Largest PNG inside an icns, as a buffer (for the UI). */
function largestPng(icnsFile) {
  try {
    const pngs = pngsFromIcns(fs.readFileSync(icnsFile)).sort((a, b) => b.size - a.size);
    const p = pngs.find((x) => x.size <= 512) || pngs[0];
    return p ? p.data : null;
  } catch { return null; }
}

module.exports = { icnsToIco, largestPng, pngsFromIcns, buildIco };

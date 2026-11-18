'use strict';
// App-specific engine swaps: when a Mac app's core engine is an Apple-only program,
// a swap installs a Windows replacement and tells the shim to run it instead.
// Each swap: { matches(report, outDir), prepare(report, outDir, onLog) -> { notes, redirects } }
// A redirect: { match: '<end of the path the app spawns>', script: '<our Node script>', env: {...} }
const SWAPS = [require('./diffusionbee')];

async function applySwaps(report, outDir, onLog) {
  const out = { notes: [], redirects: [] };
  for (const s of SWAPS) {
    if (!s.matches(report, outDir)) continue;
    try {
      const r = await s.prepare(report, outDir, onLog);
      out.notes.push(...(r.notes || []));
      out.redirects.push(...(r.redirects || []));
    } catch (e) {
      out.notes.push(`Engine swap failed: ${String(e.message || e).split('\n')[0]}`);
    }
  }
  return out;
}

module.exports = { applySwaps };

'use strict';
// Where macrun keeps things, plus a cached downloader for engine runtimes.
const fs = require('fs');
const path = require('path');
const crypto = require('crypto');
const { extractWith7z } = require('./extract');

const ROOT = process.env.LUMENWING_HOME || path.join(process.env.LOCALAPPDATA || path.join(require('os').homedir(), '.macrun'), 'macrun');
const dirs = {
  root: ROOT,
  runtimes: path.join(ROOT, 'runtimes'),
  apps: path.join(ROOT, 'apps'),
  work: path.join(ROOT, 'work'),
  downloads: path.join(ROOT, 'downloads'),
};
for (const d of Object.values(dirs)) fs.mkdirSync(d, { recursive: true });

function slug(s) {
  return String(s).replace(/[<>:"/\\|?*\x00-\x1f]/g, '').replace(/\s+/g, ' ').trim().slice(0, 60) || 'App';
}

function hashOf(file) {
  const st = fs.statSync(file);
  return crypto.createHash('sha1').update(`${path.resolve(file)}|${st.size}|${st.mtimeMs}`).digest('hex').slice(0, 12);
}

async function download(url, dest, onLog = () => {}) {
  if (fs.existsSync(dest) && fs.statSync(dest).size > 0) return dest;
  onLog(`Downloading ${path.basename(dest)}`);
  const res = await fetch(url, { redirect: 'follow', headers: { 'user-agent': 'macrun/0.1' } });
  if (!res.ok) throw new Error(`Download failed (${res.status}) ${url}`);
  const total = +res.headers.get('content-length') || 0;
  const tmp = dest + '.part';
  const out = fs.createWriteStream(tmp);
  let got = 0, lastPct = -1;
  for await (const chunk of res.body) {
    out.write(chunk);
    got += chunk.length;
    if (total) { const pct = Math.floor((got / total) * 100); if (pct % 10 === 0 && pct !== lastPct) { lastPct = pct; onLog(`Downloading ${path.basename(dest)} ${pct}%`, { progress: pct }); } }
  }
  await new Promise((r, j) => out.end((e) => (e ? j(e) : r())));
  fs.renameSync(tmp, dest);
  return dest;
}

/** Download + unpack a runtime once; returns its folder. */
async function runtime(key, url, onLog, { strip = true } = {}) {
  const dir = path.join(dirs.runtimes, key);
  if (fs.existsSync(path.join(dir, '.ok'))) return dir;
  const file = path.join(dirs.downloads, key + path.extname(new URL(url).pathname));
  await download(url, file, onLog);
  fs.rmSync(dir, { recursive: true, force: true });
  onLog(`Setting up ${key}`);
  await extractWith7z(file, dir, onLog);
  if (strip) {
    // Zips that wrap everything in one top folder: lift it.
    const kids = fs.readdirSync(dir);
    if (kids.length === 1 && fs.statSync(path.join(dir, kids[0])).isDirectory()) {
      const inner = path.join(dir, kids[0]);
      for (const k of fs.readdirSync(inner)) fs.renameSync(path.join(inner, k), path.join(dir, k));
      fs.rmdirSync(inner);
    }
  }
  fs.writeFileSync(path.join(dir, '.ok'), new Date().toISOString());
  return dir;
}

module.exports = { dirs, slug, hashOf, download, runtime };

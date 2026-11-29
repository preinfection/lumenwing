'use strict';
// macrun's screen recorder for Windows, a drop-in for the `aperture` package
// (v5–7 API) that Mac screen recorders such as Kap use. Aperture drives an
// Apple-only helper; this records with ffmpeg's Windows screen capture
// (gdigrab) instead. Original code. ES2016, so it loads in any Electron.
//
//   const aperture = require('aperture')();
//   await aperture.startRecording({ fps, cropArea, showCursor, screenId, audioDeviceId, videoCodec });
//   const file = await aperture.stopRecording();
//   await aperture.screens(); await aperture.audioDevices(); aperture.videoCodecs;

const fs = require('fs');
const os = require('os');
const path = require('path');
const cp = require('child_process');

function findFfmpeg() {
  const candidates = [process.env.LUMENWING_FFMPEG];
  // Next to the app (macrun puts Windows twins of bundled Mac tools there).
  const res = process.resourcesPath || '';
  const walk = (dir, depth) => {
    if (depth > 6) return;
    let es; try { es = fs.readdirSync(dir); } catch (e) { return; }
    for (const n of es) {
      const p = path.join(dir, n);
      if (/^ffmpeg\.exe$/i.test(n)) candidates.push(p);
      else if (depth < 6 && !/\.(asar|js|json|map|md)$/i.test(n)) { try { if (fs.statSync(p).isDirectory()) walk(p, depth + 1); } catch (e) {} }
    }
  };
  if (res) walk(res, 0);
  candidates.push(path.join(process.env.LOCALAPPDATA || '', 'macrun', 'work', 'tools', 'ffmpeg', 'node_modules', '@ffmpeg-installer', 'win32-x64', 'ffmpeg.exe'));
  try { candidates.push(cp.execFileSync('where', ['ffmpeg'], { encoding: 'utf8', windowsHide: true, stdio: ['ignore', 'pipe', 'ignore'] }).split(/\r?\n/)[0].trim()); } catch (e) {}
  for (const c of candidates) if (c && fs.existsSync(c)) return c;
  throw new Error('Screen recording needs ffmpeg for Windows, and none was found.');
}

function electronScreen() {
  try { const e = require('electron'); return e.screen || null; } catch (e) { return null; }
}

function displays() {
  const s = electronScreen();
  if (!s) return [{ id: 0, bounds: { x: 0, y: 0, width: 1920, height: 1080 }, scaleFactor: 1 }];
  return s.getAllDisplays();
}

// Mac crop areas are in points with the origin at the bottom-left of the screen;
// gdigrab wants physical pixels from the top-left of the virtual desktop.
function toCapture(cropArea, screenId) {
  const all = displays();
  const d = all.find((x) => x.id === screenId) || (electronScreen() ? electronScreen().getPrimaryDisplay() : all[0]);
  const f = d.scaleFactor || 1;
  if (!cropArea) return { x: Math.round(d.bounds.x * f), y: Math.round(d.bounds.y * f), w: Math.round(d.bounds.width * f), h: Math.round(d.bounds.height * f) };
  const topY = d.bounds.height - (cropArea.y + cropArea.height);
  const even = (n) => Math.max(2, Math.round(n / 2) * 2); // H.264 needs even sizes
  return { x: Math.round((d.bounds.x + cropArea.x) * f), y: Math.round((d.bounds.y + topY) * f), w: even(cropArea.width * f), h: even(cropArea.height * f) };
}

const CODECS = new Map([['h264', 'libx264'], ['hevc', 'libx265'], ['proRes422', 'prores_ks'], ['proRes4444', 'prores_ks']]);

class Aperture {
  constructor() { this.segments = []; this.child = null; this.paused = false; }

  startRecording(opts) {
    opts = opts || {};
    if (this.child || this.segments.length) return Promise.reject(new Error('Call `.stopRecording()` first'));
    const fps = opts.fps || 30;
    const cropArea = opts.cropArea;
    if (cropArea !== undefined && (typeof cropArea !== 'object' || ['x', 'y', 'width', 'height'].some((k) => typeof cropArea[k] !== 'number'))) {
      return Promise.reject(new Error('Invalid `cropArea` option object'));
    }
    const codec = opts.videoCodec || 'h264';
    if (!CODECS.has(codec)) return Promise.reject(new Error(`Unsupported video codec specified: ${codec}`));
    this.opts = { fps, cropArea, showCursor: opts.highlightClicks ? true : opts.showCursor !== false, screenId: opts.screenId || 0, audioDeviceId: opts.audioDeviceId, codec };
    this.tmpPath = path.join(os.tmpdir(), `macrun-recording-${Date.now()}.mp4`);
    this.ffmpeg = findFfmpeg();
    let markReady;
    this.isFileReady = new Promise((res) => { markReady = res; });
    return this._startSegment().then(() => { markReady(this.tmpPath); return new Promise((r) => setTimeout(r, 300)); });
  }

  _startSegment() {
    const o = this.opts;
    const area = toCapture(o.cropArea, o.screenId);
    const seg = this.tmpPath.replace(/\.mp4$/, `-${this.segments.length}.mp4`);
    const args = ['-hide_banner', '-y', '-f', 'gdigrab', '-framerate', String(o.fps), '-draw_mouse', o.showCursor ? '1' : '0',
      '-offset_x', String(area.x), '-offset_y', String(area.y), '-video_size', `${area.w}x${area.h}`, '-i', 'desktop'];
    if (o.audioDeviceId) args.push('-f', 'dshow', '-i', `audio=${o.audioDeviceId}`);
    args.push('-c:v', CODECS.get(o.codec));
    if (o.codec === 'h264' || o.codec === 'hevc') args.push('-preset', 'ultrafast', '-pix_fmt', 'yuv420p');
    if (o.audioDeviceId) args.push('-c:a', 'aac');
    args.push(seg);
    this.segments.push(seg);
    const child = cp.spawn(this.ffmpeg, args, { windowsHide: true, stdio: ['pipe', 'ignore', 'pipe'] });
    this.child = child;
    return new Promise((resolve, reject) => {
      let started = false, err = '';
      const timer = setTimeout(() => { if (!started) { try { child.kill(); } catch (e) {} const e = new Error('Could not start recording within 5 seconds'); e.code = 'RECORDER_TIMEOUT'; reject(e); } }, 5000);
      child.stderr.setEncoding('utf8');
      child.stderr.on('data', (d) => {
        err = (err + d).slice(-4000);
        if (!started && /frame=\s*\d+|Output #0/.test(err)) { started = true; clearTimeout(timer); resolve(); }
      });
      child.on('error', (e) => { clearTimeout(timer); if (!started) reject(e); });
      child.on('exit', (code) => { if (!started) { clearTimeout(timer); reject(new Error(`Recording failed to start: ${err.split('\n').filter(Boolean).slice(-2).join(' ')}`)); } });
    });
  }

  _stopSegment() {
    const child = this.child;
    this.child = null;
    if (!child) return Promise.resolve();
    return new Promise((resolve) => {
      child.on('exit', () => resolve());
      try { child.stdin.write('q'); child.stdin.end(); } catch (e) { try { child.kill(); } catch (_e) {} }
      setTimeout(() => { try { child.kill(); } catch (e) {} resolve(); }, 8000);
    });
  }

  throwIfNotStarted() { if (!this.child && !this.segments.length) throw new Error('Call `.startRecording()` first'); }

  pause() { this.throwIfNotStarted(); if (this.paused) return Promise.resolve(); this.paused = true; return this._stopSegment(); }
  resume() { this.throwIfNotStarted(); if (!this.paused) return Promise.resolve(); this.paused = false; return this._startSegment(); }
  isPaused() { this.throwIfNotStarted(); return Promise.resolve(this.paused); }

  stopRecording() {
    try { this.throwIfNotStarted(); } catch (e) { return Promise.reject(e); }
    return this._stopSegment().then(() => {
      const segs = this.segments.filter((s) => fs.existsSync(s) && fs.statSync(s).size > 0);
      this.segments = []; this.paused = false;
      if (!segs.length) throw new Error('The recording is empty.');
      if (segs.length === 1) { fs.renameSync(segs[0], this.tmpPath); return this.tmpPath; }
      // Paused recordings: join the pieces without re-encoding.
      const list = this.tmpPath.replace(/\.mp4$/, '-list.txt');
      fs.writeFileSync(list, segs.map((s) => `file '${s.replace(/\\/g, '/').replace(/'/g, "'\\''")}'`).join('\n'));
      cp.execFileSync(this.ffmpeg, ['-hide_banner', '-y', '-f', 'concat', '-safe', '0', '-i', list, '-c', 'copy', this.tmpPath], { windowsHide: true, stdio: 'ignore' });
      segs.concat([list]).forEach((f) => { try { fs.unlinkSync(f); } catch (e) {} });
      return this.tmpPath;
    });
  }
}

module.exports = () => new Aperture();
module.exports.Aperture = Aperture;
module.exports.screens = () => Promise.resolve(displays().map((d, i) => ({ id: d.id, name: `Display ${i + 1} (${Math.round(d.bounds.width * (d.scaleFactor || 1))}×${Math.round(d.bounds.height * (d.scaleFactor || 1))})` })));
module.exports.audioDevices = () => new Promise((resolve) => {
  let ff; try { ff = findFfmpeg(); } catch (e) { resolve([]); return; }
  cp.execFile(ff, ['-hide_banner', '-list_devices', 'true', '-f', 'dshow', '-i', 'dummy'], { windowsHide: true }, (e, out, err) => {
    const names = []; let audio = false;
    String(err || '').split(/\r?\n/).forEach((l) => {
      if (/DirectShow audio devices/i.test(l)) audio = true;
      else if (/DirectShow video devices/i.test(l)) audio = false;
      const m = /"([^"]+)"(?:\s*\((audio|video)\))?/.exec(l);
      if (m && !/Alternative name/i.test(l) && (m[2] === 'audio' || (audio && !m[2]))) names.push(m[1]);
    });
    resolve(names.map((n) => ({ id: n, name: n })));
  });
});
Object.defineProperty(module.exports, 'videoCodecs', { get: () => new Map([['h264', 'H264'], ['hevc', 'HEVC']]) });

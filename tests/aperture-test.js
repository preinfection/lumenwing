// Checks macrun's Windows recorder (the `aperture` stand-in) outside Electron.
//   node tests/aperture-test.js   -> prints JSON results; deletes the recordings.
const path = require('path');
const fs = require('fs');
const cp = require('child_process');
const homes = [process.env.LUMENWING_HOME, path.join(__dirname, '..', '.test-home'), path.join(process.env.LOCALAPPDATA, 'macrun')].filter(Boolean);
const tool = (name, pkg) => homes.map((h) => path.join(h, 'work', 'tools', name, 'node_modules', pkg, 'win32-x64', `${name}.exe`)).find((p) => fs.existsSync(p));
process.env.LUMENWING_FFMPEG = process.env.LUMENWING_FFMPEG || tool('ffmpeg', '@ffmpeg-installer');
const ffprobe = tool('ffprobe', '@ffprobe-installer');
const aperture = require('../src/engine/shim/aperture-windows.js');
const wait = (ms) => new Promise((r) => setTimeout(r, ms));
const probe = (f) => JSON.parse(cp.execFileSync(ffprobe, ['-v', 'error', '-show_entries', 'format=duration:stream=width,height,codec_name', '-of', 'json', f], { encoding: 'utf8' }));

(async () => {
  const out = {};
  out.screens = await aperture.screens();
  out.audioDevices = (await aperture.audioDevices()).length;
  out.codecs = [...aperture.videoCodecs.keys()];

  // 1. Full screen, 3 seconds.
  let a = aperture();
  await a.startRecording({ fps: 15 });
  await wait(3000);
  let f = await a.stopRecording();
  let p = probe(f);
  out.full = { seconds: +Number(p.format.duration).toFixed(1), size: `${p.streams[0].width}x${p.streams[0].height}`, codec: p.streams[0].codec_name };
  fs.unlinkSync(f);

  // 2. Crop area (Mac coordinates: origin bottom-left) + pause/resume.
  a = aperture();
  await a.startRecording({ fps: 15, cropArea: { x: 100, y: 100, width: 640, height: 360 }, showCursor: false });
  await wait(1500);
  await a.pause();
  out.pausedReported = await a.isPaused();
  await wait(1000);
  await a.resume();
  await wait(1500);
  f = await a.stopRecording();
  p = probe(f);
  out.cropped = { seconds: +Number(p.format.duration).toFixed(1), size: `${p.streams[0].width}x${p.streams[0].height}` };
  fs.unlinkSync(f);

  // 3. Same errors as aperture.
  try { await aperture().startRecording({ cropArea: { x: 1 } }); } catch (e) { out.badCrop = e.message; }
  try { await aperture().stopRecording(); } catch (e) { out.notStarted = e.message; }
  console.log(JSON.stringify(out, null, 1));
})().catch((e) => { console.error('FAILED', e.message); process.exitCode = 1; });

'use strict';
// Engine swap for DiffusionBee: its Apple-chip Python/Metal engine is replaced by
// macrun's Windows engine (diffusionbee-backend.js + stable-diffusion.cpp Vulkan).
const fs = require('fs');
const os = require('os');
const path = require('path');
const { dirs, download } = require('../store');
const { extractWith7z } = require('../extract');

const ENGINE_URL = 'https://github.com/leejet/stable-diffusion.cpp/releases/download/master-1043-3be2378/sd-master-3be2378-bin-win-vulkan-x64.zip';
const MODEL_URL = 'https://huggingface.co/Comfy-Org/stable-diffusion-v1-5-archive/resolve/main/v1-5-pruned-emaonly-fp16.safetensors';

function matches(report, outDir) {
  return fs.existsSync(path.join(outDir, 'resources', 'core', 'diffusionbee_backend'));
}

function findExe(dir) {
  let found = null;
  (function walk(d, depth) {
    if (found || depth > 3) return;
    for (const n of fs.readdirSync(d)) {
      const p = path.join(d, n);
      if (/^sd(-cli)?\.exe$/i.test(n)) { found = p; return; }
      try { if (fs.statSync(p).isDirectory()) walk(p, depth + 1); } catch (e) {}
    }
  })(dir, 0);
  return found;
}

async function engine(onLog) {
  const dir = path.join(dirs.runtimes, 'sdcpp-vulkan');
  let exe = fs.existsSync(dir) ? findExe(dir) : null;
  if (exe) return exe;
  const zip = path.join(dirs.downloads, 'sd-vulkan.zip');
  await download(ENGINE_URL, zip, onLog);
  onLog('Setting up the Windows image engine');
  await extractWith7z(zip, dir, onLog);
  exe = findExe(dir);
  if (!exe) throw new Error('The image engine download did not contain sd.exe');
  return exe;
}

async function model(onLog) {
  const dir = path.join(path.dirname(dirs.apps), 'models');
  fs.mkdirSync(dir, { recursive: true });
  const file = path.join(dir, 'sd15-fp16.safetensors');
  if (!fs.existsSync(file)) { onLog('Downloading the Stable Diffusion 1.5 model (2.1 GB)'); await download(MODEL_URL, file, onLog); }
  return file;
}

// Tell DiffusionBee its default model is already downloaded, pointing at the
// standard model the Windows engine uses, so it doesn't fetch its own 2.4 GB
// Apple-format copy.
function seedModelRecord(modelFile) {
  const dbDir = path.join(os.homedir(), '.diffusionbee');
  fs.mkdirSync(dbDir, { recursive: true });
  const rec = path.join(dbDir, 'downloaded_assets.json');
  let data = {};
  try { data = JSON.parse(fs.readFileSync(rec, 'utf8')); } catch (e) {}
  const p = modelFile.replace(/\\/g, '/');
  data['Default_SDB_0.1'] = {
    id: 'Default_SDB_0.1', filename: 'SDB_0.1.tdict', md5: 'aabb73c2fd2de59edd70cf117e464677', is_stock_model: true,
    url: 'https://huggingface.co/divamgupta/stable_diffusion_mps/resolve/main/SDB_0.1.tdict',
    title: 'DiffusionBee Default 0.1', model_meta_data: { type: 'sd_model', float_type: 'float16', sd_type: 'SD_1x' },
    asset_path_raw: p, asset_path: p, status: 'done', macrun: 'Stable Diffusion 1.5 (standard format) for the Windows engine',
  };
  fs.writeFileSync(rec, JSON.stringify(data));
}

async function prepare(report, outDir, onLog) {
  const exe = await engine(onLog);
  const modelFile = await model(onLog);
  const engDir = path.join(outDir, 'resources', 'macrun-engine');
  fs.mkdirSync(engDir, { recursive: true });
  const script = path.join(engDir, 'diffusionbee-backend.js');
  fs.copyFileSync(path.join(__dirname, 'diffusionbee-backend.js'), script);
  seedModelRecord(modelFile);
  return {
    notes: ['Image engine swapped: Apple-chip engine replaced by stable-diffusion.cpp (Windows, Vulkan GPU) with Stable Diffusion 1.5'],
    redirects: [{ match: 'core/diffusionbee_backend', script, env: { LUMENWING_SD_EXE: exe, LUMENWING_SD_MODEL: modelFile } }],
  };
}

module.exports = { matches, prepare, seedModelRecord };

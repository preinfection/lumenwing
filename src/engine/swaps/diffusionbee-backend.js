'use strict';
// macrun's Windows engine for DiffusionBee. DiffusionBee's own engine is a
// Python program built only for Apple chips (Metal). This replacement speaks the
// same line protocol to DiffusionBee's interface and generates images with
// stable-diffusion.cpp (MIT, Vulkan GPU build) on Windows. Original code.
//
//   interface -> engine (stdin):  "b2py t2im <json>" | "b2py t2im __stop__" | "b2py rapp <name> <json>"
//   engine -> interface (stdout): "sdbk <code> <data>" — mltl/mlms/mlpr (loading), mdvr (model
//                                  version), mdld (loaded), inrd/inwk (idle/working), dnpr <0-100>
//                                  (progress), nwim <json> (new image), gnms (status), errr (error)
//
// Paths come from the environment (set by macrun's shim):
//   LUMENWING_SD_EXE    stable-diffusion.cpp executable
//   LUMENWING_SD_MODEL  default model (.safetensors / .ckpt / .gguf)

const fs = require('fs');
const os = require('os');
const path = require('path');
const cp = require('child_process');
const readline = require('readline');

const SD_EXE = process.env.LUMENWING_SD_EXE;
const DEFAULT_MODEL = process.env.LUMENWING_SD_MODEL;
const OUT_DIR = path.join(os.homedir(), '.diffusionbee', 'macrun_images');

const say = (code, data) => process.stdout.write(`sdbk ${code}${data === undefined ? '' : ' ' + data}\n`);
const log = (msg) => process.stderr.write(`[macrun engine] ${msg}\n`);

// DiffusionBee scheduler names -> stable-diffusion.cpp sampling methods.
const SAMPLERS = {
  ddim: 'ddim_trailing', lmsd: 'euler', pndm: 'euler', k_euler: 'euler', k_euler_ancestral: 'euler_a',
  euler: 'euler', euler_a: 'euler_a', dpm: 'dpm++2m', 'dpm++': 'dpm++2m', dpmpp_2m: 'dpm++2m', heun: 'heun', lcm: 'lcm',
};

let current = null; // running generation
let stopRequested = false;

function startup() {
  say('mltl', 'Loading Model');
  say('mlms', 'Starting the Windows engine (stable-diffusion.cpp)');
  if (!SD_EXE || !fs.existsSync(SD_EXE)) { say('errr', 'The Windows image engine is missing. Convert DiffusionBee again with macrun.'); return; }
  if (!DEFAULT_MODEL || !fs.existsSync(DEFAULT_MODEL)) { say('errr', 'The Stable Diffusion model is missing. Convert DiffusionBee again with macrun.'); return; }
  fs.mkdirSync(OUT_DIR, { recursive: true });
  say('mlpr', 100);
  say('mdvr', '1.5');
  say('mdld');
  say('inrd');
}

function pickModel(p) {
  const m = p && p.model_tdict_path;
  if (m && /\.(safetensors|ckpt|gguf|sft)$/i.test(m) && fs.existsSync(m)) return m;
  return DEFAULT_MODEL; // DiffusionBee's own .tdict format can't be read here; use the standard model
}

function argsFor(p, seed, out) {
  const w = Math.max(64, Math.round((Number(p.img_width) || 512) / 64) * 64);
  const h = Math.max(64, Math.round((Number(p.img_height) || 512) / 64) * 64);
  const args = ['-m', pickModel(p), '-p', String(p.prompt || ''), '--steps', String(Number(p.num_steps) || 25),
    '--cfg-scale', String(Number(p.guidance_scale) || 7.5), '-W', String(w), '-H', String(h), '-s', String(seed), '-o', out];
  if (p.negative_prompt) args.push('-n', String(p.negative_prompt));
  const sampler = SAMPLERS[String(p.scheduler || p.sampler || '').toLowerCase()];
  if (sampler) args.push('--sampling-method', sampler);
  if (p.input_image && fs.existsSync(p.input_image)) {
    args.push('-i', p.input_image, '--strength', String(p.denoising_strength != null ? p.denoising_strength : (p.strength != null ? p.strength : 0.75)));
    if (p.mask_image && fs.existsSync(p.mask_image)) args.push('--mask', p.mask_image);
  }
  args.push('--vae-tiling'); // keeps memory use down on laptop GPUs
  return args;
}

function runOne(p, seed, index, count) {
  return new Promise((resolve, reject) => {
    const out = path.join(OUT_DIR, `img_${Date.now()}_${seed}.png`);
    const steps = Number(p.num_steps) || 25;
    log(`generating ${index + 1}/${count}: seed ${seed}, ${steps} steps`);
    const child = cp.spawn(SD_EXE, argsFor(p, seed, out), { windowsHide: true, cwd: path.dirname(SD_EXE) });
    current = child;
    let tail = '';
    const onData = (d) => {
      const s = d.toString();
      tail = (tail + s).slice(-4000);
      // progress lines look like "|=====>   | 7/25 - 1.21s/it"
      const re = /(\d+)\/(\d+)\s*-\s*[\d.]+\s*(?:s\/it|it\/s)/g;
      let m, last = null;
      while ((m = re.exec(s))) last = m;
      if (last && Number(last[2]) === steps) {
        const pct = Math.round(((index + Number(last[1]) / steps) / count) * 100);
        say('dnpr', Math.min(99, pct));
      }
    };
    child.stdout.on('data', onData);
    child.stderr.on('data', onData);
    child.on('error', reject);
    child.on('exit', (code) => {
      current = null;
      if (stopRequested) return resolve(null);
      if (code === 0 && fs.existsSync(out)) return resolve(out);
      reject(new Error(tail.split(/\r?\n/).map((l) => l.trim()).filter(Boolean).slice(-3).join(' | ') || `engine exited with code ${code}`));
    });
  });
}

async function textToImage(p) {
  stopRequested = false;
  say('inwk');
  say('gnms', 'Generating on Windows (stable-diffusion.cpp)');
  const count = Math.max(1, Number(p.num_imgs) || 1);
  let seed = Number(p.seed) || Math.floor(Math.random() * 2147483647);
  try {
    for (let i = 0; i < count && !stopRequested; i++, seed++) {
      say('dnpr', Math.round((i / count) * 100));
      const file = await runOne(p, seed, i, count);
      if (file) say('nwim', JSON.stringify({ generated_img_path: file }));
    }
    if (!stopRequested) say('dnpr', 100);
  } catch (e) {
    say('errr', String(e.message || e).replace(/\s+/g, ' ').slice(0, 300));
  }
  say('inrd');
}

function stop() {
  stopRequested = true;
  if (current) { try { current.kill(); } catch (e) {} }
  say('inrd');
}

const rl = readline.createInterface({ input: process.stdin });
rl.on('line', (line) => {
  line = line.trim();
  if (!line.startsWith('b2py ')) return;
  const body = line.slice(5);
  const cmd = body.slice(0, 4);
  const rest = body.slice(5).trim();
  if (cmd === 'strt') {
    // The interface finished loading: announce our state again (anything said
    // before it was listening was lost).
    say('mdvr', '1.5');
    say('mdld');
    say(current ? 'inwk' : 'inrd');
  } else if (cmd === 't2im') {
    if (rest === '__stop__') return stop();
    let p; try { p = JSON.parse(rest); } catch (e) { say('errr', 'Could not read the request.'); say('inrd'); return; }
    if (current) { say('errr', 'Already generating.'); return; }
    textToImage(p);
  } else if (cmd === 'rapp') {
    say('errr', `${rest.split(' ')[0] || 'This tool'} isn't available in the Windows engine yet.`);
    say('inrd');
  }
});
rl.on('close', () => { if (current) { try { current.kill(); } catch (e) {} } process.exit(0); });

startup();

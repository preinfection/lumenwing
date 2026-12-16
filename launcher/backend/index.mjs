// Keep the CLI and native UI on one real backend.
import {available,create} from './real.mjs';
export async function loadBackend() {
  if (!await available()) throw Error('This preview requires Windows and WSL 2.');
  return create();
}

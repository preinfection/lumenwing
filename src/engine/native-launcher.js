'use strict';
// Invoked by native-app shortcuts under Electron's Node mode or ordinary Node.
const fs = require('fs');
const { execFile } = require('child_process');
const { launchNative } = require('./runners/native');
(async () => {
  const manifest = JSON.parse(fs.readFileSync(process.argv[2], 'utf8'));
  try { await launchNative(manifest); }
  catch (error) {
    const message = `${manifest.name || 'Mac app'} couldn't start.\n\n${error.message}`;
    const script = 'Add-Type -AssemblyName PresentationFramework; [System.Windows.MessageBox]::Show($env:LUMENWING_LAUNCH_ERROR, "macrun") | Out-Null';
    execFile('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command', script], { windowsHide: true, env: { ...process.env, LUMENWING_LAUNCH_ERROR: message } });
    process.exitCode = 1;
  }
})().catch((error) => { console.error(error.message); process.exitCode = 1; });

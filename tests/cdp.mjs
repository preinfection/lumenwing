// Tiny Chrome DevTools Protocol client for driving an Electron app's page
// without touching the real mouse/keyboard.
//   node tests/cdp.mjs <port> "<js expression>"   -> prints the result (awaits promises)
const [port, expr] = process.argv.slice(2);
const targets = await (await fetch(`http://127.0.0.1:${port}/json`)).json();
const page = targets.find((t) => t.type === 'page' && !/devtools/.test(t.url)) || targets[0];
const ws = new WebSocket(page.webSocketDebuggerUrl);
await new Promise((r, j) => { ws.onopen = r; ws.onerror = j; });
let id = 0;
const call = (method, params) => new Promise((resolve) => {
  const my = ++id;
  const onMsg = (ev) => { const m = JSON.parse(ev.data); if (m.id === my) { ws.removeEventListener('message', onMsg); resolve(m); } };
  ws.addEventListener('message', onMsg);
  ws.send(JSON.stringify({ id: my, method, params }));
});
const r = await call('Runtime.evaluate', { expression: expr, awaitPromise: true, returnByValue: true });
const v = r.result && r.result.result;
console.log(r.result && r.result.exceptionDetails ? 'EXCEPTION: ' + JSON.stringify(r.result.exceptionDetails.exception && r.result.exceptionDetails.exception.description) : typeof (v && v.value) === 'string' ? v.value : JSON.stringify(v && v.value));
ws.close();

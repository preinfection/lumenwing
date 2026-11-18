'use strict';
// When a native .node module can't load (it was only ever built for macOS and
// couldn't be rebuilt), hand the app a harmless stand-in instead of crashing.
// The feature behind that module is off; everything else keeps working.
// Loaded in the main process by the shim, and in renderers as a preload.
const Module = require('module');
const path = require('path');

if (!Module.__macrunStubbed) {
  Module.__macrunStubbed = true;
  const stubbed = [];
  const stub = (name) => {
    const fn = function () { return undefined; };
    return new Proxy(fn, {
      get(t, k) {
        if (k === 'then' || k === '__esModule') return undefined;
        if (k === Symbol.toPrimitive) return () => '';
        if (k === 'toString') return () => `[macrun stand-in for ${name}]`;
        if (k === 'prototype') return t.prototype;
        return stub(`${name}.${String(k)}`);
      },
      apply: () => undefined,
      construct: () => stub(`new ${name}`),
    });
  };
  const original = Module._extensions['.node'];
  Module._extensions['.node'] = function (module, filename) {
    try {
      return original.call(this, module, filename);
    } catch (e) {
      const name = path.basename(filename, '.node');
      stubbed.push(name);
      try { process.emitWarning(`macrun: "${name}" is a macOS-only native module; its feature is turned off on Windows (${e.message.split('\n')[0]})`); } catch (_e) {}
      module.exports = stub(name);
      return module.exports;
    }
  };
  // Only failed LOADS are stubbed, never missing files: helpers like `bindings`
  // probe several paths and need "not found" to stay an error.

  // FFI libraries (koffi, ffi-napi) open Mac .dylib files at run time. When that
  // fails on Windows, hand back a library whose functions are stand-ins.
  const unavailable = (name) => new Error(`${name} is a macOS library and isn't available on Windows`);
  const ffiFn = (name) => {
    const fn = function () { return undefined; };
    fn.async = (...args) => { const cb = args[args.length - 1]; if (typeof cb === 'function') setImmediate(() => cb(unavailable(name))); };
    return fn;
  };
  const stubLib = (file) => {
    const name = path.basename(String(file));
    stubbed.push(name);
    try { process.emitWarning(`macrun: ${name} is a macOS library; its feature is turned off on Windows`); } catch (_e) {}
    return new Proxy({}, {
      get(t, k) {
        if (k === 'then') return undefined;
        if (k === 'func' || k === 'stdcall' || k === 'cdecl' || k === 'fastcall' || k === 'thiscall') return () => ffiFn(name);
        if (k === 'symbol') return () => undefined;
        if (k === 'unload') return () => {};
        return ffiFn(`${name}.${String(k)}`);
      },
    });
  };
  const wrapped = new WeakMap();
  const wrapFfi = (request, exp) => {
    if (!exp || (typeof exp !== 'object' && typeof exp !== 'function') || wrapped.has(exp)) return wrapped.get(exp) || exp;
    let out = exp;
    if (request === 'koffi' && typeof exp.load === 'function') {
      const load = exp.load;
      out = new Proxy(exp, { get: (t, k) => (k === 'load' ? function (file, ...rest) { try { return load.call(t, file, ...rest); } catch (e) { return stubLib(file); } } : Reflect.get(t, k)) });
    } else if ((request === 'ffi-napi' || request === 'ffi' || request === '@saleae/ffi') && typeof exp.Library === 'function') {
      const Library = exp.Library;
      const Safe = function (file, defs, lib) {
        try { return new Library(file, defs, lib); } catch (e) {
          stubLib(file);
          const o = {}; for (const k of Object.keys(defs || {})) o[k] = ffiFn(`${path.basename(String(file))}.${k}`); return o;
        }
      };
      out = new Proxy(exp, { get: (t, k) => (k === 'Library' ? Safe : Reflect.get(t, k)) });
    }
    wrapped.set(exp, out);
    return out;
  };
  const origLoad = Module._load;
  Module._load = function (request) {
    const exp = origLoad.apply(this, arguments);
    return request === 'koffi' || request === 'ffi-napi' || request === 'ffi' || request === '@saleae/ffi' ? wrapFfi(request, exp) : exp;
  };
  Module.__macrunStubs = stubbed;
}

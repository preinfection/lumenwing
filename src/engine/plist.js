'use strict';
// Info.plist reader: XML plists (small hand parser) and binary plists (bplist-parser).
const fs = require('fs');
const bplist = require('bplist-parser');

function decode(s) {
  return s
    .replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&quot;/g, '"').replace(/&apos;/g, "'")
    .replace(/&#x([0-9a-f]+);/gi, (_, h) => String.fromCodePoint(parseInt(h, 16)))
    .replace(/&#(\d+);/g, (_, d) => String.fromCodePoint(+d))
    .replace(/&amp;/g, '&');
}

function parseXml(text) {
  // Tokenise tags and text; build values recursively.
  const re = /<(\/?)([a-zA-Z]+)([^>]*?)(\/?)>|([^<]+)/g;
  const toks = [];
  let m;
  text = text.replace(/<\?[\s\S]*?\?>/g, '').replace(/<!DOCTYPE[\s\S]*?>/g, '').replace(/<!--[\s\S]*?-->/g, '');
  while ((m = re.exec(text))) {
    if (m[5] !== undefined) { if (m[5].trim() || toks.length) toks.push({ t: 'text', v: m[5] }); continue; }
    toks.push({ t: m[1] ? 'close' : m[4] ? 'empty' : 'open', name: m[2] });
  }
  let i = 0;
  const skipText = () => { while (i < toks.length && toks[i].t === 'text' && !toks[i].v.trim()) i++; };
  function readText(name) {
    let s = '';
    while (i < toks.length && !(toks[i].t === 'close' && toks[i].name === name)) { if (toks[i].t === 'text') s += toks[i].v; i++; }
    i++;
    return decode(s);
  }
  function value() {
    skipText();
    const tk = toks[i++];
    if (!tk) return undefined;
    if (tk.t === 'empty') {
      if (tk.name === 'true') return true;
      if (tk.name === 'false') return false;
      if (tk.name === 'dict') return {};
      if (tk.name === 'array') return [];
      return tk.name === 'string' ? '' : null;
    }
    switch (tk.name) {
      case 'plist': { const v = value(); skipText(); if (toks[i] && toks[i].t === 'close') i++; return v; }
      case 'dict': {
        const o = {};
        for (;;) {
          skipText();
          const k = toks[i];
          if (!k || (k.t === 'close' && k.name === 'dict')) { i++; return o; }
          i++;
          const key = readText('key');
          o[key] = value();
        }
      }
      case 'array': {
        const a = [];
        for (;;) {
          skipText();
          const k = toks[i];
          if (!k || (k.t === 'close' && k.name === 'array')) { i++; return a; }
          a.push(value());
        }
      }
      case 'string': return readText('string');
      case 'integer': return parseInt(readText('integer'), 10);
      case 'real': return parseFloat(readText('real'));
      case 'date': return readText('date');
      case 'data': return Buffer.from(readText('data').replace(/\s+/g, ''), 'base64');
      case 'true': readText('true'); return true;
      case 'false': readText('false'); return false;
      default: readText(tk.name); return null;
    }
  }
  return value();
}

function parse(input) {
  const buf = Buffer.isBuffer(input) ? input : fs.readFileSync(input);
  if (buf.slice(0, 6).toString('latin1') === 'bplist') {
    const r = bplist.parseBuffer(buf);
    return r && r[0];
  }
  let text = buf.toString('utf8');
  if (text.charCodeAt(0) === 0xfeff) text = text.slice(1);
  return parseXml(text);
}

function read(file) {
  try { return parse(file); } catch { return null; }
}

module.exports = { parse, read, parseXml };

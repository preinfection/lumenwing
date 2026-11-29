'use strict';
// macrun's stand-in for macOS `osascript`, for Mac Electron apps on Windows.
//
// An original interpreter for the everyday subset of AppleScript that apps
// send through `osascript -e ...`: tell blocks, variables, lists/records,
// if/repeat/try, and the common commands, carried out with Windows features:
//   Spotify / Music       -> Windows media session controls (SMTC), media keys
//   display notification  -> Windows toast
//   display dialog/alert  -> a small Windows dialog
//   the clipboard         -> Windows clipboard
//   open location         -> default browser / URL handler
//   keystroke / key code  -> SendKeys (Command maps to Ctrl)
//   do shell script       -> bash in WSL (or Git Bash, or cmd)
// Results print the way osascript prints them (-s h human / -s s source form),
// errors as "execution error: <message> (<number>)" with exit code 1.
//
// Runs on the app's own Electron in Node mode (ELECTRON_RUN_AS_NODE), which can
// be as old as Node 5: strict mode, no destructuring, default or rest params.
//
// Environment:
//   LUMENWING_APP_NAME          name used as the default notification title
//   LUMENWING_OSASCRIPT_DRYRUN  1 = print the Windows actions instead of doing them
//   LUMENWING_OSASCRIPT_LOG     file to append each action to (for diagnostics)
//   LUMENWING_OSASCRIPT_SHELL   wsl | bash | cmd  (do shell script; default: auto)

const cp = require('child_process');
const fs = require('fs');
const path = require('path');
const os = require('os');

const DRY = !!process.env.LUMENWING_OSASCRIPT_DRYRUN;
const bufFrom = (s, enc) => (Buffer.from && Buffer.from !== Uint8Array.from ? Buffer.from(s, enc) : new Buffer(s, enc));
const has = (arr, x) => arr.indexOf(x) !== -1;

/* ------------------------------------------------------------------ values */

class ASError extends Error {
  constructor(message, number, from) {
    super(message);
    this.message = message;
    this.number = number === undefined ? -2700 : number;
    this.from = from;
  }
}
class Const { constructor(name) { this.name = name; } }            // enumerated constants: playing, command down...
class Record { constructor(props) { this.props = props || {}; } }   // {name:value}
class AppObj { constructor(name) { this.name = name; } }            // application "X"
class FileObj { constructor(p, alias) { this.path = p; this.alias = !!alias; } }
class AppRef { constructor(app, chain) { this.app = app; this.chain = chain; } } // lazy property of an app object
const MISSING = new Const('missing value');
const ASSCRIPT = { appleScript: true };

/* ------------------------------------------------------------------ tokens */

function tokenize(src) {
  const toks = [];
  let i = 0;
  const n = src.length;
  const push = (t, v, start, extra) => { const o = { t: t, v: v, s: start, e: i }; if (extra) Object.assign(o, extra); toks.push(o); };
  while (i < n) {
    const c = src[i];
    const start = i;
    if (c === ' ' || c === '\t' || c === '\u00a0') { i++; continue; }
    if (c === '\u00ac') { // ¬ line continuation
      i++;
      while (i < n && (src[i] === ' ' || src[i] === '\t')) i++;
      if (src[i] === '\r' && src[i + 1] === '\n') i += 2; else if (src[i] === '\n' || src[i] === '\r') i++;
      continue;
    }
    if (c === '\n' || c === '\r') { i++; if (!toks.length || toks[toks.length - 1].t !== 'nl') push('nl', null, start); continue; }
    if ((c === '-' && src[i + 1] === '-') || c === '#') { while (i < n && src[i] !== '\n' && src[i] !== '\r') i++; continue; }
    if (c === '(' && src[i + 1] === '*') {
      let depth = 0;
      while (i < n) {
        if (src[i] === '(' && src[i + 1] === '*') { depth++; i += 2; } else if (src[i] === '*' && src[i + 1] === ')') { depth--; i += 2; if (!depth) break; } else i++;
      }
      continue;
    }
    if (c === '"' || c === '\u201c') {
      i++;
      let s = '';
      while (i < n && src[i] !== '"' && src[i] !== '\u201d') {
        if (src[i] === '\\' && i + 1 < n) {
          const e = src[i + 1];
          s += e === 'n' ? '\n' : e === 't' ? '\t' : e === 'r' ? '\r' : e;
          i += 2;
        } else s += src[i++];
      }
      if (i >= n) throw syntaxErr('Expected \u201c"\u201d but found end of script.', start, i);
      i++;
      push('str', s, start);
      continue;
    }
    if (/[0-9]/.test(c) || (c === '.' && /[0-9]/.test(src[i + 1] || ''))) {
      const m = /^(\d*\.?\d+(?:[eE][+-]?\d+)?|\d+\.(?![a-zA-Z]))/.exec(src.slice(i));
      i += m[0].length;
      push('num', parseFloat(m[0]), start, { real: /[.eE]/.test(m[0]) });
      continue;
    }
    if (c === '|') {
      const end = src.indexOf('|', i + 1);
      if (end < 0) throw syntaxErr('Expected \u201c|\u201d but found end of script.', start, n);
      i = end + 1;
      push('word', src.slice(start + 1, end).toLowerCase(), start, { raw: src.slice(start + 1, end), bar: true });
      continue;
    }
    if (/[A-Za-z_]/.test(c)) {
      const m = /^[A-Za-z_][A-Za-z0-9_]*/.exec(src.slice(i));
      i += m[0].length;
      // contractions: isn't, doesn't, aren't
      if ((src[i] === "'" || src[i] === '\u2019') && src[i + 1] === 't' && /n$/i.test(m[0])) { i += 2; push('word', (m[0] + "'t").toLowerCase(), start, { raw: m[0] }); continue; }
      push('word', m[0].toLowerCase(), start, { raw: m[0] });
      continue;
    }
    if ((c === "'" || c === '\u2019') && src[i + 1] === 's' && !/[A-Za-z0-9]/.test(src[i + 2] || '')) { i += 2; push('op', "'s", start); continue; }
    const two = src.substr(i, 2);
    if (two === '<=' || two === '>=' || two === '/=') { i += 2; push('op', two === '<=' ? '\u2264' : two === '>=' ? '\u2265' : '\u2260', start); continue; }
    if ('&,{}()[]:=\u2260<>\u2264\u2265+-*/\u00f7^'.indexOf(c) !== -1) { i++; push('op', c, start); continue; }
    if (c === '\u00ab') throw syntaxErr('Raw \u00abevent\u00bb codes are not supported.', start, i + 1);
    throw syntaxErr(`Unknown token "${c}".`, start, i + 1);
  }
  push('nl', null, n);
  push('eof', null, n);
  return toks;
}

function syntaxErr(msg, s, e) { const err = new ASError(msg, -2741); err.syntax = true; err.s = s; err.e = e; return err; }

/* ------------------------------------------------------------- vocabulary */

// Multi-word terms are matched longest-first so "next track" or "player
// position" read as one term. Everything here is a public AppleScript /
// Standard Additions / app dictionary term.
const COMMANDS = [
  'display notification', 'display dialog', 'display alert', 'do shell script', 'open location', 'delay', 'beep', 'say',
  'activate', 'quit', 'launch', 'reopen', 'run', 'playpause', 'play', 'pause', 'stop', 'next track', 'previous track',
  'back track', 'fast forward', 'rewind', 'resume', 'keystroke', 'key code', 'open', 'reveal', 'get', 'count', 'log',
  'path to', 'current date', 'random number', 'round', 'ascii character', 'ascii number', 'set volume', 'error', 'exists',
];
const PROPERTIES = [
  'player state', 'player position', 'sound volume', 'current track', 'shuffling enabled', 'repeating enabled', 'shuffling',
  'repeating', 'name', 'artist', 'album artist', 'album', 'duration', 'id', 'spotify url', 'track number', 'disc number',
  'played count', 'popularity', 'artwork url', 'starred', 'running', 'frontmost', 'version', 'posix path', 'quoted form',
  'clipboard', 'length', 'class', 'contents', 'text item delimiters', 'button returned', 'text returned', 'gave up',
  'year', 'month', 'day', 'weekday', 'hours', 'minutes', 'seconds', 'time', 'time string', 'date string', 'short date string',
  'rest', 'reverse', 'bundle identifier', 'process', 'processes', 'application process', 'application processes',
  'every process', 'every application process', 'posix file', 'file', 'folder', 'alias', 'unix id', 'visible',
];
const ELEMENTS = { item: 'item', items: 'item', character: 'character', characters: 'character', word: 'word', words: 'word', paragraph: 'paragraph', paragraphs: 'paragraph', 'text item': 'text item', 'text items': 'text item', text: 'text' };
const ORDINALS = { first: 1, second: 2, third: 3, fourth: 4, fifth: 5, sixth: 6, seventh: 7, eighth: 8, ninth: 9, tenth: 10, last: -1, front: 1, back: -1, middle: 'middle', some: 'some' };
const CONSTANTS = [
  'playing', 'paused', 'stopped', 'command down', 'option down', 'control down', 'shift down', 'missing value',
  'desktop', 'desktop folder', 'documents folder', 'downloads folder', 'home folder', 'applications folder', 'music folder',
  'pictures folder', 'movies folder', 'temporary items', 'library folder', 'application support', 'user domain', 'system domain',
  'critical', 'warning', 'informational', 'stop', 'note', 'caution',
  'string', 'text', 'integer', 'real', 'number', 'list', 'record', 'boolean', 'date', 'unicode text', 'utf8 text',
  'january', 'february', 'march', 'april', 'may', 'june', 'july', 'august', 'september', 'october', 'november', 'december',
  'monday', 'tuesday', 'wednesday', 'thursday', 'friday', 'saturday', 'sunday',
];
const TEXT_CONSTANTS = { return: '\r', linefeed: '\n', tab: '\t', space: ' ', quote: '"' };
const LABELS = [
  'with title', 'subtitle', 'sound name', 'with icon', 'buttons', 'default button', 'cancel button', 'default answer',
  'giving up after', 'with hidden answer', 'without hidden answer', 'hidden answer', 'using', 'with administrator privileges',
  'without altering line endings', 'altering line endings', 'administrator privileges', 'message', 'as', 'from', 'to',
  'with prompt', 'for', 'in', 'output volume', 'output muted', 'speaking rate', 'saving to', 'waiting until completion',
];
const KEYWORDS = ['of', 'in', 'to', 'from', 'thru', 'through', 'by', 'with', 'without', 'using', 'given', 'as', 'and', 'or',
  'not', 'is', "isn't", 'then', 'else', 'end', 'if', 'tell', 'repeat', 'times', 'while', 'until', 'try', 'on', 'error',
  'set', 'copy', 'contains', 'contain', 'does', "doesn't", 'equal', 'equals', 'greater', 'less', 'than', 'starts', 'begins',
  'ends', 'mod', 'div', 'whose', 'where', 'exit', 'considering', 'ignoring', 'comes', 'before', 'after', 'into', 'returning'];

function phraseTable(list) {
  const t = {};
  for (const p of list) { const w = p.split(' '); (t[w[0]] = t[w[0]] || []).push(w); }
  for (const k of Object.keys(t)) t[k].sort((a, b) => b.length - a.length);
  return t;
}
const T_CMD = phraseTable(COMMANDS);
const T_PROP = phraseTable(PROPERTIES);
const T_CONST = phraseTable(CONSTANTS);
const T_LABEL = phraseTable(LABELS);
const T_ELEM = phraseTable(Object.keys(ELEMENTS));
const singular = (w) => (/ss$/.test(w) ? w : w.replace(/sses$/, 'ss').replace(/s$/, ''));

/* ------------------------------------------------------------------ parser */

class Parser {
  constructor(src) { this.src = src; this.toks = tokenize(src); this.i = 0; }
  peek(k) { return this.toks[this.i + (k || 0)]; }
  next() { return this.toks[this.i++]; }
  isWord(w, k) { const t = this.peek(k); return t.t === 'word' && !t.bar && t.v === w; }
  isOp(o, k) { const t = this.peek(k); return t.t === 'op' && t.v === o; }
  eatWord(w) { if (this.isWord(w)) { this.i++; return true; } return false; }
  eatOp(o) { if (this.isOp(o)) { this.i++; return true; } return false; }
  eatWords(ws) { // eat a sequence of words if all present
    for (let k = 0; k < ws.length; k++) if (!this.isWord(ws[k], k)) return false;
    this.i += ws.length;
    return true;
  }
  expectWord(w) { if (!this.eatWord(w)) this.fail(`Expected \u201c${w}\u201d`); }
  expectOp(o) { if (!this.eatOp(o)) this.fail(`Expected \u201c${o}\u201d`); }
  fail(what) {
    const t = this.peek();
    const found = t.t === 'eof' ? 'end of script' : t.t === 'nl' ? 'end of line' : t.t === 'str' ? 'string constant' : t.t === 'num' ? 'number' : t.t === 'op' ? `\u201c${t.v}\u201d` : `identifier`;
    throw syntaxErr(`${what} but found ${found}.`, t.s, t.e);
  }
  // longest phrase from table at the current position (skips a leading "the")
  matchPhrase(table, k) {
    k = k || 0;
    const t = this.peek(k);
    if (t.t !== 'word' || t.bar || !table[t.v]) return null;
    for (const words of table[t.v]) {
      let ok = true;
      for (let j = 0; j < words.length; j++) { const u = this.peek(k + j); if (u.t !== 'word' || u.bar || u.v !== words[j]) { ok = false; break; } }
      if (ok) return words;
    }
    return null;
  }
  skipNl() { while (this.peek().t === 'nl') this.i++; }
  endOfStatement() { const t = this.peek(); return t.t === 'nl' || t.t === 'eof'; }
  endStmt() { if (!this.endOfStatement()) this.fail('Expected end of line'); this.skipNl(); }

  parseProgram() {
    this.skipNl();
    const body = this.parseBlock([]);
    if (this.peek().t !== 'eof') this.fail('Expected end of script');
    return body;
  }
  // statements until one of the given closing words starts a line
  parseBlock(closers) {
    const out = [];
    this.skipNl();
    while (this.peek().t !== 'eof') {
      const t = this.peek();
      if (t.t === 'word' && has(closers, t.v)) break;
      if (closers.length && this.isWord('on') && this.isWord('error', 1) && has(closers, 'on error')) break;
      out.push(this.parseStatement());
      this.endStmt();
    }
    return out;
  }
  closeBlock(word) {
    this.expectWord('end');
    if (!this.eatWord(word) && word === 'if' && this.peek().t === 'word' && !this.endOfStatement()) this.fail(`Expected \u201cend ${word}\u201d`);
  }

  parseStatement() {
    const t = this.peek();
    const s = t.s;
    const node = this.parseStatementInner();
    if (node && node.s === undefined) { node.s = s; node.e = this.peek(-1).e; }
    return node;
  }
  parseStatementInner() {
    if (this.eatWord('tell')) {
      const target = this.parseExpr();
      if (this.eatWord('to')) return { k: 'tell', target: target, body: [this.parseStatement()] };
      this.endStmt();
      const body = this.parseBlock(['end']);
      this.closeBlock('tell');
      return { k: 'tell', target: target, body: body };
    }
    if (this.eatWord('if')) {
      const cond = this.parseExpr();
      this.eatWord('then');
      if (!this.endOfStatement()) {
        const st = this.parseStatement();
        let els = null;
        if (this.eatWord('else')) els = [this.parseStatement()];
        return { k: 'if', arms: [[cond, [st]]], els: els };
      }
      this.endStmt();
      const arms = [[cond, this.parseBlock(['else', 'end'])]];
      let els = null;
      while (this.eatWord('else')) {
        if (this.eatWord('if')) {
          const c = this.parseExpr();
          this.eatWord('then');
          this.endStmt();
          arms.push([c, this.parseBlock(['else', 'end'])]);
        } else {
          this.endStmt();
          els = this.parseBlock(['end']);
          break;
        }
      }
      this.closeBlock('if');
      return { k: 'if', arms: arms, els: els };
    }
    if (this.eatWord('repeat')) {
      let loop;
      if (this.endOfStatement()) loop = { kind: 'forever' };
      else if (this.eatWord('while')) loop = { kind: 'while', cond: this.parseExpr() };
      else if (this.eatWord('until')) loop = { kind: 'until', cond: this.parseExpr() };
      else if (this.eatWord('with')) {
        const v = this.next();
        if (v.t !== 'word') this.fail('Expected variable name');
        if (this.eatWord('in')) loop = { kind: 'in', v: v.v, list: this.parseExpr() };
        else {
          this.expectWord('from');
          const from = this.parseExpr();
          this.expectWord('to');
          const to = this.parseExpr();
          const by = this.eatWord('by') ? this.parseExpr() : null;
          loop = { kind: 'range', v: v.v, from: from, to: to, by: by };
        }
      } else {
        loop = { kind: 'times', count: this.parseExpr() };
        this.expectWord('times');
      }
      this.endStmt();
      const body = this.parseBlock(['end']);
      this.closeBlock('repeat');
      return { k: 'repeat', loop: loop, body: body };
    }
    if (this.eatWord('try')) {
      this.endStmt();
      const body = this.parseBlock(['end', 'on error']);
      let handler = null, msgVar = null, numVar = null;
      if (this.isWord('on') && this.isWord('error', 1)) {
        this.i += 2;
        while (!this.endOfStatement()) {
          if (this.eatWord('number')) { numVar = this.next().v; continue; }
          if (this.eatWords(['partial', 'result']) || this.eatWord('from') || this.eatWord('to')) { this.next(); continue; }
          const w = this.next();
          if (w.t === 'word') msgVar = w.v;
        }
        this.endStmt();
        handler = this.parseBlock(['end']);
      }
      this.expectWord('end');
      this.eatWord('try') || this.eatWord('error');
      return { k: 'try', body: body, handler: handler, msgVar: msgVar, numVar: numVar };
    }
    if (this.isWord('on') || (this.isWord('to') && this.peek(1).t === 'word')) {
      this.next();
      const name = this.next();
      if (name.t !== 'word') this.fail('Expected handler name');
      const params = [];
      if (name.v === 'run' && !this.isOp('(')) {
        if (this.eatOp('{')) { while (!this.eatOp('}')) { params.push(this.next().v); this.eatOp(','); } } else if (!this.endOfStatement()) params.push(this.next().v);
      } else if (this.eatOp('(')) {
        while (!this.eatOp(')')) { const p = this.next(); if (p.t !== 'word') this.fail('Expected parameter name'); params.push(p.v); this.eatOp(','); }
      }
      this.endStmt();
      const body = this.parseBlock(['end']);
      this.expectWord('end');
      this.eatWord(name.v);
      return { k: 'handler', name: name.v, params: params, body: body };
    }
    if (this.eatWord('property') || (this.isWord('global') || this.isWord('local'))) {
      if (this.peek(-1).v === 'property') {
        const name = this.next().v;
        this.expectOp(':');
        return { k: 'property', name: name, value: this.parseExpr() };
      }
      this.next();
      const names = [this.next().v];
      while (this.eatOp(',')) names.push(this.next().v);
      return { k: 'declare', names: names };
    }
    if (this.isWord('set') && !this.isWord('volume', 1)) { // "set volume ..." is a command
      this.next();
      const target = this.parseExpr({ stopTo: true });
      this.expectWord('to');
      return { k: 'set', target: target, value: this.parseExpr() };
    }
    if (this.isWord('copy')) {
      this.next();
      const value = this.parseExpr({ stopTo: true });
      this.expectWord('to');
      return { k: 'set', target: this.parseExpr(), value: value };
    }
    if (this.eatWord('return')) return { k: 'return', value: this.endOfStatement() ? null : this.parseExpr() };
    if (this.eatWord('exit')) { this.eatWord('repeat'); return { k: 'exit' }; }
    if (this.isWord('error') && (this.peek(1).t === 'str' || this.endOfStatement())) {
      this.next();
      const msg = this.endOfStatement() || this.isWord('number') ? null : this.parseExpr();
      const num = this.eatWord('number') ? this.parseExpr() : null;
      return { k: 'error', msg: msg, num: num };
    }
    if (this.isWord('considering') || this.isWord('ignoring') || this.isWord('with') && this.isWord('timeout', 1) || this.isWord('using') && this.isWord('terms', 1)) {
      // considering/ignoring/with timeout/using terms from: run the body as-is
      const kind = this.next().v;
      while (!this.endOfStatement()) this.next();
      this.endStmt();
      const body = this.parseBlock(['end']);
      this.expectWord('end');
      while (!this.endOfStatement()) this.next();
      return { k: 'block', kind: kind, body: body };
    }
    return { k: 'expr', x: this.parseExpr() };
  }

  /* --- expressions --- */
  parseExpr(ctx) { return this.parseOr(ctx || {}); }
  parseOr(ctx) {
    let l = this.parseAnd(ctx);
    while (this.eatWord('or')) l = { k: 'or', l: l, r: this.parseAnd(ctx) };
    return l;
  }
  parseAnd(ctx) {
    let l = this.parseNot(ctx);
    while (this.eatWord('and')) l = { k: 'and', l: l, r: this.parseNot(ctx) };
    return l;
  }
  parseNot(ctx) {
    if (this.eatWord('not')) return { k: 'not', e: this.parseNot(ctx) };
    return this.parseCmp(ctx);
  }
  cmpOp() {
    const W = (ws) => this.eatWords(ws);
    if (this.eatOp('=')) return '=';
    if (this.eatOp('\u2260')) return '!=';
    if (this.eatOp('\u2264')) return '<=';
    if (this.eatOp('\u2265')) return '>=';
    if (this.eatOp('<')) return '<';
    if (this.eatOp('>')) return '>';
    if (W(['is', 'not', 'equal', 'to']) || W(['is', 'not']) || W(["isn't", 'equal', 'to']) || W(["isn't"]) || W(['does', 'not', 'equal']) || W(["doesn't", 'equal'])) {
      if (this.eatWord('in') || W(['contained', 'by'])) return '!in';
      return '!=';
    }
    if (W(['is', 'less', 'than', 'or', 'equal', 'to'])) return '<=';
    if (W(['is', 'greater', 'than', 'or', 'equal', 'to'])) return '>=';
    if (W(['is', 'less', 'than']) || W(['comes', 'before'])) return '<';
    if (W(['is', 'greater', 'than']) || W(['comes', 'after'])) return '>';
    if (W(['is', 'equal', 'to']) || W(['equals'])) return '=';
    if (W(['is', 'in']) || W(['is', 'contained', 'by'])) return 'in';
    if (W(['does', 'not', 'contain']) || W(["doesn't", 'contain'])) return '!contains';
    if (W(['contains']) || W(['contain'])) return 'contains';
    if (W(['starts', 'with']) || W(['begins', 'with']) || W(['start', 'with']) || W(['begin', 'with'])) return 'starts';
    if (W(['ends', 'with']) || W(['end', 'with'])) return 'ends';
    if (W(['is'])) return '=';
    return null;
  }
  parseCmp(ctx) {
    const l = this.parseConcat(ctx);
    const op = this.cmpOp();
    if (!op) return l;
    return { k: 'cmp', op: op, l: l, r: this.parseConcat(ctx) };
  }
  parseConcat(ctx) {
    let l = this.parseAdd(ctx);
    while (this.eatOp('&')) l = { k: 'bin', op: '&', l: l, r: this.parseAdd(ctx) };
    return l;
  }
  parseAdd(ctx) {
    let l = this.parseMul(ctx);
    for (;;) {
      if (this.eatOp('+')) l = { k: 'bin', op: '+', l: l, r: this.parseMul(ctx) };
      else if (this.isOp('-')) { this.next(); l = { k: 'bin', op: '-', l: l, r: this.parseMul(ctx) }; } else return l;
    }
  }
  parseMul(ctx) {
    let l = this.parsePow(ctx);
    for (;;) {
      if (this.eatOp('*')) l = { k: 'bin', op: '*', l: l, r: this.parsePow(ctx) };
      else if (this.eatOp('/') || this.eatOp('\u00f7')) l = { k: 'bin', op: '/', l: l, r: this.parsePow(ctx) };
      else if (this.eatWord('div')) l = { k: 'bin', op: 'div', l: l, r: this.parsePow(ctx) };
      else if (this.eatWord('mod')) l = { k: 'bin', op: 'mod', l: l, r: this.parsePow(ctx) };
      else return l;
    }
  }
  parsePow(ctx) {
    const l = this.parseUnary(ctx);
    if (this.eatOp('^')) return { k: 'bin', op: '^', l: l, r: this.parsePow(ctx) };
    return l;
  }
  parseUnary(ctx) {
    if (this.eatOp('-')) return { k: 'neg', e: this.parseUnary(ctx) };
    if (this.eatOp('+')) return this.parseUnary(ctx);
    let e = this.parseRef(ctx);
    while (this.isWord('as') && !ctx.noAs) {
      this.next();
      const ty = this.parseTypeName();
      e = { k: 'as', e: e, type: ty };
    }
    return e;
  }
  parseTypeName() {
    const p = this.matchPhrase(T_CONST) || this.matchPhrase(T_PROP);
    if (p) { this.i += p.length; return p.join(' '); }
    const t = this.next();
    if (t.t !== 'word') this.fail('Expected class name');
    return t.v;
  }
  // term ('of' term)* and possessives: x's y == y of x
  parseRef(ctx) {
    const terms = [this.parseTerm(ctx)];
    for (;;) {
      if ((this.isWord('of') || (this.isWord('in') && ctx.inAsOf)) && !ctx.noOf) { this.next(); terms.push(this.parseTerm(ctx)); continue; }
      if (this.eatOp("'s")) { terms.unshift(this.parseTerm(ctx)); continue; }
      break;
    }
    if (terms.length === 1) return terms[0];
    return { k: 'ref', terms: terms }; // terms[0] of terms[1] of ...
  }
  parseTerm(ctx) {
    this.eatWord('the');
    const t = this.peek();
    if (t.t === 'num') { this.next(); return { k: 'lit', v: t.v, real: t.real }; }
    if (t.t === 'str') { this.next(); return { k: 'lit', v: t.v }; }
    if (this.eatOp('(')) { const e = this.parseExpr(); this.expectOp(')'); return e; }
    if (this.eatOp('{')) return this.parseListOrRecord();
    if (t.t !== 'word') this.fail('Expected expression');
    if (t.bar) { this.next(); return { k: 'var', name: t.v, s: t.s, e: t.e }; }
    const w = t.v;
    if (w === 'true' || w === 'false') { this.next(); return { k: 'lit', v: w === 'true' }; }
    if (w === 'it' || w === 'me' || w === 'my' || w === 'its') { this.next(); return w === 'my' || w === 'its' ? this.parseTerm(ctx) : { k: 'it' }; }
    if ((w === 'application' || w === 'app') && this.isWord('process', 1) && this.peek(2).t === 'str') { this.next(); this.next(); return { k: 'process', name: this.parseTermNoOf() }; }
    if (w === 'application' || w === 'app') { this.next(); this.eatWord('id'); return { k: 'app', name: this.parseTermNoOf() }; }
    if (w === 'applescript') { this.next(); return { k: 'lit', v: ASSCRIPT }; }
    if (TEXT_CONSTANTS[w] !== undefined && !this.matchPhrase(T_CMD)) { this.next(); return { k: 'lit', v: TEXT_CONSTANTS[w] }; }
    if (w === 'pi') { this.next(); return { k: 'lit', v: Math.PI, real: true }; }
    if (w === 'every') {
      this.next();
      const el = this.matchPhrase(T_ELEM) || this.matchPhrase(T_PROP);
      if (el) { this.i += el.length; return { k: 'every', what: ELEMENTS[el.join(' ')] || singular(el.join(' ')) }; }
      return { k: 'every', what: singular(this.next().v) };
    }
    if (w === 'process' && this.peek(1).t === 'str') { this.next(); return { k: 'process', name: this.parseTermNoOf() }; }
    if ((w === 'file' || w === 'folder' || w === 'alias' || (w === 'posix' && this.isWord('file', 1))) && (this.peek(1).t === 'str' || this.peek(2).t === 'str')) {
      const posix = w === 'posix';
      this.next(); if (posix) this.next();
      return { k: 'file', posix: posix, alias: w === 'alias', p: this.parseTermNoOf() };
    }
    // ordinal / element access: item 2, first item, last word, items 1 thru 3, text 1 thru 5
    if (ORDINALS[w] !== undefined) {
      const el = this.matchPhrase(T_ELEM, 1);
      if (el) { this.next(); this.i += el.length; return { k: 'elem', el: ELEMENTS[el.join(' ')], idx: { k: 'lit', v: ORDINALS[w] } }; }
    }
    const longProp = this.matchPhrase(T_PROP);
    const el0 = this.matchPhrase(T_ELEM);
    // a longer property phrase wins: "text item delimiters" is not "text item"
    const el = el0 && !(longProp && longProp.length > el0.length) ? el0 : null;
    // plural element before "of"/"in": words of s == every word of s
    if (el && /s$/.test(el[el.length - 1]) && (this.isWord('of', el.length) || this.isWord('in', el.length))) { this.i += el.length; return { k: 'every', what: ELEMENTS[el.join(' ')] }; }
    if (el && (this.peek(el.length).t === 'num' || this.isOp('-', el.length) || (this.peek(el.length).t === 'word' && !this.isWord('of', el.length) && !this.isWord('in', el.length) && !has(KEYWORDS, this.peek(el.length).v) && /s$/.test(el[el.length - 1]) === false && !this.matchPhrase(T_LABEL, el.length)))) {
      this.i += el.length;
      const idx = this.parseUnary({ noOf: true, noAs: true });
      let to = null;
      if (this.eatWord('thru') || this.eatWord('through')) to = this.parseUnary({ noOf: true, noAs: true });
      return { k: 'elem', el: ELEMENTS[el.join(' ')], idx: idx, to: to };
    }
    // commands (also usable as expressions: set x to do shell script "...")
    const cmd = this.matchPhrase(T_CMD);
    const prop = this.matchPhrase(T_PROP);
    const cons = this.matchPhrase(T_CONST);
    if (cmd && (!prop || cmd.length >= prop.length) && !(cons && cons.length > cmd.length)) return this.parseCommand(cmd);
    // handler call: name(args)
    if (this.isOp('(', 1) && !prop) {
      this.next(); this.next();
      const args = [];
      while (!this.eatOp(')')) { args.push(this.parseExpr()); this.eatOp(','); }
      return { k: 'call', name: w, args: args };
    }
    if (cons && (!prop || cons.length > prop.length)) { this.i += cons.length; return { k: 'const', name: cons.join(' ') }; }
    if (prop) { this.i += prop.length; return { k: 'prop', name: prop.join(' '), s: t.s, e: this.peek(-1).e }; }
    this.next();
    return { k: 'var', name: w, s: t.s, e: t.e };
  }
  parseTermNoOf() { return this.parseUnary({ noOf: true, noAs: true }); }
  parseListOrRecord() {
    // after '{'
    if (this.eatOp('}')) return { k: 'list', items: [] };
    // record if "word(s) :" comes first
    let j = 0;
    while (this.peek(j).t === 'word') j++;
    if (j > 0 && this.isOp(':', j)) {
      const props = [];
      do {
        const words = [];
        while (this.peek().t === 'word') words.push(this.next().v);
        this.expectOp(':');
        props.push([words.join(' '), this.parseExpr()]);
      } while (this.eatOp(','));
      this.expectOp('}');
      return { k: 'record', props: props };
    }
    const items = [];
    do { this.skipNl(); items.push(this.parseExpr()); this.skipNl(); } while (this.eatOp(','));
    this.expectOp('}');
    return { k: 'list', items: items };
  }
  parseCommand(words) {
    const name = words.join(' ');
    this.i += words.length;
    const node = { k: 'cmd', name: name, direct: null, params: {} };
    if (name === 'play' && this.isWord('track') && this.peek(1).t === 'str') this.next(); // play track "spotify:..."
    const toIsLabel = name === 'set volume' || name === 'random number';
    const atLabel = () => {
      if (this.endOfStatement() || this.isOp(')') || this.isOp('}') || this.isOp(',')) return true;
      const t = this.peek();
      if (t.t === 'word' && (t.v === 'then' || t.v === 'else' || t.v === 'and' || t.v === 'or' || t.v === 'to')) return true;
      if (this.isWord('with') || this.isWord('without')) return true;
      const lab = this.matchPhrase(T_LABEL);
      return !!lab && !(name === 'count' && lab[0] === 'in') && !(lab[0] === 'as' && name !== 'display alert' && name !== 'say');
    };
    if (!atLabel() || name === 'path to') {
      if (!(name === 'path to' && this.endOfStatement())) {
        if (name === 'count' && this.eatWord('of')) { /* count of x */ }
        node.direct = this.parseExpr({ noAs: name !== 'get' });
      }
    }
    for (;;) {
      if (this.endOfStatement()) break;
      if (this.eatWord('with') || this.eatWord('without')) {
        const val = this.peek(-1).v === 'with';
        // with title "x" / with administrator privileges / with icon note
        const lab = this.matchPhrase(T_LABEL);
        const words2 = lab || [this.peek().v];
        this.i += words2.length;
        let label = words2.join(' ').replace(/^with /, '');
        if (label === 'title' || label === 'icon' || label === 'prompt') { node.params[label] = this.parseExpr({ noAs: true }); continue; }
        // boolean flags, possibly several: with a and b
        node.params[label] = { k: 'lit', v: val };
        while (this.eatWord('and')) { const w2 = this.matchPhrase(T_LABEL) || [this.peek().v]; this.i += w2.length; node.params[w2.join(' ')] = { k: 'lit', v: val }; }
        continue;
      }
      const lab = this.matchPhrase(T_LABEL);
      if (!lab) break;
      if (lab[0] === 'to' && !toIsLabel) break;
      this.i += lab.length;
      node.params[lab.join(' ')] = this.parseExpr({ noAs: true });
    }
    return node;
  }
}

/* ------------------------------------------------------------- formatting */

function fmtNumber(v, real) {
  if (!isFinite(v)) return v > 0 ? '1.0E+308' : '-1.0E+308';
  if (Number.isInteger(v) && !real) return String(v);
  if (Number.isInteger(v) && Math.abs(v) < 1e15) return v.toFixed(1);
  if (Math.abs(v) >= 1e4 && Math.abs(v) < 1e15 && Number.isInteger(v)) return String(v);
  const s = String(v);
  if (/e/.test(s)) { const m = /^(-?[\d.]+)e([+-])(\d+)$/.exec(s); if (m) return `${m[1].indexOf('.') < 0 ? m[1] + '.0' : m[1]}E${m[2]}${m[3]}`; }
  return s;
}
const MONTHS = ['January', 'February', 'March', 'April', 'May', 'June', 'July', 'August', 'September', 'October', 'November', 'December'];
const DAYS = ['Sunday', 'Monday', 'Tuesday', 'Wednesday', 'Thursday', 'Friday', 'Saturday'];
function timeString(d) {
  const h = d.getHours() % 12 || 12;
  const two = (x) => (x < 10 ? '0' : '') + x;
  return `${h}:${two(d.getMinutes())}:${two(d.getSeconds())} ${d.getHours() < 12 ? 'AM' : 'PM'}`;
}
function dateString(d) { return `${DAYS[d.getDay()]}, ${MONTHS[d.getMonth()]} ${d.getDate()}, ${d.getFullYear()}`; }

function format(v, source, nested) {
  if (v === undefined) return '';
  if (v === null || v === MISSING) return 'missing value';
  if (typeof v === 'string') return source || nested && source ? `"${v.replace(/\\/g, '\\\\').replace(/"/g, '\\"')}"` : v;
  if (typeof v === 'number') return fmtNumber(v, false);
  if (v instanceof Real) return fmtNumber(v.v, true);
  if (typeof v === 'boolean') return String(v);
  if (Array.isArray(v)) {
    const inner = v.map((x) => format(x, source, true));
    return source ? `{${inner.join(', ')}}` : inner.join(', ');
  }
  if (v instanceof Record) {
    const inner = Object.keys(v.props).map((k) => `${k}:${format(v.props[k], source, true)}`);
    return source ? `{${inner.join(', ')}}` : inner.join(', ');
  }
  if (v instanceof Const) return v.name;
  if (v instanceof AppObj) return `application "${v.name}"`;
  if (v instanceof FileObj) return `${v.alias ? 'alias' : 'file'} "${v.path}"`;
  if (v instanceof Date) return source ? `date "${dateString(v)} at ${timeString(v)}"` : `${dateString(v)} at ${timeString(v)}`;
  if (v === ASSCRIPT) return 'AppleScript';
  if (v instanceof AppRef) return format(v.app.get(v.chain), source, nested);
  return String(v);
}
// reals that hold whole numbers still print as "2.0"
class Real { constructor(v) { this.v = v; } }
const num = (v) => (v instanceof Real ? v.v : v);
const mkReal = (v) => (Number.isInteger(v) ? new Real(v) : v);

/* ----------------------------------------------------------- Windows side */

function logAction(line) {
  if (process.env.LUMENWING_OSASCRIPT_LOG) { try { fs.appendFileSync(process.env.LUMENWING_OSASCRIPT_LOG, line + '\n'); } catch (_e) {} }
  if (DRY) process.stderr.write(`[dry] ${line}\n`);
}

function powershell(script, opts) {
  opts = opts || {};
  const full = "$ErrorActionPreference='Stop'; [Console]::OutputEncoding=[Text.Encoding]::UTF8; " + script;
  const r = cp.spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-ExecutionPolicy', 'Bypass', '-EncodedCommand', bufFrom(full, 'utf16le').toString('base64')], {
    encoding: 'utf8', windowsHide: true, env: Object.assign({}, process.env, opts.env || {}), input: opts.input, timeout: opts.timeout || 60000,
  });
  if (r.error) throw new ASError(`Windows helper failed: ${r.error.message}`, -2700);
  if (r.status !== 0 && !opts.allowFail) {
    let err = String(r.stderr || '');
    // -EncodedCommand reports errors as CLIXML
    const xml = err.match(/<S S="Error">[^<]*<\/S>/g);
    if (xml) err = xml.map((x) => x.replace(/<[^>]+>/g, '')).join('').replace(/_x000D__x000A_/g, '\n').replace(/&lt;/g, '<').replace(/&gt;/g, '>').replace(/&amp;/g, '&');
    throw new ASError(err.split(/\r?\n/).map((l) => l.trim()).filter(Boolean)[0] || 'Windows helper failed.', -2700);
  }
  return String(r.stdout || '').replace(/\r?\n$/, '');
}

// Windows media session (SMTC) for one app, chosen by its AppUserModelId.
const MEDIA_PS = String.raw`
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation` + '`' + String.raw`1' })[0]
function Await($op, [Type]$type) { $t = $asTask.MakeGenericMethod($type).Invoke($null, @($op)); $null = $t.Wait(-1); $t.Result }
$null = [Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager, Windows.Media.Control, ContentType = WindowsRuntime]
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$s = $null
foreach ($x in $mgr.GetSessions()) { if ($x.SourceAppUserModelId -match $env:LUMENWING_MEDIA_APP) { $s = $x; break } }
if (-not $s) { 'NOSESSION'; exit 0 }
$v = $env:LUMENWING_MEDIA_VALUE
switch ($env:LUMENWING_MEDIA_ACTION) {
  'playpause' { $ok = Await ($s.TryTogglePlayPauseAsync()) ([bool]) }
  'play'      { $ok = Await ($s.TryPlayAsync()) ([bool]) }
  'pause'     { $ok = Await ($s.TryPauseAsync()) ([bool]) }
  'stop'      { $ok = Await ($s.TryStopAsync()) ([bool]) }
  'next'      { $ok = Await ($s.TrySkipNextAsync()) ([bool]) }
  'previous'  { $ok = Await ($s.TrySkipPreviousAsync()) ([bool]) }
  'rewind'    { $ok = Await ($s.TryRewindAsync()) ([bool]) }
  'fastforward' { $ok = Await ($s.TryFastForwardAsync()) ([bool]) }
  'position'  { $ok = Await ($s.TryChangePlaybackPositionAsync([long]([double]$v * 10000000))) ([bool]) }
  'shuffle'   { $ok = Await ($s.TryChangeShuffleActiveAsync($v -eq 'true')) ([bool]) }
  'repeat'    { $ok = Await ($s.TryChangeAutoRepeatModeAsync($(if ($v -eq 'true') { 'List' } else { 'None' }))) ([bool]) }
  'info' {
    $p = $s.GetPlaybackInfo(); $tl = $s.GetTimelineProperties()
    $m = Await ($s.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
    $pos = $tl.Position.TotalSeconds
    if ("$($p.PlaybackStatus)" -eq 'Playing') { $pos += ([DateTimeOffset]::Now - $tl.LastUpdatedTime).TotalSeconds }
    [pscustomobject]@{ status = "$($p.PlaybackStatus)"; shuffle = $p.IsShuffleActive; repeat = "$($p.AutoRepeatMode)"; position = $pos; duration = ($tl.EndTime - $tl.StartTime).TotalSeconds; title = $m.Title; artist = $m.Artist; album = $m.AlbumTitle; albumArtist = $m.AlbumArtist; track = $m.TrackNumber; app = $s.SourceAppUserModelId } | ConvertTo-Json -Compress
    exit 0
  }
}
if ($ok) { 'OK' } else { 'REFUSED' }
`;

// Windows process name(s) and media-session id for an app name a Mac script uses.
const APPS = {
  spotify: { exe: ['Spotify'], media: 'Spotify', uri: 'spotify:' },
  music: { exe: ['AppleMusic', 'iTunes'], media: 'AppleMusic|AppleInc\\.|iTunes|ZuneMusic|Microsoft\\.Media' },
  itunes: { exe: ['iTunes', 'AppleMusic'], media: 'iTunes|AppleMusic|AppleInc\\.' },
  'google chrome': { exe: ['chrome'] }, safari: { exe: ['msedge'] }, firefox: { exe: ['firefox'] },
  finder: { exe: ['explorer'], always: true }, 'system events': { exe: [], always: true },
  terminal: { exe: ['WindowsTerminal', 'cmd'] }, 'visual studio code': { exe: ['Code'] }, slack: { exe: ['slack'] },
  discord: { exe: ['Discord'] }, mail: { exe: ['olk', 'OUTLOOK'] }, 'microsoft teams': { exe: ['ms-teams', 'Teams'] },
};
const appInfo = (name) => APPS[String(name).toLowerCase()] || { exe: [String(name).replace(/\.app$/i, '').replace(/\s+/g, '')] };

let processCache = null;
function processList() {
  if (processCache) return processCache;
  if (DRY && process.env.LUMENWING_OSASCRIPT_PROCESSES !== undefined) return (processCache = process.env.LUMENWING_OSASCRIPT_PROCESSES.split(',').filter(Boolean));
  const r = cp.spawnSync('tasklist', ['/FO', 'CSV', '/NH'], { encoding: 'utf8', windowsHide: true });
  const names = {};
  String(r.stdout || '').split(/\r?\n/).forEach((l) => { const m = /^"([^"]+)"/.exec(l); if (m) names[m[1].replace(/\.exe$/i, '')] = true; });
  return (processCache = Object.keys(names));
}
function isRunning(appName) {
  const info = appInfo(appName);
  if (info.always) return true;
  const procs = processList().map((p) => p.toLowerCase());
  return info.exe.some((e) => has(procs, e.toLowerCase()));
}

const MEDIA_KEYS = { playpause: 0xB3, play: 0xB3, pause: 0xB3, next: 0xB0, previous: 0xB1, stop: 0xB2 };
function mediaKey(action) {
  logAction(`mediakey ${action}`);
  if (DRY) return;
  powershell(`Add-Type -Namespace W -Name K -MemberDefinition '[DllImport("user32.dll")] public static extern void keybd_event(byte k, byte s, uint f, System.UIntPtr e);'; [W.K]::keybd_event(${MEDIA_KEYS[action]}, 0, 1, [UIntPtr]::Zero); [W.K]::keybd_event(${MEDIA_KEYS[action]}, 0, 3, [UIntPtr]::Zero)`);
}

function media(appName, action, value) {
  const info = appInfo(appName);
  logAction(`media ${action}${value !== undefined ? ' ' + value : ''} -> ${appName}`);
  if (DRY) {
    if (action === 'info') return { status: 'Paused', shuffle: false, repeat: 'None', position: 12.5, duration: 200, title: 'Dry Run Song', artist: 'Dry Run Artist', album: 'Dry Run Album', albumArtist: '', track: 1, app: 'Spotify.exe' };
    return true;
  }
  const out = powershell(MEDIA_PS, { env: { LUMENWING_MEDIA_APP: info.media || appName, LUMENWING_MEDIA_ACTION: action, LUMENWING_MEDIA_VALUE: value === undefined ? '' : String(value) } });
  if (out === 'NOSESSION') {
    // The app is open but hasn't registered with Windows media controls yet
    // (nothing played since it started): fall back to the media keys.
    if (MEDIA_KEYS[action] && isRunning(appName)) { mediaKey(action); return true; }
    if (!isRunning(appName)) throw new ASError(`${appName} got an error: Application isn\u2019t running.`, -600);
    throw new ASError(`${appName} got an error: Can\u2019t get media controls (nothing is playing yet).`, -1728);
  }
  if (action === 'info') return JSON.parse(out);
  return out === 'OK';
}

function toast(title, subtitle, message) {
  logAction(`notification ${JSON.stringify({ title: title, subtitle: subtitle, message: message })}`);
  if (DRY) return;
  powershell(String.raw`
$null = [Windows.UI.Notifications.ToastNotificationManager, Windows.UI.Notifications, ContentType = WindowsRuntime]
$null = [Windows.Data.Xml.Dom.XmlDocument, Windows.Data.Xml.Dom.XmlDocument, ContentType = WindowsRuntime]
$e = { param($s) [Security.SecurityElement]::Escape($s) }
$lines = @($env:MR_T, $env:MR_S, $env:MR_M) | Where-Object { $_ }
$xml = '<toast><visual><binding template="ToastGeneric">' + (($lines | ForEach-Object { '<text>' + (& $e $_) + '</text>' }) -join '') + '</binding></visual></toast>'
$doc = New-Object Windows.Data.Xml.Dom.XmlDocument
$doc.LoadXml($xml)
$id = '{1AC14E77-02E7-4E5D-B744-2EB1AE5198B7}\WindowsPowerShell\v1.0\powershell.exe'
[Windows.UI.Notifications.ToastNotificationManager]::CreateToastNotifier($id).Show([Windows.UI.Notifications.ToastNotification]::new($doc))
`, { env: { MR_T: title || '', MR_S: subtitle || '', MR_M: message || '' } });
}

function dialog(opts) {
  logAction(`dialog ${JSON.stringify(opts)}`);
  if (DRY) {
    const pick = process.env.LUMENWING_OSASCRIPT_DRY_BUTTON || opts.defaultButton || opts.buttons[opts.buttons.length - 1];
    return { button: pick, text: opts.answer === null ? null : (process.env.LUMENWING_OSASCRIPT_DRY_ANSWER || opts.answer), gaveUp: false };
  }
  const out = powershell(String.raw`
Add-Type -AssemblyName System.Windows.Forms, System.Drawing
[System.Windows.Forms.Application]::EnableVisualStyles()
$o = $env:MR_DIALOG | ConvertFrom-Json
$f = New-Object Windows.Forms.Form
$f.Text = $o.title; $f.StartPosition = 'CenterScreen'; $f.FormBorderStyle = 'FixedDialog'; $f.MaximizeBox = $false; $f.MinimizeBox = $false
$f.TopMost = $true; $f.AutoSize = $true; $f.AutoSizeMode = 'GrowAndShrink'; $f.Padding = New-Object Windows.Forms.Padding 16; $f.Font = New-Object Drawing.Font('Segoe UI', 9)
$col = New-Object Windows.Forms.FlowLayoutPanel; $col.FlowDirection = 'TopDown'; $col.AutoSize = $true; $col.WrapContents = $false
if ($o.heading) { $h = New-Object Windows.Forms.Label; $h.Text = $o.heading; $h.AutoSize = $true; $h.MaximumSize = New-Object Drawing.Size(420, 0); $h.Font = New-Object Drawing.Font('Segoe UI', 10, [Drawing.FontStyle]::Bold); $h.Margin = New-Object Windows.Forms.Padding(0, 0, 0, 8); $col.Controls.Add($h) }
$l = New-Object Windows.Forms.Label; $l.Text = $o.message; $l.AutoSize = $true; $l.MaximumSize = New-Object Drawing.Size(420, 0); $col.Controls.Add($l)
$tb = $null
if ($o.answer -ne $null) { $tb = New-Object Windows.Forms.TextBox; $tb.Text = $o.answer; $tb.Width = 420; $tb.Margin = New-Object Windows.Forms.Padding(0, 10, 0, 0); if ($o.hidden) { $tb.UseSystemPasswordChar = $true }; $col.Controls.Add($tb) }
$row = New-Object Windows.Forms.FlowLayoutPanel; $row.FlowDirection = 'RightToLeft'; $row.AutoSize = $true; $row.Width = 420; $row.Margin = New-Object Windows.Forms.Padding(0, 14, 0, 0)
$script:choice = $null; $script:gaveUp = $false
$btns = @($o.buttons); [array]::Reverse($btns)
foreach ($name in $btns) {
  $b = New-Object Windows.Forms.Button; $b.Text = $name; $b.AutoSize = $true; $b.MinimumSize = New-Object Drawing.Size(88, 28)
  $b.Add_Click({ $script:choice = $this.Text; $f.Close() })
  $row.Controls.Add($b)
  if ($name -eq $o.defaultButton) { $f.AcceptButton = $b }
  if ($name -eq $o.cancelButton) { $f.CancelButton = $b }
}
$col.Controls.Add($row); $f.Controls.Add($col)
if ($o.givingUpAfter -gt 0) { $t = New-Object Windows.Forms.Timer; $t.Interval = [int]($o.givingUpAfter * 1000); $t.Add_Tick({ $script:gaveUp = $true; $f.Close() }); $t.Start() }
$f.Add_Shown({ $f.Activate() })
$null = $f.ShowDialog()
[pscustomobject]@{ button = $script:choice; text = $(if ($tb) { $tb.Text } else { $null }); gaveUp = $script:gaveUp } | ConvertTo-Json -Compress
`, { env: { MR_DIALOG: JSON.stringify(opts) } });
  return JSON.parse(out);
}

function getClipboard() {
  logAction('clipboard get');
  if (DRY) return process.env.LUMENWING_OSASCRIPT_DRY_CLIPBOARD || '';
  return powershell('$c = Get-Clipboard -Raw; if ($c -ne $null) { [Console]::Out.Write($c) }');
}
function setClipboard(text) {
  logAction(`clipboard set ${JSON.stringify(text)}`);
  if (DRY) return;
  powershell('[Console]::InputEncoding = [Text.Encoding]::UTF8; $t = [Console]::In.ReadToEnd(); if ($t) { Set-Clipboard -Value $t } else { Set-Clipboard -Value $null }', { input: text });
}

function openURL(url) {
  logAction(`open ${url}`);
  if (DRY) return;
  cp.spawnSync('rundll32.exe', ['url.dll,FileProtocolHandler', url], { windowsHide: true });
}

// Mac virtual key codes -> SendKeys names
const KEYCODES = {
  36: '{ENTER}', 76: '{ENTER}', 48: '{TAB}', 49: ' ', 51: '{BACKSPACE}', 53: '{ESC}', 117: '{DELETE}', 115: '{HOME}', 119: '{END}',
  116: '{PGUP}', 121: '{PGDN}', 123: '{LEFT}', 124: '{RIGHT}', 125: '{DOWN}', 126: '{UP}',
  122: '{F1}', 120: '{F2}', 99: '{F3}', 118: '{F4}', 96: '{F5}', 97: '{F6}', 98: '{F7}', 100: '{F8}', 101: '{F9}', 109: '{F10}', 103: '{F11}', 111: '{F12}',
  0: 'a', 1: 's', 2: 'd', 3: 'f', 4: 'h', 5: 'g', 6: 'z', 7: 'x', 8: 'c', 9: 'v', 11: 'b', 12: 'q', 13: 'w', 14: 'e', 15: 'r', 16: 'y', 17: 't',
  18: '1', 19: '2', 20: '3', 21: '4', 22: '6', 23: '5', 24: '=', 25: '9', 26: '7', 27: '-', 28: '8', 29: '0', 30: ']', 31: 'o', 32: 'u',
  33: '[', 34: 'i', 35: 'p', 37: 'l', 38: 'j', 39: "'", 40: 'k', 41: ';', 42: '\\', 43: ',', 44: '/', 45: 'n', 46: 'm', 47: '.', 50: '`',
};
const sendKeysEscape = (s) => s.replace(/[+^%~(){}[\]]/g, (c) => `{${c}}`).replace(/\r\n|\r|\n/g, '{ENTER}').replace(/\t/g, '{TAB}');
function modifierPrefix(using) {
  const mods = (Array.isArray(using) ? using : using === undefined ? [] : [using]).map((m) => (m instanceof Const ? m.name : String(m)));
  let p = '';
  if (has(mods, 'command down') || has(mods, 'control down')) p += '^';
  if (has(mods, 'option down')) p += '%';
  if (has(mods, 'shift down')) p += '+';
  return p;
}
// what SendKeys gets for: keystroke "text" / key code N, with modifiers
function sendKeysFor(kind, value, using) {
  const prefix = modifierPrefix(using);
  let keys;
  if (kind === 'keycode') {
    const codes = Array.isArray(value) ? value : [value];
    keys = codes.map((c) => { const k = KEYCODES[num(c)]; if (k === undefined) throw new ASError(`Key code ${num(c)} has no Windows equivalent.`, -1728); return k.length === 1 ? sendKeysEscape(k) : k; }).join('');
  } else keys = sendKeysEscape(String(value));
  return prefix ? (keys.length === 1 || /^\{[A-Z0-9]+\}$/.test(keys) ? prefix + keys : `${prefix}(${keys})`) : keys;
}
function sendKeys(keys) {
  logAction(`sendkeys ${keys}`);
  if (DRY) return;
  powershell('Add-Type -AssemblyName System.Windows.Forms; [System.Windows.Forms.SendKeys]::SendWait($env:MR_KEYS)', { env: { MR_KEYS: keys } });
}

function shellScript(command, alter) {
  logAction(`shell ${command}`);
  const mode = process.env.LUMENWING_OSASCRIPT_SHELL || 'auto';
  let r;
  const run = (exe, args) => cp.spawnSync(exe, args, { encoding: 'utf8', windowsHide: true, maxBuffer: 64 * 1024 * 1024 });
  const wslOk = () => mode === 'wsl' || (mode === 'auto' && fs.existsSync(path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'wsl.exe')));
  if (wslOk()) r = run('wsl.exe', ['-e', 'bash', '-c', command]);
  if (!r || (r.error && mode === 'auto')) {
    const gitBash = ['C:\\Program Files\\Git\\bin\\bash.exe', 'C:\\Program Files (x86)\\Git\\bin\\bash.exe'].filter((p) => fs.existsSync(p))[0];
    if ((mode === 'bash' || mode === 'auto') && gitBash) r = run(gitBash, ['-c', command]);
    else r = run(process.env.ComSpec || 'cmd.exe', ['/d', '/s', '/c', command]);
  }
  if (r.error) throw new ASError(r.error.message, -2700);
  let out = String(r.stdout || '').replace(/\r\n/g, '\n').replace(/\n$/, '');
  if (r.status !== 0) {
    const err = String(r.stderr || '').replace(/\r\n/g, '\n').replace(/\n$/, '') || out || 'The command exited with a non-zero status.';
    throw new ASError(err, r.status);
  }
  return alter === false ? out : out.replace(/\n/g, '\r');
}

function say(text) {
  logAction(`say ${JSON.stringify(text)}`);
  if (DRY) return;
  powershell('Add-Type -AssemblyName System.Speech; (New-Object System.Speech.Synthesis.SpeechSynthesizer).Speak($env:MR_SAY)', { env: { MR_SAY: text } });
}
function beep(times) {
  logAction(`beep ${times}`);
  if (DRY) return;
  powershell(`1..${Math.max(1, Math.min(10, times))} | ForEach-Object { [System.Media.SystemSounds]::Beep.Play(); Start-Sleep -Milliseconds 350 }`);
}
function sleep(seconds) {
  const ms = Math.max(0, Math.round(seconds * 1000));
  if (DRY || !ms) return;
  try { Atomics.wait(new Int32Array(new SharedArrayBuffer(4)), 0, 0, ms); return; } catch (_e) {}
  cp.spawnSync(process.execPath, ['-e', `setTimeout(function(){}, ${ms})`], { env: Object.assign({}, process.env, { ELECTRON_RUN_AS_NODE: '1' }) });
}

function activateApp(name) {
  logAction(`activate ${name}`);
  if (DRY) return;
  const info = appInfo(name);
  if (info.always) return;
  if (isRunning(name)) {
    powershell('$p = Get-Process -Name $env:MR_EXE.Split(",") -ErrorAction SilentlyContinue | Where-Object { $_.MainWindowHandle -ne 0 } | Select-Object -First 1; if ($p) { $null = (New-Object -ComObject WScript.Shell).AppActivate($p.Id) }', { env: { MR_EXE: info.exe.join(',') }, allowFail: true });
    return;
  }
  if (info.uri) return openURL(info.uri);
  const r = cp.spawnSync(process.env.ComSpec || 'cmd.exe', ['/d', '/c', 'start', '""', info.exe[0]], { windowsHide: true });
  if (r.status !== 0) throw new ASError(`Can\u2019t get application "${name}".`, -1728);
}
function quitApp(name) {
  logAction(`quit ${name}`);
  if (DRY) return;
  const info = appInfo(name);
  if (info.always) return;
  for (const e of info.exe) cp.spawnSync('taskkill', ['/IM', e + '.exe'], { windowsHide: true });
}

function folderPath(which) {
  const home = os.homedir();
  const map = {
    desktop: path.join(home, 'Desktop'), 'desktop folder': path.join(home, 'Desktop'), 'documents folder': path.join(home, 'Documents'),
    'downloads folder': path.join(home, 'Downloads'), 'home folder': home, 'music folder': path.join(home, 'Music'),
    'pictures folder': path.join(home, 'Pictures'), 'movies folder': path.join(home, 'Videos'), 'temporary items': os.tmpdir(),
    'applications folder': process.env.ProgramFiles || 'C:\\Program Files', 'library folder': process.env.APPDATA || home,
    'application support': process.env.APPDATA || home,
  };
  if (map[which] === undefined) throw new ASError(`Can\u2019t make ${which} into type constant.`, -1700);
  return map[which].replace(/[\\/]?$/, path.sep);
}

/* ---------------------------------------------------- application handlers */

class MediaApp {
  constructor(name) { this.name = name; this.spotify = /spotify/i.test(name); this._info = null; }
  info() { return this._info || (this._info = media(this.name, 'info')); }
  command(cmd, direct, params) {
    const map = { playpause: 'playpause', play: 'play', pause: 'pause', stop: 'stop', 'next track': 'next', 'previous track': 'previous', 'back track': 'previous', 'fast forward': 'fastforward', rewind: 'rewind', resume: 'play' };
    if (cmd === 'play' && direct !== undefined && direct !== null) {
      // play track "spotify:track:..." -> hand the URI to the app
      const uri = String(direct instanceof AppRef ? '' : direct);
      if (/^spotify:/.test(uri)) { openURL(uri); return undefined; }
    }
    if (map[cmd]) { media(this.name, map[cmd]); this._info = null; return undefined; }
    return NOT_HANDLED;
  }
  get(chain) {
    const prop = chain[chain.length - 1];
    const sub = chain.length > 1 ? chain[0] : null;
    if (prop === 'running') return isRunning(this.name);
    if (prop === 'name' && chain.length === 1) return this.name;
    if (prop === 'version') return '1.0';
    if (prop === 'player state') { const s = this.info().status; return new Const(s === 'Playing' ? 'playing' : s === 'Paused' ? 'paused' : 'stopped'); }
    if (prop === 'player position') return new Real(Math.round(this.info().position * 1000) / 1000);
    if (prop === 'shuffling' || prop === 'shuffling enabled' || prop === 'shuffle enabled') return !!this.info().shuffle;
    if (prop === 'repeating' || prop === 'repeating enabled') return this.info().repeat !== 'None';
    if (prop === 'current track' && !sub) return new AppRef(this, ['current track']);
    if (chain.length === 2 && chain[1] === 'current track') {
      const i = this.info();
      switch (sub) {
        case 'name': return i.title || '';
        case 'artist': return i.artist || '';
        case 'album': return i.album || '';
        case 'album artist': return i.albumArtist || i.artist || '';
        case 'track number': return i.track || 0;
        // Spotify reports milliseconds, Music seconds
        case 'duration': return this.spotify ? Math.round(i.duration * 1000) : new Real(i.duration);
      }
    }
    throw new ASError(`${this.name} got an error: Can\u2019t get ${chain.join(' of ')}. (Not available through Windows media controls.)`, -1728);
  }
  set(chain, value) {
    const prop = chain[chain.length - 1];
    if (chain.length === 1 && prop === 'player position') { media(this.name, 'position', num(value)); return; }
    if (chain.length === 1 && (prop === 'shuffling' || prop === 'shuffling enabled')) { media(this.name, 'shuffle', truthy(value)); return; }
    if (chain.length === 1 && (prop === 'repeating' || prop === 'repeating enabled')) { media(this.name, 'repeat', truthy(value)); return; }
    throw new ASError(`${this.name} got an error: Can\u2019t set ${chain.join(' of ')}. (Not available through Windows media controls.)`, -10006);
  }
  hasProperty(p) { return has(['player state', 'player position', 'shuffling', 'repeating', 'shuffling enabled', 'repeating enabled', 'current track', 'sound volume', 'running', 'version', 'name'], p); }
}

class SystemEvents {
  constructor() { this.name = 'System Events'; }
  command(cmd, direct, params) {
    if (cmd === 'keystroke') { sendKeys(sendKeysFor('text', direct, params.using)); return undefined; }
    if (cmd === 'key code') { sendKeys(sendKeysFor('keycode', direct, params.using)); return undefined; }
    return NOT_HANDLED;
  }
  get(chain) {
    const prop = chain[chain.length - 1];
    if (prop === 'running') return true;
    if (prop === 'name' && chain.length === 1) return 'System Events';
    if (has(['process', 'processes', 'application process', 'application processes', 'every process', 'every application process'], prop)) {
      const names = processList();
      if (chain.length === 1) return names.map((n) => new ProcessObj(n));
      if (chain[0] === 'name') return names.slice();
    }
    throw new ASError(`System Events got an error: Can\u2019t get ${chain.join(' of ')}.`, -1728);
  }
  set(chain) { throw new ASError(`System Events got an error: Can\u2019t set ${chain.join(' of ')}.`, -10006); }
  hasProperty(p) { return has(['processes', 'application processes', 'every process', 'every application process', 'running'], p); }
}
class ProcessObj { constructor(name) { this.name = name; } }

class GenericApp {
  constructor(name) { this.name = name; }
  command(cmd) { return NOT_HANDLED; }
  get(chain) {
    const prop = chain[chain.length - 1];
    if (chain.length === 1 && prop === 'running') return isRunning(this.name);
    if (chain.length === 1 && prop === 'name') return this.name;
    if (chain.length === 1 && prop === 'frontmost') return false;
    throw new ASError(`${this.name} got an error: Can\u2019t get ${chain.join(' of ')}.`, -1728);
  }
  set(chain) { throw new ASError(`${this.name} got an error: Can\u2019t set ${chain.join(' of ')}.`, -10006); }
  hasProperty(p) { return has(['running', 'frontmost', 'version'], p); }
}
const NOT_HANDLED = { notHandled: true };
const appCache = {};
function appHandler(name) {
  const key = String(name).toLowerCase();
  if (appCache[key]) return appCache[key];
  let h;
  if (key === 'spotify' || key === 'music' || key === 'itunes') h = new MediaApp(name);
  else if (key === 'system events') h = new SystemEvents();
  else h = new GenericApp(name);
  return (appCache[key] = h);
}

/* ------------------------------------------------------------- evaluation */

const truthy = (v) => {
  v = num(v);
  if (typeof v === 'boolean') return v;
  if (typeof v === 'string') { if (/^true$/i.test(v)) return true; if (/^false$/i.test(v)) return false; }
  if (typeof v === 'number') return v !== 0;
  throw new ASError(`Can\u2019t make ${format(v, true)} into type boolean.`, -1700);
};
function toNumber(v) {
  v = num(v);
  if (typeof v === 'number') return v;
  if (typeof v === 'boolean') throw new ASError(`Can\u2019t make ${v} into type number.`, -1700);
  if (typeof v === 'string' && /^\s*[-+]?(\d+\.?\d*|\.\d+)([eE][-+]?\d+)?\s*$/.test(v)) return parseFloat(v);
  if (Array.isArray(v) && v.length === 1) return toNumber(v[0]);
  throw new ASError(`Can\u2019t make ${format(v, true)} into type number.`, -1700);
}
function toText(v) {
  v = num(v);
  if (typeof v === 'string') return v;
  if (typeof v === 'number') return fmtNumber(v, false);
  if (typeof v === 'boolean') return String(v);
  if (v instanceof Const) return v.name;
  if (v instanceof FileObj) return v.path;
  if (v instanceof Date) return `${dateString(v)} at ${timeString(v)}`;
  if (Array.isArray(v)) return v.map(toText).join(state.tid);
  if (v === MISSING || v === null) return 'missing value';
  throw new ASError(`Can\u2019t make ${format(v, true)} into type text.`, -1700);
}
function equal(a, b) {
  a = num(a); b = num(b);
  if (typeof a === 'string' && typeof b === 'string') return a.toLowerCase() === b.toLowerCase();
  if (typeof a === 'number' && typeof b === 'number') return a === b;
  if (Array.isArray(a) && Array.isArray(b)) return a.length === b.length && a.every((x, i) => equal(x, b[i]));
  if (a instanceof Const && b instanceof Const) return a.name === b.name;
  if (a instanceof Record && b instanceof Record) { const ka = Object.keys(a.props), kb = Object.keys(b.props); return ka.length === kb.length && ka.every((k) => k in b.props && equal(a.props[k], b.props[k])); }
  if (a instanceof Date && b instanceof Date) return a.getTime() === b.getTime();
  if (a instanceof AppObj && b instanceof AppObj) return a.name.toLowerCase() === b.name.toLowerCase();
  return a === b;
}
function compare(a, b) {
  a = num(a); b = num(b);
  if (typeof a === 'string') { const x = a.toLowerCase(), y = toText(b).toLowerCase(); return x < y ? -1 : x > y ? 1 : 0; }
  if (a instanceof Date && b instanceof Date) return a - b;
  const x = toNumber(a), y = toNumber(b);
  return x < y ? -1 : x > y ? 1 : 0;
}
function contains(a, b) {
  a = num(a);
  if (typeof a === 'string') return a.toLowerCase().indexOf(toText(b).toLowerCase()) !== -1;
  if (Array.isArray(a)) {
    const sub = Array.isArray(b) ? b : [b];
    if (!sub.length) return true;
    for (let i = 0; i + sub.length <= a.length; i++) if (sub.every((x, j) => equal(a[i + j], x))) return true;
    return false;
  }
  if (a instanceof Record && b instanceof Record) return Object.keys(b.props).every((k) => k in a.props && equal(a.props[k], b.props[k]));
  throw new ASError(`Can\u2019t make ${format(a, true)} into type list.`, -1700);
}

const state = { tid: '' };

class Interp {
  constructor(argv) {
    this.globals = {};
    this.handlers = {};
    this.argv = argv;
    this.tell = [];   // stack of app handlers
  }
  run(prog) {
    // collect handlers and properties first
    const top = [];
    let runHandler = null;
    for (const st of prog) {
      if (st.k === 'handler') { if (st.name === 'run') runHandler = st; else this.handlers[st.name] = st; } else top.push(st);
    }
    const scope = { vars: this.globals };
    let result = this.execBlock(top, scope);
    if (runHandler) {
      const rs = { vars: Object.create(this.globals) };
      if (runHandler.params.length) rs.vars[runHandler.params[0]] = this.argv.slice();
      result = this.execBlock(runHandler.body, rs);
    }
    return result;
  }
  execBlock(stmts, scope) {
    let result;
    for (const st of stmts) {
      const r = this.exec(st, scope);
      if (r !== NOVALUE) result = r;
    }
    return result;
  }
  exec(st, scope) {
    try {
      return this.execInner(st, scope);
    } catch (e) {
      if (e instanceof ASError && e.s === undefined && st.s !== undefined) { e.s = st.s; e.e = st.e; }
      throw e;
    }
  }
  execInner(st, scope) {
    switch (st.k) {
      case 'expr': {
        const v = this.eval(st.x, scope);
        return v instanceof AppRef ? this.resolve(v) : v;
      }
      case 'set': {
        const v = this.resolve(this.eval(st.value, scope));
        this.assign(st.target, v, scope);
        return v;
      }
      case 'property': { if (!(st.name in this.globals)) this.globals[st.name] = this.resolve(this.eval(st.value, scope)); return NOVALUE; }
      case 'declare': return NOVALUE;
      case 'handler': this.handlers[st.name] = st; return NOVALUE;
      case 'tell': {
        const target = this.resolve(this.eval(st.target, scope));
        const h = target instanceof AppObj ? appHandler(target.name) : target instanceof ProcessObj ? appHandler('System Events') : null;
        if (!h) throw new ASError(`Can\u2019t tell ${format(target, true)}.`, -1708);
        this.tell.push(h);
        try { return this.execBlock(st.body, scope); } finally { this.tell.pop(); }
      }
      case 'if': {
        for (const arm of st.arms) if (truthy(this.resolve(this.eval(arm[0], scope)))) return this.execBlock(arm[1], scope);
        return st.els ? this.execBlock(st.els, scope) : NOVALUE;
      }
      case 'repeat': return this.execRepeat(st, scope);
      case 'try': {
        try {
          return this.execBlock(st.body, scope);
        } catch (e) {
          if (e instanceof Flow) throw e;
          const err = e instanceof ASError ? e : new ASError(String(e && e.message || e), -2700);
          if (!st.handler) return NOVALUE;
          if (st.msgVar) scope.vars[st.msgVar] = err.message;
          if (st.numVar) scope.vars[st.numVar] = err.number;
          return this.execBlock(st.handler, scope);
        }
      }
      case 'return': throw new Flow('return', st.value ? this.resolve(this.eval(st.value, scope)) : undefined);
      case 'exit': throw new Flow('exit');
      case 'error': {
        const msg = st.msg ? toText(this.resolve(this.eval(st.msg, scope))) : 'An error has occurred.';
        throw new ASError(msg, st.num ? toNumber(this.resolve(this.eval(st.num, scope))) : -2700);
      }
      case 'block': return this.execBlock(st.body, scope);
    }
    throw new ASError(`Unsupported statement ${st.k}.`, -2700);
  }
  execRepeat(st, scope) {
    const L = st.loop;
    let result = NOVALUE;
    const body = () => { result = this.execBlock(st.body, scope); };
    const guard = (fn) => { try { fn(); return true; } catch (e) { if (e instanceof Flow && e.kind === 'exit') return false; throw e; } };
    if (L.kind === 'times') { const n = toNumber(this.resolve(this.eval(L.count, scope))); for (let i = 0; i < n; i++) if (!guard(body)) break; }
    else if (L.kind === 'forever') { for (;;) if (!guard(body)) break; }
    else if (L.kind === 'while') { while (truthy(this.resolve(this.eval(L.cond, scope)))) if (!guard(body)) break; }
    else if (L.kind === 'until') { while (!truthy(this.resolve(this.eval(L.cond, scope)))) if (!guard(body)) break; }
    else if (L.kind === 'in') {
      let list = this.resolve(this.eval(L.list, scope));
      if (typeof list === 'string') list = list.split('');
      if (!Array.isArray(list)) list = [list];
      for (const x of list.slice()) { scope.vars[L.v] = x; if (!guard(body)) break; }
    } else if (L.kind === 'range') {
      const from = toNumber(this.resolve(this.eval(L.from, scope))), to = toNumber(this.resolve(this.eval(L.to, scope)));
      const by = L.by ? toNumber(this.resolve(this.eval(L.by, scope))) : 1;
      if (by === 0) throw new ASError('The step can\u2019t be 0.', -2700);
      for (let i = from; by > 0 ? i <= to : i >= to; i += by) { scope.vars[L.v] = i; if (!guard(body)) break; }
    }
    return result;
  }
  currentApp() { return this.tell.length ? this.tell[this.tell.length - 1] : null; }
  resolve(v) {
    if (v instanceof AppRef) return v.app.get(v.chain);
    return v;
  }
  lookupVar(name, scope, node) {
    let s = scope.vars;
    if (name in s) return s[name];
    if (name in this.globals) return this.globals[name];
    const app = this.currentApp();
    if (app && app.hasProperty(name)) return new AppRef(app, [name]);
    throw Object.assign(new ASError(`The variable ${node && node.name ? node.name : name} is not defined.`, -2753), node ? { s: node.s, e: node.e } : {});
  }
  assign(target, v, scope) {
    if (target.k === 'var') { if (!(target.name in scope.vars) && target.name in this.globals) this.globals[target.name] = v; else scope.vars[target.name] = v; return; }
    if (target.k === 'list') {
      const vals = Array.isArray(v) ? v : [v];
      target.items.forEach((t, i) => this.assign(t, vals[i], scope));
      return;
    }
    if (target.k === 'prop') {
      if (target.name === 'clipboard') { setClipboard(toText(v)); return; }
      if (target.name === 'text item delimiters') { state.tid = Array.isArray(v) ? toText(v[0] === undefined ? '' : v[0]) : toText(v); return; }
      const app = this.currentApp();
      if (app && app.hasProperty(target.name)) { app.set([target.name], v); return; }
      scope.vars[target.name] = v; // a variable that happens to share a property name
      return;
    }
    if (target.k === 'ref') {
      const last = this.eval(target.terms[target.terms.length - 1], scope);
      const names = target.terms.slice(0, -1).map((t) => (t.k === 'prop' || t.k === 'var' ? t.name : null));
      if (last === ASSCRIPT && names[0] === 'text item delimiters') { state.tid = Array.isArray(v) ? toText(v[0] === undefined ? '' : v[0]) : toText(v); return; }
      if (last instanceof AppObj && names.every(Boolean)) { appHandler(last.name).set(names, v); return; }
      if (last instanceof AppRef && names.every(Boolean)) { last.app.set(names.concat(last.chain), v); return; }
      if (target.terms.length === 2 && target.terms[0].k === 'elem') {
        const container = target.terms[1];
        const list = this.resolve(this.eval(container, scope));
        if (Array.isArray(list)) {
          let i = toNumber(this.resolve(this.eval(target.terms[0].idx, scope)));
          if (i < 0) i = list.length + i + 1;
          if (i < 1 || i > list.length) throw new ASError(`Can\u2019t set item ${i} of ${format(list, true)}.`, -1728);
          list[i - 1] = v;
          return;
        }
      }
      if (target.terms.length === 2 && target.terms[1].k === 'var') {
        const rec = this.resolve(this.eval(target.terms[1], scope));
        if (rec instanceof Record && names[0]) { rec.props[names[0]] = v; return; }
      }
    }
    if (target.k === 'cmd' && target.name === 'volume') return;
    throw new ASError(`Can\u2019t set ${this.describe(target)}.`, -10006);
  }
  describe(node) {
    if (node.k === 'var' || node.k === 'prop') return node.name;
    if (node.k === 'ref') return node.terms.map((t) => this.describe(t)).join(' of ');
    if (node.k === 'app') return 'application';
    return 'that';
  }

  eval(node, scope) {
    switch (node.k) {
      case 'lit': return node.real ? mkReal(node.v) : node.v;
      case 'list': return node.items.map((x) => this.resolve(this.eval(x, scope)));
      case 'record': { const r = new Record(); for (const p of node.props) r.props[p[0]] = this.resolve(this.eval(p[1], scope)); return r; }
      case 'var': {
        if (node.name in scope.vars || node.name in this.globals) return this.lookupVar(node.name, scope, node);
        if (node.name === 'result' && this.lastResult !== undefined) return this.lastResult;
        if (this.handlers[node.name] && !this.handlers[node.name].params.length) return this.callHandler(node.name, [], scope);
        return this.lookupVar(node.name, scope, node);
      }
      case 'prop': return this.evalProp(node.name, scope, node);
      case 'const': return node.name === 'missing value' ? MISSING : new Const(node.name);
      case 'it': { const a = this.currentApp(); return a ? new AppObj(a.name) : ASSCRIPT; }
      case 'app': return new AppObj(toText(this.resolve(this.eval(node.name, scope))));
      case 'process': return new ProcessObj(toText(this.resolve(this.eval(node.name, scope))));
      case 'file': {
        const p = toText(this.resolve(this.eval(node.p, scope)));
        return new FileObj(node.posix ? p : p, node.alias);
      }
      case 'every': return this.evalEvery(node.what, scope);
      case 'neg': return negate(this.resolve(this.eval(node.e, scope)));
      case 'not': return !truthy(this.resolve(this.eval(node.e, scope)));
      case 'and': return truthy(this.resolve(this.eval(node.l, scope))) && truthy(this.resolve(this.eval(node.r, scope)));
      case 'or': return truthy(this.resolve(this.eval(node.l, scope))) || truthy(this.resolve(this.eval(node.r, scope)));
      case 'bin': return binop(node.op, this.resolve(this.eval(node.l, scope)), this.resolve(this.eval(node.r, scope)));
      case 'cmp': return this.evalCmp(node, scope);
      case 'as': return coerce(this.resolve(this.eval(node.e, scope)), node.type);
      case 'ref': return this.evalRef(node, scope);
      case 'elem': {
        // element with no container: inside a tell (e.g. item 1 of processes) -> unsupported
        throw new ASError(`Can\u2019t get ${node.el} without a container.`, -1728);
      }
      case 'cmd': return this.command(node, scope);
      case 'call': return this.callHandler(node.name, node.args.map((a) => this.resolve(this.eval(a, scope))), scope);
    }
    throw new ASError(`Unsupported expression ${node.k}.`, -2700);
  }
  callHandler(name, args, scope) {
    const h = this.handlers[name];
    if (!h) throw new ASError(`\u00ab script \u00bb doesn\u2019t understand the \u201c${name}\u201d message.`, -1708);
    const s = { vars: Object.create(this.globals) };
    h.params.forEach((p, i) => { s.vars[p] = args[i]; });
    try { return this.execBlock(h.body, s); } catch (e) { if (e instanceof Flow && e.kind === 'return') return e.value; throw e; }
  }
  evalProp(name, scope, node) {
    if (name in scope.vars || name in this.globals) return name in scope.vars ? scope.vars[name] : this.globals[name];
    if (name === 'clipboard') return getClipboard();
    if (name === 'text item delimiters') return state.tid;
    const app = this.currentApp();
    if (app && app.hasProperty(name)) return new AppRef(app, [name]);
    if (name === 'processes' || name === 'application processes' || name === 'every process' || name === 'every application process') return appHandler('System Events').get([name]);
    if (app) return new AppRef(app, [name]);
    throw Object.assign(new ASError(`The variable ${name} is not defined.`, -2753), { s: node.s, e: node.e });
  }
  evalEvery(what, scope) {
    if (what === 'process' || what === 'application process') return appHandler('System Events').get(['processes']);
    throw new ASError(`Can\u2019t get every ${what}.`, -1728);
  }
  evalCmp(node, scope) {
    const l = this.resolve(this.eval(node.l, scope));
    // "application "X" is running" / "process "X" is frontmost": the right side names a property
    if ((node.op === '=' || node.op === '!=') && node.r.k === 'prop' && (l instanceof AppObj || l instanceof ProcessObj)) {
      const h = l instanceof AppObj ? appHandler(l.name) : null;
      let v;
      if (h && node.r.name === 'running') v = h.get(['running']);
      else if (l instanceof ProcessObj && node.r.name === 'running') v = isRunning(l.name);
      if (v !== undefined) return node.op === '=' ? v : !v;
    }
    const r = this.resolve(this.eval(node.r, scope));
    switch (node.op) {
      case '=': return equal(l, r);
      case '!=': return !equal(l, r);
      case '<': return compare(l, r) < 0;
      case '>': return compare(l, r) > 0;
      case '<=': return compare(l, r) <= 0;
      case '>=': return compare(l, r) >= 0;
      case 'contains': return contains(l, r);
      case '!contains': return !contains(l, r);
      case 'in': return contains(r, l);
      case '!in': return !contains(r, l);
      case 'starts': return typeof num(l) === 'string' ? toText(l).toLowerCase().indexOf(toText(r).toLowerCase()) === 0 : Array.isArray(l) && l.length > 0 && equal(l[0], r);
      case 'ends': { if (Array.isArray(l)) return l.length > 0 && equal(l[l.length - 1], r); const a = toText(l).toLowerCase(), b = toText(r).toLowerCase(); return a.length >= b.length && a.slice(a.length - b.length) === b; }
    }
    throw new ASError(`Unsupported comparison ${node.op}.`, -2700);
  }
  // terms[0] of terms[1] of ... terms[n-1]; evaluate from the innermost out
  evalRef(node, scope) {
    const terms = node.terms;
    let base = this.eval(terms[terms.length - 1], scope);
    for (let i = terms.length - 2; i >= 0; i--) base = this.access(terms[i], base, scope);
    return base;
  }
  access(term, base, scope) {
    // app-side objects: extend the property chain
    if (base instanceof AppObj || base instanceof AppRef) {
      const app = base instanceof AppObj ? appHandler(base.name) : base.app;
      const chain = base instanceof AppRef ? base.chain : [];
      if (term.k === 'prop' || term.k === 'var') {
        if (base instanceof AppObj && term.name === 'running') return app.get(['running']);
        return new AppRef(app, [term.name].concat(chain));
      }
      if (term.k === 'every' || term.k === 'elem') base = this.resolve(base);
      else throw new ASError(`Can\u2019t get that of ${base instanceof AppObj ? `application "${base.name}"` : chain.join(' of ')}.`, -1728);
    }
    if (base instanceof ProcessObj) {
      if ((term.k === 'prop' || term.k === 'var') && term.name === 'name') return base.name;
      if ((term.k === 'prop' || term.k === 'var') && term.name === 'running') return isRunning(base.name);
      if ((term.k === 'prop' || term.k === 'var') && term.name === 'frontmost') return false;
    }
    if (base === ASSCRIPT && (term.k === 'prop') && term.name === 'text item delimiters') return state.tid;
    if (term.k === 'cmd' && term.name === 'count' && term.direct === null) return countOf(this.resolve(base));
    base = this.resolve(base);
    // name of every process -> the names
    if (Array.isArray(base) && base.length && base.every((x) => x instanceof ProcessObj) && (term.k === 'prop' || term.k === 'var')) return base.map((p) => this.access(term, p, scope));
    if (term.k === 'elem') return this.element(term, base, scope);
    if (term.k === 'every') {
      if (Array.isArray(base) && (term.what === 'item')) return base.slice();
      return elementsOf(base, term.what);
    }
    if (term.k === 'prop' || term.k === 'var') return propertyOf(term.name, base, this);
    if (term.k === 'cmd' && term.name === 'posix path') return propertyOf('posix path', base, this);
    throw new ASError(`Can\u2019t get ${this.describe(term)} of ${format(base, true)}.`, -1728);
  }
  element(term, base, scope) {
    const els = elementsOf(base, term.el);
    let idx = this.resolve(this.eval(term.idx, scope));
    const pick = (i) => {
      if (i === 'middle') i = Math.floor((els.length + 1) / 2);
      if (i === 'some') i = 1 + Math.floor(Math.random() * els.length);
      i = toNumber(i);
      if (i < 0) i = els.length + i + 1;
      if (i < 1 || i > els.length || !Number.isInteger(i)) throw new ASError(`Can\u2019t get ${term.el} ${toNumber(idx)} of ${format(base, true)}.`, -1728);
      return i;
    };
    if (term.to) {
      const a = pick(idx), b = pick(this.resolve(this.eval(term.to, scope)));
      const lo = Math.min(a, b), hi = Math.max(a, b);
      if (term.el === 'text' || (typeof base === 'string' && term.el === 'character' && false)) return toText(base).slice(lo - 1, hi);
      return els.slice(lo - 1, hi);
    }
    return els[pick(idx) - 1];
  }

  command(node, scope) {
    const name = node.name;
    const direct = node.direct ? this.eval(node.direct, scope) : undefined;
    const P = {};
    for (const k of Object.keys(node.params)) P[k] = this.resolve(this.eval(node.params[k], scope));
    const app = this.currentApp();
    // commands addressed to an application (tell block or "tell app to")
    if (app && (!direct || !(direct instanceof AppObj))) {
      const r = app.command(name, direct === undefined ? undefined : this.resolveDirect(direct), P);
      if (r !== NOT_HANDLED) return r === undefined ? NOVALUE_RESULT : r;
    }
    const target = direct instanceof AppObj ? direct : app ? new AppObj(app.name) : null;
    switch (name) {
      case 'activate': case 'launch': case 'reopen': case 'run':
        if (target) { activateApp(target.name); return NOVALUE_RESULT; }
        if (name === 'run') return NOVALUE_RESULT;
        return NOVALUE_RESULT;
      case 'quit':
        if (target) { quitApp(target.name); return NOVALUE_RESULT; }
        return NOVALUE_RESULT;
      case 'get': return direct === undefined ? NOVALUE_RESULT : this.resolve(direct);
      case 'count': return countOf(this.resolve(direct));
      case 'exists': {
        const v = direct;
        if (v instanceof AppObj) return true;
        if (v instanceof ProcessObj) return isRunning(v.name);
        if (v instanceof FileObj) return fs.existsSync(v.path);
        try { this.resolve(v); return true; } catch (_e) { return false; }
      }
      case 'log': process.stderr.write(format(this.resolve(direct), false) + '\n'); return NOVALUE_RESULT;
      case 'delay': sleep(direct === undefined ? 1 : toNumber(this.resolve(direct))); return NOVALUE_RESULT;
      case 'beep': beep(direct === undefined ? 1 : toNumber(this.resolve(direct))); return NOVALUE_RESULT;
      case 'say': say(toText(this.resolve(direct))); return NOVALUE_RESULT;
      case 'open location': openURL(toText(this.resolve(direct))); return NOVALUE_RESULT;
      case 'open': {
        const v = this.resolve(direct);
        const items = Array.isArray(v) ? v : [v];
        for (const it of items) openURL(it instanceof FileObj ? it.path : toText(it));
        return NOVALUE_RESULT;
      }
      case 'reveal': {
        const v = this.resolve(direct);
        const p = v instanceof FileObj ? v.path : toText(v);
        logAction(`reveal ${p}`);
        if (!DRY) cp.spawn('explorer.exe', ['/select,', p], { detached: true, stdio: 'ignore' }).unref();
        return NOVALUE_RESULT;
      }
      case 'display notification': {
        const msg = direct === undefined ? '' : toText(this.resolve(direct));
        toast(P.title !== undefined ? toText(P.title) : process.env.LUMENWING_APP_NAME || 'Script', P.subtitle !== undefined ? toText(P.subtitle) : '', msg);
        return NOVALUE_RESULT;
      }
      case 'display dialog': case 'display alert': {
        const alert = name === 'display alert';
        const buttons = P.buttons !== undefined ? (Array.isArray(P.buttons) ? P.buttons : [P.buttons]).map(toText) : alert ? ['OK'] : ['Cancel', 'OK'];
        const pickButton = (v) => (v === undefined ? undefined : typeof num(v) === 'number' ? buttons[toNumber(v) - 1] : toText(v));
        let def = pickButton(P['default button']);
        if (def === undefined && P.buttons === undefined) def = 'OK';
        let cancel = pickButton(P['cancel button']);
        if (cancel === undefined && has(buttons, 'Cancel')) cancel = 'Cancel';
        const opts = {
          title: P.title !== undefined ? toText(P.title) : process.env.LUMENWING_APP_NAME || 'Script',
          heading: alert ? toText(this.resolve(direct)) : '',
          message: alert ? (P.message !== undefined ? toText(P.message) : '') : toText(this.resolve(direct)),
          buttons: buttons, defaultButton: def || null, cancelButton: cancel || null,
          answer: P['default answer'] !== undefined ? toText(P['default answer']) : null,
          hidden: P['hidden answer'] === true, givingUpAfter: P['giving up after'] !== undefined ? toNumber(P['giving up after']) : 0,
        };
        const r = dialog(opts);
        if (!r.gaveUp && (r.button === null || r.button === undefined || (cancel && r.button === cancel))) throw new ASError('User canceled.', -128);
        const rec = new Record();
        rec.props['button returned'] = r.gaveUp ? '' : r.button;
        if (opts.answer !== null) rec.props['text returned'] = r.text || '';
        if (opts.givingUpAfter) rec.props['gave up'] = !!r.gaveUp;
        return rec;
      }
      case 'do shell script': {
        const cmd = toText(this.resolve(direct));
        return shellScript(cmd, P['altering line endings'] === false ? false : true);
      }
      case 'keystroke': case 'key code': return appHandler('System Events').command(name, this.resolve(direct), P);
      case 'path to': {
        const which = direct instanceof Const ? direct.name : direct === undefined ? 'home folder' : toText(this.resolve(direct));
        if (which === 'me' || direct && direct.k === 'it') return new FileObj(process.argv[1] || '', true);
        return new FileObj(folderPath(which), true);
      }
      case 'current date': return new Date();
      case 'random number': {
        const from = P.from !== undefined ? toNumber(P.from) : null, to = P.to !== undefined ? toNumber(P.to) : null;
        if (from !== null && to !== null) return Number.isInteger(from) && Number.isInteger(to) ? from + Math.floor(Math.random() * (to - from + 1)) : from + Math.random() * (to - from);
        if (direct !== undefined) { const m = toNumber(this.resolve(direct)); return Number.isInteger(m) ? Math.floor(Math.random() * (m + 1)) : Math.random() * m; }
        return Math.random();
      }
      case 'round': {
        const v = toNumber(this.resolve(direct));
        const mode = P.rounding ? toText(P.rounding) : 'to nearest';
        if (/up/.test(mode)) return Math.ceil(v);
        if (/down/.test(mode)) return Math.floor(v);
        if (/toward zero/.test(mode)) return Math.trunc(v);
        const f = Math.floor(v), d = v - f;
        return d > 0.5 ? f + 1 : d < 0.5 ? f : (f % 2 === 0 ? f : f + 1); // banker's rounding, as AppleScript does
      }
      case 'ascii character': return String.fromCharCode(toNumber(this.resolve(direct)));
      case 'ascii number': return toText(this.resolve(direct)).charCodeAt(0) || 0;
      case 'set volume': {
        logAction(`set volume ${JSON.stringify(P)}`);
        return NOVALUE_RESULT;
      }
      case 'error': throw new ASError(direct === undefined ? 'An error has occurred.' : toText(this.resolve(direct)), P.number !== undefined ? toNumber(P.number) : -2700);
    }
    if (app) throw new ASError(`${app.name} got an error: ${app.name} doesn\u2019t understand the \u201c${name}\u201d message.`, -1708);
    throw new ASError(`\u00ab script \u00bb doesn\u2019t understand the \u201c${name}\u201d message.`, -1708);
  }
  resolveDirect(v) { return v instanceof AppRef ? v : v; }
}
const NOVALUE = { novalue: true };
const NOVALUE_RESULT = undefined;
class Flow { constructor(kind, value) { this.kind = kind; this.value = value; } }

function negate(v) { const x = toNumber(v); return v instanceof Real ? mkReal(-x) : -x; }
function binop(op, a, b) {
  if (op === '&') {
    if (typeof a === 'string') return a + toText(b);
    if (a instanceof Record && b instanceof Record) { const r = new Record(Object.assign({}, b.props, a.props)); return r; }
    return (Array.isArray(a) ? a : [a]).concat(Array.isArray(b) ? b : [b]);
  }
  const real = a instanceof Real || b instanceof Real || (typeof a === 'string' && /[.eE]/.test(a)) || (typeof b === 'string' && /[.eE]/.test(b));
  const x = toNumber(a), y = toNumber(b);
  switch (op) {
    case '+': return real ? mkReal(x + y) : x + y;
    case '-': return real ? mkReal(x - y) : x - y;
    case '*': return real ? mkReal(x * y) : x * y;
    case '/': if (y === 0) throw new ASError(`Can\u2019t divide ${fmtNumber(x)} by zero.`, -2701); return mkReal(x / y);
    case 'div': if (y === 0) throw new ASError(`Can\u2019t divide ${fmtNumber(x)} by zero.`, -2701); return Math.trunc(x / y);
    case 'mod': if (y === 0) throw new ASError(`Can\u2019t divide ${fmtNumber(x)} by zero.`, -2701); return real ? mkReal(x % y) : x % y;
    case '^': return mkReal(Math.pow(x, y));
  }
  throw new ASError(`Unsupported operator ${op}.`, -2700);
}
function coerce(v, type) {
  switch (type) {
    case 'text': case 'string': case 'unicode text': case 'utf8 text': return toText(v);
    case 'integer': { const n = toNumber(v); const f = Math.floor(n), d = n - f; return d > 0.5 ? f + 1 : d < 0.5 ? f : (f % 2 === 0 ? f : f + 1); }
    case 'real': return mkReal(toNumber(v));
    case 'number': return v instanceof Real ? v : toNumber(v);
    case 'boolean': return truthy(v);
    case 'list': return Array.isArray(v) ? v : v instanceof Record ? Object.keys(v.props).map((k) => v.props[k]) : [v];
    case 'record': if (v instanceof Record) return v; break;
    case 'date': if (v instanceof Date) return v; { const d = new Date(toText(v).replace(/ at /, ' ')); if (!isNaN(d)) return d; } break;
    case 'posix file': case 'file': case 'alias': return new FileObj(v instanceof FileObj ? v.path : toText(v), type === 'alias');
  }
  throw new ASError(`Can\u2019t make ${format(v, true)} into type ${type}.`, -1700);
}
function countOf(v) {
  v = num(v);
  if (typeof v === 'string') return v.length;
  if (Array.isArray(v)) return v.length;
  if (v instanceof Record) return Object.keys(v.props).length;
  return 1;
}
function elementsOf(base, el) {
  base = num(base);
  if (Array.isArray(base)) {
    if (el === 'item') return base;
    return base.filter((x) => (el === 'text' || el === 'string' ? typeof x === 'string' : el === 'integer' || el === 'number' ? typeof num(x) === 'number' : el === 'list' ? Array.isArray(x) : el === 'record' ? x instanceof Record : true));
  }
  if (typeof base === 'string' || base instanceof FileObj) {
    const s = toText(base);
    switch (el) {
      case 'character': case 'text': return s.split('');
      case 'word': return s.split(/[^A-Za-z0-9_'\u00C0-\uFFFF]+/).filter(Boolean);
      case 'paragraph': return s.split(/\r\n|\r|\n/);
      case 'text item': return state.tid === '' ? [s] : s.split(state.tid);
      case 'item': return [s];
    }
  }
  if (base instanceof Record && el === 'item') return Object.keys(base.props).map((k) => base.props[k]);
  throw new ASError(`Can\u2019t get every ${el} of ${format(base, true)}.`, -1728);
}
function propertyOf(name, base, interp) {
  const v = num(base);
  if (base instanceof Record) {
    if (name in base.props) return base.props[name];
    if (name === 'length') return Object.keys(base.props).length;
    if (name === 'class') return new Const('record');
    throw new ASError(`Can\u2019t get ${name} of ${format(base, true)}.`, -1728);
  }
  if (name === 'length') return countOf(base);
  if (name === 'class') return new Const(Array.isArray(v) ? 'list' : typeof v === 'string' ? 'text' : typeof v === 'boolean' ? 'boolean' : base instanceof Real || (typeof v === 'number' && !Number.isInteger(v)) ? 'real' : typeof v === 'number' ? 'integer' : 'class');
  if (name === 'contents') return base;
  if (name === 'rest' && Array.isArray(v)) return v.slice(1);
  if (name === 'reverse' && Array.isArray(v)) return v.slice().reverse();
  if (name === 'quoted form') return `'${toText(base).replace(/'/g, "'\\''")}'`;
  if (name === 'posix path') return base instanceof FileObj ? base.path : toText(base);
  if (name === 'posix file') return new FileObj(toText(base));
  if (name === 'name' && base instanceof FileObj) return path.basename(base.path.replace(/[\\/]$/, ''));
  if (base instanceof Date) {
    switch (name) {
      case 'year': return base.getFullYear();
      case 'month': return new Const(MONTHS[base.getMonth()].toLowerCase());
      case 'day': return base.getDate();
      case 'weekday': return new Const(DAYS[base.getDay()].toLowerCase());
      case 'hours': return base.getHours();
      case 'minutes': return base.getMinutes();
      case 'seconds': return base.getSeconds();
      case 'time': return base.getHours() * 3600 + base.getMinutes() * 60 + base.getSeconds();
      case 'time string': return timeString(base);
      case 'date string': return dateString(base);
      case 'short date string': return `${base.getMonth() + 1}/${base.getDate()}/${String(base.getFullYear()).slice(2)}`;
    }
  }
  throw new ASError(`Can\u2019t get ${name} of ${format(base, true)}.`, -1728);
}

/* --------------------------------------------------------------- the CLI */

function parseArgs(argv) {
  const o = { scripts: [], file: null, args: [], human: true, errToStdout: false, lang: 'applescript', interactive: false };
  let i = 0;
  for (; i < argv.length; i++) {
    const a = argv[i];
    if (a === '-e') { o.scripts.push(argv[++i] === undefined ? '' : argv[i]); continue; }
    if (a === '-s' || /^-s[hseo]+$/.test(a)) {
      const flags = a === '-s' ? String(argv[++i] || '') : a.slice(2);
      for (const f of flags) { if (f === 's') o.human = false; else if (f === 'h') o.human = true; else if (f === 'o') o.errToStdout = true; else if (f === 'e') o.errToStdout = false; }
      continue;
    }
    if (a === '-l') { o.lang = String(argv[++i] || '').toLowerCase(); continue; }
    if (a === '-i') { o.interactive = true; continue; }
    if (a === '--') { i++; break; }
    if (a[0] === '-' && a.length > 1) continue; // unknown flag: ignore, as osascript would complain
    break;
  }
  const rest = argv.slice(i);
  if (!o.scripts.length) { if (rest.length && rest[0] !== '-') o.file = rest.shift(); else if (rest[0] === '-') rest.shift(); }
  o.args = rest;
  return o;
}

function main() {
  const o = parseArgs(process.argv.slice(2));
  const errOut = (s) => (o.errToStdout ? process.stdout : process.stderr).write(s + '\n');
  if (o.lang !== 'applescript') {
    errOut(`osascript: ${o.lang === 'javascript' ? 'JavaScript for Automation' : o.lang} isn't supported on Windows by macrun.`);
    process.exitCode = 1;
    return;
  }
  let src;
  if (o.scripts.length) src = o.scripts.join('\n');
  else if (o.file) {
    let buf;
    try { buf = fs.readFileSync(o.file); } catch (e) { errOut(`osascript: ${o.file}: No such file or directory`); process.exitCode = 1; return; }
    if (buf.slice(0, 8).toString('latin1') === 'FasdUAS ' || buf.indexOf(0) !== -1) { errOut(`osascript: ${o.file}: compiled scripts (.scpt) aren't supported; use the text (.applescript) form.`); process.exitCode = 1; return; }
    src = buf.toString('utf8').replace(/^#!.*\n/, '');
  } else {
    try { src = fs.readFileSync(0, 'utf8'); } catch (_e) { src = ''; }
  }
  let prog;
  try {
    prog = new Parser(src).parseProgram();
  } catch (e) {
    if (!(e instanceof ASError)) throw e;
    errOut(`${e.s || 0}:${e.e || 0}: syntax error: ${e.message} (${e.number})`);
    process.exitCode = 1;
    return;
  }
  const interp = new Interp(o.args);
  let result;
  try {
    result = interp.run(prog);
  } catch (e) {
    if (e instanceof Flow) { result = e.kind === 'return' ? e.value : undefined; } else {
      const err = e instanceof ASError ? e : new ASError(String(e && e.message || e), -2700);
      errOut(`${err.s || 0}:${err.e || 0}: execution error: ${err.message} (${err.number})`);
      process.exitCode = 1;
      return;
    }
  }
  if (result instanceof AppRef) result = result.app.get(result.chain);
  if (result !== undefined && result !== NOVALUE) process.stdout.write(format(result, !o.human) + '\n');
}

if (require.main === module) main();
module.exports = { Parser: Parser, Interp: Interp, format: format, sendKeysFor: sendKeysFor, parseArgs: parseArgs };

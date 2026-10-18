'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');
const vm = require('node:vm');

const SOURCE = fs.readFileSync(
  path.join(__dirname, '..', '..', 'renderer', 'config.js'),
  'utf8'
);

function loadConfig(globals) {
  const sandbox = Object.assign({}, globals);
  sandbox.window = sandbox;
  if (!('location' in sandbox) || sandbox.location == null) {
    sandbox.location = {};
  }
  vm.createContext(sandbox);
  vm.runInContext(SOURCE, sandbox, { filename: 'config.js' });
  return sandbox;
}

function resolved(sandbox) {
  return sandbox.window.LyricShConfig;
}

test('defaults to 127.0.0.1:5006 when no hostname is available', () => {
  const sandbox = loadConfig({});
  assert.equal(resolved(sandbox).wsUrl, 'ws://127.0.0.1:5006');
  assert.equal(resolved(sandbox).staleAfter, 6000);
});

test('uses the page hostname for the default URL', () => {
  const sandbox = loadConfig({ location: { hostname: 'media.local', search: '' } });
  assert.equal(resolved(sandbox).wsUrl, 'ws://media.local:5006');
});

test('falls back to 127.0.0.1 when the hostname is empty', () => {
  const sandbox = loadConfig({ location: { hostname: '', search: '' } });
  assert.equal(resolved(sandbox).wsUrl, 'ws://127.0.0.1:5006');
});

test('LYRICSH_WS_URL overrides LYRICSH_CONFIG.wsUrl', () => {
  const sandbox = loadConfig({
    LYRICSH_WS_URL: 'wss://env.example:9000',
    LYRICSH_CONFIG: { wsUrl: 'ws://config.example:8000' },
    location: { hostname: 'page.local', search: '' },
  });
  assert.equal(resolved(sandbox).wsUrl, 'wss://env.example:9000');
});

test('LYRICSH_CONFIG.wsUrl overrides the default', () => {
  const sandbox = loadConfig({
    LYRICSH_CONFIG: { wsUrl: 'ws://config.example:8000' },
    location: { hostname: 'page.local', search: '' },
  });
  assert.equal(resolved(sandbox).wsUrl, 'ws://config.example:8000');
});

test('?ws= query parameter takes precedence', () => {
  const sandbox = loadConfig({
    location: {
      hostname: 'page.local',
      search: '?ws=ws%3A%2F%2Fquery.example%3A7777',
    },
  });
  assert.equal(resolved(sandbox).wsUrl, 'ws://query.example:7777');
});

test('invalid URL candidates fall back to the default', () => {
  const sandbox = loadConfig({
    LYRICSH_WS_URL: 'http://nope',
    LYRICSH_CONFIG: { wsUrl: 'not a url' },
    location: { hostname: 'page.local', search: '' },
  });
  assert.equal(resolved(sandbox).wsUrl, 'ws://page.local:5006');
});

test('empty LYRICSH_WS_URL falls back to the default', () => {
  const sandbox = loadConfig({ LYRICSH_WS_URL: '' });
  assert.equal(resolved(sandbox).wsUrl, 'ws://127.0.0.1:5006');
});

test('LYRICSH_CONFIG.wsPort changes the default port', () => {
  const sandbox = loadConfig({ LYRICSH_CONFIG: { wsPort: 6000 } });
  assert.equal(resolved(sandbox).wsUrl, 'ws://127.0.0.1:6000');
});

test('LYRICSH_STALE_AFTER overrides LYRICSH_CONFIG.staleAfter', () => {
  const sandbox = loadConfig({
    LYRICSH_STALE_AFTER: '2500',
    LYRICSH_CONFIG: { staleAfter: 4000 },
  });
  assert.equal(resolved(sandbox).staleAfter, 2500);
});

test('LYRICSH_CONFIG.staleAfter is used when set', () => {
  const sandbox = loadConfig({ LYRICSH_CONFIG: { staleAfter: 4000 } });
  assert.equal(resolved(sandbox).staleAfter, 4000);
});

test('LYRICSH_CONFIG.staleAfterMs is honoured as a fallback', () => {
  const sandbox = loadConfig({ LYRICSH_CONFIG: { staleAfterMs: 3000 } });
  assert.equal(resolved(sandbox).staleAfter, 3000);
});

test('invalid staleAfter values fall back to 6000', () => {
  assert.equal(resolved(loadConfig({ LYRICSH_STALE_AFTER: 'abc' })).staleAfter, 6000);
  assert.equal(resolved(loadConfig({ LYRICSH_STALE_AFTER: 0 })).staleAfter, 6000);
  assert.equal(resolved(loadConfig({ LYRICSH_STALE_AFTER: -5 })).staleAfter, 6000);
  assert.equal(resolved(loadConfig({ LYRICSH_STALE_AFTER: NaN })).staleAfter, 6000);
});

test('exposes the documented base LYRICSH_CONFIG defaults', () => {
  const sandbox = loadConfig({});
  assert.equal(sandbox.window.LYRICSH_CONFIG.wsPort, 5006);
  assert.equal(sandbox.window.LYRICSH_CONFIG.staleAfterMs, 6000);
  assert.equal(sandbox.window.LYRICSH_CONFIG.reconnectMinMs, 500);
  assert.equal(sandbox.window.LYRICSH_CONFIG.reconnectMaxMs, 10000);
});

test('does not enumerate or caveat the resolve function onto the global', () => {
  const sandbox = loadConfig({});
  assert.deepEqual(Object.keys(resolved(sandbox)).sort(), ['staleAfter', 'wsUrl']);
});

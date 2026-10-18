'use strict';

const test = require('node:test');
const assert = require('node:assert');
const fs = require('node:fs');
const path = require('node:path');

const HTML = fs.readFileSync(
  path.join(__dirname, '..', '..', 'renderer', 'display.html'),
  'utf8'
);

test('display.html loads config.js before connection.js before the app script', () => {
  const configIndex = HTML.indexOf('config.js');
  const connectionIndex = HTML.indexOf('connection.js');
  assert.notEqual(configIndex, -1, 'config.js script tag is missing');
  assert.notEqual(connectionIndex, -1, 'connection.js script tag is missing');
  assert.ok(configIndex < connectionIndex, 'config.js must load before connection.js');

  const appIndex = HTML.indexOf('new LyricShConnection');
  assert.notEqual(appIndex, -1, 'the app script must use LyricShConnection');
  assert.ok(connectionIndex < appIndex, 'the app script must run after connection.js');
});

test('display.html replaces the direct WebSocket constructor', () => {
  assert.equal(HTML.includes('new WebSocket('), false, 'direct new WebSocket(...) should be gone');
});

test('display.html sets a connection-state marker on the body', () => {
  assert.match(HTML, /dataset\.connectionState/);
});

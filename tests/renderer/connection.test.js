'use strict';

const test = require('node:test');
const assert = require('node:assert');

const LyricShConnection = require('../../renderer/connection.js');

class FakeWebSocket {
  constructor(url) {
    this.url = url;
    this.readyState = 0;
    this.sent = [];
    this.closeCount = 0;
    FakeWebSocket.instances.push(this);
  }

  send(data) {
    this.sent.push(data);
  }

  close() {
    this.closeCount += 1;
  }

  emitOpen() {
    if (this.onopen) this.onopen({});
  }

  emitMessage(data) {
    if (this.onmessage) this.onmessage({ data });
  }

  emitClose() {
    if (this.onclose) this.onclose({});
  }

  emitError() {
    if (this.onerror) this.onerror({});
  }
}

FakeWebSocket.instances = [];

function resetSockets() {
  FakeWebSocket.instances.length = 0;
}

function makeTimers() {
  let nextId = 1;
  const timers = new Map();
  return {
    setTimeout(fn, delay) {
      const id = nextId++;
      timers.set(id, { fn, delay });
      return id;
    },
    clearTimeout(id) {
      timers.delete(id);
    },
    size() {
      return timers.size;
    },
    delays() {
      return Array.from(timers.values()).map((t) => t.delay);
    },
    runNext() {
      const entry = timers.entries().next().value;
      if (!entry) return false;
      const [id, timer] = entry;
      timers.delete(id);
      timer.fn();
      return true;
    },
  };
}

function setup(overrides) {
  resetSockets();
  const timers = makeTimers();
  const statuses = [];
  const messages = [];
  const options = Object.assign(
    {
      WebSocket: FakeWebSocket,
      setTimeout: timers.setTimeout,
      clearTimeout: timers.clearTimeout,
      now: () => 100000,
      reconnectDelays: [1000, 2000, 4000, 8000, 15000],
      onStatus: (state, payload) => statuses.push([state, payload]),
      onMessage: (payload) => messages.push(payload),
    },
    overrides || {}
  );
  const conn = new LyricShConnection('ws://test:5006', options);
  return { conn, timers, statuses, messages };
}

test('start opens a socket and reports live on open', () => {
  const { conn, statuses } = setup();
  conn.start();
  assert.equal(FakeWebSocket.instances.length, 1);
  assert.equal(conn.getState(), 'connecting');
  assert.equal(statuses[0][0], 'connecting');
  FakeWebSocket.instances[0].emitOpen();
  assert.equal(conn.getState(), 'live');
  assert.equal(statuses.at(-1)[0], 'live');
});

test('start is idempotent', () => {
  const { conn } = setup();
  conn.start();
  conn.start();
  assert.equal(FakeWebSocket.instances.length, 1);
});

test('a valid message is parsed and forwarded', () => {
  const { conn, messages } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitMessage(JSON.stringify({ status: 'ok', source_fresh: true, current: 'line' }));
  assert.equal(messages.length, 1);
  assert.equal(messages[0].current, 'line');
  assert.equal(conn.getState(), 'live');
});

test('malformed JSON is ignored without throwing', () => {
  const { conn, messages } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  assert.doesNotThrow(() => ws.emitMessage('{not valid json'));
  assert.equal(messages.length, 0);
});

test('close schedules a single reconnect with exponential backoff', () => {
  const { conn, timers } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitClose();
  assert.equal(conn.getState(), 'reconnecting');
  assert.deepEqual(timers.delays(), [1000]);
  timers.runNext();
  assert.equal(FakeWebSocket.instances.length, 2);
  const ws2 = FakeWebSocket.instances[1];
  ws2.emitClose();
  assert.deepEqual(timers.delays(), [2000]);
});

test('a successful open resets the backoff', () => {
  const { conn, timers } = setup();
  conn.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  timers.runNext();
  FakeWebSocket.instances[1].emitClose();
  timers.runNext();
  const ws3 = FakeWebSocket.instances[2];
  ws3.emitOpen();
  assert.equal(conn.getAttempt(), 0);
  ws3.emitClose();
  assert.deepEqual(timers.delays(), [1000]);
});

test('reconnectDelays override the default backoff schedule', () => {
  const { conn, timers } = setup({ reconnectDelays: [500] });
  conn.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  assert.deepEqual(timers.delays(), [500]);
});

test('default reconnect delays match the documented schedule', () => {
  assert.deepEqual(LyricShConnection.DEFAULT_RECONNECT_DELAYS, [1000, 2000, 4000, 8000, 15000]);
});

test('source_fresh false marks the connection stale but still delivers the payload', () => {
  const { conn, messages, statuses } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitMessage(JSON.stringify({ status: 'stale', source_fresh: false }));
  assert.equal(messages.length, 1);
  assert.equal(messages[0].status, 'stale');
  assert.equal(conn.getState(), 'stale');
  assert.equal(statuses.at(-1)[0], 'stale');
  assert.equal(statuses.at(-1)[1].status, 'stale');
});

test('a stale updated_at marks the connection stale and recovers on a fresh one', () => {
  const nowMs = Date.parse('2026-10-18T00:00:10Z');
  const { conn } = setup({ now: () => nowMs, staleAfter: 6000 });
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitMessage(
    JSON.stringify({ source_fresh: true, status: 'ok', updated_at: '2026-10-18T00:00:00Z' })
  );
  assert.equal(conn.getState(), 'stale');
  ws.emitMessage(
    JSON.stringify({ source_fresh: true, status: 'ok', updated_at: '2026-10-18T00:00:09Z' })
  );
  assert.equal(conn.getState(), 'live');
});

test('disconnect cancels a pending reconnect', () => {
  const { conn, timers } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitClose();
  assert.equal(timers.size(), 1);
  conn.disconnect();
  assert.equal(timers.size(), 0);
  assert.equal(FakeWebSocket.instances.length, 1);
});

test('disconnect before close prevents any reconnect', () => {
  const { conn, timers } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  conn.disconnect();
  ws.emitClose();
  assert.equal(timers.size(), 0);
  assert.equal(FakeWebSocket.instances.length, 1);
});

test('error followed by close schedules exactly one reconnect', () => {
  const { conn, timers } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitError();
  ws.emitClose();
  assert.equal(timers.size(), 1);
  timers.runNext();
  assert.equal(FakeWebSocket.instances.length, 2);
});

test('repeated close events do not stack timers', () => {
  const { conn, timers } = setup();
  conn.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitClose();
  ws.emitClose();
  assert.equal(timers.size(), 1);
});

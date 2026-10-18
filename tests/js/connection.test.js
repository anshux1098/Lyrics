"use strict";

const test = require("node:test");
const assert = require("node:assert");

const { resolveWsUrl, createReconnector } = require("../../renderer/connection.js");

const BASE_CONFIG = {
  wsUrl: "auto",
  wsPort: 5006,
  staleAfterMs: 6000,
  reconnectMinMs: 500,
  reconnectMaxMs: 10000,
};

test("resolveWsUrl: file:// page falls back to localhost", () => {
  assert.equal(resolveWsUrl(BASE_CONFIG, { hostname: "", search: "" }), "ws://localhost:5006");
});

test("resolveWsUrl: uses the page hostname", () => {
  assert.equal(
    resolveWsUrl(BASE_CONFIG, { hostname: "media.local", search: "" }),
    "ws://media.local:5006"
  );
});

test("resolveWsUrl: honours an explicit wsUrl in config", () => {
  assert.equal(
    resolveWsUrl(
      { wsUrl: "wss://config.example:8000", wsPort: 5006 },
      { hostname: "page.local", search: "" }
    ),
    "wss://config.example:8000"
  );
});

test("resolveWsUrl: ?ws= query parameter overrides everything", () => {
  const location = {
    hostname: "page.local",
    search: "?ws=" + encodeURIComponent("ws://query.example:7777"),
  };
  assert.equal(
    resolveWsUrl({ wsUrl: "ws://config.example:8000", wsPort: 5006 }, location),
    "ws://query.example:7777"
  );
});

test("resolveWsUrl: invalid wsUrl falls back to the default", () => {
  assert.equal(
    resolveWsUrl(
      { wsUrl: "http://nope", wsPort: 5006 },
      { hostname: "page.local", search: "" }
    ),
    "ws://page.local:5006"
  );
});

test("resolveWsUrl: invalid ?ws= override falls back to the default", () => {
  assert.equal(
    resolveWsUrl(BASE_CONFIG, { hostname: "page.local", search: "?ws=http%3A%2F%2Fnope" }),
    "ws://page.local:5006"
  );
});

test("resolveWsUrl: custom wsPort is used in the default", () => {
  assert.equal(
    resolveWsUrl({ wsUrl: "auto", wsPort: 6000 }, { hostname: "media.local", search: "" }),
    "ws://media.local:6000"
  );
});

class FakeWebSocket {
  constructor(url) {
    this.url = url;
    this.sent = [];
    this.closed = false;
    FakeWebSocket.instances.push(this);
  }

  send(data) {
    this.sent.push(data);
  }

  close() {
    this.closed = true;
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
  FakeWebSocket.instances.length = 0;
  const timers = makeTimers();
  const events = { open: 0, close: 0, error: 0, messages: [] };
  const reconnector = createReconnector(
    Object.assign(
      {
        url: "ws://test:5006",
        WebSocketImpl: FakeWebSocket,
        setTimeoutImpl: timers.setTimeout,
        clearTimeoutImpl: timers.clearTimeout,
        minDelay: 500,
        maxDelay: 10000,
        random: () => 0,
        onOpen: () => {
          events.open += 1;
        },
        onMessage: (event) => {
          events.messages.push(event);
        },
        onClose: () => {
          events.close += 1;
        },
        onError: () => {
          events.error += 1;
        },
      },
      overrides || {}
    )
  );
  return { reconnector, timers, events };
}

test("reconnector: start opens one socket and is idempotent", () => {
  const { reconnector } = setup();
  reconnector.start();
  reconnector.start();
  assert.equal(FakeWebSocket.instances.length, 1);
});

test("reconnector: first close schedules a 500 ms reconnect", () => {
  const { reconnector, timers } = setup();
  reconnector.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  assert.deepEqual(timers.delays(), [500]);
  assert.equal(reconnector.getAttempt(), 1);
});

test("reconnector: a second consecutive close doubles the delay", () => {
  const { reconnector, timers } = setup();
  reconnector.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  timers.runNext();
  assert.equal(FakeWebSocket.instances.length, 2);
  FakeWebSocket.instances[1].emitClose();
  assert.deepEqual(timers.delays(), [1000]);
});

test("reconnector: open resets the backoff to the minimum", () => {
  const { reconnector, timers } = setup();
  reconnector.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  timers.runNext();
  FakeWebSocket.instances[1].emitClose();
  timers.runNext();
  const third = FakeWebSocket.instances[2];
  third.emitOpen();
  assert.equal(reconnector.getAttempt(), 0);
  third.emitClose();
  assert.deepEqual(timers.delays(), [500]);
});

test("reconnector: delays are capped at maxDelay", () => {
  const { reconnector, timers } = setup({ minDelay: 8000, maxDelay: 10000 });
  reconnector.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  assert.deepEqual(timers.delays(), [8000]);
  timers.runNext();
  FakeWebSocket.instances[1].emitClose();
  assert.deepEqual(timers.delays(), [10000]);
  timers.runNext();
  FakeWebSocket.instances[2].emitClose();
  assert.deepEqual(timers.delays(), [10000]);
});

test("reconnector: jitter is applied on top of the base delay", () => {
  const { reconnector, timers } = setup({ random: () => 0.5 });
  reconnector.start();
  FakeWebSocket.instances[0].emitClose();
  assert.deepEqual(timers.delays(), [750]);
});

test("reconnector: stop cancels a pending reconnect", () => {
  const { reconnector, timers } = setup();
  reconnector.start();
  FakeWebSocket.instances[0].emitOpen();
  FakeWebSocket.instances[0].emitClose();
  assert.equal(timers.size(), 1);
  reconnector.stop();
  assert.equal(timers.size(), 0);
  assert.equal(FakeWebSocket.instances.length, 1);
});

test("reconnector: repeated close events never stack timers", () => {
  const { reconnector, timers } = setup();
  reconnector.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitClose();
  ws.emitClose();
  assert.equal(timers.size(), 1);
});

test("reconnector: error does not schedule; error + close create one loop", () => {
  const { reconnector, timers, events } = setup();
  reconnector.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitOpen();
  ws.emitError();
  assert.equal(events.error, 1);
  assert.equal(timers.size(), 0);
  ws.emitClose();
  assert.equal(timers.size(), 1);
  timers.runNext();
  assert.equal(FakeWebSocket.instances.length, 2);
});

test("reconnector: onMessage and send are wired to the socket", () => {
  const { reconnector, events } = setup();
  reconnector.start();
  const ws = FakeWebSocket.instances[0];
  ws.emitMessage("hello");
  assert.equal(events.messages.length, 1);
  assert.equal(events.messages[0].data, "hello");
  assert.equal(reconnector.send("ping"), true);
  assert.deepEqual(ws.sent, ["ping"]);
});

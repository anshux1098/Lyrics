/*
 * LyricSh WebSocket connection with reconnect and staleness tracking.
 *
 * UMD-style: exposes window.LyricShConnection in the browser and
 * module.exports in Node so the same file is testable.
 *
 * Connection states: 'connecting', 'live', 'reconnecting', 'stale'.
 *
 *   var conn = new LyricShConnection(url, {
 *     WebSocket: WebSocket,        // injectable for tests
 *     now: () => Date.now(),       // injectable clock
 *     setTimeout: ..., clearTimeout: ...,
 *     reconnectDelays: [1000, ...],// override backoff schedule
 *     onStatus: (state, payload) => {},
 *     onMessage: (payload) => {},
 *   });
 *   conn.start();
 */
(function (root, factory) {
  if (typeof module === 'object' && module.exports) {
    module.exports = factory();
  } else {
    root.LyricShConnection = factory();
  }
})(typeof self !== 'undefined' ? self : this, function () {
  'use strict';

  var STATES = {
    CONNECTING: 'connecting',
    LIVE: 'live',
    RECONNECTING: 'reconnecting',
    STALE: 'stale'
  };

  var DEFAULT_RECONNECT_DELAYS = [1000, 2000, 4000, 8000, 15000];
  var DEFAULT_STALE_AFTER = 6000;

  function globalConfig() {
    if (typeof window !== 'undefined' && window && window.LyricShConfig) {
      return window.LyricShConfig;
    }
    if (typeof globalThis !== 'undefined' && globalThis && globalThis.LyricShConfig) {
      return globalThis.LyricShConfig;
    }
    return null;
  }

  function LyricShConnection(url, options) {
    options = options || {};

    this.url = url == null ? '' : String(url);
    this.onMessage = typeof options.onMessage === 'function' ? options.onMessage : function () {};
    this.onStatus = typeof options.onStatus === 'function' ? options.onStatus : function () {};

    this.WebSocketImpl =
      options.WebSocket || (typeof WebSocket !== 'undefined' ? WebSocket : null);
    this.now = typeof options.now === 'function' ? options.now : function () { return Date.now(); };
    this.setTimeoutImpl =
      typeof options.setTimeout === 'function'
        ? options.setTimeout
        : function (fn, ms) { return setTimeout(fn, ms); };
    this.clearTimeoutImpl =
      typeof options.clearTimeout === 'function'
        ? options.clearTimeout
        : function (id) { clearTimeout(id); };

    var delays = options.reconnectDelays;
    this.reconnectDelays =
      Array.isArray(delays) && delays.length > 0 ? delays.slice() : DEFAULT_RECONNECT_DELAYS.slice();

    var config = globalConfig();
    if (options.staleAfter != null) {
      this.staleAfter = options.staleAfter;
    } else if (config && typeof config.staleAfter === 'number') {
      this.staleAfter = config.staleAfter;
    } else {
      this.staleAfter = DEFAULT_STALE_AFTER;
    }

    this._socket = null;
    this._timer = null;
    this._state = STATES.CONNECTING;
    this._attempt = 0;
    this._started = false;
    this._stopped = false;
  }

  LyricShConnection.prototype.start = function start() {
    if (this._started || this._stopped) {
      return this;
    }
    if (!this.WebSocketImpl) {
      throw new Error('LyricShConnection: no WebSocket implementation available');
    }
    this._started = true;
    this._state = STATES.CONNECTING;
    this.onStatus(STATES.CONNECTING, null);
    this._open();
    return this;
  };

  LyricShConnection.prototype._open = function _open() {
    var self = this;
    var socket = new this.WebSocketImpl(this.url);
    this._socket = socket;
    socket.onopen = function () { self._handleOpen(socket); };
    socket.onmessage = function (event) { self._handleMessage(socket, event); };
    socket.onclose = function () { self._handleClose(socket); };
    socket.onerror = function () { self._handleError(socket); };
  };

  LyricShConnection.prototype._handleOpen = function _handleOpen(socket) {
    if (socket !== this._socket) {
      return;
    }
    this._attempt = 0;
    this._setState(STATES.LIVE, null);
  };

  LyricShConnection.prototype._handleError = function _handleError(socket) {
    if (socket !== this._socket) {
      return;
    }
    // The reconnect is scheduled by onclose (which always follows onerror for a
    // dropped socket), so error alone must not create a second timer.
    if (this._state !== STATES.RECONNECTING) {
      this._setState(STATES.RECONNECTING, null);
    }
  };

  LyricShConnection.prototype._handleClose = function _handleClose(socket) {
    if (socket !== this._socket) {
      return;
    }
    this._socket = null;
    if (this._stopped) {
      return;
    }
    this._setState(STATES.RECONNECTING, null);
    this._scheduleReconnect();
  };

  LyricShConnection.prototype._scheduleReconnect = function _scheduleReconnect() {
    if (this._stopped || this._timer !== null) {
      return;
    }
    var self = this;
    var index = Math.min(this._attempt, this.reconnectDelays.length - 1);
    var delay = this.reconnectDelays[index];
    this._attempt += 1;
    this._timer = this.setTimeoutImpl(function () {
      self._timer = null;
      if (self._stopped) {
        return;
      }
      self._open();
    }, delay);
  };

  LyricShConnection.prototype._handleMessage = function _handleMessage(socket, event) {
    if (socket !== this._socket) {
      return;
    }
    var payload;
    try {
      payload = JSON.parse(event && typeof event.data === 'string' ? event.data : '');
    } catch (err) {
      return; // malformed payloads are ignored entirely
    }
    if (payload === null || typeof payload !== 'object' || Array.isArray(payload)) {
      return;
    }
    this.onMessage(payload);
    if (this._isStale(payload)) {
      this._setState(STATES.STALE, payload);
    } else {
      this._setState(STATES.LIVE, payload);
    }
  };

  LyricShConnection.prototype._isStale = function _isStale(payload) {
    if (payload.source_fresh === false) {
      return true;
    }
    if (typeof payload.updated_at === 'string') {
      var parsed = Date.parse(payload.updated_at);
      if (!isNaN(parsed) && this.now() - parsed > this.staleAfter) {
        return true;
      }
    }
    return false;
  };

  LyricShConnection.prototype._setState = function _setState(state, payload) {
    var changed = state !== this._state;
    this._state = state;
    if (changed) {
      this.onStatus(state, payload === undefined ? null : payload);
    }
  };

  LyricShConnection.prototype.getState = function getState() {
    return this._state;
  };

  LyricShConnection.prototype.getAttempt = function getAttempt() {
    return this._attempt;
  };

  LyricShConnection.prototype.send = function send(data) {
    if (this._socket && typeof this._socket.send === 'function') {
      this._socket.send(data);
      return true;
    }
    return false;
  };

  LyricShConnection.prototype.disconnect = function disconnect() {
    this._stopped = true;
    if (this._timer !== null) {
      this.clearTimeoutImpl(this._timer);
      this._timer = null;
    }
    var socket = this._socket;
    this._socket = null;
    if (socket) {
      socket.onopen = null;
      socket.onmessage = null;
      socket.onclose = null;
      socket.onerror = null;
      if (typeof socket.close === 'function') {
        try {
          socket.close();
        } catch (err) {
          /* closing an already-closed socket is harmless */
        }
      }
    }
    return this;
  };

  LyricShConnection.prototype.stop = LyricShConnection.prototype.disconnect;

  LyricShConnection.STATES = STATES;
  LyricShConnection.DEFAULT_RECONNECT_DELAYS = DEFAULT_RECONNECT_DELAYS;

  return LyricShConnection;
});

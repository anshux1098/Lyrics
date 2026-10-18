/*
 * LyricSh renderer connection helpers (classic script, testable in Node).
 *
 * Exposes window.resolveWsUrl / window.createReconnector in the browser and
 * module.exports = { resolveWsUrl, createReconnector } in Node.
 */
(function (root, factory) {
  if (typeof module === "object" && module.exports) {
    module.exports = factory();
  } else {
    var api = factory();
    root.resolveWsUrl = api.resolveWsUrl;
    root.createReconnector = api.createReconnector;
  }
})(typeof self !== "undefined" ? self : this, function () {
  "use strict";

  var DEFAULT_PORT = 5006;
  var DEFAULT_HOST = "localhost";

  function isWsUrl(value) {
    return typeof value === "string" && /^wss?:\/\/\S+$/i.test(value.trim());
  }

  function queryWsOverride(search) {
    if (typeof search !== "string" || search.length === 0) {
      return null;
    }
    var query = search.charAt(0) === "?" ? search.slice(1) : search;
    var pairs = query.split("&");
    for (var i = 0; i < pairs.length; i++) {
      var part = pairs[i];
      var eq = part.indexOf("=");
      var key = eq === -1 ? part : part.slice(0, eq);
      if (key === "ws") {
        var raw = eq === -1 ? "" : part.slice(eq + 1);
        try {
          return decodeURIComponent(raw.replace(/\+/g, " "));
        } catch (err) {
          return raw;
        }
      }
    }
    return null;
  }

  function resolveWsUrl(config, location) {
    config = config || {};
    location = location || {};

    var override = queryWsOverride(location.search);
    if (isWsUrl(override)) {
      return override.trim();
    }

    if (isWsUrl(config.wsUrl)) {
      return config.wsUrl.trim();
    }

    var host =
      typeof location.hostname === "string" && location.hostname
        ? location.hostname
        : DEFAULT_HOST;
    var port = config.wsPort || DEFAULT_PORT;
    return "ws://" + host + ":" + port;
  }

  function createReconnector(options) {
    options = options || {};

    var url = options.url;
    var WebSocketImpl = options.WebSocketImpl;
    var setTimeoutImpl =
      options.setTimeoutImpl ||
      function (fn, ms) {
        return setTimeout(fn, ms);
      };
    var clearTimeoutImpl =
      options.clearTimeoutImpl ||
      function (id) {
        clearTimeout(id);
      };
    var onOpen = options.onOpen || function () {};
    var onMessage = options.onMessage || function () {};
    var onClose = options.onClose || function () {};
    var onError = options.onError || function () {};
    var minDelay = options.minDelay != null ? options.minDelay : 500;
    var maxDelay = options.maxDelay != null ? options.maxDelay : 10000;
    var random = options.random || Math.random;

    var socket = null;
    var timer = null;
    var attempt = 0;
    var started = false;
    var stopped = false;

    function delayFor(index) {
      var base = Math.min(minDelay * Math.pow(2, index), maxDelay);
      var jittered = base + base * random();
      return Math.min(Math.round(jittered), maxDelay);
    }

    function connect() {
      if (stopped) {
        return;
      }
      socket = new WebSocketImpl(url);
      socket.onopen = handleOpen;
      socket.onmessage = handleMessage;
      socket.onclose = handleClose;
      socket.onerror = handleError;
    }

    function handleOpen() {
      attempt = 0;
      onOpen();
    }

    function handleMessage(event) {
      onMessage(event);
    }

    function handleError() {
      // onclose schedules the reconnect; error alone must not create a timer.
      onError();
    }

    function handleClose() {
      socket = null;
      if (stopped) {
        return;
      }
      schedule();
    }

    function schedule() {
      if (stopped || timer !== null) {
        return;
      }
      var delay = delayFor(attempt);
      attempt += 1;
      timer = setTimeoutImpl(function () {
        timer = null;
        if (stopped) {
          return;
        }
        connect();
      }, delay);
    }

    function start() {
      if (started || stopped) {
        return;
      }
      started = true;
      connect();
    }

    function stop() {
      stopped = true;
      started = false;
      if (timer !== null) {
        clearTimeoutImpl(timer);
        timer = null;
      }
      var current = socket;
      socket = null;
      if (current) {
        current.onopen = null;
        current.onmessage = null;
        current.onclose = null;
        current.onerror = null;
        if (typeof current.close === "function") {
          try {
            current.close();
          } catch (err) {
            /* closing an already-closed socket is harmless */
          }
        }
      }
    }

    function send(data) {
      if (socket && typeof socket.send === "function") {
        socket.send(data);
        return true;
      }
      return false;
    }

    function getAttempt() {
      return attempt;
    }

    return {
      start: start,
      stop: stop,
      send: send,
      getAttempt: getAttempt
    };
  }

  return {
    resolveWsUrl: resolveWsUrl,
    createReconnector: createReconnector
  };
});

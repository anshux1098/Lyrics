/*
 * LyricSh renderer configuration.
 *
 * A plain browser script (no modules, no Node APIs). It resolves the WebSocket
 * URL and staleness threshold, then exposes the result as a global:
 *
 *   window.LyricShConfig = { wsUrl, staleAfter }
 *
 * Resolution order for wsUrl:
 *   1. ?ws=<url> query parameter (LAN override without editing files)
 *   2. window.LYRICSH_WS_URL
 *   3. window.LYRICSH_CONFIG.wsUrl
 *   4. default: ws://<location.hostname or 127.0.0.1>:<port>
 *
 * Only ws:// and wss:// values are accepted; invalid/empty values fall through.
 * The default port comes from window.LYRICSH_CONFIG.wsPort (default 5006).
 */
(function (global) {
  'use strict';

  var DEFAULT_HOST = '127.0.0.1';
  var DEFAULT_PORT = 5006;
  var DEFAULT_STALE_AFTER = 6000;

  function isNonEmptyString(value) {
    return typeof value === 'string' && value.length > 0;
  }

  function normalizeWsUrl(value) {
    if (typeof value !== 'string') {
      return null;
    }
    var trimmed = value.trim();
    if (!trimmed) {
      return null;
    }
    if (!/^wss?:\/\/.+/i.test(trimmed)) {
      return null;
    }
    return trimmed;
  }

  function existingConfig() {
    if (global.LYRICSH_CONFIG && typeof global.LYRICSH_CONFIG === 'object') {
      return global.LYRICSH_CONFIG;
    }
    return {};
  }

  function locationObject() {
    var loc = global.location;
    if (loc && typeof loc === 'object') {
      return loc;
    }
    return {};
  }

  function hostname() {
    var host = locationObject().hostname;
    if (isNonEmptyString(host)) {
      return host;
    }
    return DEFAULT_HOST;
  }

  function port() {
    var value = existingConfig().wsPort;
    if (typeof value === 'number' && isFinite(value) && value > 0 && Math.floor(value) === value) {
      return value;
    }
    if (typeof value === 'string' && /^\d+$/.test(value) && parseInt(value, 10) > 0) {
      return parseInt(value, 10);
    }
    return DEFAULT_PORT;
  }

  function queryWsUrl() {
    var search = locationObject().search;
    if (typeof search !== 'string' || search.length === 0) {
      return null;
    }
    var query = search.charAt(0) === '?' ? search.slice(1) : search;
    var pairs = query.split('&');
    for (var i = 0; i < pairs.length; i++) {
      var part = pairs[i];
      var eq = part.indexOf('=');
      var key = eq === -1 ? part : part.slice(0, eq);
      if (key === 'ws') {
        var raw = eq === -1 ? '' : part.slice(eq + 1);
        try {
          raw = decodeURIComponent(raw.replace(/\+/g, ' '));
        } catch (err) {
          /* keep the raw value when it is not valid percent-encoding */
        }
        return raw;
      }
    }
    return null;
  }

  function resolveWsUrl() {
    var candidates = [queryWsUrl(), global.LYRICSH_WS_URL, existingConfig().wsUrl];
    for (var i = 0; i < candidates.length; i++) {
      var normalized = normalizeWsUrl(candidates[i]);
      if (normalized) {
        return normalized;
      }
    }
    return 'ws://' + hostname() + ':' + port();
  }

  function parseStaleAfter(value) {
    var num = typeof value === 'string' && value.trim() !== '' ? Number(value) : value;
    if (typeof num === 'number' && isFinite(num) && num > 0) {
      return num;
    }
    return null;
  }

  function resolveStaleAfter() {
    var cfg = existingConfig();
    var resolved = parseStaleAfter(global.LYRICSH_STALE_AFTER);
    if (resolved !== null) {
      return resolved;
    }
    resolved = parseStaleAfter(cfg.staleAfter);
    if (resolved !== null) {
      return resolved;
    }
    resolved = parseStaleAfter(cfg.staleAfterMs);
    if (resolved !== null) {
      return resolved;
    }
    return DEFAULT_STALE_AFTER;
  }

  // Resolve before normalizing the base object so user-provided values are
  // still visible to the resolvers.
  var resolvedWsUrl = resolveWsUrl();
  var resolvedStaleAfter = resolveStaleAfter();

  // Preserve the documented base config object (defaults only fill gaps, so an
  // embedder that set values beforehand keeps them).
  var base = existingConfig();
  global.LYRICSH_CONFIG = {
    wsUrl: base.wsUrl != null ? base.wsUrl : 'auto',
    wsPort: base.wsPort != null ? base.wsPort : DEFAULT_PORT,
    staleAfterMs: base.staleAfterMs != null ? base.staleAfterMs : DEFAULT_STALE_AFTER,
    reconnectMinMs: base.reconnectMinMs != null ? base.reconnectMinMs : 500,
    reconnectMaxMs: base.reconnectMaxMs != null ? base.reconnectMaxMs : 10000
  };

  global.LyricShConfig = {
    wsUrl: resolvedWsUrl,
    staleAfter: resolvedStaleAfter
  };
})(typeof window !== 'undefined' ? window : this);

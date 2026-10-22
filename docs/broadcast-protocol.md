# LyricSh Broadcast Protocol (schema v1)

This document is the contract between the Rainmeter Lua publisher, the Python
transports (WebSocket bridge, UDP broadcaster), and the renderers (browser,
Raspberry Pi).

```
Rainmeter Lua publisher ──writes──▶ <TEMP>\lyricsh_broadcast.json
                                          │
                        ┌─────────────────┴─────────────────┐
                        ▼                                   ▼
              websocket_bridge.py                   udp_broadcaster.py
              (TCP 127.0.0.1:5006)                  (UDP 255.255.255.255:5005)
                        │                                   │
                        ▼                                   ▼
              renderer/display.html                 pi_receiver.py (pygame)
```

The publisher owns the lyric state. Transports only read the destination JSON
file (never `<path>.tmp`), validate it with the shared module `lyricsh_state.py`,
add transport-level freshness, and forward it. Transports do not rewrite lyric
content, with one deliberate exception: a `stale` payload blanks
`prev`/`current`/`next` (see below). The WebSocket bridge logs load errors
(throttled); the UDP broadcaster does not.

## Schema v1 fields

All fields are JSON top-level keys. `source_fresh` / `source_age_ms` are added
by the Python transports; the rest are produced by the Lua publisher.

| Field | Type | Units / values | Notes |
|-------|------|----------------|-------|
| `artist` | string | — | Track artist. Missing becomes `""`. |
| `title` | string | — | Track title. Missing becomes `""`. |
| `prev` | string | — | Previous display line. `""` when no line applies. |
| `current` | string | — | Current display line. `""` when no line applies. |
| `next` | string | — | Next display line. `""` when no line applies. |
| `state` | int | `0`/`1`/`2`/`3` | Playback state, see below. |
| `position` | number | **seconds** | Playback position. Defaults to `0`; negative/non-finite rejected. |
| `duration` | number | **seconds** | Track duration. Defaults to `0`; negative/non-finite rejected. |
| `schema_version` | int | `1` | Missing = v1. Values `<= 1` (including `0`/negative) are accepted and normalized to `1`; values `> 1` are rejected (never broadcast). |
| `sequence` | int | `>= 0` | Publisher change counter, see below. |
| `updated_at` | string\|null | UTC ISO 8601 (`YYYY-MM-DDTHH:MM:SSZ`) | Set on every publication. |
| `status` | string | see enum below | Lyric availability. Derived from `state` when absent. |
| `source_fresh` | bool | — | **Transport-added.** Whether the source file is within the stale window. |
| `source_age_ms` | int\|null | **milliseconds** | **Transport-added.** Age of the source; `null` when unknown. |

Unknown fields are preserved and passed through untouched, so future additions
are forward-compatible.

## `state`

| Value | Meaning |
|-------|---------|
| `0` | stopped |
| `1` | playing |
| `2` | paused |
| `3` | legacy replay/stopped (treated as stopped) |

Any other value, a boolean, or a non-integer is rejected by validation.

## `status`

Publisher-assigned values: `ok`, `fetching`, `instrumental`, `no_lyrics`,
`stopped`, `unavailable`.

Transport-synthesized values:

- `stale` — synthesized by the bridge/broadcaster when the source file has not
  been refreshed within the stale window. Lyrics are blanked; `artist`/`title`
  metadata is preserved.
- `waiting` — sent when no valid source payload has ever been observed (e.g.
  bridge started before Rainmeter wrote its first file).

### Precedence (publisher side, highest first)

1. `unavailable` — the WebNowPlaying `MeasureStatus` reports `0` (no player).
2. `stopped` — `state == 0` (or legacy `state == 3`).
3. `fetching` — lyrics are being downloaded.
4. `ok` — a local or fetched LRC is loaded and a line is active.
5. `instrumental` / `no_lyrics` — lyrics were searched for but none apply.

Full precedence (highest first): `unavailable` > `stopped` > `fetching` > `ok`
> `instrumental`/`no_lyrics`. The transport `stale`/`waiting` states are only
applied when the source itself is missing or too old, and they override the
publisher status for display purposes.

When `status` is absent, validation derives `stopped` for `state` `0`/`3` and
`ok` otherwise.

## `sequence`

`sequence` is the publisher's **meaningful-change counter**, not a transport
sequence number:

- Starts at `0` for the first published payload (do not assume `>= 1`).
- Increments only when the *meaningful signature* changes: `artist`, `title`,
  `prev`, `current`, `next`, `state`, or `status`.
- Does **not** increment for heartbeats, `position`/`duration` progression, or
  `updated_at` changes.
- Resets to `0` when Rainmeter reloads the skin (the Lua script restarts).
- Is opaque to transports; they must not renumber or reorder it.

## `updated_at`

A UTC ISO 8601 timestamp (`os.date('!%Y-%m-%dT%H:%M:%SZ')`) written on **every**
publication, including heartbeats and unchanged content. It records when the
publisher wrote the file; it is not used for freshness decisions.

## Freshness: `source_fresh` / `source_age_ms`

The Python transports add these two fields and overwrite them on every send:

- The **file mtime is authoritative**. `source_age_ms` is computed as
  `now - mtime` (clamped at zero for clock skew). `source_fresh` is
  `source_age_ms <= stale_after * 1000`.
- Freshness is **recomputed at send time**, including heartbeats, so a heartbeat
  sent against an old file reports `source_fresh=false`.
- Malformed writes, truncated JSON, empty files, missing files, and
  permission-denied reads **do not refresh freshness** — the previous mtime is
  retained and ages naturally toward stale.

### Timing constants

| Constant | Value | Meaning |
|----------|-------|---------|
| Publisher heartbeat | 2 s | Rewrite the file when nothing meaningful changed. |
| Stale threshold | 6 s | Age past which a transport marks the source stale. |
| Bridge poll | 0.1 s | How often transports stat/read the file. |
| Bridge client heartbeat | 2 s | Re-send current state to WebSocket clients. |

## Atomic-write gap

The publisher writes to `<path>.tmp`, then removes `<path>` and renames the temp
over it (falling back to a direct write if the rename fails). Between the remove
and the rename the destination file briefly **does not exist**.

Recovery behavior:

- If the transport reads during that gap it sees a missing file and **retains
  the last valid payload and its original mtime** — freshness keeps counting
  down from the last real write, so a brief gap cannot make the source look
  fresher. The bridge logs the missing load (throttled); the UDP broadcaster
  stays quiet.
- If a partial/malformed destination is read, it is rejected and the last valid
  payload is retained.
- Recovery is **immediate only after a stale→fresh transition** (or a real
  content change). A brief gap that does not cross the stale threshold produces
  the same send signature (payload + freshness), so it is not re-emitted
  immediately; the next update waits for the next heartbeat or content change
  (up to 2 s). Transports read only the destination path, never `.tmp`.

## WebSocket transport

- Default bind: `127.0.0.1:5006` (loopback only).
- On connect, the client receives the current enriched state, a `stale`
  payload if the source is old, or a `waiting` payload if no file exists yet.
- A client heartbeat re-sends the current state every 2 s, but only after a
  valid source has been observed. Before that, each client gets the `waiting`
  payload once on connect.
- For LAN access, bind all interfaces and open the firewall (the
  `New-NetFirewallRule` call requires an **elevated** PowerShell):

```powershell
.venv\Scripts\python.exe websocket_bridge.py --host 0.0.0.0 --port 5006
New-NetFirewallRule -DisplayName "LyricSh WS" -Direction Inbound -Protocol TCP -LocalPort 5006 -Action Allow
```

The renderer connects to:

- `renderer/config.js` → `window.LYRICSH_CONFIG.wsUrl` / `wsPort`, or
- a `?ws=ws://host:port` query override, or
- the page hostname with port 5006 (default).

## Pi UDP transport

- Broadcaster destination default: `255.255.255.255:5005` (subnet broadcast).
- Receiver bind default: `0.0.0.0:5005` (all interfaces, `SO_REUSEADDR`).
- UDP is fire-and-forget; periodic 2 s heartbeats make a dropped datagram
  recoverable within one interval.
- The receiver marks the source `stale` after 6 s without a packet. In stale
  mode it blanks the lyric lines but may still show `artist — title` when the
  last payload carried metadata; a fresh packet restores the lines immediately.
- **Datagram size limit.** The broadcaster encodes compact UTF-8 JSON and
  **skips any payload larger than 1,400 bytes** (`MAX_PAYLOAD_BYTES`), logging a
  warning rather than truncating it. A very long lyric line plus metadata can
  exceed this; the same oversized payload keeps being skipped, so heartbeats
  will not recover it until the content shrinks.
- Deployment: `lyricsh_state.py` **must sit alongside** `pi_receiver.py` in the
  same directory, since the receiver imports it as the shared protocol module.
  No repo checkout is required on the Pi.
- `pygame` is used **only for display** (`pi_receiver.py` imports it lazily
  inside `main()`); the state machine and protocol logic are importable without
  a display server.

```powershell
# PC (broadcaster)
.venv\Scripts\python.exe udp_broadcaster.py
```

```bash
# Pi (receiver)
python3 pi_receiver.py --host 0.0.0.0 --port 5005
```

## Compatibility rules

- Payloads that omit the newer fields (`schema_version`, `sequence`,
  `updated_at`, `status`) are accepted and defaulted; they are treated as v1.
- `schema_version <= 1` (including `0`/negative) is accepted and normalized to
  `1`; `schema_version > 1` is rejected and never broadcast.
- Unknown/extra fields are preserved on the wire.
- The transports do not rewrite lyric content, except that a synthesized `stale`
  payload blanks `prev`/`current`/`next`. They add and refresh `source_fresh` /
  `source_age_ms` and may synthesize `stale` / `waiting`.

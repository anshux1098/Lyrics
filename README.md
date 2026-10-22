# LyricSh — Wall Lyric Projector

A Bluetooth/WiFi lyric projector that shows synced, beautifully-rendered lyrics on your wall.

Your existing Rainmeter skin (MinimalLyrics) stays as the "brain". LyricSh adds
a transport layer and display renderers on top of it.

```
Apple Music → Rainmeter (WebNowPlaying) → Lua publisher → JSON file
            → WebSocket bridge / UDP broadcaster → Browser / Pi → Projector
```

See `docs/broadcast-protocol.md` for the payload contract.

## What changed in Batch 1

- The active Lua engine (`MinimalLyrics/@Resources/Scripts/Lyrics.lua`) now
  publishes lyric state to `%LOCALAPPDATA%\Temp\lyricsh_broadcast.json` on every
  meaningful change, plus a 2 s heartbeat.
- A shared protocol module (`lyricsh_state.py`) validates payloads and computes
  freshness (mtime-based, 6 s stale window) for every transport.
- The WebSocket bridge (`websocket_bridge.py`) is configurable and tolerant of
  malformed/missing files.
- The UDP broadcaster (`udp_broadcaster.py`) adds heartbeats so the Pi recovers
  from lost datagrams.
- Both transports add `source_fresh` / `source_age_ms` to the payloads they send.
- The browser renderer reconnects with exponential backoff and shows
  waiting/stale/instrumental states distinctly from lyric content.
- The Pi receiver (`pi_receiver.py`) tracks freshness and never displays stale
  lyrics.

## Quick start

Prerequisite: create the x64 Python 3.13 environment and install the pinned
dependencies first (see *Development environment*); the bridge command below
uses it.

1. **Publisher (Rainmeter).** Load the MinimalLyrics skin. The Lua engine writes
   the broadcast JSON automatically. (See *Deployment* to update the live skin.)
2. **Bridge.**

   ```powershell
   .venv\Scripts\python.exe websocket_bridge.py
   ```

3. **Renderer.** Open `renderer/display.html` in Chrome and press F11. It
   connects to `ws://localhost:5006` by default.

For the Pi path instead, run `udp_broadcaster.py` on the PC and `pi_receiver.py`
on the Pi.

## Development environment

The default Windows Python may be ARM64, which has **no `lupa` wheel**. Use an
x64 Python 3.13 for the test environment:

```powershell
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt
```

Dependencies are pinned: `requirements.txt` (`websockets==17.2`) and
`requirements-dev.txt` (adds test-only `lupa==2.8`). Run the test suites:

```powershell
.venv\Scripts\python.exe -m unittest discover -s tests -v
node --check renderer/connection.js
node --test tests/js/connection.test.js
```

## Configuration

The Python components read environment variables as defaults; CLI flags override them.

### WebSocket bridge (`websocket_bridge.py`)

| Env | Flag | Default | Purpose |
|-----|------|---------|---------|
| `LYRICSH_WS_HOST` | `--host` | `127.0.0.1` | Bind interface (`0.0.0.0` for LAN). |
| `LYRICSH_WS_PORT` | `--port` | `5006` | TCP port. |
| `LYRICSH_BROADCAST_FILE` | `--file` / `--broadcast-file` | `%LOCALAPPDATA%\Temp\lyricsh_broadcast.json` | Source JSON. |
| `LYRICSH_STALE_AFTER` | `--stale-after` | `6.0` | Stale threshold (s). |
| `LYRICSH_POLL_INTERVAL` | `--poll` / `--poll-interval` | `0.1` | Poll interval (s). |
| — | `--heartbeat` | `2.0` | Client heartbeat (s). |
| — | `--log-level` | `INFO` | Logging level. |

### Renderer (`renderer/config.js`)

`window.LYRICSH_CONFIG = { wsUrl, wsPort, staleAfterMs, reconnectMinMs, reconnectMaxMs }`.
An explicit `wsUrl` is honoured; the `?ws=ws://host:port` query parameter
overrides everything (e.g. `display.html?ws=ws://<pc-ip>:5006`).

### UDP broadcaster (`udp_broadcaster.py`)

| Env | Flag | Default | Purpose |
|-----|------|---------|---------|
| `LYRICSH_UDP_HOST` | `--host` / `--destination` | `255.255.255.255` | Destination address. |
| `LYRICSH_UDP_PORT` | `--port` | `5005` | Destination port. |
| `LYRICSH_BROADCAST_FILE` | `--file` | `%LOCALAPPDATA%\Temp\lyricsh_broadcast.json` | Source JSON. |
| `LYRICSH_UDP_POLL` | `--poll` | `0.1` | Poll interval (s). |
| `LYRICSH_UDP_HEARTBEAT` | `--heartbeat` | `2.0` | Heartbeat (s). |
| `LYRICSH_UDP_STALE_AFTER` | `--stale-after` | `6.0` | Stale threshold (s). |

### Pi receiver (`pi_receiver.py`)

| Env | Flag | Default | Purpose |
|-----|------|---------|---------|
| `LYRICSH_UDP_HOST` | `--host` | `0.0.0.0` | Bind interface. |
| `LYRICSH_UDP_PORT` | `--port` | `5005` | UDP port. |
| `LYRICSH_STALE_AFTER` | `--stale-after` | `6.0` | Stale threshold (s). |

### Publisher (Lua)

`LYRICSH_BROADCAST_FILE` overrides the output path; `LYRICSH_LOG_FILE` overrides
the error log path (`%TEMP%\lyricsh_engine.log` by default).

## Deployment to the live Rainmeter skin

1. **Back up first.** Copy the live skin files to a timestamped folder:

   ```powershell
   $ts = Get-Date -Format "yyyyMMdd-HHmmss"
   $dst = "$env:TEMP\lyricsh_backups\$ts"
   New-Item -ItemType Directory -Path $dst -Force | Out-Null
   Copy-Item "$env:USERPROFILE\Documents\Rainmeter\Skins\MinimalLyrics\Lyrics.ini" $dst
   Copy-Item "$env:USERPROFILE\Documents\Rainmeter\Skins\MinimalLyrics\@Resources\Scripts\Lyrics.lua" $dst
   ```

2. Copy the updated `MinimalLyrics/Lyrics.ini` and
   `MinimalLyrics/@Resources/Scripts/Lyrics.lua` into the live skin folder.
3. **Preserve UTF-16.** `Lyrics.lua` must stay UTF-16 LE with a BOM. Copy it with
   a tool that preserves bytes (e.g. `Copy-Item`); do not open/save it in a
   UTF-8 editor.
4. In Rainmeter, right-click the skin → *Refresh skin* to reload the Lua engine.

Verify the file encoding after copying:

```powershell
$b = [IO.File]::ReadAllBytes("$env:USERPROFILE\Documents\Rainmeter\Skins\MinimalLyrics\@Resources\Scripts\Lyrics.lua")
'{0:X2} {1:X2}' -f $b[0], $b[1]   # expect: FF FE
```

Roll back by copying the backup files over the live skin and refreshing.

## Troubleshooting

- **Renderer says "waiting for lyrics..."** — no valid source file yet. Confirm
  Rainmeter is running the skin and the JSON file exists.
- **Renderer/Pi says stale / "Connection lost"** — the source stopped updating
  for more than 6 s (Rainmeter closed or reloading, the publisher is erroring,
  or the broadcast path is wrong). Check Rainmeter and `%TEMP%\lyricsh_engine.log`.
- **LAN browser can't connect** — the bridge binds `127.0.0.1` by default. Start
  it with `--host 0.0.0.0` and add the inbound TCP firewall rule for port 5006;
  then use `?ws=ws://<pc-ip>:5006`.
- **JSON file missing or momentarily absent** — the publisher writes `.tmp` then
  replaces the destination; the transports retain the last valid payload across
  this brief gap. If it stays missing, check `LYRICSH_BROADCAST_FILE`, that the
  directory exists, and the engine log.
- **Sequence resets / starts at 0** — expected. `sequence` counts meaningful
  changes and resets whenever Rainmeter reloads the skin; it is not a transport
  counter.

## Manual verification checklist

The following require hardware/interactive sessions and are **not** covered by
the automated suite:

1. Deploy the updated skin to Rainmeter; play Apple Music; confirm the JSON
   updates on track/lyric/pause/stop transitions and every ~2 s.
2. Open the renderer locally; verify the initial state and recovery after
   restarting the bridge.
3. LAN browser test with `--host 0.0.0.0` and a firewall rule.
4. Pi test with the UDP broadcaster; kill/restart Rainmeter and confirm
   stale/waiting/recovery.
5. Confirm the local Rainmeter 3-line display and fades still work.

## Pi hardware (deferred)

Shopping list and enclosure work for the physical build are deferred to a later
batch; only the software receiver (`pi_receiver.py`) is in scope for Batch 1.

# MinimalLyrics & LyricSh

A multi-platform synchronized lyrics suite for desktop wallpapers, overlays, OBS streams, Wallpaper Engine, and Raspberry Pi wall projectors.

Works with **Apple Music**, **Spotify**, **YouTube / browsers**, and any Windows media player—with **zero manual setup** via native Windows GSMTC or **Rainmeter (`WebNowPlaying`)**.

```
Media Player (Apple Music / Spotify / Chrome / Edge)
  ├──► minimal-lyrics-rune (Native Rust GPU Desktop Wallpaper Widget — zero dependencies)
  ├──► lyricsh_standalone.py (Rainmeter-free Python Overlay / Terminal TUI / Headless Daemon)
  └──► Rainmeter MinimalLyrics Skin (Lua 40fps HUD)
           └──► %LOCALAPPDATA%\Temp\lyricsh_broadcast.json
                   ├──► websocket_bridge.py ──► renderer/display.html (Browser / OBS / Wallpaper Engine)
                   └──► udp_broadcaster.py  ──► pi_receiver.py (Raspberry Pi Wall Projector)
```

---

## Choose Your Setup

| Component | Best For | Dependencies | Key Highlights |
| :--- | :--- | :--- | :--- |
| **[Native Rust GPU App](minimal-lyrics-rune/)** | Everyday desktop use | None (standalone `.exe`) | Apple-Music-style whole-word glow & vertical spring glide, pinned behind apps on wallpaper (`HWND_BOTTOM`), click-through gaming lock, tray menu, 7-line drawer |
| **[Rainmeter Skin](MinimalLyrics/)** | Existing Rainmeter users | Rainmeter + WebNowPlaying | 40fps cubic fade, karaoke inline highlight, click-to-seek, scroll-wheel offset saving |
| **[Standalone Python](lyricsh_standalone.py)** | Rainmeter-free GUI, TUI, or headless publisher | Python 3.13+ | Desktop overlay, terminal karaoke (`--tui`), headless broadcast daemon (`--headless`), `.exe` packager (`build_exe.py`) |
| **[Web / OBS / Wallpaper Engine](renderer/)** | Streams, browsers, Wallpaper Engine | Python WebSocket bridge | Auto-reconnect, `?obs=1` transparent background, `?theme=light`, `?align=left`, `project.json` |
| **[Raspberry Pi Projector](pi_receiver.py)** | Wall lyric projection | Python on PC + Pi | UDP broadcast + 2 s heartbeats + 6 s stale-detection recovery |

---

## Core Lyric Engine (`LyricResolver` + Multi-Provider Waterfall)

Both the Lua engine, Python standalone (`lyricsh_normalizer.py`), and Rust binary (`minimal-lyrics-rune/src/resolver.rs`) implement the same 4-stage metadata resolver and 3-provider fetcher:

1. **4-Stage `LyricResolver` Metadata Normalizer**
   - Cleans Apple Music's `"Artist — Album"` strings, YouTube `"- Topic"` / `"VEVO"` / `"Official"` channels, and pipe/bracket video noise (`(Official Audio)`, `[Full Song]`, `4K`, etc.).
   - Preserves song-specific tags (`(Remix)`, `(Live)`, `(Acoustic)`, `(Slowed + Reverb)`, `(Unplugged)`, `(Reprise)`) first, falling back to stripped core titles and primary artist extraction (`&`, `,`, `/`, `x`, `feat.`, `with`).
   - Built-in label detection and normalization for Western, **Hindi**, **Punjabi**, **Bollywood** (`(From "Movie")`), and **Ghazal** tracks.
   - Preserves real leading parenthesized titles such as `(Don't Fear) The Reaper`.
2. **3-Provider Synced Lyrics Waterfall**
   - **LRCLIB** (with Enhanced LRC `<mm:ss.xx>` word timing & `[offset:ms]` support) → **Musixmatch** (tokenized + rate-limited) → **NetEase Cloud Music**.
   - Automatic `[offset:...]` LRC persistence when you nudge sync timing, intro/instrumental break indicators (`♪ • • •`), and `+1.35s` predictive line lead so transitions feel responsive.

---

## 1. Native Rust GPU Desktop App (`minimal-lyrics-rune`)

Built on [Rune](https://github.com/anomalyco/rune) with native WinRT GSMTC (`windows::Media::Control`)—eliminating Python and PowerShell child processes.

### Features
- **Desktop Wallpaper Layer (`HWND_BOTTOM`):** Pinned behind open applications by default so it sits on your wallpaper rather than floating over browsers/games (toggleable to Always-on-Top via `A` or tray).
- **Apple-Music-Style Smooth Motion:** Whole-word opacity/luminance interpolation (no harsh mid-word cuts), critically-damped springs (`Spring::new(0.42, 0.0)`), multi-line wrapping (`.max_lines(2)`), and DWM display-rate updates.
- **Auto-Hide When Idle & Clean Toolbar:** Completely invisible when nothing is playing/paused; control pills (`-0.25s`, `+0.00s`, `+0.25s`, `7L/3L`, `Dark/Light`, `Look Mode`, `Lock`) fade in only on hover.
- **3 Visual Modes:** `Minimal` (text only on wallpaper), `Frosted Glass` (translucent card, `--gpu-blur` enables real-time D3D12 backdrop blur), and `Studio Card` (high-contrast card + progress bar).
- **Expandable 7-Line Drawer (`E` or Double-Click):** Click any lyric line to seek directly via Windows GSMTC.
- **Single-Instance & Gaming Lock (`Ctrl+Shift+L`):** Prevents duplicate windows and lets mouse clicks pass straight through while gaming or working.

### Running & Building from Source

```powershell
# Run the compiled release binary (after building from source below)
Start-Process ".\minimal-lyrics-rune\target\release\minimal-lyrics-rune.exe"

# Enable real-time GPU backdrop blur
Start-Process ".\minimal-lyrics-rune\target\release\minimal-lyrics-rune.exe" -ArgumentList "--gpu-blur"
```

To build `minimal-lyrics-rune` from source:

```powershell
# 1. Clone Rune alongside minimal-lyrics-rune/
git clone https://github.com/anomalyco/rune.git rune

# 2. Apply the Windows AlwaysOnBottom (HWND_BOTTOM) desktop-pinning patch
git -C rune apply ..\minimal-lyrics-rune\patches\rune-always-on-bottom.patch

# 3. Build and test release binary
cd minimal-lyrics-rune
cargo test --release
cargo build --release
```

### Keyboard Shortcuts & Tray Controls

| Input | Action |
| :--- | :--- |
| **Drag card** | Reposition widget (saved automatically to `%LOCALAPPDATA%\Temp\lyricsh_rune_settings.json`) |
| **`Ctrl + Shift + L`** / Tray left-click | Toggle **Click-Through Lock** |
| **Double-click active line** / **`E`** | Toggle **Compact (3-Line)** ↔ **Expanded (7-Line Click-to-Seek)** |
| **`A`** / Tray menu | Toggle **Desktop Wallpaper (`HWND_BOTTOM`)** ↔ **Always on Top** |
| **`M`** / Tray menu | Cycle look mode (`Minimal` → `Frosted Glass` → `Studio Card`) |
| **`T`** / Tray menu | Toggle Light / Dark ink |
| **`G`** | Toggle GPU backdrop blur (`--gpu-blur`) |
| **`H`** | Pin / unpin hover toolbar |
| **`[` / `]` / `0`** | Nudge sync offset `-0.25s` / `+0.25s` / reset (`0.00s`) |
| **`R`** / Tray menu | Clear cache & re-fetch lyrics for current track |

---

## 2. Rainmeter Skin (`MinimalLyrics`)

### Quick Setup & Deployment
1. Install [Rainmeter](https://www.rainmeter.net/) and the [WebNowPlaying](https://github.com/keifufu/WebNowPlaying-Redux) plugin.
2. Copy `MinimalLyrics/` into `%USERPROFILE%\Documents\Rainmeter\Skins\MinimalLyrics`.
3. Refresh Rainmeter and load `MinimalLyrics\Lyrics.ini`.

> **Important encoding rule:** `MinimalLyrics\@Resources\Scripts\Lyrics.lua` **must remain UTF-16 LE with BOM (`FF FE`)** for Rainmeter. Copy it cleanly with `Copy-Item` (never re-save it as UTF-8). Verified automatically by `tests/test_encoding.py`.

```powershell
# Verify UTF-16 LE BOM after copying:
$b = [IO.File]::ReadAllBytes("$env:USERPROFILE\Documents\Rainmeter\Skins\MinimalLyrics\@Resources\Scripts\Lyrics.lua")
'{0:X2} {1:X2}' -f $b[0], $b[1]   # Expected: FF FE
```

### Skin Controls
- **Scroll Up / Down:** Nudge sync offset (`+0.25s` / `-0.25s`) & save `[offset:ms]` into the cached `.lrc` file.
- **Middle-Click:** Reset offset to `0.00s`.
- **Click Prev / Next Line:** Seek directly to previous / next lyric line.
- **Right-Click Context Menu:** Re-fetch lyrics, Reset offset, Toggle Light/Dark ink theme, Toggle Auto-Hide When Stopped (`HideWhenStopped=1` by default), Open cached lyrics folder.

---

## 3. Standalone Python Engine (`lyricsh_standalone.py`)

Runs the full resolver, 3-provider fetcher, WinRT GSMTC reader, and atomic `lyricsh_broadcast.json` publisher **without Rainmeter**:

```powershell
# Create x64 Python 3.13 environment
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt

# 1. Transparent Desktop Overlay (default)
.venv\Scripts\python.exe lyricsh_standalone.py

# 2. Terminal Live Karaoke TUI
.venv\Scripts\python.exe lyricsh_standalone.py --tui

# 3. Headless Daemon (for OBS / Browser / Raspberry Pi)
.venv\Scripts\python.exe lyricsh_standalone.py --headless

# Package into a single-file dist\MinimalLyrics.exe via PyInstaller
.venv\Scripts\python.exe build_exe.py
```

---

## 4. Browser, OBS, Wallpaper Engine & Wall Projector

Run either Rainmeter or `lyricsh_standalone.py --headless` alongside `websocket_bridge.py` (or `udp_broadcaster.py` for the Pi):

```powershell
.venv\Scripts\python.exe websocket_bridge.py
```

Then open [renderer/display.html](renderer/display.html) (`ws://127.0.0.1:5006` by default):

- **Fullscreen Wall / Projector:** `renderer/display.html` (press `F11`)
- **OBS Browser Source (transparent, no status bar):** `display.html?obs=1`
- **Light Wallpaper / Left-Aligned Overlay:** `display.html?obs=1&theme=light&align=left`
- **Remote / LAN Screen:** `display.html?ws=ws://<pc-ip>:5006` (run bridge with `--host 0.0.0.0`)
- **Wallpaper Engine:** Import `renderer/project.json` directly into Wallpaper Engine.

### Configuration Tables

See [`docs/broadcast-protocol.md`](docs/broadcast-protocol.md) for the full JSON schema (`schema_version: 1`).

#### WebSocket Bridge (`websocket_bridge.py`)

| Env | Flag | Default | Purpose |
| :--- | :--- | :--- | :--- |
| `LYRICSH_WS_HOST` | `--host` | `127.0.0.1` | Bind interface (`0.0.0.0` for LAN) |
| `LYRICSH_WS_PORT` | `--port` | `5006` | WebSocket port |
| `LYRICSH_BROADCAST_FILE` | `--file` / `--broadcast-file` | `%LOCALAPPDATA%\Temp\lyricsh_broadcast.json` | Source JSON file |
| `LYRICSH_STALE_AFTER` | `--stale-after` | `6.0` | Stale threshold (s) |
| `LYRICSH_POLL_INTERVAL` | `--poll` / `--poll-interval` | `0.1` | Poll interval (s) |
| — | `--heartbeat` | `2.0` | Heartbeat interval (s) |

#### UDP Broadcaster & Pi Receiver (`udp_broadcaster.py` / `pi_receiver.py`)

| Env | Flag | Default (Broadcaster / Pi) | Purpose |
| :--- | :--- | :--- | :--- |
| `LYRICSH_UDP_HOST` | `--host` | `255.255.255.255` / `0.0.0.0` | Destination / bind IP |
| `LYRICSH_UDP_PORT` | `--port` | `5005` | UDP port |
| `LYRICSH_STALE_AFTER` | `--stale-after` | `6.0` | Stale threshold (s) |

---

## Development & Test Suites

All automated tests cover Lua encoding/publishing (`lupa`), metadata normalization, protocol validation, bridges, JavaScript reconnection, and Rust UI/GSMTC/animation logic:

```powershell
# Python suite (141 tests: Lua engine, normalizer, standalone, state, bridges, Pi receiver)
.venv\Scripts\python.exe -m unittest discover -s tests -v

# Renderer JS syntax & unit suite (17 tests)
node --check renderer/connection.js
node --test tests/js/connection.test.js

# Rust GPU app release tests (5 tests)
cd minimal-lyrics-rune
cargo test --release
```

> **Note:** On Windows ARM64 machines, use an **x64 Python 3.13** interpreter for `.venv` so the `lupa==2.8` wheel installs cleanly.

---

## Repository Layout

```text
lyricsh/
├── MinimalLyrics/                 # Rainmeter skin (Lyrics.ini, UTF-16LE Lyrics.lua, cache)
├── minimal-lyrics-rune/           # Native Rust GPU desktop app (src/main.rs, gsmtc.rs, resolver.rs, patches/)
├── renderer/                      # HTML/JS display for Browser, OBS, & Wallpaper Engine
├── docs/                          # Broadcast protocol spec & architecture reports
├── tests/                         # Python (unittest + lupa) & Node.js tests
├── lyricsh_normalizer.py          # Shared 4-stage metadata normalizer
├── lyricsh_standalone.py          # Rainmeter-free GUI overlay, terminal TUI, headless daemon
├── lyricsh_state.py               # Shared broadcast payload schema & freshness validator
├── websocket_bridge.py            # Async WebSocket bridge
├── udp_broadcaster.py             # PC-to-Pi UDP broadcaster
├── pi_receiver.py                 # Raspberry Pi UDP receiver display
└── build_exe.py                   # PyInstaller one-file executable packager
```

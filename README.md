<div align="center">

# MinimalLyrics & LyricSh

**Apple-Music-grade synchronized desktop lyrics for Windows — native Rust GPU widget, Rainmeter skin, standalone Python app, OBS overlay & Raspberry Pi wall projector.**

[![CI](https://github.com/anshux1098/Lyrics/actions/workflows/ci.yml/badge.svg)](https://github.com/anshux1098/Lyrics/actions/workflows/ci.yml)
[![Release](https://img.shields.io/github/v/release/anshux1098/Lyrics?label=Release&color=e11d48)](https://github.com/anshux1098/Lyrics/releases/latest)
[![License: MIT](https://img.shields.io/badge/License-MIT-blue.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11%20%7C%20Pi-0078D6.svg)](#choose-your-setup)
[![Built With](https://img.shields.io/badge/Rust-D3D12%20%2B%20WinRT-orange.svg)](minimal-lyrics-rune/)

[Download Latest `.exe`](https://github.com/anshux1098/Lyrics/releases/latest) · [Features](#visual-showcase) · [Architecture](#architecture) · [Build from Source](#1-native-rust-gpu-app-minimal-lyrics-rune) · [Contributing](CONTRIBUTING.md)

</div>

---

## Visual Showcase

| Frosted Glass (Devanagari & Hindi) | Studio Card (Ghazal + Progress) |
| :---: | :---: |
| ![Frosted Glass Mode — Hindi Devanagari whole-word highlight](docs/images/frosted-glass.png) | ![Studio Card Mode — Jagjit Singh Ghazal with progress bar](docs/images/studio-card.png) |

| Light Wallpaper Theme (Punjabi) |
| :---: |
| ![Light Wallpaper Mode — Diljit Dosanjh](docs/images/light-wallpaper.png) |

> Every screenshot above is rendered directly at **2× HiDPI** via the native Direct3D 12 GPU renderer (`minimal-lyrics-rune`), featuring whole-word smoothstep luminance highlighting, multi-line `.max_lines(2)` wrapping, and an auto-hiding hover toolbar.

---

## Architecture

Works out-of-the-box with **Apple Music**, **Spotify**, **YouTube / Chrome / Edge**, and any Windows GSMTC-compatible media player.

```text
Media Player (Apple Music / Spotify / Browser)
  ├──► minimal-lyrics-rune      (Native Rust D3D12 GPU + WinRT GSMTC — zero external deps)
  ├──► lyricsh_standalone.py    (Rainmeter-free Python Overlay / Terminal TUI / Daemon)
  └──► Rainmeter MinimalLyrics  (Lua 40fps Engine)
           └──► %LOCALAPPDATA%\Temp\lyricsh_broadcast.json  (Atomic schema v1)
                   ├──► websocket_bridge.py ──► renderer/display.html  (Browser / OBS / Wallpaper Engine)
                   └──► udp_broadcaster.py  ──► pi_receiver.py         (Raspberry Pi Projector)
```

---

## Choose Your Setup

| Mode | Best For | Runtime Dependencies | Highlights |
| :--- | :--- | :--- | :--- |
| **[Native Rust GPU App](minimal-lyrics-rune/)** | Everyday Windows desktop use | **None** (`MinimalLyrics-Rune-win64.exe`) | Desktop-pinned (`HWND_BOTTOM`), Apple-Music word glow & spring glide, 3 look modes, gaming click-through lock, 7-line seek drawer |
| **[Rainmeter Skin](MinimalLyrics/)** | Existing Rainmeter setups | Rainmeter + WebNowPlaying | 40fps cubic fade, inline karaoke highlight, click-to-seek, scroll-wheel offset persistence |
| **[Standalone Python](lyricsh_standalone.py)** | Rainmeter-free GUI, CLI, or daemon | Python 3.13+ | Desktop overlay, terminal karaoke (`--tui`), headless daemon (`--headless`), `.exe` builder (`build_exe.py`) |
| **[Web / OBS / Wallpaper Engine](renderer/)** | Streams & live wallpapers | Python WebSocket bridge | Transparent `?obs=1`, `?theme=light`, `?align=left`, exponential backoff reconnect, `project.json` |
| **[Raspberry Pi Projector](pi_receiver.py)** | Wall / room lyric projection | Python on PC + Pi | UDP broadcast, 2 s heartbeat recovery, 6 s stale-payload protection |

---

## Core Lyric Engine (`LyricResolver` + Waterfall)

Shared across Rust (`minimal-lyrics-rune/src/resolver.rs`), Python (`lyricsh_normalizer.py`), and Lua (`MinimalLyrics/@Resources/Scripts/Lyrics.lua`):

- **4-Stage Metadata Normalization**
  - Parses Apple Music `"Artist — Album"` strings, strips YouTube `"- Topic"` / `"VEVO"` / `"Official"` channel noise and video/audio brackets (`(Official Audio)`, `[Full Song]`, `4K`), while keeping meaningful version tags (`Remix`, `Live`, `Acoustic`, `Unplugged`, `Slowed`, `Reprise`) on first pass.
  - Falls back cleanly across primary artist extraction (`&`, `,`, `/`, `x`, `feat.`, `with`) and embedded `"Artist - Title"` parsing for label channels.
  - Tuned for **Western, Hindi, Punjabi, Bollywood (`(From "...")`), and Ghazal** catalogs while preserving parenthesized titles like `(Don't Fear) The Reaper`.
- **3-Provider Synced Waterfall:** **LRCLIB** (with Enhanced LRC `<mm:ss.xx>` word timestamps) → **Musixmatch** (rate-limited token pool) → **NetEase Cloud Music**.
- **Predictive Sync & Persistence:** `+1.35s` responsive lead, animated instrumental/intro markers (`♪ • • •`), and automatic `[offset:ms]` persistence inside cached `.lrc` files.

---

## 1. Native Rust GPU App (`minimal-lyrics-rune`)

### Quick Install (Pre-Built Binary)
1. Download **`MinimalLyrics-Rune-win64.exe`** from **[GitHub Releases](https://github.com/anshux1098/Lyrics/releases/latest)** *(verify with `SHA256SUMS.txt` if desired)*.
2. Double-click to run — it automatically docks behind application windows on your desktop wallpaper and stays hidden whenever nothing is playing.

```powershell
# Standard low-RAM glass mode
Start-Process ".\MinimalLyrics-Rune-win64.exe"

# Enable real-time Direct3D 12 backdrop blur
Start-Process ".\MinimalLyrics-Rune-win64.exe" -ArgumentList "--gpu-blur"
```

### Why It Feels Like Apple Music
- **Desktop-Only Z-Order (`HWND_BOTTOM`):** Sits cleanly on your wallpaper behind Chrome, VS Code, Apple Music, and games by default (press **`A`** or use the System Tray menu to toggle Always-on-Top).
- **Whole-Word Smoothstep Sweep:** Uses layout-invariant color `Span`s so words illuminate cleanly without chopping mid-word or shifting kerning.
- **Critically-Damped Springs (`Spring::new(0.42, 0.0)`):** Pairs vertical glide + opacity transitions with DWM display-rate updates.
- **Auto-Hide Idle & Single-Instance Lock:** Completely transparent when stopped/paused, rejects placeholder metadata (`0`, `Not Playing`), and enforces one process via `rune::single_instance`.

### Keyboard Shortcuts & Tray Controls

| Input | Action |
| :--- | :--- |
| **Drag card** | Reposition widget (persisted to `%LOCALAPPDATA%\Temp\lyricsh_rune_settings.json`) |
| **Hover card** | Fade in control pills (auto-hides on mouse leave) |
| **`Ctrl + Shift + L`** / Tray click | Toggle **Click-Through Gaming Lock** |
| **Double-click active line** / **`E`** | Toggle **Compact (3-Line)** ↔ **Expanded (7-Line Click-to-Seek)** |
| **`A`** / Tray menu | Toggle **Desktop Wallpaper (`HWND_BOTTOM`)** ↔ **Always on Top** |
| **`M`** / Tray menu | Cycle look mode (`Minimal` → `Frosted Glass` → `Studio Card`) |
| **`T`** / Tray menu | Toggle Light / Dark ink |
| **`G`** | Toggle GPU backdrop blur (`--gpu-blur`) |
| **`H`** | Pin / unpin hover toolbar |
| **`[` / `]` / `0`** | Nudge sync offset `-0.25s` / `+0.25s` / reset (`0.00s`) |
| **`R`** / Tray menu | Clear cache & re-fetch lyrics |

### Build from Source

```powershell
# 1. Clone this repository
git clone https://github.com/anshux1098/Lyrics.git
cd Lyrics

# 2. Clone upstream Rune (pinned revision) & apply Windows desktop-pinning patch
git clone https://github.com/anomalyco/rune.git rune
git -C rune checkout 353829be7e704f6df380a6159103a0918a080690
git -C rune apply ../minimal-lyrics-rune/patches/rune-always-on-bottom.patch

# 3. Test & compile lean release binary
cd minimal-lyrics-rune
cargo test --release
cargo build --release
```

---

## 2. Rainmeter Skin (`MinimalLyrics`)

1. Install [Rainmeter](https://www.rainmeter.net/) and [WebNowPlaying](https://github.com/keifufu/WebNowPlaying-Redux).
2. Download `MinimalLyrics-Rainmeter-Skin.zip` from **[Releases](https://github.com/anshux1098/Lyrics/releases/latest)** (or copy `MinimalLyrics/`) to `%USERPROFILE%\Documents\Rainmeter\Skins\MinimalLyrics`.
3. Right-click Rainmeter → **Refresh all** → load `MinimalLyrics\Lyrics.ini`.

> **Encoding requirement:** `MinimalLyrics/@Resources/Scripts/Lyrics.lua` must stay **UTF-16 LE with BOM (`FF FE`)**. Copy it via `Copy-Item`; never re-save it in UTF-8. Verify with `tests/test_encoding.py`.

---

## 3. Standalone Python, Bridges & Renderers

```powershell
# Setup x64 Python 3.13 environment (required for lupa==2.8 wheel on Windows)
py -3.13 -m venv .venv
.venv\Scripts\pip install -r requirements-dev.txt

# Standalone desktop overlay / terminal TUI / headless publisher
.venv\Scripts\python.exe lyricsh_standalone.py            # Desktop overlay
.venv\Scripts\python.exe lyricsh_standalone.py --tui      # Terminal karaoke TUI
.venv\Scripts\python.exe lyricsh_standalone.py --headless # Background JSON broadcaster
.venv\Scripts\python.exe build_exe.py                     # Build single-file dist\MinimalLyrics.exe

# Browser / OBS / Wallpaper Engine renderer
.venv\Scripts\python.exe websocket_bridge.py              # Starts ws://127.0.0.1:5006
# Open renderer/display.html (supports ?obs=1, ?theme=light, ?align=left, ?ws=ws://<ip>:5006)
```

<details>
<summary><strong>Configuration Reference (Environment Variables & CLI Flags)</strong></summary>

See [`docs/broadcast-protocol.md`](docs/broadcast-protocol.md) for the `schema_version: 1` contract.

| Component | Env Variable | CLI Flag | Default | Purpose |
| :--- | :--- | :--- | :--- | :--- |
| WebSocket Bridge | `LYRICSH_WS_HOST` | `--host` | `127.0.0.1` | Bind address (`0.0.0.0` for LAN) |
| WebSocket Bridge | `LYRICSH_WS_PORT` | `--port` | `5006` | TCP port |
| UDP Broadcaster | `LYRICSH_UDP_HOST` | `--host` | `255.255.255.255` | Destination IP |
| Pi Receiver | `LYRICSH_UDP_HOST` | `--host` | `0.0.0.0` | Listen interface |
| UDP / Pi | `LYRICSH_UDP_PORT` | `--port` | `5005` | UDP port |
| Shared | `LYRICSH_BROADCAST_FILE` | `--file` | `%LOCALAPPDATA%\Temp\lyricsh_broadcast.json` | Atomic JSON path |
| Shared | `LYRICSH_STALE_AFTER` | `--stale-after` | `6.0` | Stale timeout (seconds) |

</details>

---

## Automated Verification & CI

Continuous Integration ([`.github/workflows/ci.yml`](.github/workflows/ci.yml)) runs on every push and pull request across 3 test suites (**163 total checks**):

```powershell
# 1. Python & Lua Engine (141 tests via unittest + lupa)
.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Renderer JavaScript (17 unit tests + syntax validation)
node --check renderer/connection.js
node --test tests/js/connection.test.js

# 3. Rust GPU App (5 release tests)
cd minimal-lyrics-rune && cargo test --release
```

---

## Project Structure

```text
├── .github/
│   ├── workflows/          # ci.yml (multi-runtime tests) & release.yml (Windows x64 builds)
│   ├── ISSUE_TEMPLATE/     # Structured bug & feature forms
│   └── PULL_REQUEST_TEMPLATE.md
├── MinimalLyrics/          # Rainmeter skin (Lyrics.ini, UTF-16LE Lyrics.lua, cached .lrc fixture)
├── minimal-lyrics-rune/    # Native Rust D3D12 + WinRT GSMTC app (src/, Cargo.*, patches/)
├── renderer/               # Browser / OBS / Wallpaper Engine frontend (display.html, project.json)
├── docs/
│   ├── images/             # High-DPI showcase screenshots
│   ├── broadcast-protocol.md
│   └── batch-1-report.md
├── tests/                  # 141 Python/Lua tests + 17 Node.js tests
├── CHANGELOG.md
├── CONTRIBUTING.md
└── LICENSE                 # MIT License
```

---

## License

Released under the [MIT License](LICENSE).

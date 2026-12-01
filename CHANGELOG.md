# Changelog

All notable changes to **MinimalLyrics & LyricSh** are documented here.

## [v1.6.0] — 2026-12-01

### Added
- **Native Rust GPU Desktop Wallpaper App (`minimal-lyrics-rune`)** built on Rune with Direct3D 12 + native WinRT GSMTC (`windows::Media::Control`):
  - Pinned to Desktop Wallpaper Z-order (`HWND_BOTTOM`) behind open windows by default (`A` or tray to toggle Always-on-Top).
  - Apple-Music-style whole-word luminance sweep (`apple_word_spans`), critically-damped vertical spring glide, and multi-line `.max_lines(2)` wrapping.
  - 3 visual modes (`Minimal`, `Frosted Glass`, `Studio Card`), hover auto-hide control pills, click-through lock (`Ctrl+Shift+L`), Windows System Tray menu, and expandable 7-line click-to-seek drawer (`E`).
  - Single-instance lock (`rune::single_instance`) and complete auto-hide when playback stops/pauses or metadata is placeholder (`0` / `Not Playing`).
- **Rainmeter-Free Standalone Python Engine (`lyricsh_standalone.py` & `build_exe.py`):** desktop overlay, terminal `--tui` karaoke, `--headless` broadcaster, and single-file `.exe` packager.
- **4-Stage `LyricResolver` + 3-Provider Waterfall (`LRCLIB` -> `Musixmatch` -> `NetEase`):** tuned for Apple Music `Artist — Album`, YouTube `Topic`/`VEVO`, Hindi, Punjabi, Bollywood, Ghazals, and Enhanced LRC `<mm:ss.xx>`.
- **OBS & Wallpaper Engine Renderer Updates:** `?obs=1`, `?theme=light`, `?align=left`, plus `renderer/project.json`.

### Changed
- Set Rainmeter `HideWhenStopped=1` and `LineLead=1.35` (`+1.0s` snappier sync) in `MinimalLyrics/Lyrics.ini`.
- Added `+1.35s` predictive lead and `[offset:ms]` persistence across Lua, Python, and Rust.

## [v1.5.0] — 2026-10-22

- Batch 1 transport foundation: atomic `lyricsh_broadcast.json` publisher, `lyricsh_state.py` schema & freshness validator, `websocket_bridge.py`, `udp_broadcaster.py`, `pi_receiver.py`, and reconnecting browser renderer.

# Contributing to MinimalLyrics & LyricSh

Thank you for helping make **MinimalLyrics & LyricSh** better!

## Engineering Rules

1. **Preserve UTF-16 LE BOM on `MinimalLyrics/@Resources/Scripts/Lyrics.lua`**
   Rainmeter requires `Lyrics.lua` to stay UTF-16 LE with a `FF FE` byte order mark. Never re-save it in UTF-8. Verify with:
   ```powershell
   .venv\Scripts\python.exe -m unittest tests/test_encoding.py -v
   ```
2. **Keep `LyricResolver` Parity**
   Metadata normalization rules and 3-provider fallbacks live across Lua (`Lyrics.lua`), Python (`lyricsh_normalizer.py`), and Rust (`minimal-lyrics-rune/src/resolver.rs`). Update tests across all suites when modifying resolution rules.
3. **Keep `minimal-lyrics-rune` Safe & Lean**
   `minimal-lyrics-rune/src/main.rs` enforces `#![forbid(unsafe_code)]`, native WinRT GSMTC polling (no shell-out processes), and low VRAM policies.

## Running All Test Suites Locally

```powershell
# Python & Lua suite (141 tests)
.venv\Scripts\python.exe -m unittest discover -s tests -v

# Renderer JS checks (17 tests)
node --check renderer/connection.js
node --test tests/js/connection.test.js

# Rust GPU app tests (5 tests)
cd minimal-lyrics-rune
cargo test --release
```

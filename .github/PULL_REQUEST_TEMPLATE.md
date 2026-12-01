## Summary

<!-- Describe what this PR changes and why. -->

## Component(s) Touched

- [ ] Native Rust GPU app (`minimal-lyrics-rune/`)
- [ ] Rainmeter skin (`MinimalLyrics/`)
- [ ] Standalone Python / Bridges (`*.py`)
- [ ] Web / OBS Renderer (`renderer/`)
- [ ] Documentation / CI

## Verification Checklist

- [ ] Python & Lua suite passes (`.venv\Scripts\python.exe -m unittest discover -s tests -v`)
- [ ] `MinimalLyrics\@Resources\Scripts\Lyrics.lua` remains **UTF-16 LE with BOM (`FF FE`)**
- [ ] Renderer JS checks pass (`node --check renderer/connection.js && node --test tests/js/connection.test.js`)
- [ ] Rust tests pass (`cd minimal-lyrics-rune && cargo test --release`)

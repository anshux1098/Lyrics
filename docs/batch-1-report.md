# LyricSh Batch 1 — Final Report

Plan: `docs/superpowers/plans/2026-10-18-batch-1-foundation.md`
Branch: `batch-1-foundation` (local commits only, not pushed)
Baseline tag: `pre-batch-1`

## Summary

Batch 1 connects the live Rainmeter lyric engine to a reliable broadcast
pipeline and makes stale-state detection and recovery work across the browser
and the Pi. The work is complete and the automated suites pass. The interactive
and hardware checks (Rainmeter/Apple Music playback, real browser DOM, LAN
firewall, and the Pi) were **not run** in this environment and remain listed as
manual verification.

## What changed and why

| Recommendation / task | Change | Why |
|-----------------------|--------|-----|
| Reproducible environment | Added `.gitignore`, `requirements.txt`, `requirements-dev.txt`, `tests/test_encoding.py`; untracked the committed `.pyc` | Pin deps, stop committing generated files, and guard the UTF-16 encoding. |
| Shared protocol contract | New `lyricsh_state.py` + `tests/test_state.py` | One validation/freshness contract reused by every transport. |
| Active publisher | `MinimalLyrics/@Resources/Scripts/Lyrics.lua` now calls `broadcastState` at the end of `Update()`, with sequence, heartbeat, atomic write, and status; `MinimalLyrics/Lyrics.ini` gains `[MeasureStatus]` | The live engine previously never published; now it is the single source of truth. |
| Reliable WebSocket bridge | Reworked `websocket_bridge.py` + `tests/test_websocket_bridge.py` | Configurable bind, tolerant reads, stale-once semantics, recovery, freshness fields, client heartbeats. |
| Browser renderer | Added `renderer/config.js`, `renderer/connection.js`, `tests/js/connection.test.js`; updated `renderer/display.html` | Configurable URL, exponential-backoff reconnection, distinct waiting/stale/instrumental display. |
| UDP + Pi | Heartbeat publisher in `udp_broadcaster.py`; freshness-aware `pi_receiver.py`; tests | Lost datagrams recover within one heartbeat; Pi never shows stale lyrics. |
| Documentation | New `docs/broadcast-protocol.md`; rewritten `README.md`; deprecation header on `broadcast_bridge.lua`; this report | Document the contract and the deploy/verify steps. |

## Files

New: `.gitignore`, `requirements.txt`, `requirements-dev.txt`,
`lyricsh_state.py`, `tests/*.py`,
`renderer/config.js`, `renderer/connection.js`, `tests/js/connection.test.js`,
`docs/broadcast-protocol.md`, `docs/batch-1-report.md`.

Modified: `MinimalLyrics/Lyrics.ini`, `MinimalLyrics/@Resources/Scripts/Lyrics.lua`
(UTF-16 LE BOM preserved), `websocket_bridge.py`, `udp_broadcaster.py`,
`pi_receiver.py`, `renderer/display.html`, `broadcast_bridge.lua`, `README.md`.

### Commits

| SHA | Subject |
|-----|---------|
| `f851d88` | chore: establish batch 1 baseline |
| `6a6b321` | feat: shared protocol validation and freshness module |
| `636e98d` | fix: accept and normalize schema_version <= 1 |
| `2b0dd38` | feat: broadcast lyric state from the Lua engine |
| `05fe002` | feat: reliable, configurable WebSocket bridge |
| `1543764` | fix: conform WebSocket bridge to brief interface and add tests |
| `6c1b899` | feat: browser config, reconnection, and stale display |
| `6f8b7cd` | fix: use brief's config/reconnector factory API |
| `2548931` | fix: ship brief-conform renderer config and reconnector |
| `c3e62ef` | feat: UDP heartbeat and Pi receiver recovery |
| `701e183` | fix: revert unintended README encoding change; document Pi deploy |
| `7fbecc9` | docs: broadcast protocol, Batch 1 README, and report |
| `d028dc5` | docs: correct protocol and report accuracy after review |
| `93dd97b` | docs: correct UDP wording and final commit table |

Follow-up fix commits continue through HEAD.

## Test evidence

All commands run from `C:\lyricsh`.

```
.venv\Scripts\python.exe -m unittest discover -s tests -v
  -> Ran 124 tests ... OK

node --check renderer/connection.js
  -> exit 0
node --check renderer/config.js
  -> exit 0
node --test tests/js/connection.test.js
  -> tests 17 / pass 17 / fail 0

git diff --check
  -> exit 0 (no whitespace errors)
git status --short --branch
  -> ## batch-1-foundation  (clean)
```

### Encoding and integrity checks

- `MinimalLyrics/@Resources/Scripts/Lyrics.lua`: first bytes `FF FE`;
  decodes as UTF-16 with **0** replacement characters.
- Live skin vs backup (`%TEMP%\lyricsh_backups\20261018-150511\`):
  `Lyrics.ini` and `Lyrics.lua` SHA256 **match**; the live skin was not modified.
- `git ls-files` spot-check: only the two `Sample Artist - Sample Title.lrc`
  fixtures are tracked; no tracked logs, payloads, `FetchResult_*.json`,
  `__pycache__`, `.venv`, or cached lyrics.
- `README.md` is UTF-8 (no BOM); the stray trailing UTF-16 byte fragment from an
  earlier edit was removed.
- `broadcast_bridge.lua` remains ASCII.

### Not run (manual checks)

1. Deploy the updated skin to Rainmeter; play Apple Music; confirm the JSON
   updates on track/lyric/pause/stop transitions and every ~2 s.
2. Open the renderer locally; verify the initial state and recovery after
   restarting the bridge.
3. LAN browser test with `--host 0.0.0.0` and a firewall rule.
4. Pi test with the UDP broadcaster; kill/restart Rainmeter and confirm
   stale/waiting/recovery.
5. Confirm the local Rainmeter 3-line display and fades still work.

## Known limitations / deferred minor issues

Curated subset of open items from the SDD ledger (not exhaustive):

- `state == 3` is broadcast/validated as stopped, but the local Rainmeter display
  path was not fully re-verified for that legacy value.
- Browser reconnect backoff applies jitter on **every** attempt, including the
  first: the first retry is 500–1000 ms (not a flat 500 ms), capped at 10 s.
- Browser DOM status mapping has no automated coverage; a real browser session
  was not run.
- Pi rendering (pygame output) is unverified without hardware.
- UDP broadcast across subnets (`255.255.255.255` is subnet-limited) is
  unverified; routed subnets would need a directed broadcast address.
- UDP payloads larger than 1,400 bytes (`MAX_PAYLOAD_BYTES`) are skipped, not
  truncated; an oversized lyric line can be dropped until the content shrinks.
- The UDP broadcaster does not log load errors (only the WebSocket bridge does).

Other deferred minors: `compute_freshness` return annotation, a dead
`_with_env` helper, an unreachable `IsADirectoryError` branch, a possible
`test_malformed_not_broadcast` timing flake, and the module-global
`_current_server` singleton in the bridge.

One concurrent Python+Node run produced four transient async failures; five
sequential reruns of `tests.test_websocket_bridge` passed, as did the full
sequential suite. Treat the async socket tests as a residual flake risk under
heavy parallel load.

One residual item for the "no old debug paths" check: the deprecated reference
file `broadcast_bridge.lua` still contains an illustrative hardcoded Windows
user path in its body. Per the Task 7 brief ("deprecation/reference header
only") the body was left untouched; the file is clearly marked do not deploy and
is not referenced by any active code path.

## Pass / fail

**PASS** for all automated, in-scope work: 124 Python tests, 17 Node tests, the
syntax checks, whitespace check, encoding checks, and file-integrity checks all
succeed. The five interactive/hardware items above are **not verified** and must
be run before considering Batch 1 shipped.

## Next steps

1. Run the five manual checks, starting with the Rainmeter publisher, then the
   browser, LAN, and Pi paths.
2. Address the deferred minors above (or explicitly accept them), particularly
   the `state == 3` local display path and the UDP payload-size limit.
3. Only after manual verification, deploy to the live skin and push the branch.

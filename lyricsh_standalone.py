"""Rainmeter-free standalone MinimalLyrics engine, Desktop Overlay, and Terminal TUI.

Provides the exact same 3-line synchronized lyrics experience, 4-stage
``LyricResolver`` normalization, 3-provider waterfall (LRCLIB -> Musixmatch ->
NetEase), karaoke active-line sweep, scroll-wheel offset nudge, and atomic
``lyricsh_broadcast.json`` publishing without requiring Rainmeter or the
WebNowPlaying browser extension.

Usage:
  python lyricsh_standalone.py             # Launch transparent Desktop Overlay (default)
  python lyricsh_standalone.py --tui       # Launch Terminal Live Karaoke TUI
  python lyricsh_standalone.py --headless  # Run background daemon (for Pi / OBS / Web)
"""

from __future__ import annotations

import argparse
import gzip
import json
import math
import os
import re
import subprocess
import sys
import tempfile
import threading
import time
import urllib.parse
import urllib.request
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Callable, Dict, List, Optional, Tuple

import lyricsh_normalizer as norm
import lyricsh_state as state_mod

REPO_ROOT = Path(__file__).resolve().parent
DEFAULT_LYRICS_DIR = REPO_ROOT / "MinimalLyrics" / "@Resources" / "Lyrics"

NO_LYRICS = "\u2014 NO LYRICS \u2014"
NO_INSTRUMENTAL = "\u2014 INSTRUMENTAL \u2014"
BREAK_MARKER = "\u266a \u2022 \u2022 \u2022"
FETCHING_TEXT = "..."

LRC_API_SEARCH = "https://lrclib.net/api/search"
MXM_API_BASE = "https://apic-desktop.musixmatch.com/ws/1.1/"
MXM_APP_ID = "web-desktop-app-v1.0"
NETEASE_SEARCH_API = "https://music.163.com/api/search/get/web?type=1&limit=5&s="
NETEASE_LYRIC_API = "https://music.163.com/api/song/lyric?os=pc&lv=-1&kv=-1&id="
USER_AGENT = "MinimalLyrics/1.5"
BROWSER_UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36"
INTRO_THRESHOLD = 5.0
DEFAULT_LINE_LEAD = 0.35


@dataclass
class MediaSnapshot:
    artist: str = ""
    title: str = ""
    state: int = 0  # 0=stopped, 1=playing, 2=paused
    position: float = 0.0
    duration: float = 0.0
    available: bool = True


@dataclass
class LrcWord:
    time: float
    end_char: int


@dataclass
class LrcLine:
    time: float
    text: str
    words: List[LrcWord] = field(default_factory=list)
    is_break: bool = False


def clean_filename(s: str) -> str:
    s = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "", str(s or ""))
    return s.strip()


def parse_time_to_seconds(raw: str) -> float:
    s = str(raw or "").strip()
    m3 = re.match(r"^(\d+):(\d+):([\d.]+)$", s)
    if m3:
        return int(m3.group(1)) * 3600 + int(m3.group(2)) * 60 + float(m3.group(3))
    m2 = re.match(r"^(\d+):([\d.]+)$", s)
    if m2:
        return int(m2.group(1)) * 60 + float(m2.group(2))
    try:
        return float(s)
    except ValueError:
        return 0.0


def parse_word_tags(raw_text: str) -> Tuple[str, List[LrcWord]]:
    if not re.search(r"<\d+:\d+[.\d]*>", raw_text):
        return raw_text, []
    words: List[LrcWord] = []
    clean_parts: List[str] = []
    clean_len = 0
    pos = 0
    current_word_time: Optional[float] = None

    for m in re.finditer(r"<(\d+:\d+[.\d]*)>", raw_text):
        if m.start() > pos:
            seg = raw_text[pos : m.start()]
            clean_parts.append(seg)
            clean_len += len(seg)
            if current_word_time is not None:
                words.append(LrcWord(time=current_word_time, end_char=clean_len))
        current_word_time = parse_time_to_seconds(m.group(1))
        pos = m.end()

    if pos < len(raw_text):
        seg = raw_text[pos:]
        clean_parts.append(seg)
        clean_len += len(seg)
        if current_word_time is not None:
            words.append(LrcWord(time=current_word_time, end_char=clean_len))

    joined = "".join(clean_parts).strip()
    return joined, words


def parse_lrc_content(content: str) -> Tuple[List[LrcLine], float]:
    content = content.lstrip("\ufeff").replace("\r\n", "\n")
    lrc_offset = 0.0
    raw_entries: List[Tuple[float, str, List[LrcWord], bool]] = []

    for line in content.split("\n"):
        off_m = re.match(r"^\s*\[offset:\s*([+-]?\d+)\s*\]", line, re.IGNORECASE)
        if off_m:
            lrc_offset = int(off_m.group(1)) / 1000.0
        tags = [
            parse_time_to_seconds(t)
            for t in re.findall(r"\[(\d+:\d+[.\d]*)\]", line)
        ]
        if tags:
            text = re.sub(r"\[[^\]]*\]", "", line).strip()
            clean_text, words = parse_word_tags(text)
            for ts in tags:
                raw_entries.append((ts, clean_text, words, clean_text == ""))

    raw_entries.sort(key=lambda item: item[0])
    if not any(not item[3] for item in raw_entries):
        return [], lrc_offset

    lines: List[LrcLine] = []
    for ts, text, words, is_empty in raw_entries:
        if not is_empty:
            lines.append(LrcLine(time=ts, text=text, words=words, is_break=False))
        elif lines and not lines[-1].is_break:
            lines.append(LrcLine(time=ts, text=BREAK_MARKER, words=[], is_break=True))

    return lines, lrc_offset


def parse_plain_content(content: str) -> List[str]:
    content = content.lstrip("\ufeff").replace("\r\n", "\n")
    out: List[str] = []
    for line in content.split("\n"):
        trimmed = line.strip()
        if trimmed and "*******" not in trimmed:
            out.append(trimmed)
    return out


def http_get_json(url: str, headers: Optional[Dict[str, str]] = None, timeout: float = 5.0):
    req_headers = {
        "User-Agent": USER_AGENT,
        "Accept-Encoding": "gzip",
    }
    if headers:
        req_headers.update(headers)
    req = urllib.request.Request(url, headers=req_headers)
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read()
        if resp.headers.get("Content-Encoding") == "gzip" or raw[:2] == b"\x1f\x8b":
            raw = gzip.decompress(raw)
        return json.loads(raw.decode("utf-8", errors="replace"))


class MultiProviderFetcher:
    """Fetches lyrics across LRCLIB -> Musixmatch -> NetEase Cloud Music."""

    def __init__(self, http_getter: Callable = http_get_json):
        self._http_get = http_getter
        self._mxm_token: Optional[str] = None
        self._mxm_token_time: float = 0.0
        self._mxm_ttl = 540.0

    def _get_mxm_token(self) -> Optional[str]:
        now = time.time()
        if self._mxm_token and (now - self._mxm_token_time) < self._mxm_ttl:
            return self._mxm_token
        url = f"{MXM_API_BASE}token.get?app_id={MXM_APP_ID}"
        try:
            data = self._http_get(url, headers={"User-Agent": BROWSER_UA})
            tok = (
                data.get("message", {})
                .get("body", {})
                .get("user_token")
            )
            if tok and isinstance(tok, str):
                self._mxm_token = tok
                self._mxm_token_time = now
                return tok
        except Exception:
            return None
        return None

    def fetch(
        self,
        artist: str,
        title: str,
        duration: Optional[float] = None,
        multi_provider: bool = True,
    ) -> Tuple[str, Optional[str]]:
        """Return ``(result_type, content)`` where result_type is 'synced', 'plain', 'instrumental', or 'none'."""
        steps = norm.build_query_waterfall(
            artist, title, raw_artist=artist, raw_title=title, multi_provider=multi_provider
        )
        fallback_plain: Optional[str] = None
        saw_instrumental = False

        for step in steps:
            try:
                if step.provider == "lrclib":
                    if step.structured and step.artist and step.title:
                        qs = urllib.parse.urlencode(
                            {"track_name": step.title, "artist_name": step.artist}
                        )
                        url = f"{LRC_API_SEARCH}?{qs}"
                    else:
                        qs = urllib.parse.urlencode(
                            {"q": f"{step.artist} {step.title}".strip()}
                        )
                        url = f"{LRC_API_SEARCH}?{qs}"
                    cands = self._http_get(url)
                    if isinstance(cands, list):
                        best = None
                        best_score = None
                        for c in cands:
                            if not isinstance(c, dict):
                                continue
                            if c.get("instrumental"):
                                saw_instrumental = True
                                continue
                            s = norm.score_candidate(c, artist, title, duration)
                            if s is not None and (best_score is None or s < best_score):
                                best = c
                                best_score = s
                        if best:
                            synced = best.get("syncedLyrics") or ""
                            if synced.strip():
                                return ("synced", synced)
                            plain = best.get("plainLyrics") or ""
                            if plain.strip() and not fallback_plain:
                                fallback_plain = plain

                elif step.provider == "musixmatch":
                    tok = self._get_mxm_token()
                    if not tok:
                        continue
                    qs = urllib.parse.urlencode(
                        {
                            "format": "json",
                            "namespace": "lyrics_richsynched",
                            "subtitle_format": "lrc",
                            "app_id": MXM_APP_ID,
                            "q_artist": step.artist,
                            "q_track": step.title,
                            "usertoken": tok,
                        }
                    )
                    url = f"{MXM_API_BASE}macro.subtitles.get?{qs}"
                    data = self._http_get(url, headers={"User-Agent": BROWSER_UA})
                    macros = (
                        data.get("message", {})
                        .get("body", {})
                        .get("macro_calls", {})
                    )
                    sub_list = (
                        macros.get("track.subtitles.get", {})
                        .get("message", {})
                        .get("body", {})
                        .get("subtitle_list", [])
                    )
                    if sub_list and isinstance(sub_list, list):
                        sub_body = (
                            sub_list[0].get("subtitle", {}).get("subtitle_body") or ""
                        )
                        if sub_body.strip():
                            return ("synced", sub_body)
                    track_info = (
                        macros.get("matcher.track.get", {})
                        .get("message", {})
                        .get("body", {})
                        .get("track", {})
                    )
                    if track_info.get("instrumental") in (1, True):
                        saw_instrumental = True
                    lyrics_body = (
                        macros.get("track.lyrics.get", {})
                        .get("message", {})
                        .get("body", {})
                        .get("lyrics", {})
                        .get("lyrics_body")
                        or ""
                    )
                    if lyrics_body.strip() and not fallback_plain:
                        fallback_plain = lyrics_body

                elif step.provider == "netease_search":
                    q = urllib.parse.quote(f"{step.artist} {step.title}".strip())
                    data = self._http_get(
                        f"{NETEASE_SEARCH_API}{q}",
                        headers={
                            "User-Agent": BROWSER_UA,
                            "Referer": "https://music.163.com",
                        },
                    )
                    songs = (data.get("result") or {}).get("songs") or []
                    if songs and isinstance(songs, list):
                        song_id = songs[0].get("id")
                        if song_id:
                            lyric_data = self._http_get(
                                f"{NETEASE_LYRIC_API}{song_id}",
                                headers={
                                    "User-Agent": BROWSER_UA,
                                    "Referer": "https://music.163.com",
                                },
                            )
                            raw_lyric = (
                                (lyric_data.get("lrc") or {}).get("lyric") or ""
                            )
                            if raw_lyric.strip():
                                lines, _ = parse_lrc_content(raw_lyric)
                                if lines:
                                    return ("synced", raw_lyric)
                                if not fallback_plain:
                                    fallback_plain = raw_lyric
            except Exception:
                continue

        if fallback_plain:
            return ("plain", fallback_plain)
        if saw_instrumental:
            return ("instrumental", None)
        return ("none", None)


class NativeOSMediaDetector:
    """Detects currently playing media via Windows GSMTC, Linux playerctl, macOS, or broadcast fallback."""

    _WIN_PS_SCRIPT = r"""
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object {
    $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1'
})[0]
function Await($WinRtTask, $ResultType) {
    $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
    $netTask = $asTask.Invoke($null, @($WinRtTask))
    $netTask.Wait(-1) | Out-Null
    $netTask.Result
}
[Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager,Windows.Media.Control,ContentType=WindowsRuntime] | Out-Null
$mgr = Await ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager]::RequestAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager])
$session = $mgr.GetCurrentSession()
if ($null -eq $session) {
    Write-Output '{"available":true,"state":0,"artist":"","title":"","position":0,"duration":0}'
    exit 0
}
$info = Await ($session.TryGetMediaPropertiesAsync()) ([Windows.Media.Control.GlobalSystemMediaTransportControlsSessionMediaProperties])
$playback = $session.GetPlaybackInfo()
$timeline = $session.GetTimelineProperties()
$status = $playback.PlaybackStatus.ToString()
$state = 0
if ($status -eq 'Playing') { $state = 1 } elseif ($status -eq 'Paused') { $state = 2 }
$pos = [math]::Max(0, $timeline.Position.TotalSeconds)
$dur = [math]::Max(0, $timeline.EndTime.TotalSeconds)
$out = @{
    available = $true
    state = $state
    artist = [string]$info.Artist
    title = [string]$info.Title
    position = [double]$pos
    duration = [double]$dur
}
Write-Output ($out | ConvertTo-Json -Compress)
"""

    def __init__(self, poll_interval: float = 1.0):
        self._poll_interval = poll_interval
        self._last_poll = 0.0
        self._cached = MediaSnapshot()

    def poll(self) -> MediaSnapshot:
        now = time.monotonic()
        if (now - self._last_poll) < self._poll_interval:
            return self._cached
        self._last_poll = now
        try:
            if sys.platform == "win32":
                res = subprocess.run(
                    ["powershell", "-NoProfile", "-Command", self._WIN_PS_SCRIPT],
                    capture_output=True,
                    text=True,
                    timeout=2.5,
                    creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
                )
                if res.returncode == 0 and res.stdout.strip():
                    data = json.loads(res.stdout.strip().splitlines()[-1])
                    self._cached = MediaSnapshot(
                        artist=str(data.get("artist") or ""),
                        title=str(data.get("title") or ""),
                        state=int(data.get("state") or 0),
                        position=float(data.get("position") or 0.0),
                        duration=float(data.get("duration") or 0.0),
                        available=bool(data.get("available", True)),
                    )
            elif sys.platform.startswith("linux"):
                res = subprocess.run(
                    [
                        "playerctl",
                        "metadata",
                        "--format",
                        "{{status}}\t{{artist}}\t{{title}}\t{{position}}\t{{mpris:length}}",
                    ],
                    capture_output=True,
                    text=True,
                    timeout=1.5,
                )
                if res.returncode == 0 and res.stdout.strip():
                    parts = res.stdout.strip().split("\t")
                    if len(parts) >= 5:
                        st = 1 if parts[0] == "Playing" else (2 if parts[0] == "Paused" else 0)
                        pos = float(parts[3] or 0) / 1_000_000.0
                        dur = float(parts[4] or 0) / 1_000_000.0
                        self._cached = MediaSnapshot(
                            artist=parts[1], title=parts[2], state=st, position=pos, duration=dur
                        )
        except Exception:
            pass
        return self._cached


class StandaloneLyricsEngine:
    """Core Rainmeter-free engine managing LRC sync, caching, offset nudge, and broadcast publishing."""

    def __init__(
        self,
        *,
        lyrics_dir: Path = DEFAULT_LYRICS_DIR,
        broadcast_path: Optional[Path] = None,
        fetcher: Optional[MultiProviderFetcher] = None,
        line_lead: float = DEFAULT_LINE_LEAD,
        async_fetch: bool = True,
    ):
        self.lyrics_dir = Path(lyrics_dir)
        self.lyrics_dir.mkdir(parents=True, exist_ok=True)
        self.broadcast_path = (
            Path(broadcast_path)
            if broadcast_path
            else state_mod.default_broadcast_path()
        )
        self.fetcher = fetcher or MultiProviderFetcher()
        self.line_lead = line_lead
        self.async_fetch = async_fetch

        self.lrc: List[LrcLine] = []
        self.lrc_loaded = False
        self.lrc_offset = 0.0
        self.user_offset = 0.0
        self.plain_lines: List[str] = []
        self.plain_loaded = False

        self.last_artist = ""
        self.last_title = ""
        self.fetching = False
        self.last_result = "none"
        self.fetched_keys: set = set()

        self.last_raw_pos: Optional[float] = None
        self.last_tick_at: Optional[float] = None
        self.sub_sec_accum = 0.0
        self.last_idx: Optional[int] = None
        self.last_dur = 0.0

        self.toast_text: Optional[str] = None
        self.toast_until: float = 0.0

        self.broadcast_seq = 0
        self.last_signature: Optional[Tuple] = None
        self.last_write_at: Optional[float] = None

    def lrc_path_for(self, artist: str, title: str) -> Optional[Path]:
        ca, ct = clean_filename(artist), clean_filename(title)
        if not ca and not ct:
            return None
        return self.lyrics_dir / f"{ca} - {ct}.lrc"

    def plain_path_for(self, artist: str, title: str) -> Optional[Path]:
        ca, ct = clean_filename(artist), clean_filename(title)
        if not ca and not ct:
            return None
        return self.lyrics_dir / f"{ca} - {ct}.txt"

    def load_lrc_file(self, path: Path) -> bool:
        if not path or not path.exists():
            return False
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        lines, offset = parse_lrc_content(content)
        self.lrc = lines
        self.lrc_offset = offset
        self.lrc_loaded = len(lines) > 0
        return self.lrc_loaded

    def load_plain_file(self, path: Path) -> bool:
        if not path or not path.exists():
            return False
        try:
            content = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            return False
        self.plain_lines = parse_plain_content(content)
        self.plain_loaded = len(self.plain_lines) > 0
        return self.plain_loaded

    def _run_fetch_job(self, artist: str, title: str, duration: float) -> None:
        key = (artist, title)
        try:
            kind, content = self.fetcher.fetch(artist, title, duration)
            if (self.last_artist, self.last_title) != key:
                return
            if kind == "synced" and content:
                lp = self.lrc_path_for(artist, title)
                if lp:
                    lp.write_text(content, encoding="utf-8")
                    if self.load_lrc_file(lp):
                        self.last_result = "synced"
                        return
            elif kind == "plain" and content:
                pp = self.plain_path_for(artist, title)
                if pp:
                    pp.write_text(content, encoding="utf-8")
                    if self.load_plain_file(pp):
                        self.last_result = "plain"
                        return
            elif kind == "instrumental":
                self.last_result = "instrumental"
                return
            self.last_result = "none"
        finally:
            if (self.last_artist, self.last_title) == key:
                self.fetched_keys.add(key)
                self.fetching = False

    def _start_fetch(self, artist: str, title: str, duration: float) -> None:
        key = (artist, title)
        if key in self.fetched_keys or self.fetching:
            return
        self.fetching = True
        if self.async_fetch:
            t = threading.Thread(
                target=self._run_fetch_job, args=(artist, title, duration), daemon=True
            )
            t.start()
        else:
            self._run_fetch_job(artist, title, duration)

    def find_index(self, pos: float) -> Optional[int]:
        if not self.lrc:
            return None
        if pos < self.lrc[0].time:
            if self.lrc[0].time >= INTRO_THRESHOLD and pos < (self.lrc[0].time - 0.5):
                return -1  # pre-intro state
            return 0
        lo, hi = 0, len(self.lrc) - 1
        idx = 0
        while lo <= hi:
            mid = (lo + hi) // 2
            if self.lrc[mid].time <= pos:
                idx = mid
                lo = mid + 1
            else:
                hi = mid - 1
        return idx

    def compute_karaoke_chars(self, idx: Optional[int], effective_pos: float, dur: float) -> int:
        if not self.lrc_loaded or idx is None or idx < 0 or idx >= len(self.lrc):
            return 0
        entry = self.lrc[idx]
        text_len = len(entry.text)
        if text_len == 0 or entry.is_break:
            return 0
        if entry.words:
            hi = 0
            for w in entry.words:
                if effective_pos >= w.time:
                    hi = w.end_char
                else:
                    break
            return hi
        start_t = entry.time
        end_t = (
            self.lrc[idx + 1].time
            if (idx + 1 < len(self.lrc))
            else (dur if dur > start_t else start_t + 4.0)
        )
        span = max(0.5, min(12.0, end_t - start_t))
        ratio = max(0.0, min(1.0, (effective_pos - start_t) / span))
        return int(round(ratio * text_len))

    def show_toast(self, msg: str, duration_sec: float = 1.2) -> None:
        self.toast_text = msg
        self.toast_until = time.monotonic() + duration_sec

    def _persist_offset(self, total_offset_sec: float) -> None:
        lp = self.lrc_path_for(self.last_artist, self.last_title)
        if not lp or not lp.exists():
            return
        try:
            content = lp.read_text(encoding="utf-8", errors="replace")
            ms = int(round(total_offset_sec * 1000))
            tag = f"[offset:{ms}]"
            if re.search(r"\[offset:\s*[+-]?\d+\s*\]", content, re.IGNORECASE):
                content = re.sub(
                    r"\[offset:\s*[+-]?\d+\s*\]", tag, content, count=1, flags=re.IGNORECASE
                )
            else:
                content = f"{tag}\n{content}"
            lp.write_text(content, encoding="utf-8")
        except OSError:
            pass

    def nudge_offset(self, delta: float) -> None:
        self.user_offset += float(delta)
        total = self.lrc_offset + self.user_offset
        if self.lrc_loaded:
            self._persist_offset(total)
        self.show_toast(f"Sync Offset: {total:+.2f}s")

    def reset_offset(self) -> None:
        self.user_offset = 0.0
        self.lrc_offset = 0.0
        if self.lrc_loaded:
            self._persist_offset(0.0)
        self.show_toast("Sync Offset: 0.00s")

    def retry_fetch(self) -> None:
        if not self.last_artist and not self.last_title:
            return
        lp = self.lrc_path_for(self.last_artist, self.last_title)
        if lp and lp.exists():
            lp.unlink(missing_ok=True)
        pp = self.plain_path_for(self.last_artist, self.last_title)
        if pp and pp.exists():
            pp.unlink(missing_ok=True)
        key = (self.last_artist, self.last_title)
        self.fetched_keys.discard(key)
        self.lrc = []
        self.lrc_loaded = False
        self.plain_lines = []
        self.plain_loaded = False
        self.last_result = "none"
        self.fetching = False
        self._start_fetch(self.last_artist, self.last_title, self.last_dur)

    def _publish_broadcast(
        self,
        artist: str,
        title: str,
        prev_line: str,
        current_line: str,
        next_line: str,
        state: int,
        position: float,
        duration: float,
        status: str,
    ) -> dict:
        now = time.time()
        sig = (artist, title, prev_line, current_line, next_line, state, status)
        is_change = self.last_signature is None or sig != self.last_signature
        if self.last_signature is not None and sig != self.last_signature:
            self.broadcast_seq += 1

        pos_clean = 0.0 if (not math.isfinite(position) or position < 0) else position
        dur_clean = 0.0 if (not math.isfinite(duration) or duration < 0) else duration

        payload = {
            "schema_version": 1,
            "sequence": self.broadcast_seq,
            "updated_at": datetime.fromtimestamp(now, tz=timezone.utc).strftime(
                "%Y-%m-%dT%H:%M:%SZ"
            ),
            "artist": artist,
            "title": title,
            "prev": prev_line,
            "current": current_line,
            "next": next_line,
            "state": int(state),
            "position": int(pos_clean) if pos_clean.is_integer() else round(pos_clean, 3),
            "duration": int(dur_clean) if dur_clean.is_integer() else round(dur_clean, 3),
            "status": status,
        }

        if is_change or self.last_write_at is None or (now - self.last_write_at) >= 2.0:
            try:
                tmp = self.broadcast_path.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(payload, ensure_ascii=False), encoding="utf-8")
                os.replace(tmp, self.broadcast_path)
                self.last_signature = sig
                self.last_write_at = now
            except OSError:
                pass

        return payload

    def step(self, snap: MediaSnapshot) -> dict:
        """Advance engine state by one tick and return display + broadcast metadata."""
        artist = snap.artist or ""
        title = snap.title or ""
        state = snap.state if snap.state in (0, 1, 2, 3) else 0
        pos = 0.0 if (not math.isfinite(snap.position) or snap.position < 0) else snap.position
        dur = 0.0 if (not math.isfinite(snap.duration) or snap.duration < 0) else snap.duration
        self.last_dur = dur

        if artist != self.last_artist or title != self.last_title:
            self.last_artist = artist
            self.last_title = title
            self.lrc = []
            self.lrc_loaded = False
            self.lrc_offset = 0.0
            self.user_offset = 0.0
            self.plain_lines = []
            self.plain_loaded = False
            self.last_result = "none"
            self.last_raw_pos = None
            self.sub_sec_accum = 0.0

            lp = self.lrc_path_for(artist, title)
            if lp and self.load_lrc_file(lp):
                self.last_result = "synced"
            else:
                pp = self.plain_path_for(artist, title)
                if pp and self.load_plain_file(pp):
                    self.last_result = "plain"
                elif artist or title:
                    self._start_fetch(artist, title, dur)

        now_mono = time.monotonic()
        dt = (now_mono - self.last_tick_at) if self.last_tick_at is not None else 0.1
        self.last_tick_at = now_mono

        if state == 1 and self.last_raw_pos is not None and abs(pos - self.last_raw_pos) < 1e-4:
            self.sub_sec_accum = min(0.9, self.sub_sec_accum + max(0.0, min(0.25, dt)))
        else:
            self.sub_sec_accum = 0.0
            self.last_raw_pos = pos

        effective_pos = pos + self.sub_sec_accum + self.line_lead + self.lrc_offset + self.user_offset

        if not snap.available:
            status = "unavailable"
        elif state in (0, 3):
            status = "stopped"
        elif self.lrc_loaded or self.plain_loaded:
            status = "ok"
        elif self.fetching:
            status = "fetching"
        elif self.last_result == "instrumental":
            status = "instrumental"
        else:
            status = "no_lyrics"

        disp_prev = ""
        disp_curr = ""
        disp_next = ""
        idx: Optional[int] = None
        karaoke_chars = 0

        if self.lrc_loaded:
            idx = self.find_index(effective_pos)
            self.last_idx = idx
            if idx == -1:
                disp_prev = ""
                disp_curr = BREAK_MARKER
                disp_next = self.lrc[0].text
            elif idx is not None:
                disp_prev = self.lrc[idx - 1].text if idx > 0 else ""
                disp_curr = self.lrc[idx].text
                disp_next = self.lrc[idx + 1].text if (idx + 1 < len(self.lrc)) else ""
                karaoke_chars = self.compute_karaoke_chars(idx, effective_pos, dur)
        elif self.plain_loaded:
            p_idx = 0
            if dur > 0 and len(self.plain_lines) > 1:
                ratio = max(0.0, min(0.9999, effective_pos / dur))
                p_idx = int(ratio * len(self.plain_lines))
            idx = p_idx
            self.last_idx = p_idx
            disp_prev = self.plain_lines[p_idx - 1] if p_idx > 0 else ""
            disp_curr = self.plain_lines[p_idx]
            disp_next = (
                self.plain_lines[p_idx + 1]
                if (p_idx + 1 < len(self.plain_lines))
                else ""
            )

        pub_prev = ""
        pub_curr = ""
        pub_next = ""
        if status == "ok" and idx is not None:
            pub_prev = disp_prev
            pub_curr = disp_curr
            pub_next = disp_next
        elif status == "fetching":
            pub_curr = FETCHING_TEXT
        elif status == "instrumental":
            pub_curr = NO_INSTRUMENTAL
        elif status == "no_lyrics":
            pub_curr = NO_LYRICS

        payload = self._publish_broadcast(
            artist, title, pub_prev, pub_curr, pub_next, state, pos, dur, status
        )

        active_toast = (
            self.toast_text
            if (self.toast_text and time.monotonic() < self.toast_until)
            else None
        )
        ui_prev = active_toast or pub_prev
        ui_curr = pub_curr if status != "stopped" else (active_toast or NO_LYRICS)
        ui_next = pub_next

        return {
            "payload": payload,
            "ui_prev": ui_prev,
            "ui_current": ui_curr,
            "ui_next": ui_next,
            "karaoke_chars": karaoke_chars,
            "toast": active_toast,
        }


def format_ansi_karaoke_line(text: str, highlight_chars: int) -> str:
    """Format a lyric line with ANSI truecolor karaoke sweep."""
    if not text:
        return ""
    hi = max(0, min(len(text), highlight_chars))
    if hi == 0:
        return f"\033[1;38;2;245;245;250m{text}\033[0m"
    sung = text[:hi]
    rem = text[hi:]
    return (
        f"\033[1;38;2;255;55;95m{sung}"
        f"\033[1;38;2;245;245;250m{rem}\033[0m"
    )


def run_terminal_tui(engine: StandaloneLyricsEngine, detector: NativeOSMediaDetector) -> int:
    """Run live 3-line synchronized karaoke inside the terminal."""
    last_render = ""
    try:
        sys.stdout.write("\033[2J\033[H")
        while True:
            snap = detector.poll()
            frame = engine.step(snap)
            p = frame["payload"]
            header = f"\033[38;2;140;140;155m\u266a {p['artist'] or 'No Artist'} \u2014 {p['title'] or 'No Track'} [{p['status']}]\033[0m"
            prev_line = f"\033[38;2;120;120;135m  {frame['ui_prev']}\033[0m"
            curr_line = "  " + format_ansi_karaoke_line(
                frame["ui_current"], frame["karaoke_chars"]
            )
            next_line = f"\033[38;2;120;120;135m  {frame['ui_next']}\033[0m"
            screen = f"\033[H\033[J{header}\n\n{prev_line}\n{curr_line}\n{next_line}\n"
            if screen != last_render:
                sys.stdout.write(screen)
                sys.stdout.flush()
                last_render = screen
            time.sleep(0.1)
    except KeyboardInterrupt:
        sys.stdout.write("\033[0m\n")
        return 0


def run_desktop_overlay(engine: StandaloneLyricsEngine, detector: NativeOSMediaDetector) -> int:
    """Launch the frameless transparent Always-On-Top Desktop Overlay (Rainmeter replacement)."""
    import tkinter as tk
    from tkinter import font as tkfont

    root = tk.Tk()
    root.title("MinimalLyrics")
    root.overrideredirect(True)
    root.attributes("-topmost", True)

    chroma_key = "#010101"
    root.configure(bg=chroma_key)
    if sys.platform == "win32":
        root.wm_attributes("-transparentcolor", chroma_key)

    theme = {
        "dark_wallpaper": True,
        "text_fg": "#F5F5FA",
        "dim_fg": "#8A8A96",
        "accent_fg": "#FF375F",
        "auto_hide": False,
    }

    canvas = tk.Canvas(
        root, width=520, height=130, bg=chroma_key, highlightthickness=0, bd=0
    )
    canvas.pack(fill="both", expand=True)

    f_dim = tkfont.Font(family="Segoe UI", size=13, weight="normal")
    f_cur = tkfont.Font(family="Segoe UI", size=18, weight="bold")

    drag_state = {"x": 0, "y": 0}

    def on_drag_start(event):
        drag_state["x"] = event.x
        drag_state["y"] = event.y

    def on_drag_motion(event):
        x = root.winfo_x() + (event.x - drag_state["x"])
        y = root.winfo_y() + (event.y - drag_state["y"])
        root.geometry(f"+{x}+{y}")

    def on_scroll(event):
        delta = 0.25 if event.delta > 0 else -0.25
        engine.nudge_offset(delta)

    def toggle_theme():
        theme["dark_wallpaper"] = not theme["dark_wallpaper"]
        if theme["dark_wallpaper"]:
            theme["text_fg"] = "#F5F5FA"
            theme["dim_fg"] = "#8A8A96"
            engine.show_toast("Theme: Light Ink (Dark Wallpaper)")
        else:
            theme["text_fg"] = "#141414"
            theme["dim_fg"] = "#5A5A64"
            engine.show_toast("Theme: Dark Ink (Light Wallpaper)")

    def toggle_autohide():
        theme["auto_hide"] = not theme["auto_hide"]
        label = "ON" if theme["auto_hide"] else "OFF"
        engine.show_toast(f"Auto-Hide When Stopped: {label}")

    menu = tk.Menu(root, tearoff=0)
    menu.add_command(
        label="Re-fetch Lyrics (LRCLIB + Musixmatch + NetEase)",
        command=engine.retry_fetch,
    )
    menu.add_command(label="Reset Sync Offset (0.00s)", command=engine.reset_offset)
    menu.add_command(label="Toggle Light / Dark Text Theme", command=toggle_theme)
    menu.add_command(label="Toggle Auto-Hide When Stopped", command=toggle_autohide)
    menu.add_separator()
    menu.add_command(label="Quit MinimalLyrics", command=root.destroy)

    canvas.bind("<ButtonPress-1>", on_drag_start)
    canvas.bind("<B1-Motion>", on_drag_motion)
    canvas.bind("<MouseWheel>", on_scroll)
    canvas.bind("<Button-2>", lambda e: engine.reset_offset())
    canvas.bind("<Button-3>", lambda e: menu.tk_popup(e.x_root, e.y_root))

    def tick():
        snap = detector.poll()
        frame = engine.step(snap)
        status = frame["payload"]["status"]

        canvas.delete("all")
        if not (theme["auto_hide"] and status in ("stopped", "unavailable") and not frame["toast"]):
            canvas.create_text(
                10,
                16,
                anchor="nw",
                text=frame["ui_prev"],
                font=f_dim,
                fill=theme["dim_fg"],
                width=500,
            )
            curr_text = frame["ui_current"]
            hi = frame["karaoke_chars"]
            canvas.create_text(
                10,
                46,
                anchor="nw",
                text=curr_text,
                font=f_cur,
                fill=theme["text_fg"],
                width=500,
            )
            if hi > 0 and curr_text:
                canvas.create_text(
                    10,
                    46,
                    anchor="nw",
                    text=curr_text[:hi],
                    font=f_cur,
                    fill=theme["accent_fg"],
                    width=500,
                )
            canvas.create_text(
                10,
                88,
                anchor="nw",
                text=frame["ui_next"],
                font=f_dim,
                fill=theme["dim_fg"],
                width=500,
            )

        root.after(100, tick)

    root.after(50, tick)
    root.mainloop()
    return 0


def run_headless(engine: StandaloneLyricsEngine, detector: NativeOSMediaDetector) -> int:
    try:
        while True:
            engine.step(detector.poll())
            time.sleep(0.1)
    except KeyboardInterrupt:
        return 0


def parse_args(argv: Optional[List[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="MinimalLyrics Standalone (Desktop Overlay, Terminal TUI, or Headless Daemon)"
    )
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument(
        "--overlay",
        action="store_true",
        help="Launch transparent Always-On-Top Desktop Overlay (default)",
    )
    mode.add_argument(
        "--tui",
        action="store_true",
        help="Launch Terminal Live Karaoke mode",
    )
    mode.add_argument(
        "--headless",
        action="store_true",
        help="Run headless background lyrics publisher (for OBS / Wallpaper Engine / Pi)",
    )
    parser.add_argument(
        "--lyrics-dir",
        type=Path,
        default=DEFAULT_LYRICS_DIR,
        help="Directory for cached .lrc and .txt lyrics",
    )
    return parser.parse_args(argv)


def main(argv: Optional[List[str]] = None) -> int:
    args = parse_args(argv)
    engine = StandaloneLyricsEngine(lyrics_dir=args.lyrics_dir)
    detector = NativeOSMediaDetector()
    if args.tui:
        return run_terminal_tui(engine, detector)
    if args.headless:
        return run_headless(engine, detector)
    return run_desktop_overlay(engine, detector)


if __name__ == "__main__":
    raise SystemExit(main())

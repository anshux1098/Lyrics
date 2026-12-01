"""Standalone 4-Stage Music Metadata Normalization & Lyrics Resolution Algorithm.

Pure Python standard-library implementation mirroring ``LyricResolver`` in
``MinimalLyrics/@Resources/Scripts/Lyrics.lua``. Optimized for Western, Hindi,
Punjabi, Ghazals, Bollywood, and global tracks across LRCLIB, Musixmatch, and
NetEase Cloud Music.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Dict, List, Optional, Set, Tuple

VIDEO_NOISE_PATTERNS = (
    r"official\s+music\s+video",
    r"official\s+lyric\s+video",
    r"official\s+video",
    r"official\s+audio",
    r"official\s+visualizer",
    r"lyric\s+video",
    r"music\s+video",
    r"lyrics\s+video",
    r"^lyrics$",
    r"^audio$",
    r"^video$",
    r"^visualizer$",
    r"^mv$",
    r"^m/v$",
    r"^hd$",
    r"^hq$",
    r"^4k$",
    r"^1080p$",
    r"full\s+video",
    r"full\s+audio",
    r"original\s+video",
    r"full\s+song",
    r"video\s+song",
    r"lyrical\s+video",
    r"lyrical\s+song",
    r"jukebox",
    r"audio\s+song",
)

EDITION_METADATA_PATTERNS = (
    r"^feat\.?\s+",
    r"^ft\.?\s+",
    r"^featuring\s+",
    r"^with\s+",
    r"^prod\.?\s+",
    r"^produced\s+by\s+",
    r"remastered",
    r"remaster",
    r"anniversary",
    r"deluxe",
    r"expanded\s+edition",
    r"special\s+edition",
    r"collector",
    r"bonus\s+track",
    r"radio\s+edit",
    r"single\s+version",
    r"album\s+version",
    r"original\s+version",
    r"film\s+version",
    r"movie\s+version",
    r"duet\s+version",
    r"explicit",
    r"clean\s+version",
    r"^clean$",
    r"^mono$",
    r"^stereo$",
    r"^single$",
    r"^ep$",
    r"^album$",
    r"^from\s+",
    r"from\s+[\"\']",
    r"motion\s+picture",
    r"soundtrack",
    r"^ost$",
    r"original\s+score",
    r"^\d{4}\s+remaster",
    r"remaster\s+\d{4}",
)

VERSION_TAG_PATTERNS: Dict[str, Tuple[str, ...]] = {
    "remix": (
        r"\bremix\b",
        r"\bre-mix\b",
        r"\bbootleg\b",
        r"vip\s+mix",
        r"club\s+mix",
        r"extended\s+mix",
        r"dub\s+mix",
        r"\bmashup\b",
    ),
    "live": (
        r"^live$",
        r"^live\s+",
        r"\s+live$",
        r"live\s+at\s+",
        r"live\s+from\s+",
        r"live\s+in\s+",
        r"\bunplugged\b",
        r"\bmehfil\b",
        r"\bconcert\b",
    ),
    "acoustic": (r"\bacoustic\b", r"\bstripped\b"),
    "lofi": (r"lo-fi", r"\blofi\b", r"chill\s+mix"),
    "reprise": (
        r"\breprise\b",
        r"\bencore\b",
        r"sad\s+version",
        r"female\s+version",
        r"male\s+version",
    ),
    "slowed": (r"\bslowed\b", r"\breverb\b", r"\bchopped\b"),
    "sped_up": (r"sped\s+up", r"\bnightcore\b", r"fast\s+version"),
    "instrumental": (r"\binstrumental\b", r"\bkaraoke\b"),
    "demo": (r"^demo$", r"demo\s+version", r"rough\s+mix"),
}

INDIAN_LABEL_CHANNELS = (
    r"^t-series",
    r"^sony\s+music\s+india",
    r"^zee\s+music",
    r"^saregama",
    r"^speed\s+records",
    r"^yrf$",
    r"^yash\s+raj\s+films",
    r"^tips\s+official",
    r"^tips\s+music",
    r"^white\s+hill\s+music",
    r"^desi\s+melodies",
    r"^eros\s+now",
    r"^shemaroo",
    r"^venus\s+movies",
    r"^ishtar\s+music",
    r"^hum\s+tv",
    r"^ary\s+digital",
    r"^coke\s+studio",
    r"^indie\s+music\s+label",
    r"^vyrl\s+originals",
    r"^panorama\s+music",
    r"^times\s+music",
    r"^jjust\s+music",
    r"^play\s+dmf",
    r"^geet\s+mp3",
    r"^humble\s+music",
    r"^jass\s+records",
    r"^gringo\s+entertainments",
    r"^single\s+track\s+studio",
)

_INLINE_CREDITS_RE = (
    re.compile(r"\s+feat\.?\s+.*$", re.IGNORECASE),
    re.compile(r"\s+ft\.?\s+.*$", re.IGNORECASE),
    re.compile(r"\s+featuring\s+.*$", re.IGNORECASE),
    re.compile(r"\s+prod\.?\s+by\s+.*$", re.IGNORECASE),
    re.compile(r"\s+produced\s+by\s+.*$", re.IGNORECASE),
    re.compile(r"\s+prod\.\s+.*$", re.IGNORECASE),
)

_PRIMARY_ARTIST_SEPS = (
    re.compile(r"\s*,\s*"),
    re.compile(r"\s+&\s+"),
    re.compile(r"\s+/\s+"),
    re.compile(r"\s+\+\s+"),
    re.compile(r"\s+[xX\u00d7]\s+"),
    re.compile(r"\s*;\s*"),
    re.compile(r"\s+vs\.?\s+", re.IGNORECASE),
    re.compile(r"\s+pres\.?\s+", re.IGNORECASE),
    re.compile(r"\s+presents\s+", re.IGNORECASE),
    re.compile(r"\s+with\s+", re.IGNORECASE),
    re.compile(r"\s+and\s+", re.IGNORECASE),
)


@dataclass(frozen=True)
class NormalizedMetadata:
    raw_artist: str
    raw_title: str
    edition_artist: str
    edition_title: str
    core_artist: str
    core_title: str
    primary_artist: Optional[str]
    embedded_artist: Optional[str]
    embedded_title: Optional[str]
    version_flags: Set[str] = field(default_factory=set)

    @property
    def has_version(self) -> bool:
        return bool(self.version_flags)


@dataclass(frozen=True)
class QueryStep:
    artist: str
    title: str
    structured: bool
    provider: str = "lrclib"


def _trim(s: Optional[str]) -> str:
    return re.sub(r"\s+", " ", (s or "")).strip()


def _strip_pipe_segments(title: str) -> str:
    s = _trim(title)
    if "|" in s:
        first = _trim(s.split("|", 1)[0])
        if first:
            return first
    return s


def is_label_channel(artist: str) -> bool:
    low = _trim(artist).lower()
    return any(re.search(pat, low) for pat in INDIAN_LABEL_CHANNELS)


def detect_version_flags(text: str) -> Set[str]:
    low = _trim(text).lower()
    flags: Set[str] = set()
    for tag, patterns in VERSION_TAG_PATTERNS.items():
        for pat in patterns:
            if re.search(pat, low):
                flags.add(tag)
                break
    return flags


def is_video_noise(segment: str) -> bool:
    low = _trim(segment).lower()
    return any(re.search(pat, low) for pat in VIDEO_NOISE_PATTERNS)


def is_edition_or_feature(segment: str) -> bool:
    low = _trim(segment).lower()
    return any(re.search(pat, low) for pat in EDITION_METADATA_PATTERNS)


def is_version_segment(segment: str) -> bool:
    return bool(detect_version_flags(segment))


def is_metadata_segment(segment: str) -> bool:
    return (
        is_video_noise(segment)
        or is_edition_or_feature(segment)
        or is_version_segment(segment)
    )


def clean_channel_artist(artist: str) -> str:
    a = _trim(artist)
    if not a:
        return ""
    orig = a
    # Apple Music WebNowPlaying reports "Artist \u2014 Album" (em-dash) in Artist field
    if " \u2014 " in a:
        before_em = _trim(a.split(" \u2014 ", 1)[0])
        if before_em:
            a = before_em
    a = re.sub(r"\s+[-\u2013\u2014]\s*topic$", "", a, flags=re.IGNORECASE)
    if len(a) > 4 and a.upper().endswith("VEVO"):
        stem = _trim(a[:-4])
        if stem:
            a = stem
    a = re.sub(r"\s+official\s+channel$", "", a, flags=re.IGNORECASE)
    a = re.sub(r"\s+official\s+music$", "", a, flags=re.IGNORECASE)
    a = re.sub(r"\s+official$", "", a, flags=re.IGNORECASE)
    a = _trim(a)
    return a if a else orig


def _process_brackets(text: str, mode: str) -> str:
    s = text or ""
    out: List[str] = []
    i = 0
    n = len(s)
    pairs = {"(": ")", "[": "]", "{": "}"}

    while i < n:
        ch = s[i]
        close_ch = pairs.get(ch)
        if close_ch:
            close_idx = s.find(close_ch, i + 1)
            if close_idx != -1:
                inner = s[i + 1 : close_idx]
                is_leading = _trim(s[:i]) == ""
                is_trailing = _trim(s[close_idx + 1 :]) == ""
                noise = is_video_noise(inner)
                ed_feat = is_edition_or_feature(inner)
                ver = is_version_segment(inner)

                should_strip = False
                if noise or ed_feat:
                    should_strip = True
                elif ver:
                    should_strip = mode == "core"
                elif not is_leading and is_trailing and mode == "core":
                    should_strip = True

                if should_strip:
                    i = close_idx + 1
                else:
                    out.append(s[i : close_idx + 1])
                    i = close_idx + 1
            else:
                out.append(ch)
                i += 1
        else:
            out.append(ch)
            i += 1

    res = _trim("".join(out))
    return res if res else _trim(s)


def _strip_inline_credits(text: str) -> str:
    s = _trim(text)
    if not s:
        return ""
    orig = s
    for rx in _INLINE_CREDITS_RE:
        cand = _trim(rx.sub("", s))
        if cand:
            s = cand
    return s if s else orig


def _strip_hyphen_suffixes(text: str, mode: str) -> str:
    s = _trim(text)
    if not s:
        return ""
    orig = s
    while True:
        matches = list(re.finditer(r"\s+[-\u2013\u2014]\s+", s))
        if not matches:
            break
        last = matches[-1]
        lhs = _trim(s[: last.start()])
        rhs = _trim(s[last.end() :])
        if not lhs or not rhs:
            break
        noise = is_video_noise(rhs)
        ed_feat = is_edition_or_feature(rhs)
        ver = is_version_segment(rhs)
        if noise or ed_feat or (mode == "core" and ver):
            s = lhs
        else:
            break
    return s if s else orig


def extract_primary_artist(artist: str) -> Optional[str]:
    a = _trim(artist)
    if not a:
        return None
    norm = a.replace("\u2022", ",")
    best_pos: Optional[int] = None
    for rx in _PRIMARY_ARTIST_SEPS:
        m = rx.search(norm)
        if m and m.start() > 0:
            if best_pos is None or m.start() < best_pos:
                best_pos = m.start()
    if best_pos is not None:
        primary = _trim(norm[:best_pos])
        if primary and primary != a:
            return primary
    return None


def extract_embedded_artist_title(title: str) -> Tuple[Optional[str], Optional[str]]:
    t = _strip_pipe_segments(_trim(title))
    if not t:
        return None, None
    m = re.search(r"\s+[-\u2013\u2014]\s+", t)
    if not m or m.start() <= 0:
        return None, None
    lhs = _trim(t[: m.start()])
    rhs = _trim(t[m.end() :])
    if not lhs or not rhs:
        return None, None
    lhs_unbracketed = _process_brackets(lhs, "core")
    rhs_unbracketed = _process_brackets(rhs, "core")
    if is_metadata_segment(rhs_unbracketed) or is_metadata_segment(lhs_unbracketed):
        return None, None
    clean_lhs = clean_channel_artist(_strip_inline_credits(lhs_unbracketed))
    clean_rhs = _strip_hyphen_suffixes(_strip_inline_credits(rhs_unbracketed), "core")
    if clean_lhs and clean_rhs and not is_metadata_segment(clean_rhs):
        return clean_lhs, clean_rhs
    return None, None


def normalize_metadata(artist: str, title: str) -> NormalizedMetadata:
    raw_a = _trim(artist)
    raw_t = _trim(title)
    piped_t = _strip_pipe_segments(raw_t)

    edition_artist = _strip_inline_credits(
        _process_brackets(clean_channel_artist(raw_a), "keep_version")
    )
    edition_title = _strip_hyphen_suffixes(
        _strip_inline_credits(_process_brackets(piped_t, "keep_version")),
        "keep_version",
    )

    core_artist = _strip_hyphen_suffixes(
        _strip_inline_credits(_process_brackets(clean_channel_artist(raw_a), "core")),
        "core",
    )
    core_title = _strip_hyphen_suffixes(
        _strip_inline_credits(_process_brackets(piped_t, "core")), "core"
    )

    primary_artist = extract_primary_artist(core_artist) or extract_primary_artist(
        edition_artist
    )
    emb_artist, emb_title = extract_embedded_artist_title(raw_t)
    version_flags = detect_version_flags(f"{raw_t} {raw_a}")

    return NormalizedMetadata(
        raw_artist=raw_a,
        raw_title=raw_t,
        edition_artist=edition_artist,
        edition_title=edition_title,
        core_artist=core_artist,
        core_title=core_title,
        primary_artist=primary_artist,
        embedded_artist=emb_artist,
        embedded_title=emb_title,
        version_flags=version_flags,
    )


def build_query_waterfall(
    artist: str,
    title: str,
    raw_artist: str = "",
    raw_title: str = "",
    multi_provider: bool = False,
) -> List[QueryStep]:
    queue: List[QueryStep] = []
    seen: Set[Tuple[str, str]] = set()

    def push_lrclib(a: str, t: str, structured: bool) -> None:
        ca, ct = _trim(a), _trim(t)
        if not ca and not ct:
            return
        sig = (ca.lower(), ct.lower())
        if sig in seen:
            return
        seen.add(sig)
        queue.append(
            QueryStep(
                artist=ca,
                title=ct,
                structured=bool(structured and ca and ct),
                provider="lrclib",
            )
        )

    has_raw = bool(_trim(raw_artist) or _trim(raw_title))
    src_a = (raw_artist if _trim(raw_artist) else artist) if has_raw else artist
    src_t = (raw_title if _trim(raw_title) else title) if has_raw else title

    info = normalize_metadata(src_a, src_t)
    clean_info = normalize_metadata(artist, title)

    if is_label_channel(src_a) and info.embedded_artist and info.embedded_title:
        push_lrclib(info.embedded_artist, info.embedded_title, True)

    if has_raw and (
        info.edition_artist != clean_info.core_artist
        or info.edition_title != clean_info.core_title
    ):
        push_lrclib(info.edition_artist, info.edition_title, True)

    push_lrclib(clean_info.core_artist, clean_info.core_title, False)
    if (
        info.core_artist != clean_info.core_artist
        or info.core_title != clean_info.core_title
    ):
        push_lrclib(info.core_artist, info.core_title, False)

    prim = clean_info.primary_artist or info.primary_artist
    best_core_title = clean_info.core_title or info.core_title
    best_core_artist = clean_info.core_artist or info.core_artist
    if prim:
        push_lrclib(prim, best_core_title, False)

    if info.embedded_artist and info.embedded_title:
        push_lrclib(info.embedded_artist, info.embedded_title, False)

    if multi_provider and (best_core_artist or best_core_title):
        q_artist = prim or best_core_artist
        if is_label_channel(q_artist) and info.embedded_artist:
            q_artist = info.embedded_artist
        q_title = (
            info.embedded_title
            if (is_label_channel(best_core_artist) and info.embedded_title)
            else best_core_title
        )
        queue.append(
            QueryStep(
                artist=q_artist,
                title=q_title,
                structured=True,
                provider="musixmatch",
            )
        )
        queue.append(
            QueryStep(
                artist=q_artist,
                title=q_title,
                structured=False,
                provider="netease_search",
            )
        )

    return queue


def _word_overlap(a: str, b: str) -> float:
    words_a = set(re.findall(r"\w+", a.lower()))
    words_b = set(re.findall(r"\w+", b.lower()))
    if not words_a or not words_b:
        return 0.0
    return (2.0 * len(words_a & words_b)) / (len(words_a) + len(words_b))


def score_candidate(
    candidate: dict,
    artist: str,
    title: str,
    duration: Optional[float] = None,
) -> Optional[float]:
    """Return a numeric score for an LRCLIB candidate (lower is better), or None if unusable."""
    if candidate.get("instrumental"):
        return None
    synced = candidate.get("syncedLyrics") or ""
    plain = candidate.get("plainLyrics") or ""
    if not synced and not plain:
        return None

    norm = normalize_metadata(artist, title)
    want_a = norm.core_artist.lower()
    want_t = norm.core_title.lower()
    want_flags = norm.version_flags

    cand_dur = candidate.get("duration")
    diff = (
        abs(float(cand_dur) - float(duration))
        if (cand_dur is not None and duration and duration > 0)
        else 0.0
    )
    if diff <= 2:
        diff *= 0.5
    elif diff > 15:
        diff *= 5.0

    score = (0.0 if synced else 1000.0) + diff

    cand_a = str(candidate.get("artistName") or "")
    cand_t = str(candidate.get("trackName") or "")

    if cand_a and want_a:
        c_norm_a = normalize_metadata(cand_a, "").core_artist.lower()
        if c_norm_a == want_a:
            score -= 6.0
        else:
            score -= _word_overlap(c_norm_a, want_a) * 4.0

    if cand_t and want_t:
        c_norm_t = normalize_metadata("", cand_t).core_title.lower()
        if c_norm_t == want_t:
            score -= 10.0
        else:
            score -= _word_overlap(c_norm_t, want_t) * 6.0

        cand_flags = detect_version_flags(f"{cand_t} {cand_a}")
        for tag in VERSION_TAG_PATTERNS:
            want_has = tag in want_flags
            cand_has = tag in cand_flags
            if want_has and cand_has:
                score -= 15.0
            elif not want_has and cand_has:
                score += 40.0
            elif want_has and not cand_has:
                score += 12.0

    return score

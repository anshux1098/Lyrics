//! Pure Rust 4-Stage Music Metadata Normalization, Enhanced LRC Parser,
//! 3-Provider Waterfall Fetcher (LRCLIB -> Musixmatch -> NetEase), and Settings store.

use std::collections::HashSet;
use std::fs;
use std::path::PathBuf;
use std::process::{Command, Stdio};
use std::time::{SystemTime, UNIX_EPOCH};

use serde::{Deserialize, Serialize};

pub const BREAK_MARKER: &str = "\u{266a} \u{2022} \u{2022} \u{2022}";
pub const NO_LYRICS: &str = "\u{2014} NO LYRICS \u{2014}";
pub const NO_INSTRUMENTAL: &str = "\u{2014} INSTRUMENTAL \u{2014}";

const USER_AGENT: &str = "MinimalLyrics/1.6";
const BROWSER_UA: &str = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36";
const LRC_API_SEARCH: &str = "https://lrclib.net/api/search";
const MXM_API_BASE: &str = "https://apic-desktop.musixmatch.com/ws/1.1/";
const MXM_APP_ID: &str = "web-desktop-app-v1.0";
const NETEASE_SEARCH_API: &str = "https://music.163.com/api/search/get/web?type=1&limit=5&s=";
const NETEASE_LYRIC_API: &str = "https://music.163.com/api/song/lyric?os=pc&lv=-1&kv=-1&id=";

#[derive(Clone, Copy, Debug, Default, PartialEq, Eq, Serialize, Deserialize)]
pub enum LookMode {
    Minimal,
    #[default]
    Frosted,
    Studio,
}

impl LookMode {
    pub fn next(self) -> Self {
        match self {
            Self::Minimal => Self::Frosted,
            Self::Frosted => Self::Studio,
            Self::Studio => Self::Minimal,
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Minimal => "Minimal",
            Self::Frosted => "Frosted Glass",
            Self::Studio => "Studio Card",
        }
    }
}

#[derive(Clone, Debug, Serialize, Deserialize)]
pub struct AppSettings {
    #[serde(default)]
    pub window_pos: Option<(i32, i32)>,
    #[serde(default)]
    pub look: LookMode,
    #[serde(default)]
    pub dark_ink: bool,
    #[serde(default)]
    pub expanded: bool,
    #[serde(default)]
    pub gpu_blur: bool,
    #[serde(default)]
    pub pin_controls: bool,
    #[serde(default)]
    pub always_on_top: bool,
}

impl Default for AppSettings {
    fn default() -> Self {
        Self {
            window_pos: None,
            look: LookMode::Frosted,
            dark_ink: false,
            expanded: false,
            gpu_blur: false,
            pin_controls: false,
            always_on_top: false,
        }
    }
}

pub fn settings_path() -> PathBuf {
    if let Ok(lad) = std::env::var("LOCALAPPDATA")
        && !lad.trim().is_empty()
    {
        return PathBuf::from(lad).join("Temp").join("lyricsh_rune_settings.json");
    }
    if let Ok(tmp) = std::env::var("TEMP")
        && !tmp.trim().is_empty()
    {
        return PathBuf::from(tmp).join("lyricsh_rune_settings.json");
    }
    PathBuf::from("lyricsh_rune_settings.json")
}

pub fn load_settings() -> AppSettings {
    let path = settings_path();
    let Ok(raw) = fs::read_to_string(path) else {
        return AppSettings::default();
    };
    serde_json::from_str(&raw).unwrap_or_default()
}

pub fn save_settings(settings: &AppSettings) {
    let path = settings_path();
    if let Ok(raw) = serde_json::to_string_pretty(settings) {
        let _ = fs::write(path, raw);
    }
}

pub fn default_broadcast_path() -> PathBuf {
    if let Ok(p) = std::env::var("LYRICSH_BROADCAST_FILE")
        && !p.trim().is_empty()
    {
        return PathBuf::from(p);
    }
    if let Ok(lad) = std::env::var("LOCALAPPDATA")
        && !lad.trim().is_empty()
    {
        return PathBuf::from(lad).join("Temp").join("lyricsh_broadcast.json");
    }
    if let Ok(tmp) = std::env::var("TEMP")
        && !tmp.trim().is_empty()
    {
        return PathBuf::from(tmp).join("lyricsh_broadcast.json");
    }
    PathBuf::from("lyricsh_broadcast.json")
}

pub fn candidate_lyrics_dirs() -> Vec<PathBuf> {
    let mut dirs = Vec::new();
    if let Ok(profile) = std::env::var("USERPROFILE")
        && !profile.trim().is_empty()
    {
        dirs.push(
            PathBuf::from(profile)
                .join("Documents")
                .join("Rainmeter")
                .join("Skins")
                .join("MinimalLyrics")
                .join("@Resources")
                .join("Lyrics"),
        );
    }
    dirs.push(PathBuf::from(r"C:\lyricsh\MinimalLyrics\@Resources\Lyrics"));
    dirs.push(PathBuf::from(r"..\MinimalLyrics\@Resources\Lyrics"));
    dirs
}

pub fn preferred_cache_dir() -> PathBuf {
    for dir in candidate_lyrics_dirs() {
        if dir.exists() {
            return dir;
        }
    }
    let fallback = PathBuf::from(r"C:\lyricsh\MinimalLyrics\@Resources\Lyrics");
    let _ = fs::create_dir_all(&fallback);
    fallback
}

#[derive(Clone, Debug)]
pub struct LrcWord {
    pub time: f64,
    pub end_char: usize,
}

#[derive(Clone, Debug)]
pub struct LrcEntry {
    pub time: f64,
    pub text: String,
    pub words: Vec<LrcWord>,
    pub is_break: bool,
}

pub fn parse_time_tag(tag: &str) -> Option<f64> {
    let parts: Vec<&str> = tag.trim().split(':').collect();
    if parts.len() == 2 {
        let m = parts[0].parse::<f64>().ok()?;
        let s = parts[1].parse::<f64>().ok()?;
        Some(m * 60.0 + s)
    } else if parts.len() == 3 {
        let h = parts[0].parse::<f64>().ok()?;
        let m = parts[1].parse::<f64>().ok()?;
        let s = parts[2].parse::<f64>().ok()?;
        Some(h * 3600.0 + m * 60.0 + s)
    } else {
        None
    }
}

fn parse_word_tags(raw: &str) -> (String, Vec<LrcWord>) {
    if !raw.contains('<') {
        return (raw.trim().to_string(), Vec::new());
    }
    let mut words = Vec::new();
    let mut clean = String::new();
    let mut clean_chars = 0usize;
    let mut current_time: Option<f64> = None;
    let mut rest = raw;

    while let Some(open) = rest.find('<') {
        let prefix = &rest[..open];
        if !prefix.is_empty() {
            clean.push_str(prefix);
            clean_chars += prefix.chars().count();
            if let Some(t) = current_time {
                words.push(LrcWord { time: t, end_char: clean_chars });
            }
        }
        let after_open = &rest[open + 1..];
        if let Some(close) = after_open.find('>') {
            let inner = &after_open[..close];
            if let Some(ts) = parse_time_tag(inner) {
                current_time = Some(ts);
            }
            rest = &after_open[close + 1..];
        } else {
            clean.push_str(&rest[open..]);
            rest = "";
            break;
        }
    }
    if !rest.is_empty() {
        clean.push_str(rest);
        clean_chars += rest.chars().count();
        if let Some(t) = current_time {
            words.push(LrcWord { time: t, end_char: clean_chars });
        }
    }
    (clean.trim().to_string(), words)
}

pub fn parse_lrc_text(raw: &str) -> (Vec<LrcEntry>, f64) {
    let content = raw.trim_start_matches('\u{feff}').replace("\r\n", "\n");
    let mut offset_sec = 0.0;
    let mut raw_entries: Vec<(f64, String, Vec<LrcWord>, bool)> = Vec::new();

    for line in content.lines() {
        let trimmed = line.trim();
        if let Some(rest) = trimmed.strip_prefix("[offset:")
            && let Some(end_idx) = rest.find(']')
            && let Ok(ms) = rest[..end_idx].trim().parse::<f64>()
        {
            offset_sec = ms / 1000.0;
        }

        let mut tags = Vec::new();
        let mut remainder = trimmed;
        while let Some(open) = remainder.find('[') {
            let Some(close) = remainder[open + 1..].find(']') else {
                break;
            };
            let inner = &remainder[open + 1..open + 1 + close];
            if let Some(ts) = parse_time_tag(inner) {
                tags.push(ts);
            }
            remainder = &remainder[open + 1 + close + 1..];
        }

        if !tags.is_empty() {
            let (clean_text, words) = parse_word_tags(remainder);
            let is_empty = clean_text.is_empty();
            for ts in tags {
                raw_entries.push((ts, clean_text.clone(), words.clone(), is_empty));
            }
        }
    }

    raw_entries.sort_by(|a, b| a.0.partial_cmp(&b.0).unwrap_or(std::cmp::Ordering::Equal));
    if !raw_entries.iter().any(|e| !e.3) {
        return (Vec::new(), offset_sec);
    }

    let mut entries: Vec<LrcEntry> = Vec::new();
    for (ts, txt, words, is_empty) in raw_entries {
        if !is_empty {
            entries.push(LrcEntry {
                time: ts,
                text: txt,
                words,
                is_break: false,
            });
        } else if let Some(last) = entries.last()
            && !last.is_break
        {
            entries.push(LrcEntry {
                time: ts,
                text: BREAK_MARKER.to_string(),
                words: Vec::new(),
                is_break: true,
            });
        }
    }
    (entries, offset_sec)
}

pub fn clean_filename(s: &str) -> String {
    s.chars()
        .filter(|c| !matches!(c, '<' | '>' | ':' | '"' | '/' | '\\' | '|' | '?' | '*') && !c.is_control())
        .collect::<String>()
        .trim()
        .to_string()
}

// ============================================================================
// Pure Rust 4-Stage LyricResolver Algorithm
// ============================================================================

#[derive(Clone, Debug, Default, PartialEq, Eq)]
pub struct VersionFlags {
    pub remix: bool,
    pub live: bool,
    pub acoustic: bool,
    pub lofi: bool,
    pub reprise: bool,
    pub slowed: bool,
    pub sped_up: bool,
    pub instrumental: bool,
    pub demo: bool,
}

impl VersionFlags {
    pub fn any(&self) -> bool {
        self.remix
            || self.live
            || self.acoustic
            || self.lofi
            || self.reprise
            || self.slowed
            || self.sped_up
            || self.instrumental
            || self.demo
    }
}

#[derive(Clone, Debug)]
pub struct NormalizedMetadata {
    pub edition_artist: String,
    pub edition_title: String,
    pub core_artist: String,
    pub core_title: String,
    pub primary_artist: Option<String>,
    pub embedded_artist: Option<String>,
    pub embedded_title: Option<String>,
    pub version_flags: VersionFlags,
}

#[derive(Clone, Debug)]
pub struct QueryStep {
    pub provider: &'static str,
    pub artist: String,
    pub title: String,
    pub structured: bool,
}

fn trim_spaces(s: &str) -> String {
    s.split_whitespace().collect::<Vec<_>>().join(" ")
}

fn strip_pipe_segments(title: &str) -> String {
    let s = trim_spaces(title);
    if let Some((first, _)) = s.split_once('|') {
        let f = trim_spaces(first);
        if !f.is_empty() {
            return f;
        }
    }
    s
}

pub fn detect_version_flags(text: &str) -> VersionFlags {
    let low = trim_spaces(text).to_lowercase();
    let has = |terms: &[&str]| terms.iter().any(|t| low.contains(t));
    VersionFlags {
        remix: has(&["remix", "re-mix", "bootleg", "vip mix", "club mix", "extended mix", "dub mix", "mashup"]),
        live: low == "live" || low.starts_with("live ") || low.ends_with(" live")
            || has(&["live at ", "live from ", "live in ", "unplugged", "mehfil", "concert"]),
        acoustic: has(&["acoustic", "stripped"]),
        lofi: has(&["lo-fi", "lofi", "chill mix"]),
        reprise: has(&["reprise", "encore", "sad version", "female version", "male version"]),
        slowed: has(&["slowed", "reverb", "chopped"]),
        sped_up: has(&["sped up", "nightcore", "fast version"]),
        instrumental: has(&["instrumental", "karaoke"]),
        demo: low == "demo" || has(&["demo version", "rough mix"]),
    }
}

fn is_video_noise(seg: &str) -> bool {
    let low = trim_spaces(seg).to_lowercase();
    const PATS: &[&str] = &[
        "official music video", "official lyric video", "official video", "official audio",
        "official visualizer", "lyric video", "music video", "lyrics video", "full video",
        "full audio", "original video", "full song", "video song", "lyrical video",
        "lyrical song", "jukebox", "audio song",
    ];
    if PATS.iter().any(|p| low.contains(p)) {
        return true;
    }
    matches!(
        low.as_str(),
        "lyrics" | "audio" | "video" | "visualizer" | "mv" | "m/v" | "hd" | "hq" | "4k" | "1080p"
    )
}

fn is_edition_or_feature(seg: &str) -> bool {
    let low = trim_spaces(seg).to_lowercase();
    const PREFIXES: &[&str] = &["feat ", "feat.", "ft ", "ft.", "featuring ", "with ", "prod ", "prod.", "produced by ", "from "];
    if PREFIXES.iter().any(|p| low.starts_with(p)) {
        return true;
    }
    const CONTAINS: &[&str] = &[
        "remastered", "remaster", "anniversary", "deluxe", "expanded edition",
        "special edition", "collector", "bonus track", "radio edit", "single version",
        "album version", "original version", "film version", "movie version",
        "duet version", "explicit", "clean version", "from \"", "from '",
        "motion picture", "soundtrack", "original score",
    ];
    if CONTAINS.iter().any(|p| low.contains(p)) {
        return true;
    }
    matches!(low.as_str(), "clean" | "mono" | "stereo" | "single" | "ep" | "album" | "ost")
}

fn is_metadata_segment(seg: &str) -> bool {
    is_video_noise(seg) || is_edition_or_feature(seg) || detect_version_flags(seg).any()
}

fn is_label_channel(artist: &str) -> bool {
    let low = trim_spaces(artist).to_lowercase();
    const LABELS: &[&str] = &[
        "t-series", "sony music india", "zee music", "saregama", "speed records",
        "yash raj films", "tips official", "tips music", "white hill music",
        "desi melodies", "eros now", "shemaroo", "venus movies", "ishtar music",
        "hum tv", "ary digital", "coke studio", "indie music label", "vyrl originals",
        "panorama music", "times music", "jjust music", "play dmf", "geet mp3",
        "humble music", "jass records", "gringo entertainments", "single track studio",
    ];
    low == "yrf" || LABELS.iter().any(|l| low.starts_with(l))
}

pub fn clean_channel_artist(artist: &str) -> String {
    let mut a = trim_spaces(artist);
    if a.is_empty() {
        return String::new();
    }
    let orig = a.clone();
    // Apple Music reports "Artist \u{2014} Album" in Artist
    if let Some((before_em, _)) = a.split_once(" \u{2014} ") {
        let trimmed = trim_spaces(before_em);
        if !trimmed.is_empty() {
            a = trimmed;
        }
    }
    let low = a.to_lowercase();
    for suffix in [" - topic", " \u{2013} topic", " \u{2014} topic"] {
        if low.ends_with(suffix) && a.len() > suffix.len() {
            a = trim_spaces(&a[..a.len() - suffix.len()]);
            break;
        }
    }
    if a.len() > 4 && a.to_uppercase().ends_with("VEVO") {
        let stem = trim_spaces(&a[..a.len() - 4]);
        if !stem.is_empty() {
            a = stem;
        }
    }
    for suffix in [" official channel", " official music", " official"] {
        if a.to_lowercase().ends_with(suffix) && a.len() > suffix.len() {
            a = trim_spaces(&a[..a.len() - suffix.len()]);
            break;
        }
    }
    if a.is_empty() { orig } else { a }
}

fn process_brackets(text: &str, keep_version: bool) -> String {
    let mut out = String::new();
    let mut rest = text;
    let mut prefix_len = 0usize;

    while !rest.is_empty() {
        let next_open = rest.find(['(', '[', '{']);
        let Some(pos) = next_open else {
            out.push_str(rest);
            break;
        };
        out.push_str(&rest[..pos]);
        prefix_len += pos;
        let open_ch = rest[pos..].chars().next().unwrap_or('(');
        let close_ch = match open_ch {
            '(' => ')',
            '[' => ']',
            _ => '}',
        };
        let after_open = &rest[pos + 1..];
        if let Some(close_pos) = after_open.find(close_ch) {
            let inner = &after_open[..close_pos];
            let is_leading = out.trim().is_empty() && prefix_len == pos;
            let is_trailing = after_open[close_pos + 1..].trim().is_empty();
            let noise = is_video_noise(inner);
            let ed_feat = is_edition_or_feature(inner);
            let ver = detect_version_flags(inner).any();
            let strip = if noise || ed_feat {
                true
            } else if ver {
                !keep_version
            } else {
                !is_leading && is_trailing && !keep_version
            };
            if !strip {
                out.push(open_ch);
                out.push_str(inner);
                out.push(close_ch);
            }
            rest = &after_open[close_pos + 1..];
        } else {
            out.push_str(&rest[pos..]);
            break;
        }
    }
    let res = trim_spaces(&out);
    if res.is_empty() { trim_spaces(text) } else { res }
}

fn strip_inline_credits(text: &str) -> String {
    let mut s = trim_spaces(text);
    if s.is_empty() {
        return String::new();
    }
    let orig = s.clone();
    let markers = [" feat.", " feat ", " ft.", " ft ", " featuring ", " prod. by ", " produced by ", " prod. "];
    loop {
        let low = s.to_lowercase();
        let mut earliest: Option<usize> = None;
        for m in markers {
            if let Some(pos) = low.find(m)
                && pos > 0
            {
                earliest = Some(earliest.map_or(pos, |e| e.min(pos)));
            }
        }
        if let Some(pos) = earliest {
            let cand = trim_spaces(&s[..pos]);
            if cand.is_empty() {
                break;
            }
            s = cand;
        } else {
            break;
        }
    }
    if s.is_empty() { orig } else { s }
}

fn strip_hyphen_suffixes(text: &str, keep_version: bool) -> String {
    let mut s = trim_spaces(text);
    if s.is_empty() {
        return String::new();
    }
    let orig = s.clone();
    loop {
        let norm = s.replace('\u{2013}', "-").replace('\u{2014}', "-");
        let Some(pos) = norm.rfind(" - ") else {
            break;
        };
        let lhs = trim_spaces(&s[..pos]);
        let rhs = trim_spaces(&s[pos + 3..]);
        if lhs.is_empty() || rhs.is_empty() {
            break;
        }
        let noise = is_video_noise(&rhs);
        let ed_feat = is_edition_or_feature(&rhs);
        let ver = detect_version_flags(&rhs).any();
        if noise || ed_feat || (!keep_version && ver) {
            s = lhs;
        } else {
            break;
        }
    }
    if s.is_empty() { orig } else { s }
}

pub fn extract_primary_artist(artist: &str) -> Option<String> {
    let a = trim_spaces(artist);
    if a.is_empty() {
        return None;
    }
    let norm = a.replace('\u{00d7}', " x ").replace('\u{2022}', ",");
    let low = norm.to_lowercase();
    let seps = [",", " & ", " / ", " + ", " x ", ";", " vs. ", " vs ", " pres. ", " pres ", " presents ", " with ", " and "];
    let mut best: Option<usize> = None;
    for sep in seps {
        if let Some(pos) = low.find(sep)
            && pos > 0
        {
            best = Some(best.map_or(pos, |b| b.min(pos)));
        }
    }
    let pos = best?;
    let primary = trim_spaces(&norm[..pos]);
    if !primary.is_empty() && primary != a {
        Some(primary)
    } else {
        None
    }
}

pub fn extract_embedded_artist_title(title: &str) -> (Option<String>, Option<String>) {
    let t = strip_pipe_segments(&trim_spaces(title));
    if t.is_empty() {
        return (None, None);
    }
    let norm = t.replace('\u{2013}', "-").replace('\u{2014}', "-");
    let Some(pos) = norm.find(" - ") else {
        return (None, None);
    };
    if pos == 0 {
        return (None, None);
    }
    let lhs = trim_spaces(&t[..pos]);
    let rhs = trim_spaces(&t[pos + 3..]);
    if lhs.is_empty() || rhs.is_empty() {
        return (None, None);
    }
    let lhs_unbr = process_brackets(&lhs, false);
    let rhs_unbr = process_brackets(&rhs, false);
    if is_metadata_segment(&lhs_unbr) || is_metadata_segment(&rhs_unbr) {
        return (None, None);
    }
    let clean_lhs = clean_channel_artist(&strip_inline_credits(&lhs_unbr));
    let clean_rhs = strip_hyphen_suffixes(&strip_inline_credits(&rhs_unbr), false);
    if !clean_lhs.is_empty() && !clean_rhs.is_empty() && !is_metadata_segment(&clean_rhs) {
        (Some(clean_lhs), Some(clean_rhs))
    } else {
        (None, None)
    }
}

pub fn normalize_metadata(artist: &str, title: &str) -> NormalizedMetadata {
    let raw_a = trim_spaces(artist);
    let raw_t = trim_spaces(title);
    let piped_t = strip_pipe_segments(&raw_t);

    let ch_a = clean_channel_artist(&raw_a);
    let edition_artist = strip_inline_credits(&process_brackets(&ch_a, true));
    let edition_title = strip_hyphen_suffixes(&strip_inline_credits(&process_brackets(&piped_t, true)), true);

    let core_artist = strip_hyphen_suffixes(&strip_inline_credits(&process_brackets(&ch_a, false)), false);
    let core_title = strip_hyphen_suffixes(&strip_inline_credits(&process_brackets(&piped_t, false)), false);

    let primary_artist = extract_primary_artist(&core_artist).or_else(|| extract_primary_artist(&edition_artist));
    let (embedded_artist, embedded_title) = extract_embedded_artist_title(&raw_t);
    let version_flags = detect_version_flags(&format!("{raw_t} {raw_a}"));

    NormalizedMetadata {
        edition_artist,
        edition_title,
        core_artist,
        core_title,
        primary_artist,
        embedded_artist,
        embedded_title,
        version_flags,
    }
}

pub fn build_query_waterfall(artist: &str, title: &str) -> Vec<QueryStep> {
    let mut queue = Vec::new();
    let mut seen: HashSet<(String, String)> = HashSet::new();

    let mut push_lrc = |a: &str, t: &str, structured: bool| {
        let ca = trim_spaces(a);
        let ct = trim_spaces(t);
        if ca.is_empty() && ct.is_empty() {
            return;
        }
        let sig = (ca.to_lowercase(), ct.to_lowercase());
        if seen.insert(sig) {
            queue.push(QueryStep {
                provider: "lrclib",
                artist: ca,
                title: ct,
                structured: structured && !a.is_empty() && !t.is_empty(),
            });
        }
    };

    let info = normalize_metadata(artist, title);
    if is_label_channel(artist)
        && let (Some(ea), Some(et)) = (&info.embedded_artist, &info.embedded_title)
    {
        push_lrc(ea, et, true);
    }
    if info.edition_artist != info.core_artist || info.edition_title != info.core_title {
        push_lrc(&info.edition_artist, &info.edition_title, true);
    }
    push_lrc(&info.core_artist, &info.core_title, false);
    if let Some(prim) = &info.primary_artist {
        push_lrc(prim, &info.core_title, false);
    }
    if let (Some(ea), Some(et)) = (&info.embedded_artist, &info.embedded_title) {
        push_lrc(ea, et, false);
    }

    let q_artist = if is_label_channel(&info.core_artist) {
        info.embedded_artist.clone().unwrap_or_else(|| info.core_artist.clone())
    } else {
        info.primary_artist.clone().unwrap_or_else(|| info.core_artist.clone())
    };
    let q_title = if is_label_channel(&info.core_artist) {
        info.embedded_title.clone().unwrap_or_else(|| info.core_title.clone())
    } else {
        info.core_title.clone()
    };

    if !q_artist.is_empty() || !q_title.is_empty() {
        queue.push(QueryStep {
            provider: "musixmatch",
            artist: q_artist.clone(),
            title: q_title.clone(),
            structured: true,
        });
        queue.push(QueryStep {
            provider: "netease",
            artist: q_artist,
            title: q_title,
            structured: false,
        });
    }

    queue
}

pub fn find_lrc_file_for_track(artist: &str, title: &str) -> Option<PathBuf> {
    let raw_a = clean_filename(artist);
    let raw_t = clean_filename(title);
    if raw_a.is_empty() && raw_t.is_empty() {
        return None;
    }
    let norm = normalize_metadata(artist, title);
    let clean_a = clean_filename(&norm.core_artist);
    let clean_t = clean_filename(&norm.core_title);
    let prim_a = norm.primary_artist.as_deref().map(clean_filename).unwrap_or_default();

    let mut candidates = vec![
        format!("{raw_a} - {raw_t}.lrc"),
        format!("{clean_a} - {clean_t}.lrc"),
    ];
    if !prim_a.is_empty() {
        candidates.push(format!("{prim_a} - {clean_t}.lrc"));
        candidates.push(format!("{prim_a} - {raw_t}.lrc"));
    }

    for dir in candidate_lyrics_dirs() {
        for cand in &candidates {
            let p = dir.join(cand);
            if p.exists() {
                return Some(p);
            }
        }
        if !clean_t.is_empty()
            && let Ok(read_dir) = fs::read_dir(&dir)
        {
            let suffix = format!(" - {}.lrc", clean_t.to_lowercase());
            for entry in read_dir.flatten() {
                let fname = entry.file_name().to_string_lossy().to_lowercase();
                if fname.ends_with(&suffix) {
                    return Some(entry.path());
                }
            }
        }
    }
    None
}

// ============================================================================
// Pure Rust 3-Provider HTTP Fetcher (curl.exe, zero Python runtime)
// ============================================================================

fn url_encode(s: &str) -> String {
    let mut out = String::with_capacity(s.len() * 2);
    for b in s.as_bytes() {
        match b {
            b'A'..=b'Z' | b'a'..=b'z' | b'0'..=b'9' | b'-' | b'_' | b'.' | b'~' => {
                out.push(*b as char);
            }
            b' ' => out.push_str("%20"),
            _ => out.push_str(&format!("%{:02X}", b)),
        }
    }
    out
}

fn curl_get(url: &str, ua: &str, referer: Option<&str>) -> Option<String> {
    let mut cmd = Command::new("curl.exe");
    cmd.args(["-s", "-L", "--compressed", "-A", ua, "--connect-timeout", "3", "--max-time", "6"]);
    if let Some(r) = referer {
        cmd.args(["-H", &format!("Referer: {r}")]);
    }
    cmd.arg(url);
    cmd.stdout(Stdio::piped()).stderr(Stdio::null());
    #[cfg(target_os = "windows")]
    {
        use std::os::windows::process::CommandExt;
        cmd.creation_flags(0x0800_0000); // CREATE_NO_WINDOW
    }
    let out = cmd.output().ok()?;
    if !out.status.success() {
        return None;
    }
    Some(String::from_utf8_lossy(&out.stdout).into_owned())
}

#[derive(Deserialize)]
struct LrcLibCand {
    #[serde(default)]
    instrumental: bool,
    #[serde(default, rename = "trackName")]
    track_name: Option<String>,
    #[serde(default, rename = "artistName")]
    artist_name: Option<String>,
    #[serde(default)]
    duration: Option<f64>,
    #[serde(default, rename = "syncedLyrics")]
    synced_lyrics: Option<String>,
}

fn score_lrclib_cand(cand: &LrcLibCand, norm: &NormalizedMetadata, dur: f64) -> Option<f64> {
    if cand.instrumental {
        return None;
    }
    let synced = cand.synced_lyrics.as_deref()?.trim();
    if synced.is_empty() {
        return None;
    }
    let mut diff = if let Some(cd) = cand.duration
        && dur > 0.0
    {
        (cd - dur).abs()
    } else {
        0.0
    };
    if diff <= 2.0 {
        diff *= 0.5;
    } else if diff > 15.0 {
        diff *= 5.0;
    }
    let mut score = diff;
    let want_a = norm.core_artist.to_lowercase();
    let want_t = norm.core_title.to_lowercase();
    if let Some(ca) = &cand.artist_name
        && normalize_metadata(ca, "").core_artist.to_lowercase() == want_a
    {
        score -= 6.0;
    }
    if let Some(ct) = &cand.track_name {
        if normalize_metadata("", ct).core_title.to_lowercase() == want_t {
            score -= 10.0;
        }
        let cflags = detect_version_flags(ct);
        if norm.version_flags.remix == cflags.remix && norm.version_flags.live == cflags.live {
            if norm.version_flags.any() {
                score -= 15.0;
            }
        } else if !norm.version_flags.any() && cflags.any() {
            score += 40.0;
        }
    }
    Some(score)
}

fn mxm_token_cache_path() -> PathBuf {
    std::env::temp_dir().join("lyricsh_mxm_token.cache")
}

fn get_musixmatch_token() -> Option<String> {
    let now = SystemTime::now().duration_since(UNIX_EPOCH).ok()?.as_secs();
    let cache_p = mxm_token_cache_path();
    if let Ok(raw) = fs::read_to_string(&cache_p)
        && let Some((ts_s, tok)) = raw.trim().split_once(':')
        && let Ok(ts) = ts_s.parse::<u64>()
        && now.saturating_sub(ts) < 540
        && !tok.is_empty()
    {
        return Some(tok.to_string());
    }
    let url = format!("{MXM_API_BASE}token.get?app_id={MXM_APP_ID}");
    let body = curl_get(&url, BROWSER_UA, None)?;
    let v: serde_json::Value = serde_json::from_str(&body).ok()?;
    let tok = v.pointer("/message/body/user_token")?.as_str()?.to_string();
    if !tok.is_empty() {
        let _ = fs::write(&cache_p, format!("{now}:{tok}"));
        Some(tok)
    } else {
        None
    }
}

pub enum FetchOutcome {
    Synced(String),
    Instrumental,
    NotFound,
}

pub fn fetch_lyrics_multi_provider(artist: &str, title: &str, duration: f64) -> FetchOutcome {
    let steps = build_query_waterfall(artist, title);
    let norm = normalize_metadata(artist, title);
    let mut saw_instrumental = false;

    for step in steps {
        match step.provider {
            "lrclib" => {
                let url = if step.structured {
                    format!(
                        "{LRC_API_SEARCH}?track_name={}&artist_name={}",
                        url_encode(&step.title),
                        url_encode(&step.artist)
                    )
                } else {
                    format!(
                        "{LRC_API_SEARCH}?q={}",
                        url_encode(&trim_spaces(&format!("{} {}", step.artist, step.title)))
                    )
                };
                if let Some(body) = curl_get(&url, USER_AGENT, None)
                    && let Ok(cands) = serde_json::from_str::<Vec<LrcLibCand>>(&body)
                {
                    let mut best: Option<(f64, String)> = None;
                    for c in &cands {
                        if c.instrumental {
                            saw_instrumental = true;
                        }
                        if let Some(sc) = score_lrclib_cand(c, &norm, duration)
                            && best.as_ref().is_none_or(|(bs, _)| sc < *bs)
                            && let Some(ref lrc) = c.synced_lyrics
                        {
                            best = Some((sc, lrc.clone()));
                        }
                    }
                    if let Some((_, lrc)) = best {
                        return FetchOutcome::Synced(lrc);
                    }
                }
            }
            "musixmatch" => {
                if let Some(tok) = get_musixmatch_token() {
                    let url = format!(
                        "{MXM_API_BASE}macro.subtitles.get?format=json&namespace=lyrics_richsynched&subtitle_format=lrc&app_id={MXM_APP_ID}&q_artist={}&q_track={}&usertoken={}",
                        url_encode(&step.artist),
                        url_encode(&step.title),
                        url_encode(&tok)
                    );
                    if let Some(body) = curl_get(&url, BROWSER_UA, None)
                        && let Ok(v) = serde_json::from_str::<serde_json::Value>(&body)
                    {
                        if let Some(sub) = v
                            .pointer("/message/body/macro_calls/track.subtitles.get/message/body/subtitle_list/0/subtitle/subtitle_body")
                            .and_then(|x| x.as_str())
                            && !sub.trim().is_empty()
                        {
                            return FetchOutcome::Synced(sub.to_string());
                        }
                        if v.pointer("/message/body/macro_calls/matcher.track.get/message/body/track/instrumental")
                            .and_then(|x| x.as_i64())
                            == Some(1)
                        {
                            saw_instrumental = true;
                        }
                    }
                }
            }
            "netease" => {
                let q = url_encode(&trim_spaces(&format!("{} {}", step.artist, step.title)));
                if let Some(body) = curl_get(&format!("{NETEASE_SEARCH_API}{q}"), BROWSER_UA, Some("https://music.163.com"))
                    && let Ok(v) = serde_json::from_str::<serde_json::Value>(&body)
                    && let Some(song_id) = v.pointer("/result/songs/0/id").and_then(|x| x.as_u64())
                    && let Some(lrc_body) = curl_get(
                        &format!("{NETEASE_LYRIC_API}{song_id}"),
                        BROWSER_UA,
                        Some("https://music.163.com"),
                    )
                    && let Ok(lv) = serde_json::from_str::<serde_json::Value>(&lrc_body)
                    && let Some(raw_lrc) = lv.pointer("/lrc/lyric").and_then(|x| x.as_str())
                    && !parse_lrc_text(raw_lrc).0.is_empty()
                {
                    return FetchOutcome::Synced(raw_lrc.to_string());
                }
            }
            _ => {}
        }
    }

    if saw_instrumental {
        FetchOutcome::Instrumental
    } else {
        FetchOutcome::NotFound
    }
}

//! MinimalLyrics Native GPU Desktop Wallpaper Widget & Studio Card built with Rune.
//!
//! Optimized for low memory footprint (~10–25 MB) with native WinRT GSMTC media
//! session streaming, zero Python runtime dependency, and Apple-Music-grade motion:
//! 1. Desktop Wallpaper Z-order pinning (`HWND_BOTTOM` / `AlwaysOnBottom` by default so it never
//!    floats over other apps, with optional Always-on-Top toggle via Tray or `A` key)
//! 2. Hover-only auto-hiding controls toolbar (hidden when mouse leaves; press `H` to pin/unpin)
//! 3. Click-through Gaming Lock mode + System Tray + global shortcut (`Ctrl+Shift+L`)
//! 4. Display-rate (60–120fps) Apple-Music-style whole-word brightness sweep & vertical spring glide
//! 5. Multi-line lyric wrapping (`.max_lines(2)`) with zero mid-word cuts or `...` truncation
//! 6. Animated instrumental / intro beat pulse (`♪ • • •`)
//! 7. Expandable 3-line -> 7-line scrollable drawer (`E` key or double-click) with click-to-seek
//! 8. Pure Rust 4-stage `LyricResolver` + 3-provider fetcher (LRCLIB -> Musixmatch -> NetEase)

#![forbid(unsafe_code)]
#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod gsmtc;
mod resolver;

use std::collections::HashSet;
use std::fs;
use std::path::{Path, PathBuf};
use std::sync::{Arc, Mutex, OnceLock, mpsc};
use std::time::{Duration, Instant, SystemTime};

use gsmtc::{GsmtcSnapshot, NativeReader};
use resolver::{
    AppSettings, BREAK_MARKER, FetchOutcome, LookMode, LrcEntry, NO_INSTRUMENTAL, NO_LYRICS,
    clean_filename, default_broadcast_path, fetch_lyrics_multi_provider, find_lrc_file_for_track,
    load_settings, parse_lrc_text, preferred_cache_dir, save_settings,
};
use rune::tok::motion;
use rune::{
    Anim, App, AppSpec, Color, Curve, Cx, Cycle, Easing, El, GpuMemoryPolicy, Key, KeyEvent,
    MacWindowOptions, PrewarmEffects, ScrollSpec, Span, Spring, TextStyle, Transition, Tray,
    TrayEvent, TrayIcon, TrayItem, TraySpec, Tx, WindowHandle, WindowOptions, WindowSpec, col, el,
    oklch, oklcha, row, text,
};
use serde::Deserialize;

const COMPACT_SIZE: (f32, f32) = (640.0, 236.0);
const EXPANDED_SIZE: (f32, f32) = (640.0, 400.0);
const LINE_LEAD_SEC: f64 = 1.35;
const INTRO_THRESHOLD_SEC: f64 = 5.0;

static WINDOW_SLOT: OnceLock<Mutex<Option<WindowHandle>>> = OnceLock::new();
static SEEK_SENDER: OnceLock<Mutex<Option<mpsc::Sender<f64>>>> = OnceLock::new();

fn window_slot() -> &'static Mutex<Option<WindowHandle>> {
    WINDOW_SLOT.get_or_init(|| Mutex::new(None))
}

fn seek_sender_slot() -> &'static Mutex<Option<mpsc::Sender<f64>>> {
    SEEK_SENDER.get_or_init(|| Mutex::new(None))
}

pub fn sanitize_meta(s: &str) -> String {
    let t = s.trim();
    if t.is_empty()
        || t == "0"
        || t.eq_ignore_ascii_case("not playing")
        || t.eq_ignore_ascii_case("connecting...")
        || t.eq_ignore_ascii_case("connecting\u{2026}")
        || t.eq_ignore_ascii_case("unknown")
        || t.eq_ignore_ascii_case("none")
    {
        String::new()
    } else {
        t.to_string()
    }
}

pub fn apply_window_z_order(wh: &WindowHandle, always_on_top: bool) {
    if always_on_top {
        let _ = wh.set_always_on_bottom(false);
        wh.set_always_on_top(true);
    } else {
        wh.set_always_on_top(false);
        let _ = wh.set_always_on_bottom(true);
    }
}

#[derive(Clone, Debug, Deserialize, Default)]
struct BroadcastPayload {
    #[serde(default)]
    artist: String,
    #[serde(default)]
    title: String,
    #[serde(default)]
    prev: String,
    #[serde(default)]
    current: String,
    #[serde(default)]
    next: String,
    #[serde(default)]
    state: i32,
    #[serde(default)]
    position: f64,
    #[serde(default)]
    duration: f64,
    #[serde(default)]
    status: String,
}

#[derive(Clone, Copy, Debug)]
enum TrayCmd {
    ToggleLock,
    ToggleTopmost,
    CycleLook,
    ToggleTheme,
    ToggleExpand,
    Refetch,
    ResetOffset,
    Quit,
}

pub struct LyricsState {
    pub look: LookMode,
    pub dark_ink: bool,
    pub expanded: bool,
    pub gpu_blur: bool,
    pub pin_controls: bool,
    pub click_through: bool,
    pub always_on_top: bool,
    pub artist: String,
    pub title: String,
    pub prev_line: String,
    pub current_line: String,
    pub next_line: String,
    pub status: String,
    pub playback_state: i32,
    pub position: f64,
    pub duration: f64,
    pub pos_anchor_sec: f64,
    pub pos_anchor_at: Instant,
    pub offset_sec: f64,
    pub lrc_file_offset_sec: f64,
    pub karaoke_ratio: f32,
    pub toast: Option<String>,
    pub toast_set_at: Option<Instant>,
    pub last_poll_at: f64,
    pub broadcast_path: PathBuf,
    pub loaded_lrc: Vec<LrcEntry>,
    pub loaded_lrc_path: Option<PathBuf>,
    pub loaded_track_key: String,
    pub active_line_idx: usize,
    pub line_transition_seq: u64,
    pub window_pos: Option<(i32, i32)>,
    pub fetching_keys: Arc<Mutex<HashSet<String>>>,
    pub fetched_keys: Arc<Mutex<HashSet<String>>>,
}

impl Default for LyricsState {
    fn default() -> Self {
        Self {
            look: LookMode::Frosted,
            dark_ink: false,
            expanded: false,
            gpu_blur: false,
            pin_controls: true, // true for deterministic unit tests/scenes; desktop init sets false
            click_through: false,
            always_on_top: false,
            artist: String::new(),
            title: String::new(),
            prev_line: String::new(),
            current_line: NO_LYRICS.to_string(),
            next_line: String::new(),
            status: "waiting".to_string(),
            playback_state: 0,
            position: 0.0,
            duration: 0.0,
            pos_anchor_sec: 0.0,
            pos_anchor_at: Instant::now(),
            offset_sec: 0.0,
            lrc_file_offset_sec: 0.0,
            karaoke_ratio: 0.0,
            toast: None,
            toast_set_at: None,
            last_poll_at: -1.0,
            broadcast_path: default_broadcast_path(),
            loaded_lrc: Vec::new(),
            loaded_lrc_path: None,
            loaded_track_key: String::new(),
            active_line_idx: 0,
            line_transition_seq: 0,
            window_pos: None,
            fetching_keys: Arc::new(Mutex::new(HashSet::new())),
            fetched_keys: Arc::new(Mutex::new(HashSet::new())),
        }
    }
}

impl LyricsState {
    pub fn from_saved_settings(gpu_blur_flag: bool) -> Self {
        let cfg = load_settings();
        Self {
            look: cfg.look,
            dark_ink: cfg.dark_ink,
            expanded: cfg.expanded,
            gpu_blur: gpu_blur_flag || cfg.gpu_blur,
            // Always start with auto-hide toolbar enabled so controls never stick on screen
            pin_controls: false,
            always_on_top: cfg.always_on_top,
            window_pos: cfg.window_pos,
            ..Self::default()
        }
    }

    pub fn persist_settings(&self) {
        if rune::is_headless() {
            return;
        }
        let cfg = AppSettings {
            window_pos: self.window_pos,
            look: self.look,
            dark_ink: self.dark_ink,
            expanded: self.expanded,
            gpu_blur: self.gpu_blur,
            pin_controls: false,
            always_on_top: self.always_on_top,
        };
        save_settings(&cfg);
    }

    pub fn set_toast(&mut self, msg: impl Into<String>) {
        self.toast = Some(msg.into());
        self.toast_set_at = Some(Instant::now());
    }

    pub fn expire_toast_if_needed(&mut self) -> bool {
        if let Some(t0) = self.toast_set_at
            && t0.elapsed() >= Duration::from_millis(1400)
        {
            self.toast = None;
            self.toast_set_at = None;
            return true;
        }
        false
    }

    pub fn live_position(&self) -> f64 {
        if self.playback_state == 1 {
            let elapsed = self.pos_anchor_at.elapsed().as_secs_f64();
            let pos = self.pos_anchor_sec + elapsed.min(2.0);
            if self.duration > 0.0 { pos.min(self.duration) } else { pos }
        } else {
            self.pos_anchor_sec
        }
    }

    pub fn toggle_click_through(&mut self) {
        self.click_through = !self.click_through;
        if let Some(ref wh) = *window_slot().lock().unwrap() {
            let _ = wh.set_click_through(self.click_through);
            apply_window_z_order(wh, self.always_on_top);
        }
        if self.click_through {
            self.set_toast("Click-Through Locked (Ctrl+Shift+L to unlock)");
        } else {
            self.set_toast("Click-Through Unlocked");
        }
    }

    pub fn toggle_always_on_top(&mut self) {
        self.always_on_top = !self.always_on_top;
        if let Some(ref wh) = *window_slot().lock().unwrap() {
            apply_window_z_order(wh, self.always_on_top);
        }
        self.persist_settings();
        if self.always_on_top {
            self.set_toast("Layer: Always on Top Overlay");
        } else {
            self.set_toast("Layer: Pinned to Desktop Wallpaper");
        }
    }

    pub fn toggle_expand(&mut self, tx: &mut Tx) {
        self.expanded = !self.expanded;
        let target = if self.expanded { EXPANDED_SIZE } else { COMPACT_SIZE };
        tx.resize_window(target);
        tx.animated();
        self.persist_settings();
        self.set_toast(if self.expanded {
            "Expanded 7-Line Lyrics (Click any line to seek)"
        } else {
            "Compact 3-Line HUD"
        });
    }

    pub fn seek_to(&mut self, target_lrc_time: f64) {
        let raw_sec = (target_lrc_time - self.lrc_file_offset_sec - self.offset_sec).max(0.0);
        self.position = raw_sec;
        self.pos_anchor_sec = raw_sec;
        self.pos_anchor_at = Instant::now();
        if let Some(ref sender) = *seek_sender_slot().lock().unwrap() {
            let _ = sender.send(raw_sec);
        }
        self.sync_lines_from_lrc();
    }

    pub fn trigger_refetch(&mut self) {
        if self.artist.is_empty() && self.title.is_empty() {
            return;
        }
        if let Some(ref p) = self.loaded_lrc_path {
            let _ = fs::remove_file(p);
        }
        let key = format!("{}\0{}", self.artist, self.title);
        self.fetched_keys.lock().unwrap().remove(&key);
        self.loaded_lrc.clear();
        self.loaded_lrc_path = None;
        self.loaded_track_key.clear();
        self.status = "fetching".to_string();
        self.set_toast("Re-fetching lyrics...");
        self.ensure_lrc_loaded();
    }

    pub fn ensure_lrc_loaded(&mut self) {
        self.artist = sanitize_meta(&self.artist);
        self.title = sanitize_meta(&self.title);
        if self.artist.is_empty() && self.title.is_empty() {
            self.loaded_lrc.clear();
            self.loaded_lrc_path = None;
            self.loaded_track_key.clear();
            return;
        }
        let key = format!("{}\0{}", self.artist, self.title);
        if key == self.loaded_track_key {
            return;
        }
        self.loaded_track_key = key.clone();
        self.loaded_lrc.clear();
        self.loaded_lrc_path = None;
        self.lrc_file_offset_sec = 0.0;
        self.offset_sec = 0.0;

        if let Some(path) = find_lrc_file_for_track(&self.artist, &self.title)
            && let Ok(raw) = fs::read_to_string(&path)
        {
            let (entries, off) = parse_lrc_text(&raw);
            if !entries.is_empty() {
                self.loaded_lrc = entries;
                self.lrc_file_offset_sec = off;
                self.loaded_lrc_path = Some(path);
                return;
            }
        }

        if (self.artist.is_empty() && self.title.is_empty()) || rune::is_headless() {
            return;
        }
        if self.fetched_keys.lock().unwrap().contains(&key)
            || self.fetching_keys.lock().unwrap().contains(&key)
        {
            return;
        }

        self.fetching_keys.lock().unwrap().insert(key.clone());
        let fetch_artist = self.artist.clone();
        let fetch_title = self.title.clone();
        let fetch_dur = self.duration;
        let fetching_set = self.fetching_keys.clone();
        let fetched_set = self.fetched_keys.clone();

        std::thread::spawn(move || {
            let outcome = fetch_lyrics_multi_provider(&fetch_artist, &fetch_title, fetch_dur);
            if let FetchOutcome::Synced(content) = outcome {
                let dir = preferred_cache_dir();
                let fname = format!(
                    "{} - {}.lrc",
                    clean_filename(&fetch_artist),
                    clean_filename(&fetch_title)
                );
                let _ = fs::write(dir.join(fname), content);
            }
            fetching_set.lock().unwrap().remove(&key);
            fetched_set.lock().unwrap().insert(key);
        });
    }

    pub fn sync_lines_from_lrc(&mut self) {
        if self.loaded_lrc.is_empty()
            && let Some(path) = find_lrc_file_for_track(&self.artist, &self.title)
            && let Ok(raw) = fs::read_to_string(&path)
        {
            let (entries, off) = parse_lrc_text(&raw);
            if !entries.is_empty() {
                self.loaded_lrc = entries;
                self.lrc_file_offset_sec = off;
                self.loaded_lrc_path = Some(path);
            }
        }

        if self.loaded_lrc.is_empty() {
            let key = format!("{}\0{}", self.artist, self.title);
            if self.fetching_keys.lock().unwrap().contains(&key) {
                self.status = "fetching".to_string();
                self.current_line = "...".to_string();
            }
            return;
        }

        let eff_pos =
            self.live_position() + LINE_LEAD_SEC + self.lrc_file_offset_sec + self.offset_sec;
        let first_t = self.loaded_lrc[0].time;
        if eff_pos < first_t && first_t >= INTRO_THRESHOLD_SEC && eff_pos < (first_t - 0.5) {
            if self.current_line != BREAK_MARKER {
                self.line_transition_seq = self.line_transition_seq.wrapping_add(1);
            }
            self.prev_line.clear();
            self.current_line = BREAK_MARKER.to_string();
            self.next_line = self.loaded_lrc[0].text.clone();
            self.karaoke_ratio = 0.0;
            self.status = "ok".to_string();
            return;
        }

        let mut idx = 0usize;
        for (i, entry) in self.loaded_lrc.iter().enumerate() {
            if entry.time <= eff_pos {
                idx = i;
            } else {
                break;
            }
        }

        if idx != self.active_line_idx {
            self.active_line_idx = idx;
            self.line_transition_seq = self.line_transition_seq.wrapping_add(1);
        }

        self.prev_line = if idx > 0 {
            self.loaded_lrc[idx - 1].text.clone()
        } else {
            String::new()
        };
        self.current_line = self.loaded_lrc[idx].text.clone();
        self.next_line = if idx + 1 < self.loaded_lrc.len() {
            self.loaded_lrc[idx + 1].text.clone()
        } else {
            String::new()
        };
        self.status = "ok".to_string();

        let start_t = self.loaded_lrc[idx].time;
        let line_end_t = if idx + 1 < self.loaded_lrc.len() {
            self.loaded_lrc[idx + 1].time
        } else if self.duration > start_t {
            self.duration
        } else {
            start_t + 4.0
        };

        if self.loaded_lrc[idx].is_break {
            self.karaoke_ratio = 0.0;
        } else if !self.loaded_lrc[idx].words.is_empty() {
            // Smoothly interpolate within Enhanced LRC word timestamps
            let total_chars = self.loaded_lrc[idx].text.chars().count().max(1) as f64;
            let words = &self.loaded_lrc[idx].words;
            let mut prev_char = 0.0;
            let mut prev_t = start_t;
            let mut interp_chars = total_chars;
            for (wi, w) in words.iter().enumerate() {
                let next_t = words
                    .get(wi + 1)
                    .map(|nw| nw.time)
                    .unwrap_or_else(|| line_end_t.max(w.time + 0.35));
                let w_start = w.time.min(prev_t);
                let w_end = next_t.max(w_start + 0.08);
                if eff_pos < w_end {
                    let frac = ((eff_pos - w_start) / (w_end - w_start)).clamp(0.0, 1.0);
                    interp_chars = prev_char + (w.end_char as f64 - prev_char) * frac;
                    break;
                }
                prev_char = w.end_char as f64;
                prev_t = next_t;
            }
            self.karaoke_ratio = (interp_chars / total_chars).clamp(0.0, 1.0) as f32;
        } else {
            // Standard LRC: pace the word sweep smoothly over the active vocal window (78% of line span)
            let raw_span = (line_end_t - start_t).clamp(0.6, 10.0);
            let vocal_span = (raw_span * 0.82).clamp(0.5, 6.5);
            self.karaoke_ratio = ((eff_pos - start_t) / vocal_span).clamp(0.0, 1.0) as f32;
        }
    }

    pub fn apply_gsmtc_snapshot(&mut self, snap: &GsmtcSnapshot) -> bool {
        let mut changed = self.expire_toast_if_needed();
        let clean_artist = sanitize_meta(&snap.artist);
        let clean_title = sanitize_meta(&snap.title);

        if snap.state != 1 || (clean_artist.is_empty() && clean_title.is_empty()) {
            if self.playback_state != 0 || self.status != "stopped" || !self.current_line.is_empty() {
                self.playback_state = 0;
                self.status = "stopped".to_string();
                self.prev_line.clear();
                self.current_line.clear();
                self.next_line.clear();
                self.karaoke_ratio = 0.0;
                changed = true;
            }
            return changed;
        }

        let prev_curr = self.current_line.clone();
        let prev_ratio = self.karaoke_ratio;

        if self.artist != clean_artist || self.title != clean_title {
            self.artist = clean_artist;
            self.title = clean_title;
            changed = true;
        }
        if self.playback_state != snap.state {
            self.playback_state = snap.state;
            changed = true;
        }
        self.duration = snap.duration.max(0.0);

        let pos_clean = snap.position.max(0.0);
        let live_drift = (pos_clean - self.live_position()).abs();
        if live_drift > 0.12 || snap.state != 1 {
            self.position = pos_clean;
            self.pos_anchor_sec = pos_clean;
            self.pos_anchor_at = Instant::now();
        }

        self.ensure_lrc_loaded();
        if !self.loaded_lrc.is_empty() {
            self.sync_lines_from_lrc();
        } else {
            let key = format!("{}\0{}", self.artist, self.title);
            let is_fetching = self.fetching_keys.lock().unwrap().contains(&key);
            self.prev_line.clear();
            self.next_line.clear();
            self.karaoke_ratio = 0.0;
            if is_fetching {
                self.current_line = "...".to_string();
                self.status = "fetching".to_string();
            } else {
                self.current_line.clear();
                self.status = "no_lyrics".to_string();
            }
        }

        if self.current_line != prev_curr || (self.karaoke_ratio - prev_ratio).abs() > 0.004 {
            changed = true;
        }
        changed
    }

    pub fn refresh_from_disk(&mut self) -> bool {
        let mut changed = self.expire_toast_if_needed();
        let Ok(raw) = fs::read_to_string(&self.broadcast_path) else {
            return changed;
        };
        let clean = raw.trim_start_matches('\u{feff}').trim();
        if clean.is_empty() {
            return changed;
        }
        let Ok(payload) = serde_json::from_str::<BroadcastPayload>(clean) else {
            return changed;
        };

        let clean_artist = sanitize_meta(&payload.artist);
        let clean_title = sanitize_meta(&payload.title);

        if payload.state != 1
            || (clean_artist.is_empty() && clean_title.is_empty())
            || payload.status == "stopped"
            || payload.status == "unavailable"
        {
            if self.playback_state != 0 || self.status != "stopped" || !self.current_line.is_empty() {
                self.playback_state = 0;
                self.status = "stopped".to_string();
                self.prev_line.clear();
                self.current_line.clear();
                self.next_line.clear();
                self.karaoke_ratio = 0.0;
                changed = true;
            }
            return changed;
        }

        let prev_curr = self.current_line.clone();
        let prev_ratio = self.karaoke_ratio;

        if self.artist != clean_artist
            || self.title != clean_title
            || self.status != payload.status
            || self.playback_state != payload.state
        {
            changed = true;
        }

        self.artist = clean_artist;
        self.title = clean_title;
        self.playback_state = payload.state;
        self.duration = payload.duration.max(0.0);

        let pos_clean = payload.position.max(0.0);
        let live_drift = (pos_clean - self.live_position()).abs();
        if live_drift > 0.15 || payload.state != 1 {
            self.position = pos_clean;
            self.pos_anchor_sec = pos_clean;
            self.pos_anchor_at = Instant::now();
        }

        self.ensure_lrc_loaded();
        if !self.loaded_lrc.is_empty() {
            self.sync_lines_from_lrc();
        } else {
            self.prev_line = payload.prev;
            self.current_line = if payload.current == NO_LYRICS {
                String::new()
            } else {
                payload.current
            };
            self.next_line = payload.next;
            self.status = if payload.status.is_empty() {
                "ok".to_string()
            } else {
                payload.status
            };
            if self.duration > 0.0 {
                self.karaoke_ratio = ((self.live_position() % 6.0) / 6.0).clamp(0.15, 0.95) as f32;
            }
        }

        if self.current_line != prev_curr || (self.karaoke_ratio - prev_ratio).abs() > 0.004 {
            changed = true;
        }
        changed
    }

    fn persist_offset_to_lrc(&self) {
        let Some(ref path) = self.loaded_lrc_path else {
            return;
        };
        let Ok(raw) = fs::read_to_string(path) else {
            return;
        };
        let total_ms = ((self.lrc_file_offset_sec + self.offset_sec) * 1000.0).round() as i64;
        let tag = format!("[offset:{total_ms}]");
        let content = raw.trim_start_matches('\u{feff}');
        let updated = if content.lines().any(|l| l.trim_start().starts_with("[offset:")) {
            content
                .lines()
                .map(|l| {
                    if l.trim_start().starts_with("[offset:") {
                        tag.as_str()
                    } else {
                        l
                    }
                })
                .collect::<Vec<_>>()
                .join("\n")
        } else {
            format!("{tag}\n{content}")
        };
        let _ = fs::write(path, updated);
    }

    pub fn nudge_offset(&mut self, delta: f64) {
        self.offset_sec = ((self.offset_sec + delta) * 100.0).round() / 100.0;
        self.persist_offset_to_lrc();
        if !self.loaded_lrc.is_empty() {
            self.sync_lines_from_lrc();
        }
        self.set_toast(format!("Sync Offset: {:+.2}s", self.offset_sec));
    }

    pub fn reset_offset(&mut self) {
        self.offset_sec = 0.0;
        self.lrc_file_offset_sec = 0.0;
        self.persist_offset_to_lrc();
        if !self.loaded_lrc.is_empty() {
            self.sync_lines_from_lrc();
        }
        self.set_toast("Sync Offset: 0.00s");
    }
}

#[inline]
fn lerp_color(a: Color, b: Color, t: f32) -> Color {
    let u = t.clamp(0.0, 1.0);
    // Smoothstep easing so word glow feels organic like Apple Music
    let s = u * u * (3.0 - 2.0 * u);
    Color {
        r: a.r + (b.r - a.r) * s,
        g: a.g + (b.g - a.g) * s,
        b: a.b + (b.b - a.b) * s,
        a: a.a + (b.a - a.a) * s,
    }
}

/// Builds paint-only `Span`s that smoothly brighten whole words from `unsung_fg` to `sung_fg`
/// without splitting the paragraph or shifting layout/kerning.
pub fn apple_word_spans(line: &str, ratio: f32, unsung_fg: Color, sung_fg: Color) -> Vec<Span> {
    let r = ratio.clamp(0.0, 1.0);
    if line.is_empty() || r <= 0.001 {
        return Vec::new();
    }
    if r >= 0.999 {
        return vec![Span::new(0, line.len()).color(sung_fg)];
    }

    let mut words: Vec<(usize, usize, usize)> = Vec::new();
    let mut word_start: Option<usize> = None;
    let mut word_chars = 0usize;

    for (idx, ch) in line.char_indices() {
        if ch.is_whitespace() {
            if let Some(st) = word_start.take() {
                words.push((st, idx, word_chars.max(1)));
                word_chars = 0;
            }
        } else {
            if word_start.is_none() {
                word_start = Some(idx);
            }
            word_chars += 1;
        }
    }
    if let Some(st) = word_start {
        words.push((st, line.len(), word_chars.max(1)));
    }

    if words.is_empty() {
        return Vec::new();
    }

    let total_weight: f32 = words.iter().map(|w| (w.2 as f32).max(1.5)).sum::<f32>().max(1.0);
    let target = r * total_weight;

    let mut acc = 0.0f32;
    let mut fully_sung_end = 0usize;
    let mut active_word_span: Option<Span> = None;

    for &(start_b, end_b, ch_count) in &words {
        let w = (ch_count as f32).max(1.5);
        if target >= acc + w {
            fully_sung_end = end_b;
        } else if target > acc {
            let local_frac = ((target - acc) / w).clamp(0.0, 1.0);
            let c = lerp_color(unsung_fg, sung_fg, local_frac);
            active_word_span = Some(Span::new(start_b, end_b).color(c));
            break;
        } else {
            break;
        }
        acc += w;
    }

    let mut spans = Vec::with_capacity(2);
    if fully_sung_end > 0 {
        spans.push(Span::new(0, fully_sung_end).color(sung_fg));
    }
    if let Some(active) = active_word_span {
        spans.push(active);
    }
    spans
}

fn control_pill_tx(
    key_id: &'static str,
    label_str: String,
    fg: Color,
    pill_bg: Color,
    border_c: Color,
    action: fn(&mut LyricsState, &mut Tx),
) -> El {
    row()
        .key(key_id)
        .role("button")
        .label(label_str.clone())
        .focusable(true)
        .hit()
        .no_window_drag()
        .h(24.0)
        .px(9.5)
        .center()
        .radius(12.0)
        .fill(pill_bg)
        .border(1.0, border_c)
        .motion(motion::SNAPPY)
        .on_press_tx(action)
        .child(text(label_str).font(TextStyle::new(11.0, 600.0)).color(fg))
}

const PULSE_STOPS: &[(f32, f32)] = &[(0.0, 0.32), (0.5, 0.96), (1.0, 0.32)];

pub fn view(s: &LyricsState, _cx: &mut Cx<LyricsState>) -> El {
    let is_idle = s.playback_state != 1
        || (s.artist.is_empty() && s.title.is_empty())
        || s.status == "stopped"
        || s.status == "unavailable"
        || s.current_line.is_empty()
        || s.current_line == NO_LYRICS;

    if is_idle && s.toast.is_none() {
        return el().key("root").w_full().h_full();
    }

    let dark_text = s.dark_ink;
    // Apple-Music-grade ink palette: sung words are crisp 98% brightness, unsung words on the
    // active line are soft 44% translucent ink, and prev/next context lines are 34% muted ink.
    let primary_fg = if dark_text {
        Color { r: 0.07, g: 0.08, b: 0.11, a: 0.96 }
    } else {
        Color { r: 0.99, g: 0.99, b: 1.0, a: 0.98 }
    };
    let active_unsung_fg = if dark_text {
        Color { r: 0.10, g: 0.12, b: 0.16, a: 0.44 }
    } else {
        Color { r: 0.94, g: 0.95, b: 0.98, a: 0.44 }
    };
    let dim_fg = if dark_text {
        Color { r: 0.10, g: 0.12, b: 0.16, a: 0.34 }
    } else {
        Color { r: 0.92, g: 0.93, b: 0.97, a: 0.34 }
    };
    let accent_fg = if dark_text {
        Color { r: 0.78, g: 0.16, b: 0.30, a: 0.95 }
    } else {
        oklch(0.74, 0.16, 15.0)
    };
    let pill_bg = if dark_text {
        Color { r: 0.08, g: 0.09, b: 0.12, a: 0.08 }
    } else {
        Color { r: 1.0, g: 1.0, b: 1.0, a: 0.11 }
    };
    let border_c = if dark_text {
        Color { r: 0.08, g: 0.09, b: 0.12, a: 0.14 }
    } else {
        Color { r: 1.0, g: 1.0, b: 1.0, a: 0.16 }
    };

    let clean_artist_badge = s.artist.split(" \u{2014} ").next().unwrap_or(&s.artist);
    let track_badge = format!(
        "\u{266a} {} \u{2014} {}",
        if clean_artist_badge.is_empty() { "MinimalLyrics" } else { clean_artist_badge },
        if s.title.is_empty() { "Waiting for track..." } else { &s.title }
    );

    let hover_fade_in: Anim = Curve::tween(0.16, Easing::EASE_OUT).into();
    let hover_fade_out: Anim = Curve::tween(0.24, Easing::EASE_IN_OUT).into();
    let rest_opacity = if s.pin_controls { 1.0 } else { 0.0 };

    let controls_row = row()
        .key("controls-bar")
        .w_full()
        .center_y()
        .gap(5.0)
        .group_opacity(rest_opacity, 1.0)
        .group_motion(hover_fade_in, hover_fade_out)
        .child(
            text(track_badge)
                .key("track-meta")
                .grow(1.0)
                .truncate()
                .font(TextStyle::new(11.0, 600.0))
                .color(dim_fg),
        )
        .child(control_pill_tx(
            "btn-offset-down",
            "-0.25s".to_string(),
            primary_fg,
            pill_bg,
            border_c,
            |st, _| st.nudge_offset(-0.25),
        ))
        .child(control_pill_tx(
            "btn-offset-reset",
            format!("{:+.2}s", s.offset_sec),
            accent_fg,
            pill_bg,
            border_c,
            |st, _| st.reset_offset(),
        ))
        .child(control_pill_tx(
            "btn-offset-up",
            "+0.25s".to_string(),
            primary_fg,
            pill_bg,
            border_c,
            |st, _| st.nudge_offset(0.25),
        ))
        .child(control_pill_tx(
            "btn-expand",
            if s.expanded { "3L".to_string() } else { "7L".to_string() },
            primary_fg,
            pill_bg,
            border_c,
            |st, tx| st.toggle_expand(tx),
        ))
        .child(control_pill_tx(
            "btn-theme",
            if s.dark_ink { "Dark".to_string() } else { "Light".to_string() },
            primary_fg,
            pill_bg,
            border_c,
            |st, _| {
                st.dark_ink = !st.dark_ink;
                st.persist_settings();
                st.set_toast(if st.dark_ink {
                    "Theme: Dark Ink (Light Wallpaper)"
                } else {
                    "Theme: Light Ink (Dark Wallpaper)"
                });
            },
        ))
        .child(control_pill_tx(
            "btn-look",
            s.look.label().to_string(),
            primary_fg,
            pill_bg,
            border_c,
            |st, _| {
                st.look = st.look.next();
                if st.look == LookMode::Minimal {
                    st.dark_ink = true;
                }
                st.persist_settings();
                let label = st.look.label();
                st.set_toast(format!("Mode: {label}"));
            },
        ))
        .child(control_pill_tx(
            "btn-lock",
            "Lock".to_string(),
            accent_fg,
            pill_bg,
            border_c,
            |st, _| st.toggle_click_through(),
        ));

    // Critically-damped zero-bounce Apple Music spring + vertical slide & opacity presence transition
    let apple_spring = Spring::new(0.42, 0.0);
    let line_enter_exit = Transition::offset(0.0, 14.0).combined(Transition::opacity());

    // Main lyrics display: either 7-line scrollable drawer or 3-line Apple-Music gliding HUD
    let lyrics_section = if s.expanded && !s.loaded_lrc.is_empty() {
        let total = s.loaded_lrc.len();
        let active = s.active_line_idx.min(total.saturating_sub(1));
        let start = active.saturating_sub(2);
        let end = (start + 7).min(total);
        let start = if end - start < 7 { end.saturating_sub(7) } else { start };

        let rows = (start..end).map(|i| {
            let entry = &s.loaded_lrc[i];
            let is_active = i == active;
            let t_target = entry.time;
            let line_text = entry.text.clone();

            if is_active {
                let spans = apple_word_spans(&line_text, s.karaoke_ratio, active_unsung_fg, primary_fg);
                row()
                    .key(format!("drawer-row-{i}"))
                    .w_full()
                    .py(4.0)
                    .px(8.0)
                    .radius(10.0)
                    .fill(pill_bg)
                    .motion(apple_spring)
                    .transition(line_enter_exit.clone())
                    .no_window_drag()
                    .on_press(move |st: &mut LyricsState| st.seek_to(t_target))
                    .child(
                        text(line_text)
                            .key("line-text")
                            .w_full()
                            .max_lines(2)
                            .font(TextStyle::new(18.0, 740.0).lh(23.5))
                            .color(active_unsung_fg)
                            .spans(spans),
                    )
            } else {
                row()
                    .key(format!("drawer-row-{i}"))
                    .w_full()
                    .py(2.5)
                    .px(8.0)
                    .motion(apple_spring)
                    .transition(line_enter_exit.clone())
                    .no_window_drag()
                    .on_press(move |st: &mut LyricsState| st.seek_to(t_target))
                    .child(
                        text(line_text)
                            .key("line-text")
                            .w_full()
                            .max_lines(2)
                            .font(TextStyle::new(14.0, 500.0).lh(18.5))
                            .color(dim_fg),
                    )
            }
        });

        col()
            .key("drawer-scroll")
            .w_full()
            .grow(1.0)
            .min_h(0.0)
            .gap(4.0)
            .scroll(ScrollSpec { stick_bottom: false })
            .children(rows)
    } else {
        let top_text = s.toast.as_deref().unwrap_or(&s.prev_line).to_string();
        let seq = s.line_transition_seq;
        let is_break = s.current_line == BREAK_MARKER;
        let is_placeholder =
            s.current_line == NO_LYRICS || s.current_line == NO_INSTRUMENTAL || s.current_line == "...";

        let prev_el = row()
            .key(format!("slot-line-{seq}"))
            .w_full()
            .center_y()
            .motion(apple_spring)
            .transition(line_enter_exit.clone())
            .child(
                text(top_text)
                    .key("line-text")
                    .w_full()
                    .max_lines(1)
                    .truncate()
                    .font(TextStyle::new(14.5, 520.0).lh(19.0))
                    .color(if s.toast.is_some() { accent_fg } else { dim_fg }),
            );

        let mut current_row = if is_break {
            row()
                .key(format!("slot-line-{}", seq + 1))
                .w_full()
                .center_y()
                .motion(apple_spring)
                .transition(line_enter_exit.clone())
                .cycle(Cycle {
                    period: 1.4,
                    phase: 0.0,
                    stops: PULSE_STOPS,
                    still: 0.85,
                    fps: Cycle::DISPLAY_RATE,
                })
                .child(
                    text(s.current_line.clone())
                        .key("line-text")
                        .w_full()
                        .max_lines(2)
                        .font(TextStyle::new(22.0, 760.0).lh(28.0))
                        .color(primary_fg),
                )
        } else if is_placeholder {
            row()
                .key(format!("slot-line-{}", seq + 1))
                .w_full()
                .center_y()
                .motion(apple_spring)
                .transition(line_enter_exit.clone())
                .child(
                    text(s.current_line.clone())
                        .key("line-text")
                        .w_full()
                        .max_lines(2)
                        .font(TextStyle::new(21.0, 720.0).lh(27.0))
                        .color(primary_fg),
                )
        } else {
            let spans = apple_word_spans(&s.current_line, s.karaoke_ratio, active_unsung_fg, primary_fg);
            row()
                .key(format!("slot-line-{}", seq + 1))
                .w_full()
                .center_y()
                .motion(apple_spring)
                .transition(line_enter_exit.clone())
                .child(
                    text(s.current_line.clone())
                        .key("line-text")
                        .w_full()
                        .max_lines(2)
                        .font(TextStyle::new(21.5, 760.0).lh(27.5))
                        .color(active_unsung_fg)
                        .spans(spans),
                )
        };

        if !s.loaded_lrc.is_empty() {
            let next_idx = (s.active_line_idx + 1).min(s.loaded_lrc.len().saturating_sub(1));
            let next_t = s.loaded_lrc[next_idx].time;
            current_row = current_row.on_double_press_tx(|st: &mut LyricsState, tx| st.toggle_expand(tx));
            let next_el = row()
                .key(format!("slot-line-{}", seq + 2))
                .w_full()
                .center_y()
                .motion(apple_spring)
                .transition(line_enter_exit)
                .no_window_drag()
                .on_press(move |st: &mut LyricsState| st.seek_to(next_t))
                .child(
                    text(s.next_line.clone())
                        .key("line-text")
                        .w_full()
                        .max_lines(2)
                        .font(TextStyle::new(15.0, 520.0).lh(20.0))
                        .color(dim_fg),
                );
            col()
                .key("lyrics-stack")
                .w_full()
                .gap(8.0)
                .child(prev_el)
                .child(current_row)
                .child(next_el)
        } else {
            let next_el = row()
                .key(format!("slot-line-{}", seq + 2))
                .w_full()
                .center_y()
                .motion(apple_spring)
                .transition(line_enter_exit)
                .child(
                    text(s.next_line.clone())
                        .key("line-text")
                        .w_full()
                        .max_lines(2)
                        .font(TextStyle::new(15.0, 520.0).lh(20.0))
                        .color(dim_fg),
                );
            col()
                .key("lyrics-stack")
                .w_full()
                .gap(8.0)
                .child(prev_el)
                .child(current_row)
                .child(next_el)
        }
    };

    let progress_ratio = if s.duration > 0.0 {
        (s.live_position() / s.duration).clamp(0.0, 1.0) as f32
    } else {
        0.35
    };
    let progress_bar = el()
        .key("progress-track")
        .w_full()
        .h(3.0)
        .radius(1.5)
        .fill(pill_bg)
        .child(
            el()
                .key("progress-fill")
                .w(568.0 * progress_ratio)
                .h(3.0)
                .radius(1.5)
                .fill(primary_fg)
                .motion(motion::SNAPPY),
        );

    let card_tint = match s.look {
        LookMode::Minimal => Color { r: 0.0, g: 0.0, b: 0.0, a: 0.0 },
        LookMode::Frosted => {
            if dark_text {
                oklcha(0.97, 0.004, 260.0, if s.gpu_blur { 0.68 } else { 0.84 })
            } else {
                oklcha(0.16, 0.008, 265.0, if s.gpu_blur { 0.66 } else { 0.82 })
            }
        }
        LookMode::Studio => {
            if dark_text {
                oklcha(0.95, 0.005, 260.0, 0.94)
            } else {
                oklcha(0.14, 0.010, 265.0, 0.92)
            }
        }
    };

    let blur_sigma = if !s.gpu_blur {
        0.0
    } else {
        match s.look {
            LookMode::Minimal => 0.0,
            LookMode::Frosted => 14.0,
            LookMode::Studio => 22.0,
        }
    };

    let mut card = col()
        .key("lyrics-card")
        .w_full()
        .h_full()
        .radius(20.0)
        .px(22.0)
        .py(14.0)
        .gap(8.0)
        .hover_group()
        .window_drag()
        .fill(card_tint)
        .motion(Spring::new(0.36, 0.0));

    if blur_sigma > 0.0 {
        card = card.backdrop_blur(blur_sigma);
    }
    if s.look != LookMode::Minimal {
        card = card
            .border(1.0, border_c)
            .shadow(14.0, 34.0, Color { r: 0.0, g: 0.0, b: 0.0, a: 0.28 });
    }

    card = card.child(controls_row).child(lyrics_section);
    if s.look == LookMode::Studio {
        card = card.child(progress_bar);
    }

    el().key("root").w_full().h_full().padding(10.0).child(card)
}

fn poll(s: &mut LyricsState, t: f64, tx: &mut Tx) -> bool {
    let mut changed = s.expire_toast_if_needed();
    let prev_seq = s.line_transition_seq;
    let prev_curr = s.current_line.clone();
    let prev_ratio = s.karaoke_ratio;

    if rune::is_headless() && t - s.last_poll_at >= 0.20 {
        s.last_poll_at = t;
        if s.refresh_from_disk() {
            changed = true;
        }
    }

    // Display-rate (60–120fps DWM vblank-paced) smooth word glow & line transitions while playing
    if s.playback_state == 1 && !s.loaded_lrc.is_empty() {
        s.sync_lines_from_lrc();
        if (s.karaoke_ratio - prev_ratio).abs() > 0.001 || s.current_line != prev_curr {
            changed = true;
        }
        tx.wake_after(Duration::ZERO);
    }

    if s.line_transition_seq != prev_seq || s.current_line != prev_curr {
        if s.line_transition_seq == prev_seq {
            s.line_transition_seq = s.line_transition_seq.wrapping_add(1);
        }
        tx.motion(Spring::new(0.42, 0.0));
        tx.animated();
        changed = true;
    }

    changed
}

fn on_key(s: &mut LyricsState, ev: &KeyEvent, tx: &mut Tx) -> bool {
    match &ev.key {
        Key::Text(k) if k.eq_ignore_ascii_case("m") => {
            s.look = s.look.next();
            s.persist_settings();
            s.set_toast(format!("Mode: {}", s.look.label()));
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("t") => {
            s.dark_ink = !s.dark_ink;
            s.persist_settings();
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("h") => {
            s.pin_controls = !s.pin_controls;
            s.set_toast(if s.pin_controls { "Toolbar Pinned" } else { "Toolbar Auto-Hide on Leave" });
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("a") => {
            s.toggle_always_on_top();
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("e") => {
            s.toggle_expand(tx);
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("g") => {
            s.gpu_blur = !s.gpu_blur;
            s.persist_settings();
            s.set_toast(if s.gpu_blur { "GPU Backdrop Blur: ON" } else { "Low-RAM Glass: ON" });
            true
        }
        Key::Text(k) if k.eq_ignore_ascii_case("r") => {
            s.trigger_refetch();
            true
        }
        Key::Text(k) if k == "[" => {
            s.nudge_offset(-0.25);
            true
        }
        Key::Text(k) if k == "]" => {
            s.nudge_offset(0.25);
            true
        }
        Key::Text(k) if k == "0" => {
            s.reset_offset();
            true
        }
        _ => false,
    }
}

fn scene_minimal(s: &mut LyricsState) {
    s.look = LookMode::Minimal;
    s.dark_ink = true;
    s.pin_controls = false;
    s.playback_state = 1;
    s.status = "ok".to_string();
    s.artist = "Lord Huron".to_string();
    s.title = "The Night We Met".to_string();
    s.prev_line = "I had all and then most of you".to_string();
    s.current_line = "Take me back to the night we met".to_string();
    s.next_line = "I don't know what I'm supposed to do, haunted by the ghost of you".to_string();
    s.karaoke_ratio = 0.52;
}

fn scene_frosted(s: &mut LyricsState) {
    s.look = LookMode::Frosted;
    s.dark_ink = false;
    s.gpu_blur = true;
    s.pin_controls = true;
    s.playback_state = 1;
    s.status = "ok".to_string();
    s.artist = "Seedhe Maut & KR$NA".to_string();
    s.title = "Khatta Flow".to_string();
    s.prev_line = "Ghiste rOz".to_string();
    s.current_line = "Lekin akal hai kum Pengame marham hai".to_string();
    s.next_line = "Ek haath mic aur".to_string();
    s.karaoke_ratio = 0.45;
}

fn scene_studio_ghazal(s: &mut LyricsState) {
    s.look = LookMode::Studio;
    s.dark_ink = false;
    s.gpu_blur = true;
    s.pin_controls = true;
    s.playback_state = 1;
    s.status = "ok".to_string();
    s.artist = "Jagjit Singh".to_string();
    s.title = "Hoshwalon Ko Khabar Kya".to_string();
    s.prev_line = "Ishq ki jiye phir samajhiye".to_string();
    s.current_line = "Hoshwalon ko khabar kya bekhudi kya cheez hai".to_string();
    s.next_line = "Zindagi kya cheez hai".to_string();
    s.karaoke_ratio = 0.55;
}

fn scene_light(s: &mut LyricsState) {
    s.look = LookMode::Frosted;
    s.dark_ink = true;
    s.gpu_blur = true;
    s.pin_controls = true;
    s.playback_state = 1;
    s.status = "ok".to_string();
    s.artist = "Diljit Dosanjh".to_string();
    s.title = "Lover".to_string();
    s.prev_line = "Teri akhiyan da jaadu".to_string();
    s.current_line = "Do you know main tenu kinna pyar karda".to_string();
    s.next_line = "Do you know main tere utte kinna marda".to_string();
    s.karaoke_ratio = 0.48;
}

pub fn app_spec_with_init(init_fn: fn() -> LyricsState, initial_size: (f32, f32)) -> AppSpec<LyricsState> {
    AppSpec {
        poll: Some(poll),
        on_key: Some(on_key),
        scenes: &[
            ("minimal", scene_minimal),
            ("frosted", scene_frosted),
            ("ghazal", scene_studio_ghazal),
            ("light", scene_light),
        ],
        ..AppSpec::new("MinimalLyrics", initial_size, init_fn, view)
    }
}

fn is_broadcast_fresh(path: &Path) -> bool {
    let Ok(meta) = fs::metadata(path) else {
        return false;
    };
    let Ok(mtime) = meta.modified() else {
        return false;
    };
    let Ok(age) = SystemTime::now().duration_since(mtime) else {
        return true;
    };
    age <= Duration::from_secs(3)
}

fn make_tray_icon() -> TrayIcon {
    // 16x16 crimson rounded square with white music note pixel badge
    let mut rgba = vec![0u8; 16 * 16 * 4];
    for y in 0..16u32 {
        for x in 0..16u32 {
            let idx = ((y * 16 + x) * 4) as usize;
            let in_box = (2..=13).contains(&x) && (2..=13).contains(&y);
            let is_note = (x == 9 && (4..=10).contains(&y))
                || (y == 4 && (9..=12).contains(&x))
                || ((6..=9).contains(&x) && (9..=11).contains(&y));
            if is_note {
                rgba[idx..idx + 4].copy_from_slice(&[255, 255, 255, 255]);
            } else if in_box {
                rgba[idx..idx + 4].copy_from_slice(&[215, 45, 85, 255]);
            }
        }
    }
    TrayIcon::rgba(16, 16, rgba)
}

fn spawn_live_media_threads(handle: rune::AppHandle<LyricsState>) {
    let latest_gsmtc: Arc<Mutex<Option<GsmtcSnapshot>>> = Arc::new(Mutex::new(None));
    let gsmtc_writer = latest_gsmtc.clone();
    let (seek_tx, seek_rx) = mpsc::channel::<f64>();
    *seek_sender_slot().lock().unwrap() = Some(seek_tx);

    // Thread 1: Native Rust WinRT GSMTC stream (zero powershell.exe overhead)
    std::thread::spawn(move || {
        let mut reader = NativeReader::new();
        loop {
            while let Ok(target_sec) = seek_rx.try_recv() {
                reader.seek_seconds(target_sec);
            }
            let snap = reader.poll();
            *gsmtc_writer.lock().unwrap() = Some(snap);
            std::thread::sleep(Duration::from_millis(180));
        }
    });

    // Thread 2: Media session & line transition driver (pairs with display-rate vblank `poll`)
    std::thread::spawn(move || {
        let bpath = default_broadcast_path();
        loop {
            std::thread::sleep(Duration::from_millis(33));
            let snap_opt = latest_gsmtc.lock().unwrap().clone();
            let use_broadcast = is_broadcast_fresh(&bpath);
            handle.update(move |s, tx| {
                let prev_seq = s.line_transition_seq;
                let prev_curr = s.current_line.clone();
                if let Some(ref snap) = snap_opt {
                    if snap.state == 1 {
                        s.apply_gsmtc_snapshot(snap);
                    } else if use_broadcast {
                        s.refresh_from_disk();
                    } else {
                        s.apply_gsmtc_snapshot(snap);
                    }
                } else if use_broadcast {
                    s.refresh_from_disk();
                } else {
                    s.expire_toast_if_needed();
                }
                if s.line_transition_seq != prev_seq || s.current_line != prev_curr {
                    if s.line_transition_seq == prev_seq {
                        s.line_transition_seq = s.line_transition_seq.wrapping_add(1);
                    }
                    tx.motion(Spring::new(0.42, 0.0));
                    tx.animated();
                }
            });
        }
    });
}

fn main() {
    if rune::is_headless() {
        App::new(app_spec_with_init(LyricsState::default, COMPACT_SIZE)).run();
        return;
    }

    // Ensure only a single instance of minimal-lyrics-rune ever runs on the desktop
    if !rune::single_instance("com.lyricsh.minimal-lyrics") {
        return;
    }

    let gpu_blur_flag = std::env::args().any(|a| a == "--gpu-blur");
    let saved = load_settings();
    let initial_size = if saved.expanded { EXPANDED_SIZE } else { COMPACT_SIZE };
    let saved_pos = saved.window_pos;
    let initial_topmost = saved.always_on_top;

    let init_desktop: fn() -> LyricsState = if gpu_blur_flag {
        || LyricsState::from_saved_settings(true)
    } else {
        || LyricsState::from_saved_settings(false)
    };

    let (tray_tx, tray_rx) = mpsc::channel::<TrayCmd>();
    let _tray = Tray::new(
        TraySpec::new("com.lyricsh.minimal", "MinimalLyrics", make_tray_icon())
            .tooltip("MinimalLyrics — Desktop Wallpaper Lyrics (Ctrl+Shift+L Lock)")
            .menu(vec![
                TrayItem::action("lock", "Toggle Click-Through Lock (Ctrl+Shift+L)"),
                TrayItem::action("topmost", "Toggle Always on Top / Desktop Wallpaper Mode (A)"),
                TrayItem::action("look", "Cycle Look Mode (Minimal / Frosted / Studio)"),
                TrayItem::action("theme", "Toggle Light / Dark Ink (T)"),
                TrayItem::action("expand", "Toggle 7-Line Expanded Drawer (E)"),
                TrayItem::action("refetch", "Re-fetch Lyrics (LRCLIB + Musixmatch + NetEase)"),
                TrayItem::action("reset_offset", "Reset Sync Offset (0.00s)"),
                TrayItem::Separator,
                TrayItem::action("quit", "Quit MinimalLyrics"),
            ]),
        move |ev| {
            let cmd = match ev {
                TrayEvent::Activate { .. } => Some(TrayCmd::ToggleLock),
                TrayEvent::Menu(id) => match id.as_str() {
                    "lock" => Some(TrayCmd::ToggleLock),
                    "topmost" => Some(TrayCmd::ToggleTopmost),
                    "look" => Some(TrayCmd::CycleLook),
                    "theme" => Some(TrayCmd::ToggleTheme),
                    "expand" => Some(TrayCmd::ToggleExpand),
                    "refetch" => Some(TrayCmd::Refetch),
                    "reset_offset" => Some(TrayCmd::ResetOffset),
                    "quit" => Some(TrayCmd::Quit),
                    _ => None,
                },
                _ => None,
            };
            if let Some(c) = cmd {
                let _ = tray_tx.send(c);
            }
        },
    )
    .ok();

    rune::run_windows(move |displays| {
        let display = displays.iter().find(|d| d.primary).or_else(|| displays.first());
        let default_pos = display.map_or((80, 80), |d| {
            (
                d.position.0 + (60.0 * d.scale) as i32,
                d.position.1 + (60.0 * d.scale) as i32,
            )
        });
        let origin = saved_pos.unwrap_or(default_pos);

        let app = App::new(app_spec_with_init(init_desktop, initial_size))
            .prewarm_effects(PrewarmEffects::NONE)
            .gpu_memory_policy(GpuMemoryPolicy::Manual {
                block_size: (2 * 1024 * 1024)..(8 * 1024 * 1024),
            })
            .on_window(move |wh| {
                apply_window_z_order(wh, initial_topmost);
                *window_slot().lock().unwrap() = Some(wh.clone());
            })
            .on_ready(move |wh| {
                apply_window_z_order(wh, initial_topmost);
            })
            .on_placement(|s, placement, _| {
                if !s.always_on_top
                    && let Some(ref wh) = *window_slot().lock().unwrap()
                {
                    let _ = wh.set_always_on_bottom(true);
                }
                if s.window_pos != Some(placement.position) {
                    s.window_pos = Some(placement.position);
                    s.persist_settings();
                }
                false
            })
            .global_shortcut("Ctrl+Shift+L", |s, _tx| {
                s.toggle_click_through();
            });

        let handle = app.handle();
        spawn_live_media_threads(handle.clone());

        std::thread::spawn(move || {
            while let Ok(cmd) = tray_rx.recv() {
                handle.update(move |s, tx| match cmd {
                    TrayCmd::ToggleLock => s.toggle_click_through(),
                    TrayCmd::ToggleTopmost => s.toggle_always_on_top(),
                    TrayCmd::CycleLook => {
                        s.look = s.look.next();
                        s.persist_settings();
                        s.set_toast(format!("Mode: {}", s.look.label()));
                    }
                    TrayCmd::ToggleTheme => {
                        s.dark_ink = !s.dark_ink;
                        s.persist_settings();
                    }
                    TrayCmd::ToggleExpand => s.toggle_expand(tx),
                    TrayCmd::Refetch => s.trigger_refetch(),
                    TrayCmd::ResetOffset => s.reset_offset(),
                    TrayCmd::Quit => tx.quit(),
                });
            }
        });

        let opts = WindowOptions {
            borderless: true,
            transparent: true,
            always_on_top: initial_topmost,
            resizable: false,
            position: Some(origin),
            ..Default::default()
        }
        .macos(MacWindowOptions::default().shadow(false))
        .windows(|w| w.no_activate(true).tool_window(true));

        vec![WindowSpec::from_app("minimal-lyrics", app).configured_options(opts)]
    });
}

#[cfg(test)]
mod tests {
    use super::*;
    use resolver::normalize_metadata;
    use rune::render::KIND_BACKDROP_BLUR;
    use rune::{Env, Runtime};

    #[test]
    fn frosted_mode_renders_backdrop_blur_and_interactive_controls() {
        let mut init = LyricsState::default();
        scene_frosted(&mut init);
        let mut rt = Runtime::new(init, view, COMPACT_SIZE, Env::new(true, 2.0));
        rt.frame(0.0);

        let blur_count = rt
            .instances
            .iter()
            .filter(|i| i.params[1] == KIND_BACKDROP_BLUR)
            .count();
        assert_eq!(blur_count, 1, "Frosted mode with gpu_blur=true must draw 1 backdrop_blur card");

        let (x, y) = rt.find("btn-offset-up").expect("btn-offset-up present");
        rt.pointer_down(x, y);
        rt.pointer_up(x, y);
        rt.frame(1.0 / 60.0);
        assert!((rt.state.offset_sec - 0.25).abs() < 1e-6);
        assert_eq!(rt.state.toast.as_deref(), Some("Sync Offset: +0.25s"));

        // Expand 3-line -> 7-line drawer via btn-expand
        let (ex, ey) = rt.find("btn-expand").expect("btn-expand present");
        rt.pointer_down(ex, ey);
        rt.pointer_up(ex, ey);
        rt.frame(1.0 / 60.0);
        assert!(rt.state.expanded);

        // Cycle Look Mode: Frosted -> Studio -> Minimal
        let (lx, ly) = rt.find("btn-look").expect("btn-look present");
        rt.pointer_down(lx, ly);
        rt.pointer_up(lx, ly);
        rt.frame(1.0 / 60.0);
        assert_eq!(rt.state.look, LookMode::Studio);

        rt.pointer_down(lx, ly);
        rt.pointer_up(lx, ly);
        rt.frame(1.0 / 60.0);
        assert_eq!(rt.state.look, LookMode::Minimal);
    }

    #[test]
    fn apple_word_spans_highlights_whole_words_without_mid_word_cuts() {
        let unsung = Color { r: 1.0, g: 1.0, b: 1.0, a: 0.44 };
        let sung = Color { r: 1.0, g: 1.0, b: 1.0, a: 0.98 };
        let line = "Take me back to the night we met";

        assert!(apple_word_spans(line, 0.0, unsung, sung).is_empty());

        let mid = apple_word_spans(line, 0.5, unsung, sung);
        assert!(!mid.is_empty());
        for sp in &mid {
            let s = sp.start as usize;
            let e = sp.end as usize;
            assert!(line.is_char_boundary(s) && line.is_char_boundary(e));
            // Must land on whole-word boundaries (start of string or preceded/followed by space)
            if s > 0 {
                assert!(
                    line[..s].ends_with(' '),
                    "Span start {s} must not cut mid-word in '{line}'"
                );
            }
            if e < line.len() {
                assert!(
                    line[e..].starts_with(' '),
                    "Span end {e} must not cut mid-word in '{line}'"
                );
            }
        }

        let full = apple_word_spans(line, 1.0, unsung, sung);
        assert_eq!(full.len(), 1);
        assert_eq!(full[0].start, 0);
        assert_eq!(full[0].end as usize, line.len());
    }

    #[test]
    fn rust_normalizer_handles_apple_music_indian_and_leading_parens() {
        let m1 = normalize_metadata(
            "Seedhe Maut & KR$NA \u{2014} Lunch Break",
            "Khatta Flow (Official Audio)",
        );
        assert_eq!(m1.core_artist, "Seedhe Maut & KR$NA");
        assert_eq!(m1.core_title, "Khatta Flow");
        assert_eq!(m1.primary_artist.as_deref(), Some("Seedhe Maut"));

        let m2 = normalize_metadata(
            "Arijit Singh, Pritam",
            "Kesariya (From Brahmastra) [Full Song]",
        );
        assert_eq!(m2.core_title, "Kesariya");
        assert_eq!(m2.primary_artist.as_deref(), Some("Arijit Singh"));

        let m3 = normalize_metadata("Blue Oyster Cult", "(Don't Fear) The Reaper (Remastered)");
        assert_eq!(m3.core_title, "(Don't Fear) The Reaper");
    }

    #[test]
    fn broadcast_json_sync_and_faster_lead_update_lyrics_state() {
        let dir = std::env::temp_dir();
        let path = dir.join("test_rune_lyricsh_broadcast_v2.json");
        fs::write(
            &path,
            r#"{
                "schema_version": 1,
                "sequence": 4,
                "artist": "Arijit Singh",
                "title": "Kesariya",
                "prev": "Mujhko itna bataaye koi",
                "current": "Kaise tujhse dil na lagaaye koi",
                "next": "Rabba ne tujhko banaane mein",
                "state": 1,
                "position": 55.0,
                "duration": 268.0,
                "status": "ok"
            }"#,
        )
        .unwrap();

        let mut st = LyricsState {
            broadcast_path: path.clone(),
            ..LyricsState::default()
        };
        assert!(st.refresh_from_disk());
        assert_eq!(st.artist, "Arijit Singh");
        assert_eq!(st.current_line, "Kaise tujhse dil na lagaaye koi");
        assert!((LINE_LEAD_SEC - 1.35).abs() < 1e-6);
        let _ = fs::remove_file(&path);
    }

    #[test]
    fn idle_or_paused_state_renders_nothing_and_sanitizes_zero_metadata() {
        assert_eq!(sanitize_meta("0"), "");
        assert_eq!(sanitize_meta("Not Playing"), "");
        assert_eq!(sanitize_meta("Connecting\u{2026}"), "");

        let mut init = LyricsState::default();
        init.playback_state = 0;
        init.artist = "0".to_string();
        init.title = "0".to_string();
        let mut rt = Runtime::new(init, view, COMPACT_SIZE, Env::new(true, 2.0));
        rt.frame(0.0);
        assert!(
            rt.find("lyrics-card").is_none(),
            "When nothing is playing, no lyrics card or text should be drawn"
        );
    }
}

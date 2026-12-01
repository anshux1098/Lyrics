//! Native Rust Windows WinRT Media Session (GSMTC) reader.
//!
//! Replaces the ~65 MB PowerShell/.NET child process with direct safe Rust
//! calls into `Windows.Media.Control.GlobalSystemMediaTransportControlsSessionManager`.

use serde::Deserialize;

#[derive(Clone, Debug, Deserialize, Default)]
pub struct GsmtcSnapshot {
    #[serde(default)]
    pub artist: String,
    #[serde(default)]
    pub title: String,
    #[serde(default)]
    pub state: i32, // 0=stopped, 1=playing, 2=paused
    #[serde(default)]
    pub position: f64,
    #[serde(default)]
    pub duration: f64,
}

#[cfg(target_os = "windows")]
mod imp {
    use super::GsmtcSnapshot;
    use std::time::{SystemTime, UNIX_EPOCH};
    use windows::Media::Control::{
        GlobalSystemMediaTransportControlsSessionManager,
        GlobalSystemMediaTransportControlsSessionPlaybackStatus,
    };

    /// Windows FILETIME epoch offset (1601-01-01 to 1970-01-01) in 100-ns ticks.
    const FILETIME_UNIX_DIFF_TICKS: i64 = 116_444_736_000_000_000;

    fn now_filetime_ticks() -> Option<i64> {
        let dur = SystemTime::now().duration_since(UNIX_EPOCH).ok()?;
        let unix_ticks = (dur.as_secs() as i64)
            .checked_mul(10_000_000)?
            .checked_add((dur.subsec_nanos() / 100) as i64)?;
        unix_ticks.checked_add(FILETIME_UNIX_DIFF_TICKS)
    }

    pub struct NativeReader {
        manager: Option<GlobalSystemMediaTransportControlsSessionManager>,
    }

    impl NativeReader {
        pub fn new() -> Self {
            let manager = GlobalSystemMediaTransportControlsSessionManager::RequestAsync()
                .ok()
                .and_then(|op| op.join().ok());
            Self { manager }
        }

        pub fn poll(&mut self) -> GsmtcSnapshot {
            if self.manager.is_none() {
                self.manager = GlobalSystemMediaTransportControlsSessionManager::RequestAsync()
                    .ok()
                    .and_then(|op| op.join().ok());
            }
            let Some(ref mgr) = self.manager else {
                return GsmtcSnapshot::default();
            };
            let Ok(session) = mgr.GetCurrentSession() else {
                return GsmtcSnapshot::default();
            };
            let info = match session.TryGetMediaPropertiesAsync().and_then(|op| op.join()) {
                Ok(i) => i,
                Err(_) => return GsmtcSnapshot::default(),
            };
            let artist = info.Artist().map(|s| s.to_string_lossy()).unwrap_or_default();
            let title = info.Title().map(|s| s.to_string_lossy()).unwrap_or_default();

            let state = match session.GetPlaybackInfo().and_then(|p| p.PlaybackStatus()) {
                Ok(GlobalSystemMediaTransportControlsSessionPlaybackStatus::Playing) => 1,
                Ok(GlobalSystemMediaTransportControlsSessionPlaybackStatus::Paused) => 2,
                _ => 0,
            };

            let mut position = 0.0f64;
            let mut duration = 0.0f64;
            if let Ok(tl) = session.GetTimelineProperties() {
                if let Ok(pos_ts) = tl.Position() {
                    position = (pos_ts.Duration as f64 / 10_000_000.0).max(0.0);
                }
                if let Ok(end_ts) = tl.EndTime() {
                    duration = (end_ts.Duration as f64 / 10_000_000.0).max(0.0);
                }
                if state == 1
                    && let Ok(last_dt) = tl.LastUpdatedTime()
                    && last_dt.UniversalTime > FILETIME_UNIX_DIFF_TICKS
                    && let Some(now_ticks) = now_filetime_ticks()
                {
                    let elapsed = (now_ticks - last_dt.UniversalTime) as f64 / 10_000_000.0;
                    if elapsed > 0.0 && elapsed < 3600.0 {
                        position += elapsed;
                    }
                }
            }

            GsmtcSnapshot {
                artist,
                title,
                state,
                position,
                duration,
            }
        }

        pub fn seek_seconds(&mut self, seconds: f64) {
            let Some(ref mgr) = self.manager else {
                return;
            };
            let Ok(session) = mgr.GetCurrentSession() else {
                return;
            };
            let ticks = (seconds.max(0.0) * 10_000_000.0).round() as i64;
            if let Ok(op) = session.TryChangePlaybackPositionAsync(ticks) {
                let _ = op.join();
            }
        }
    }
}

#[cfg(not(target_os = "windows"))]
mod imp {
    use super::GsmtcSnapshot;

    pub struct NativeReader;

    impl NativeReader {
        pub fn new() -> Self {
            Self
        }

        pub fn poll(&mut self) -> GsmtcSnapshot {
            GsmtcSnapshot::default()
        }

        pub fn seek_seconds(&mut self, _seconds: f64) {}
    }
}

pub use imp::NativeReader;

"""Unit tests for the Rainmeter-free standalone engine, TUI formatter, and EXE builder."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

import build_exe
import lyricsh_standalone as standalone
import lyricsh_state as state_mod


class StandaloneEngineTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.tmp_path = Path(self.tmp.name)
        self.lyrics_dir = self.tmp_path / "Lyrics"
        self.broadcast_path = self.tmp_path / "lyricsh_broadcast.json"

    def tearDown(self):
        self.tmp.cleanup()

    def test_cached_lrc_sync_karaoke_offset_and_broadcast_validation(self):
        self.lyrics_dir.mkdir(parents=True, exist_ok=True)
        lrc_file = self.lyrics_dir / "Jagjit Singh - Hothon Se Chhu Lo Tum.lrc"
        lrc_file.write_text(
            "[00:10.00]<00:10.00>Hothon <00:12.00>se chhu lo tum\n"
            "[00:16.00]\n"
            "[00:25.00]Mera geet amar kar do\n",
            encoding="utf-8",
        )

        engine = standalone.StandaloneLyricsEngine(
            lyrics_dir=self.lyrics_dir,
            broadcast_path=self.broadcast_path,
            async_fetch=False,
        )

        # 1. Pre-intro (< 10.0s) shows break marker
        frame_intro = engine.step(
            standalone.MediaSnapshot(
                artist="Jagjit Singh",
                title="Hothon Se Chhu Lo Tum",
                state=1,
                position=2.0,
                duration=240.0,
            )
        )
        self.assertEqual(frame_intro["ui_current"], standalone.BREAK_MARKER)
        self.assertEqual(frame_intro["ui_next"], "Hothon se chhu lo tum")

        # 2. Active vocal line + Enhanced LRC word karaoke highlight
        frame_vocal = engine.step(
            standalone.MediaSnapshot(
                artist="Jagjit Singh",
                title="Hothon Se Chhu Lo Tum",
                state=1,
                position=11.0,
                duration=240.0,
            )
        )
        self.assertEqual(frame_vocal["ui_current"], "Hothon se chhu lo tum")
        self.assertEqual(frame_vocal["karaoke_chars"], len("Hothon "))

        # Validate broadcast file against shared lyricsh_state contract
        loaded = state_mod.load_broadcast(self.broadcast_path)
        self.assertTrue(loaded.ok)
        self.assertEqual(loaded.payload["status"], "ok")
        self.assertEqual(loaded.payload["current"], "Hothon se chhu lo tum")

        # 3. Nudge offset shows toast without polluting broadcast payload
        engine.nudge_offset(0.25)
        frame_toast = engine.step(
            standalone.MediaSnapshot(
                artist="Jagjit Singh",
                title="Hothon Se Chhu Lo Tum",
                state=1,
                position=11.0,
                duration=240.0,
            )
        )
        self.assertEqual(frame_toast["ui_prev"], "Sync Offset: +0.25s")
        self.assertEqual(frame_toast["payload"]["prev"], "")
        self.assertIn("[offset:250]", lrc_file.read_text(encoding="utf-8"))

    def test_multi_provider_fetcher_cascades_lrclib_to_musixmatch_to_netease(self):
        calls = []

        def fake_http(url: str, headers=None, timeout=5.0):
            calls.append(url)
            if "lrclib.net" in url:
                return []
            if "token.get" in url:
                return {"message": {"body": {"user_token": "tok_abc"}}}
            if "macro.subtitles.get" in url:
                return {"message": {"body": {"macro_calls": {}}}}
            if "music.163.com/api/search" in url:
                return {"result": {"songs": [{"id": 98765}]}}
            if "music.163.com/api/song/lyric" in url:
                return {"lrc": {"lyric": "[00:05.00]NetEase Punjabi line"}}
            return {}

        fetcher = standalone.MultiProviderFetcher(http_getter=fake_http)
        engine = standalone.StandaloneLyricsEngine(
            lyrics_dir=self.lyrics_dir,
            broadcast_path=self.broadcast_path,
            fetcher=fetcher,
            async_fetch=False,
        )
        frame = engine.step(
            standalone.MediaSnapshot(
                artist="Diljit Dosanjh",
                title="Born to Shine",
                state=1,
                position=6.0,
                duration=210.0,
            )
        )
        self.assertEqual(frame["payload"]["status"], "ok")
        self.assertEqual(frame["ui_current"], "NetEase Punjabi line")
        self.assertTrue(any("lrclib.net" in u for u in calls))
        self.assertTrue(any("musixmatch.com" in u for u in calls))
        self.assertTrue(any("music.163.com" in u for u in calls))

    def test_ansi_karaoke_formatter_and_exe_build_command(self):
        ansi = standalone.format_ansi_karaoke_line("Hello World", 5)
        self.assertIn("Hello", ansi)
        self.assertIn(" World", ansi)

        cmd = build_exe.build_command(console=False, name="MinimalLyrics")
        self.assertIn("--onefile", cmd)
        self.assertIn("--windowed", cmd)
        self.assertIn("lyricsh_normalizer", cmd)


if __name__ == "__main__":
    unittest.main()

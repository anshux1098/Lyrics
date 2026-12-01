"""Behavioral tests for the Lyrics.lua broadcast publisher (lupa lua51)."""

from __future__ import annotations

import json
import re
import tempfile
import unittest
from pathlib import Path

from tests.lua_harness import LUA_SOURCE, LuaHarness

LRC_TEXT = (
    "[00:00.00]Line one\n"
    "[00:10.00]Line two\n"
    "[00:20.00]Line three\n"
    "[00:30.00]Line four\n"
    "[00:40.00]Line five\n"
)

ISO_UTC = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")

NO_LYRICS = "\u2014 NO LYRICS \u2014"
INSTRUMENTAL = "\u2014 INSTRUMENTAL \u2014"
FETCHING = "..."


class PublisherTestCase(unittest.TestCase):
    def _scenario(
        self,
        *,
        artist="Example Artist",
        title="Example Song",
        position=30.5,
        duration=180.0,
        state=1,
        status=1,
        with_lrc=True,
        broadcast_path=None,
        log_path=None,
        tmp_root=None,
    ):
        h = LuaHarness(
            broadcast_path=broadcast_path,
            log_path=log_path,
            tmp_root=tmp_root,
        )
        self.addCleanup(h.cleanup)
        if with_lrc:
            h.write_lrc(artist, title, LRC_TEXT)
        h.load()
        h.set_string_measure("MeasureArtist", artist)
        h.set_string_measure("MeasureTitle", title)
        h.set_value_measure("MeasureState", state)
        h.set_value_measure("MeasureStatus", status, "")
        h.set_value_measure("MeasurePosition", position)
        h.set_value_measure("MeasureDuration", duration)
        h.set_value_measure("MeasureFetch", 0, "")
        h.initialize()
        return h

    def _blank_harness(self, *, artist="Nobody", title="Nothing", status=1):
        h = LuaHarness()
        self.addCleanup(h.cleanup)
        h.load()
        h.set_string_measure("MeasureArtist", artist)
        h.set_string_measure("MeasureTitle", title)
        h.set_value_measure("MeasureState", 1)
        h.set_value_measure("MeasureStatus", status, "")
        h.set_value_measure("MeasurePosition", 0)
        h.set_value_measure("MeasureDuration", 0)
        h.set_value_measure("MeasureFetch", 0, "")
        h.initialize()
        return h


class FirstPublishTest(PublisherTestCase):
    def test_first_publish_writes_valid_json(self):
        h = self._scenario()
        h.update()

        self.assertTrue(h.broadcast_exists())
        payload = h.read_broadcast()
        self.assertEqual(payload["schema_version"], 1)
        self.assertEqual(payload["sequence"], 0)
        self.assertEqual(payload["artist"], "Example Artist")
        self.assertEqual(payload["title"], "Example Song")
        self.assertEqual(payload["prev"], "Line three")
        self.assertEqual(payload["current"], "Line four")
        self.assertEqual(payload["next"], "Line five")
        self.assertEqual(payload["state"], 1)
        self.assertEqual(payload["status"], "ok")
        self.assertAlmostEqual(payload["position"], 30.5, places=3)
        self.assertEqual(payload["duration"], 180)
        self.assertRegex(payload["updated_at"], ISO_UTC)


class MeaningfulChangeTest(PublisherTestCase):
    def test_track_change_updates_metadata_and_sequence(self):
        h = self._scenario()
        h.update()
        first = h.read_broadcast()
        self.assertEqual(first["sequence"], 0)

        h.remove_broadcast()
        h.write_lrc("Other Artist", "Other Song", LRC_TEXT)
        h.set_string_measure("MeasureArtist", "Other Artist")
        h.set_string_measure("MeasureTitle", "Other Song")
        h.update()

        self.assertTrue(h.broadcast_exists())
        second = h.read_broadcast()
        self.assertEqual(second["artist"], "Other Artist")
        self.assertEqual(second["title"], "Other Song")
        self.assertEqual(second["sequence"], 1)

    def test_lyric_line_change_updates_lines_and_sequence(self):
        h = self._scenario()
        h.update()
        self.assertEqual(h.read_broadcast()["current"], "Line four")

        h.remove_broadcast()
        h.set_value_measure("MeasurePosition", 40.5)
        h.update()

        self.assertTrue(h.broadcast_exists())
        payload = h.read_broadcast()
        self.assertEqual(payload["prev"], "Line four")
        self.assertEqual(payload["current"], "Line five")
        self.assertEqual(payload["next"], "")
        self.assertEqual(payload["sequence"], 1)

    def test_same_state_same_time_does_not_rewrite(self):
        h = self._scenario()
        h.update()
        self.assertTrue(h.broadcast_exists())

        h.remove_broadcast()
        h.update()

        self.assertFalse(h.broadcast_exists())


class HeartbeatTest(PublisherTestCase):
    def test_advancing_two_seconds_rewrites_with_new_timestamp(self):
        h = self._scenario()
        h.update()
        first = h.read_broadcast()

        h.remove_broadcast()
        h.advance(2)
        h.update()

        self.assertTrue(h.broadcast_exists())
        second = h.read_broadcast()
        self.assertEqual(second["sequence"], first["sequence"])
        self.assertNotEqual(second["updated_at"], first["updated_at"])

    def test_heartbeat_not_written_before_two_seconds(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.advance(1)
        h.update()
        self.assertFalse(h.broadcast_exists())


class StatusPrecedenceTest(PublisherTestCase):
    def test_state_zero_is_stopped_with_blank_lines(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.set_value_measure("MeasureState", 0)
        h.update()

        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "stopped")
        self.assertEqual(payload["state"], 0)
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["current"], "")
        self.assertEqual(payload["next"], "")

    def test_legacy_state_three_is_stopped(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.set_value_measure("MeasureState", 3)
        h.update()
        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "stopped")
        self.assertEqual(payload["current"], "")

    def test_paused_state_keeps_ok_and_lyrics(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.set_value_measure("MeasureState", 2)
        h.update()

        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["state"], 2)
        self.assertEqual(payload["current"], "Line four")

    def test_missing_status_measure_means_unavailable(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.set_value_measure("MeasureStatus", 0, "")
        h.update()

        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "unavailable")
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["current"], "")
        self.assertEqual(payload["next"], "")

    def test_unavailable_beats_stopped(self):
        h = self._scenario()
        h.update()
        h.remove_broadcast()
        h.set_value_measure("MeasureStatus", 0, "")
        h.set_value_measure("MeasureState", 0)
        h.update()
        self.assertEqual(h.read_broadcast()["status"], "unavailable")


class FetchStatusTest(PublisherTestCase):
    def test_no_result_is_no_lyrics(self):
        h = self._blank_harness()
        h.run_fetch("[]")

        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "no_lyrics")
        self.assertEqual(payload["current"], NO_LYRICS)
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["next"], "")

    def test_instrumental_result_is_instrumental(self):
        h = self._blank_harness()
        body = (
            '[{"id":1,"instrumental":true,"syncedLyrics":"",'
            '"plainLyrics":"","duration":180}]'
        )
        h.run_fetch(body)

        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "instrumental")
        self.assertEqual(payload["current"], INSTRUMENTAL)

    def test_fetching_publishes_placeholder(self):
        h = self._blank_harness()
        h.update()  # triggers fetch
        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "fetching")
        self.assertEqual(payload["current"], FETCHING)
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["next"], "")


class EscapingTest(PublisherTestCase):
    def test_special_characters_survive_json_loads(self):
        tricky_artist = 'A "quote" \\ back\nnew\tline \x01 caf\u00e9 \u6f22\u5b57'
        h = LuaHarness()
        self.addCleanup(h.cleanup)
        h.load()
        h.set_string_measure("MeasureArtist", tricky_artist)
        h.set_string_measure("MeasureTitle", 'Song "x" \\ y')
        h.set_value_measure("MeasureState", 1)
        h.set_value_measure("MeasureStatus", 1, "")
        h.set_value_measure("MeasurePosition", 0)
        h.set_value_measure("MeasureDuration", 0)
        h.set_value_measure("MeasureFetch", 0, "")
        h.initialize()
        h.update()

        raw = h.broadcast_path.read_text(encoding="utf-8")
        payload = json.loads(raw)
        self.assertEqual(payload["artist"], tricky_artist)
        self.assertEqual(payload["title"], 'Song "x" \\ y')


class WriteFailureTest(PublisherTestCase):
    def test_failed_write_does_not_break_display_and_logs(self):
        with tempfile.TemporaryDirectory() as base:
            base_path = Path(base)
            bad_broadcast = base_path / "missing" / "lyricsh_broadcast.json"
            log_path = base_path / "engine.log"
            h = self._scenario(
                broadcast_path=bad_broadcast,
                log_path=log_path,
                tmp_root=base,
            )

            h.update()  # must not raise

            self.assertFalse(bad_broadcast.exists())
            self.assertEqual(h.meter_text("MeterCurrent"), "Line four")
            self.assertIn("broadcast write failed", h.log_text())
            self.assertFalse(bad_broadcast.with_suffix(".json.tmp").exists())


class DisplayTest(PublisherTestCase):
    def test_current_text_matches_display_and_fade_reaches_base(self):
        h = self._scenario()
        h.update()
        self.assertEqual(h.meter_text("MeterCurrent"), "Line four")

        for _ in range(4):
            h.update()
        self.assertIn("20,20,20,240", h.meter_colors("MeterCurrent"))

    def test_fade_advances_while_stopped(self):
        h = self._scenario(state=0)
        h.update()
        self.assertEqual(h.meter_text("MeterCurrent"), NO_LYRICS)

        for _ in range(4):
            h.update()
        self.assertIn("20,20,20,240", h.meter_colors("MeterCurrent"))


class ClampTest(PublisherTestCase):
    def test_negative_position_clamped_to_zero(self):
        h = self._scenario()
        h.set_value_measure("MeasurePosition", -5)
        h.update()
        self.assertEqual(h.read_broadcast()["position"], 0)

    def test_non_finite_position_clamped_to_zero(self):
        h = self._scenario()
        h.set_value_measure("MeasurePosition", float("inf"))
        h.update()
        payload = h.read_broadcast()
        self.assertEqual(payload["position"], 0)
        self.assertEqual(payload["status"], "ok")


class EncodingTest(PublisherTestCase):
    def test_lua_is_utf16le_with_bom_and_defines_update(self):
        raw = LUA_SOURCE.read_bytes()
        self.assertEqual(raw[:2], b"\xff\xfe")
        text = raw.decode("utf-16")
        self.assertIn("function Update()", text)
        self.assertNotIn("\ufffd", text)


class EnhancedFeaturesTest(PublisherTestCase):
    def test_escaped_quotes_braces_and_unicode_in_synced_lyrics(self):
        h = self._blank_harness(artist="TestArtist", title="TestSong")
        h.set_value_measure("MeasurePosition", 12)
        h.set_value_measure("MeasureDuration", 180)
        body = (
            '[{"id":42,"instrumental":false,"duration":180,'
            '"syncedLyrics":"[00:10.00]She said \\"Hello {world}\\" \\u266a\\n[00:20.00]Next line",'
            '"plainLyrics":""}]'
        )
        h.run_fetch(body)
        payload = h.read_broadcast()
        self.assertEqual(payload["status"], "ok")
        self.assertEqual(payload["current"], 'She said "Hello {world}" \u266a')
        self.assertEqual(payload["next"], "Next line")

    def test_intro_and_instrumental_breaks_and_offset_persistence(self):
        h = LuaHarness()
        self.addCleanup(h.cleanup)
        h.write_lrc(
            "IntroArtist",
            "IntroSong",
            "[00:10.00]<00:10.00>First <00:11.00>vocal\n[00:15.00]\n[00:25.00]After solo\n",
        )
        h.load()
        h.set_string_measure("MeasureArtist", "IntroArtist")
        h.set_string_measure("MeasureTitle", "IntroSong")
        h.set_value_measure("MeasureState", 1)
        h.set_value_measure("MeasureStatus", 1, "")
        h.set_value_measure("MeasurePosition", 1.0)
        h.set_value_measure("MeasureDuration", 180)
        h.initialize()
        h.update()

        p = h.read_broadcast()
        self.assertEqual(p["current"], "\u266a \u2022 \u2022 \u2022")
        self.assertEqual(p["next"], "First vocal")

        h.remove_broadcast()
        h.set_value_measure("MeasurePosition", 16.0)
        h.update()
        p2 = h.read_broadcast()
        self.assertEqual(p2["prev"], "First vocal")
        self.assertEqual(p2["current"], "\u266a \u2022 \u2022 \u2022")
        self.assertEqual(p2["next"], "After solo")

        h.lua.globals().NudgeOffset(0.5)
        lrc_path = h.resdir / "Lyrics" / "IntroArtist - IntroSong.lrc"
        self.assertIn("[offset:500]", lrc_path.read_text(encoding="utf-8"))
        h.lua.globals().ResetOffset()
        self.assertIn("[offset:0]", lrc_path.read_text(encoding="utf-8"))

    def test_two_stage_fetch_and_plain_lyrics_autoscroll(self):
        h = self._blank_harness(artist="CleanArtist", title="CleanSong")
        h.set_string_measure("MeasureRawArtist", "CleanArtist")
        h.set_string_measure("MeasureRawTitle", "CleanSong (Club Remix)")
        h.set_value_measure("MeasurePosition", 90)
        h.set_value_measure("MeasureDuration", 180)

        # Stage 1 (raw title) returns empty -> triggers Stage 2 (cleaned title)
        h.run_fetch("[]")
        self.assertEqual(h.read_broadcast()["status"], "fetching")

        h.update()  # fetchWait -2 -> -1
        h.update()  # fetchWait -1 -> 0
        h.set_fetch_result(
            '[{"id":99,"instrumental":false,"syncedLyrics":"",'
            '"plainLyrics":"Verse 1\\nVerse 2\\nVerse 3\\nVerse 4","duration":180}]'
        )
        h.update()  # poll -> apply
        p = h.read_broadcast()
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["current"], "Verse 3")

    def test_toast_feedback_seek_theme_autohide_and_collab_fallback(self):
        h = self._scenario(position=22.0, duration=100.0)
        h.update()
        self.assertEqual(h.read_broadcast()["current"], "Line three")

        # 1. NudgeOffset shows toast on MeterPrev without polluting broadcast JSON
        h.lua.globals().NudgeOffset(0.25)
        h.update()
        self.assertEqual(h.meter_text("MeterPrev"), "Sync Offset: +0.25s")
        self.assertEqual(h.read_broadcast()["prev"], "Line two")

        # 2. SeekLine(1) jumps to Line four (30.0s - 0.25s = 29.75s -> 29.75%)
        h.lua.globals().SeekLine(1)
        seek_bangs = [
            b for b in h.bangs()
            if len(b) == 3 and b[0] == "!CommandMeasure" and b[1] == "MeasurePosition"
        ]
        self.assertTrue(any("SetPosition" in b[2] for b in seek_bangs))

        # 3. ToggleTheme switches between Dark Ink (20,20,20) and Light Ink (245,245,250)
        h.lua.globals().ToggleTheme()
        self.assertIn("245,245,250,240", h.meter_colors("MeterCurrent"))

        # 4. ToggleAutoHide blanks meters when stopped while broadcast status is stopped
        h.lua.globals().ToggleAutoHide()
        for _ in range(13):
            h.update()  # expire toast
        h.set_value_measure("MeasureState", 0)
        h.update()
        self.assertEqual(h.meter_text("MeterCurrent"), "")
        self.assertEqual(h.read_broadcast()["status"], "stopped")

        # 5. Collaboration artist fallback ("Drake, 21 Savage" -> "Drake")
        h2 = self._blank_harness(artist="Drake, 21 Savage", title="Rich Flex")
        h2.set_value_measure("MeasurePosition", 5)
        h2.set_value_measure("MeasureDuration", 180)
        h2.run_fetch("[]")  # Stage 1 ("Drake, 21 Savage") misses -> queues "Drake"
        self.assertEqual(h2.read_broadcast()["status"], "fetching")
        h2.update()
        h2.update()
        h2.set_fetch_result(
            '[{"id":7,"instrumental":false,"syncedLyrics":"[00:00.00]Collab hit",'
            '"plainLyrics":"","duration":180}]'
        )
        h2.update()
        self.assertEqual(h2.read_broadcast()["current"], "Collab hit")


if __name__ == "__main__":
    unittest.main()

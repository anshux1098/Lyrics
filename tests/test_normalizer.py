"""Edge-case & parity tests for the 4-stage LyricResolver algorithm (Python + Lua)."""

from __future__ import annotations

import unittest

import lyricsh_normalizer as norm
from tests.lua_harness import LuaHarness


class NormalizerEdgeCasesTest(unittest.TestCase):
    def setUp(self):
        self.h = LuaHarness().load()
        self.lua_resolver = self.h.lua.globals().LyricResolver

    def tearDown(self):
        self.h.cleanup()

    def _assert_both(self, artist: str, title: str, expected_core_artist: str, expected_core_title: str):
        py_res = norm.normalize_metadata(artist, title)
        lua_res = self.lua_resolver.normalize(artist, title)
        self.assertEqual(py_res.core_artist, expected_core_artist)
        self.assertEqual(py_res.core_title, expected_core_title)
        self.assertEqual(lua_res["core_artist"], expected_core_artist)
        self.assertEqual(lua_res["core_title"], expected_core_title)

    def test_preserves_leading_parentheses_in_real_song_titles(self):
        self._assert_both(
            "Blue Öyster Cult",
            "(Don't Fear) The Reaper (Remastered)",
            "Blue Öyster Cult",
            "(Don't Fear) The Reaper",
        )
        self._assert_both(
            "Otis Redding",
            "(Sittin' On) The Dock of the Bay",
            "Otis Redding",
            "(Sittin' On) The Dock of the Bay",
        )

    def test_preserves_titles_starting_with_remix_or_hyphenated_words(self):
        self._assert_both(
            "R. Kelly",
            "Remix to Ignition",
            "R. Kelly",
            "Remix to Ignition",
        )
        self._assert_both(
            "Taylor Swift",
            "Anti-Hero (feat. Bleachers)",
            "Taylor Swift",
            "Anti-Hero",
        )

    def test_strips_hyphenated_remaster_edit_and_soundtrack_suffixes(self):
        self._assert_both(
            "Queen",
            "Bohemian Rhapsody - Remastered 2011",
            "Queen",
            "Bohemian Rhapsody",
        )
        self._assert_both(
            "The Beatles",
            "Come Together - 2019 Remaster",
            "The Beatles",
            "Come Together",
        )
        self._assert_both(
            "Dua Lipa",
            'Dance The Night - From "Barbie" The Album',
            "Dua Lipa",
            "Dance The Night",
        )
        self._assert_both(
            "Daft Punk",
            "Get Lucky - Radio Edit",
            "Daft Punk",
            "Get Lucky",
        )

    def test_strips_featured_featuring_with_and_prod_credits(self):
        self._assert_both(
            "Main Artist featuring Second Artist",
            "Cool Track (with Third Artist) [Prod. by Metro Boomin]",
            "Main Artist",
            "Cool Track",
        )

    def test_cleans_youtube_topic_vevo_and_official_channels(self):
        self._assert_both(
            "The Weeknd - Topic",
            "Blinding Lights (Official Music Video) [4K]",
            "The Weeknd",
            "Blinding Lights",
        )
        self._assert_both(
            "PostMaloneVEVO",
            "Circles (Official Lyric Video)",
            "PostMalone",
            "Circles",
        )
        self._assert_both(
            "Dua Lipa Official",
            "Levitating (Visualizer)",
            "Dua Lipa",
            "Levitating",
        )

    def test_extracts_primary_artist_across_all_collaboration_joiners(self):
        cases = [
            ("Drake, 21 Savage", "Drake"),
            ("The Weeknd & Ariana Grande", "The Weeknd"),
            ("Rosalía \u00d7 Travis Scott", "Rosalía"),
            ("David Guetta + Sia", "David Guetta"),
            ("Artist A vs. Artist B", "Artist A"),
            ("DJ Khaled presents Artist B", "DJ Khaled"),
            ("Silk Sonic / Bruno Mars", "Silk Sonic"),
        ]
        for raw_artist, expected_primary in cases:
            py_prim = norm.extract_primary_artist(raw_artist)
            lua_prim = self.lua_resolver.extract_primary_artist(raw_artist)
            self.assertEqual(py_prim, expected_primary, f"Python failed for {raw_artist}")
            self.assertEqual(lua_prim, expected_primary, f"Lua failed for {raw_artist}")

    def test_extracts_embedded_artist_and_title_from_youtube_video_title(self):
        py_res = norm.normalize_metadata(
            "Spinnin' Records",
            "Martin Garrix - Animals (Official Video)",
        )
        lua_res = self.lua_resolver.normalize(
            "Spinnin' Records",
            "Martin Garrix - Animals (Official Video)",
        )
        self.assertEqual(py_res.embedded_artist, "Martin Garrix")
        self.assertEqual(py_res.embedded_title, "Animals")
        self.assertEqual(lua_res["embedded_artist"], "Martin Garrix")
        self.assertEqual(lua_res["embedded_title"], "Animals")

    def test_version_affinity_prefers_original_over_remix_and_remix_when_requested(self):
        orig_cand = {
            "id": 1,
            "instrumental": False,
            "artistName": "The Weeknd",
            "trackName": "Save Your Tears",
            "duration": 215,
            "syncedLyrics": "[00:10.00]Original lyrics",
            "plainLyrics": "",
        }
        remix_cand = {
            "id": 2,
            "instrumental": False,
            "artistName": "The Weeknd",
            "trackName": "Save Your Tears (Remix)",
            "duration": 215,
            "syncedLyrics": "[00:10.00]Remix lyrics",
            "plainLyrics": "",
        }

        # Playing original -> original candidate scores much better (lower) than remix
        s_orig_for_orig = norm.score_candidate(orig_cand, "The Weeknd", "Save Your Tears", 215)
        s_remix_for_orig = norm.score_candidate(remix_cand, "The Weeknd", "Save Your Tears", 215)
        self.assertLess(s_orig_for_orig, s_remix_for_orig)

        # Playing remix -> remix candidate scores much better (lower) than original
        s_orig_for_remix = norm.score_candidate(orig_cand, "The Weeknd", "Save Your Tears (Remix)", 215)
        s_remix_for_remix = norm.score_candidate(remix_cand, "The Weeknd", "Save Your Tears (Remix)", 215)
        self.assertLess(s_remix_for_remix, s_orig_for_remix)

    def test_hindi_punjabi_and_ghazal_metadata_patterns(self):
        # 1. Bollywood unquoted & quoted (From Movie) + Singer, Composer, Lyricist list
        self._assert_both(
            "Arijit Singh, Pritam, Amitabh Bhattacharya",
            "Kesariya (From Brahmastra) [Full Song]",
            "Arijit Singh, Pritam, Amitabh Bhattacharya",
            "Kesariya",
        )
        self.assertEqual(
            norm.extract_primary_artist("Arijit Singh, Pritam, Amitabh Bhattacharya"),
            "Arijit Singh",
        )

        # 2. T-Series / Saregama pipe-delimited Ghazal upload
        py_res = norm.normalize_metadata(
            "Saregama Ghazal",
            "Jagjit Singh - Hothon Se Chhu Lo Tum | Prem Geet | Official Video",
        )
        lua_res = self.lua_resolver.normalize(
            "Saregama Ghazal",
            "Jagjit Singh - Hothon Se Chhu Lo Tum | Prem Geet | Official Video",
        )
        self.assertEqual(py_res.embedded_artist, "Jagjit Singh")
        self.assertEqual(py_res.embedded_title, "Hothon Se Chhu Lo Tum")
        self.assertEqual(lua_res["embedded_artist"], "Jagjit Singh")
        self.assertEqual(lua_res["embedded_title"], "Hothon Se Chhu Lo Tum")

    def test_multi_provider_musixmatch_and_netease_fallbacks_in_lua(self):
        h = LuaHarness().load()
        self.addCleanup(h.cleanup)
        # Enable EnableMultiProvider in mocked SKIN:GetVariable
        h.lua.execute(
            """
            local origGetVar = SKIN.GetVariable
            function SKIN:GetVariable(name)
              if name == 'EnableMultiProvider' then return '1' end
              return origGetVar(self, name)
            end
            """
        )
        h.set_string_measure("MeasureArtist", "Jagjit Singh")
        h.set_string_measure("MeasureTitle", "Hoshwalon Ko Khabar Kya")
        h.set_value_measure("MeasureState", 1)
        h.set_value_measure("MeasureStatus", 1, "")
        h.set_value_measure("MeasurePosition", 15)
        h.set_value_measure("MeasureDuration", 300)
        h.set_value_measure("MeasureFetch", 0, "")
        h.initialize()

        # Step 1: LRCLIB returns empty [] -> cascades to Musixmatch token fetch
        h.run_fetch("[]")
        self.assertEqual(h.read_broadcast()["status"], "fetching")

        # Step 2: Musixmatch token response -> caches token and runs musixmatch lyrics
        h.update()
        h.update()
        h.set_fetch_result('{"message":{"body":{"user_token":"mxm_guest_tok_123"}}}')
        h.update()
        self.assertEqual(h.read_broadcast()["status"], "fetching")

        # Step 3: Musixmatch returns synced Ghazal LRC
        h.update()
        h.update()
        h.set_fetch_result(
            '{"message":{"body":{"macro_calls":{"matcher.track.get":'
            '{"message":{"body":{"track":{"instrumental":0}}}},'
            '"track.subtitles.get":{"message":{"body":{"subtitle_list":'
            '[{"subtitle":{"subtitle_body":"[00:10.00]Hoshwalon ko khabar kya\\n[00:20.00]Bekhudi kya cheez hai"}}]}}}'
            '}}}}'
        )
        h.update()
        p = h.read_broadcast()
        self.assertEqual(p["status"], "ok")
        self.assertEqual(p["current"], "Hoshwalon ko khabar kya")
        self.assertEqual(p["next"], "Bekhudi kya cheez hai")

        # Step 4: Next track reuses cached Musixmatch token (0 token call) and falls back to NetEase
        h.set_string_measure("MeasureArtist", "Diljit Dosanjh")
        h.set_string_measure("MeasureTitle", "G.O.A.T.")
        # LRCLIB miss
        h.run_fetch("[]")
        # Musixmatch miss (token already cached, so this is directly musixmatch lyrics!)
        h.update()
        h.update()
        h.set_fetch_result('{"message":{"body":{}}}')
        h.update()
        # NetEase search returns song id 1456789
        h.update()
        h.update()
        h.set_fetch_result('{"result":{"songs":[{"id":1456789,"name":"G.O.A.T."}]}}')
        h.update()
        # NetEase lyric returns synced LRC
        h.update()
        h.update()
        h.set_fetch_result('{"lrc":{"version":1,"lyric":"[00:10.00]Pagg banhni na aundi"}}')
        h.update()
        p2 = h.read_broadcast()
        self.assertEqual(p2["status"], "ok")
        self.assertEqual(p2["current"], "Pagg banhni na aundi")


if __name__ == "__main__":
    unittest.main()

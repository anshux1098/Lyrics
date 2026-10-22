import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import lyricsh_state as state


class ValidatePayloadTest(unittest.TestCase):
    def test_valid_base_payload(self):
        result = state.validate_payload({
            "artist": "Artist",
            "title": "Title",
            "prev": "p",
            "current": "c",
            "next": "n",
            "state": 1,
            "position": 12.5,
            "duration": 200,
        })
        self.assertTrue(result.ok)
        self.assertIsNone(result.reason)
        p = result.payload
        self.assertEqual(p["artist"], "Artist")
        self.assertEqual(p["title"], "Title")
        self.assertEqual(p["prev"], "p")
        self.assertEqual(p["current"], "c")
        self.assertEqual(p["next"], "n")
        self.assertEqual(p["state"], 1)
        self.assertEqual(p["position"], 12.5)
        self.assertEqual(p["duration"], 200)
        self.assertEqual(p["schema_version"], 1)
        self.assertEqual(p["sequence"], 0)
        self.assertIsNone(p["updated_at"])
        self.assertEqual(p["status"], "ok")

    def test_missing_optional_strings_default_empty(self):
        result = state.validate_payload({})
        self.assertTrue(result.ok)
        p = result.payload
        for field in ("artist", "title", "prev", "current", "next"):
            self.assertEqual(p[field], "")
        self.assertEqual(p["state"], 0)
        self.assertEqual(p["position"], 0)
        self.assertEqual(p["duration"], 0)
        self.assertEqual(p["status"], "stopped")

    def test_null_string_rejected(self):
        result = state.validate_payload({"artist": None})
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "invalid_artist")

    def test_non_dict_rejected(self):
        for bad in ([], "x", 1, None, 1.5):
            result = state.validate_payload(bad)
            self.assertFalse(result.ok)
            self.assertEqual(result.reason, "not_an_object")

    def test_unicode_and_escapes_preserved(self):
        tricky = 'Café 漢字 🎵 "quoted" \\back\\ \n newline \t tab'
        result = state.validate_payload({"current": tricky, "artist": "Café"})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload["current"], tricky)
        self.assertEqual(result.payload["artist"], "Café")

    def test_state_bool_rejected(self):
        result = state.validate_payload({"state": True})
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "invalid_state")

    def test_state_string_number_rejected(self):
        result = state.validate_payload({"state": "1"})
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "invalid_state")

    def test_state_out_of_range_rejected(self):
        for bad in (-1, 4, 99):
            result = state.validate_payload({"state": bad})
            self.assertFalse(result.ok)
            self.assertEqual(result.reason, "invalid_state")

    def test_state_valid_values(self):
        for value in (0, 1, 2, 3):
            result = state.validate_payload({"state": value})
            self.assertTrue(result.ok, value)
            self.assertEqual(result.payload["state"], value)

    def test_status_derivation(self):
        self.assertEqual(state.validate_payload({"state": 0}).payload["status"], "stopped")
        self.assertEqual(state.validate_payload({"state": 3}).payload["status"], "stopped")
        self.assertEqual(state.validate_payload({"state": 1}).payload["status"], "ok")
        self.assertEqual(state.validate_payload({"state": 2}).payload["status"], "ok")
        explicit = state.validate_payload({"state": 1, "status": "instrumental"})
        self.assertEqual(explicit.payload["status"], "instrumental")
        empty = state.validate_payload({"state": 1, "status": ""})
        self.assertEqual(empty.payload["status"], "ok")

    def test_position_duration_validation(self):
        self.assertFalse(state.validate_payload({"position": True}).ok)
        self.assertFalse(state.validate_payload({"position": "1"}).ok)
        self.assertFalse(state.validate_payload({"position": -1}).ok)
        self.assertFalse(state.validate_payload({"position": float("inf")}).ok)
        self.assertFalse(state.validate_payload({"position": float("nan")}).ok)
        self.assertTrue(state.validate_payload({"position": 0}).ok)
        self.assertTrue(state.validate_payload({"position": 1.5}).ok)
        self.assertTrue(state.validate_payload({"duration": 0}).ok)

    def test_huge_numeric_values_rejected_without_overflow(self):
        for field in ("position", "duration"):
            with self.subTest(field=field):
                result = state.validate_payload({field: 10**400})
                self.assertFalse(result.ok)
                self.assertEqual(result.reason, "invalid_" + field)
                self.assertIsNone(result.payload)

    def test_schema_version(self):
        self.assertTrue(state.validate_payload({"schema_version": 1}).ok)
        self.assertEqual(
            state.validate_payload({"schema_version": 1}).payload["schema_version"], 1
        )
        self.assertEqual(state.validate_payload({}).payload["schema_version"], 1)
        legacy = state.validate_payload({"schema_version": 0})
        self.assertTrue(legacy.ok)
        self.assertEqual(legacy.payload["schema_version"], 1)
        result = state.validate_payload({"schema_version": 2})
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "unsupported_schema_version")
        self.assertFalse(state.validate_payload({"schema_version": True}).ok)
        self.assertFalse(state.validate_payload({"schema_version": "1"}).ok)

    def test_sequence_validation(self):
        result = state.validate_payload({"sequence": 5})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload["sequence"], 5)
        self.assertEqual(state.validate_payload({}).payload["sequence"], 0)
        self.assertFalse(state.validate_payload({"sequence": -1}).ok)
        self.assertFalse(state.validate_payload({"sequence": True}).ok)
        self.assertFalse(state.validate_payload({"sequence": "1"}).ok)

    def test_updated_at(self):
        self.assertIsNone(state.validate_payload({}).payload["updated_at"])
        kept = state.validate_payload({"updated_at": "2026-01-01T00:00:00Z"})
        self.assertEqual(kept.payload["updated_at"], "2026-01-01T00:00:00Z")
        self.assertIsNone(state.validate_payload({"updated_at": None}).payload["updated_at"])
        self.assertIsNone(state.validate_payload({"updated_at": ""}).payload["updated_at"])
        self.assertFalse(state.validate_payload({"updated_at": 123}).ok)

    def test_status_non_string_rejected(self):
        self.assertFalse(state.validate_payload({"status": 5}).ok)

    def test_extra_fields_preserved(self):
        result = state.validate_payload({"current": "x", "extra": {"a": 1}, "track_id": "abc"})
        self.assertTrue(result.ok)
        self.assertEqual(result.payload["extra"], {"a": 1})
        self.assertEqual(result.payload["track_id"], "abc")

    def test_returns_copy_not_caller_object(self):
        source = {"current": "x", "extra": 1}
        result = state.validate_payload(source)
        self.assertIsNot(result.payload, source)
        result.payload["current"] = "changed"
        self.assertEqual(source["current"], "x")


class LoadBroadcastTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def _write(self, text, encoding="utf-8", name="b.json"):
        path = self.dir / name
        path.write_text(text, encoding=encoding)
        return path

    def test_missing_file(self):
        result = state.load_broadcast(self.dir / "nope.json")
        self.assertFalse(result.ok)
        self.assertIsNone(result.payload)
        self.assertIsNone(result.mtime)
        self.assertIsNone(result.raw)

    def test_empty_file(self):
        path = self._write("")
        result = state.load_broadcast(path)
        self.assertFalse(result.ok)
        self.assertIsNone(result.payload)
        self.assertIsNone(result.mtime)
        self.assertEqual(result.raw, "")

    def test_whitespace_file(self):
        path = self._write("   \n\t  ")
        result = state.load_broadcast(path)
        self.assertFalse(result.ok)
        self.assertIsNone(result.payload)
        self.assertIsNone(result.mtime)

    def test_malformed_json(self):
        path = self._write('{"current": "x"')
        result = state.load_broadcast(path)
        self.assertFalse(result.ok)
        self.assertEqual(result.reason, "malformed_json")
        self.assertIsNone(result.mtime)
        self.assertIsNotNone(result.raw)

    def test_partial_json(self):
        path = self._write('{"current": ')
        result = state.load_broadcast(path)
        self.assertFalse(result.ok)
        self.assertIsNone(result.mtime)

    def test_valid_payload_has_mtime(self):
        path = self._write(json.dumps({"current": "hi", "state": 1}))
        os.utime(path, (1000.0, 1000.0))
        result = state.load_broadcast(path)
        self.assertTrue(result.ok)
        self.assertEqual(result.payload["current"], "hi")
        self.assertAlmostEqual(result.mtime, 1000.0)
        self.assertIsNotNone(result.raw)

    def test_invalid_payload_no_mtime(self):
        path = self._write(json.dumps({"state": 9}))
        result = state.load_broadcast(path)
        self.assertFalse(result.ok)
        self.assertIsNone(result.mtime)

    def test_bom_tolerated(self):
        path = self._write("\ufeff" + json.dumps({"current": "bom"}))
        result = state.load_broadcast(path)
        self.assertTrue(result.ok, result.reason)
        self.assertEqual(result.payload["current"], "bom")

    def test_directory_is_io_error(self):
        result = state.load_broadcast(self.dir)
        self.assertFalse(result.ok)
        self.assertIsNone(result.raw)
        self.assertIsNone(result.mtime)


class FreshnessTest(unittest.TestCase):
    def test_none_mtime(self):
        fresh, age_ms = state.compute_freshness(None, 100.0, 6.0)
        self.assertFalse(fresh)
        self.assertIsNone(age_ms)

    def test_fresh(self):
        fresh, age_ms = state.compute_freshness(100.0, 104.0, 6.0)
        self.assertTrue(fresh)
        self.assertEqual(age_ms, 4000)

    def test_near_timeout_is_fresh(self):
        fresh, age_ms = state.compute_freshness(100.0, 106.0, 6.0)
        self.assertTrue(fresh)
        self.assertEqual(age_ms, 6000)

    def test_stale(self):
        fresh, age_ms = state.compute_freshness(100.0, 106.5, 6.0)
        self.assertFalse(fresh)
        self.assertEqual(age_ms, 6500)

    def test_future_mtime_clamped_to_zero(self):
        fresh, age_ms = state.compute_freshness(200.0, 100.0, 6.0)
        self.assertTrue(fresh)
        self.assertEqual(age_ms, 0)

    def test_recovery_to_fresh(self):
        self.assertFalse(state.compute_freshness(100.0, 110.0, 6.0)[0])
        self.assertTrue(state.compute_freshness(109.0, 110.0, 6.0)[0])


class EnrichTest(unittest.TestCase):
    def test_enrich_adds_fields_without_mutating(self):
        base = {"current": "x"}
        out = state.enrich(base, source_fresh=True, source_age_ms=123)
        self.assertEqual(out["source_fresh"], True)
        self.assertEqual(out["source_age_ms"], 123)
        self.assertEqual(out["current"], "x")
        self.assertNotIn("source_fresh", base)
        self.assertIsNot(out, base)


class WaitingStaleTest(unittest.TestCase):
    def test_waiting_payload(self):
        payload = state.waiting_payload()
        self.assertFalse(payload["source_fresh"])
        self.assertEqual(payload["status"], "waiting")
        self.assertEqual(payload["current"], "")
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["next"], "")

    def test_stale_payload_blanks_lyrics_preserves_metadata(self):
        last = {
            "artist": "A",
            "title": "T",
            "prev": "p",
            "current": "c",
            "next": "n",
            "state": 1,
            "position": 5,
            "duration": 100,
            "schema_version": 1,
            "sequence": 7,
            "updated_at": "2026-01-01T00:00:00Z",
        }
        payload = state.stale_payload(last)
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["current"], "")
        self.assertEqual(payload["next"], "")
        self.assertEqual(payload["artist"], "A")
        self.assertEqual(payload["title"], "T")
        self.assertEqual(payload["state"], 1)
        self.assertEqual(payload["position"], 5)
        self.assertEqual(payload["duration"], 100)
        self.assertEqual(payload["sequence"], 7)
        self.assertEqual(payload["updated_at"], "2026-01-01T00:00:00Z")
        self.assertEqual(payload["status"], "stale")
        self.assertFalse(payload["source_fresh"])
        self.assertEqual(last["current"], "c")

    def test_stale_payload_none(self):
        payload = state.stale_payload(None)
        self.assertEqual(payload["status"], "stale")
        self.assertFalse(payload["source_fresh"])
        self.assertEqual(payload["current"], "")


class DefaultPathTest(unittest.TestCase):
    def _with_env(self, updates, remove=()):
        return mock.patch.dict(os.environ, updates, clear=False), remove

    def test_override_takes_precedence(self):
        with mock.patch.dict(
            os.environ, {"LYRICSH_BROADCAST_FILE": r"C:\custom\x.json"}, clear=False
        ):
            self.assertEqual(
                state.default_broadcast_path(), Path(r"C:\custom\x.json")
            )

    def test_localappdata_fallback(self):
        saved = os.environ.pop("LYRICSH_BROADCAST_FILE", None)
        try:
            with mock.patch.dict(
                os.environ,
                {"LOCALAPPDATA": r"C:\Users\x\AppData\Local"},
                clear=False,
            ):
                expected = Path(r"C:\Users\x\AppData\Local") / "Temp" / "lyricsh_broadcast.json"
                self.assertEqual(state.default_broadcast_path(), expected)
        finally:
            if saved is not None:
                os.environ["LYRICSH_BROADCAST_FILE"] = saved

    def test_temp_fallback(self):
        saved = os.environ.pop("LYRICSH_BROADCAST_FILE", None)
        saved_local = os.environ.pop("LOCALAPPDATA", None)
        try:
            with mock.patch.dict(os.environ, {"TEMP": r"C:\Temp"}, clear=False):
                expected = Path(r"C:\Temp") / "lyricsh_broadcast.json"
                self.assertEqual(state.default_broadcast_path(), expected)
        finally:
            if saved is not None:
                os.environ["LYRICSH_BROADCAST_FILE"] = saved
            if saved_local is not None:
                os.environ["LOCALAPPDATA"] = saved_local


if __name__ == "__main__":
    unittest.main()

import json
import os
import subprocess
import sys
import unittest
from pathlib import Path
from unittest import mock

from pi_receiver import ReceiverState, parse_args


def valid_payload(current="line one", state=1, **extra):
    payload = {
        "artist": "Artist",
        "title": "Title",
        "prev": "previous",
        "current": current,
        "next": "next line",
        "state": state,
        "position": 1.0,
        "duration": 100.0,
        "schema_version": 1,
        "sequence": 0,
        "updated_at": None,
    }
    payload.update(extra)
    return payload


class ReceiverStateTest(unittest.TestCase):
    def test_fresh_playing_shows_lines(self):
        state = ReceiverState(stale_after=6.0)
        self.assertTrue(state.apply(valid_payload(current="live"), 1000.0))
        self.assertEqual(state.tick(1000.0), "ok")

        display = state.display()
        self.assertEqual(display["status"], "ok")
        self.assertEqual(display["current"], "live")
        self.assertEqual(display["prev"], "previous")
        self.assertEqual(display["next"], "next line")
        self.assertEqual(display["artist"], "Artist")
        self.assertEqual(display["title"], "Title")
        self.assertFalse(display["paused"])

    def test_paused_with_fresh_source_keeps_lines(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="paused line", state=2), 1000.0)
        state.tick(1000.0)

        display = state.display()
        self.assertTrue(display["paused"])
        self.assertEqual(display["current"], "paused line")
        self.assertEqual(display["prev"], "previous")

    def test_stopped_state_zero_with_fresh_source_is_not_paused(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="stopped line", state=0), 1000.0)
        state.tick(1000.0)

        display = state.display()
        self.assertTrue(state.source_fresh)
        self.assertFalse(display["paused"])
        self.assertEqual(display["current"], "stopped line")

    def test_legacy_state_three_with_fresh_source_is_not_paused(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="legacy line", state=3), 1000.0)
        state.tick(1000.0)

        display = state.display()
        self.assertTrue(state.source_fresh)
        self.assertFalse(display["paused"])
        self.assertEqual(display["current"], "legacy line")

    def test_packet_loss_becomes_stale_after_threshold(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="live"), 1000.0)

        self.assertEqual(state.tick(1005.0), "ok")
        self.assertEqual(state.tick(1006.5), "stale")
        self.assertFalse(state.source_fresh)

        display = state.display()
        self.assertEqual(display["status"], "stale")
        self.assertEqual(display["prev"], "")
        self.assertEqual(display["current"], "")
        self.assertEqual(display["next"], "")

    def test_refresh_after_stale_restores_lines(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="first"), 1000.0)
        state.tick(1007.0)
        self.assertEqual(state.display()["status"], "stale")

        state.apply(valid_payload(current="second", sequence=1), 1008.0)
        state.tick(1008.0)
        display = state.display()
        self.assertEqual(display["status"], "ok")
        self.assertEqual(display["current"], "second")
        self.assertTrue(state.source_fresh)

    def test_malformed_payloads_ignored(self):
        state = ReceiverState(stale_after=6.0)
        self.assertFalse(state.apply("not a dict", 1000.0))
        self.assertFalse(state.apply(["list"], 1000.0))
        self.assertFalse(state.apply({"state": 9}, 1000.0))
        self.assertFalse(state.apply({"current": None}, 1000.0))
        self.assertIsNone(state.last_valid)
        self.assertEqual(state.display()["status"], "waiting")

    def test_malformed_after_valid_preserves_last_valid(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="stable"), 1000.0)
        self.assertFalse(state.apply("{bad", 1001.0))
        state.tick(1001.0)
        display = state.display()
        self.assertEqual(display["current"], "stable")
        self.assertTrue(state.source_fresh)

    def test_late_start_shows_waiting(self):
        state = ReceiverState(stale_after=6.0)
        self.assertEqual(state.tick(1000.0), "waiting")
        display = state.display()
        self.assertEqual(display["status"], "waiting")
        self.assertEqual(display["current"], "")
        self.assertEqual(display["prev"], "")
        self.assertEqual(display["next"], "")
        self.assertFalse(display["paused"])

    def test_display_never_returns_stale_lyrics(self):
        state = ReceiverState(stale_after=2.0)
        state.apply(valid_payload(current="secret"), 1000.0)
        state.tick(1003.0)
        display = state.display()
        for field in ("prev", "current", "next"):
            self.assertEqual(display[field], "")

    def test_apply_returns_false_for_malformed_and_never_marks_fresh(self):
        state = ReceiverState(stale_after=6.0)
        state.apply(valid_payload(current="live"), 1000.0)
        state.tick(1000.0)
        self.assertTrue(state.source_fresh)
        self.assertFalse(state.apply({"current": 5}, 1001.0))
        self.assertEqual(state.last_valid["current"], "live")


class ModuleImportTest(unittest.TestCase):
    def test_module_imports_without_pygame(self):
        repo_root = Path(__file__).resolve().parents[1]
        script = (
            "import sys\n"
            "import importlib.abc\n"
            "class Blocker(importlib.abc.MetaPathFinder):\n"
            "    def find_spec(self, name, path=None, target=None):\n"
            "        if name == 'pygame' or name.startswith('pygame.'):\n"
            "            raise ImportError('pygame blocked')\n"
            "        return None\n"
            "sys.meta_path.insert(0, Blocker())\n"
            "import pi_receiver\n"
            "assert hasattr(pi_receiver, 'ReceiverState')\n"
            "assert not any(m == 'pygame' or m.startswith('pygame.') for m in sys.modules)\n"
            "print('ok')\n"
        )
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=str(repo_root),
            capture_output=True,
            text=True,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("ok", result.stdout)


class ParseArgsTest(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            args = parse_args([])
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 5005)
        self.assertAlmostEqual(args.stale_after, 6.0)

    def test_env_overrides_defaults(self):
        env = {
            "LYRICSH_UDP_HOST": "0.0.0.0",
            "LYRICSH_UDP_PORT": "6005",
            "LYRICSH_STALE_AFTER": "4.5",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.port, 6005)
        self.assertAlmostEqual(args.stale_after, 4.5)

    def test_invalid_env_numbers_fall_back(self):
        env = {
            "LYRICSH_UDP_PORT": "nope",
            "LYRICSH_STALE_AFTER": "x",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.port, 5005)
        self.assertAlmostEqual(args.stale_after, 6.0)

    def test_explicit_flags_win(self):
        args = parse_args(["--host", "127.0.0.1", "--port", "7005", "--stale-after", "9.0"])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 7005)
        self.assertAlmostEqual(args.stale_after, 9.0)


if __name__ == "__main__":
    unittest.main()

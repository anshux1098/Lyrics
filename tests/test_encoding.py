from pathlib import Path
import unittest

LUA = Path(__file__).parents[1] / "MinimalLyrics" / "@Resources" / "Scripts" / "Lyrics.lua"

class EncodingTest(unittest.TestCase):
    def test_lua_is_utf16le_with_bom(self):
        raw = LUA.read_bytes()
        self.assertEqual(raw[:2], b"\xff\xfe")
        text = raw.decode("utf-16")
        self.assertIn("function Update()", text)
        self.assertNotIn("\ufffd", text)

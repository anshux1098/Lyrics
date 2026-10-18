"""lupa-based harness for exercising the UTF-16 Lyrics.lua publisher.

Loads the real ``MinimalLyrics/@Resources/Scripts/Lyrics.lua`` source into a
lua51 runtime with a mocked ``SKIN`` table, a controllable clock, and recorded
Rainmeter bangs.
"""

from __future__ import annotations

import json
import os
import tempfile
from pathlib import Path

from lupa.lua51 import LuaRuntime

REPO_ROOT = Path(__file__).resolve().parents[1]
LUA_SOURCE = (
    REPO_ROOT / "MinimalLyrics" / "@Resources" / "Scripts" / "Lyrics.lua"
)

_BANG_SEP = "\x1e"

_MOCK_SETUP = r"""
local measures = {}
function _addMeasure(name)
  measures[name] = {
    str = '',
    val = 0,
    GetStringValue = function(self) return self.str end,
    GetValue = function(self) return self.val end,
  }
end
function _setMeasure(name, str, val)
  local m = measures[name]
  if not m then
    _addMeasure(name)
    m = measures[name]
  end
  m.str = str
  m.val = val
end
BANGS = {}
SKIN = {}
function SKIN:GetMeasure(name)
  return measures[name]
end
function SKIN:GetVariable(name)
  if name == '@' or name == 'CURRENTPATH' then
    return _resdir
  end
  return nil
end
function SKIN:Bang(...)
  local args = {...}
  local parts = {}
  for i = 1, #args do
    parts[i] = tostring(args[i])
  end
  table.insert(BANGS, table.concat(parts, '\30'))
end
"""

DEFAULT_MEASURES = (
    "MeasureTitle",
    "MeasureArtist",
    "MeasurePosition",
    "MeasureState",
    "MeasureDuration",
    "MeasureFetch",
    "MeasureStatus",
)


def _num_str(value) -> str:
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


class LuaHarness:
    def __init__(
        self,
        *,
        broadcast_path=None,
        log_path=None,
        resdir=None,
        tmp_root=None,
    ):
        self._tmp = tempfile.TemporaryDirectory(dir=tmp_root)
        self.tmp = Path(self._tmp.name)
        self.resdir = Path(resdir) if resdir else (self.tmp / "Resources")
        (self.resdir / "Scripts").mkdir(parents=True, exist_ok=True)
        (self.resdir / "Lyrics").mkdir(parents=True, exist_ok=True)
        self.resdir_str = str(self.resdir) + os.sep
        self.broadcast_path = (
            Path(broadcast_path)
            if broadcast_path
            else (self.tmp / "lyricsh_broadcast.json")
        )
        self.log_path = (
            Path(log_path) if log_path else (self.tmp / "lyricsh_engine.log")
        )
        self.lua = LuaRuntime(unpack_returned_tuples=True)
        self._now = 1_600_000_000

    def _fake_time(self):
        return self._now

    def load(self):
        os.environ["LYRICSH_BROADCAST_FILE"] = str(self.broadcast_path)
        os.environ["LYRICSH_LOG_FILE"] = str(self.log_path)
        text = LUA_SOURCE.read_bytes().decode("utf-16")
        utf8 = self.tmp / "Lyrics.utf8.lua"
        utf8.write_text(text, encoding="utf-8")
        self.lua.globals()._resdir = self.resdir_str
        self.lua.execute(_MOCK_SETUP)
        for name in DEFAULT_MEASURES:
            self.lua.globals()._addMeasure(name)
        self.lua.execute(utf8.read_text(encoding="utf-8"))
        self.lua.globals().os.time = self._fake_time
        return self

    # --- measure configuration -------------------------------------------------
    def set_string_measure(self, name, text):
        self.lua.globals()._setMeasure(name, text, 0)

    def set_value_measure(self, name, value, string=None):
        if string is None:
            string = _num_str(value)
        self.lua.globals()._setMeasure(name, string, value)

    # --- execution -------------------------------------------------------------
    def initialize(self):
        self.lua.globals().Initialize()

    def update(self):
        self.lua.globals().Update()

    # --- clock -----------------------------------------------------------------
    def set_time(self, value):
        self._now = value

    def advance(self, seconds):
        self._now += seconds

    # --- bangs -----------------------------------------------------------------
    def bangs(self):
        out = []
        for rec in self.lua.globals().BANGS.values():
            out.append(rec.split(_BANG_SEP))
        return out

    def meter_text(self, meter):
        text = None
        for rec in self.bangs():
            if (
                len(rec) == 4
                and rec[0] == "!SetOption"
                and rec[1] == meter
                and rec[2] == "Text"
            ):
                text = rec[3]
        return text

    def meter_colors(self, meter):
        colors = []
        for rec in self.bangs():
            if (
                len(rec) == 4
                and rec[0] == "!SetOption"
                and rec[1] == meter
                and rec[2] == "FontColor"
            ):
                colors.append(rec[3])
        return colors

    # --- broadcast file --------------------------------------------------------
    def broadcast_exists(self):
        return self.broadcast_path.exists()

    def read_broadcast(self):
        return json.loads(self.broadcast_path.read_text(encoding="utf-8"))

    def remove_broadcast(self):
        if self.broadcast_path.exists():
            self.broadcast_path.unlink()

    # --- fetch helpers ---------------------------------------------------------
    def write_lrc(self, artist, title, text):
        path = self.resdir / "Lyrics" / f"{artist} - {title}.lrc"
        path.write_text(text, encoding="utf-8")
        return path

    def last_fetch_output_path(self):
        path = None
        for rec in self.bangs():
            if (
                len(rec) == 4
                and rec[0] == "!SetOption"
                and rec[1] == "MeasureFetch"
                and rec[2] == "OutputFile"
            ):
                path = rec[3]
        return path

    def set_fetch_result(self, body):
        path = self.last_fetch_output_path()
        if path is None:
            raise AssertionError("no fetch output path was requested")
        Path(path).write_text(body, encoding="utf-8")
        self.set_value_measure("MeasureFetch", 1, "")

    def run_fetch(self, body):
        self.update()  # track change triggers the fetch
        self.update()  # fetchWait -2 -> -1
        self.update()  # fetchWait -1 -> 0
        self.set_fetch_result(body)
        self.update()  # poll -> apply

    # --- log -------------------------------------------------------------------
    def log_text(self):
        if not self.log_path.exists():
            return ""
        return self.log_path.read_text(encoding="utf-8", errors="replace")

    def cleanup(self):
        self._tmp.cleanup()

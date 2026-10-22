"""Shared protocol validation and freshness module for LyricSh.

Pure standard library. Importable without pygame or websockets so that the
WebSocket bridge, UDP broadcaster, and Pi receiver can all share one contract.
"""

from __future__ import annotations

import json
import math
import os
from dataclasses import dataclass
from pathlib import Path
from typing import Optional, Union

SCHEMA_VERSION = 1

STATUS_OK = "ok"
STATUS_FETCHING = "fetching"
STATUS_INSTRUMENTAL = "instrumental"
STATUS_NO_LYRICS = "no_lyrics"
STATUS_STOPPED = "stopped"
STATUS_UNAVAILABLE = "unavailable"
STATUS_WAITING = "waiting"
STATUS_STALE = "stale"

KNOWN_STATES = {0, 1, 2, 3}  # 3 = legacy replay/stopped

STRING_FIELDS = ("artist", "title", "prev", "current", "next")
_NUMERIC_FIELDS = ("position", "duration")
_KNOWN_FIELDS = frozenset(
    STRING_FIELDS
    + _NUMERIC_FIELDS
    + ("state", "schema_version", "sequence", "updated_at", "status")
)

Reason = Optional[str]


@dataclass(frozen=True)
class ValidationResult:
    ok: bool
    reason: Reason
    payload: Optional[dict]


@dataclass(frozen=True)
class LoadResult:
    ok: bool
    reason: Reason
    payload: Optional[dict]
    mtime: Optional[float]
    raw: Optional[str]


def default_broadcast_path() -> Path:
    """Resolve the broadcast file path from the environment."""
    override = os.environ.get("LYRICSH_BROADCAST_FILE")
    if override:
        return Path(override)
    local_app_data = os.environ.get("LOCALAPPDATA")
    if local_app_data:
        return Path(local_app_data) / "Temp" / "lyricsh_broadcast.json"
    temp = os.environ.get("TEMP")
    if temp:
        return Path(temp) / "lyricsh_broadcast.json"
    return Path("lyricsh_broadcast.json")


def _is_bool(value: object) -> bool:
    return isinstance(value, bool)


def validate_payload(data: object) -> ValidationResult:
    """Validate and normalize a broadcast payload.

    Never mutates the caller's object; always returns a fresh dict on success.
    Unknown extra fields are preserved.
    """
    if not isinstance(data, dict):
        return ValidationResult(False, "not_an_object", None)

    normalized: dict = {}

    for field in STRING_FIELDS:
        if field not in data:
            normalized[field] = ""
            continue
        value = data[field]
        if not isinstance(value, str):
            return ValidationResult(False, "invalid_" + field, None)
        normalized[field] = value

    state: Union[int, object]
    if "state" not in data:
        state = 0
    else:
        state = data["state"]
        if _is_bool(state) or not isinstance(state, int) or state not in KNOWN_STATES:
            return ValidationResult(False, "invalid_state", None)
    normalized["state"] = state

    for field in _NUMERIC_FIELDS:
        if field not in data:
            normalized[field] = 0
            continue
        value = data[field]
        if _is_bool(value) or not isinstance(value, (int, float)):
            return ValidationResult(False, "invalid_" + field, None)
        try:
            finite = math.isfinite(value)
        except OverflowError:
            return ValidationResult(False, "invalid_" + field, None)
        if not finite or value < 0:
            return ValidationResult(False, "invalid_" + field, None)
        normalized[field] = value

    if "schema_version" not in data:
        schema_version = SCHEMA_VERSION
    else:
        schema_version = data["schema_version"]
        if (
            _is_bool(schema_version)
            or not isinstance(schema_version, int)
            or schema_version > SCHEMA_VERSION
        ):
            return ValidationResult(False, "unsupported_schema_version", None)
        schema_version = SCHEMA_VERSION
    normalized["schema_version"] = schema_version

    if "sequence" not in data:
        sequence = 0
    else:
        sequence = data["sequence"]
        if _is_bool(sequence) or not isinstance(sequence, int) or sequence < 0:
            return ValidationResult(False, "invalid_sequence", None)
    normalized["sequence"] = sequence

    if "updated_at" not in data:
        updated_at: Optional[str] = None
    else:
        updated_at = data["updated_at"]
        if updated_at is not None and not isinstance(updated_at, str):
            return ValidationResult(False, "invalid_updated_at", None)
        if updated_at == "":
            updated_at = None
    normalized["updated_at"] = updated_at

    raw_status = data.get("status")
    if raw_status is None or raw_status == "":
        status = STATUS_STOPPED if state in (0, 3) else STATUS_OK
    elif not isinstance(raw_status, str):
        return ValidationResult(False, "invalid_status", None)
    else:
        status = raw_status
    normalized["status"] = status

    for key, value in data.items():
        if key not in _KNOWN_FIELDS:
            normalized[key] = value

    return ValidationResult(True, None, normalized)


def load_broadcast(path: Path) -> LoadResult:
    """Read and validate a broadcast JSON file.

    Tolerates missing, empty, malformed, and permission-denied files, plus a
    UTF-8 BOM. ``mtime`` is only populated for a valid payload.
    """
    try:
        raw = Path(path).read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return LoadResult(False, "missing", None, None, None)
    except PermissionError:
        return LoadResult(False, "permission_denied", None, None, None)
    except IsADirectoryError:
        return LoadResult(False, "io_error", None, None, None)
    except UnicodeDecodeError:
        return LoadResult(False, "decode_error", None, None, None)
    except OSError:
        return LoadResult(False, "io_error", None, None, None)

    if not raw.strip():
        return LoadResult(False, "empty", None, None, raw)

    try:
        data = json.loads(raw)
    except json.JSONDecodeError:
        return LoadResult(False, "malformed_json", None, None, raw)

    result = validate_payload(data)
    if not result.ok:
        return LoadResult(False, result.reason, None, None, raw)

    try:
        mtime = Path(path).stat().st_mtime
    except OSError:
        mtime = None

    return LoadResult(True, None, result.payload, mtime, raw)


def compute_freshness(
    mtime: Optional[float], now: float, stale_after: float
) -> tuple:
    """Return ``(fresh, age_ms)`` for a file mtime.

    A missing mtime is never fresh and has no age. Age is clamped at zero so a
    clock skew (future mtime) never produces a negative age.
    """
    if mtime is None:
        return (False, None)
    age = max(0.0, now - mtime)
    fresh = age <= stale_after
    age_ms = int(age * 1000)
    return (fresh, age_ms)


def enrich(
    payload: dict, *, source_fresh: bool, source_age_ms: Optional[int]
) -> dict:
    """Return a copy of ``payload`` with bridge-added freshness fields."""
    enriched = dict(payload)
    enriched["source_fresh"] = source_fresh
    enriched["source_age_ms"] = source_age_ms
    return enriched


def waiting_payload() -> dict:
    """Payload broadcast while no valid source file is available yet."""
    return {
        "artist": "",
        "title": "",
        "prev": "",
        "current": "",
        "next": "",
        "state": 0,
        "position": 0,
        "duration": 0,
        "schema_version": SCHEMA_VERSION,
        "sequence": 0,
        "updated_at": None,
        "status": STATUS_WAITING,
        "source_fresh": False,
        "source_age_ms": None,
    }


def stale_payload(last_valid: Optional[dict]) -> dict:
    """Payload for a stale source: lyrics blanked, metadata preserved."""
    base = last_valid if isinstance(last_valid, dict) else {}
    payload = {
        "artist": base.get("artist", ""),
        "title": base.get("title", ""),
        "prev": "",
        "current": "",
        "next": "",
        "state": base.get("state", 0),
        "position": base.get("position", 0),
        "duration": base.get("duration", 0),
        "schema_version": base.get("schema_version", SCHEMA_VERSION),
        "sequence": base.get("sequence", 0),
        "updated_at": base.get("updated_at", None),
        "status": STATUS_STALE,
        "source_fresh": False,
        "source_age_ms": base.get("source_age_ms", None),
    }
    for key, value in base.items():
        if key not in payload:
            payload[key] = value
    return payload

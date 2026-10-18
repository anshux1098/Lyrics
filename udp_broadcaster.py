#!/usr/bin/env python3
"""LyricSh UDP broadcaster.

Watches the JSON broadcast file written by Rainmeter's Lua publisher and
broadcasts validated, freshness-enriched payloads over UDP so the PC renderer
or a Raspberry Pi can receive them. Fire-and-forget with periodic heartbeats
so a lost datagram recovers within one heartbeat interval.

The module is standard-library only and importable without side effects.

Usage: python udp_broadcaster.py [--host 255.255.255.255] [--port 5005]
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import socket
import sys
import time
from pathlib import Path
from typing import Optional, Tuple

from lyricsh_state import (
    compute_freshness,
    default_broadcast_path,
    enrich,
    load_broadcast,
    stale_payload,
    waiting_payload,
)

DEFAULT_DESTINATION = "255.255.255.255"
DEFAULT_PORT = 5005
DEFAULT_POLL_INTERVAL = 0.1
DEFAULT_HEARTBEAT_INTERVAL = 2.0
DEFAULT_STALE_AFTER = 6.0

MAX_PAYLOAD_BYTES = 1400
LOG_ERROR_THROTTLE = 30.0


def _env_int(name: str, default: int) -> int:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return int(raw)
    except (TypeError, ValueError):
        return default


def _env_float(name: str, default: float) -> float:
    raw = os.environ.get(name)
    if not raw:
        return default
    try:
        return float(raw)
    except (TypeError, ValueError):
        return default


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command-line arguments.

    Environment variables provide the base defaults; explicit flags override
    them. ``--destination``/``--file``/``--poll`` are aliases for the longer
    names. Malformed numeric environment values fall back to the defaults.
    """
    parser = argparse.ArgumentParser(
        prog="udp_broadcaster",
        description="Broadcast the LyricSh state file over UDP.",
    )
    parser.add_argument(
        "--host",
        "--destination",
        dest="host",
        default=None,
        help="Destination address (default 255.255.255.255).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="UDP port to send to (default 5005).",
    )
    parser.add_argument(
        "--broadcast-file",
        "--file",
        dest="broadcast_file",
        default=None,
        help="Path to the broadcast JSON file.",
    )
    parser.add_argument(
        "--poll",
        "--poll-interval",
        dest="poll_interval",
        type=float,
        default=None,
        help="Seconds between broadcast file polls (default 0.1).",
    )
    parser.add_argument(
        "--heartbeat",
        type=float,
        default=None,
        help="Seconds between heartbeat resends (default 2.0).",
    )
    parser.add_argument(
        "--stale-after",
        type=float,
        default=None,
        help="Seconds before the source is considered stale (default 6.0).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Logging level (default INFO).",
    )

    args = parser.parse_args(argv)

    if args.host is None:
        args.host = os.environ.get("LYRICSH_UDP_HOST") or DEFAULT_DESTINATION
    if args.port is None:
        args.port = _env_int("LYRICSH_UDP_PORT", DEFAULT_PORT)
    if args.broadcast_file is None:
        args.broadcast_file = os.environ.get("LYRICSH_BROADCAST_FILE") or None
    if args.poll_interval is None:
        args.poll_interval = _env_float("LYRICSH_UDP_POLL", DEFAULT_POLL_INTERVAL)
    if args.heartbeat is None:
        args.heartbeat = _env_float("LYRICSH_UDP_HEARTBEAT", DEFAULT_HEARTBEAT_INTERVAL)
    if args.stale_after is None:
        args.stale_after = _env_float("LYRICSH_UDP_STALE_AFTER", DEFAULT_STALE_AFTER)

    return args


def is_broadcast_address(address) -> bool:
    """Return True when ``address`` targets a broadcast address."""
    host = address[0] if isinstance(address, (tuple, list)) else str(address)
    if host in ("255.255.255.255", "<broadcast>"):
        return True
    if ":" in host:  # IPv6 has no IPv4-style broadcast
        return False
    return host.split(".")[-1] == "255"


def encode_payload(payload: dict) -> bytes:
    """Encode a payload as compact UTF-8 JSON (no ASCII escaping)."""
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def send_payload(sock, address, payload: dict) -> bool:
    """Encode and send one payload.

    Returns ``False`` without sending when the encoded payload exceeds
    ``MAX_PAYLOAD_BYTES``; lyrics are never truncated. Framing is UDP
    fire-and-forget, so the receiver tolerates a dropped datagram via
    heartbeats.
    """
    data = encode_payload(payload)
    if len(data) > MAX_PAYLOAD_BYTES:
        logging.getLogger(__name__).warning(
            "payload too large (%d bytes > %d); skipping send",
            len(data),
            MAX_PAYLOAD_BYTES,
        )
        return False
    sock.sendto(data, address)
    return True


class Publisher:
    """Core state machine deciding what to broadcast and when.

    Pure and synchronous so it can be driven deterministically from tests with
    a fake ``wall_clock``. ``tick`` reads the source once and returns
    ``(payload, should_send)``; the signature and heartbeat clock are only
    advanced when a send is indicated.
    """

    def __init__(
        self,
        source: Path,
        *,
        stale_after: float = DEFAULT_STALE_AFTER,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        wall_clock=time.time,
    ) -> None:
        self.source = Path(source)
        self.stale_after = stale_after
        self.heartbeat_interval = heartbeat_interval
        self.poll_interval = poll_interval
        self.wall_clock = wall_clock

        self.last_valid: Optional[dict] = None
        self.last_valid_mtime: Optional[float] = None
        self.last_load_error: Optional[str] = None

        self.last_sent_signature: Optional[Tuple[str, bool]] = None
        self.last_send_at: Optional[float] = None

    def _desired_payload(self, now: float) -> dict:
        if self.last_valid is None:
            return waiting_payload()
        fresh, age_ms = compute_freshness(self.last_valid_mtime, now, self.stale_after)
        if fresh:
            return enrich(self.last_valid, source_fresh=True, source_age_ms=age_ms)
        payload = stale_payload(self.last_valid)
        payload["source_age_ms"] = age_ms
        return payload

    def _signature(self, now: float) -> Tuple[str, bool]:
        if self.last_valid is None:
            return ("waiting", False)
        fresh, _age_ms = compute_freshness(self.last_valid_mtime, now, self.stale_after)
        return (json.dumps(self.last_valid, sort_keys=True), fresh)

    def tick(self, now: Optional[float] = None) -> Tuple[dict, bool]:
        """Read the source once and return ``(payload, should_send)``.

        Valid data updates ``last_valid``/mtime. Missing, malformed, or
        permission-denied files leave the retained valid state untouched and are
        never themselves sent. Content changes send immediately; unchanged
        content resends as a heartbeat every ``heartbeat_interval`` seconds.
        """
        if now is None:
            now = self.wall_clock()

        result = load_broadcast(self.source)
        if result.ok:
            self.last_valid = result.payload
            self.last_valid_mtime = result.mtime
            self.last_load_error = None
        else:
            self.last_load_error = result.reason

        signature = self._signature(now)
        payload = self._desired_payload(now)

        changed = signature != self.last_sent_signature
        heartbeat_due = (
            self.last_send_at is None
            or (now - self.last_send_at) >= self.heartbeat_interval
        )
        should_send = changed or heartbeat_due

        if should_send:
            self.last_sent_signature = signature
            self.last_send_at = now

        return payload, should_send


def open_socket(destination) -> socket.socket:
    """Create a UDP socket, enabling broadcast when the destination needs it."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    if is_broadcast_address(destination):
        sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
    return sock


def run(args: argparse.Namespace, logger: Optional[logging.Logger] = None) -> int:
    """Broadcast until interrupted. Returns the process exit code."""
    logger = logger or logging.getLogger(__name__)
    source = Path(args.broadcast_file) if args.broadcast_file else default_broadcast_path()
    destination = (args.host, args.port)

    publisher = Publisher(
        source,
        stale_after=args.stale_after,
        heartbeat_interval=args.heartbeat,
        poll_interval=args.poll_interval,
    )
    sock = open_socket(destination)
    logger.info("broadcasting to %s:%d", args.host, args.port)
    logger.info("watching %s", source)

    last_error_reason: Optional[str] = None
    last_error_time = 0.0

    try:
        while True:
            try:
                payload, should_send = publisher.tick()
            except Exception:
                logger.exception("unexpected error while reading source")
                time.sleep(publisher.poll_interval)
                continue

            if should_send:
                try:
                    sent = send_payload(sock, destination, payload)
                except OSError as exc:
                    now = time.monotonic()
                    if (
                        str(exc) != last_error_reason
                        or now - last_error_time >= LOG_ERROR_THROTTLE
                    ):
                        logger.warning("send failed: %s", exc)
                        last_error_reason = str(exc)
                        last_error_time = now
                else:
                    if sent:
                        logger.debug("sent %s", payload.get("current", ""))
                    last_error_reason = None

            time.sleep(publisher.poll_interval)
    except KeyboardInterrupt:
        return 0
    finally:
        sock.close()


def main(argv=None) -> int:
    """Parse arguments and run the broadcaster."""
    args = parse_args(argv)
    level = getattr(logging, str(args.log_level).upper(), logging.INFO)
    logging.basicConfig(level=level, format="[LyricSh UDP] %(levelname)s %(message)s")
    return run(args)


if __name__ == "__main__":
    sys.exit(main())

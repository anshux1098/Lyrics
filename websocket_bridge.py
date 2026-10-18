#!/usr/bin/env python3
"""LyricSh WebSocket bridge.

Watches the JSON broadcast file written by the Lua publisher and pushes
validated, freshness-enriched payloads to connected WebSocket clients. The
browser renderer connects here to receive lyric updates in real time.

The module is importable without side effects; servers only start when
``main``/``BridgeServer.start`` is invoked.

Usage: python websocket_bridge.py [--host 0.0.0.0] [--port 5006]
Requires: pip install websockets
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import os
import sys
import time
from pathlib import Path
from typing import Optional

from websockets.asyncio.server import serve
from websockets.exceptions import ConnectionClosed

from lyricsh_state import (
    compute_freshness,
    default_broadcast_path,
    enrich,
    load_broadcast,
    stale_payload,
    waiting_payload,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5006
DEFAULT_STALE_AFTER = 6.0
DEFAULT_POLL_INTERVAL = 0.1
DEFAULT_HEARTBEAT_INTERVAL = 2.0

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
    them. ``--file``/``--poll`` are accepted as aliases for the longer names.
    Malformed numeric environment values fall back to the defaults.
    """
    parser = argparse.ArgumentParser(
        prog="websocket_bridge",
        description="Bridge the LyricSh broadcast file to WebSocket clients.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Interface to bind (default 127.0.0.1; use 0.0.0.0 for LAN).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="TCP port to bind (default 5006).",
    )
    parser.add_argument(
        "--broadcast-file",
        "--file",
        dest="broadcast_file",
        default=None,
        help="Path to the broadcast JSON file.",
    )
    parser.add_argument(
        "--stale-after",
        type=float,
        default=None,
        help="Seconds before the source is considered stale (default 6.0).",
    )
    parser.add_argument(
        "--poll-interval",
        "--poll",
        dest="poll_interval",
        type=float,
        default=None,
        help="Seconds between broadcast file polls (default 0.1).",
    )
    parser.add_argument(
        "--heartbeat",
        type=float,
        default=None,
        help="Seconds between client heartbeat sends (default 2.0).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Logging level (default INFO).",
    )

    args = parser.parse_args(argv)

    if args.host is None:
        args.host = os.environ.get("LYRICSH_WS_HOST") or DEFAULT_HOST
    if args.port is None:
        args.port = _env_int("LYRICSH_WS_PORT", DEFAULT_PORT)
    if args.broadcast_file is None:
        args.broadcast_file = os.environ.get("LYRICSH_BROADCAST_FILE") or None
    if args.stale_after is None:
        args.stale_after = _env_float("LYRICSH_STALE_AFTER", DEFAULT_STALE_AFTER)
    if args.poll_interval is None:
        args.poll_interval = _env_float("LYRICSH_POLL_INTERVAL", DEFAULT_POLL_INTERVAL)
    if args.heartbeat is None:
        args.heartbeat = DEFAULT_HEARTBEAT_INTERVAL

    return args


class Bridge:
    """Core state machine: read the broadcast file and decide what to send.

    Pure and synchronous so it can be driven deterministically from tests with
    a fake ``wall_clock``. ``scan`` returns the payloads that should be sent;
    ``initial_message`` returns the payload for a newly connected client.
    """

    def __init__(
        self,
        source: Path,
        *,
        stale_after: float = DEFAULT_STALE_AFTER,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        wall_clock=time.time,
    ) -> None:
        self.source = Path(source)
        self.stale_after = stale_after
        self.poll_interval = poll_interval
        self.wall_clock = wall_clock

        self.last_valid: Optional[dict] = None
        self.last_valid_mtime: Optional[float] = None
        self.last_load_error: Optional[str] = None

        self._last_signature = None

    def _desired_message(self, now: float) -> dict:
        """Current payload derived from ``last_valid`` and freshness at ``now``."""
        fresh, age_ms = compute_freshness(self.last_valid_mtime, now, self.stale_after)
        if fresh:
            return enrich(self.last_valid, source_fresh=True, source_age_ms=age_ms)
        message = stale_payload(self.last_valid)
        message["source_age_ms"] = age_ms
        return message

    def initial_message(self) -> dict:
        """Payload for a newly connected client.

        No valid data yet -> waiting payload. Stale source -> stale payload.
        Otherwise -> the enriched current state.
        """
        if self.last_valid is None:
            return waiting_payload()
        return self._desired_message(self.wall_clock())

    def scan(self, now: Optional[float] = None) -> list:
        """Read the file once and return the payloads to broadcast.

        Valid data updates ``last_valid``/mtime and emits an enriched payload on
        content change. Missing/malformed/permission errors leave the retained
        valid state untouched. Crossing the stale threshold emits one stale
        payload; returning valid data emits a fresh payload immediately, even if
        the raw content is unchanged.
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

        if self.last_valid is None:
            return []

        fresh, _age_ms = compute_freshness(self.last_valid_mtime, now, self.stale_after)
        signature = (json.dumps(self.last_valid, sort_keys=True), fresh)
        if signature == self._last_signature:
            return []

        self._last_signature = signature
        return [self._desired_message(now)]


class BridgeServer:
    """Networking wrapper that drives a :class:`Bridge` and serves clients."""

    def __init__(
        self,
        host: str = DEFAULT_HOST,
        port: int = DEFAULT_PORT,
        *,
        broadcast_file: Optional[Path] = None,
        stale_after: float = DEFAULT_STALE_AFTER,
        poll_interval: float = DEFAULT_POLL_INTERVAL,
        heartbeat_interval: float = DEFAULT_HEARTBEAT_INTERVAL,
        wall_clock=time.time,
        logger: Optional[logging.Logger] = None,
        bridge: Optional[Bridge] = None,
    ) -> None:
        self.host = host
        self.port = port
        if bridge is not None:
            self.bridge = bridge
        else:
            source = (
                Path(broadcast_file)
                if broadcast_file is not None
                else default_broadcast_path()
            )
            self.bridge = Bridge(
                source,
                stale_after=stale_after,
                poll_interval=poll_interval,
                wall_clock=wall_clock,
            )
        self.heartbeat_interval = heartbeat_interval
        self.logger = logger or logging.getLogger(__name__)

        self.clients: set = set()
        self._send_errors: set = set()

        self._server = None
        self._poll_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None

        self._last_error_reason: Optional[str] = None
        self._last_error_time = 0.0

    @property
    def last_valid(self) -> Optional[dict]:
        return self.bridge.last_valid

    @property
    def last_valid_mtime(self) -> Optional[float]:
        return self.bridge.last_valid_mtime

    def initial_message(self) -> dict:
        return self.bridge.initial_message()

    async def _broadcast(self, message: dict) -> None:
        if not self.clients:
            return
        text = json.dumps(message)
        for client in list(self.clients):
            try:
                await client.send(text)
            except Exception as exc:  # connection dropped, etc.
                if client not in self._send_errors:
                    self.logger.warning("client send failed; dropping client: %r", exc)
                    self._send_errors.add(client)
                self._remove_client(client)

    def _remove_client(self, client) -> None:
        self.clients.discard(client)
        self._send_errors.discard(client)

    async def _poll_loop(self) -> None:
        while True:
            try:
                messages = self.bridge.scan()
                if self.bridge.last_load_error:
                    self._log_load_error(self.bridge.last_load_error)
                for message in messages:
                    await self._broadcast(message)
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("unexpected error while polling broadcast file")
            await asyncio.sleep(self.bridge.poll_interval)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            if not self.clients or self.bridge.last_valid is None:
                continue
            await self._broadcast(self.bridge.initial_message())

    async def handle_connection(self, websocket) -> None:
        self.clients.add(websocket)
        self.logger.info("client connected (%d total)", len(self.clients))
        try:
            await websocket.send(json.dumps(self.bridge.initial_message()))
            async for _message in websocket:
                pass  # Inbound commands from old clients are ignored.
        except ConnectionClosed:
            pass
        except Exception:
            self.logger.warning("connection error", exc_info=True)
        finally:
            self._remove_client(websocket)
            self.logger.info("client disconnected (%d remaining)", len(self.clients))

    async def start(self) -> "BridgeServer":
        global _current_server
        self._stop_event = asyncio.Event()
        self._server = await serve(
            handler,
            self.host,
            self.port,
            ping_interval=20,
            ping_timeout=20,
        )
        _current_server = self
        for sock in self._server.sockets:
            self.port = sock.getsockname()[1]
            break

        for message in self.bridge.scan():
            await self._broadcast(message)

        self._poll_task = asyncio.create_task(self._poll_loop())
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        self.logger.info(
            "listening on %s:%d (watching %s)", self.host, self.port, self.bridge.source
        )
        return self

    async def close(self) -> None:
        global _current_server
        tasks = [t for t in (self._poll_task, self._heartbeat_task) if t is not None]
        self._poll_task = None
        self._heartbeat_task = None
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)

        for client in list(self.clients):
            try:
                await client.close()
            except Exception:
                pass
        self.clients.clear()
        self._send_errors.clear()

        if self._server is not None:
            self._server.close()
            await self._server.wait_closed()
            self._server = None
        if _current_server is self:
            _current_server = None

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    async def run(self) -> int:
        """Bind and serve until stopped. Returns 1 on bind failure."""
        try:
            await self.start()
        except OSError as exc:
            self.logger.error("failed to bind to %s:%d: %s", self.host, self.port, exc)
            return 1
        try:
            await self._stop_event.wait()
        finally:
            await self.close()
        return 0

    def _log_load_error(self, reason: Optional[str]) -> None:
        now = time.monotonic()
        if (
            reason == self._last_error_reason
            and now - self._last_error_time < LOG_ERROR_THROTTLE
        ):
            return
        self.logger.warning("broadcast source unavailable: %s", reason)
        self._last_error_reason = reason
        self._last_error_time = now


_current_server: Optional[BridgeServer] = None


async def handler(websocket) -> None:
    """Server entrypoint; delegates to the currently active BridgeServer."""
    server = _current_server
    if server is None:
        await websocket.close(code=1011, reason="no active bridge")
        return
    await server.handle_connection(websocket)


async def main(argv=None) -> int:
    """Run the bridge from parsed arguments. Returns the process exit code."""
    args = parse_args(argv)
    level = getattr(logging, str(args.log_level).upper(), logging.INFO)
    logging.basicConfig(level=level, format="[LyricSh WS] %(levelname)s %(message)s")

    broadcast_file = (
        Path(args.broadcast_file) if args.broadcast_file else default_broadcast_path()
    )
    server = BridgeServer(
        host=args.host,
        port=args.port,
        broadcast_file=broadcast_file,
        stale_after=args.stale_after,
        poll_interval=args.poll_interval,
        heartbeat_interval=args.heartbeat,
    )
    return await server.run()


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))

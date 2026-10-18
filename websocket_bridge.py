#!/usr/bin/env python3
"""LyricSh WebSocket bridge.

Watches the JSON broadcast file written by the Lua publisher and pushes
validated, freshness-enriched payloads to connected WebSocket clients. The
browser renderer connects here to receive lyric updates in real time.

The module is importable without side effects; servers only start when
``BridgeServer.start``/``run``/``main`` is invoked.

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
    waiting_payload,
)

DEFAULT_HOST = "127.0.0.1"
DEFAULT_PORT = 5006
DEFAULT_STALE_AFTER = 6.0
DEFAULT_POLL_INTERVAL = 0.1
DEFAULT_HEARTBEAT_INTERVAL = 2.0

LOG_ERROR_THROTTLE = 30.0


def parse_args(argv=None) -> argparse.Namespace:
    """Parse command-line arguments.

    Environment variables provide the base defaults; explicit flags override
    them. ``--file``/``--poll`` are accepted as aliases for the longer names.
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

    host_env = os.environ.get("LYRICSH_WS_HOST")
    port_env = os.environ.get("LYRICSH_WS_PORT")
    file_env = os.environ.get("LYRICSH_BROADCAST_FILE")
    stale_env = os.environ.get("LYRICSH_STALE_AFTER")
    poll_env = os.environ.get("LYRICSH_POLL_INTERVAL")

    if args.host is None:
        args.host = host_env if host_env else DEFAULT_HOST
    if args.port is None:
        args.port = int(port_env) if port_env else DEFAULT_PORT
    if args.broadcast_file is None:
        args.broadcast_file = file_env if file_env else None
    if args.stale_after is None:
        args.stale_after = float(stale_env) if stale_env else DEFAULT_STALE_AFTER
    if args.poll_interval is None:
        args.poll_interval = float(poll_env) if poll_env else DEFAULT_POLL_INTERVAL
    if args.heartbeat is None:
        args.heartbeat = DEFAULT_HEARTBEAT_INTERVAL

    return args


class BridgeServer:
    """Poll a broadcast file and broadcast validated state to WS clients."""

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
    ) -> None:
        self.host = host
        self.port = port
        self.broadcast_file = (
            Path(broadcast_file) if broadcast_file is not None else default_broadcast_path()
        )
        self.stale_after = stale_after
        self.poll_interval = poll_interval
        self.heartbeat_interval = heartbeat_interval
        self.wall_clock = wall_clock
        self.logger = logger or logging.getLogger(__name__)

        self.clients: set = set()
        self.last_valid: Optional[dict] = None
        self.last_valid_mtime: Optional[float] = None

        self._last_signature: Optional[str] = None
        self._last_error_reason: Optional[str] = None
        self._last_error_time = 0.0
        self._send_errors: set = set()

        self._server = None
        self._poll_task: Optional[asyncio.Task] = None
        self._heartbeat_task: Optional[asyncio.Task] = None
        self._stop_event: Optional[asyncio.Event] = None

    # -- state -----------------------------------------------------------
    def current_state(self, now: Optional[float] = None) -> dict:
        """Return the payload a client should currently receive.

        With no valid payload yet this is the waiting payload. Otherwise it is
        the last valid payload enriched with freshness computed from the last
        valid mtime at ``now`` (even when the source is stale).
        """
        if self.last_valid is None:
            return waiting_payload()
        if now is None:
            now = self.wall_clock()
        fresh, age_ms = compute_freshness(self.last_valid_mtime, now, self.stale_after)
        return enrich(self.last_valid, source_fresh=fresh, source_age_ms=age_ms)

    # Backwards-compatible alias for the documented initial message.
    def initial_message(self) -> dict:
        return self.current_state()

    async def poll_once(self, now: Optional[float] = None) -> bool:
        """Load the broadcast file once and broadcast changes.

        Returns True when a valid payload was loaded (retaining it as
        ``last_valid``), False otherwise. Invalid/missing files never disturb
        the retained valid payload.
        """
        result = load_broadcast(self.broadcast_file)
        if not result.ok:
            self._log_load_error(result.reason)
            return False

        signature = json.dumps(result.payload, sort_keys=True)
        changed = signature != self._last_signature
        self.last_valid = result.payload
        self.last_valid_mtime = result.mtime
        self._last_signature = signature

        if changed:
            await self._broadcast(self.current_state(now))
        return True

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
                self.clients.discard(client)

    # -- loops -----------------------------------------------------------
    async def _poll_loop(self) -> None:
        while True:
            try:
                await self.poll_once()
            except asyncio.CancelledError:
                raise
            except Exception:
                self.logger.exception("unexpected error while polling broadcast file")
            await asyncio.sleep(self.poll_interval)

    async def _heartbeat_loop(self) -> None:
        while True:
            await asyncio.sleep(self.heartbeat_interval)
            if not self.clients or self.last_valid is None:
                continue
            await self._broadcast(self.current_state())

    async def _handler(self, websocket) -> None:
        self.clients.add(websocket)
        self.logger.info("client connected (%d total)", len(self.clients))
        try:
            await websocket.send(json.dumps(self.current_state()))
            async for _message in websocket:
                pass  # Inbound commands from old clients are ignored.
        except ConnectionClosed:
            pass
        except Exception:
            self.logger.warning("connection error", exc_info=True)
        finally:
            self.clients.discard(websocket)
            self._send_errors.discard(websocket)
            self.logger.info("client disconnected (%d remaining)", len(self.clients))

    # -- lifecycle -------------------------------------------------------
    async def start(self) -> "BridgeServer":
        self._stop_event = asyncio.Event()
        self._server = await serve(
            self._handler,
            self.host,
            self.port,
            ping_interval=20,
            ping_timeout=20,
        )
        for sock in self._server.sockets:
            self.port = sock.getsockname()[1]
            break

        await self.poll_once()

        self._poll_task = asyncio.create_task(self._poll_loop())
        self._heartbeat_task = asyncio.create_task(self._heartbeat_loop())
        self.logger.info(
            "listening on %s:%d (watching %s)", self.host, self.port, self.broadcast_file
        )
        return self

    async def close(self) -> None:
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

    def stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    async def run(self) -> int:
        """Bind and serve until stopped. Returns 1 on bind failure."""
        try:
            await self.start()
        except OSError as exc:
            self.logger.error(
                "failed to bind to %s:%d: %s", self.host, self.port, exc
            )
            return 1
        try:
            await self._stop_event.wait()
        finally:
            await self.close()
        return 0

    # -- logging helpers -------------------------------------------------
    def _log_load_error(self, reason: Optional[str]) -> None:
        now = time.monotonic()
        if reason == self._last_error_reason and now - self._last_error_time < LOG_ERROR_THROTTLE:
            return
        self.logger.warning("broadcast source unavailable: %s", reason)
        self._last_error_reason = reason
        self._last_error_time = now


def main(argv=None) -> int:
    args = parse_args(argv)
    level = getattr(logging, str(args.log_level).upper(), logging.INFO)
    logging.basicConfig(
        level=level,
        format="[LyricSh WS] %(levelname)s %(message)s",
    )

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
    try:
        return asyncio.run(server.run())
    except KeyboardInterrupt:
        return 0


if __name__ == "__main__":
    sys.exit(main())

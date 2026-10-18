import asyncio
import json
import logging
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import websockets

from websocket_bridge import Bridge, BridgeServer, main, parse_args


def valid_payload(current="line one", sequence=0, **extra):
    payload = {
        "artist": "Artist",
        "title": "Title",
        "prev": "",
        "current": current,
        "next": "",
        "state": 1,
        "position": 1.0,
        "duration": 100.0,
        "schema_version": 1,
        "sequence": sequence,
        "updated_at": None,
    }
    payload.update(extra)
    return payload


def write_json(path, data, mtime=None):
    Path(path).write_text(json.dumps(data), encoding="utf-8")
    if mtime is not None:
        os.utime(path, (mtime, mtime))


class FakeClock:
    def __init__(self, now=1000.0):
        self.now = now

    def __call__(self):
        return self.now

    def advance(self, delta):
        self.now += delta


class BridgeCoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "broadcast.json"
        self.clock = FakeClock(1000.0)

    def tearDown(self):
        self.tmp.cleanup()

    def make_bridge(self, stale_after=6.0):
        return Bridge(
            source=self.path,
            stale_after=stale_after,
            poll_interval=0.1,
            wall_clock=self.clock,
        )

    def test_waiting_when_no_file(self):
        bridge = self.make_bridge()
        self.assertEqual(bridge.scan(), [])
        self.assertEqual(bridge.initial_message()["status"], "waiting")
        self.assertFalse(bridge.initial_message()["source_fresh"])

    def test_valid_file_is_emitted_enriched(self):
        write_json(self.path, valid_payload(current="hello"), mtime=self.clock.now)
        bridge = self.make_bridge()
        messages = bridge.scan()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["current"], "hello")
        self.assertTrue(messages[0]["source_fresh"])
        self.assertEqual(messages[0]["source_age_ms"], 0)

    def test_unchanged_content_is_quiet(self):
        write_json(self.path, valid_payload(current="same"), mtime=self.clock.now)
        bridge = self.make_bridge()
        self.assertEqual(len(bridge.scan()), 1)
        self.assertEqual(bridge.scan(), [])

    def test_changed_content_is_emitted(self):
        write_json(self.path, valid_payload(current="one"), mtime=self.clock.now)
        bridge = self.make_bridge()
        bridge.scan()
        write_json(self.path, valid_payload(current="two", sequence=1), mtime=self.clock.now)
        messages = bridge.scan()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["current"], "two")

    def test_malformed_is_not_emitted_and_retains_last_valid(self):
        write_json(self.path, valid_payload(current="stable"), mtime=self.clock.now)
        bridge = self.make_bridge()
        bridge.scan()
        self.path.write_text("{not valid json", encoding="utf-8")
        self.assertEqual(bridge.scan(), [])
        self.assertEqual(bridge.last_valid["current"], "stable")

    def test_permission_error_is_not_emitted_and_retains_last_valid(self):
        write_json(self.path, valid_payload(current="stable"), mtime=self.clock.now)
        bridge = self.make_bridge()
        bridge.scan()
        with mock.patch.object(Path, "read_text", side_effect=PermissionError("denied")):
            self.assertEqual(bridge.scan(), [])
        self.assertEqual(bridge.last_valid["current"], "stable")

    def test_stale_transition_emitted_once_then_quiet(self):
        write_json(self.path, valid_payload(current="song"), mtime=self.clock.now)
        bridge = self.make_bridge(stale_after=6.0)
        self.assertEqual(len(bridge.scan()), 1)

        self.clock.advance(6.5)
        stale = bridge.scan()
        self.assertEqual(len(stale), 1)
        self.assertEqual(stale[0]["status"], "stale")
        self.assertFalse(stale[0]["source_fresh"])
        self.assertEqual(stale[0]["current"], "")
        self.assertEqual(stale[0]["artist"], "Artist")

        self.assertEqual(bridge.scan(), [])

    def test_stale_then_fresh_recovers_even_when_identical(self):
        payload = valid_payload(current="song")
        write_json(self.path, payload, mtime=self.clock.now)
        bridge = self.make_bridge(stale_after=6.0)
        bridge.scan()

        self.clock.advance(6.5)
        self.assertEqual(len(bridge.scan()), 1)  # stale emitted
        self.assertEqual(bridge.scan(), [])

        write_json(self.path, payload, mtime=self.clock.now)  # byte-identical
        recovered = bridge.scan()
        self.assertEqual(len(recovered), 1)
        self.assertEqual(recovered[0]["current"], "song")
        self.assertTrue(recovered[0]["source_fresh"])

    def test_initial_message_valid_is_enriched(self):
        write_json(self.path, valid_payload(current="live"), mtime=self.clock.now)
        bridge = self.make_bridge()
        bridge.scan()
        message = bridge.initial_message()
        self.assertEqual(message["current"], "live")
        self.assertTrue(message["source_fresh"])

    def test_initial_message_stale_is_stale_payload(self):
        write_json(self.path, valid_payload(current="live"), mtime=self.clock.now)
        bridge = self.make_bridge(stale_after=6.0)
        bridge.scan()
        self.clock.advance(6.5)
        message = bridge.initial_message()
        self.assertEqual(message["status"], "stale")
        self.assertFalse(message["source_fresh"])
        self.assertEqual(message["current"], "")

    def test_backward_compatible_payload_without_new_fields(self):
        write_json(self.path, valid_payload(current="legacy"), mtime=self.clock.now)
        bridge = self.make_bridge()
        messages = bridge.scan()
        self.assertEqual(len(messages), 1)
        self.assertEqual(messages[0]["current"], "legacy")
        self.assertIn("source_fresh", messages[0])
        self.assertIn("source_age_ms", messages[0])

    def test_schema_version_two_rejected_without_crash(self):
        write_json(
            self.path,
            valid_payload(current="future", schema_version=2),
            mtime=self.clock.now,
        )
        bridge = self.make_bridge()
        self.assertEqual(bridge.scan(), [])
        self.assertIsNone(bridge.last_valid)
        self.assertEqual(bridge.initial_message()["status"], "waiting")


class ParseArgsTest(unittest.TestCase):
    def test_default_host(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            args = parse_args([])
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 5006)
        self.assertAlmostEqual(args.stale_after, 6.0)
        self.assertAlmostEqual(args.poll_interval, 0.1)
        self.assertAlmostEqual(args.heartbeat, 2.0)

    def test_explicit_lan(self):
        args = parse_args(["--host", "0.0.0.0"])
        self.assertEqual(args.host, "0.0.0.0")

    def test_env_overrides_defaults(self):
        env = {
            "LYRICSH_WS_HOST": "0.0.0.0",
            "LYRICSH_WS_PORT": "6000",
            "LYRICSH_STALE_AFTER": "3.5",
            "LYRICSH_POLL_INTERVAL": "0.25",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 6000)
        self.assertAlmostEqual(args.stale_after, 3.5)
        self.assertAlmostEqual(args.poll_interval, 0.25)

    def test_invalid_env_numbers_fall_back(self):
        env = {
            "LYRICSH_WS_PORT": "not-a-number",
            "LYRICSH_STALE_AFTER": "abc",
            "LYRICSH_POLL_INTERVAL": "x",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.port, 5006)
        self.assertAlmostEqual(args.stale_after, 6.0)
        self.assertAlmostEqual(args.poll_interval, 0.1)

    def test_poll_and_file_aliases(self):
        args = parse_args(["--poll", "0.3", "--file", "somewhere.json", "--log-level", "WARNING"])
        self.assertAlmostEqual(args.poll_interval, 0.3)
        self.assertEqual(args.broadcast_file, "somewhere.json")
        self.assertEqual(args.log_level, "WARNING")


class BridgeServerAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "broadcast.json"
        self.servers = []
        self.clients = []
        self._logger = logging.getLogger("websocket_bridge")
        self._old_level = self._logger.level
        self._old_propagate = self._logger.propagate
        self._null_handler = logging.NullHandler()
        self._logger.addHandler(self._null_handler)
        self._logger.propagate = False
        self._root_handlers = logging.root.handlers[:]
        self._root_level = logging.root.level

    async def asyncTearDown(self):
        for ws in self.clients:
            try:
                await ws.close()
            except Exception:
                pass
        for server in self.servers:
            try:
                await server.close()
            except Exception:
                pass
        self._logger.removeHandler(self._null_handler)
        self._logger.setLevel(self._old_level)
        self._logger.propagate = self._old_propagate
        logging.root.handlers = self._root_handlers
        logging.root.setLevel(self._root_level)
        self.tmp.cleanup()

    async def start_server(self, **kwargs):
        server = BridgeServer(
            host="127.0.0.1",
            port=0,
            broadcast_file=self.path,
            stale_after=kwargs.pop("stale_after", 0.5),
            poll_interval=kwargs.pop("poll_interval", 0.02),
            heartbeat_interval=kwargs.pop("heartbeat_interval", 0.05),
            **kwargs,
        )
        await server.start()
        self.servers.append(server)
        return server

    async def connect(self, server):
        ws = await websockets.connect(f"ws://127.0.0.1:{server.port}", open_timeout=2)
        self.clients.append(ws)
        return ws

    async def recv(self, ws, timeout=2.0):
        return json.loads(await asyncio.wait_for(ws.recv(), timeout))

    async def test_connect_and_receive(self):
        write_json(self.path, valid_payload(current="hello"))
        server = await self.start_server()
        ws = await self.connect(server)
        msg = await self.recv(ws)
        self.assertEqual(msg["current"], "hello")
        self.assertTrue(msg["source_fresh"])
        self.assertIn("source_age_ms", msg)

    async def test_waiting_when_missing(self):
        server = await self.start_server()
        ws = await self.connect(server)
        msg = await self.recv(ws)
        self.assertEqual(msg["status"], "waiting")
        self.assertFalse(msg["source_fresh"])
        self.assertIsNone(msg["source_age_ms"])

    async def test_source_appears_mid_song(self):
        server = await self.start_server()
        ws = await self.connect(server)
        waiting = await self.recv(ws)
        self.assertEqual(waiting["status"], "waiting")

        write_json(self.path, valid_payload(current="appeared"))
        msg = await self.recv(ws, timeout=3)
        self.assertEqual(msg["current"], "appeared")
        self.assertTrue(msg["source_fresh"])

    async def test_disconnect_and_reconnect_delivers_current(self):
        write_json(self.path, valid_payload(current="current-line"))
        server = await self.start_server()
        ws1 = await self.connect(server)
        self.assertEqual((await self.recv(ws1))["current"], "current-line")
        await ws1.close()

        ws2 = await self.connect(server)
        self.clients.append(ws2)
        self.assertEqual((await self.recv(ws2))["current"], "current-line")

    async def test_restart_delivers_current_state(self):
        write_json(self.path, valid_payload(current="persisted"))
        server1 = await self.start_server()
        ws1 = await self.connect(server1)
        self.assertEqual((await self.recv(ws1))["current"], "persisted")
        await ws1.close()
        await server1.close()

        server2 = await self.start_server()
        ws2 = await self.connect(server2)
        msg = await self.recv(ws2)
        self.assertEqual(msg["current"], "persisted")
        self.assertTrue(msg["source_fresh"])

    async def test_recovery(self):
        write_json(self.path, valid_payload(current="first", sequence=0))
        server = await self.start_server()
        ws = await self.connect(server)
        first = await self.recv(ws)
        self.assertEqual(first["current"], "first")
        self.assertTrue(first["source_fresh"])

        self.path.unlink()

        deadline = time.monotonic() + 3
        stale = None
        while time.monotonic() < deadline:
            msg = await self.recv(ws)
            if msg["source_fresh"] is False:
                stale = msg
                break
        self.assertIsNotNone(stale, "expected a heartbeat reporting a stale source")

        write_json(self.path, valid_payload(current="second", sequence=1))
        deadline = time.monotonic() + 3
        fresh = None
        while time.monotonic() < deadline:
            msg = await self.recv(ws)
            if msg.get("current") == "second" and msg["source_fresh"]:
                fresh = msg
                break
        self.assertIsNotNone(fresh, "expected the new payload to be broadcast fresh")

    async def test_malformed_not_broadcast(self):
        write_json(self.path, valid_payload(current="stable", sequence=0))
        server = await self.start_server()
        ws = await self.connect(server)
        first = await self.recv(ws)
        self.assertEqual(first["current"], "stable")

        self.path.write_text("{not valid json", encoding="utf-8")
        await asyncio.sleep(0.15)

        self.assertEqual(server.last_valid["current"], "stable")

        while True:
            try:
                msg = json.loads(await asyncio.wait_for(ws.recv(), 0.05))
            except asyncio.TimeoutError:
                break
            self.assertEqual(msg["current"], "stable")

    async def test_bind_failure(self):
        sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        sock.bind(("127.0.0.1", 0))
        sock.listen(1)
        port = sock.getsockname()[1]
        try:
            with self.assertLogs("websocket_bridge", level="ERROR") as captured:
                code = await asyncio.wait_for(
                    main(["--host", "127.0.0.1", "--port", str(port)]), timeout=3
                )
        finally:
            sock.close()
        self.assertEqual(code, 1)
        self.assertTrue(any("bind" in line for line in captured.output))


if __name__ == "__main__":
    unittest.main()

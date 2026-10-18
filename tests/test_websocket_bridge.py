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

from websocket_bridge import BridgeServer, parse_args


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


def write_json(path, data):
    Path(path).write_text(json.dumps(data), encoding="utf-8")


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


class BridgeServerAsyncTest(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "broadcast.json"
        self.servers = []
        self.clients = []
        self._logger = logging.getLogger("websocket_bridge")
        self._old_level = self._logger.level
        self._old_propagate = self._logger.propagate
        self._logger.addHandler(logging.NullHandler())
        self._logger.propagate = False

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
        self._logger.setLevel(self._old_level)
        self._logger.propagate = self._old_propagate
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
        ws = await websockets.connect(
            f"ws://127.0.0.1:{server.port}", open_timeout=2
        )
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
        self.assertEqual(stale["current"], "first")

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
        server = BridgeServer(host="127.0.0.1", port=port, broadcast_file=self.path)
        try:
            with self.assertLogs("websocket_bridge", level="ERROR") as captured:
                code = await asyncio.wait_for(server.run(), timeout=3)
        finally:
            sock.close()
        self.assertEqual(code, 1)
        self.assertTrue(any("bind" in line for line in captured.output))


if __name__ == "__main__":
    unittest.main()

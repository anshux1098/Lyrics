import json
import os
import socket
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from udp_broadcaster import (
    MAX_PAYLOAD_BYTES,
    DEFAULT_DESTINATION,
    Publisher,
    encode_payload,
    is_broadcast_address,
    open_socket,
    parse_args,
    send_payload,
)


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


class PublisherTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "broadcast.json"
        self.clock = FakeClock(1000.0)

    def tearDown(self):
        self.tmp.cleanup()

    def make_publisher(self, stale_after=6.0, heartbeat=2.0):
        return Publisher(
            self.path,
            stale_after=stale_after,
            heartbeat_interval=heartbeat,
            poll_interval=0.1,
            wall_clock=self.clock,
        )

    def test_valid_change_is_sent_enriched(self):
        write_json(self.path, valid_payload(current="hello"), mtime=self.clock.now)
        publisher = self.make_publisher()
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["current"], "hello")
        self.assertTrue(payload["source_fresh"])
        self.assertEqual(payload["source_age_ms"], 0)

    def test_unchanged_waits_until_heartbeat(self):
        write_json(self.path, valid_payload(current="same"), mtime=self.clock.now)
        publisher = self.make_publisher(heartbeat=2.0)
        self.assertTrue(publisher.tick()[1])

        payload, should_send = publisher.tick()
        self.assertFalse(should_send)
        self.assertEqual(payload["current"], "same")

        self.clock.advance(1.9)
        self.assertFalse(publisher.tick()[1])

        self.clock.advance(0.2)
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["current"], "same")

    def test_changed_content_resends_immediately(self):
        write_json(self.path, valid_payload(current="one"), mtime=self.clock.now)
        publisher = self.make_publisher()
        publisher.tick()
        write_json(
            self.path, valid_payload(current="two", sequence=1), mtime=self.clock.now
        )
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["current"], "two")

    def test_stale_sends_blank_every_heartbeat(self):
        write_json(self.path, valid_payload(current="song"), mtime=self.clock.now)
        publisher = self.make_publisher(stale_after=6.0, heartbeat=2.0)
        self.assertTrue(publisher.tick()[1])

        self.clock.advance(6.5)
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["status"], "stale")
        self.assertFalse(payload["source_fresh"])
        self.assertEqual(payload["current"], "")
        self.assertEqual(payload["prev"], "")
        self.assertEqual(payload["next"], "")
        self.assertEqual(payload["artist"], "Artist")

        self.assertFalse(publisher.tick()[1])
        self.clock.advance(2.0)
        stale_again, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(stale_again["status"], "stale")

    def test_no_source_sends_waiting_payload(self):
        publisher = self.make_publisher()
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["status"], "waiting")
        self.assertFalse(payload["source_fresh"])
        self.assertEqual(payload["current"], "")

        self.assertFalse(publisher.tick()[1])
        self.clock.advance(2.0)
        self.assertTrue(publisher.tick()[1])

    def test_recovery_sends_fresh_even_when_identical(self):
        payload = valid_payload(current="song")
        write_json(self.path, payload, mtime=self.clock.now)
        publisher = self.make_publisher(stale_after=6.0)
        publisher.tick()

        self.clock.advance(6.5)
        self.assertEqual(publisher.tick()[0]["status"], "stale")

        write_json(self.path, payload, mtime=self.clock.now)
        recovered, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(recovered["current"], "song")
        self.assertTrue(recovered["source_fresh"])

    def test_malformed_is_never_sent_and_retains_last_valid(self):
        write_json(self.path, valid_payload(current="stable"), mtime=self.clock.now)
        publisher = self.make_publisher()
        publisher.tick()

        self.path.write_text("{not valid json", encoding="utf-8")
        payload, should_send = publisher.tick()
        self.assertFalse(should_send)
        self.assertEqual(payload["current"], "stable")
        self.assertEqual(publisher.last_valid["current"], "stable")

    def test_missing_file_after_valid_becomes_stale(self):
        write_json(self.path, valid_payload(current="song"), mtime=self.clock.now)
        publisher = self.make_publisher(stale_after=1.0)
        publisher.tick()

        self.path.unlink()
        self.clock.advance(1.5)
        payload, should_send = publisher.tick()
        self.assertTrue(should_send)
        self.assertEqual(payload["status"], "stale")
        self.assertEqual(payload["current"], "")

    def test_signature_committed_only_on_send(self):
        write_json(self.path, valid_payload(current="a"), mtime=self.clock.now)
        publisher = self.make_publisher()
        self.assertIsNone(publisher.last_sent_signature)
        self.assertIsNone(publisher.last_send_at)

        publisher.tick()
        self.assertIsNotNone(publisher.last_sent_signature)
        first_sent_at = publisher.last_send_at

        publisher.tick()  # quiet tick must not move the heartbeat clock
        self.assertEqual(publisher.last_send_at, first_sent_at)


class EncodingTest(unittest.TestCase):
    def test_encode_is_compact_utf8_without_escapes(self):
        data = encode_payload({"current": "Café 🎵"})
        self.assertIsInstance(data, bytes)
        self.assertIn("Café 🎵".encode("utf-8"), data)
        self.assertNotIn(b"\\u", data)
        self.assertNotIn(b", ", data)
        self.assertNotIn(b": ", data)

    def test_oversized_payload_is_skipped(self):
        big = valid_payload(current="x" * 5000)
        self.assertGreater(len(encode_payload(big)), MAX_PAYLOAD_BYTES)

        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(0.2)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            with self.assertLogs("udp_broadcaster", level="WARNING"):
                self.assertFalse(send_payload(sender, receiver.getsockname(), big))
            with self.assertRaises(socket.timeout):
                receiver.recvfrom(4096)
        finally:
            sender.close()
            receiver.close()

    def test_oversized_payload_is_never_truncated(self):
        big = valid_payload(current="x" * 5000)
        encoded = encode_payload(big)
        self.assertGreater(len(encoded), MAX_PAYLOAD_BYTES)
        self.assertEqual(json.loads(encoded.decode("utf-8"))["current"], "x" * 5000)


class LoopbackTest(unittest.TestCase):
    def test_send_payload_is_received(self):
        receiver = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        receiver.bind(("127.0.0.1", 0))
        receiver.settimeout(1.0)
        sender = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            self.assertTrue(
                send_payload(sender, receiver.getsockname(), valid_payload(current="hi"))
            )
            data, _addr = receiver.recvfrom(4096)
        finally:
            sender.close()
            receiver.close()
        self.assertEqual(json.loads(data.decode("utf-8"))["current"], "hi")


class BroadcastAddressTest(unittest.TestCase):
    def test_broadcast_addresses(self):
        self.assertTrue(is_broadcast_address(("255.255.255.255", 5005)))
        self.assertTrue(is_broadcast_address(("192.168.1.255", 5005)))
        self.assertFalse(is_broadcast_address(("192.168.1.10", 5005)))
        self.assertFalse(is_broadcast_address(("127.0.0.1", 5005)))

    def test_open_socket_enables_so_broadcast_for_broadcast_target(self):
        sock = open_socket(("255.255.255.255", 5005))
        try:
            self.assertEqual(
                sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST), 1
            )
        finally:
            sock.close()

    def test_open_socket_unicast_leaves_broadcast_off(self):
        sock = open_socket(("127.0.0.1", 5005))
        try:
            self.assertEqual(
                sock.getsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST), 0
            )
        finally:
            sock.close()


class ParseArgsTest(unittest.TestCase):
    def test_defaults(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            args = parse_args([])
        self.assertEqual(args.host, "255.255.255.255")
        self.assertEqual(args.host, DEFAULT_DESTINATION)
        self.assertEqual(args.port, 5005)
        self.assertAlmostEqual(args.poll_interval, 0.1)
        self.assertAlmostEqual(args.heartbeat, 2.0)
        self.assertAlmostEqual(args.stale_after, 6.0)

    def test_env_overrides_defaults(self):
        env = {
            "LYRICSH_UDP_HOST": "192.168.1.255",
            "LYRICSH_UDP_PORT": "6005",
            "LYRICSH_BROADCAST_FILE": r"C:\custom\b.json",
            "LYRICSH_UDP_POLL": "0.25",
            "LYRICSH_UDP_HEARTBEAT": "1.5",
            "LYRICSH_UDP_STALE_AFTER": "3.5",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.host, "192.168.1.255")
        self.assertEqual(args.port, 6005)
        self.assertEqual(args.broadcast_file, r"C:\custom\b.json")
        self.assertAlmostEqual(args.poll_interval, 0.25)
        self.assertAlmostEqual(args.heartbeat, 1.5)
        self.assertAlmostEqual(args.stale_after, 3.5)

    def test_invalid_env_numbers_fall_back(self):
        env = {
            "LYRICSH_UDP_PORT": "not-a-number",
            "LYRICSH_UDP_POLL": "abc",
            "LYRICSH_UDP_HEARTBEAT": "x",
            "LYRICSH_UDP_STALE_AFTER": "y",
        }
        with mock.patch.dict(os.environ, env, clear=True):
            args = parse_args([])
        self.assertEqual(args.port, 5005)
        self.assertAlmostEqual(args.poll_interval, 0.1)
        self.assertAlmostEqual(args.heartbeat, 2.0)
        self.assertAlmostEqual(args.stale_after, 6.0)

    def test_explicit_flags_win(self):
        args = parse_args(
            [
                "--host",
                "10.0.0.255",
                "--port",
                "7005",
                "--file",
                "somewhere.json",
                "--poll",
                "0.3",
                "--heartbeat",
                "1.0",
                "--stale-after",
                "9.0",
            ]
        )
        self.assertEqual(args.host, "10.0.0.255")
        self.assertEqual(args.port, 7005)
        self.assertEqual(args.broadcast_file, "somewhere.json")
        self.assertAlmostEqual(args.poll_interval, 0.3)
        self.assertAlmostEqual(args.heartbeat, 1.0)
        self.assertAlmostEqual(args.stale_after, 9.0)

    def test_destination_alias(self):
        args = parse_args(["--destination", "192.168.0.255"])
        self.assertEqual(args.host, "192.168.0.255")


if __name__ == "__main__":
    unittest.main()

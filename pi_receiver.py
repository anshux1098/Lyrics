#!/usr/bin/env python3
"""LyricSh Pi receiver.

Runs on a Raspberry Pi (or any SDL box). Receives lyric state over UDP from the
publisher, tracks freshness, and renders it fullscreen via pygame over HDMI.

The module is importable without pygame so the :class:`ReceiverState` machine
can be unit tested on machines that have no display. pygame is imported and
initialised lazily inside :func:`main`.

Deployment: the Pi does not need the repo checkout. Copy ``pi_receiver.py`` and
``lyricsh_state.py`` (the shared protocol module it imports) into the same
directory on the Pi and run ``python3 pi_receiver.py`` from there.

Usage: python3 pi_receiver.py [--host 0.0.0.0] [--port 5005]
Requires: sudo apt install python3-pygame
"""

from __future__ import annotations

import argparse
import json
import os
import socket
import sys
import time
from typing import Optional, Tuple

from lyricsh_state import (
    STATUS_OK,
    STATUS_STALE,
    STATUS_WAITING,
    validate_payload,
)

DEFAULT_HOST = "0.0.0.0"
DEFAULT_PORT = 5005
DEFAULT_STALE_AFTER = 6.0
FPS = 30

WHITE = (255, 255, 255)
DIM = (100, 100, 100)
BLACK = (0, 0, 0)
GOLD = (212, 175, 55)
STATUS_COLOR = (60, 60, 60)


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
    """Parse command-line arguments with environment-variable defaults."""
    parser = argparse.ArgumentParser(
        prog="pi_receiver",
        description="Receive and display LyricSh lyrics over UDP.",
    )
    parser.add_argument(
        "--host",
        default=None,
        help="Interface to bind (default 0.0.0.0).",
    )
    parser.add_argument(
        "--port",
        type=int,
        default=None,
        help="UDP port to listen on (default 5005).",
    )
    parser.add_argument(
        "--stale-after",
        type=float,
        default=None,
        help="Seconds without a packet before going stale (default 6.0).",
    )
    parser.add_argument(
        "--log-level",
        default="INFO",
        help="Logging level (default INFO).",
    )

    args = parser.parse_args(argv)

    if args.host is None:
        args.host = os.environ.get("LYRICSH_UDP_HOST") or DEFAULT_HOST
    if args.port is None:
        args.port = _env_int("LYRICSH_UDP_PORT", DEFAULT_PORT)
    if args.stale_after is None:
        args.stale_after = _env_float("LYRICSH_STALE_AFTER", DEFAULT_STALE_AFTER)

    return args


class ReceiverState:
    """Tracks the latest valid UDP payload and its freshness.

    Pure and synchronous so it can be driven deterministically from tests with
    fake clocks. Malformed packets are ignored and never replace a previously
    valid payload.
    """

    def __init__(self, *, stale_after: float = DEFAULT_STALE_AFTER) -> None:
        self.stale_after = stale_after
        self.last_valid: Optional[dict] = None
        self.last_packet_at: Optional[float] = None
        self._fresh = False

    @property
    def source_fresh(self) -> bool:
        return self._fresh

    @property
    def status(self) -> str:
        if self.last_valid is None:
            return STATUS_WAITING
        if not self._fresh:
            return STATUS_STALE
        return self.last_valid.get("status") or STATUS_OK

    def apply(self, payload: object, now: float) -> bool:
        """Validate/normalise ``payload`` and record it.

        Returns ``True`` when the payload was accepted. Malformed payloads are
        ignored, leaving any previously valid state untouched.
        """
        result = validate_payload(payload)
        if not result.ok:
            return False
        self.last_valid = result.payload
        self.last_packet_at = now
        self._fresh = True
        return True

    def tick(self, now: float) -> str:
        """Recompute freshness at ``now`` and return the current status."""
        if self.last_valid is None or self.last_packet_at is None:
            self._fresh = False
            return STATUS_WAITING
        age = max(0.0, now - self.last_packet_at)
        self._fresh = age <= self.stale_after
        return self.status

    def display(self) -> dict:
        """Return the render-ready view, never exposing stale lyrics."""
        if self.last_valid is None:
            return {
                "status": STATUS_WAITING,
                "prev": "",
                "current": "",
                "next": "",
                "artist": "",
                "title": "",
                "paused": False,
            }

        if not self._fresh:
            return {
                "status": STATUS_STALE,
                "prev": "",
                "current": "",
                "next": "",
                "artist": self.last_valid.get("artist", ""),
                "title": self.last_valid.get("title", ""),
                "paused": False,
            }

        return {
            "status": self.status,
            "prev": self.last_valid.get("prev", ""),
            "current": self.last_valid.get("current", ""),
            "next": self.last_valid.get("next", ""),
            "artist": self.last_valid.get("artist", ""),
            "title": self.last_valid.get("title", ""),
            "paused": self.last_valid.get("state", 1) == 2,
        }


class Renderer:
    """Thin pygame wrapper created once pygame is available."""

    def __init__(self, pygame) -> None:
        self.pygame = pygame
        info = pygame.display.Info()
        self.width = info.current_w
        self.height = info.current_h
        self.screen = pygame.display.set_mode(
            (self.width, self.height), pygame.FULLSCREEN
        )
        pygame.display.set_caption("LyricSh")
        self.clock = pygame.time.Clock()

        try:
            self.font_current = pygame.font.SysFont(
                "dejavusans", self.height // 12, bold=True
            )
            self.font_other = pygame.font.SysFont("dejavusans", self.height // 22)
            self.font_status = pygame.font.SysFont("dejavusans", self.height // 40)
        except Exception:
            self.font_current = pygame.font.Font(None, self.height // 12)
            self.font_other = pygame.font.Font(None, self.height // 22)
            self.font_status = pygame.font.Font(None, self.height // 40)

    def render_text_centered(self, text, font, color, y_center) -> None:
        if not text:
            return
        text_surface = font.render(text, True, color)
        text_rect = text_surface.get_rect(center=(self.width // 2, y_center))
        self.screen.blit(text_surface, text_rect)

    def draw(self, display: dict) -> None:
        self.screen.fill(BLACK)

        self.render_text_centered(
            display.get("prev", ""), self.font_other, DIM, self.height * 0.38
        )
        current = display.get("current", "")
        if current:
            self.render_text_centered(
                current, self.font_current, WHITE, self.height * 0.50
            )
        self.render_text_centered(
            display.get("next", ""), self.font_other, DIM, self.height * 0.62
        )

        status = self._status_text(display)
        if status:
            surface = self.font_status.render(status, True, STATUS_COLOR)
            rect = surface.get_rect(center=(self.width // 2, self.height - 40))
            self.screen.blit(surface, rect)

    def _status_text(self, display: dict) -> str:
        artist = display.get("artist", "")
        title = display.get("title", "")
        status = display.get("status", "")
        if not artist and not title:
            if status == STATUS_STALE:
                return "Connection lost"
            if status == STATUS_WAITING:
                return "Waiting for lyrics..."
            return ""
        text = f"{artist} — {title}"
        if display.get("paused"):
            text += "  ⏸"
        return text

    def events(self) -> bool:
        """Handle events; return False when the user asks to quit."""
        for event in self.pygame.event.get():
            if event.type == self.pygame.QUIT:
                return False
            if event.type == self.pygame.KEYDOWN:
                if event.key == self.pygame.K_ESCAPE:
                    return False
        return True


def main(argv=None) -> int:
    """Bind the UDP socket and render until Escape/quit."""
    try:
        import pygame
    except ImportError:
        print("ERROR: pygame not installed. Run: sudo apt install python3-pygame")
        return 1

    args = parse_args(argv)
    pygame.init()
    renderer = Renderer(pygame)
    state = ReceiverState(stale_after=args.stale_after)

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    sock.bind((args.host, args.port))
    sock.setblocking(False)

    print(f"[LyricSh Pi] Listening on UDP port {args.port}")
    print(f"[LyricSh Pi] Display: {renderer.width}x{renderer.height}")

    running = True
    try:
        while running:
            running = renderer.events()

            try:
                while True:
                    data, _addr = sock.recvfrom(4096)
                    try:
                        payload = json.loads(data.decode("utf-8"))
                    except (json.JSONDecodeError, UnicodeDecodeError):
                        continue
                    state.apply(payload, time.monotonic())
            except BlockingIOError:
                pass

            state.tick(time.monotonic())
            renderer.draw(state.display())
            pygame.display.flip()
            renderer.clock.tick(FPS)
    except KeyboardInterrupt:
        pass
    finally:
        sock.close()
        pygame.quit()
    return 0


if __name__ == "__main__":
    sys.exit(main())

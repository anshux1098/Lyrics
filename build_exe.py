"""Single-file portable executable builder for MinimalLyrics.

Packages ``lyricsh_standalone.py``, ``lyricsh_normalizer.py``, and
``lyricsh_state.py`` into a single portable ``dist/MinimalLyrics.exe`` using
PyInstaller (no Rainmeter or Python installation required on the target PC).

Usage:
  python build_exe.py              # Build dist/MinimalLyrics.exe (GUI overlay default)
  python build_exe.py --console    # Build with console window enabled (for --tui)
"""

from __future__ import annotations

import argparse
import shutil
import subprocess
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent
ENTRYPOINT = REPO_ROOT / "lyricsh_standalone.py"


def build_command(*, console: bool = False, name: str = "MinimalLyrics") -> list[str]:
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--onefile",
        "--name",
        name,
        "--hidden-import",
        "lyricsh_normalizer",
        "--hidden-import",
        "lyricsh_state",
    ]
    if not console:
        cmd.append("--windowed")
    cmd.append(str(ENTRYPOINT))
    return cmd


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Build portable MinimalLyrics.exe")
    parser.add_argument(
        "--console",
        action="store_true",
        help="Keep console attached (useful if running MinimalLyrics.exe --tui)",
    )
    parser.add_argument(
        "--name",
        default="MinimalLyrics",
        help="Output executable base name (default: MinimalLyrics)",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the PyInstaller command without executing it",
    )
    args = parser.parse_args(argv)

    cmd = build_command(console=args.console, name=args.name)
    if args.dry_run:
        print(" ".join(cmd))
        return 0

    if shutil.which("pyinstaller") is None:
        check = subprocess.run(
            [sys.executable, "-m", "PyInstaller", "--version"],
            capture_output=True,
            text=True,
        )
        if check.returncode != 0:
            print(
                "PyInstaller is not installed in this environment.\n"
                f"Install it with: {sys.executable} -m pip install pyinstaller",
                file=sys.stderr,
            )
            return 1

    res = subprocess.run(cmd, cwd=str(REPO_ROOT))
    return res.returncode


if __name__ == "__main__":
    raise SystemExit(main())

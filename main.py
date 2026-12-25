"""SkyCull entry point (used for both source execution and PyInstaller builds)."""

from __future__ import annotations

import sys

from skycull.app import run


if __name__ == "__main__":
    raise SystemExit(run(sys.argv))

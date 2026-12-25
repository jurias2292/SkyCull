"""Portable ./data/ directory resolution for both source and frozen PyInstaller runs."""

from __future__ import annotations

import sys
from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True, slots=True)
class AppPaths:
    """Resolved runtime paths strictly rooted under ./data/."""

    root_dir: Path
    data_dir: Path
    db_path: Path
    profiles_dir: Path
    presets_dir: Path
    logs_dir: Path
    cache_dir: Path
    log_file: Path

    def ensure_directories(self) -> None:
        """Create all required portable runtime directories if missing."""
        for directory in (
            self.data_dir,
            self.profiles_dir,
            self.presets_dir,
            self.logs_dir,
            self.cache_dir,
        ):
            directory.mkdir(parents=True, exist_ok=True)


def get_app_root() -> Path:
    """Return the application root directory.

    - Frozen (PyInstaller): directory containing ``sys.executable``.
    - Running from source: project root directory containing ``main.py``.
    """
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parents[2]


def get_asset_path(filename: str) -> Path:
    """Resolve a bundled asset path (e.g. ``skycull_icon.ico``) for frozen and source runs."""
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            bundled = Path(meipass) / "assets" / filename
            if bundled.exists():
                return bundled
    return get_app_root() / "assets" / filename


def resolve_app_paths(base_dir: Path | None = None, create: bool = True) -> AppPaths:
    """Resolve all portable runtime paths relative to ``base_dir`` (or app root)."""
    root = Path(base_dir).resolve() if base_dir is not None else get_app_root()
    data_dir = root / "data"
    profiles_dir = data_dir / "profiles"
    presets_dir = data_dir / "presets"
    logs_dir = data_dir / "logs"
    cache_dir = data_dir / "cache"

    paths = AppPaths(
        root_dir=root,
        data_dir=data_dir,
        db_path=data_dir / "skycull.db",
        profiles_dir=profiles_dir,
        presets_dir=presets_dir,
        logs_dir=logs_dir,
        cache_dir=cache_dir,
        log_file=logs_dir / "skycull.log",
    )
    if create:
        paths.ensure_directories()
    return paths

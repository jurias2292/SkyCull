"""Tests for portable ./data/ path resolution across source and frozen PyInstaller modes."""

from __future__ import annotations

import sys
from pathlib import Path

from skycull.utils.paths import get_app_root, resolve_app_paths


def test_source_root_contains_main_py() -> None:
    root = get_app_root()
    assert (root / "main.py").exists()


def test_resolve_app_paths_creates_portable_subdirectories(tmp_path: Path) -> None:
    paths = resolve_app_paths(base_dir=tmp_path, create=True)
    assert paths.data_dir == tmp_path.resolve() / "data"
    assert paths.db_path == paths.data_dir / "skycull.db"
    assert paths.profiles_dir.is_dir()
    assert paths.logs_dir.is_dir()
    assert paths.cache_dir.is_dir()


def test_frozen_mode_resolves_relative_to_executable(monkeypatch, tmp_path: Path) -> None:
    fake_exe = tmp_path / "dist" / "SkyCull.exe"
    fake_exe.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(sys, "frozen", True, raising=False)
    monkeypatch.setattr(sys, "executable", str(fake_exe))

    assert get_app_root() == fake_exe.parent.resolve()

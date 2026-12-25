"""PyInstaller runtime hook ensuring frozen _internal, shiboken6, and PySide6 DLL directories are registered."""

from __future__ import annotations

import os
import sys
from pathlib import Path

if sys.platform == "win32" and getattr(sys, "frozen", False):
    meipass = Path(getattr(sys, "_MEIPASS", Path(sys.executable).resolve().parent))
    dll_dirs = [
        meipass,
        meipass / "shiboken6",
        meipass / "PySide6",
        Path(sys.executable).resolve().parent,
    ]
    existing_path = os.environ.get("PATH", "")
    path_prefix = []
    for folder in dll_dirs:
        if folder.is_dir():
            folder_str = str(folder.resolve())
            try:
                os.add_dll_directory(folder_str)
            except OSError:
                pass
            path_prefix.append(folder_str)
    if path_prefix:
        os.environ["PATH"] = os.pathsep.join(path_prefix) + os.pathsep + existing_path

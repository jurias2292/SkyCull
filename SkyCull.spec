# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller specification for SkyCull (standalone offline Windows 11 onedir build)."""

from pathlib import Path
import sys

from PyInstaller.utils.hooks import (
    collect_all,
    collect_data_files,
    collect_submodules,
    copy_metadata,
)

datas = [
    ("assets", "assets"),
]
binaries = []
hiddenimports = [
    "sep",
    "sqlite3",
    "pydoc",
    "astropy.io.fits",
    "astropy.io.fits.hdu",
    "astropy.io.fits.hdu.compressed",
    "astropy.utils.data",
    "astropy.config",
    "pyqtgraph",
    "pyqtgraph.graphicsItems",
    "pyqtgraph.graphicsItems.PlotItem",
    "pyqtgraph.graphicsItems.ScatterPlotItem",
    "pyqtgraph.widgets.PlotWidget",
    "PySide6.QtCore",
    "PySide6.QtGui",
    "PySide6.QtWidgets",
    "PySide6.QtSvg",
    "PySide6.QtOpenGL",
    "PySide6.QtOpenGLWidgets",
]

# Explicitly collect pyqtgraph runtime modules, datas, and binaries (skipping examples)
pg_datas, pg_bins, pg_hidden = collect_all("pyqtgraph")
datas += [d for d in pg_datas if "examples" not in str(d[0]).lower()]
binaries += pg_bins
hiddenimports += [h for h in pg_hidden if ".examples" not in h and ".opengl" not in h]

# Explicitly collect shiboken6 and PySide6 binaries, datas, and hiddenimports
shib_datas, shib_bins, shib_hidden = collect_all("shiboken6")
datas += shib_datas
binaries += shib_bins
hiddenimports += shib_hidden

# Collect PySide6 while skipping massive unused modules (WebEngine/3D/Multimedia/Qml/Charts)
_PYSIDE_SKIP_TOKENS = (
    "QtWebEngine",
    "Qt3D",
    "QtMultimedia",
    "QtQuick",
    "QtQml",
    "QtCharts",
    "QtDataVisualization",
    "QtGraphs",
    "QtPdf",
    "QtSpatialAudio",
    "QtTextToSpeech",
    "QtPositioning",
    "QtLocation",
    "QtSensors",
    "QtSerialPort",
    "QtBluetooth",
    "QtNfc",
    "QtRemoteObjects",
    "QtScxml",
    "QtStateMachine",
    "QtVirtualKeyboard",
    "QtWebChannel",
    "QtWebSockets",
    "QtHttpServer",
    "QtGrpc",
    "QtProtobuf",
)
pyside_datas, pyside_bins, pyside_hidden = collect_all("PySide6")
datas += [d for d in pyside_datas if not any(tok in str(d[0]) for tok in _PYSIDE_SKIP_TOKENS)]
binaries += [b for b in pyside_bins if not any(tok in str(b[0]) for tok in _PYSIDE_SKIP_TOKENS)]
hiddenimports += [h for h in pyside_hidden if not any(tok in h for tok in _PYSIDE_SKIP_TOKENS)]

# Explicitly bundle Conda/Anaconda Library\bin shiboken6, pyside6, and Qt6 DLLs into
# both package subdirectories (shiboken6/, PySide6/) and _internal root (.) so
# PySide6._setupQtDirectories() always resolves Shiboken.pyd & Qt plugins offline.
prefix = Path(sys.prefix)
conda_bin_dirs = [
    p
    for p in (
        prefix / "Library" / "bin",
        prefix / "Library" / "lib" / "qt6" / "bin",
    )
    if p.is_dir()
]
_QT_CORE_DLL_GLOBS = (
    "Qt6Core.dll",
    "Qt6Gui.dll",
    "Qt6Widgets.dll",
    "Qt6Svg.dll",
    "Qt6Network.dll",
    "Qt6OpenGL.dll",
    "Qt6OpenGLWidgets.dll",
    "Qt6PrintSupport.dll",
    "Qt6DBus.dll",
)
seen_bin_pairs = set()
for bin_dir in conda_bin_dirs:
    for dll in bin_dir.glob("shiboken6*.dll"):
        for dest in ("shiboken6", "."):
            key = (dll.name.lower(), dest)
            if key not in seen_bin_pairs:
                seen_bin_pairs.add(key)
                binaries.append((str(dll), dest))
    for dll in bin_dir.glob("pyside6*.dll"):
        if "qml" in dll.name.lower():
            continue
        for dest in ("PySide6", "."):
            key = (dll.name.lower(), dest)
            if key not in seen_bin_pairs:
                seen_bin_pairs.add(key)
                binaries.append((str(dll), dest))
    for pattern in _QT_CORE_DLL_GLOBS:
        for dll in bin_dir.glob(pattern):
            for dest in ("PySide6", "."):
                key = (dll.name.lower(), dest)
                if key not in seen_bin_pairs:
                    seen_bin_pairs.add(key)
                    binaries.append((str(dll), dest))

# Package metadata required at runtime by astropy / pyqtgraph / sep
for pkg in ("astropy", "pyqtgraph", "sep", "numpy"):
    try:
        datas += copy_metadata(pkg)
    except Exception:
        pass

# Bundle astropy FITS/config data files
datas += collect_data_files(
    "astropy",
    includes=["*.cfg", "CITATION", "config/*", "io/fits/**/*", "utils/iers/data/*"],
)
hiddenimports += collect_submodules("astropy.io.fits")

extra_pathex = [".", *(str(p) for p in conda_bin_dirs)]

excludes = [
    # Heavy optional/Anaconda packages not used by SkyCull offline runtime
    "matplotlib",
    "tkinter",
    "scipy",
    "skimage",
    "sklearn",
    "dask",
    "distributed",
    "bokeh",
    "panel",
    "holoviews",
    "hvplot",
    "plotly",
    "pyviz_comms",
    "xarray",
    "numba",
    "llvmlite",
    "h5py",
    "tables",
    "pyarrow",
    "pandas",
    "sympy",
    "mpmath",
    "IPython",
    "ipykernel",
    "jupyter",
    "jupyter_core",
    "jupyter_client",
    "notebook",
    "nbformat",
    "nbconvert",
    "tornado",
    "zmq",
    "sphinx",
    "docutils",
    "sqlalchemy",
    "lxml",
    "bs4",
    "cv2",
    "torch",
    "tensorflow",
    "PyQt5",
    "PyQt6",
    "PySide2",
    "pytest",
    "botocore",
    "boto3",
    "requests",
    "urllib3",
    "cryptography",
    "OpenGL",
    "PIL",
]

a = Analysis(
    ["main.py"],
    pathex=extra_pathex,
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=["packaging/pyi_rth_skycull_dlls.py"],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

pyz = PYZ(a.pure)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name="SkyCull",
    icon="assets/skycull_icon.ico",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name="SkyCull",
)

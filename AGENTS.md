# AGENTS.md — SkyCull Project Specification & Engineering Guide

## 1. Project Overview
**SkyCull** is a standalone, offline-capable Windows 11 desktop application for astrophotography FITS sub-exposure inspection, culling, batch renaming, flat frame organizing, and multi-night session tracking.

## 2. Tech Stack & Runtime Constraints
- **Language:** Python 3.11+
- **GUI Framework:** `PySide6` (ImPPG-inspired dark mode with custom QSS styling)
- **Plotting:** `pyqtgraph` (interactive scatter plots & histograms)
- **Astronomy & Image Analysis:** `astropy` (FITS header/data I/O), `sep` (Source Extractor for star detection, FWHM/HFR, background RMS, eccentricity, and faint-cloud metrics), `numpy`
- **Database:** Standard library `sqlite3` (no heavy ORMs)
- **Testing:** `pytest` using local `./test_samples/` fixtures only

## 3. Portability, Offline & Data Rules
- **100% Offline:** Never require internet access or external cloud services at runtime.
- **Portable `./data/` Root:**
  - When frozen via PyInstaller (`sys.frozen == True`), resolve `./data/` relative to `Path(sys.executable).resolve().parent`.
  - When running from source, resolve `./data/` relative to the repository root (`main.py` directory).
  - Never hardcode user-specific paths (e.g., `C:\Users\...`).
- **Runtime Storage Layout:**
  - `./data/skycull.db` — SQLite session, frame metrics & session goals database (schema v7)
  - `./data/profiles/*.json` — N.I.N.A.-style free-text equipment profiles
  - `./data/presets/*.json` — Named culling threshold presets
  - `./data/logs/skycull.log` — Rotating application log & export manifests
  - `./data/cache/` — Optional local thumbnail/preview cache
- **Database Migrations:**
  - Track schema versions using `PRAGMA user_version` alongside an audit `schema_migrations` table.
  - Every schema change must be an additive, idempotent migration step in `skycull/db/schema.py` so existing `./data/skycull.db` files upgrade safely without losing session history.

## 4. Non-Destructive File Handling Rules
- **Never delete original raw FITS files.**
- Default all batch rename and flat-organizing operations to **Copy** mode.
- Moving files requires explicit user selection and a clear confirmation dialog.
- Always provide a **Dry-Run Preview** before executing batch rename or flat-organizing operations.
- Keep an offline **About / Terms Dialog** clearly stating that the user is responsible for verifying backups before moving or renaming files.
- Use `./test_samples/` for automated tests and manual verification; never touch external archival drives during development or testing.

## 5. Directory Structure
```text
SkyCull/
├── AGENTS.md                   # Project specification and engineering conventions
├── main.py                     # Thin application entry point (PyInstaller target)
├── SkyCull.spec                # PyInstaller Windows onedir packaging specification
├── build_windows.ps1           # PowerShell build script for dist/SkyCull/SkyCull.exe
├── build_windows.bat           # Windows cmd wrapper for build_windows.ps1
├── pyproject.toml              # Project metadata and pytest configuration
├── requirements.txt            # Runtime & development dependencies
├── skycull/
│   ├── __init__.py             # App name & version constants
│   ├── app.py                  # QApplication bootstrap, theme setup, DB init
│   ├── core/                   # Domain models, FITS I/O, SEP analyzer, calibration matcher (Flats/Darks/Bias), exporter, XISF writer, multi-core QThread workers
│   │   ├── models.py
│   │   ├── fits_parser.py
│   │   ├── analyzer.py
│   │   ├── flat_matcher.py
│   │   ├── exporter.py
│   │   ├── xisf_writer.py
│   │   └── worker.py
│   ├── db/                     # SQLite database initialization & migrations (v7)
│   │   ├── database.py
│   │   └── schema.py
│   ├── ui/                     # PySide6 dark-mode UI
│   │   ├── theme.py
│   │   ├── main_window.py
│   │   ├── dialogs/
│   │   │   ├── about_dialog.py
│   │   │   ├── equipment_profile_dialog.py
│   │   │   ├── session_browser_dialog.py
│   │   │   └── session_goals_dialog.py
│   │   └── panels/
│   │       ├── left_intake.py
│   │       ├── center_inspector.py
│   │       ├── right_export.py
│   │       └── bottom_filmstrip.py
│   └── utils/                  # Portable paths, logging, equipment profiles, threshold presets
│       ├── paths.py
│       ├── logging_setup.py
│       ├── profiles.py
│       └── presets.py
├── test_samples/               # Local FITS test fixtures (never archival drives)
└── tests/                      # pytest test suite
```

## 6. UI Layout Contract (ImPPG-Style Three-Column Dark Mode)
1. **Top Menu Bar**: `File` (Origin Folder, Origin Files, Destination Folder, Export CSV, Exit), `Equipment Profiles` (Add, Edit, Manage saved profiles), `Session` (Scan, Browse Saved Sessions), and `Help` (About & Disclaimer).
2. **Left Column (`LeftIntakePanel`)**: Compact **Equipment Profile** dropdown + Add New/Edit popup (`EquipmentProfileDialog`) at the top (#1), four independent Origin rows (**Lights** + optional **Flats**, **Darks**, and **Bias**, each supporting both `Browse Folder...` and multi-file `Browse Files...` with `Clear` `×` buttons) alongside **Scan & Analyze Session** and **Reset** (#2), multi-night session grouping + Saved Session Browser + Session Goals (#3), and Auto & Manual rejection threshold sliders with named presets (`./data/presets/`) and plain-English `?` help tooltips (#4).
3. **Center Column (`CenterInspectorPanel`)**: Stretched FITS image preview canvas (pan/zoom, auto-stretch), live frame quality readout (Target, Filter, Exposure, Gain/Offset, Temp, Date/Time, Night, Star Count, Median, RMS/Background, FWHM/HFR, Eccentricity, Faint-Cloud score, `Peak Grad (σ)`, Pass/Reject status & alert banner), and interactive `pyqtgraph` **Median vs. Star Count** scatter plot (click to select frame; color-coded accepted vs. rejected).
4. **Right Column (`RightExportPanel`)**: Batch rename pattern builder (`target`, `filter`, `exptime`, `date`, `seq`), **Calibration Frame Organizer** (`FLAT`, `DARK`, `BIAS` into destination subfolders with optional pure-Python **XISF 1.0** `.xisf` export conversion and graceful zero-frame no-op), live `Source → Destination` dry-run table, one-click CSV export and unified **Copy Summary** button, and **Destination Folder + Start** block at the bottom with background `TransferWorker` progress bar and Copy/Move confirmation.
5. **Bottom Strip (`BottomFilmstripPanel`)**: Horizontal scrollable thumbnail/status strip with stretched miniatures cached in `./data/cache/thumbs/`, `Object · Filter` fallback text, and Accept/Reject badges; clicking a frame synchronizes Center preview, metrics readout, and scatter plot highlight.

## 7. Milestone Roadmap
- **Milestone 1 (Done — Scaffold):** Directory structure, `AGENTS.md`, portable `./data/` & SQLite migration bootstrap (`./data/skycull.db`), N.I.N.A.-style profile JSON storage, dark-mode PySide6 three-column layout + filmstrip + About/Terms dialog, and smoke/unit tests.
- **Milestone 2 (Done — FITS Analysis Engine & UI Wiring):** Safe `astropy` FITS header/image parser (mono, 2D Bayer superpixel luminance, 3D RGB, noon-cutoff local night grouping), STF auto-stretch preview canvas (pan/zoom), `sep` star detection & relative faint-cloud metric, Auto (MAD/IQR) vs. Manual thresholds, `QThread` background worker with progress/cancellation, and SQLite v2 session/night/frame persistence.
- **Milestone 3 (Done — Batch Rename, Flat Organizer & Export Pipelines):** Collision-safe Copy/Move batch rename engine with customizable tokens and manifest logging (`skycull/core/exporter.py`), automated Flat organizer with graceful zero-flat no-op, dual-section CSV export (all frames + session night summaries), AstroBin/social integration formatters, live `Source → Destination` dry-run preview table in `RightExportPanel`, and unit/UI tests.
- **Milestone 4 (Done — Session Browser, Threshold Presets & PyInstaller Packaging):** Saved multi-night Session Browser & instant SQLite reloader (`SessionBrowserDialog` with session deletion), named JSON threshold presets in `./data/presets/` (`ThresholdPresetStore`), per-`(target, filter, exposure)` Auto grouping & `bg_peak_sigma` obstruction/beam detection (schema v3 + live inspector `Peak Grad (σ)` & alert banner), and standalone Windows 11 `onedir` packaging (`SkyCull.spec`, `build_windows.ps1`, `build_windows.bat` → `dist/SkyCull/SkyCull.exe`).
- **Milestone 6 & v1.0.0 Polish (Done — QoL, Manual Stretch, Session Goals, 4-Row Intake & Branding):** Keep original filenames default + `Preview File Mapping` tooltip, vertical-to-horizontal filmstrip wheel scrolling, automatic `Destination/{Lights,Flats,Bias,Darks}` sorting with Accepted/All/Rejected include options, tri-state preview stretch (`Auto-Stretch (STF)` on → STF, off → raw linear unstretched, manual sliders → live custom `Shadows / Midtones / Highlights`), dedicated `SessionGoalsDialog` horizontal progress bar chart persisted in SQLite (`session_goals`, schema v4), target-based threshold presets (`Best Frames (Strict)`, `Galaxies (Core & Star-Shape Safe)`), four independent Origin rows (`Lights`, `Flats`, `Darks`, `Bias`) with `Reset` button (non-destructive), high-contrast golden-yellow progress bar + red Cancel button, `Accepted on YYYY-MM-DD` status in `Help → About`, bundled multi-size Cygnus app icon (`assets/skycull_icon.ico`), and automatic `dist/SkyCull/data/` backup/restore in `build_windows.ps1` so user profiles, custom presets, sessions, and goals are never wiped across updates.

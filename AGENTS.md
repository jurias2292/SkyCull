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
- **100% Offline Core Runtime:** All FITS/XISF inspection, analysis, culling, renaming, calibration matching, and SQLite storage work 100% offline. The optional one-way GitHub update checker (`skycull/utils/updater.py`) only runs when explicitly triggered by the user (or via an unchecked-by-default startup toggle), fetches only the public `version.json` manifest with zero telemetry/user data, and fails silently when offline.
- **Release & Version Sync Rule (Mandatory):** Whenever a release-ready change is completed, ALWAYS bump **both** the internal app version constant (`APP_VERSION` in `skycull/__init__.py` and `version` in `pyproject.toml`) **and** the repository root `version.json` (`version`, `release_date`, and `notes`) so the built app and the update manifest stay in sync.
- **Portable `./data/` Root:**
  - When frozen via PyInstaller (`sys.frozen == True`), resolve `./data/` relative to `Path(sys.executable).resolve().parent`.
  - When running from source, resolve `./data/` relative to the repository root (`main.py` directory).
  - Never hardcode user-specific paths (e.g., `C:\Users\...`).
- **Runtime Storage Layout:**
  - `./data/skycull.db` — SQLite session, frame metrics & session goals database (schema v11)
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
├── version.json                # Public one-way update manifest (version, release_date, download_url, notes)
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
│   ├── db/                     # SQLite database initialization & migrations (v11)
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
│   └── utils/                  # Portable paths, logging, equipment profiles, threshold presets, update checker, native OS dialogs
│       ├── paths.py
│       ├── logging_setup.py
│       ├── profiles.py
│       ├── presets.py
│       ├── updater.py
│       └── native_dialogs.py
├── test_samples/               # Local FITS test fixtures (never archival drives)
└── tests/                      # pytest test suite
```

## 6. UI Layout Contract (Guided 4-Step Three-Column Dark Mode)
1. **Top Menu Bar & Utility Bar**: Menu bar (`File`, `Equipment Profiles`, `Session`, `Help`) plus a compact top navigation bar displaying the 4-step pipeline indicator (`1. Load Frames → 2. Auto-Filter → 3. Review → 4. Export`) alongside lightweight secondary tools: active **Rig / Equipment Profile** dropdown (defaulting to `Default Rig`), **Sessions** history browser button, **Target Progress** button, and **Settings / About & Updates** shortcut.
2. **Left Column (`LeftIntakePanel` — Steps 1 & 2)**:
   - **1. Load Frames**: Unified drag-and-drop + `+ Add ▾` (`Add Folder...` / `Add Files...`) **Multi-Source Staging Queue** for Lights (appends & deduplicates paths across multiple nights/folders with expandable file preview and per-entry removal), a collapsible drawer for optional calibration frames (**Flats**, **Darks**, **Bias** + unified `Auto-match Calibration Frames`), **`Scan Frames`** + **`Reset`**, and **`Append to Current Session`**.
   - **2. Auto-Filter**: Named presets (`Balanced`, `Best Frames (Strict)`, etc.), Auto-Filter & Sensitivity controls, Sky Drift Compensation, primary Star Count / Faint-Cloud sliders, and a collapsible **`Advanced`** drawer keeping technical controls (e.g., `bg_peak_sigma`, manual Median/FWHM/Eccentricity sliders) tidy and beginner-friendly.
   - Compact collapsible **Target Progress** / Session card at the bottom.
3. **Center Column (`CenterInspectorPanel` — Step 3: Review)**: Stretched FITS image preview canvas (pan/zoom, tri-state Auto-Stretch / Linear / Manual sliders), live frame quality readout with `Use as Cutoff` buttons, and interactive `pyqtgraph` **Median vs. Star Count** scatter plot.
4. **Right Column (`RightExportPanel` — Step 4: Export)**: Batch rename pattern builder (`Keep original filenames` default + `{telescope}`), **Calibration Frame Organizer** (`FLAT`, `DARK`, `BIAS` with optional `.xisf` conversion), live `Source → Destination` dry-run table, CSV export & unified **Copy Summary** with an inline **Active Rig** selector/editor, and **Destination Folder + Start + Open Destination Folder** at the bottom.
5. **Bottom Strip (`BottomFilmstripPanel` — Step 3: Review Carousel)**: Horizontal scrollable thumbnail/status strip with stretched miniatures cached in `./data/cache/thumbs/`, `Object · Filter` fallback text, Accept/Reject badges, and plain-English yellow **rejection-reason banners** next to `REJECT` (e.g. `Obstruction`, `Light Clouds`, `Elongated Stars`, `Bloated Stars`, `Extreme Gradient`, or `Obstruction +1` with full reason tooltip).

## 7. Milestone Roadmap
- **Milestone 1 (Done — Scaffold):** Directory structure, `AGENTS.md`, portable `./data/` & SQLite migration bootstrap (`./data/skycull.db`), N.I.N.A.-style profile JSON storage, dark-mode PySide6 three-column layout + filmstrip + About/Terms dialog, and smoke/unit tests.
- **Milestone 2 (Done — FITS Analysis Engine & UI Wiring):** Safe `astropy` FITS header/image parser (mono, 2D Bayer superpixel luminance, 3D RGB, noon-cutoff local night grouping), STF auto-stretch preview canvas (pan/zoom), `sep` star detection & relative faint-cloud metric, Auto (MAD/IQR) vs. Manual thresholds, `QThread` background worker with progress/cancellation, and SQLite v2 session/night/frame persistence.
- **Milestone 3 (Done — Batch Rename, Flat Organizer & Export Pipelines):** Collision-safe Copy/Move batch rename engine with customizable tokens and manifest logging (`skycull/core/exporter.py`), automated Flat organizer with graceful zero-flat no-op, dual-section CSV export (all frames + session night summaries), AstroBin/social integration formatters, live `Source → Destination` dry-run preview table in `RightExportPanel`, and unit/UI tests.
- **Milestone 4 (Done — Session Browser, Threshold Presets & PyInstaller Packaging):** Saved multi-night Session Browser & instant SQLite reloader (`SessionBrowserDialog` with session deletion), named JSON threshold presets in `./data/presets/` (`ThresholdPresetStore`), per-`(target, filter, exposure)` Auto grouping & `bg_peak_sigma` obstruction/beam detection (schema v3 + live inspector `Peak Grad (σ)` & alert banner), and standalone Windows 11 `onedir` packaging (`SkyCull.spec`, `build_windows.ps1`, `build_windows.bat` → `dist/SkyCull/SkyCull.exe`).
- **Milestone 6 & v1.0.0 Polish (Done — QoL, Manual Stretch, Session Goals, 4-Row Intake & Branding):** Keep original filenames default + `Preview File Mapping` tooltip, vertical-to-horizontal filmstrip wheel scrolling, automatic `Destination/{Lights,Flats,Bias,Darks}` sorting with Accepted/All/Rejected include options, tri-state preview stretch (`Auto-Stretch (STF)` on → STF, off → raw linear unstretched, manual sliders → live custom `Shadows / Midtones / Highlights`), dedicated `SessionGoalsDialog` horizontal progress bar chart persisted in SQLite (`session_goals`, schema v4), target-based threshold presets (`Best Frames (Strict)`, `Galaxies (Core & Star-Shape Safe)`), four independent Origin rows (`Lights`, `Flats`, `Darks`, `Bias`) with `Reset` button (non-destructive), high-contrast golden-yellow progress bar + red Cancel button, `Accepted on YYYY-MM-DD` status in `Help → About`, bundled multi-size Cygnus app icon (`assets/skycull_icon.ico`), and automatic `dist/SkyCull/data/` backup/restore in `build_windows.ps1` so user profiles, custom presets, sessions, and goals are never wiped across updates.

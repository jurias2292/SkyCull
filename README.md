<p align="center">
  <img src="assets/skycull_logo.png" alt="SkyCull Logo" width="140" />
</p>

<h1 align="center">SkyCull</h1>

<p align="center">
  <strong>Offline, portable Windows 11 desktop app for astrophotography FITS/XISF sub-exposure inspection, culling, batch renaming, calibration frame organization, and multi-night session tracking.</strong>
</p>

---

## Quick Start (Portable Windows Release)

SkyCull is distributed as a **portable Windows application**—no installer, admin privileges, or Python environment required.

1. Download **`SkyCull-v1.1.0-Windows.zip`** from the [Latest GitHub Release (v1.1.0)](https://github.com/jurias2292/SkyCull/releases/latest) (direct download: [`SkyCull-v1.1.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.1.0/SkyCull-v1.1.0-Windows.zip)).
2. Extract the ZIP archive into any folder you choose (for example, `SkyCull\`).
3. Double-click **`SkyCull.exe`** to launch.
4. **Windows SmartScreen prompt:** Because this portable release is unsigned, Windows Defender SmartScreen may display *"Windows protected your PC"* on first launch. Click **`More info`** → **`Run anyway`** to start SkyCull.
5. On first launch, review and accept the one-time **File Safety & Backup Disclaimer** to continue (it will not appear again once accepted, and your acceptance date stays visible under `Help → About`).

### Portable `./data/` Storage
- SkyCull stores all runtime data inside a local **`./data/`** folder created automatically next to `SkyCull.exe`:
  - `./data/skycull.db` — Saved multi-night sessions, frame metrics, and per-filter acquisition goals (SQLite)
  - `./data/profiles/*.json` — Saved equipment profiles
  - `./data/presets/*.json` — Named culling threshold presets
  - `./data/cache/` — Local stretched thumbnail cache
  - `./data/logs/` — Application logs and JSON export manifests
- **100% Offline:** SkyCull never connects to the internet or sends telemetry.
- **Safe Updates:** When upgrading to a newer release, keep your existing `./data/` folder next to `SkyCull.exe` to preserve all saved sessions, equipment profiles, custom threshold presets, and session goals.

---

## Key Features

- **Automated FITS & XISF Quality Triage (`astropy` + `sep`)**
  - Detects star count, background median & RMS, FWHM/HFR (displayed in both pixels and arcseconds when `XPIXSZ` + `FOCALLEN` or Equipment Profile scale is available), eccentricity, adaptive per-target faint-cloud score, and outer-border obstruction/gradient anomalies (such as roof beams or trees) while remaining safe for bright nebulae, dithering, wide-field OSC, and high-megapixel full-frame sensors.
  - Supports **per-`(Filter, Exposure)` Auto (MAD/IQR)** culling with configurable **Sigma / Sensitivity** (`Strict 1.5σ`, `Balanced 2.5σ`, `Lenient 3.5σ`, or custom), optional **chronological rolling-median sky-brightness drift compensation**, **Use Selected Frame as Cutoff** reference buttons, built-in target-based presets (*Best Frames (Strict)*, *Bright Nebula / High Contrast*, *Galaxies (Core & Star-Shape Safe)*, *Broadband*, *Narrowband*), and custom JSON presets.
- **Interactive Dark-Mode Inspector (`PySide6` + `pyqtgraph`)**
  - Screen-resolution-adaptive initial window and pane layout (freely resizable) with pan/zoom preview canvas and tri-state stretching: **Auto-Stretch (STF)** on, **Raw Linear (unstretched)** off, and live **Manual `Shadows / Midtones / Highlights`** sliders.
  - Subtle **`Elongated`** warning badges on both the live readout and filmstrip thumbnails for wind-gust or guiding spikes, plus a clickable **Median vs. Star Count** scatter plot and mouse-wheel-scrollable bottom filmstrip synchronized across every view.
- **Flexible 4-Row Intake, Smart Flat Matching & Multi-Night Sessions**
  - Independent Origin selectors for **Lights**, **Flats**, **Darks**, and **Bias**—each supporting both **Browse Folder...** and multi-select **Browse Files...** (`.fit`, `.fits`, `.fts`, `.xisf`).
  - **Smart Flat Matcher (`Auto-match Flats to loaded Lights`)**: scans a shared Flats folder (such as an ASIAIR MasterFlat archive) and automatically matches the right flats to your Lights using embedded FITS/XISF headers (`INSTRUME`, dimensions/binning, `FOCALLEN`, `FILTER`, `DATE-OBS` closest night, and `ROTATOR` angle)—unaffected by Windows Explorer copy dates.
  - **Append to current session** mode with automatic file-path deduplication, **Saved Sessions** reloader (with date + time timestamps), and a dedicated **Session Goals & Progress** horizontal bar chart per filter.
- **Non-Destructive Export, `{telescope}` Renaming & XISF 1.0 Conversion**
  - Defaults to **Copy** mode with live `Source → Destination` dry-run previews and collision safety (never deletes or overwrites raw originals; **Move** requires explicit confirmation).
  - Automatically organizes exports inside **`Destination/SkyCull/{Lights,Flats,Darks,Bias}/`**, includes a one-click **`Open Destination Folder`** button once export finishes, supports `{telescope}` filename tokens (from the active Equipment Profile or `TELESCOP` header), and includes an optional pure-Python **XISF 1.0** converter for exported calibration frames.
  - One-click **Export CSV** and unified **Copy Summary** for AstroBin or social media posts.

---

## Data Safety Notice

SkyCull defaults to non-destructive **Copy** operations and never deletes raw source frames. When **Move** mode or custom renaming is selected, always verify that you have verified backups of your astrophotography data before proceeding.

---

## Running or Building from Source

Requires **Python 3.11+**:

```powershell
pip install -r requirements.txt
python main.py
```

Run automated tests (uses small local fixtures in `./test_samples/`):

```powershell
pytest -v
```

Build the standalone portable Windows executable (`dist/SkyCull/SkyCull.exe`, automatically preserving any existing `dist/SkyCull/data/`):

```powershell
.\build_windows.ps1
```

---

## License

Copyright (c) 2026 Jose Urias — **All Rights Reserved (Free for Personal, Non-Commercial Use)**.  
See [LICENSE](LICENSE) for full terms, restrictions, and collaboration/integration permission inquiries.

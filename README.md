<p align="center">
  <img src="assets/skycull_logo.png" alt="SkyCull Logo" width="140" />
</p>

<h1 align="center">SkyCull</h1>

<p align="center">
  <strong>Offline, portable Windows 11 desktop app for astrophotography FITS/XISF sub-exposure inspection, culling, batch renaming, calibration frame organization, and multi-night session tracking.</strong>
</p>

<p align="center">
  <a href="https://github.com/jurias2292/SkyCull/releases/latest">
    <img src="https://img.shields.io/github/v/release/jurias2292/SkyCull?label=Latest%20Version&color=2ea043&style=for-the-badge" alt="Latest Release" />
  </a>
  <a href="https://github.com/jurias2292/SkyCull/releases">
    <img src="https://img.shields.io/github/downloads/jurias2292/SkyCull/total?label=Downloads&color=1f6feb&style=for-the-badge" alt="Total Downloads" />
  </a>
  <img src="https://img.shields.io/badge/Platform-Windows%2011%20Portable-555555?style=for-the-badge" alt="Windows 11 Portable" />
  <img src="https://img.shields.io/badge/Runtime-100%25%20Offline-d29922?style=for-the-badge" alt="100% Offline" />
</p>

<p align="center">
  <a href="https://github.com/jurias2292/SkyCull/releases/download/v1.2.0/SkyCull-v1.2.0-Windows.zip"><strong>⬇ Download Latest Version (v1.2.0 — Windows Portable ZIP)</strong></a>
  &nbsp;·&nbsp;
  <a href="https://github.com/jurias2292/SkyCull/releases/latest">Latest Release Notes</a>
  &nbsp;·&nbsp;
  <a href="#versions--downloads">All Versions</a>
  &nbsp;·&nbsp;
  <a href="CHANGELOG.md">Changelog</a>
</p>

---

## Quick Start (Portable Windows Release)

SkyCull is distributed as a **portable Windows application**—no installer, admin privileges, or Python environment required.

1. Download the latest release (**[`SkyCull-v1.2.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.0/SkyCull-v1.2.0-Windows.zip)**) or pick a specific version from the [Versions & Downloads](#versions--downloads) table below.
2. Extract the ZIP archive into any folder you choose (for example, `SkyCull\`).
3. Double-click **`SkyCull.exe`** to launch.
4. **Windows SmartScreen prompt:** Because this portable release is unsigned, Windows Defender SmartScreen may display *"Windows protected your PC"* on first launch. Click **`More info`** → **`Run anyway`** to start SkyCull.
5. On first launch, review and accept the one-time **File Safety & Backup Disclaimer** to continue (it will not appear again once accepted, and your acceptance date stays visible under `Help → About`).

---

## Versions & Downloads

The newest recommended version is always listed first. Older versions remain available if you need to roll back or compare releases.

| Version | Status | Release Date | Portable Windows Download | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`v1.2.0`** | **Latest (Recommended)** | 2026-12-27 | **[`SkyCull-v1.2.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.0/SkyCull-v1.2.0-Windows.zip)** | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.2.0) — Multi-core CPU parallel FITS/XISF scanning, unified Auto-match Calibration Frames (Flats, Darks & Bias), thread-safe SEP & export counter fixes |
| `v1.1.0` | Previous | 2026-12-25 | [`SkyCull-v1.1.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.1.0/SkyCull-v1.1.0-Windows.zip) | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.1.0) — Smart Flat Matcher, per-(Filter, Exposure) Auto grouping, reference-frame cutoffs, Sigma slider, Elongated badges, rolling-median drift compensation, multi-sensor arcsec FWHM, adaptive layout |
| `v1.0.0` | Previous | 2026-12-25 | [`SkyCull-v1.0.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.0.0/SkyCull-v1.0.0-Windows.zip) | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.0.0) — Initial portable Windows release |

> Looking for the full archive or source snapshots? Visit the **[GitHub Releases](https://github.com/jurias2292/SkyCull/releases)** page or read the full **[`CHANGELOG.md`](CHANGELOG.md)**.

### Portable `./data/` Storage & Safe Updates
- SkyCull stores all runtime data inside a local **`./data/`** folder created automatically next to `SkyCull.exe`:
  - `./data/skycull.db` — Saved multi-night sessions, frame metrics, and per-filter acquisition goals (SQLite)
  - `./data/profiles/*.json` — Saved equipment profiles
  - `./data/presets/*.json` — Named culling threshold presets
  - `./data/cache/` — Local stretched thumbnail cache
  - `./data/logs/` — Application logs and JSON export manifests
- **100% Offline:** SkyCull never connects to the internet or sends telemetry.
- **Upgrading to a Newer Version:** Simply copy your existing `./data/` folder into the new release's folder next to `SkyCull.exe`. All saved sessions, equipment profiles, custom presets, and goals carry over automatically, and `skycull.db` migrates safely without data loss.

---

## Key Features

- **Automated Multi-Core FITS & XISF Quality Triage (`astropy` + `sep`)**
  - Parallel multi-core CPU scanning (automatically scales up to 8 CPU threads while keeping a core free for the UI and releasing pixel buffers immediately after thumbnailing) for fast 200+ frame and high-megapixel batches with zero GPU driver requirements.
  - Detects star count, background median & RMS, FWHM/HFR (displayed in both pixels and arcseconds when `XPIXSZ` + `FOCALLEN` or Equipment Profile scale is available), eccentricity, adaptive per-target faint-cloud score, and outer-border obstruction/gradient anomalies (such as roof beams or trees) while remaining safe for bright nebulae, dithering, wide-field OSC, and high-megapixel full-frame sensors.
  - Supports **per-`(Filter, Exposure)` Auto (MAD/IQR)** culling with configurable **Sigma / Sensitivity** (`Strict 1.5σ`, `Balanced 2.5σ`, `Lenient 3.5σ`, or custom), optional **chronological rolling-median sky-brightness drift compensation**, **Use Selected Frame as Cutoff** reference buttons, built-in target-based presets (*Best Frames (Strict)*, *Bright Nebula / High Contrast*, *Galaxies (Core & Star-Shape Safe)*, *Broadband*, *Narrowband*), and custom JSON presets.
- **Interactive Dark-Mode Inspector (`PySide6` + `pyqtgraph`)**
  - Screen-resolution-adaptive initial window and pane layout (freely resizable) with pan/zoom preview canvas and tri-state stretching: **Auto-Stretch (STF)** on, **Raw Linear (unstretched)** off, and live **Manual `Shadows / Midtones / Highlights`** sliders.
  - Subtle **`Elongated`** warning badges on both the live readout and filmstrip thumbnails for wind-gust or guiding spikes, plus a clickable **Median vs. Star Count** scatter plot and mouse-wheel-scrollable bottom filmstrip synchronized across every view.
- **Flexible 4-Row Intake, Unified Calibration Auto-Matching & Multi-Night Sessions**
  - Independent Origin selectors for **Lights**, **Flats**, **Darks**, and **Bias**—each supporting both **Browse Folder...** and multi-select **Browse Files...** (`.fit`, `.fits`, `.fts`, `.xisf`).
  - **Auto-match Calibration Frames (`Flats / Darks / Bias`)**: point any calibration row at a shared archive folder (such as an ASIAIR MasterFlat / Dark / Bias library) and match the exact frames for your Lights using embedded FITS/XISF headers—unaffected by Windows Explorer copy dates (Flats by camera, geometry, `FOCALLEN`, filter, closest night & `ROTATOR`; Darks by camera, geometry, `EXPTIME`, gain, offset, closest `CCD-TEMP` & library date; Bias by camera, geometry, gain, offset & freshest library date).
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

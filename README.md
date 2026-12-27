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
  <a href="https://github.com/jurias2292/SkyCull/releases/download/v1.3.0/SkyCull-v1.3.0-Windows.zip"><strong>⬇ Download Latest Version (v1.3.0 — Windows Portable ZIP)</strong></a>
  &nbsp;·&nbsp;
  <a href="#video-walkthrough-v130"><strong>▶ Video Walkthrough</strong></a>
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

1. Download the latest release (**[`SkyCull-v1.3.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.3.0/SkyCull-v1.3.0-Windows.zip)**) or pick a specific version from the [Versions & Downloads](#versions--downloads) table below.
2. Extract the ZIP archive into any folder you choose (for example, `SkyCull\`).
3. Double-click **`SkyCull.exe`** to launch.
4. **Windows SmartScreen prompt:** Because this portable release is unsigned, Windows Defender SmartScreen may display *"Windows protected your PC"* on first launch. Click **`More info`** → **`Run anyway`** to start SkyCull.
5. On first launch, review and accept the one-time **File Safety & Backup Disclaimer** to continue (it will not appear again once accepted, and your acceptance date stays visible under `Help → About`).

---

## Video Walkthrough (v1.3.0)

New to SkyCull? Watch the full step-by-step walkthrough covering loading frames, Auto-Filter, reviewing results, and exporting cleanly:

<p align="center">
  <a href="https://www.youtube.com/watch?v=HZ8QpKkadQ4">
    <img src="https://img.youtube.com/vi/HZ8QpKkadQ4/maxresdefault.jpg" alt="Watch the SkyCull v1.3.0 Walkthrough on YouTube" width="640" />
  </a>
  <br />
  <a href="https://www.youtube.com/watch?v=HZ8QpKkadQ4"><strong>▶ Watch on YouTube: How to Use SkyCull v1.3.0</strong></a>
</p>

---

## Versions & Downloads

The newest recommended version is always listed first. Older versions remain available if you need to roll back or compare releases.

| Version | Status | Release Date | Portable Windows Download | Notes |
| :--- | :--- | :--- | :--- | :--- |
| **`v1.3.0`** | **Latest (Recommended)** | 2026-12-27 | **[`SkyCull-v1.3.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.3.0/SkyCull-v1.3.0-Windows.zip)** | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.3.0) — FOV-aware multi-panel mosaic clustering with per-panel baselines, per-night drift trendline, patchy-sky noise variance & twilight sky-glow handling, optional satellite trail rejection, continuous 0–100 `quality_score`, graph-to-carousel auto-reveal & centering, clean tabular CSV + companion `*_summary.csv`, native Windows Explorer multi-folder picker, and full multi-source session save/reload |
| `v1.2.1` | Previous | 2026-12-27 | [`SkyCull-v1.2.1-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.1/SkyCull-v1.2.1-Windows.zip) | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.2.1) — Guided 4-step workflow (`Load Frames → Auto-Filter → Review → Export`), unified drag-and-drop multi-source staging queue, plain-English carousel rejection banners, top-bar Rig/Sessions/Target Progress tools, privacy-safe GitHub update checker, right-pane auto-wrap, and zero-flash in-place Auto-Filter updates |
| `v1.2.0` | Previous | 2026-12-27 | [`SkyCull-v1.2.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.0/SkyCull-v1.2.0-Windows.zip) | [Release Notes](https://github.com/jurias2292/SkyCull/releases/tag/v1.2.0) — Multi-core CPU parallel FITS/XISF scanning, unified Auto-match Calibration Frames (Flats, Darks & Bias), thread-safe SEP & export counter fixes |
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
- **100% Offline Core (Optional Privacy-Safe Update Check):** All FITS/XISF inspection, culling, renaming, calibration matching, and SQLite tracking run 100% offline with zero telemetry. An optional one-way **Check for Updates** button in **Settings / About** (plus an unchecked-by-default startup toggle) fetches only the public `version.json` file from GitHub, compares versions locally, and fails silently when offline.
- **Upgrading to a Newer Version:** Simply copy your existing `./data/` folder into the new release's folder next to `SkyCull.exe`. All saved sessions, equipment profiles, custom presets, and goals carry over automatically, and `skycull.db` migrates safely without data loss.

---

## Key Features

- **Guided 4-Step Workflow & Clean Top Utility Bar**
  - Streamlined sequential layout (**`1. Load Frames → 2. Auto-Filter → 3. Review → 4. Export`**) so first-time users can follow the pipeline straight from the headers.
  - Secondary tools (**Active Rig** dropdown defaulting to `Default Rig`, **Sessions** history browser, **Target Progress** bar chart, and **⚙ Settings / Check for Updates**) live in a compact top navigation bar—with the Rig selector also mirrored right inside **`4. Export`** for one-click summary copy.
- **Unified Multi-Source Staging Queue, Native Multi-Folder Picker & Calibration Auto-Matching (`1. Load Frames`)**
  - Drag-and-drop multiple folders and/or individual `.fit`/`.fits`/`.fts`/`.xisf` files—or use **`+ Add ▾`** (`Add Folder(s)...` via the native Windows Explorer multi-folder dialog, or `Add Files...`)—to **append** multiple nights/folders into one pre-scan queue with automatic path deduplication, expandable folder file previews, and per-file or per-folder removal before clicking **`Scan Frames`**.
  - Collapsible **Calibration Frames (Optional — Flats / Darks / Bias)** drawer keeps the main flow uncluttered while offering **Auto-match Calibration Frames**: matches Flats, Darks, and Bias from shared archives (such as ASIAIR or N.I.N.A. libraries) using embedded FITS/XISF headers—unaffected by Windows Explorer copy dates.
  - **Append to current session** mode with automatic deduplication, full multi-source **Saved Sessions** persistence & reloader (restores every attached Light and Calibration folder/file across multi-night sessions with date + time timestamps), and a collapsible **Target Progress** summary card & full horizontal bar chart per filter.
- **Automated Multi-Core FITS & XISF Quality Triage + Multi-Panel Mosaic Support (`2. Auto-Filter` · `astropy` + `sep`)**
  - Parallel multi-core CPU scanning (automatically scales up to 8 CPU threads while keeping a core free for the UI and releasing pixel buffers immediately after thumbnailing) for fast 200+ frame and high-megapixel batches with zero GPU driver requirements.
  - **FOV-Aware Multi-Panel Mosaic Clustering:** Reads RA/DEC and FOV directly from FITS/XISF headers (with folder/filename fallback only when coordinates are absent) to cluster multi-panel mosaics across nights and compute independent per-panel baselines—keeping single-panel targets cleanly unlabeled.
  - Clean beginner-friendly controls upfront (Presets, **Auto-Filter**, **Sensitivity** `Strict 1.5σ` / `Balanced 2.5σ` / `Lenient 3.5σ`, **Per-Night Sky Brightness Drift** trendline compensation, optional unchecked-by-default **Satellite / Airplane Trail Rejection**, Star Count & Faint-Cloud sliders) with technical details (`bg_peak_sigma`, custom Sigma, Median ADU, FWHM, Eccentricity) neatly tucked into `?` tooltips and a collapsible **Advanced** drawer.
  - Computes star count, background median & RMS, FWHM/HFR (in pixels and arcseconds), eccentricity, continuous **0–100 `quality_score`**, adaptive per-target faint-cloud score with softened twilight/clearing sky-glow handling, localized **Patchy Sky** background noise-variance checks, and outer-border obstruction/gradient anomalies across mono, OSC/Bayer, bright nebulae, and full-frame sensors, with **Use Selected Frame as Cutoff** reference buttons and discreet inline recalculation progress.
- **Interactive Dark-Mode Inspector & Synced Rejection Carousel (`3. Review` · `PySide6` + `pyqtgraph`)**
  - Screen-resolution-adaptive initial window and pane layout (freely resizable) with pan/zoom preview canvas and tri-state stretching: **Auto-Stretch (STF)** on, **Raw Linear (unstretched)** off, and live **Manual `Shadows / Midtones / Highlights`** sliders.
  - Clickable **Median vs. Star Count** scatter plot with **graph-to-carousel sync** (clicking any dot highlights, auto-reveals if filtered, and smoothly centers the matching card in the carousel) and plain-English yellow rejection-reason banners rendered strictly on **REJECTED** cards (`Obstruction`, `Patchy Sky`, `Light Clouds`, `Satellite Trail`, `Elongated Stars`, `Bloated Stars`, `Extreme Gradient`, or `Obstruction +1` with full triggered-rule tooltips).
- **Non-Destructive Export, Clean Machine-Readable CSV & XISF 1.0 Conversion (`4. Export`)**
  - Defaults to **Copy** mode with live `Source → Destination` dry-run previews, auto-wrapping filename previews, and collision safety (never deletes or overwrites raw originals; **Move** requires explicit confirmation).
  - Automatically organizes exports inside **`Destination/SkyCull/{Lights,Flats,Darks,Bias}/`**, includes a one-click **`Open Destination Folder`** button once export finishes, supports `{telescope}` filename tokens (from the active Equipment Profile or `TELESCOP` header), and includes an optional pure-Python **XISF 1.0** converter for exported calibration frames.
  - One-click **Export CSV** (strictly tabular machine-readable metrics CSV including `quality_score`, plus optional companion `*_summary.csv` for session night totals) and unified **Copy Summary** for AstroBin or social media posts with inline Rig switching.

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
Open-source library attributions for bundled third-party packages are listed in [THIRD_PARTY_LICENSES.md](THIRD_PARTY_LICENSES.md).

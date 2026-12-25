# Changelog

All notable changes to **SkyCull** are documented in this file.  
Download portable Windows builds from the [GitHub Releases](https://github.com/jurias2292/SkyCull/releases) page.

---

## [1.1.0] — 2026-12-25

**Download:** [`SkyCull-v1.1.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.1.0/SkyCull-v1.1.0-Windows.zip) · [GitHub Release](https://github.com/jurias2292/SkyCull/releases/tag/v1.1.0)

### Added
- **Smart Flat Matcher (`Auto-match Flats to loaded Lights`):** Automatically matches Flats from a shared archive folder (such as an ASIAIR MasterFlats folder across multiple telescopes, filters, and dates) to your loaded Lights using embedded FITS/XISF metadata (`INSTRUME`, sensor dimensions & binning, Bayer pattern, `FOCALLEN` ±3%, `FILTER` with `H ↔ Ha` / `O ↔ OIII` / `S ↔ SII` aliases, `DATE-OBS` closest observing night, `ROTATOR` angle, `GAIN`, and `FOCUSPOS`)—unaffected by Windows Explorer copy dates.
- **Per-`(Filter, Exposure)` Auto-Threshold Grouping:** Computes independent Auto cutoffs (`Min Star Count`, `Max Median / BG`, `Max FWHM / HFR`, `Max Eccentricity`, `Max Faint-Cloud Score`) per `(FILTER, round(EXPTIME))` group with a multi-group indicator and group scope selector.
- **Reference-Frame Cutoff Workflow (`Use as Cutoff`):** Copy individual metrics (via inline `≥` / `≤` buttons) or all 5 metrics from the currently selected frame directly into the Manual threshold sliders for real-time re-evaluation.
- **Sigma / Sensitivity Control (`MAD / IQR` Multiplier):** Choose `Strict (1.5σ)`, `Balanced (2.5σ)`, `Lenient (3.5σ)`, or a custom `1.0σ–5.0σ` multiplier under Auto Thresholds (saved with custom JSON presets).
- **Optional Sky-Brightness Drift Compensation (Rolling Median):** Compares each frame's Median ADU against a chronological local rolling median of neighboring frames in the same `(Filter, Exposure)` group so gradual horizon brightness drift passes while sudden clouds are rejected.
- **`Elongated` Warning Badges:** Subtle amber `Elongated` indicators on both the Live Frame Quality Readout and filmstrip thumbnails whenever eccentricity exceeds threshold or spikes above the group median.
- **Multi-Sensor Image Scale & Arcsecond FWHM Readout:** Automatically computes image scale (`arcsec/px`) from FITS/XISF `XPIXSZ` + `FOCALLEN` (or active Equipment Profile) and displays FWHM in arcseconds alongside pixels.
- **`Open Destination Folder` Button:** Enables automatically after copying or moving files so you can open the exported folder in Windows File Explorer with one click.
- **First-Launch File Safety & Backup Disclaimer:** Prompts first-time users to review and accept the backup/data-safety terms before opening the main workspace, then remembers acceptance permanently (visible in `Help → About`).

### Changed
- **Automatic `Destination/SkyCull/` Output Container:** Exports now organize automatically inside `<Destination>\SkyCull\{Lights,Flats,Darks,Bias}\` so files are never scattered loose into a parent directory (without double-nesting if the folder is already named `SkyCull`).
- **Screen-Resolution-Adaptive Initial Layout:** Automatically sizes the initial main window and Left/Center/Right splitter panes to your monitor resolution and DPI scale on launch while remaining freely resizable.
- **Multi-Sensor SEP Tuning:** Tuned star detection (`minarea=3` on `2×2`-binned Bayer superpixel frames) and scaled background mesh (`96 → 192 px`) & pixel stack ceiling (`5M`) for 61 MP full-frame sensors while preserving identical behavior on standard 2–26 MP cameras.

### Fixed
- **Windows Rebuild Safety (`build_windows.ps1`):** Blocks rebuilds if `SkyCull.exe` is still running and merges preserved `./data/` cleanly without ever creating nested `data\data\` folders.
- **Rejected Calibration Export Filtering:** Excludes unmatched or rejected Flat frames from `Destination/SkyCull/Flats/` exports unless `All (Accepted + Rejected)` is explicitly selected.

---

## [1.0.0] — 2026-12-25

**Download:** [`SkyCull-v1.0.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.0.0/SkyCull-v1.0.0-Windows.zip) · [GitHub Release](https://github.com/jurias2292/SkyCull/releases/tag/v1.0.0)

### Initial Portable Windows Release
- 100% offline, standalone portable Windows 11 desktop app (`SkyCull.exe`) with local `./data/` SQLite database, equipment profiles, threshold presets, thumbnail cache, and rotating logs.
- Automated FITS & XISF sub-exposure analysis via `astropy` + `sep` (star count, background median & RMS, FWHM/HFR, eccentricity, adaptive per-target faint-cloud score, and outer-border obstruction/gradient detection).
- ImPPG-inspired dark-mode three-column UI with pan/zoom FITS preview, tri-state stretching (`Auto-Stretch (STF)`, Raw Linear, Manual `Shadows / Midtones / Highlights` sliders), interactive `pyqtgraph` Median vs. Star Count scatter plot, and mouse-wheel-scrollable bottom filmstrip.
- Four-row Origin intake (**Lights**, **Flats**, **Darks**, **Bias** — folder or multi-file selection), multi-night session grouping (noon cutoff), Append to Current Session mode, Saved Sessions reloader, and **Session Goals & Progress** horizontal bar chart.
- Non-destructive Copy-by-default export engine with live `Source → Destination` dry-run previews, `{telescope}` filename tokens, optional pure-Python **XISF 1.0** calibration conversion, CSV export, and unified Copy Summary.

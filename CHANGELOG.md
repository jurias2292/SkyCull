# Changelog

All notable changes to **SkyCull** are documented in this file.  
Download portable Windows builds from the [GitHub Releases](https://github.com/jurias2292/SkyCull/releases) page.

---

## [1.3.0] — 2026-12-27

**Download:** [`SkyCull-v1.3.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.3.0/SkyCull-v1.3.0-Windows.zip) · [GitHub Release](https://github.com/jurias2292/SkyCull/releases/tag/v1.3.0)

### Added
- **FOV-Aware Multi-Panel Mosaic Clustering & Per-Panel Baselines:** Reads RA/DEC (`RA`/`DEC`, `OBJCTRA`/`OBJCTDEC`, or `CRVAL1`/`CRVAL2`) and field of view (`FOCALLEN`, `XPIXSZ`/`YPIXSZ`, `NAXIS1`/`NAXIS2`) from FITS/XISF headers to automatically group multi-panel mosaics across nights (using widened overlap merging so normal dithers and re-centers never over-split panels), computes independent per-panel quality baselines so bright galaxy cores aren't compared against faint outer disks, displays panels cleanly (`M 31 — Panel 1`, `M 31 — Panel 2`) in the inspector, carousel filter, and session summaries, and keeps single-panel targets cleanly unlabeled.
- **Graph-to-Carousel Sync (`3. Review`):** Clicking any point on the **Median vs. Star Count** scatter plot now highlights the matching thumbnail card in the bottom carousel, automatically switches the carousel filter if the clicked frame was hidden (e.g., Accepted-only or another mosaic panel), and smoothly centers it horizontally alongside adjacent frames without recursive selection loops.
- **Localized Patchy-Sky Noise-Variance Detection (`Patchy Sky`):** Measures spatial variance of SEP's background RMS map (`bg_noise_patchiness`) against the group baseline so brief wispy cloud edges or post-obstruction noisy-sky spikes are caught and rejected even when the global sky median barely shifts.
- **Continuous `quality_score` (0–100):** Computes a weighted continuous quality score combining star count, FWHM/HFR sharpness, eccentricity, and faint-cloud/noise clarity, displayed live in the Frame Quality Readout and exported in the metrics CSV for sorting or sub-frame weighting.
- **Optional Satellite / Airplane Trail Rejection:** Adds an unchecked-by-default **`Reject satellite / airplane trails`** toggle in **`2. Auto-Filter`** powered by a fast, offline background-subtracted linear streak detector (ignoring round stars and bright galaxy cores), displaying a yellow `Satellite Trail` carousel banner only when explicitly enabled.
- **Native Windows Explorer Multi-Folder Picker:** Uses Windows COM `IFileOpenDialog` (`FOS_PICKFOLDERS | FOS_ALLOWMULTISELECT`) in **`1. Load Frames`** so you can Ctrl/Shift-click multiple folders inside the real native Windows Explorer window alongside multi-folder & mixed-file drag-and-drop.
- **Full Multi-Source Session Save, Append & Reload (SQLite Schema v11):** Persists the complete deduplicated list of attached Light and Calibration source folders/files (`sessions.sources_json`, migrating existing sessions automatically), appends newly added sources when using **Append to current session**, and restores every attached source into **`1. Load Frames`** when reopening saved sessions.
- **Third-Party Open-Source License Attribution:** Added `THIRD_PARTY_LICENSES.md` and a concise open-source libraries credit note in `Help → About`.

### Changed
- **Per-Night Sky Brightness Drift Trendline:** Stabilized **`Compensate for sky brightness drift`** to evaluate Faint-Cloud scores relative to a local clear-sky time-series trendline within each observing night so smooth moonrise, altitude extinction, or light-pollution dome drift passes cleanly while sudden clouds still reject.
- **Softened Twilight / Clearing Sky-Glow Handling:** Mildly elevated uniform sky glow during twilight or clearing windows now passes when star counts and localized background noise remain solid relative to the session's drift baseline, recovering good subs without letting real clouds through.
- **Clean Machine-Readable CSV Export:** Removed the trailing mixed-schema `SESSION_NIGHT_SUMMARY` footer rows from the primary metrics CSV so pandas/Excel read every numeric column cleanly, moving night summaries to an optional companion `*_summary.csv` file (`Also save companion night-summary CSV`, enabled by default).

### Fixed
- **Rejected-Only Yellow Carousel Banners:** Restricted yellow reason banners (`Elongated`, `Light Clouds`, `Patchy Sky`, `Obstruction`, `Satellite Trail`, etc.) to render strictly on `REJECTED` cards and refresh/clear immediately whenever presets or sensitivity levels change so no stale warning badges linger on accepted cards.
- **Multi-Folder Drag-and-Drop:** Fixed Qt drop-event handling on the staging queue and tree view so dropping multiple folders and mixed `.fit`/`.fits`/`.xisf` files recursively scans and deduplicates everything in one batch.

---

## [1.2.1] — 2026-12-27

**Download:** [`SkyCull-v1.2.1-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.1/SkyCull-v1.2.1-Windows.zip) · [GitHub Release](https://github.com/jurias2292/SkyCull/releases/tag/v1.2.1)

### Added
- **Guided 4-Step Workflow & Top Utility Bar:** Reorganized the interface into four sequential steps (**`1. Load Frames → 2. Auto-Filter → 3. Review → 4. Export`**) with a compact top navigation bar housing **Rig** selection (defaulting to `Default Rig`), **Sessions** history, **Target Progress** (renamed from *Session Goals*), and **⚙ Settings / Updates**, plus an inline **Active Rig** selector directly inside **`4. Export`** for summary copy.
- **Unified Multi-Source Drag-and-Drop Staging Queue:** Replaced overwrite-on-select pickers in **`1. Load Frames`** with a unified **`+ Add ▾`** (`Add Folder...` / `Add Files...`) and drag-and-drop staging queue that **appends** multiple nights/folders before scanning, automatically deduplicates by full path, expands folders to inspect individual files, and allows removing single files or whole folders (with optional calibration frames tucked into a collapsible **Calibration Frames** drawer).
- **Plain-English Carousel Rejection-Reason Banners:** Every auto-rejected filmstrip card now shows a yellow badge right next to `REJECT` mapped from its triggered metric (`Obstruction`, `Light Clouds`, `Extreme Gradient`, `Bright Sky`, `Low Stars`, `Elongated Stars`, `Bloated Stars`, `Flat/Dark/Bias Mismatch`), displaying a compact `+N` count when multiple rules fire (e.g. `Obstruction +1`) and the full triggered-rule list on hover.
- **Privacy-Safe One-Way GitHub Update Checker:** Added repository root `version.json`, a **Check for Updates** button in **Settings / About**, and an optional unchecked-by-default startup toggle that fetches only `version.json` with a cache-busting query string, compares versions locally, sends zero user/system data, gives explicit feedback on manual checks (*update available*, *up to date*, or *unable to reach GitHub*), and fails silently when offline on startup.

### Changed
- **Cleaner `2. Auto-Filter` & Collapsible Technical Controls:** Kept Presets, Auto-Filter, Sensitivity, Sky Brightness Drift, Star Count, and Faint-Cloud sliders front and center while moving technical parameters (`bg_peak_sigma`, custom Sigma, Median ADU, FWHM, Eccentricity) into `?` tooltips and a collapsible **Advanced Thresholds & Obstruction Details** drawer.
- **Discreet Inline Auto-Filter Progress:** Added a subtle inline indeterminate progress bar inside **`2. Auto-Filter`** during recalculation instead of intrusive modal pop-ups (while preserving confirmation and completion alerts for Copy/Move operations).

### Fixed
- **Right Pane Auto-Fit When Toggling Telescope Name:** Replaced the right-pane filename preview label with an auto-wrapping, zero-minimum-width preview widget (`_WrappingPreviewLabel`) and middle-elided dry-run table so enabling **Include telescope name in Light filename** never expands or clips the right column.
- **Eliminated Flickering Mini Pop-Ups During Auto-Filter & Preset Switching:** Fixed unparented `FilmstripCard` widget churn by updating existing filmstrip cards **in-place** during threshold/preset changes and explicitly parenting newly constructed cards with paint-freeze guards.
- **Explicit Manual Update Check Feedback:** Added clear non-alarming dialogs when manually clicking **Check for Updates** and the app is already up to date or GitHub cannot be reached.

---

## [1.2.0] — 2026-12-27

**Download:** [`SkyCull-v1.2.0-Windows.zip`](https://github.com/jurias2292/SkyCull/releases/download/v1.2.0/SkyCull-v1.2.0-Windows.zip) · [GitHub Release](https://github.com/jurias2292/SkyCull/releases/tag/v1.2.0)

### Added
- **Multi-Core CPU Parallel Scanning:** `FitsAnalysisWorker` now analyzes FITS/XISF frames and generates thumbnails in parallel across multiple CPU threads (`ThreadPoolExecutor`, leaving 1 core free for the Qt UI and capped at 8 threads for safe peak RAM & disk I/O), significantly accelerating large batches and high-megapixel full-frame sensors with zero GPU dependencies.
- **Unified `Auto-match Calibration Frames (Flats / Darks / Bias)`:** Expanded automatic calibration matching from Flats-only to a single unified toggle covering **Flats**, **Darks**, and **Bias** from shared library folders using embedded FITS/XISF headers (unaffected by Windows Explorer copy dates):
  - **Flats:** Matches camera (`INSTRUME`), sensor dimensions & binning, Bayer pattern, focal length (`FOCALLEN` ±3%), and filter (`H ↔ Ha`, `O ↔ OIII`, `S ↔ SII`), ranked by closest `DATE-OBS` night, `ROTATOR` angle, gain, and `FOCUSPOS`.
  - **Darks:** Matches camera, dimensions/binning, Bayer pattern, exposure time (`EXPTIME` ±5% / ±0.5s, supporting multi-exposure sessions such as `30s` + `180s` simultaneously), and Gain—intentionally ignoring filter, focal length, and rotator so dark libraries reuse across scopes—ranked by matching Offset, closest `CCD-TEMP`, and closest library date.
  - **Bias:** Matches camera, dimensions/binning, Bayer pattern, and Gain—ignoring exposure, filter, and scope—ranked by matching Offset, temperature, and freshest library date.

### Changed
- **Unified Calibration Matching Toggle & Readouts:** Replaced the Flats-only checkbox with one **`Auto-match Calibration Frames (Flats / Darks / Bias)`** option below the calibration rows, updated inspector banners and completion dialogs to report matched vs. total counts across Flats, Darks, and Bias, and re-syncs calibration matching automatically whenever Light acceptance thresholds change.

### Fixed
- **Thread-Safe SEP Buffer Sizing:** Protected SEP's global `pixstack` buffer update with a monotonic thread lock (`_ensure_sep_pixstack`) so parallel worker threads can never race or shrink the extraction buffer when small and large frames run concurrently.
- **Deterministic Multi-Core Frame Ordering & Cancellation:** Guaranteed that parallel CPU analysis preserves exact deterministic frame ordering regardless of thread completion order and cleanly cancels queued work when the user clicks **Cancel**.
- **Calibration Export Readiness Readout (`RightExportPanel`):** Fixed the Calibration Frame Organizer summary count to accurately display matched/total counts for **Darks** and **Bias** alongside **Flats** (previously only Flats showed `matched/total`), and ensured rejected/unmatched Darks and Bias are cleanly excluded from export.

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

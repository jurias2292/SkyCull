"""SEP-based star detection, background/faint-cloud & obstruction scoring, and Auto/Manual culling."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
import math
from pathlib import Path
import re
import threading

import numpy as np
import sep

from skycull.core.fits_parser import extract_luminance, load_fits_frame
from skycull.core.models import EffectiveThresholds, FrameRecord, ThresholdConfig

OBSTRUCTION_PEAK_EXCESS_SIGMA = 2.5
DEFAULT_MOSAIC_CLUSTER_RADIUS_DEG = 0.45
MOSAIC_FOV_FRACTION = 0.35  # 35% of shorter FOV: absorbs EQMODE=0 re-centers & multi-night dithers without over-splitting
_SEP_PIXSTACK_LOCK = threading.Lock()
_SEP_PIXSTACK_CURRENT = 0

_PANEL_WORD_RE = re.compile(
    r"(?:^|[\s_\-/\\])(?:panel|pane)[\s_\-]?0*(\d{1,2})(?=$|[\s_\-./\\])",
    re.IGNORECASE,
)
_PANEL_SHORT_RE = re.compile(
    r"(?:^|[\s_\-/\\])p0*(\d{1,2})(?=$|[\s_\-./\\])",
    re.IGNORECASE,
)


def _ensure_sep_pixstack(needed: int) -> None:
    """Thread-safely and monotonically raise SEP's pixel stack buffer for large/dense frames."""
    global _SEP_PIXSTACK_CURRENT
    target = max(300_000, min(5_000_000, int(needed)))
    if target <= _SEP_PIXSTACK_CURRENT:
        return
    with _SEP_PIXSTACK_LOCK:
        if target > _SEP_PIXSTACK_CURRENT:
            try:
                sep.set_extract_pixstack(target)
                _SEP_PIXSTACK_CURRENT = target
            except Exception:
                pass


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


@dataclass(slots=True)
class RawFrameMetrics:
    """Single-frame photometric, background-uniformity, star-profile, and trail measurements."""

    star_count: int
    median_adu: float
    bg_rms: float
    bg_spatial_std: float
    bg_peak_sigma: float
    bg_noise_patchiness: float
    fwhm_px: float | None
    hfr_px: float | None
    eccentricity: float | None
    analyzed_at: str
    has_satellite_trail: bool = False


def format_target_with_panel(frame: FrameRecord) -> str:
    """Return ``'M 31 — Panel 1'`` for multi-panel frames, or unchanged ``target_name`` for single-panel."""
    target = (frame.target_name or "").strip()
    panel = (frame.mosaic_panel or "").strip()
    if target and panel:
        return f"{target} — {panel}"
    return target or panel


def format_filter_exposure_group(frame: FrameRecord) -> str:
    """Return a concise label for a frame's ``(Panel, FILTER, EXPTIME)`` group."""
    flt = (frame.filter_name or "").strip() or "NoFilter"
    if frame.exposure_s is not None and np.isfinite(frame.exposure_s):
        exp_int = int(round(float(frame.exposure_s)))
        base = f"{flt} {exp_int}s"
    else:
        base = flt
    panel = (frame.mosaic_panel or "").strip()
    if panel:
        return f"{panel} · {base}"
    return base


def _frame_group_key(frame: FrameRecord) -> tuple[str, str, str, int]:
    """Group key isolating distinct targets, mosaic panels, filters, and integer-rounded exposures."""
    return (
        (frame.target_name or "").strip().upper(),
        (frame.mosaic_panel or "").strip().upper(),
        (frame.filter_name or "").strip().upper(),
        int(round(float(frame.exposure_s or 0.0))),
    )


def angular_separation_deg(ra1_deg: float, dec1_deg: float, ra2_deg: float, dec2_deg: float) -> float:
    """Exact great-circle angular separation in degrees (handles RA 0°/360° wrap and cos(DEC))."""
    ra1 = math.radians(ra1_deg)
    dec1 = math.radians(dec1_deg)
    ra2 = math.radians(ra2_deg)
    dec2 = math.radians(dec2_deg)
    ddec = dec2 - dec1
    dra = ra2 - ra1
    sin_ddec = math.sin(ddec * 0.5)
    sin_dra = math.sin(dra * 0.5)
    a = sin_ddec * sin_ddec + math.cos(dec1) * math.cos(dec2) * sin_dra * sin_dra
    return math.degrees(2.0 * math.asin(min(1.0, math.sqrt(max(0.0, a)))))


def _radec_to_unit_vec(ra_deg: float, dec_deg: float) -> tuple[float, float, float]:
    ra = math.radians(ra_deg)
    dec = math.radians(dec_deg)
    cdec = math.cos(dec)
    return (cdec * math.cos(ra), cdec * math.sin(ra), math.sin(dec))


def _unit_vec_to_radec(vx: float, vy: float, vz: float) -> tuple[float, float]:
    norm = math.sqrt(vx * vx + vy * vy + vz * vz)
    if norm <= 1e-12:
        return (0.0, 0.0)
    x, y, z = vx / norm, vy / norm, max(-1.0, min(1.0, vz / norm))
    ra = math.degrees(math.atan2(y, x)) % 360.0
    dec = math.degrees(math.asin(z))
    return (ra, dec)


def _extract_fallback_panel_tag(frame: FrameRecord) -> str:
    """Fallback panel tag parser (header PANEL/MOSAIC, filename, or parent folder) when RA/DEC absent."""
    candidates: list[str] = []
    if frame.mosaic_panel:
        candidates.append(frame.mosaic_panel)
    if frame.file_name:
        candidates.append(Path(frame.file_name).stem)
    if frame.file_path:
        p = Path(frame.file_path)
        candidates.append(p.stem)
        if p.parent.name:
            candidates.append(p.parent.name)
        if p.parent.parent.name:
            candidates.append(p.parent.parent.name)

    for text in candidates:
        m = _PANEL_WORD_RE.search(text) or _PANEL_SHORT_RE.search(text)
        if m:
            num = int(m.group(1))
            if num >= 1:
                return f"Panel {num}"
    return ""


def _compute_cluster_radius_deg(group: Sequence[FrameRecord]) -> tuple[float, float]:
    """Return ``(cluster_radius_deg, shorter_fov_deg)`` for FOV-aware mosaic clustering."""
    shorter_fovs: list[float] = []
    for f in group:
        if (
            f.fov_w_deg is not None
            and f.fov_h_deg is not None
            and f.fov_w_deg > 0.0
            and f.fov_h_deg > 0.0
        ):
            shorter_fovs.append(min(float(f.fov_w_deg), float(f.fov_h_deg)))
    if not shorter_fovs:
        return DEFAULT_MOSAIC_CLUSTER_RADIUS_DEG, DEFAULT_MOSAIC_CLUSTER_RADIUS_DEG / MOSAIC_FOV_FRACTION
    shorter_med = float(np.median(np.array(shorter_fovs, dtype=np.float64)))
    radius = max(0.05, round(shorter_med * MOSAIC_FOV_FRACTION, 5))
    return radius, shorter_med


def _recompute_cluster_center(members: Sequence[FrameRecord]) -> tuple[float, float]:
    sx = sy = sz = 0.0
    for f in members:
        vx, vy, vz = _radec_to_unit_vec(float(f.ra_deg or 0.0), float(f.dec_deg or 0.0))
        sx += vx
        sy += vy
        sz += vz
    return _unit_vec_to_radec(sx, sy, sz)


def assign_mosaic_panels(frames: Sequence[FrameRecord]) -> dict[str, int]:
    """Cluster LIGHT frames into stable mosaic panels in-place using FOV-aware RA/DEC clustering.

    1. Coordinates-first: clusters frames within ~35% of the shorter FOV dimension
       (defaulting to ~0.45° when FOV metadata is absent), then iteratively merges
       overlapping multi-night clusters (centroids within 1.25× radius) and absorbs
       tiny stray slew/re-center fragments into their nearest panel so normal dithers
       and EQMODE=0 pointing variations never fracture into dozens of unstable panels.
    2. Fallback only when coordinates are absent: parses filename / subfolder / header tags
       (e.g. ``Panel_1``, ``P2``).
    3. Clean single-panel behavior: if only 1 spatial cluster (or <=1 fallback tag) exists for
       a target, ``mosaic_panel`` is set to ``''`` so single-panel targets stay unchanged.
    """
    lights = [f for f in frames if f.frame_type in ("LIGHT", "UNKNOWN")]
    if not lights:
        return {}

    raw_fallback_tags = {id(f): _extract_fallback_panel_tag(f) for f in lights}

    by_target: dict[str, list[FrameRecord]] = defaultdict(list)
    for f in lights:
        by_target[(f.target_name or "").strip().upper()].append(f)

    multi_panel_targets: dict[str, int] = {}

    for _tgt_key, group in by_target.items():
        coord_frames = [
            f
            for f in group
            if f.ra_deg is not None
            and f.dec_deg is not None
            and np.isfinite(f.ra_deg)
            and np.isfinite(f.dec_deg)
        ]

        if coord_frames:
            radius_deg, shorter_fov_deg = _compute_cluster_radius_deg(coord_frames)
            ordered = sorted(coord_frames, key=_chronological_sort_key)

            # Pass 1: spherical-centroid clustering
            clusters: list[dict[str, object]] = []
            for frame in ordered:
                vx, vy, vz = _radec_to_unit_vec(float(frame.ra_deg), float(frame.dec_deg))
                best_idx = -1
                best_sep = float("inf")
                for c_idx, cl in enumerate(clusters):
                    c_ra, c_dec = cl["center"]  # type: ignore[misc]
                    sep = angular_separation_deg(float(frame.ra_deg), float(frame.dec_deg), c_ra, c_dec)
                    if sep <= radius_deg and sep < best_sep:
                        best_sep = sep
                        best_idx = c_idx
                if best_idx >= 0:
                    cl = clusters[best_idx]
                    cl["frames"].append(frame)  # type: ignore[attr-defined]
                    sx, sy, sz = cl["vec_sum"]  # type: ignore[misc]
                    ns = (sx + vx, sy + vy, sz + vz)
                    cl["vec_sum"] = ns
                    cl["center"] = _unit_vec_to_radec(*ns)
                else:
                    clusters.append(
                        {
                            "frames": [frame],
                            "vec_sum": (vx, vy, vz),
                            "center": (float(frame.ra_deg), float(frame.dec_deg)),
                        }
                    )

            # Pass 2: iteratively merge overlapping multi-night clusters whose centroids lie
            # within 1.25x clustering radius (absorbs EQMODE=0 & cross-night re-center drift)
            merge_dist_deg = max(radius_deg * 1.25, shorter_fov_deg * 0.45)
            grouped_members: list[list[FrameRecord]] = [list(cl["frames"]) for cl in clusters]  # type: ignore[arg-type]
            while len(grouped_members) >= 2:
                centers = [_recompute_cluster_center(m) for m in grouped_members]
                best_pair: tuple[int, int] | None = None
                best_sep = float("inf")
                for i in range(len(centers)):
                    for j in range(i + 1, len(centers)):
                        sep = angular_separation_deg(
                            centers[i][0], centers[i][1], centers[j][0], centers[j][1]
                        )
                        if sep <= merge_dist_deg and sep < best_sep:
                            best_sep = sep
                            best_pair = (i, j)
                if best_pair is None:
                    break
                i, j = best_pair
                grouped_members[i].extend(grouped_members[j])
                grouped_members.pop(j)

            # Pass 3: absorb tiny stray fragments (e.g. slew/re-center outliers) into nearest panel
            # so no panel is left with too few frames for a stable relative baseline.
            min_panel_size = max(2, min(10, int(len(coord_frames) * 0.03)))
            absorb_limit_deg = max(merge_dist_deg * 1.5, shorter_fov_deg * 1.05)
            if len(grouped_members) >= 2 and len(coord_frames) >= 12:
                while len(grouped_members) >= 2:
                    smallest_idx = min(range(len(grouped_members)), key=lambda idx: len(grouped_members[idx]))
                    if len(grouped_members[smallest_idx]) >= min_panel_size:
                        break
                    centers = [_recompute_cluster_center(m) for m in grouped_members]
                    src_c = centers[smallest_idx]
                    nearest_idx = min(
                        (idx for idx in range(len(centers)) if idx != smallest_idx),
                        key=lambda idx: angular_separation_deg(
                            src_c[0], src_c[1], centers[idx][0], centers[idx][1]
                        ),
                    )
                    nearest_sep = angular_separation_deg(
                        src_c[0], src_c[1], centers[nearest_idx][0], centers[nearest_idx][1]
                    )
                    if nearest_sep > absorb_limit_deg:
                        break
                    grouped_members[nearest_idx].extend(grouped_members[smallest_idx])
                    grouped_members.pop(smallest_idx)

            # Pass 4: reassign every frame to its nearest final panel centroid
            if len(grouped_members) >= 2:
                centers = [_recompute_cluster_center(m) for m in grouped_members]
                refined: list[list[FrameRecord]] = [[] for _ in centers]
                for frame in ordered:
                    best_idx = min(
                        range(len(centers)),
                        key=lambda i: angular_separation_deg(
                            float(frame.ra_deg),
                            float(frame.dec_deg),
                            centers[i][0],
                            centers[i][1],
                        ),
                    )
                    refined[best_idx].append(frame)
                non_empty = [r for r in refined if r]
            else:
                non_empty = grouped_members

            if len(non_empty) <= 1:
                for f in group:
                    f.mosaic_panel = ""
            else:
                non_empty.sort(key=lambda members: min(_chronological_sort_key(m) for m in members))
                assigned_ids: set[int] = set()
                for panel_num, members in enumerate(non_empty, start=1):
                    label = f"Panel {panel_num}"
                    for m in members:
                        m.mosaic_panel = label
                        assigned_ids.add(id(m))
                for f in group:
                    if id(f) not in assigned_ids:
                        f.mosaic_panel = raw_fallback_tags.get(id(f), "")
                display_tgt = next((f.target_name for f in group if f.target_name), _tgt_key)
                multi_panel_targets[display_tgt] = len(non_empty)
            continue

        # Fallback ONLY when coordinates are absent across the group
        distinct_tags = sorted(
            {raw_fallback_tags[id(f)] for f in group if raw_fallback_tags[id(f)]},
            key=lambda s: (int(re.search(r"\d+", s).group(0)) if re.search(r"\d+", s) else 999, s),
        )
        if len(distinct_tags) >= 2:
            for f in group:
                f.mosaic_panel = raw_fallback_tags[id(f)]
            display_tgt = next((f.target_name for f in group if f.target_name), _tgt_key)
            multi_panel_targets[display_tgt] = len(distinct_tags)
        else:
            for f in group:
                f.mosaic_panel = ""

    return multi_panel_targets


def _chronological_sort_key(frame: FrameRecord) -> tuple[str, str]:
    """Stable chronological ordering key using DATE-OBS (falling back to filename)."""
    return ((frame.date_obs or "").strip(), (frame.file_name or "").lower())


def _compute_rolling_median_baselines(
    group: Sequence[FrameRecord],
    window: int = 9,
) -> tuple[dict[int, float], dict[int, float], dict[int, float]]:
    """Compute smooth per-night clear-sky time-series trendlines for median, RMS, and star count.

    Evaluates each observing night independently in chronological ``DATE-OBS`` order so
    gradual light-pollution dome, moonrise, or altitude extinction drift follows a smooth
    local clear-sky floor (lower-60% trimmed median, smoothed across neighbors) while
    sudden passing clouds remain sharply above the trendline.

    Returns ``(trend_med_by_idx, trend_rms_by_idx, trend_stars_by_idx)``.
    """
    n = len(group)
    if n == 0:
        return {}, {}, {}

    # Partition chronologically within each observing night so multi-night baselines never jump
    by_night: dict[str, list[int]] = defaultdict(list)
    for orig_idx, frame in enumerate(group):
        night_key = (frame.obs_night or "").strip() or (frame.date_obs[:10] if frame.date_obs else "UNKNOWN")
        by_night[night_key].append(orig_idx)

    trend_med_by_idx: dict[int, float] = {}
    trend_rms_by_idx: dict[int, float] = {}
    trend_stars_by_idx: dict[int, float] = {}

    for _night, indices in by_night.items():
        order = sorted(indices, key=lambda i: _chronological_sort_key(group[i]))
        m = len(order)
        meds = np.array([float(group[i].median_adu or 0.0) for i in order], dtype=np.float64)
        rms = np.array([float(group[i].bg_rms or 0.0) for i in order], dtype=np.float64)
        stars = np.array([float(group[i].star_count or 0) for i in order], dtype=np.float64)

        # Adaptive odd window wide enough to resist short passing-cloud bursts while tracking slow drift
        base_win = max(5, int(window))
        win = max(base_win, min(31, (m // 4) | 1))
        if win % 2 == 0:
            win += 1
        half = win // 2

        raw_med = np.empty(m, dtype=np.float64)
        raw_rms = np.empty(m, dtype=np.float64)
        raw_stars = np.empty(m, dtype=np.float64)

        for pos in range(m):
            lo = max(0, pos - half)
            hi = min(m, pos + half + 1)
            seg_med = np.sort(meds[lo:hi])
            seg_rms = np.sort(rms[lo:hi])
            seg_stars = np.sort(stars[lo:hi])

            # Clear-sky lower 60% floor for sky median/RMS ignores upward cloud spikes
            keep_low = max(1, int(math.ceil(len(seg_med) * 0.60)))
            raw_med[pos] = float(np.median(seg_med[:keep_low]))
            raw_rms[pos] = float(np.median(seg_rms[:keep_low]))

            # Upper 60% clear-sky ceiling for star count tracks gradual airmass/extinction
            keep_hi = max(1, int(math.ceil(len(seg_stars) * 0.60)))
            raw_stars[pos] = float(np.median(seg_stars[-keep_hi:]))

        # Second-pass smooth median filter produces a clean local trendline
        smooth_half = max(1, min(3, m // 6))
        for pos, orig_idx in enumerate(order):
            lo = max(0, pos - smooth_half)
            hi = min(m, pos + smooth_half + 1)
            trend_med_by_idx[orig_idx] = float(np.median(raw_med[lo:hi]))
            trend_rms_by_idx[orig_idx] = float(np.median(raw_rms[lo:hi]))
            trend_stars_by_idx[orig_idx] = float(np.median(raw_stars[lo:hi]))

    return trend_med_by_idx, trend_rms_by_idx, trend_stars_by_idx


def _box_mean_2d(mask: np.ndarray, radius: int = 2) -> np.ndarray:
    """Fast O(H*W) 2D box mean via integral image (no SciPy/OpenCV dependency)."""
    h, w = mask.shape
    pad = radius
    padded = np.pad(mask.astype(np.float32), ((pad, pad), (pad, pad)), mode="edge")
    cs = np.zeros((padded.shape[0] + 1, padded.shape[1] + 1), dtype=np.float32)
    cs[1:, 1:] = np.cumsum(np.cumsum(padded, axis=0), axis=1)
    k = 2 * pad + 1
    sums = cs[k : k + h, k : k + w] - cs[0:h, k : k + w] - cs[k : k + h, 0:w] + cs[0:h, 0:w]
    return sums / float(k * k)


def detect_satellite_trail(data_sub: np.ndarray, bg_rms: float) -> bool:
    """Fast, offline pure-NumPy linear ridge / Hough detector for satellite & airplane trails.

    Operates on the SEP background-subtracted luminance array:
      1. Block-max downsamples to <=320px so thin 1px streaks remain intact.
      2. Filters out solid bright blobs (galaxy cores like M31/M42) via 5x5 local fill density.
      3. Runs a vectorized 90-angle Hough transform to find the strongest straight-line candidate.
      4. Verifies continuity (>=25% of shorter frame side, >=55% fill) AND thin-ridge profile
         (center SNR >= 3.5 while BOTH perpendicular flanks ±5px stay near background < 2.2),
         preventing false positives from stars, galaxy arms, clouds, or wide roof beams.
    """
    h, w = data_sub.shape
    if h < 48 or w < 48 or not np.isfinite(bg_rms) or bg_rms <= 1e-6:
        return False

    step = max(1, int(math.ceil(max(h, w) / 320.0)))
    h_trim = (h // step) * step
    w_trim = (w // step) * step
    if h_trim < 48 or w_trim < 48:
        return False

    if step > 1:
        ds = data_sub[:h_trim, :w_trim].reshape(h_trim // step, step, w_trim // step, step).max(axis=(1, 3))
    else:
        ds = data_sub

    hd, wd = ds.shape
    min_dim = min(hd, wd)
    if min_dim < 40:
        return False

    snr = ds / float(bg_rms)
    bright = snr >= 3.5

    # Strip extended solid blobs (bright galaxy cores, dense nebula knots) while keeping thin streaks
    density = _box_mean_2d(bright, radius=2)
    thin = bright & (density <= 0.62)

    min_span_px = max(22.0, 0.25 * float(min_dim))
    if int(thin.sum()) < int(min_span_px * 0.5):
        return False

    ys, xs = np.nonzero(thin)
    if ys.size > 3500:
        # Keep highest-SNR candidate pixels so runtime stays bounded (<10ms) even on noisy frames
        vals = snr[ys, xs]
        top_idx = np.argpartition(vals, -3500)[-3500:]
        ys = ys[top_idx]
        xs = xs[top_idx]

    xs_f = xs.astype(np.float32)
    ys_f = ys.astype(np.float32)

    # Vectorized Hough transform: 90 angles (2° step), 2px rho quantization
    thetas = np.linspace(0.0, math.pi, 90, endpoint=False, dtype=np.float32)
    cos_t = np.cos(thetas)
    sin_t = np.sin(thetas)
    diag = int(math.ceil(math.hypot(hd, wd))) + 2
    rho_bins = diag + 2  # bin width = 2.0 px, offset by +diag
    rho_mat = xs_f[:, None] * cos_t[None, :] + ys_f[:, None] * sin_t[None, :]
    bin_mat = np.clip(((rho_mat + float(diag)) * 0.5).astype(np.int32), 0, rho_bins - 1)

    best_votes = 0
    best_angle_idx = -1
    best_rho_bin = -1
    for a_idx in range(len(thetas)):
        counts = np.bincount(bin_mat[:, a_idx], minlength=rho_bins)
        peak_bin = int(np.argmax(counts))
        peak_val = int(counts[peak_bin])
        if peak_val > best_votes:
            best_votes = peak_val
            best_angle_idx = a_idx
            best_rho_bin = peak_bin

    if best_votes < int(min_span_px * 0.45):
        return False

    # Project all inlier pixels along the candidate line and verify a continuous straight streak
    ct = float(cos_t[best_angle_idx])
    st = float(sin_t[best_angle_idx])
    peak_rho = best_rho_bin * 2.0 - float(diag) + 1.0
    inliers = np.abs(rho_mat[:, best_angle_idx] - peak_rho) <= 2.2
    if int(inliers.sum()) < int(min_span_px * 0.45):
        return False

    t_vals = np.sort(-xs_f[inliers] * st + ys_f[inliers] * ct)
    # Find longest contiguous run along t (allowing tiny gaps <= 6px from dead pixels / crossing stars)
    gaps = np.diff(t_vals)
    split_indices = np.nonzero(gaps > 6.0)[0] + 1
    segments = np.split(t_vals, split_indices)
    longest_seg = max(segments, key=lambda seg: float(seg[-1] - seg[0]) if seg.size > 1 else 0.0)
    if longest_seg.size < 12:
        return False

    seg_len = float(longest_seg[-1] - longest_seg[0])
    if seg_len < min_span_px:
        return False

    # Verify fill ratio along the longest continuous segment (eliminates coincidental star alignments)
    buckets = np.unique(np.floor((longest_seg - longest_seg[0]) / 2.0).astype(np.int32))
    expected_buckets = max(1.0, seg_len / 2.0)
    fill_ratio = float(buckets.size) / expected_buckets
    if fill_ratio < 0.52:
        return False

    # Verify thin-ridge cross-section: center line bright while BOTH flanks ±5px stay near background
    n_samples = max(24, int(seg_len))
    t_grid = np.linspace(float(longest_seg[0]), float(longest_seg[-1]), n_samples, dtype=np.float32)

    def _sample_median_snr(rho_offset: float) -> float:
        r_val = peak_rho + rho_offset
        sx = np.rint(r_val * ct - t_grid * st).astype(np.int32)
        sy = np.rint(r_val * st + t_grid * ct).astype(np.int32)
        valid = (sx >= 0) & (sx < wd) & (sy >= 0) & (sy < hd)
        if int(valid.sum()) < 10:
            return 0.0
        return float(np.median(snr[sy[valid], sx[valid]]))

    center_snr = max(_sample_median_snr(0.0), _sample_median_snr(-0.7), _sample_median_snr(0.7))
    left_snr = _sample_median_snr(-5.0)
    right_snr = _sample_median_snr(5.0)

    if center_snr < 3.5:
        return False
    # Must be a narrow ridge dark on BOTH sides (rejects galaxy cores, clouds, and step-edge roof beams)
    if left_snr >= 2.2 or right_snr >= 2.2:
        return False
    if (center_snr - max(left_snr, right_snr)) < 2.0:
        return False
    return True


def analyze_image_array(
    data: np.ndarray,
    bayer_pattern: str | None = None,
    thresh_sigma: float = 3.5,
) -> RawFrameMetrics:
    """Run SEP background subtraction and source extraction on a 2D/OSC/RGB FITS array."""
    lum, pixel_scale = extract_luminance(data, bayer_pattern=bayer_pattern)
    h, w = lum.shape
    # 96px background mesh for standard 2-26 MP sensors; scales smoothly up to 192px for 61 MP full-frame
    bw = min(max(16, w // 4), min(192, max(96, w // 32)))
    bh = min(max(16, h // 4), min(192, max(96, h // 32)))

    bkg = sep.Background(lum, bw=bw, bh=bh, fw=3, fh=3)
    bkg_map = bkg.back()
    rms_map = bkg.rms()
    data_sub = np.ascontiguousarray(lum - bkg_map, dtype=np.float32)

    median_adu = float(bkg.globalback)
    bg_rms = float(bkg.globalrms)
    bg_spatial_std = float(np.std(bkg_map))

    # Localized background noise variance / patchiness: compares 95th vs 20th percentile
    # of the 2D local RMS noise map relative to median RMS to catch wispy cloud edges
    # and post-obstruction noisy/patchy patches even when global median ADU barely shifts.
    rms_p50 = float(np.median(rms_map))
    rms_p95 = float(np.percentile(rms_map, 95.0))
    rms_p20 = float(np.percentile(rms_map, 20.0))
    bg_noise_patchiness = max(0.0, (rms_p95 - rms_p20) / max(rms_p50, 1e-5))

    # Measure localized background peak deviation on the outer 15% border ring so
    # obstructions (roof beams, trees, patchy cloud bands) are caught immediately on entry
    # while centered bright nebulae (M42, M31) + dithering shifts never false-trigger.
    bkg_p50 = float(np.median(bkg_map))
    my, mx = max(1, int(h * 0.15)), max(1, int(w * 0.15))
    if h >= 8 and w >= 8 and (2 * my < h) and (2 * mx < w):
        border_mask = np.ones((h, w), dtype=bool)
        border_mask[my : h - my, mx : w - mx] = False
        sample_region = bkg_map[border_mask]
    else:
        sample_region = bkg_map
    max_dev = max(float(sample_region.max()) - bkg_p50, bkg_p50 - float(sample_region.min()))
    bg_peak_sigma = max_dev / max(bg_rms, 1e-5)

    # Ensure sufficient SEP internal pixel buffer for dense star fields (up to 61 MP full-frame)
    _ensure_sep_pixstack(h * w // 4)

    err_val = max(bg_rms, 1e-5)
    # On 2x2 superpixel-binned Bayer frames, 3 superpixels = 12 raw pixels (catches undersampled
    # wide-field stars while staying immune to single hot pixels); mono stays at 4 pixels.
    min_star_area = 3 if pixel_scale >= 2.0 else 4
    try:
        objects = sep.extract(
            data_sub,
            thresh=thresh_sigma,
            err=err_val,
            minarea=min_star_area,
            deblend_cont=0.005,
        )
    except Exception:
        objects = np.empty(0)

    if len(objects) > 0:
        a = objects["a"]
        b = objects["b"]
        flags = objects["flag"]
        valid = (b > 0.3) & (a < 25.0) & (flags < 8)
        stars = objects[valid]
    else:
        stars = objects

    star_count = int(len(stars))
    fwhm_px: float | None = None
    hfr_px: float | None = None
    eccentricity: float | None = None

    if star_count > 0:
        a_s = stars["a"]
        b_s = stars["b"]
        sigma_px = np.sqrt(0.5 * (a_s * a_s + b_s * b_s))
        fwhm_px = round(float(np.median(2.35482 * sigma_px) * pixel_scale), 3)

        try:
            r_half, r_flags = sep.flux_radius(
                data_sub,
                stars["x"],
                stars["y"],
                6.0 * np.maximum(a_s, 1.0),
                0.5,
                subpix=5,
            )
            good_r = r_half[(r_flags == 0) & np.isfinite(r_half) & (r_half > 0.0) & (r_half < 30.0)]
            if len(good_r) > 0:
                hfr_px = round(float(np.median(good_r) * pixel_scale), 3)
            else:
                hfr_px = round(fwhm_px * 0.5, 3)
        except Exception:
            hfr_px = round(fwhm_px * 0.5, 3)

        ratio = np.clip(b_s / np.maximum(a_s, 1e-6), 0.0, 1.0)
        ecc = np.sqrt(np.clip(1.0 - ratio * ratio, 0.0, 1.0))
        eccentricity = round(float(np.median(ecc)), 3)

    has_trail = detect_satellite_trail(data_sub, bg_rms)

    return RawFrameMetrics(
        star_count=star_count,
        median_adu=round(median_adu, 2),
        bg_rms=round(bg_rms, 3),
        bg_spatial_std=round(bg_spatial_std, 3),
        bg_peak_sigma=round(bg_peak_sigma, 3),
        bg_noise_patchiness=round(bg_noise_patchiness, 4),
        fwhm_px=fwhm_px,
        hfr_px=hfr_px,
        eccentricity=eccentricity,
        analyzed_at=_utc_now_iso(),
        has_satellite_trail=has_trail,
    )


def analyze_fits_file(
    file_path: str | Path,
    session_id: int | None = None,
    forced_frame_type: str | None = None,
) -> tuple[FrameRecord, np.ndarray | None]:
    """Parse FITS headers and compute SEP metrics for a single FITS file.

    Returns ``(FrameRecord, raw_image_data)`` so callers can generate thumbnails
    without opening the FITS file twice. Non-LIGHT frames (e.g. FLAT/DARK/BIAS),
    including those explicitly tagged via ``forced_frame_type``, receive fast
    median/RMS stats without SEP star extraction.
    """
    header, raw_data = load_fits_frame(file_path, load_data=True)
    effective_frame_type = (
        forced_frame_type.strip().upper()
        if forced_frame_type and forced_frame_type.strip()
        else header.frame_type
    )
    record = FrameRecord(
        session_id=session_id,
        file_path=header.file_path,
        file_name=header.file_name,
        frame_type=effective_frame_type,
        target_name=header.target_name,
        filter_name=header.filter_name,
        telescope_name=header.telescope_name,
        exposure_s=header.exposure_s,
        gain=header.gain,
        offset_val=header.offset_val,
        sensor_temp_c=header.sensor_temp_c,
        date_obs=header.date_obs,
        obs_night=header.obs_night,
        bayer_pattern=header.bayer_pattern,
        width=header.width,
        height=header.height,
        pixel_scale_arcsec=header.pixel_scale_arcsec,
        camera_name=header.camera_name,
        focal_length_mm=header.focal_length_mm,
        rotator_deg=header.rotator_deg,
        focus_pos=header.focus_pos,
        binning=header.binning,
        ra_deg=header.ra_deg,
        dec_deg=header.dec_deg,
        fov_w_deg=header.fov_w_deg,
        fov_h_deg=header.fov_h_deg,
        mosaic_panel=header.header_panel,
        status="PENDING",
    )

    if raw_data is None:
        if record.frame_type not in ("LIGHT", "UNKNOWN"):
            # Compressed XISF or header-only calibration frame: still index and accept for export
            record.star_count = 0
            record.faint_cloud_score = 0.0
            record.bg_peak_sigma = 0.0
            record.status = "ACCEPTED"
            record.analyzed_at = _utc_now_iso()
        return record, None

    if record.frame_type in ("LIGHT", "UNKNOWN"):
        metrics = analyze_image_array(raw_data, bayer_pattern=header.bayer_pattern)
        record.star_count = metrics.star_count
        record.median_adu = metrics.median_adu
        record.bg_rms = metrics.bg_rms
        record.bg_spatial_std = metrics.bg_spatial_std
        record.bg_peak_sigma = metrics.bg_peak_sigma
        record.bg_noise_patchiness = metrics.bg_noise_patchiness
        record.fwhm_px = metrics.fwhm_px
        record.hfr_px = metrics.hfr_px
        record.eccentricity = metrics.eccentricity
        record.has_satellite_trail = metrics.has_satellite_trail
        record.analyzed_at = metrics.analyzed_at
    else:
        # Calibration frames (FLAT/DARK/BIAS): fast stats only, never culled by star count
        lum, _ = extract_luminance(raw_data, bayer_pattern=header.bayer_pattern)
        med = float(np.median(lum))
        mad = float(np.median(np.abs(lum - med)))
        record.median_adu = round(med, 2)
        record.bg_rms = round(1.4826 * mad, 3)
        record.bg_peak_sigma = 0.0
        record.star_count = 0
        record.faint_cloud_score = 0.0
        record.status = "ACCEPTED"
        record.analyzed_at = _utc_now_iso()

    return record, raw_data


def _partition_light_groups(frames: Sequence[FrameRecord]) -> list[list[FrameRecord]]:
    """Group analyzed LIGHT frames by ``(target_name, mosaic_panel, filter_name, round(exposure_s))``."""
    analyzed_lights = [
        f
        for f in frames
        if f.frame_type in ("LIGHT", "UNKNOWN")
        and f.median_adu is not None
        and f.bg_rms is not None
        and f.star_count is not None
    ]
    if not analyzed_lights:
        return []

    subgroups: dict[tuple[str, str, str, int], list[FrameRecord]] = defaultdict(list)
    for frame in analyzed_lights:
        subgroups[_frame_group_key(frame)].append(frame)

    return list(subgroups.values())


def compute_relative_cloud_scores(
    frames: Sequence[FrameRecord],
    spatial_stds: Mapping[str, float] | None = None,
    drift_compensation: bool = False,
    drift_window: int = 9,
) -> None:
    """Compute relative faint-cloud & localized-obstruction scores across LIGHT frames in-place.

    Automatically assigns FOV-aware mosaic panels (when multiple spatial pointings exist)
    before comparing each frame against the best-quartile reference frames within its
    ``(target_name, mosaic_panel, filter_name, round(exposure_s))`` subgroup so bright
    galactic cores never contaminate faint outer-disk panels.
    """
    assign_mosaic_panels(frames)
    for group in _partition_light_groups(frames):
        stars_arr = np.array([float(f.star_count or 0) for f in group], dtype=np.float64)
        med_arr = np.array([float(f.median_adu or 0.0) for f in group], dtype=np.float64)
        rms_arr = np.array([float(f.bg_rms or 0.0) for f in group], dtype=np.float64)

        spatial_vals = []
        peak_vals = []
        for f in group:
            s_val = f.bg_spatial_std
            if s_val is None and spatial_stds is not None:
                s_val = spatial_stds.get(f.file_path)
            spatial_vals.append(float(s_val) if s_val is not None else 0.0)
            peak_vals.append(float(f.bg_peak_sigma) if f.bg_peak_sigma is not None else 0.0)

        spatial_arr = np.array(spatial_vals, dtype=np.float64)
        peak_arr = np.array(peak_vals, dtype=np.float64)

        ref_stars = float(np.percentile(stars_arr, 80))
        ref_med = float(np.percentile(med_arr, 20))
        ref_rms = float(np.percentile(rms_arr, 20))
        ref_spatial = float(np.percentile(spatial_arr, 20))
        ref_peak = float(np.percentile(peak_arr, 20))

        local_med_map: dict[int, float] = {}
        local_rms_map: dict[int, float] = {}
        local_stars_map: dict[int, float] = {}
        if drift_compensation and len(group) >= 3:
            local_med_map, local_rms_map, local_stars_map = _compute_rolling_median_baselines(
                group, window=drift_window
            )

        for idx, (frame, s_val, p_val) in enumerate(zip(group, spatial_vals, peak_vals)):
            base_med = local_med_map.get(idx, ref_med) if drift_compensation else ref_med
            base_rms = local_rms_map.get(idx, ref_rms) if drift_compensation else ref_rms
            base_stars = local_stars_map.get(idx, ref_stars) if drift_compensation else ref_stars

            med_ratio = max(0.0, (float(frame.median_adu or 0.0) - base_med) / max(base_med, 1.0))
            rms_ratio = max(0.0, (float(frame.bg_rms or 0.0) - base_rms) / max(base_rms, 1.0))
            star_drop = (
                max(0.0, (base_stars - float(frame.star_count or 0)) / max(base_stars, 1.0))
                if base_stars > 0
                else 0.0
            )
            spatial_ratio = (
                max(0.0, (s_val - ref_spatial) / max(base_rms, 1.0))
                if s_val > 0.0
                else 0.0
            )
            peak_excess = max(0.0, p_val - ref_peak) if p_val > 0.0 else 0.0

            score = (
                4.0 * med_ratio
                + 3.0 * rms_ratio
                + 4.0 * star_drop
                + 0.5 * min(spatial_ratio, 4.0)
                + 0.35 * min(peak_excess, 15.0)
            )
            frame.faint_cloud_score = round(float(score), 2)

    compute_quality_scores(frames)


def compute_quality_scores(frames: Sequence[FrameRecord]) -> None:
    """Compute a continuous 0-100 weighted ``quality_score`` per LIGHT group in-place.

    Combines normalized star count (30%), FWHM/HFR sharpness (30%), star roundness /
    eccentricity (20%), and faint-cloud sky clarity (20%) so users can rank or weight
    accepted sub-frames from best to worst without harsher binary rejections.
    """
    for group in _partition_light_groups(frames):
        stars_arr = np.array([float(f.star_count or 0) for f in group], dtype=np.float64)
        ref_stars = float(np.percentile(stars_arr, 90.0)) if stars_arr.size > 0 else 0.0

        fwhm_list = [
            float(f.fwhm_px) if f.fwhm_px is not None else float(f.hfr_px) * 2.0
            for f in group
            if f.fwhm_px is not None or f.hfr_px is not None
        ]
        ref_fwhm = (
            float(np.percentile(np.array(fwhm_list, dtype=np.float64), 15.0))
            if fwhm_list
            else None
        )

        patch_list = [
            float(f.bg_noise_patchiness)
            for f in group
            if f.bg_noise_patchiness is not None
        ]
        ref_patch = (
            float(np.percentile(np.array(patch_list, dtype=np.float64), 25.0))
            if patch_list
            else None
        )

        for frame in group:
            weighted_sum = 0.0
            weight_total = 0.0

            # 1. Star Count (30%)
            if frame.star_count is not None:
                if ref_stars > 0:
                    star_sub = float(np.clip(float(frame.star_count) / ref_stars, 0.0, 1.0))
                else:
                    star_sub = 0.0
                weighted_sum += 0.30 * star_sub
                weight_total += 0.30

            # 2. Sharpness — FWHM / HFR (30%)
            fwhm_val = (
                float(frame.fwhm_px)
                if frame.fwhm_px is not None
                else (float(frame.hfr_px) * 2.0 if frame.hfr_px is not None else None)
            )
            if fwhm_val is not None and ref_fwhm is not None:
                span = max(2.2, 0.75 * ref_fwhm)
                fwhm_sub = float(np.clip(1.0 - max(0.0, fwhm_val - ref_fwhm) / span, 0.0, 1.0))
                weighted_sum += 0.30 * fwhm_sub
                weight_total += 0.30

            # 3. Roundness — Eccentricity (20%)
            if frame.eccentricity is not None:
                ecc_sub = float(np.clip(1.0 - max(0.0, float(frame.eccentricity) - 0.35) / 0.45, 0.0, 1.0))
                weighted_sum += 0.20 * ecc_sub
                weight_total += 0.20

            # 4. Sky Clarity — Faint-Cloud Score (20%)
            if frame.faint_cloud_score is not None:
                cloud_sub = float(
                    np.clip(1.0 - max(0.0, float(frame.faint_cloud_score) - 0.15) / 2.85, 0.0, 1.0)
                )
                weighted_sum += 0.20 * cloud_sub
                weight_total += 0.20

            raw = (100.0 * weighted_sum / weight_total) if weight_total > 0.0 else 0.0

            # Gentle penalty for localized sky noise patchiness above baseline
            if ref_patch is not None and frame.bg_noise_patchiness is not None:
                p_excess = max(0.0, float(frame.bg_noise_patchiness) - ref_patch - 0.08)
                raw -= min(12.0, p_excess * 25.0)

            if frame.star_count == 0:
                raw = min(raw, 15.0)

            frame.quality_score = round(float(np.clip(raw, 0.0, 100.0)), 1)


def _robust_spread(values: np.ndarray) -> tuple[float, float, float, float, float]:
    """Return ``(median, q1, q3, iqr, sigma_mad)`` for a 1D array."""
    med = float(np.median(values))
    q1, q3 = (float(x) for x in np.percentile(values, (25.0, 75.0)))
    iqr = max(0.0, q3 - q1)
    mad = float(np.median(np.abs(values - med)))
    sigma_mad = 1.4826 * mad
    return med, q1, q3, iqr, sigma_mad


def _effective_sigma_spread(sigma_mad: float, iqr: float, floor: float) -> float:
    """Return ``1.4826*MAD``, falling back to ``IQR/1.349`` or a small floor when spread is near zero."""
    if sigma_mad > 1e-6:
        return sigma_mad
    if iqr > 1e-6:
        return iqr / 1.349
    return max(floor, 1e-6)


def compute_auto_thresholds(
    frames: Sequence[FrameRecord],
    config: ThresholdConfig,
) -> EffectiveThresholds:
    """Derive robust MAD/IQR-based culling thresholds scaled by ``config.sigma_multiplier``."""
    k = float(np.clip(config.sigma_multiplier, 0.5, 6.0))
    iqr_k = 1.5 * (k / 2.5)

    lights = [
        f
        for f in frames
        if f.frame_type in ("LIGHT", "UNKNOWN") and f.star_count is not None
    ]
    group_label = format_filter_exposure_group(lights[0]) if lights else ""
    if len(lights) < 3:
        return EffectiveThresholds(
            auto_mode=True,
            min_star_count=config.min_star_count,
            max_median_adu=config.max_median_adu,
            max_fwhm_px=config.max_fwhm_px,
            max_eccentricity=config.max_eccentricity,
            max_faint_cloud=config.max_faint_cloud,
            sigma_multiplier=k,
            drift_compensation=config.drift_compensation,
            group_label=group_label,
        )

    stars = np.array([float(f.star_count) for f in lights if f.star_count is not None], dtype=np.float64)
    med_s, q1_s, _q3_s, iqr_s, mad_s = _robust_spread(stars)
    spread_s = _effective_sigma_spread(mad_s, iqr_s, floor=max(1.0, med_s * 0.02))
    # Dithering headroom scales smoothly with sigma multiplier (0.75 at balanced 2.5σ)
    dither_floor_frac = max(0.50, min(0.92, 1.0 - 0.10 * k))
    star_fence = min(q1_s - iqr_k * iqr_s, med_s - k * spread_s)
    min_stars = max(5, int(round(min(star_fence, med_s * dither_floor_frac))))

    medians = np.array([float(f.median_adu) for f in lights if f.median_adu is not None], dtype=np.float64)
    if medians.size > 0:
        med_m, _q1_m, q3_m, iqr_m, mad_m = _robust_spread(medians)
        spread_m = _effective_sigma_spread(mad_m, iqr_m, floor=max(1.0, med_m * 0.015))
        med_headroom = 1.0 + 0.06 * k  # 1.15 at balanced 2.5σ
        max_median = round(max(q3_m + iqr_k * iqr_m, med_m + k * spread_m, med_m * med_headroom), 1)
    else:
        max_median = config.max_median_adu

    fwhms = np.array([float(f.fwhm_px) for f in lights if f.fwhm_px is not None], dtype=np.float64)
    if fwhms.size > 0:
        med_f, _q1_f, q3_f, iqr_f, mad_f = _robust_spread(fwhms)
        spread_f = _effective_sigma_spread(mad_f, iqr_f, floor=0.12)
        fwhm_floor = 0.4 * k  # 1.0 px at balanced 2.5σ
        max_fwhm = round(max(q3_f + iqr_k * iqr_f, med_f + k * spread_f, med_f + fwhm_floor), 2)
    else:
        max_fwhm = config.max_fwhm_px

    eccs = np.array([float(f.eccentricity) for f in lights if f.eccentricity is not None], dtype=np.float64)
    if eccs.size > 0:
        med_e, _q1_e, q3_e, iqr_e, mad_e = _robust_spread(eccs)
        spread_e = _effective_sigma_spread(mad_e, iqr_e, floor=0.025)
        ecc_floor = min(0.80, max(0.52, 0.45 + 0.08 * k))  # 0.65 at balanced 2.5σ
        max_ecc = round(min(0.95, max(ecc_floor, q3_e + iqr_k * iqr_e, med_e + k * spread_e)), 2)
    else:
        max_ecc = config.max_eccentricity

    clouds = np.array(
        [float(f.faint_cloud_score) for f in lights if f.faint_cloud_score is not None],
        dtype=np.float64,
    )
    if clouds.size > 0:
        # Adaptive faint-cloud cutoff anchored to the cleanest half of this group, scaled by sigma
        sorted_clouds = np.sort(clouds)
        clean_count = max(3, len(sorted_clouds) // 2)
        clean_subset = sorted_clouds[:clean_count]
        ref_med = float(np.median(clean_subset))
        ref_mad = 1.4826 * float(np.median(np.abs(clean_subset - ref_med)))
        cloud_scale = k / 2.5
        adaptive_cloud = max(1.50 * cloud_scale, ref_med + (4.0 * cloud_scale) * ref_mad)
        max_cloud = round(min(5.00, max(0.60, adaptive_cloud)), 2)
    else:
        max_cloud = max(1.50 * (k / 2.5), config.max_faint_cloud)

    return EffectiveThresholds(
        auto_mode=True,
        min_star_count=min_stars,
        max_median_adu=max_median,
        max_fwhm_px=max_fwhm,
        max_eccentricity=max_ecc,
        max_faint_cloud=max_cloud,
        sigma_multiplier=k,
        drift_compensation=config.drift_compensation,
        group_label=group_label,
    )


def _apply_thresholds_to_group(
    group: Sequence[FrameRecord],
    effective: EffectiveThresholds,
    respect_locked: bool,
    ref_peak_sigma: float | None = None,
    drift_window: int = 9,
    reject_satellite_trails: bool = False,
) -> None:
    # Precompute eccentricity group baseline for subtle Elongated badge detection
    ecc_vals = np.array(
        [
            float(f.eccentricity)
            for f in group
            if f.frame_type in ("LIGHT", "UNKNOWN") and f.eccentricity is not None
        ],
        dtype=np.float64,
    )
    ecc_spike_cutoff: float | None = None
    if ecc_vals.size >= 3:
        med_e, _q1_e, _q3_e, iqr_e, mad_e = _robust_spread(ecc_vals)
        spread_e = _effective_sigma_spread(mad_e, iqr_e, floor=0.025)
        ecc_spike_cutoff = max(0.55, med_e + max(0.12, effective.sigma_multiplier * spread_e))

    # Optional per-night time-series trendline for sky-brightness drift compensation
    local_med_map: dict[int, float] = {}
    local_rms_map: dict[int, float] = {}
    local_stars_map: dict[int, float] = {}
    drift_residual_limit: float | None = None
    if effective.auto_mode and effective.drift_compensation and len(group) >= 3:
        local_med_map, local_rms_map, local_stars_map = _compute_rolling_median_baselines(
            group, window=drift_window
        )
        residuals = np.array(
            [
                float(group[i].median_adu or 0.0) - local_med_map[i]
                for i in range(len(group))
                if group[i].frame_type in ("LIGHT", "UNKNOWN") and group[i].median_adu is not None
            ],
            dtype=np.float64,
        )
        if residuals.size >= 3:
            _med_r, _q1_r, q3_r, iqr_r, mad_r = _robust_spread(residuals)
            global_med = float(np.median(list(local_med_map.values())))
            spread_r = _effective_sigma_spread(mad_r, iqr_r, floor=max(5.0, global_med * 0.015))
            k = effective.sigma_multiplier
            iqr_k = 1.5 * (k / 2.5)
            drift_residual_limit = max(q3_r + iqr_k * iqr_r, k * spread_r, global_med * (0.04 * k))

    # Group baselines for localized patchy-sky noise variance and twilight/clearing softening
    k_val = effective.sigma_multiplier
    iqr_k_val = 1.5 * (k_val / 2.5)
    light_stars_arr = np.array(
        [float(f.star_count) for f in group if f.frame_type in ("LIGHT", "UNKNOWN") and f.star_count is not None],
        dtype=np.float64,
    )
    group_ref_stars = float(np.percentile(light_stars_arr, 80.0)) if light_stars_arr.size > 0 else 0.0
    light_rms_arr = np.array(
        [float(f.bg_rms) for f in group if f.frame_type in ("LIGHT", "UNKNOWN") and f.bg_rms is not None],
        dtype=np.float64,
    )
    group_ref_rms = float(np.percentile(light_rms_arr, 25.0)) if light_rms_arr.size > 0 else 0.0

    patch_vals = np.array(
        [
            float(f.bg_noise_patchiness)
            for f in group
            if f.frame_type in ("LIGHT", "UNKNOWN") and f.bg_noise_patchiness is not None
        ],
        dtype=np.float64,
    )
    patchy_med: float | None = None
    patchy_cutoff: float | None = None
    if effective.auto_mode and patch_vals.size >= 3:
        med_p, _q1_p, q3_p, iqr_p, mad_p = _robust_spread(patch_vals)
        spread_p = _effective_sigma_spread(mad_p, iqr_p, floor=0.03)
        patchy_med = med_p
        patchy_cutoff = max(
            0.28,
            q3_p + iqr_k_val * iqr_p,
            med_p + k_val * spread_p,
            med_p + 0.18 * (k_val / 2.5),
        )

    for idx, frame in enumerate(group):
        if frame.frame_type not in ("LIGHT", "UNKNOWN"):
            frame.is_elongated = False
            continue

        # Elongation badge updates regardless of manual lock so tracking/wind bumps stay visible
        is_elong = False
        if frame.eccentricity is not None:
            if frame.eccentricity > effective.max_eccentricity:
                is_elong = True
            elif ecc_spike_cutoff is not None and frame.eccentricity >= ecc_spike_cutoff:
                is_elong = True
        frame.is_elongated = is_elong

        if respect_locked and frame.status_locked:
            continue
        if frame.star_count is None and frame.median_adu is None:
            frame.status = "PENDING"
            frame.reject_reasons = []
            continue

        reasons: list[str] = []
        low_stars_flagged = False
        high_median_flagged = False
        obstruction_flagged = False
        patchy_flagged = False

        if frame.star_count is not None and frame.star_count < effective.min_star_count:
            reasons.append(f"Low stars ({frame.star_count} < {effective.min_star_count})")
            low_stars_flagged = True

        if frame.median_adu is not None:
            if drift_residual_limit is not None and idx in local_med_map:
                local_base = local_med_map[idx]
                local_limit = local_base + drift_residual_limit
                if frame.median_adu > local_limit:
                    reasons.append(
                        f"High median vs drift baseline ({frame.median_adu:.0f} > {local_limit:.0f} local)"
                    )
                    high_median_flagged = True
            elif frame.median_adu > effective.max_median_adu:
                reasons.append(f"High median ({frame.median_adu:.0f} > {effective.max_median_adu:.0f})")
                high_median_flagged = True

        if frame.fwhm_px is not None and frame.fwhm_px > effective.max_fwhm_px:
            reasons.append(f"High FWHM ({frame.fwhm_px:.2f} > {effective.max_fwhm_px:.2f})")
        if frame.eccentricity is not None and frame.eccentricity > effective.max_eccentricity:
            reasons.append(
                f"High eccentricity ({frame.eccentricity:.2f} > {effective.max_eccentricity:.2f})"
            )
        if (
            effective.auto_mode
            and ref_peak_sigma is not None
            and frame.bg_peak_sigma is not None
            and (frame.bg_peak_sigma - ref_peak_sigma) >= OBSTRUCTION_PEAK_EXCESS_SIGMA
        ):
            reasons.append(
                f"Local obstruction / gradient ({frame.bg_peak_sigma:.1f}σ vs {ref_peak_sigma:.1f}σ ref)"
            )
            obstruction_flagged = True

        # Localized background noise variance / patchiness check (catches wispy cloud edges & post-obstruction spikes)
        if (
            effective.auto_mode
            and patchy_cutoff is not None
            and patchy_med is not None
            and frame.bg_noise_patchiness is not None
        ):
            ref_rms_local = local_rms_map.get(idx, group_ref_rms)
            rms_jump = (
                frame.bg_rms is not None
                and ref_rms_local > 0
                and frame.bg_rms > ref_rms_local * (1.0 + 0.18 * (k_val / 2.5))
            )
            if frame.bg_noise_patchiness > patchy_cutoff or (
                rms_jump and frame.bg_noise_patchiness > max(0.22, patchy_med + 0.10)
            ):
                reasons.append(
                    f"Patchy / noisy sky ({frame.bg_noise_patchiness:.2f} vs {patchy_med:.2f} ref)"
                )
                patchy_flagged = True

        if (
            frame.faint_cloud_score is not None
            and frame.faint_cloud_score > effective.max_faint_cloud
        ):
            # Soften rigid faint-cloud cutoff during clean twilight/clearing windows when stars,
            # background noise, and sky uniformity remain solid relative to the session/drift trendline.
            ref_stars_now = local_stars_map.get(idx, group_ref_stars)
            ref_rms_now = local_rms_map.get(idx, group_ref_rms)
            mild_sky_glow = (
                effective.auto_mode
                and frame.faint_cloud_score <= effective.max_faint_cloud * 1.45
                and not low_stars_flagged
                and not high_median_flagged
                and not obstruction_flagged
                and not patchy_flagged
                and frame.star_count is not None
                and ref_stars_now > 0
                and frame.star_count >= ref_stars_now * 0.88
                and frame.bg_rms is not None
                and ref_rms_now > 0
                and frame.bg_rms <= ref_rms_now * 1.15
            )
            if not mild_sky_glow:
                reasons.append(
                    f"Faint cloud ({frame.faint_cloud_score:.2f} > {effective.max_faint_cloud:.2f})"
                )

        if reject_satellite_trails and frame.has_satellite_trail:
            reasons.append("Satellite / airplane trail detected")

        frame.reject_reasons = reasons
        frame.status = "REJECTED" if reasons else "ACCEPTED"


def evaluate_thresholds(
    frames: Sequence[FrameRecord],
    config: ThresholdConfig,
    respect_locked: bool = True,
) -> EffectiveThresholds:
    """Evaluate Auto (per target/panel/filter/exposure) or Manual thresholds across ``frames`` in-place."""
    assign_mosaic_panels(frames)
    compute_quality_scores(frames)
    if not config.auto_mode:
        target_grp = (config.target_group_key or "").strip()
        manual_eff = EffectiveThresholds(
            auto_mode=False,
            min_star_count=config.min_star_count,
            max_median_adu=config.max_median_adu,
            max_fwhm_px=config.max_fwhm_px,
            max_eccentricity=config.max_eccentricity,
            max_faint_cloud=config.max_faint_cloud,
            sigma_multiplier=config.sigma_multiplier,
            drift_compensation=False,
            group_label=target_grp,
        )
        if target_grp:
            scoped = [
                f
                for f in frames
                if f.frame_type in ("LIGHT", "UNKNOWN")
                and format_filter_exposure_group(f) == target_grp
            ]
            _apply_thresholds_to_group(
                scoped,
                manual_eff,
                respect_locked=respect_locked,
                reject_satellite_trails=config.reject_satellite_trails,
            )
        else:
            _apply_thresholds_to_group(
                frames,
                manual_eff,
                respect_locked=respect_locked,
                reject_satellite_trails=config.reject_satellite_trails,
            )
        return manual_eff

    groups = _partition_light_groups(frames)
    if not groups:
        fallback = compute_auto_thresholds(frames, config)
        _apply_thresholds_to_group(
            frames,
            fallback,
            respect_locked=respect_locked,
            drift_window=config.drift_window,
            reject_satellite_trails=config.reject_satellite_trails,
        )
        return fallback

    primary_eff: EffectiveThresholds | None = None
    primary_size = -1
    group_thresholds_map: dict[str, EffectiveThresholds] = {}

    for group in groups:
        eff = compute_auto_thresholds(group, config)
        peak_vals = [float(f.bg_peak_sigma) for f in group if f.bg_peak_sigma is not None]
        ref_peak = float(np.percentile(peak_vals, 20)) if peak_vals else None
        _apply_thresholds_to_group(
            group,
            eff,
            respect_locked=respect_locked,
            ref_peak_sigma=ref_peak,
            drift_window=config.drift_window,
            reject_satellite_trails=config.reject_satellite_trails,
        )
        label = eff.group_label or format_filter_exposure_group(group[0])
        if label in group_thresholds_map and group[0].target_name:
            label = f"{group[0].target_name} · {label}"
        eff.group_label = label
        group_thresholds_map[label] = eff

        if len(group) > primary_size:
            primary_size = len(group)
            primary_eff = eff

    # Handle any unanalyzed LIGHT frames not included in analyzed groups
    for frame in frames:
        if frame.frame_type in ("LIGHT", "UNKNOWN") and frame.star_count is None and frame.median_adu is None:
            if not (respect_locked and frame.status_locked):
                frame.status = "PENDING"
                frame.reject_reasons = []
                frame.is_elongated = False

    assert primary_eff is not None
    primary_eff.group_thresholds = group_thresholds_map
    return primary_eff

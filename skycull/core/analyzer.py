"""SEP-based star detection, background/faint-cloud & obstruction scoring, and Auto/Manual culling."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import threading

import numpy as np
import sep

from skycull.core.fits_parser import extract_luminance, load_fits_frame
from skycull.core.models import EffectiveThresholds, FrameRecord, ThresholdConfig

OBSTRUCTION_PEAK_EXCESS_SIGMA = 2.5
_SEP_PIXSTACK_LOCK = threading.Lock()
_SEP_PIXSTACK_CURRENT = 0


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
    """Single-frame photometric, background-uniformity, and star-profile measurements from SEP."""

    star_count: int
    median_adu: float
    bg_rms: float
    bg_spatial_std: float
    bg_peak_sigma: float
    fwhm_px: float | None
    hfr_px: float | None
    eccentricity: float | None
    analyzed_at: str


def format_filter_exposure_group(frame: FrameRecord) -> str:
    """Return a concise human label for a frame's ``(FILTER, EXPTIME)`` group (e.g. ``L 30s``, ``Ha 180s``)."""
    flt = (frame.filter_name or "").strip() or "NoFilter"
    if frame.exposure_s is not None and np.isfinite(frame.exposure_s):
        exp_int = int(round(float(frame.exposure_s)))
        return f"{flt} {exp_int}s"
    return flt


def _frame_group_key(frame: FrameRecord) -> tuple[str, str, int]:
    """Group key isolating distinct targets, filters, and integer-rounded exposure lengths."""
    return (
        (frame.target_name or "").strip().upper(),
        (frame.filter_name or "").strip().upper(),
        int(round(float(frame.exposure_s or 0.0))),
    )


def _chronological_sort_key(frame: FrameRecord) -> tuple[str, str]:
    """Stable chronological ordering key using DATE-OBS (falling back to filename)."""
    return ((frame.date_obs or "").strip(), (frame.file_name or "").lower())


def _compute_rolling_median_baselines(
    group: Sequence[FrameRecord],
    window: int = 9,
) -> tuple[dict[int, float], dict[int, float]]:
    """Compute local rolling median baselines for ``median_adu`` and ``bg_rms`` in chronological order.

    Returns ``(local_med_by_idx, local_rms_by_idx)`` keyed by each frame's index in ``group``.
    """
    n = len(group)
    if n == 0:
        return {}, {}

    order = sorted(range(n), key=lambda i: _chronological_sort_key(group[i]))
    meds_sorted = np.array([float(group[i].median_adu or 0.0) for i in order], dtype=np.float64)
    rms_sorted = np.array([float(group[i].bg_rms or 0.0) for i in order], dtype=np.float64)

    win = max(3, int(window))
    if win % 2 == 0:
        win += 1
    half = win // 2

    local_med_by_idx: dict[int, float] = {}
    local_rms_by_idx: dict[int, float] = {}
    for pos, orig_idx in enumerate(order):
        lo = max(0, pos - half)
        hi = min(n, pos + half + 1)
        local_med_by_idx[orig_idx] = float(np.median(meds_sorted[lo:hi]))
        local_rms_by_idx[orig_idx] = float(np.median(rms_sorted[lo:hi]))
    return local_med_by_idx, local_rms_by_idx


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
    data_sub = np.ascontiguousarray(lum - bkg_map, dtype=np.float32)

    median_adu = float(bkg.globalback)
    bg_rms = float(bkg.globalrms)
    bg_spatial_std = float(np.std(bkg_map))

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

    return RawFrameMetrics(
        star_count=star_count,
        median_adu=round(median_adu, 2),
        bg_rms=round(bg_rms, 3),
        bg_spatial_std=round(bg_spatial_std, 3),
        bg_peak_sigma=round(bg_peak_sigma, 3),
        fwhm_px=fwhm_px,
        hfr_px=hfr_px,
        eccentricity=eccentricity,
        analyzed_at=_utc_now_iso(),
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
        record.fwhm_px = metrics.fwhm_px
        record.hfr_px = metrics.hfr_px
        record.eccentricity = metrics.eccentricity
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
    """Group analyzed LIGHT frames by ``(target_name, filter_name, round(exposure_s))``."""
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

    subgroups: dict[tuple[str, str, int], list[FrameRecord]] = defaultdict(list)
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

    Each frame is compared against the best-quartile reference frames within its
    ``(target_name, filter_name, round(exposure_s))`` subgroup so distinct objects,
    filters, or exposure times never contaminate each other. When ``drift_compensation=True``,
    background median and RMS ratios are measured relative to a chronological local rolling
    median baseline (default 9 neighbors) so gradual sky-brightness drift as a target rises
    or sets does not trigger false faint-cloud scores while sudden cloud spikes still do.
    """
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
        if drift_compensation and len(group) >= 3:
            local_med_map, local_rms_map = _compute_rolling_median_baselines(
                group, window=drift_window
            )

        for idx, (frame, s_val, p_val) in enumerate(zip(group, spatial_vals, peak_vals)):
            base_med = local_med_map.get(idx, ref_med) if drift_compensation else ref_med
            base_rms = local_rms_map.get(idx, ref_rms) if drift_compensation else ref_rms

            med_ratio = max(0.0, (float(frame.median_adu or 0.0) - base_med) / max(base_med, 1.0))
            rms_ratio = max(0.0, (float(frame.bg_rms or 0.0) - base_rms) / max(base_rms, 1.0))
            star_drop = (
                max(0.0, (ref_stars - float(frame.star_count or 0)) / max(ref_stars, 1.0))
                if ref_stars > 0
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

    # Optional chronological rolling-median baseline for sky-brightness drift compensation
    local_med_map: dict[int, float] = {}
    drift_residual_limit: float | None = None
    if effective.auto_mode and effective.drift_compensation and len(group) >= 3:
        local_med_map, _ = _compute_rolling_median_baselines(group, window=drift_window)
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
        if frame.star_count is not None and frame.star_count < effective.min_star_count:
            reasons.append(f"Low stars ({frame.star_count} < {effective.min_star_count})")

        if frame.median_adu is not None:
            if drift_residual_limit is not None and idx in local_med_map:
                local_base = local_med_map[idx]
                local_limit = local_base + drift_residual_limit
                if frame.median_adu > local_limit:
                    reasons.append(
                        f"High median vs drift baseline ({frame.median_adu:.0f} > {local_limit:.0f} local)"
                    )
            elif frame.median_adu > effective.max_median_adu:
                reasons.append(f"High median ({frame.median_adu:.0f} > {effective.max_median_adu:.0f})")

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
        if (
            frame.faint_cloud_score is not None
            and frame.faint_cloud_score > effective.max_faint_cloud
        ):
            reasons.append(
                f"Faint cloud ({frame.faint_cloud_score:.2f} > {effective.max_faint_cloud:.2f})"
            )

        frame.reject_reasons = reasons
        frame.status = "REJECTED" if reasons else "ACCEPTED"


def evaluate_thresholds(
    frames: Sequence[FrameRecord],
    config: ThresholdConfig,
    respect_locked: bool = True,
) -> EffectiveThresholds:
    """Evaluate Auto (per target/filter/exposure) or Manual thresholds across ``frames`` in-place."""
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
            _apply_thresholds_to_group(scoped, manual_eff, respect_locked=respect_locked)
        else:
            _apply_thresholds_to_group(frames, manual_eff, respect_locked=respect_locked)
        return manual_eff

    groups = _partition_light_groups(frames)
    if not groups:
        fallback = compute_auto_thresholds(frames, config)
        _apply_thresholds_to_group(
            frames,
            fallback,
            respect_locked=respect_locked,
            drift_window=config.drift_window,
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

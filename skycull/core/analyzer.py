"""SEP-based star detection, background/faint-cloud & obstruction scoring, and Auto/Manual culling."""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

import numpy as np
import sep

from skycull.core.fits_parser import extract_luminance, load_fits_frame
from skycull.core.models import EffectiveThresholds, FrameRecord, ThresholdConfig

OBSTRUCTION_PEAK_EXCESS_SIGMA = 2.5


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


def _frame_group_key(frame: FrameRecord) -> tuple[str, str, float]:
    """Group key isolating distinct targets, filters, and exposure lengths."""
    return (
        (frame.target_name or "").strip().upper(),
        (frame.filter_name or "").strip().upper(),
        round(float(frame.exposure_s or 0.0), 1),
    )


def analyze_image_array(
    data: np.ndarray,
    bayer_pattern: str | None = None,
    thresh_sigma: float = 3.5,
) -> RawFrameMetrics:
    """Run SEP background subtraction and source extraction on a 2D/OSC/RGB FITS array."""
    lum, pixel_scale = extract_luminance(data, bayer_pattern=bayer_pattern)
    h, w = lum.shape
    # Larger 96px background mesh avoids absorbing bright extended nebula cores (e.g. M42)
    bw = min(96, max(16, w // 4))
    bh = min(96, max(16, h // 4))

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

    # Ensure sufficient SEP internal pixel buffer for dense star fields
    try:
        sep.set_extract_pixstack(max(300_000, min(2_000_000, h * w // 4)))
    except Exception:
        pass

    err_val = max(bg_rms, 1e-5)
    try:
        objects = sep.extract(
            data_sub,
            thresh=thresh_sigma,
            err=err_val,
            minarea=4,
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
    """Group analyzed LIGHT frames by ``(target_name, filter_name, exposure_s)``."""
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

    subgroups: dict[tuple[str, str, float], list[FrameRecord]] = defaultdict(list)
    for frame in analyzed_lights:
        subgroups[_frame_group_key(frame)].append(frame)

    groups: list[list[FrameRecord]] = []
    singletons: list[FrameRecord] = []
    for grp in subgroups.values():
        if len(grp) >= 2:
            groups.append(grp)
        else:
            singletons.extend(grp)
    if singletons:
        groups.append(analyzed_lights if len(analyzed_lights) >= 2 else singletons)
    return groups


def compute_relative_cloud_scores(
    frames: Sequence[FrameRecord],
    spatial_stds: Mapping[str, float] | None = None,
) -> None:
    """Compute relative faint-cloud & localized-obstruction scores across LIGHT frames in-place.

    Each frame is compared against the best-quartile reference frames within its
    ``(target_name, filter_name, exposure_s)`` subgroup so distinct objects or
    exposure times never contaminate each other:
      - Elevated background median relative to 20th-percentile reference
      - Elevated background RMS relative to 20th-percentile reference
      - Star-count drop relative to 80th-percentile reference
      - Spatial background gradient excess (wispy/partial cloud bands)
      - Localized peak background deviation (``bg_peak_sigma`` excess above 20th-percentile
        reference, catching roof beams / balcony obstructions from the first frame they enter
        while ignoring static bright nebulae)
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

        for frame, s_val, p_val in zip(group, spatial_vals, peak_vals):
            med_ratio = max(0.0, (float(frame.median_adu or 0.0) - ref_med) / max(ref_med, 1.0))
            rms_ratio = max(0.0, (float(frame.bg_rms or 0.0) - ref_rms) / max(ref_rms, 1.0))
            star_drop = (
                max(0.0, (ref_stars - float(frame.star_count or 0)) / max(ref_stars, 1.0))
                if ref_stars > 0
                else 0.0
            )
            spatial_ratio = (
                max(0.0, (s_val - ref_spatial) / max(ref_rms, 1.0))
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


def compute_auto_thresholds(
    frames: Sequence[FrameRecord],
    config: ThresholdConfig,
) -> EffectiveThresholds:
    """Derive robust MAD/IQR-based culling thresholds from a homogeneous group of LIGHT frames."""
    lights = [
        f
        for f in frames
        if f.frame_type in ("LIGHT", "UNKNOWN") and f.star_count is not None
    ]
    if len(lights) < 3:
        return EffectiveThresholds(
            auto_mode=True,
            min_star_count=config.min_star_count,
            max_median_adu=config.max_median_adu,
            max_fwhm_px=config.max_fwhm_px,
            max_eccentricity=config.max_eccentricity,
            max_faint_cloud=config.max_faint_cloud,
        )

    stars = np.array([float(f.star_count) for f in lights if f.star_count is not None], dtype=np.float64)
    med_s, q1_s, _q3_s, iqr_s, mad_s = _robust_spread(stars)
    # Allow >= 25% headroom below session median so normal dithering shifts don't trip Low stars
    star_fence = min(q1_s - 1.5 * iqr_s, med_s - 2.5 * mad_s)
    min_stars = max(5, int(round(min(star_fence, med_s * 0.75))))

    medians = np.array([float(f.median_adu) for f in lights if f.median_adu is not None], dtype=np.float64)
    if medians.size > 0:
        med_m, _q1_m, q3_m, iqr_m, mad_m = _robust_spread(medians)
        max_median = round(max(q3_m + 1.5 * iqr_m, med_m + 2.5 * mad_m, med_m * 1.15), 1)
    else:
        max_median = config.max_median_adu

    fwhms = np.array([float(f.fwhm_px) for f in lights if f.fwhm_px is not None], dtype=np.float64)
    if fwhms.size > 0:
        med_f, _q1_f, q3_f, iqr_f, mad_f = _robust_spread(fwhms)
        max_fwhm = round(max(q3_f + 1.5 * iqr_f, med_f + 2.5 * mad_f, med_f + 1.0), 2)
    else:
        max_fwhm = config.max_fwhm_px

    eccs = np.array([float(f.eccentricity) for f in lights if f.eccentricity is not None], dtype=np.float64)
    if eccs.size > 0:
        med_e, _q1_e, q3_e, iqr_e, mad_e = _robust_spread(eccs)
        max_ecc = round(min(0.95, max(0.65, q3_e + 1.5 * iqr_e, med_e + 2.5 * mad_e)), 2)
    else:
        max_ecc = config.max_eccentricity

    clouds = np.array(
        [float(f.faint_cloud_score) for f in lights if f.faint_cloud_score is not None],
        dtype=np.float64,
    )
    if clouds.size > 0:
        # Adaptive faint-cloud cutoff anchored to the cleanest half of this (target, filter, exposure) group
        sorted_clouds = np.sort(clouds)
        clean_count = max(3, len(sorted_clouds) // 2)
        clean_subset = sorted_clouds[:clean_count]
        ref_med = float(np.median(clean_subset))
        ref_mad = 1.4826 * float(np.median(np.abs(clean_subset - ref_med)))
        adaptive_cloud = max(1.50, ref_med + 4.0 * ref_mad)
        max_cloud = round(min(4.50, adaptive_cloud), 2)
    else:
        max_cloud = max(1.50, config.max_faint_cloud)

    return EffectiveThresholds(
        auto_mode=True,
        min_star_count=min_stars,
        max_median_adu=max_median,
        max_fwhm_px=max_fwhm,
        max_eccentricity=max_ecc,
        max_faint_cloud=max_cloud,
    )


def _apply_thresholds_to_group(
    group: Sequence[FrameRecord],
    effective: EffectiveThresholds,
    respect_locked: bool,
    ref_peak_sigma: float | None = None,
) -> None:
    for frame in group:
        if frame.frame_type not in ("LIGHT", "UNKNOWN"):
            continue
        if respect_locked and frame.status_locked:
            continue
        if frame.star_count is None and frame.median_adu is None:
            frame.status = "PENDING"
            frame.reject_reasons = []
            continue

        reasons: list[str] = []
        if frame.star_count is not None and frame.star_count < effective.min_star_count:
            reasons.append(f"Low stars ({frame.star_count} < {effective.min_star_count})")
        if frame.median_adu is not None and frame.median_adu > effective.max_median_adu:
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
        manual_eff = EffectiveThresholds(
            auto_mode=False,
            min_star_count=config.min_star_count,
            max_median_adu=config.max_median_adu,
            max_fwhm_px=config.max_fwhm_px,
            max_eccentricity=config.max_eccentricity,
            max_faint_cloud=config.max_faint_cloud,
        )
        _apply_thresholds_to_group(frames, manual_eff, respect_locked=respect_locked)
        return manual_eff

    groups = _partition_light_groups(frames)
    if not groups:
        fallback = compute_auto_thresholds(frames, config)
        _apply_thresholds_to_group(frames, fallback, respect_locked=respect_locked)
        return fallback

    primary_eff: EffectiveThresholds | None = None
    primary_size = -1
    for group in groups:
        eff = compute_auto_thresholds(group, config)
        peak_vals = [float(f.bg_peak_sigma) for f in group if f.bg_peak_sigma is not None]
        ref_peak = float(np.percentile(peak_vals, 20)) if peak_vals else None
        _apply_thresholds_to_group(
            group,
            eff,
            respect_locked=respect_locked,
            ref_peak_sigma=ref_peak,
        )
        if len(group) > primary_size:
            primary_size = len(group)
            primary_eff = eff

    # Handle any unanalyzed LIGHT frames not included in analyzed groups
    for frame in frames:
        if frame.frame_type in ("LIGHT", "UNKNOWN") and frame.star_count is None and frame.median_adu is None:
            if not (respect_locked and frame.status_locked):
                frame.status = "PENDING"
                frame.reject_reasons = []

    assert primary_eff is not None
    return primary_eff

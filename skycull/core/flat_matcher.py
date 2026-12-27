"""Smart Calibration-to-Light matcher (Flats, Darks, and Bias) using embedded FITS/XISF metadata.

Matches candidate Calibration frames (including MasterFlats, MasterDarks, and MasterBias
from shared ASIAIR / N.I.N.A. library folders) against the session's loaded Light frames
using embedded header fields—never relying on Windows file modification dates:
  - **Flats:** Hard-checks sensor geometry (NAXIS1 x NAXIS2), binning, Bayer pattern,
    camera model (INSTRUME), telescope focal length (FOCALLEN ±3%), and Filter (with
    canonical alias normalization, e.g. H <-> Ha, O <-> OIII, S <-> SII); ranks by
    closest observing night (DATE-OBS noon-cutoff), rotator angle (ROTATOR), gain, and
    focuser position (FOCUSPOS).
  - **Darks:** Hard-checks sensor geometry, binning, Bayer pattern, camera model, exposure
    duration (EXPTIME ±5% / ±0.5s), and Gain (independent of filter/scope/rotator); ranks
    by matching Offset, closest sensor temperature (CCD-TEMP), and closest library date.
  - **Bias:** Hard-checks sensor geometry, binning, Bayer pattern, camera model, and Gain
    (independent of exposure/filter/scope); ranks by matching Offset, closest temperature,
    and closest library date.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence
from dataclasses import dataclass, field
from datetime import date

from skycull.core.models import FrameRecord

_FILTER_CANONICAL_ALIASES: dict[str, str] = {
    "L": "L",
    "LUM": "L",
    "LUMINANCE": "L",
    "UVIR": "L",
    "UV/IR": "L",
    "IRCUT": "L",
    "R": "R",
    "RED": "R",
    "G": "G",
    "GREEN": "G",
    "B": "B",
    "BLUE": "B",
    "H": "HA",
    "HA": "HA",
    "H-ALPHA": "HA",
    "HALPHA": "HA",
    "O": "OIII",
    "O3": "OIII",
    "OIII": "OIII",
    "O-III": "OIII",
    "S": "SII",
    "S2": "SII",
    "SII": "SII",
    "S-II": "SII",
    "LP": "LP",
    "DUO": "LP",
    "DUAL": "LP",
    "IRCUT_LP": "LP",
}


def canonical_filter_key(filter_name: str) -> str:
    """Normalize common astrophotography filter aliases (e.g. ``H`` / ``Ha`` -> ``HA``)."""
    cleaned = (filter_name or "").strip().upper()
    if not cleaned:
        return ""
    compact = cleaned.replace(" ", "").replace("_", "")
    return _FILTER_CANONICAL_ALIASES.get(compact, cleaned)


def _parse_iso_date(obs_night: str) -> date | None:
    text = (obs_night or "").strip()[:10]
    if len(text) != 10:
        return None
    try:
        return date.fromisoformat(text)
    except ValueError:
        return None


def _circular_angle_diff(a: float | None, b: float | None) -> float | None:
    """Return shortest angular distance in degrees ``[0, 180]`` between two rotator angles."""
    if a is None or b is None:
        return None
    diff = abs((float(a) % 360.0) - (float(b) % 360.0))
    return min(diff, 360.0 - diff)


def _focal_lengths_compatible(a: float | None, b: float | None, rel_tol: float = 0.03) -> bool:
    if a is None or b is None or a <= 0 or b <= 0:
        return True
    return abs(a - b) <= max(3.0, max(a, b) * rel_tol)


@dataclass(slots=True)
class FlatMatchSummary:
    """Aggregate result of matching candidate Flat frames against loaded Lights."""

    total_flats: int = 0
    matched_flats: int = 0
    unmatched_flats: int = 0
    matched_filters: list[str] = field(default_factory=list)
    missing_filters: list[str] = field(default_factory=list)


@dataclass(slots=True)
class _LightNightSignature:
    """Optical and capture signature for one (rig, filter, obs_night) group of Lights."""

    filter_key: str
    filter_display: str
    obs_night: str
    obs_date: date | None
    width: int | None
    height: int | None
    binning: int | None
    bayer: str
    camera: str
    focal_length_mm: float | None
    rotator_deg: float | None
    gain: float | None
    focus_pos: int | None


def _build_light_signatures(lights: Sequence[FrameRecord]) -> list[_LightNightSignature]:
    buckets: dict[tuple[str, str, str, int | None, int | None, int | None], list[FrameRecord]] = defaultdict(list)
    for f in lights:
        fk = canonical_filter_key(f.filter_name)
        cam = (f.camera_name or "").strip().upper()
        fl_int = int(round(f.focal_length_mm)) if f.focal_length_mm and f.focal_length_mm > 0 else None
        key = (fk, f.obs_night or "", cam, fl_int, f.width, f.height)
        buckets[key].append(f)

    sigs: list[_LightNightSignature] = []
    for (fk, night, _cam, _fl, w, h), grp in buckets.items():
        first = grp[0]
        rots = sorted(float(f.rotator_deg) for f in grp if f.rotator_deg is not None)
        rot_med = rots[len(rots) // 2] if rots else None
        focuses = sorted(int(f.focus_pos) for f in grp if f.focus_pos is not None)
        foc_med = focuses[len(focuses) // 2] if focuses else None
        gains = [float(f.gain) for f in grp if f.gain is not None]
        gain_val = gains[0] if gains else None
        fl_vals = [float(f.focal_length_mm) for f in grp if f.focal_length_mm and f.focal_length_mm > 0]
        fl_val = fl_vals[0] if fl_vals else None
        bin_vals = [int(f.binning) for f in grp if f.binning is not None]
        bin_val = bin_vals[0] if bin_vals else None

        sigs.append(
            _LightNightSignature(
                filter_key=fk,
                filter_display=(first.filter_name or "").strip() or fk or "NoFilter",
                obs_night=night,
                obs_date=_parse_iso_date(night),
                width=w,
                height=h,
                binning=bin_val,
                bayer=(first.bayer_pattern or "").strip().upper(),
                camera=(first.camera_name or "").strip(),
                focal_length_mm=fl_val,
                rotator_deg=rot_med,
                gain=gain_val,
                focus_pos=foc_med,
            )
        )
    return sigs


def _check_hard_compatibility(flat: FrameRecord, sig: _LightNightSignature) -> str | None:
    """Return a human-readable mismatch reason if ``flat`` cannot calibrate ``sig``, else ``None``."""
    # 1. Sensor dimensions
    if flat.width and flat.height and sig.width and sig.height:
        if (flat.width, flat.height) != (sig.width, sig.height):
            return f"sensor size {flat.width}×{flat.height} ≠ Lights ({sig.width}×{sig.height})"

    # 2. Binning
    if flat.binning is not None and sig.binning is not None and flat.binning != sig.binning:
        return f"Bin {flat.binning} ≠ Lights (Bin {sig.binning})"

    # 3. Bayer / Mono compatibility
    flat_bayer = (flat.bayer_pattern or "").strip().upper()
    if flat_bayer != sig.bayer and (flat_bayer or sig.bayer):
        f_lbl = flat_bayer or "Mono"
        s_lbl = sig.bayer or "Mono"
        return f"Bayer {f_lbl} ≠ Lights ({s_lbl})"

    # 4. Camera model (INSTRUME)
    flat_cam = (flat.camera_name or "").strip()
    if flat_cam and sig.camera and flat_cam.upper() != sig.camera.upper():
        return f"camera '{flat_cam}' ≠ Lights ('{sig.camera}')"

    # 5. Telescope focal length (FOCALLEN ±3%)
    if not _focal_lengths_compatible(flat.focal_length_mm, sig.focal_length_mm):
        return (
            f"focal length {flat.focal_length_mm:.0f}mm ≠ Lights ({sig.focal_length_mm:.0f}mm)"
            if flat.focal_length_mm and sig.focal_length_mm
            else "focal length mismatch"
        )

    # 6. Filter
    flat_fk = canonical_filter_key(flat.filter_name)
    if sig.filter_key and flat_fk != sig.filter_key:
        f_disp = (flat.filter_name or "").strip() or "NoFilter"
        return f"filter '{f_disp}' not used by Lights"

    return None


def _rank_flat_for_sig(flat: FrameRecord, sig: _LightNightSignature) -> tuple[int, int, int, int, int]:
    """Return a sortable rank tuple (smaller is better) for a compatible flat against ``sig``."""
    flat_date = _parse_iso_date(flat.obs_night)
    if flat_date is not None and sig.obs_date is not None:
        day_gap = abs((flat_date - sig.obs_date).days)
    elif flat.obs_night and sig.obs_night and flat.obs_night == sig.obs_night:
        day_gap = 0
    else:
        day_gap = 9999

    rot_diff = _circular_angle_diff(flat.rotator_deg, sig.rotator_deg)
    if rot_diff is None:
        rot_penalty = 0
    elif rot_diff <= 5.0:
        rot_penalty = 0
    elif rot_diff <= 15.0:
        rot_penalty = 1
    else:
        rot_penalty = 2

    gain_penalty = (
        0
        if (flat.gain is None or sig.gain is None or abs(flat.gain - sig.gain) <= 1.0)
        else 1
    )
    focus_penalty = (
        abs(int(flat.focus_pos) - int(sig.focus_pos))
        if (flat.focus_pos is not None and sig.focus_pos is not None)
        else 0
    )
    # Prefer exact/very-close night + matching rotator angle first
    day_bucket = 0 if day_gap == 0 else (1 if day_gap <= 2 else (2 if day_gap <= 7 else 3))
    return (day_bucket, rot_penalty, day_gap, gain_penalty, focus_penalty)


def _format_match_note(flat: FrameRecord, sig: _LightNightSignature) -> str:
    parts: list[str] = []
    flt = (flat.filter_name or "").strip() or sig.filter_display
    if flt:
        parts.append(flt)
    if flat.focal_length_mm and flat.focal_length_mm > 0:
        parts.append(f"{flat.focal_length_mm:.0f}mm")

    flat_date = _parse_iso_date(flat.obs_night)
    if flat_date is not None and sig.obs_date is not None:
        gap = abs((flat_date - sig.obs_date).days)
        if gap == 0:
            parts.append(f"Same night ({flat.obs_night})")
        else:
            parts.append(f"{gap}d from Lights ({flat.obs_night})")
    elif flat.obs_night:
        parts.append(flat.obs_night)

    if flat.rotator_deg is not None:
        parts.append(f"Rot {flat.rotator_deg:.0f}°")

    return "Matched: " + " · ".join(parts)


def reset_flat_matches(frames: Sequence[FrameRecord], respect_locked: bool = True) -> None:
    """Restore unlocked FLAT frames to ACCEPTED when Smart Flat Matching is turned off."""
    for f in frames:
        if f.frame_type.upper() != "FLAT":
            continue
        f.match_note = ""
        if respect_locked and f.status_locked:
            continue
        f.status = "ACCEPTED"
        f.reject_reasons = []


def match_flats_to_lights(
    frames: Sequence[FrameRecord],
    respect_locked: bool = True,
) -> FlatMatchSummary:
    """Match candidate FLAT frames to the session's loaded LIGHT frames in-place.

    Compatible best-matching flats per ``(rig, filter, observing night)`` are marked
    ``ACCEPTED`` with a descriptive ``match_note``; flats from other cameras, focal lengths,
    unused filters, or superseded older nights are marked ``REJECTED`` with an explicit reason.
    """
    flats = [f for f in frames if f.frame_type.upper() == "FLAT"]
    all_lights = [f for f in frames if f.frame_type.upper() in ("LIGHT", "UNKNOWN")]
    if not flats or not all_lights:
        return FlatMatchSummary(total_flats=len(flats), matched_flats=len(flats), unmatched_flats=0)

    # Prefer ACCEPTED lights to determine target rigs/filters, falling back to all lights
    accepted_lights = [f for f in all_lights if f.status == "ACCEPTED"]
    ref_lights = accepted_lights if accepted_lights else all_lights
    sigs = _build_light_signatures(ref_lights)

    # Track per-flat best compatibility and winning status
    compatible_for_sig: dict[int, list[FrameRecord]] = defaultdict(list)
    rejection_reasons_by_flat: dict[int, list[str]] = defaultdict(list)

    for flat_idx, flat in enumerate(flats):
        reasons_seen: list[str] = []
        matched_any_sig = False
        for sig_idx, sig in enumerate(sigs):
            reason = _check_hard_compatibility(flat, sig)
            if reason is None:
                compatible_for_sig[sig_idx].append(flat)
                matched_any_sig = True
            else:
                if reason not in reasons_seen:
                    reasons_seen.append(reason)
        if not matched_any_sig:
            # Pick the most informative mismatch reason (prefer sensor/camera/focal over filter)
            rejection_reasons_by_flat[flat_idx] = reasons_seen

    # For each Light signature, select all flats in the winning (obs_night, rotator_bucket) batch
    winners_note: dict[int, tuple[tuple[int, int, int, int, int], str]] = {}
    winner_night_for_sig: dict[int, str] = {}
    flat_id_to_idx = {id(f): i for i, f in enumerate(flats)}

    matched_filter_set: set[str] = set()
    all_filter_displays: dict[str, str] = {s.filter_key: s.filter_display for s in sigs}

    for sig_idx, sig in enumerate(sigs):
        cands = compatible_for_sig.get(sig_idx, [])
        if not cands:
            continue

        # Group compatible flats into batches by (obs_night, rounded rotator 5 deg) so a full stack
        # of individual flats taken together on the best night is accepted as one batch.
        batches: dict[tuple[str, int | None], list[FrameRecord]] = defaultdict(list)
        for cand in cands:
            rot_bucket = int(round((cand.rotator_deg % 360.0) / 5.0) * 5) if cand.rotator_deg is not None else None
            batches[(cand.obs_night or "", rot_bucket)].append(cand)

        best_batch_key = min(
            batches.keys(),
            key=lambda bk: _rank_flat_for_sig(batches[bk][0], sig),
        )
        best_flats = batches[best_batch_key]
        best_rank = _rank_flat_for_sig(best_flats[0], sig)
        winner_night_for_sig[sig_idx] = best_flats[0].obs_night or ""
        matched_filter_set.add(sig.filter_key)

        for cand in best_flats:
            f_idx = flat_id_to_idx[id(cand)]
            note = _format_match_note(cand, sig)
            prev = winners_note.get(f_idx)
            if prev is None or best_rank < prev[0]:
                winners_note[f_idx] = (best_rank, note)

    # Apply statuses & human-readable notes/reasons
    matched_count = 0
    unmatched_count = 0
    for flat_idx, flat in enumerate(flats):
        if respect_locked and flat.status_locked:
            if flat.status == "ACCEPTED":
                matched_count += 1
            else:
                unmatched_count += 1
            continue

        if flat_idx in winners_note:
            flat.status = "ACCEPTED"
            flat.reject_reasons = []
            flat.match_note = winners_note[flat_idx][1]
            matched_count += 1
            continue

        flat.status = "REJECTED"
        flat.match_note = ""
        unmatched_count += 1

        hard_reasons = rejection_reasons_by_flat.get(flat_idx)
        if hard_reasons:
            # Summarize cleanly: if it failed focal length or camera across all sigs, show that first
            priority_reason = next(
                (r for r in hard_reasons if "sensor" in r or "camera" in r or "focal" in r or "Bayer" in r),
                hard_reasons[0],
            )
            flat.reject_reasons = [f"Flat mismatch: {priority_reason}"]
        else:
            # Compatible optically, but superseded by a closer/better-aligned flat night
            better_nights = sorted({n for n in winner_night_for_sig.values() if n})
            better_hint = f" (better match from {', '.join(better_nights[:2])})" if better_nights else ""
            flat.reject_reasons = [
                f"Flat mismatch: superseded batch from {flat.obs_night or 'unknown date'}{better_hint}"
            ]

    matched_filters = sorted(
        all_filter_displays[fk] for fk in matched_filter_set if fk in all_filter_displays
    )
    missing_filters = sorted(
        disp for fk, disp in all_filter_displays.items() if fk not in matched_filter_set
    )
    return FlatMatchSummary(
        total_flats=len(flats),
        matched_flats=matched_count,
        unmatched_flats=unmatched_count,
        matched_filters=matched_filters,
        missing_filters=missing_filters,
    )


# ---------------------------------------------------------------------------
# Dark & Bias matching + Unified Calibration Auto-Matcher
# ---------------------------------------------------------------------------


def _exposures_compatible(a: float | None, b: float | None, rel_tol: float = 0.05) -> bool:
    """Return True if two exposure times (seconds) match within max(0.5s, 5%)."""
    if a is None or b is None or a <= 0 or b <= 0:
        return True
    return abs(a - b) <= max(0.5, max(a, b) * rel_tol)


def _format_exp_label(exposure_s: float | None) -> str:
    if exposure_s is None or exposure_s <= 0:
        return "Unknown"
    if abs(exposure_s - round(exposure_s)) < 0.05:
        return f"{int(round(exposure_s))}s"
    return f"{exposure_s:.1f}s"


@dataclass(slots=True)
class DarkMatchSummary:
    """Aggregate result of matching candidate Dark frames against loaded Lights."""

    total_darks: int = 0
    matched_darks: int = 0
    unmatched_darks: int = 0
    matched_exposures: list[str] = field(default_factory=list)
    missing_exposures: list[str] = field(default_factory=list)


@dataclass(slots=True)
class BiasMatchSummary:
    """Aggregate result of matching candidate Bias frames against loaded Lights."""

    total_biases: int = 0
    matched_biases: int = 0
    unmatched_biases: int = 0


@dataclass(slots=True)
class CalibrationMatchSummary:
    """Unified summary across Flats, Darks, and Bias auto-matching."""

    flats: FlatMatchSummary = field(default_factory=FlatMatchSummary)
    darks: DarkMatchSummary = field(default_factory=DarkMatchSummary)
    biases: BiasMatchSummary = field(default_factory=BiasMatchSummary)

    @property
    def total_calibration(self) -> int:
        return self.flats.total_flats + self.darks.total_darks + self.biases.total_biases

    @property
    def matched_calibration(self) -> int:
        return self.flats.matched_flats + self.darks.matched_darks + self.biases.matched_biases

    @property
    def unmatched_calibration(self) -> int:
        return self.flats.unmatched_flats + self.darks.unmatched_darks + self.biases.unmatched_biases


@dataclass(slots=True)
class _SensorCaptureSignature:
    """Sensor-level signature for Dark (with exposure) or Bias (exposure-independent) matching."""

    camera: str
    width: int | None
    height: int | None
    binning: int | None
    bayer: str
    exposure_s: float | None
    exposure_label: str
    gain: float | None
    offset_val: float | None
    sensor_temp_c: float | None
    obs_night: str
    obs_date: date | None


def _build_sensor_signatures(
    lights: Sequence[FrameRecord],
    include_exposure: bool,
) -> list[_SensorCaptureSignature]:
    buckets: dict[tuple, list[FrameRecord]] = defaultdict(list)
    for f in lights:
        cam = (f.camera_name or "").strip().upper()
        bayer = (f.bayer_pattern or "").strip().upper()
        exp_key = int(round(f.exposure_s)) if (include_exposure and f.exposure_s and f.exposure_s > 0) else None
        gain_key = int(round(f.gain)) if f.gain is not None else None
        key = (cam, f.width, f.height, f.binning, bayer, exp_key, gain_key)
        buckets[key].append(f)

    sigs: list[_SensorCaptureSignature] = []
    for (_cam, w, h, binning, bayer, _exp_key, _gain_key), grp in buckets.items():
        first = grp[0]
        exps = [float(f.exposure_s) for f in grp if f.exposure_s is not None and f.exposure_s > 0]
        exp_med = sorted(exps)[len(exps) // 2] if (include_exposure and exps) else None
        gains = [float(f.gain) for f in grp if f.gain is not None]
        gain_val = sorted(gains)[len(gains) // 2] if gains else None
        offsets = [float(f.offset_val) for f in grp if f.offset_val is not None]
        offset_val = sorted(offsets)[len(offsets) // 2] if offsets else None
        temps = [float(f.sensor_temp_c) for f in grp if f.sensor_temp_c is not None]
        temp_med = sorted(temps)[len(temps) // 2] if temps else None
        nights = sorted(f.obs_night for f in grp if f.obs_night)
        latest_night = nights[-1] if nights else ""

        sigs.append(
            _SensorCaptureSignature(
                camera=(first.camera_name or "").strip(),
                width=w,
                height=h,
                binning=binning,
                bayer=bayer,
                exposure_s=exp_med,
                exposure_label=_format_exp_label(exp_med) if include_exposure else "",
                gain=gain_val,
                offset_val=offset_val,
                sensor_temp_c=temp_med,
                obs_night=latest_night,
                obs_date=_parse_iso_date(latest_night),
            )
        )
    return sigs


def _check_sensor_hard_compatibility(
    frame: FrameRecord,
    sig: _SensorCaptureSignature,
    check_exposure: bool,
) -> str | None:
    """Return a human-readable mismatch reason if a Dark/Bias frame cannot calibrate ``sig``."""
    # 1. Sensor dimensions
    if frame.width and frame.height and sig.width and sig.height:
        if (frame.width, frame.height) != (sig.width, sig.height):
            return f"sensor size {frame.width}×{frame.height} ≠ Lights ({sig.width}×{sig.height})"

    # 2. Binning
    if frame.binning is not None and sig.binning is not None and frame.binning != sig.binning:
        return f"Bin {frame.binning} ≠ Lights (Bin {sig.binning})"

    # 3. Bayer / Mono compatibility
    cal_bayer = (frame.bayer_pattern or "").strip().upper()
    if cal_bayer != sig.bayer and (cal_bayer or sig.bayer):
        c_lbl = cal_bayer or "Mono"
        s_lbl = sig.bayer or "Mono"
        return f"Bayer {c_lbl} ≠ Lights ({s_lbl})"

    # 4. Camera model (INSTRUME)
    cal_cam = (frame.camera_name or "").strip()
    if cal_cam and sig.camera and cal_cam.upper() != sig.camera.upper():
        return f"camera '{cal_cam}' ≠ Lights ('{sig.camera}')"

    # 5. Exposure duration (Darks only)
    if check_exposure and not _exposures_compatible(frame.exposure_s, sig.exposure_s):
        return (
            f"exposure {_format_exp_label(frame.exposure_s)} ≠ Lights ({_format_exp_label(sig.exposure_s)})"
        )

    # 6. Gain (critical for Dark amp-glow/HCG and Bias read-noise pedestal)
    if frame.gain is not None and sig.gain is not None and abs(frame.gain - sig.gain) > 1.0:
        return f"gain {frame.gain:g} ≠ Lights ({sig.gain:g})"

    return None


def _rank_dark_for_sig(dark: FrameRecord, sig: _SensorCaptureSignature) -> tuple[int, int, int, int]:
    """Rank compatible Dark frames: matching Offset -> closest CCD-TEMP -> closest library date."""
    offset_penalty = (
        0
        if (
            dark.offset_val is None
            or sig.offset_val is None
            or abs(dark.offset_val - sig.offset_val) <= 1.0
        )
        else 1
    )

    if dark.sensor_temp_c is not None and sig.sensor_temp_c is not None:
        temp_diff = abs(dark.sensor_temp_c - sig.sensor_temp_c)
        temp_bucket = 0 if temp_diff <= 2.5 else (1 if temp_diff <= 5.0 else 2)
        temp_tenths = int(round(temp_diff * 10.0))
    else:
        temp_bucket = 0
        temp_tenths = 0

    dark_date = _parse_iso_date(dark.obs_night)
    if dark_date is not None and sig.obs_date is not None:
        day_gap = abs((dark_date - sig.obs_date).days)
    elif dark.obs_night and sig.obs_night and dark.obs_night == sig.obs_night:
        day_gap = 0
    else:
        day_gap = 9999

    return (offset_penalty, temp_bucket, temp_tenths, day_gap)


def _rank_bias_for_sig(bias: FrameRecord, sig: _SensorCaptureSignature) -> tuple[int, int, int, int]:
    """Rank compatible Bias frames: matching Offset -> reasonable temp -> freshest/closest library date."""
    offset_penalty = (
        0
        if (
            bias.offset_val is None
            or sig.offset_val is None
            or abs(bias.offset_val - sig.offset_val) <= 1.0
        )
        else 1
    )

    if bias.sensor_temp_c is not None and sig.sensor_temp_c is not None:
        temp_diff = abs(bias.sensor_temp_c - sig.sensor_temp_c)
        temp_bucket = 0 if temp_diff <= 5.0 else 1
        temp_tenths = int(round(temp_diff * 10.0))
    else:
        temp_bucket = 0
        temp_tenths = 0

    bias_date = _parse_iso_date(bias.obs_night)
    if bias_date is not None and sig.obs_date is not None:
        day_gap = abs((bias_date - sig.obs_date).days)
    elif bias.obs_night and sig.obs_night and bias.obs_night == sig.obs_night:
        day_gap = 0
    else:
        day_gap = 9999

    return (offset_penalty, temp_bucket, day_gap, temp_tenths)


def _format_dark_match_note(dark: FrameRecord, sig: _SensorCaptureSignature) -> str:
    parts: list[str] = []
    if dark.exposure_s is not None and dark.exposure_s > 0:
        parts.append(_format_exp_label(dark.exposure_s))
    elif sig.exposure_label:
        parts.append(sig.exposure_label)
    if dark.gain is not None:
        parts.append(f"Gain {dark.gain:g}")
    if dark.sensor_temp_c is not None:
        if sig.sensor_temp_c is not None:
            delta = abs(dark.sensor_temp_c - sig.sensor_temp_c)
            parts.append(f"{dark.sensor_temp_c:.1f}°C (Δ{delta:.1f}°C)")
        else:
            parts.append(f"{dark.sensor_temp_c:.1f}°C")
    if dark.obs_night:
        parts.append(dark.obs_night)
    return "Matched Dark: " + (" · ".join(parts) if parts else "compatible sensor")


def _format_bias_match_note(bias: FrameRecord, sig: _SensorCaptureSignature) -> str:
    parts: list[str] = []
    if bias.camera_name:
        parts.append(bias.camera_name)
    if bias.gain is not None:
        parts.append(f"Gain {bias.gain:g}")
    if bias.offset_val is not None:
        parts.append(f"Offset {bias.offset_val:g}")
    if bias.obs_night:
        parts.append(bias.obs_night)
    return "Matched Bias: " + (" · ".join(parts) if parts else "compatible sensor")


def match_darks_to_lights(
    frames: Sequence[FrameRecord],
    respect_locked: bool = True,
) -> DarkMatchSummary:
    """Match candidate DARK frames to loaded LIGHT frames by camera, geometry, exposure, gain, temp & date."""
    darks = [f for f in frames if f.frame_type.upper() == "DARK"]
    all_lights = [f for f in frames if f.frame_type.upper() in ("LIGHT", "UNKNOWN")]
    if not darks or not all_lights:
        return DarkMatchSummary(total_darks=len(darks), matched_darks=len(darks), unmatched_darks=0)

    accepted_lights = [f for f in all_lights if f.status == "ACCEPTED"]
    ref_lights = accepted_lights if accepted_lights else all_lights
    sigs = _build_sensor_signatures(ref_lights, include_exposure=True)

    compatible_for_sig: dict[int, list[FrameRecord]] = defaultdict(list)
    rejection_reasons_by_dark: dict[int, list[str]] = defaultdict(list)

    for dark_idx, dark in enumerate(darks):
        reasons_seen: list[str] = []
        matched_any = False
        for sig_idx, sig in enumerate(sigs):
            reason = _check_sensor_hard_compatibility(dark, sig, check_exposure=True)
            if reason is None:
                compatible_for_sig[sig_idx].append(dark)
                matched_any = True
            elif reason not in reasons_seen:
                reasons_seen.append(reason)
        if not matched_any:
            rejection_reasons_by_dark[dark_idx] = reasons_seen

    winners_note: dict[int, tuple[tuple[int, int, int, int], str]] = {}
    winner_desc_for_sig: dict[int, str] = {}
    dark_id_to_idx = {id(f): i for i, f in enumerate(darks)}

    matched_exp_set: set[str] = set()
    all_exp_labels = {s.exposure_label for s in sigs if s.exposure_label}

    for sig_idx, sig in enumerate(sigs):
        cands = compatible_for_sig.get(sig_idx, [])
        if not cands:
            continue

        batches: dict[tuple[str, int | None, int | None], list[FrameRecord]] = defaultdict(list)
        for cand in cands:
            t_bucket = int(round(cand.sensor_temp_c)) if cand.sensor_temp_c is not None else None
            o_bucket = int(round(cand.offset_val)) if cand.offset_val is not None else None
            batches[(cand.obs_night or "", t_bucket, o_bucket)].append(cand)

        best_batch_key = min(batches.keys(), key=lambda bk: _rank_dark_for_sig(batches[bk][0], sig))
        best_darks = batches[best_batch_key]
        best_rank = _rank_dark_for_sig(best_darks[0], sig)

        rep = best_darks[0]
        desc_parts = [p for p in (rep.obs_night, f"{rep.sensor_temp_c:.0f}°C" if rep.sensor_temp_c is not None else "") if p]
        winner_desc_for_sig[sig_idx] = " ".join(desc_parts)
        if sig.exposure_label:
            matched_exp_set.add(sig.exposure_label)

        for cand in best_darks:
            d_idx = dark_id_to_idx[id(cand)]
            note = _format_dark_match_note(cand, sig)
            prev = winners_note.get(d_idx)
            if prev is None or best_rank < prev[0]:
                winners_note[d_idx] = (best_rank, note)

    matched_count = 0
    unmatched_count = 0
    for dark_idx, dark in enumerate(darks):
        if respect_locked and dark.status_locked:
            if dark.status == "ACCEPTED":
                matched_count += 1
            else:
                unmatched_count += 1
            continue

        if dark_idx in winners_note:
            dark.status = "ACCEPTED"
            dark.reject_reasons = []
            dark.match_note = winners_note[dark_idx][1]
            matched_count += 1
            continue

        dark.status = "REJECTED"
        dark.match_note = ""
        unmatched_count += 1

        hard_reasons = rejection_reasons_by_dark.get(dark_idx)
        if hard_reasons:
            priority_reason = next(
                (r for r in hard_reasons if "sensor" in r or "camera" in r or "Bayer" in r or "exposure" in r or "gain" in r),
                hard_reasons[0],
            )
            dark.reject_reasons = [f"Dark mismatch: {priority_reason}"]
        else:
            better = sorted({v for v in winner_desc_for_sig.values() if v})
            better_hint = f" (better match: {', '.join(better[:2])})" if better else ""
            dark.reject_reasons = [
                f"Dark mismatch: superseded library batch from {dark.obs_night or 'unknown date'}{better_hint}"
            ]

    return DarkMatchSummary(
        total_darks=len(darks),
        matched_darks=matched_count,
        unmatched_darks=unmatched_count,
        matched_exposures=sorted(matched_exp_set),
        missing_exposures=sorted(all_exp_labels - matched_exp_set),
    )


def match_biases_to_lights(
    frames: Sequence[FrameRecord],
    respect_locked: bool = True,
) -> BiasMatchSummary:
    """Match candidate BIAS frames to loaded LIGHT frames by camera, geometry, gain, offset & date."""
    biases = [f for f in frames if f.frame_type.upper() == "BIAS"]
    all_lights = [f for f in frames if f.frame_type.upper() in ("LIGHT", "UNKNOWN")]
    if not biases or not all_lights:
        return BiasMatchSummary(total_biases=len(biases), matched_biases=len(biases), unmatched_biases=0)

    accepted_lights = [f for f in all_lights if f.status == "ACCEPTED"]
    ref_lights = accepted_lights if accepted_lights else all_lights
    sigs = _build_sensor_signatures(ref_lights, include_exposure=False)

    compatible_for_sig: dict[int, list[FrameRecord]] = defaultdict(list)
    rejection_reasons_by_bias: dict[int, list[str]] = defaultdict(list)

    for bias_idx, bias in enumerate(biases):
        reasons_seen: list[str] = []
        matched_any = False
        for sig_idx, sig in enumerate(sigs):
            reason = _check_sensor_hard_compatibility(bias, sig, check_exposure=False)
            if reason is None:
                compatible_for_sig[sig_idx].append(bias)
                matched_any = True
            elif reason not in reasons_seen:
                reasons_seen.append(reason)
        if not matched_any:
            rejection_reasons_by_bias[bias_idx] = reasons_seen

    winners_note: dict[int, tuple[tuple[int, int, int, int], str]] = {}
    winner_night_for_sig: dict[int, str] = {}
    bias_id_to_idx = {id(f): i for i, f in enumerate(biases)}

    for sig_idx, sig in enumerate(sigs):
        cands = compatible_for_sig.get(sig_idx, [])
        if not cands:
            continue

        batches: dict[tuple[str, int | None], list[FrameRecord]] = defaultdict(list)
        for cand in cands:
            o_bucket = int(round(cand.offset_val)) if cand.offset_val is not None else None
            batches[(cand.obs_night or "", o_bucket)].append(cand)

        best_batch_key = min(batches.keys(), key=lambda bk: _rank_bias_for_sig(batches[bk][0], sig))
        best_biases = batches[best_batch_key]
        best_rank = _rank_bias_for_sig(best_biases[0], sig)
        winner_night_for_sig[sig_idx] = best_biases[0].obs_night or ""

        for cand in best_biases:
            b_idx = bias_id_to_idx[id(cand)]
            note = _format_bias_match_note(cand, sig)
            prev = winners_note.get(b_idx)
            if prev is None or best_rank < prev[0]:
                winners_note[b_idx] = (best_rank, note)

    matched_count = 0
    unmatched_count = 0
    for bias_idx, bias in enumerate(biases):
        if respect_locked and bias.status_locked:
            if bias.status == "ACCEPTED":
                matched_count += 1
            else:
                unmatched_count += 1
            continue

        if bias_idx in winners_note:
            bias.status = "ACCEPTED"
            bias.reject_reasons = []
            bias.match_note = winners_note[bias_idx][1]
            matched_count += 1
            continue

        bias.status = "REJECTED"
        bias.match_note = ""
        unmatched_count += 1

        hard_reasons = rejection_reasons_by_bias.get(bias_idx)
        if hard_reasons:
            priority_reason = next(
                (r for r in hard_reasons if "sensor" in r or "camera" in r or "Bayer" in r or "gain" in r),
                hard_reasons[0],
            )
            bias.reject_reasons = [f"Bias mismatch: {priority_reason}"]
        else:
            better_nights = sorted({n for n in winner_night_for_sig.values() if n})
            better_hint = f" (better match from {', '.join(better_nights[:2])})" if better_nights else ""
            bias.reject_reasons = [
                f"Bias mismatch: superseded batch from {bias.obs_night or 'unknown date'}{better_hint}"
            ]

    return BiasMatchSummary(
        total_biases=len(biases),
        matched_biases=matched_count,
        unmatched_biases=unmatched_count,
    )


def match_calibration_to_lights(
    frames: Sequence[FrameRecord],
    respect_locked: bool = True,
) -> CalibrationMatchSummary:
    """Auto-match all loaded calibration frames (Flats, Darks, and Bias) against loaded Lights."""
    return CalibrationMatchSummary(
        flats=match_flats_to_lights(frames, respect_locked=respect_locked),
        darks=match_darks_to_lights(frames, respect_locked=respect_locked),
        biases=match_biases_to_lights(frames, respect_locked=respect_locked),
    )


def reset_calibration_matches(frames: Sequence[FrameRecord], respect_locked: bool = True) -> None:
    """Restore unlocked FLAT, DARK, and BIAS frames to ACCEPTED when calibration auto-matching is off."""
    for f in frames:
        if f.frame_type.upper() not in ("FLAT", "DARK", "BIAS"):
            continue
        f.match_note = ""
        if respect_locked and f.status_locked:
            continue
        f.status = "ACCEPTED"
        f.reject_reasons = []

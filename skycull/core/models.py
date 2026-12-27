"""Domain dataclasses shared across UI, database, and FITS analysis modules."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(slots=True)
class EquipmentProfile:
    """N.I.N.A.-style free-text astrophotography equipment profile."""

    name: str = "Default Rig"
    telescope: str = ""
    camera: str = ""
    mount: str = ""
    guiding: str = ""
    filters: str = ""
    focal_length_mm: str = ""
    aperture_mm: str = ""
    pixel_size_um: str = ""
    accessories: str = ""
    notes: str = ""

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> EquipmentProfile:
        return cls(
            name=str(data.get("name", "Default Rig")).strip() or "Default Rig",
            telescope=str(data.get("telescope", "")),
            camera=str(data.get("camera", "")),
            mount=str(data.get("mount", "")),
            guiding=str(data.get("guiding", "")),
            filters=str(data.get("filters", "")),
            focal_length_mm=str(data.get("focal_length_mm", "")),
            aperture_mm=str(data.get("aperture_mm", "")),
            pixel_size_um=str(data.get("pixel_size_um", "")),
            accessories=str(data.get("accessories", "")),
            notes=str(data.get("notes", "")),
        )


@dataclass(slots=True)
class ThresholdConfig:
    """Auto/manual rejection thresholds for FITS sub-exposure culling."""

    auto_mode: bool = True
    min_star_count: int = 25
    max_median_adu: float = 5000.0
    max_fwhm_px: float = 4.5
    max_eccentricity: float = 0.65
    max_faint_cloud: float = 1.2
    sigma_multiplier: float = 2.5
    drift_compensation: bool = False
    drift_window: int = 9
    reject_satellite_trails: bool = False
    target_group_key: str = ""


@dataclass(slots=True)
class EffectiveThresholds:
    """Resolved thresholds (either Auto MAD/IQR computed or Manual) used to flag frames."""

    auto_mode: bool
    min_star_count: int
    max_median_adu: float
    max_fwhm_px: float
    max_eccentricity: float
    max_faint_cloud: float
    sigma_multiplier: float = 2.5
    drift_compensation: bool = False
    group_label: str = ""
    group_thresholds: dict[str, EffectiveThresholds] = field(default_factory=dict)


@dataclass(slots=True)
class SessionRecord:
    """Multi-night imaging session metadata."""

    id: int | None = None
    name: str = "Untitled Session"
    target_name: str = ""
    origin_dir: str = ""
    destination_dir: str = ""
    equipment_profile: str = "Default Rig"
    notes: str = ""
    source_paths: list[str] = field(default_factory=list)
    calibration_sources: dict[str, list[str]] = field(default_factory=dict)
    created_at: str = ""
    updated_at: str = ""


@dataclass(slots=True)
class FrameRecord:
    """Single FITS sub-exposure metadata, quality metrics, and triage state."""

    id: int | None = None
    session_id: int | None = None
    night_id: int | None = None
    file_path: str = ""
    file_name: str = ""
    frame_type: str = "LIGHT"
    target_name: str = ""
    filter_name: str = ""
    telescope_name: str = ""
    exposure_s: float | None = None
    gain: float | None = None
    offset_val: float | None = None
    sensor_temp_c: float | None = None
    date_obs: str = ""
    obs_night: str = ""
    bayer_pattern: str = ""
    width: int | None = None
    height: int | None = None
    pixel_scale_arcsec: float | None = None
    camera_name: str = ""
    focal_length_mm: float | None = None
    rotator_deg: float | None = None
    focus_pos: int | None = None
    binning: int | None = None
    ra_deg: float | None = None
    dec_deg: float | None = None
    fov_w_deg: float | None = None
    fov_h_deg: float | None = None
    mosaic_panel: str = ""
    star_count: int | None = None
    median_adu: float | None = None
    bg_rms: float | None = None
    bg_spatial_std: float | None = None
    bg_peak_sigma: float | None = None
    bg_noise_patchiness: float | None = None
    fwhm_px: float | None = None
    hfr_px: float | None = None
    eccentricity: float | None = None
    faint_cloud_score: float | None = None
    quality_score: float | None = None
    status: str = "PENDING"
    status_locked: bool = False
    is_elongated: bool = False
    has_satellite_trail: bool = False
    match_note: str = ""
    reject_reasons: list[str] = field(default_factory=list)
    analyzed_at: str = ""

"""JSON persistence for named culling threshold presets in ./data/presets/."""

from __future__ import annotations

import json
import re
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any

from skycull.core.models import ThresholdConfig

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")
_SEEDED_STATE_FILE = ".seeded_defaults.json"


def _slugify(name: str) -> str:
    cleaned = _SLUG_RE.sub("_", name.strip().lower()).strip("_")
    return cleaned or "preset"


@dataclass(slots=True)
class ThresholdPreset:
    """Named culling threshold preset stored offline as JSON."""

    name: str
    auto_mode: bool = True
    min_star_count: int = 25
    max_median_adu: float = 5000.0
    max_fwhm_px: float = 4.5
    max_eccentricity: float = 0.65
    max_faint_cloud: float = 1.2
    sigma_multiplier: float = 2.5
    drift_compensation: bool = False
    reject_satellite_trails: bool = False
    description: str = ""

    def to_threshold_config(self) -> ThresholdConfig:
        return ThresholdConfig(
            auto_mode=self.auto_mode,
            min_star_count=self.min_star_count,
            max_median_adu=self.max_median_adu,
            max_fwhm_px=self.max_fwhm_px,
            max_eccentricity=self.max_eccentricity,
            max_faint_cloud=self.max_faint_cloud,
            sigma_multiplier=self.sigma_multiplier,
            drift_compensation=self.drift_compensation,
            reject_satellite_trails=self.reject_satellite_trails,
        )

    @classmethod
    def from_threshold_config(
        cls,
        name: str,
        config: ThresholdConfig,
        description: str = "",
    ) -> ThresholdPreset:
        return cls(
            name=name.strip() or "Custom Preset",
            auto_mode=bool(config.auto_mode),
            min_star_count=int(config.min_star_count),
            max_median_adu=float(config.max_median_adu),
            max_fwhm_px=float(config.max_fwhm_px),
            max_eccentricity=float(config.max_eccentricity),
            max_faint_cloud=float(config.max_faint_cloud),
            sigma_multiplier=float(config.sigma_multiplier),
            drift_compensation=bool(config.drift_compensation),
            reject_satellite_trails=bool(config.reject_satellite_trails),
            description=description,
        )

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ThresholdPreset:
        return cls(
            name=str(data.get("name", "Custom Preset")).strip() or "Custom Preset",
            auto_mode=bool(data.get("auto_mode", True)),
            min_star_count=int(data.get("min_star_count", 25)),
            max_median_adu=float(data.get("max_median_adu", 5000.0)),
            max_fwhm_px=float(data.get("max_fwhm_px", 4.5)),
            max_eccentricity=float(data.get("max_eccentricity", 0.65)),
            max_faint_cloud=float(data.get("max_faint_cloud", 1.2)),
            sigma_multiplier=float(data.get("sigma_multiplier", 2.5)),
            drift_compensation=bool(data.get("drift_compensation", False)),
            reject_satellite_trails=bool(data.get("reject_satellite_trails", False)),
            description=str(data.get("description", "")),
        )


DEFAULT_THRESHOLD_PRESETS: tuple[ThresholdPreset, ...] = (
    ThresholdPreset(
        name="Best Frames (Strict)",
        auto_mode=True,
        min_star_count=400,
        max_median_adu=4500.0,
        max_fwhm_px=4.2,
        max_eccentricity=0.60,
        max_faint_cloud=1.2,
        description="Strict cherry-picking preset with tight FWHM, eccentricity, and faint-cloud limits.",
    ),
    ThresholdPreset(
        name="Galaxies (Core & Star-Shape Safe)",
        auto_mode=True,
        min_star_count=120,
        max_median_adu=6500.0,
        max_fwhm_px=3.9,
        max_eccentricity=0.55,
        max_faint_cloud=1.8,
        description="Prioritizes sharp FWHM and low eccentricity for galaxy detail while tolerating bright galaxy cores.",
    ),
    ThresholdPreset(
        name="Broadband – Standard",
        auto_mode=True,
        min_star_count=150,
        max_median_adu=6000.0,
        max_fwhm_px=4.8,
        max_eccentricity=0.65,
        max_faint_cloud=1.8,
        description="Balanced Auto MAD/IQR preset for LRGB / OSC broadband sessions.",
    ),
    ThresholdPreset(
        name="Bright Nebula / High Contrast",
        auto_mode=True,
        min_star_count=80,
        max_median_adu=6500.0,
        max_fwhm_px=5.0,
        max_eccentricity=0.68,
        max_faint_cloud=3.0,
        description="Forgiving Auto preset for bright nebulae (e.g., M42), rising-altitude sessions, and dithering.",
    ),
    ThresholdPreset(
        name="Narrowband – High Cloud Tolerance",
        auto_mode=False,
        min_star_count=40,
        max_median_adu=8000.0,
        max_fwhm_px=5.5,
        max_eccentricity=0.72,
        max_faint_cloud=3.5,
        description="Manual permissive preset for low-star narrowband sub-exposures.",
    ),
)


class ThresholdPresetStore:
    """Manages reading and writing ThresholdPreset JSON files in ./data/presets/.

    Never overwrites or deletes any user-saved or previously customized preset files.
    """

    def __init__(self, presets_dir: Path) -> None:
        self.presets_dir = Path(presets_dir)
        self.presets_dir.mkdir(parents=True, exist_ok=True)

    def _path_for_name(self, name: str) -> Path:
        return self.presets_dir / f"{_slugify(name)}.json"

    def _state_path(self) -> Path:
        return self.presets_dir / _SEEDED_STATE_FILE

    def _load_seeded_slugs(self) -> set[str]:
        path = self._state_path()
        if not path.is_file():
            return set()
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                return {str(item) for item in raw}
        except (OSError, json.JSONDecodeError):
            pass
        return set()

    def _save_seeded_slugs(self, slugs: set[str]) -> None:
        try:
            self._state_path().write_text(
                json.dumps(sorted(slugs), indent=2) + "\n",
                encoding="utf-8",
            )
        except OSError:
            pass

    def ensure_default_presets(self) -> list[ThresholdPreset]:
        """Seed built-in presets once without ever overwriting or deleting existing user presets."""
        seeded = self._load_seeded_slugs()
        changed = False
        for preset in DEFAULT_THRESHOLD_PRESETS:
            slug = _slugify(preset.name)
            if slug in seeded:
                continue
            target_path = self._path_for_name(preset.name)
            if not target_path.exists():
                self.save_preset(preset)
            seeded.add(slug)
            changed = True
        if changed:
            self._save_seeded_slugs(seeded)
        return self.list_presets()

    def list_presets(self) -> list[ThresholdPreset]:
        """Return all valid JSON threshold presets sorted by display name."""
        presets: list[ThresholdPreset] = []
        for path in sorted(self.presets_dir.glob("*.json")):
            if path.name.startswith("."):
                continue
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    presets.append(ThresholdPreset.from_dict(raw))
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                continue
        presets.sort(key=lambda item: item.name.lower())
        return presets

    def load_preset(self, name: str) -> ThresholdPreset | None:
        """Load a threshold preset by name."""
        direct = self._path_for_name(name)
        if direct.exists():
            try:
                raw = json.loads(direct.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return ThresholdPreset.from_dict(raw)
            except (OSError, json.JSONDecodeError, TypeError, ValueError):
                return None

        target_lower = name.strip().lower()
        for preset in self.list_presets():
            if preset.name.strip().lower() == target_lower:
                return preset
        return None

    def save_preset(self, preset: ThresholdPreset) -> Path:
        """Persist a ThresholdPreset as formatted UTF-8 JSON."""
        path = self._path_for_name(preset.name)
        payload = json.dumps(preset.to_dict(), indent=2, ensure_ascii=False) + "\n"
        path.write_text(payload, encoding="utf-8")
        return path

    def delete_preset(self, name: str) -> bool:
        """Delete a threshold preset JSON file by name if present."""
        path = self._path_for_name(name)
        if path.exists():
            path.unlink()
            return True
        return False

"""JSON persistence for N.I.N.A.-style free-text equipment profiles in ./data/profiles/."""

from __future__ import annotations

import json
import re
from pathlib import Path

from skycull.core.models import EquipmentProfile

_SLUG_RE = re.compile(r"[^a-zA-Z0-9_-]+")


def _slugify(name: str) -> str:
    cleaned = _SLUG_RE.sub("_", name.strip().lower()).strip("_")
    return cleaned or "profile"


class ProfileStore:
    """Manages reading and writing EquipmentProfile JSON files inside ./data/profiles/."""

    def __init__(self, profiles_dir: Path) -> None:
        self.profiles_dir = Path(profiles_dir)
        self.profiles_dir.mkdir(parents=True, exist_ok=True)

    def _path_for_name(self, name: str) -> Path:
        return self.profiles_dir / f"{_slugify(name)}.json"

    def ensure_default_profile(self) -> EquipmentProfile:
        """Create a starter default profile ONLY when ./data/profiles/ is completely empty.

        Never overwrites, modifies, or deletes any existing user-created profile JSON files.
        """
        existing_files = list(self.profiles_dir.glob("*.json"))
        if existing_files:
            existing = self.list_profiles()
            if existing:
                return existing[0]
            return EquipmentProfile(name="Default Rig")

        default = EquipmentProfile(
            name="Default Rig",
            telescope="",
            camera="",
            mount="",
            guiding="",
            filters="",
            focal_length_mm="",
            aperture_mm="",
            pixel_size_um="",
            accessories="",
            notes="Saved offline in ./data/profiles/.",
        )
        self.save_profile(default)
        return default

    def list_profiles(self) -> list[EquipmentProfile]:
        """Return all valid JSON equipment profiles sorted by display name."""
        profiles: list[EquipmentProfile] = []
        for path in sorted(self.profiles_dir.glob("*.json")):
            try:
                raw = json.loads(path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    profiles.append(EquipmentProfile.from_dict(raw))
            except (OSError, json.JSONDecodeError):
                continue
        profiles.sort(key=lambda item: item.name.lower())
        return profiles

    def load_profile(self, name: str) -> EquipmentProfile | None:
        """Load a profile by name, checking both its slug path and stored display names."""
        direct = self._path_for_name(name)
        if direct.exists():
            try:
                raw = json.loads(direct.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    return EquipmentProfile.from_dict(raw)
            except (OSError, json.JSONDecodeError):
                return None

        target_lower = name.strip().lower()
        for profile in self.list_profiles():
            if profile.name.strip().lower() == target_lower:
                return profile
        return None

    def save_profile(self, profile: EquipmentProfile) -> Path:
        """Persist an EquipmentProfile as formatted UTF-8 JSON."""
        path = self._path_for_name(profile.name)
        payload = json.dumps(profile.to_dict(), indent=2, ensure_ascii=False) + "\n"
        path.write_text(payload, encoding="utf-8")
        return path

    def delete_profile(self, name: str) -> bool:
        """Delete a profile JSON file by name if present."""
        path = self._path_for_name(name)
        if path.exists():
            path.unlink()
            return True
        return False

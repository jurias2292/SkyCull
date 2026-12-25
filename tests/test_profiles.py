"""Tests for N.I.N.A.-style JSON equipment profile persistence."""

from __future__ import annotations

from pathlib import Path

from skycull.core.models import EquipmentProfile
from skycull.utils.profiles import ProfileStore


def test_profile_store_creates_default_and_roundtrips_json(tmp_path: Path) -> None:
    store = ProfileStore(tmp_path / "profiles")
    default = store.ensure_default_profile()
    assert default.name == "Default Rig"

    custom = EquipmentProfile(
        name="Widefield FRA400 / ASI2600MM",
        telescope="Askar FRA400 72mm f/5.6",
        camera="ZWO ASI2600MM Pro",
        mount="ZWO AM5",
        filters="Antlia 3nm SHO",
        focal_length_mm="400",
    )
    saved_path = store.save_profile(custom)
    assert saved_path.parent == store.profiles_dir
    assert saved_path.suffix == ".json"

    loaded = store.load_profile(custom.name)
    assert loaded is not None
    assert loaded.telescope == "Askar FRA400 72mm f/5.6"
    assert loaded.camera == "ZWO ASI2600MM Pro"
    assert len(store.list_profiles()) == 2

    # Deleting default_rig while a user profile exists must NOT recreate default_rig or touch user profile
    assert store.delete_profile("Default Rig") is True
    store.ensure_default_profile()
    remaining = store.list_profiles()
    assert len(remaining) == 1
    assert remaining[0].name == custom.name
    assert remaining[0].telescope == "Askar FRA400 72mm f/5.6"

"""Tests for JSON threshold preset persistence and update-safe seeding in ./data/presets/."""

from __future__ import annotations

from pathlib import Path

from skycull.core.models import ThresholdConfig
from skycull.utils.presets import ThresholdPreset, ThresholdPresetStore


def test_preset_store_seeds_target_based_defaults_and_roundtrips_json(tmp_path: Path) -> None:
    store = ThresholdPresetStore(tmp_path / "presets")
    seeded = store.ensure_default_presets()
    names = {p.name for p in seeded}
    assert {
        "Best Frames (Strict)",
        "Galaxies (Core & Star-Shape Safe)",
        "Broadband – Standard",
        "Bright Nebula / High Contrast",
        "Narrowband – High Cloud Tolerance",
    }.issubset(names)

    galaxy = store.load_preset("Galaxies (Core & Star-Shape Safe)")
    assert galaxy is not None
    assert galaxy.max_fwhm_px <= 4.0
    assert galaxy.max_eccentricity <= 0.56
    assert galaxy.max_faint_cloud == 1.8

    custom_cfg = ThresholdConfig(
        auto_mode=False,
        min_star_count=320,
        max_median_adu=4100.0,
        max_fwhm_px=3.9,
        max_eccentricity=0.58,
        max_faint_cloud=1.4,
    )
    saved_path = store.save_preset(
        ThresholdPreset.from_threshold_config("My Backyard LP", custom_cfg)
    )
    assert saved_path.parent == store.presets_dir
    assert saved_path.suffix == ".json"

    # Re-running ensure_default_presets must NEVER overwrite or delete custom presets
    store.ensure_default_presets()
    loaded = store.load_preset("My Backyard LP")
    assert loaded is not None
    assert loaded.to_threshold_config() == custom_cfg

    # Modifying a built-in preset must NEVER be overwritten on subsequent launches/updates
    customized_strict = store.load_preset("Best Frames (Strict)")
    assert customized_strict is not None
    customized_strict.max_faint_cloud = 1.35
    store.save_preset(customized_strict)
    store.ensure_default_presets()
    reloaded_strict = store.load_preset("Best Frames (Strict)")
    assert reloaded_strict is not None and reloaded_strict.max_faint_cloud == 1.35

    assert store.delete_preset("My Backyard LP") is True
    assert store.load_preset("My Backyard LP") is None

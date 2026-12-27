"""Unit & UI tests for v1.3.0 UX workflow, staging queue, rejection banners, and update checker."""

from __future__ import annotations

import json
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtWidgets import QApplication

from skycull import APP_VERSION
from skycull.app import bootstrap_services
from skycull.core.models import FrameRecord
from skycull.ui.dialogs.about_dialog import AboutDialog, is_startup_update_check_enabled
from skycull.ui.main_window import MainWindow
from skycull.ui.panels.bottom_filmstrip import FilmstripCard, summarize_rejection_reasons
from skycull.ui.panels.left_intake import StagingQueueWidget
from skycull.utils.updater import (
    build_cache_busted_url,
    check_for_updates,
    is_newer_version,
    parse_semver,
    parse_version_manifest,
)

REPO_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_repo_version_json_matches_app_version_constant() -> None:
    """Enforce AGENTS.md rule: version.json must stay in sync with APP_VERSION."""
    manifest_path = REPO_ROOT / "version.json"
    assert manifest_path.is_file(), "version.json missing from repo root"
    data = json.loads(manifest_path.read_text(encoding="utf-8"))
    assert data["version"] == APP_VERSION
    assert isinstance(data["release_date"], str) and len(data["release_date"]) == 10
    assert str(data["download_url"]).startswith("https://")
    assert isinstance(data["notes"], str) and len(data["notes"].strip()) > 10


def test_update_checker_semver_manifest_and_silent_offline_fallback() -> None:
    assert parse_semver("v1.3.0") == (1, 3, 0)
    assert is_newer_version("1.3.1", "1.3.0") is True
    assert is_newer_version("2.0.0", "1.9.9") is True
    assert is_newer_version("1.3.0", "1.3.0") is False
    assert is_newer_version("1.2.9", "1.3.0") is False

    busted = build_cache_busted_url("https://example.com/version.json")
    assert busted.startswith("https://example.com/version.json?t=")

    newer_payload = json.dumps(
        {
            "version": "9.9.9",
            "release_date": "2027-01-01",
            "download_url": "https://github.com/jurias2292/SkyCull/releases/latest",
            "notes": "Big new release.",
        }
    )
    res_new = parse_version_manifest(newer_payload, current_version="1.3.0")
    assert res_new.status == "update_available"
    assert res_new.latest_version == "9.9.9"
    assert res_new.download_url.startswith("https://")

    same_payload = json.dumps(
        {
            "version": "1.3.0",
            "release_date": "2026-12-27",
            "download_url": "https://github.com/jurias2292/SkyCull/releases/latest",
            "notes": "Current release.",
        }
    )
    res_same = parse_version_manifest(same_payload, current_version="1.3.0")
    assert res_same.status == "up_to_date"

    assert parse_version_manifest("not-json", current_version="1.3.0").status == "offline"

    # Unreachable local port fails silently and returns status='offline'
    offline_res = check_for_updates(
        current_version="1.3.0",
        manifest_url="http://127.0.0.1:9/nonexistent-version.json",
        timeout_s=0.3,
    )
    assert offline_res.status == "offline"


def test_carousel_rejection_reason_banners_priority_counts_and_tooltips(qapp: QApplication) -> None:
    """Yellow rejection banner displays plain-English priority label + count and full hover tooltip."""
    # Single reason: Light Clouds
    f_cloud = FrameRecord(
        id=1,
        file_name="Light_01.fit",
        status="REJECTED",
        reject_reasons=["Faint cloud (2.15 > 1.50)"],
    )
    banner, tip = summarize_rejection_reasons(f_cloud)
    assert banner == "Light Clouds"
    assert "Light Clouds" in tip and "2.15 > 1.50" in tip

    # Single reason: Elongated Stars
    f_elong = FrameRecord(
        id=2,
        file_name="Light_02.fit",
        status="REJECTED",
        is_elongated=True,
        reject_reasons=["High eccentricity (0.78 > 0.65)"],
    )
    banner, _tip = summarize_rejection_reasons(f_elong)
    assert banner == "Elongated Stars"

    # Single reason: Bloated Stars
    f_fwhm = FrameRecord(
        id=3,
        file_name="Light_03.fit",
        status="REJECTED",
        reject_reasons=["High FWHM (6.20 > 4.50)"],
    )
    assert summarize_rejection_reasons(f_fwhm)[0] == "Bloated Stars"

    # Single reason: Extreme Gradient (high median + elevated border peak sigma)
    f_grad = FrameRecord(
        id=4,
        file_name="Light_04.fit",
        status="REJECTED",
        bg_peak_sigma=3.2,
        reject_reasons=["High median (4500 > 2200)"],
    )
    assert summarize_rejection_reasons(f_grad)[0] == "Extreme Gradient"

    # Multi-reason priority: Obstruction beats Light Clouds & Bloated Stars -> "Obstruction +2"
    f_multi = FrameRecord(
        id=5,
        file_name="Light_05.fit",
        status="REJECTED",
        reject_reasons=[
            "High FWHM (6.10 > 4.50)",
            "Faint cloud (2.40 > 1.50)",
            "Local obstruction / gradient (5.4σ vs 1.2σ ref)",
        ],
    )
    banner_m, tip_m = summarize_rejection_reasons(f_multi)
    assert banner_m == "Obstruction +2"
    assert "Obstruction" in tip_m and "Light Clouds" in tip_m and "Bloated Stars" in tip_m

    # Verify FilmstripCard renders the yellow reason_badge next to REJECT with tooltip
    card = FilmstripCard(f_multi, frame_id=5)
    assert card.badge.text() == "REJECT"
    assert card.reason_badge.isHidden() is False
    assert card.reason_badge.text() == "Obstruction +2"
    assert "Light Clouds" in card.reason_badge.toolTip()
    assert card.elongated_badge.isHidden() is True

    # Accepted frame with mild elongation still shows subtle top-right Elongated warning, not reason_badge
    f_acc_elong = FrameRecord(
        id=6,
        file_name="Light_06.fit",
        status="ACCEPTED",
        is_elongated=True,
        reject_reasons=[],
    )
    card_acc = FilmstripCard(f_acc_elong, frame_id=6)
    assert card_acc.badge.text() == "ACCEPT"
    assert card_acc.reason_badge.isHidden() is True
    assert card_acc.elongated_badge.isHidden() is False


def test_staging_queue_appends_deduplicates_expands_and_removes_individually(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Pre-scan StagingQueueWidget combines multiple folders/files, deduplicates, and removes single files."""
    night1 = tmp_path / "Night1"
    night2 = tmp_path / "Night2"
    night1.mkdir()
    night2.mkdir()
    n1_a = night1 / "M42_001.fit"
    n1_b = night1 / "M42_002.fit"
    n2_a = night2 / "M42_003.fits"
    extra = tmp_path / "M42_extra.xisf"
    ignored = night1 / "notes.txt"
    for p in (n1_a, n1_b, n2_a, extra, ignored):
        p.write_bytes(b"stub")

    queue = StagingQueueWidget(kind_label="Lights", compact=False)

    # Add Night1 folder -> 2 FITS discovered (ignores notes.txt)
    assert queue.add_paths([night1]) == 2
    assert queue.file_count() == 2
    assert queue.source_count() == 1

    # Append Night2 folder + standalone .xisf file -> appends instead of overwriting!
    assert queue.add_paths([night2, extra]) == 2
    assert queue.file_count() == 4
    assert queue.source_count() == 3

    # Re-adding Night1 and already-staged files deduplicates cleanly (0 added)
    assert queue.add_paths([night1, n1_a, extra]) == 0
    assert queue.file_count() == 4

    # Expand Night1 folder node in QTreeWidget and remove just 1 child file (M42_001.fit)
    night1_node = queue.tree.topLevelItem(0)
    assert night1_node is not None
    assert night1_node.childCount() == 2
    child_0 = night1_node.child(0)
    queue.tree.clearSelection()
    child_0.setSelected(True)
    assert queue.remove_selected() == 1
    assert queue.file_count() == 3
    assert str(n1_a.resolve()) not in queue.staged_file_paths()
    assert str(n1_b.resolve()) in queue.staged_file_paths()

    # Clear removes everything cleanly
    queue.clear()
    assert queue.file_count() == 0
    assert queue.staged_file_paths() == []


def test_top_bar_export_rig_sync_and_about_update_toggle(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Rig dropdowns in top bar & 4. Export stay synced; startup update check defaults OFF."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)

    # Default Rig is selected out of the box so single-rig users never hit a roadblock
    assert window.current_profile().name == "Default Rig"
    assert window.right_panel.profile_combo.currentText() == "Default Rig"

    # Add a second profile and change it directly inside 4. Export -> syncs top bar!
    from skycull.core.models import EquipmentProfile

    store.save_profile(EquipmentProfile(name="Askar 103APO", telescope="Askar 103APO"))
    window.refresh_profiles()
    window.right_panel.profile_combo.setCurrentText("Askar 103APO")
    assert window.current_profile().name == "Askar 103APO"
    assert window.profile_combo.currentText() == "Askar 103APO"

    # AboutDialog update checker UI: startup toggle unchecked by default & persisted when checked
    assert is_startup_update_check_enabled(db) is False
    about = AboutDialog(paths=paths, db=db, require_acceptance=False, parent=window)
    about.suppress_update_dialogs = True
    assert about.startup_update_chk.isChecked() is False
    assert about.check_updates_btn.text() == "Check for Updates"
    about.startup_update_chk.setChecked(True)
    assert is_startup_update_check_enabled(db) is True

    # Explicit manual feedback messages for up-to-date and offline states
    from skycull.utils.updater import UpdateCheckResult

    about._on_update_check_finished(
        UpdateCheckResult(status="up_to_date", current_version=APP_VERSION, latest_version=APP_VERSION)
    )
    assert f"v{APP_VERSION} is the latest version" in about.last_update_feedback

    about._on_update_check_finished(UpdateCheckResult(status="offline", current_version=APP_VERSION))
    assert "Could not reach GitHub right now" in about.last_update_feedback

    # MainWindow manual check shows status/dialog; silent startup check stays quiet on offline/up-to-date
    window.suppress_completion_dialogs = True
    window._update_silent_mode = False
    window._on_update_check_finished(UpdateCheckResult(status="offline", current_version=APP_VERSION))
    assert "Could not reach GitHub right now" in window.statusBar().currentMessage()

    window.statusBar().showMessage("Ready")
    window._update_silent_mode = True
    window._on_update_check_finished(UpdateCheckResult(status="offline", current_version=APP_VERSION))
    assert window.statusBar().currentMessage() == "Ready"

    about.close()
    window.close()


def test_right_pane_no_horizontal_overflow_and_in_place_filmstrip_updates(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Toggling telescope name never expands RightExportPanel; Auto-Filter updates cards in-place."""
    from skycull.core.models import EquipmentProfile

    paths, db, store = bootstrap_services(base_dir=tmp_path)
    store.save_profile(
        EquipmentProfile(
            name="LongRig",
            telescope="Takahashi_FSQ-106EDX4_f3.6_Super_Long_Telescope_Name_Test",
        )
    )
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.suppress_completion_dialogs = True
    window.refresh_profiles(select_name="LongRig")

    frames = [
        FrameRecord(
            id=i,
            file_path=str(tmp_path / f"Light_M42_30.0s_LP_20261222-21255{i}.fit"),
            file_name=f"Light_M42_30.0s_LP_20261222-21255{i}.fit",
            frame_type="LIGHT",
            target_name="M42",
            filter_name="LP",
            exposure_s=30.0,
            star_count=400 if i < 4 else 50,
            median_adu=900.0 if i < 4 else 2500.0,
            bg_rms=15.0,
            fwhm_px=2.8,
            eccentricity=0.35,
            faint_cloud_score=0.2 if i < 4 else 2.6,
            status="ACCEPTED",
        )
        for i in range(1, 5)
    ]
    window.load_frames(frames)

    # 1. Toggling Include Telescope Name must NOT inflate rename_preview_lbl or RightExportPanel width
    width_before = window.right_panel.minimumSizeHint().width()
    window.right_panel.include_telescope_lights_chk.setChecked(True)
    qapp.processEvents()
    assert window.right_panel.rename_preview_lbl.minimumSizeHint().width() == 0
    assert "Takahashi_FSQ-106EDX4" in window.right_panel.rename_preview_lbl.text()
    assert window.right_panel.rename_preview_lbl.toolTip() == window.right_panel.rename_preview_lbl.text()
    assert window.right_panel.minimumSizeHint().width() <= width_before

    # 2. Switching presets / Auto-Filter updates FilmstripCard instances in-place (zero flashing/churn)
    initial_card_ids = {fid: id(card) for fid, card in window.filmstrip_panel._cards.items()}
    window.left_panel.sigma_combo.setCurrentIndex(0)  # Strict (1.5σ)
    qapp.processEvents()
    updated_card_ids = {fid: id(card) for fid, card in window.filmstrip_panel._cards.items()}
    assert updated_card_ids == initial_card_ids
    assert window.left_panel.filter_progress_container.isVisible() is False
    # All FilmstripCards must be parented inside _strip_container (never unparented top-level windows)
    assert all(
        card.parent() is window.filmstrip_panel._strip_container
        for card in window.filmstrip_panel._cards.values()
    )
    window.close()

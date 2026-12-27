"""Unit & UI tests for v1.4.0: graph-to-carousel sync, patchy-sky detection, twilight softening, quality_score, and clean CSV."""

from __future__ import annotations

import csv
import os
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import numpy as np
import pytest
from PySide6.QtWidgets import QApplication

from skycull.app import bootstrap_services
from skycull.core.analyzer import (
    analyze_image_array,
    compute_quality_scores,
    compute_relative_cloud_scores,
    evaluate_thresholds,
)
from skycull.core.exporter import export_metrics_csv, summary_csv_path_for
from skycull.core.models import FrameRecord, ThresholdConfig
from skycull.ui.main_window import MainWindow
from skycull.ui.panels.bottom_filmstrip import summarize_rejection_reasons


@pytest.fixture(scope="module")
def qapp() -> QApplication:
    app = QApplication.instance()
    if app is None:
        app = QApplication([])
    return app


def test_patchy_sky_noise_variance_catches_wispy_cloud_even_under_cloud_cutoff() -> None:
    """Localized noisy/patchy sky spike is detected by SEP rms() map and flagged in Auto mode."""
    rng = np.random.default_rng(123)
    h, w = 256, 256

    # Uniform clean frame vs frame with a noisy localized wispy-cloud patch in one quadrant
    clean_img = rng.normal(1000.0, 12.0, size=(h, w)).astype(np.float32)
    patchy_img = clean_img.copy()
    patchy_img[0:110, 0:110] += rng.normal(0.0, 28.0, size=(110, 110)).astype(np.float32)

    m_clean = analyze_image_array(clean_img)
    m_patchy = analyze_image_array(patchy_img)
    assert m_patchy.bg_noise_patchiness > m_clean.bg_noise_patchiness + 0.35

    # Group evaluation: patchy frame has low global faint_cloud_score (< 1.50) and normal median,
    # yet MUST be caught and rejected for localized patchy/noisy sky!
    frames = [
        FrameRecord(
            id=i,
            file_name=f"Light_M31_{i:02d}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=20.0,
            star_count=320,
            median_adu=1020.0,
            bg_rms=14.0,
            bg_peak_sigma=1.2,
            bg_noise_patchiness=0.09 + (i % 2) * 0.02,
            fwhm_px=2.8,
            eccentricity=0.34,
            faint_cloud_score=0.15,
        )
        for i in range(1, 8)
    ]
    patchy_frame = FrameRecord(
        id=8,
        file_name="Light_M31_patchy.fit",
        frame_type="LIGHT",
        target_name="M 31",
        filter_name="LP",
        exposure_s=20.0,
        star_count=310,
        median_adu=1060.0,  # global median barely shifted!
        bg_rms=16.5,
        bg_peak_sigma=1.5,
        bg_noise_patchiness=0.62,  # localized noise variance spike!
        fwhm_px=2.9,
        eccentricity=0.35,
        faint_cloud_score=0.85,  # well below 1.50!
    )
    frames.append(patchy_frame)

    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))
    assert all(f.status == "ACCEPTED" for f in frames[:7])
    assert patchy_frame.status == "REJECTED"
    assert any("patchy" in r.lower() for r in patchy_frame.reject_reasons)
    banner, _tip = summarize_rejection_reasons(patchy_frame)
    assert banner == "Patchy Sky"


def test_twilight_clearing_softening_recovers_clean_glow_without_passing_real_clouds() -> None:
    """Mild uniform twilight sky glow with solid stars & clean noise passes; real cloud still rejects."""
    frames = [
        FrameRecord(
            id=i,
            file_name=f"Light_M31_{i:02d}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=20.0,
            obs_night="2026-12-27",
            date_obs=f"2026-12-27T20:{i:02d}:00",
            star_count=350,
            median_adu=1000.0 + i * 10.0,
            bg_rms=15.0,
            bg_peak_sigma=1.1,
            bg_noise_patchiness=0.08,
            fwhm_px=2.8,
            eccentricity=0.35,
            faint_cloud_score=0.10,
        )
        for i in range(1, 9)
    ]

    # Clean twilight/clearing frame: mildly elevated sky glow (score 1.78 > 1.50),
    # BUT star count (340/350 = 97%), bg_rms (15.8), and patchiness (0.09) are crystal clean!
    twilight_clean = FrameRecord(
        id=9,
        file_name="Light_M31_twilight.fit",
        frame_type="LIGHT",
        target_name="M 31",
        filter_name="LP",
        exposure_s=20.0,
        obs_night="2026-12-27",
        date_obs="2026-12-27T20:20:00",
        star_count=340,
        median_adu=1120.0,
        bg_rms=15.8,
        bg_peak_sigma=1.2,
        bg_noise_patchiness=0.09,
        fwhm_px=2.8,
        eccentricity=0.35,
        faint_cloud_score=1.78,
    )

    # Real thin cloud frame: same 1.78 cloud score, but star count dropped AND noise rose!
    real_cloud = FrameRecord(
        id=10,
        file_name="Light_M31_cloud.fit",
        frame_type="LIGHT",
        target_name="M 31",
        filter_name="LP",
        exposure_s=20.0,
        obs_night="2026-12-27",
        date_obs="2026-12-27T20:22:00",
        star_count=265,  # dropped to 75%
        median_adu=1120.0,
        bg_rms=20.5,  # noisy sky
        bg_peak_sigma=1.4,
        bg_noise_patchiness=0.14,
        fwhm_px=2.9,
        eccentricity=0.36,
        faint_cloud_score=1.78,
    )
    frames.extend([twilight_clean, real_cloud])

    evaluate_thresholds(frames, ThresholdConfig(auto_mode=True))
    assert twilight_clean.status == "ACCEPTED"
    assert real_cloud.status == "REJECTED"
    assert any("faint cloud" in r.lower() for r in real_cloud.reject_reasons)


def test_quality_score_ranking_inspector_display_and_clean_csv(
    qapp: QApplication, tmp_path: Path
) -> None:
    """quality_score (0-100) ranks crisp > soft > clouded frames and exports cleanly to CSV & UI."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    frames = [
        FrameRecord(
            id=1,
            file_name="best.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=30.0,
            gain=100.0,
            offset_val=20.0,
            sensor_temp_c=-10.0,
            obs_night="2026-12-27",
            star_count=420,
            median_adu=950.0,
            bg_rms=14.0,
            bg_noise_patchiness=0.07,
            fwhm_px=2.4,
            hfr_px=1.2,
            eccentricity=0.31,
            faint_cloud_score=0.05,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=2,
            file_name="soft_trailed.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=30.0,
            gain=100.0,
            offset_val=20.0,
            sensor_temp_c=-10.0,
            obs_night="2026-12-27",
            star_count=340,
            median_adu=990.0,
            bg_rms=15.0,
            bg_noise_patchiness=0.10,
            fwhm_px=3.9,
            hfr_px=1.95,
            eccentricity=0.58,
            faint_cloud_score=0.45,
            status="ACCEPTED",
        ),
        FrameRecord(
            id=3,
            file_name="clouded.fit",
            frame_type="LIGHT",
            target_name="M 31",
            filter_name="LP",
            exposure_s=30.0,
            gain=100.0,
            offset_val=20.0,
            sensor_temp_c=-10.0,
            obs_night="2026-12-27",
            star_count=90,
            median_adu=2400.0,
            bg_rms=40.0,
            bg_noise_patchiness=0.55,
            fwhm_px=5.2,
            hfr_px=2.6,
            eccentricity=0.72,
            faint_cloud_score=3.10,
            status="REJECTED",
        ),
    ]
    compute_quality_scores(frames)
    assert frames[0].quality_score is not None
    assert frames[1].quality_score is not None
    assert frames[2].quality_score is not None
    assert 85.0 <= frames[0].quality_score <= 100.0
    assert frames[0].quality_score > frames[1].quality_score > frames[2].quality_score >= 0.0

    # Inspector displays quality_score cleanly
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.load_frames(frames)
    window.select_frame(1)
    assert f"{frames[0].quality_score:.1f} / 100" == window.center_panel._metric_labels["quality"].text()

    # Main CSV is strictly tabular (0 footer rows, numeric columns cleanly parseable)
    csv_path = export_metrics_csv(frames, tmp_path / "clean_metrics.csv")
    rows = list(csv.reader(csv_path.open("r", encoding="utf-8")))
    assert len(rows) == 4
    q_col = rows[0].index("quality_score")
    assert float(rows[1][q_col]) == pytest.approx(frames[0].quality_score)
    assert summary_csv_path_for(csv_path).is_file()
    window.close()


def test_graph_to_carousel_sync_reveals_filtered_frame_centers_and_avoids_loops(
    qapp: QApplication, tmp_path: Path
) -> None:
    """Clicking a scatter plot point reveals hidden filtered frames, centers carousel, and has no loop."""
    paths, db, store = bootstrap_services(base_dir=tmp_path)
    window = MainWindow(paths=paths, db=db, profile_store=store)
    window.resize(1200, 760)

    # 12 frames across 2 panels, with frame #10 being REJECTED in Panel 2 (far right of strip)
    frames = [
        FrameRecord(
            id=i,
            file_name=f"Light_M31_{i:02d}.fit",
            frame_type="LIGHT",
            target_name="M 31",
            mosaic_panel="Panel 1" if i <= 6 else "Panel 2",
            filter_name="LP",
            exposure_s=20.0,
            star_count=300 if i != 10 else 90,
            median_adu=1000.0 + i * 20.0,
            bg_rms=15.0,
            status="REJECTED" if i == 10 else "ACCEPTED",
            reject_reasons=["Light clouds"] if i == 10 else [],
        )
        for i in range(1, 13)
    ]
    window.load_frames(frames)
    qapp.processEvents()

    # Restrict carousel to Accepted ONLY AND Panel 1 ONLY -> frame #10 is hidden!
    window.filmstrip_panel.filter_acc_btn.click()
    idx_p1 = window.filmstrip_panel.panel_filter_combo.findText("M 31 — Panel 1")
    assert idx_p1 > 0
    window.filmstrip_panel.panel_filter_combo.setCurrentIndex(idx_p1)
    assert 10 not in window.filmstrip_panel._cards

    # Count how many times center_panel.frame_selected fires to verify zero recursive loop
    emits: list[int] = []
    window.center_panel.frame_selected.connect(emits.append)

    # Simulate clicking dot #10 on the Median vs. Star Count scatter plot
    window.center_panel.frame_selected.emit(10)
    qapp.processEvents()

    assert emits == [10]  # no recursive re-emission
    assert window._selected_frame_id == 10
    assert 10 in window.filmstrip_panel._cards
    assert window.filmstrip_panel._active_filter == "ALL"
    assert window.filmstrip_panel._active_panel_filter == ""
    assert window.filmstrip_panel._cards[10].property("selected") is True
    assert window.filmstrip_panel._last_scroll_target is not None
    assert window.filmstrip_panel.scroll_area.horizontalScrollBar().value() > 0
    window.close()

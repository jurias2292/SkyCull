"""Dedicated popup dialog to create, edit, and manage saved Equipment Profiles in ./data/profiles/."""

from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from skycull.core.models import EquipmentProfile
from skycull.utils.profiles import ProfileStore


class EquipmentProfileDialog(QDialog):
    """Popup dialog for adding, editing, and managing saved equipment profiles."""

    def __init__(
        self,
        profile_store: ProfileStore,
        initial_profile_name: str | None = None,
        add_new: bool = False,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self._store = profile_store
        self._loading = False
        self.selected_profile_name: str | None = initial_profile_name

        self.setWindowTitle("New Equipment Profile" if add_new else "Equipment Profiles")
        self.setMinimumWidth(480)
        self.setModal(True)
        self._build_ui()
        self._reload_list(select_name=initial_profile_name)
        if add_new:
            self._start_new_profile()

    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(16, 16, 16, 16)
        layout.setSpacing(10)

        header = QLabel("Equipment Profiles")
        header.setProperty("role", "sectionHeader")
        subtitle = QLabel("Saved offline as JSON in ./data/profiles/ for session exports and summaries.")
        subtitle.setProperty("role", "muted")
        subtitle.setWordWrap(True)

        top_row = QHBoxLayout()
        self.profile_combo = QComboBox()
        self.profile_combo.currentTextChanged.connect(self._on_selected_changed)
        self.new_btn = QPushButton("Add New")
        self.new_btn.clicked.connect(self._start_new_profile)
        self.delete_btn = QPushButton("Delete")
        self.delete_btn.setProperty("variant", "reject")
        self.delete_btn.clicked.connect(self._delete_current)
        top_row.addWidget(QLabel("Saved:"))
        top_row.addWidget(self.profile_combo, 1)
        top_row.addWidget(self.new_btn)
        top_row.addWidget(self.delete_btn)

        form = QFormLayout()
        form.setSpacing(6)
        self.name_edit = QLineEdit()
        self.name_edit.setPlaceholderText("e.g. Seestar S30 Pro / Backyard Rig")
        self.telescope_edit = QLineEdit()
        self.telescope_edit.setPlaceholderText("e.g. ZWO Seestar S30 Pro / Askar FRA400")
        self.camera_edit = QLineEdit()
        self.camera_edit.setPlaceholderText("e.g. IMX585 / ZWO ASI2600MM Pro")
        self.mount_edit = QLineEdit()
        self.mount_edit.setPlaceholderText("e.g. EQ Mode / ZWO AM5")
        self.guiding_edit = QLineEdit()
        self.guiding_edit.setPlaceholderText("e.g. Internal / OAG-L + ASI174MM Mini")
        self.filters_edit = QLineEdit()
        self.filters_edit.setPlaceholderText("e.g. LP Dual-Band / Antlia 3nm SHO")
        self.focal_edit = QLineEdit()
        self.focal_edit.setPlaceholderText("e.g. 160")
        self.aperture_edit = QLineEdit()
        self.aperture_edit.setPlaceholderText("e.g. 30")
        self.pixel_size_edit = QLineEdit()
        self.pixel_size_edit.setPlaceholderText("e.g. 2.9")
        self.accessories_edit = QLineEdit()
        self.accessories_edit.setPlaceholderText("e.g. Dew Shield, EAF, 0.7x Reducer")
        self.notes_edit = QPlainTextEdit()
        self.notes_edit.setMaximumHeight(68)
        self.notes_edit.setPlaceholderText("Optional rig notes...")

        form.addRow("Profile Name:", self.name_edit)
        form.addRow("Telescope:", self.telescope_edit)
        form.addRow("Camera:", self.camera_edit)
        form.addRow("Mount:", self.mount_edit)
        form.addRow("Guiding:", self.guiding_edit)
        form.addRow("Filters:", self.filters_edit)
        form.addRow("Focal Length (mm):", self.focal_edit)
        form.addRow("Aperture (mm):", self.aperture_edit)
        form.addRow("Pixel Size (µm):", self.pixel_size_edit)
        form.addRow("Accessories:", self.accessories_edit)
        form.addRow("Notes:", self.notes_edit)

        self.status_lbl = QLabel("")
        self.status_lbl.setProperty("role", "muted")

        btn_row = QHBoxLayout()
        btn_row.addWidget(self.status_lbl, 1)
        cancel_btn = QPushButton("Close")
        cancel_btn.clicked.connect(self.reject)
        self.save_btn = QPushButton("Save Profile")
        self.save_btn.setProperty("variant", "primary")
        self.save_btn.clicked.connect(self.save_and_accept)
        btn_row.addWidget(cancel_btn)
        btn_row.addWidget(self.save_btn)

        layout.addWidget(header)
        layout.addWidget(subtitle)
        layout.addLayout(top_row)
        layout.addLayout(form)
        layout.addLayout(btn_row)

    def _reload_list(self, select_name: str | None = None) -> None:
        self._loading = True
        try:
            self._store.ensure_default_profile()
            profiles = self._store.list_profiles()
            self.profile_combo.clear()
            for prof in profiles:
                self.profile_combo.addItem(prof.name)
            if select_name:
                idx = self.profile_combo.findText(select_name)
                if idx >= 0:
                    self.profile_combo.setCurrentIndex(idx)
        finally:
            self._loading = False
        if self.profile_combo.count() > 0:
            self._on_selected_changed(self.profile_combo.currentText())

    def _populate_fields(self, profile: EquipmentProfile) -> None:
        self.name_edit.setText(profile.name)
        self.telescope_edit.setText(profile.telescope)
        self.camera_edit.setText(profile.camera)
        self.mount_edit.setText(profile.mount)
        self.guiding_edit.setText(profile.guiding)
        self.filters_edit.setText(profile.filters)
        self.focal_edit.setText(profile.focal_length_mm)
        self.aperture_edit.setText(profile.aperture_mm)
        self.pixel_size_edit.setText(profile.pixel_size_um)
        self.accessories_edit.setText(profile.accessories)
        self.notes_edit.setPlainText(profile.notes)

    def _on_selected_changed(self, name: str) -> None:
        if self._loading or not name:
            return
        profile = self._store.load_profile(name)
        if profile is not None:
            self._populate_fields(profile)

    def _start_new_profile(self) -> None:
        self._populate_fields(EquipmentProfile(name=""))
        self.name_edit.setFocus()
        self.status_lbl.setText("Enter a profile name and click Save Profile.")

    def _collect_profile(self) -> EquipmentProfile:
        return EquipmentProfile(
            name=self.name_edit.text().strip(),
            telescope=self.telescope_edit.text().strip(),
            camera=self.camera_edit.text().strip(),
            mount=self.mount_edit.text().strip(),
            guiding=self.guiding_edit.text().strip(),
            filters=self.filters_edit.text().strip(),
            focal_length_mm=self.focal_edit.text().strip(),
            aperture_mm=self.aperture_edit.text().strip(),
            pixel_size_um=self.pixel_size_edit.text().strip(),
            accessories=self.accessories_edit.text().strip(),
            notes=self.notes_edit.toPlainText().strip(),
        )

    def save_and_accept(self) -> None:
        profile = self._collect_profile()
        if not profile.name:
            QMessageBox.warning(
                self,
                "Profile Name Required",
                "Please enter a name for this equipment profile before saving.",
            )
            self.name_edit.setFocus()
            return
        self._store.save_profile(profile)
        self.selected_profile_name = profile.name
        self.accept()

    def _delete_current(self) -> None:
        name = self.profile_combo.currentText().strip()
        if not name:
            return
        if self.profile_combo.count() <= 1:
            QMessageBox.information(
                self,
                "Cannot Delete Last Profile",
                "At least one equipment profile must remain saved.",
            )
            return
        reply = QMessageBox.warning(
            self,
            "Delete Equipment Profile",
            f"Delete saved equipment profile '{name}'?",
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.Cancel,
            QMessageBox.StandardButton.Cancel,
        )
        if reply == QMessageBox.StandardButton.Yes:
            self._store.delete_profile(name)
            self._reload_list()
            self.selected_profile_name = self.profile_combo.currentText().strip() or None

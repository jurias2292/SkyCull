"""ImPPG-inspired low-glare dark mode palette and QSS stylesheet for SkyCull."""

from __future__ import annotations

PALETTE = {
    "bg_window": "#11151b",
    "bg_panel": "#171c24",
    "bg_surface": "#1e2430",
    "bg_input": "#121720",
    "bg_hover": "#262f3f",
    "border": "#2a3342",
    "border_strong": "#3b475c",
    "text_primary": "#e5ecf4",
    "text_secondary": "#9aa7b8",
    "text_muted": "#6e7c8f",
    "accent": "#38bdf8",
    "accent_hover": "#56cbf9",
    "accent_pressed": "#0ea5e9",
    "accept": "#22c55e",
    "accept_bg": "#132a1d",
    "reject": "#ef4444",
    "reject_bg": "#2e1518",
    "warn": "#f59e0b",
    "warn_bg": "#2e2212",
}

DARK_QSS = f"""
QWidget {{
    background-color: {PALETTE["bg_window"]};
    color: {PALETTE["text_primary"]};
    font-family: "Segoe UI", "Inter", sans-serif;
    font-size: 9.5pt;
}}

QMainWindow {{
    background-color: {PALETTE["bg_window"]};
}}

QMenuBar {{
    background-color: {PALETTE["bg_panel"]};
    color: {PALETTE["text_primary"]};
    border-bottom: 1px solid {PALETTE["border"]};
    padding: 2px 6px;
}}

QMenuBar::item {{
    background: transparent;
    padding: 4px 10px;
    border-radius: 4px;
}}

QMenuBar::item:selected {{
    background-color: {PALETTE["bg_hover"]};
}}

QMenu {{
    background-color: {PALETTE["bg_panel"]};
    border: 1px solid {PALETTE["border_strong"]};
    padding: 4px;
}}

QMenu::item {{
    padding: 6px 22px 6px 12px;
    border-radius: 4px;
}}

QMenu::item:selected {{
    background-color: {PALETTE["bg_hover"]};
    color: {PALETTE["accent"]};
}}

QStatusBar {{
    background-color: {PALETTE["bg_panel"]};
    color: {PALETTE["text_secondary"]};
    border-top: 1px solid {PALETTE["border"]};
}}

QStatusBar::item {{
    border: none;
}}

QSplitter::handle {{
    background-color: {PALETTE["border"]};
}}

QSplitter::handle:horizontal {{
    width: 3px;
}}

QSplitter::handle:vertical {{
    height: 3px;
}}

QSplitter::handle:hover {{
    background-color: {PALETTE["accent"]};
}}

QScrollArea {{
    border: none;
    background-color: transparent;
}}

QGroupBox {{
    background-color: {PALETTE["bg_panel"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
    margin-top: 12px;
    padding: 12px 10px 10px 10px;
    font-weight: 600;
    color: {PALETTE["text_primary"]};
}}

QGroupBox::title {{
    subcontrol-origin: margin;
    subcontrol-position: top left;
    left: 10px;
    padding: 0 6px;
    color: {PALETTE["accent"]};
    background-color: {PALETTE["bg_panel"]};
}}

QLabel {{
    background-color: transparent;
}}

QLabel[role="muted"] {{
    color: {PALETTE["text_secondary"]};
}}

QLabel[role="sectionHeader"] {{
    color: {PALETTE["accent"]};
    font-weight: 600;
    font-size: 10pt;
}}

QLabel[role="mono"] {{
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 9pt;
}}

QLineEdit, QComboBox, QSpinBox, QDoubleSpinBox, QPlainTextEdit, QListWidget {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 4px;
    padding: 4px 7px;
    selection-background-color: {PALETTE["accent_pressed"]};
}}

QLineEdit:focus, QComboBox:focus, QSpinBox:focus, QDoubleSpinBox:focus, QPlainTextEdit:focus {{
    border: 1px solid {PALETTE["accent"]};
}}

QLineEdit:disabled, QSpinBox:disabled, QDoubleSpinBox:disabled {{
    color: {PALETTE["text_muted"]};
    background-color: {PALETTE["bg_window"]};
}}

QComboBox::drop-down {{
    border: none;
    width: 20px;
}}

QPushButton {{
    background-color: {PALETTE["bg_surface"]};
    color: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["border_strong"]};
    border-radius: 4px;
    padding: 5px 10px;
    font-weight: 500;
}}

QPushButton:hover {{
    background-color: {PALETTE["bg_hover"]};
    border-color: {PALETTE["accent"]};
}}

QPushButton:pressed {{
    background-color: {PALETTE["bg_input"]};
}}

QPushButton:disabled {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_muted"]};
    border-color: {PALETTE["border"]};
}}

QPushButton[variant="primary"] {{
    background-color: #164e63;
    border-color: {PALETTE["accent"]};
    color: #f0f9ff;
    font-weight: 600;
}}

QPushButton[variant="primary"]:hover {{
    background-color: #0e7490;
}}

QPushButton[variant="accept"] {{
    background-color: {PALETTE["accept_bg"]};
    border-color: {PALETTE["accept"]};
    color: #bbf7d0;
}}

QPushButton[variant="reject"] {{
    background-color: {PALETTE["reject_bg"]};
    border-color: {PALETTE["reject"]};
    color: #fecaca;
    font-weight: 600;
}}

QPushButton[variant="reject"]:hover {{
    background-color: #451a1f;
    border-color: #f87171;
    color: #ffffff;
}}

QPushButton[variant="compact"] {{
    padding: 3px 7px;
    font-size: 8.5pt;
}}

QPushButton[variant="iconClear"] {{
    padding: 1px 0px;
    font-weight: 700;
    color: {PALETTE["text_secondary"]};
}}

QPushButton[variant="iconClear"]:hover {{
    color: #fecaca;
    border-color: {PALETTE["reject"]};
    background-color: {PALETTE["reject_bg"]};
}}

QProgressBar {{
    background-color: #8b9bb0;
    color: #0b0e13;
    border: 1px solid {PALETTE["border_strong"]};
    border-radius: 4px;
    text-align: center;
    font-weight: 700;
    min-height: 20px;
}}

QProgressBar::chunk {{
    background-color: #f59e0b;
    border-radius: 3px;
}}

QPushButton[variant="warn"] {{
    background-color: {PALETTE["warn_bg"]};
    border-color: {PALETTE["warn"]};
    color: #fde68a;
}}

QPushButton[variant="chip"] {{
    background-color: {PALETTE["bg_input"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 10px;
    padding: 2px 8px;
    font-family: "Cascadia Code", "Consolas", monospace;
    font-size: 8.5pt;
    color: {PALETTE["accent"]};
}}

QPushButton[variant="chip"]:hover {{
    background-color: {PALETTE["bg_hover"]};
    border-color: {PALETTE["accent"]};
}}

QToolButton[variant="help"] {{
    background-color: {PALETTE["bg_input"]};
    color: {PALETTE["text_secondary"]};
    border: 1px solid {PALETTE["border_strong"]};
    border-radius: 9px;
    font-weight: 700;
    font-size: 8pt;
    padding: 0px;
}}

QToolButton[variant="help"]:hover {{
    color: {PALETTE["accent"]};
    border-color: {PALETTE["accent"]};
    background-color: {PALETTE["bg_hover"]};
}}

QCheckBox, QRadioButton {{
    background-color: transparent;
    spacing: 6px;
}}

QCheckBox::indicator, QRadioButton::indicator {{
    width: 14px;
    height: 14px;
    border: 1px solid {PALETTE["border_strong"]};
    background-color: {PALETTE["bg_input"]};
}}

QCheckBox::indicator {{
    border-radius: 3px;
}}

QRadioButton::indicator {{
    border-radius: 7px;
}}

QCheckBox::indicator:checked, QRadioButton::indicator:checked {{
    background-color: {PALETTE["accent"]};
    border-color: {PALETTE["accent"]};
}}

QSlider::groove:horizontal {{
    border: 1px solid {PALETTE["border"]};
    height: 5px;
    background: {PALETTE["bg_input"]};
    border-radius: 2px;
}}

QSlider::sub-page:horizontal {{
    background: {PALETTE["accent_pressed"]};
    border-radius: 2px;
}}

QSlider::handle:horizontal {{
    background: {PALETTE["text_primary"]};
    border: 1px solid {PALETTE["accent"]};
    width: 12px;
    height: 12px;
    margin: -4px 0;
    border-radius: 6px;
}}

QSlider::handle:horizontal:disabled {{
    background: {PALETTE["text_muted"]};
    border-color: {PALETTE["border"]};
}}

QFrame[role="dropzone"] {{
    background-color: {PALETTE["bg_input"]};
    border: 1.5px dashed {PALETTE["border_strong"]};
    border-radius: 6px;
}}

QFrame[role="dropzone"][dragActive="true"] {{
    border-color: {PALETTE["accent"]};
    background-color: #122334;
}}

QFrame[role="viewport"] {{
    background-color: #0b0e13;
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
}}

QFrame[role="metricCard"] {{
    background-color: {PALETTE["bg_surface"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 5px;
}}

QFrame[role="filmstripCard"] {{
    background-color: {PALETTE["bg_surface"]};
    border: 1px solid {PALETTE["border"]};
    border-radius: 6px;
}}

QFrame[role="filmstripCard"][selected="true"] {{
    border: 2px solid {PALETTE["accent"]};
    background-color: #1c2938;
}}

QScrollBar:vertical {{
    background: {PALETTE["bg_window"]};
    width: 10px;
    margin: 0;
}}

QScrollBar::handle:vertical {{
    background: {PALETTE["border_strong"]};
    min-height: 24px;
    border-radius: 4px;
}}

QScrollBar:horizontal {{
    background: {PALETTE["bg_window"]};
    height: 10px;
    margin: 0;
}}

QScrollBar::handle:horizontal {{
    background: {PALETTE["border_strong"]};
    min-width: 24px;
    border-radius: 4px;
}}

QScrollBar::add-line, QScrollBar::sub-line {{
    border: none;
    background: none;
}}
"""


def get_stylesheet() -> str:
    """Return the SkyCull dark-mode QSS stylesheet."""
    return DARK_QSS

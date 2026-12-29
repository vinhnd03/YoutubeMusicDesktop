from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.i18n import tr
from src.ui.icons import get_icon


class CookieGuideDialog(QDialog):
    """Actionable step-by-step dialog teaching users how to export Netscape cookies.txt."""

    def __init__(self, theme: str = "dark", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("cookie_guide.title"))
        self.setMinimumWidth(520)
        self.open_settings_requested = False

        root = QVBoxLayout(self)
        root.setContentsMargins(20, 18, 20, 18)
        root.setSpacing(12)

        header = QHBoxLayout()
        header.setSpacing(10)
        icon_lbl = QLabel(self)
        accent = "#60a5fa" if theme == "dark" else "#2563eb"
        icon_lbl.setPixmap(get_icon("info", accent, 24).pixmap(24, 24))
        heading = QLabel(tr("cookie_guide.heading"), self)
        heading.setObjectName("previewTitle")
        heading.setWordWrap(True)
        header.addWidget(icon_lbl)
        header.addWidget(heading, stretch=1)
        root.addLayout(header)

        intro = QLabel(tr("cookie_guide.intro"), self)
        intro.setWordWrap(True)
        root.addWidget(intro)

        steps_card = QFrame(self)
        steps_card.setObjectName("previewInfoCard")
        steps_layout = QVBoxLayout(steps_card)
        steps_layout.setContentsMargins(14, 12, 14, 12)
        steps_layout.setSpacing(8)
        for key in ("cookie_guide.step1", "cookie_guide.step2", "cookie_guide.step3", "cookie_guide.step4"):
            lbl = QLabel(tr(key), steps_card)
            lbl.setWordWrap(True)
            steps_layout.addWidget(lbl)
        root.addWidget(steps_card)

        warn_card = QFrame(self)
        warn_card.setObjectName("previewErrorCard")
        warn_layout = QHBoxLayout(warn_card)
        warn_layout.setContentsMargins(12, 10, 12, 10)
        warn_layout.setSpacing(8)
        warn_icon = QLabel(warn_card)
        warn_color = "#f87171" if theme == "dark" else "#dc2626"
        warn_icon.setPixmap(get_icon("warning", warn_color, 18).pixmap(18, 18))
        warn_lbl = QLabel(tr("cookie_guide.warning"), warn_card)
        warn_lbl.setWordWrap(True)
        warn_layout.addWidget(warn_icon, 0, Qt.AlignmentFlag.AlignTop)
        warn_layout.addWidget(warn_lbl, stretch=1)
        root.addWidget(warn_card)

        btn_row = QHBoxLayout()
        btn_row.setSpacing(10)
        btn_row.addStretch()

        self.open_settings_button = QPushButton(tr("cookie_guide.open_settings"), self)
        self.open_settings_button.setObjectName("primaryButton")
        self.open_settings_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.open_settings_button.clicked.connect(self._on_open_settings)

        close_btn = QPushButton(tr("cookie_guide.close"), self)
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.reject)

        btn_row.addWidget(close_btn)
        btn_row.addWidget(self.open_settings_button)
        root.addLayout(btn_row)

    def _on_open_settings(self) -> None:
        self.open_settings_requested = True
        self.accept()

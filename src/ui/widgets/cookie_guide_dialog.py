from __future__ import annotations

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import (
    QDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from src.i18n import tr
from src.ui.icons import get_icon


class CookieGuideDialog(QDialog):
    """Beginner-friendly step-by-step dialog explaining minimal YouTube cookie setup."""

    def __init__(self, theme: str = "dark", parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("cookie_guide.title"))
        self.setMinimumWidth(580)
        self.setMinimumHeight(520)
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

        scroll = QScrollArea(self)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setObjectName("previewScroll")

        body_host = QWidget(scroll)
        body_host.setObjectName("previewContentHost")
        body = QVBoxLayout(body_host)
        body.setContentsMargins(2, 2, 6, 2)
        body.setSpacing(12)

        intro = QLabel(tr("cookie_guide.intro"), body_host)
        intro.setWordWrap(True)
        body.addWidget(intro)

        # Method 1: Recommended 1-Click Built-in Flow
        auto_card = QFrame(body_host)
        auto_card.setObjectName("previewInfoCard")
        auto_layout = QVBoxLayout(auto_card)
        auto_layout.setContentsMargins(14, 12, 14, 12)
        auto_layout.setSpacing(7)

        auto_title = QLabel(tr("cookie_guide.method1_title"), auto_card)
        auto_title.setObjectName("previewSectionTitle")
        auto_title.setWordWrap(True)
        auto_layout.addWidget(auto_title)
        for key in (
            "cookie_guide.method1_step1",
            "cookie_guide.method1_step2",
            "cookie_guide.method1_step3",
            "cookie_guide.method1_step4",
        ):
            lbl = QLabel(tr(key), auto_card)
            lbl.setWordWrap(True)
            auto_layout.addWidget(lbl)
        body.addWidget(auto_card)

        # Method 2: Manual Netscape cookies.txt (minimal YouTube-only)
        manual_card = QFrame(body_host)
        manual_card.setObjectName("previewInfoCard")
        manual_layout = QVBoxLayout(manual_card)
        manual_layout.setContentsMargins(14, 12, 14, 12)
        manual_layout.setSpacing(7)

        manual_title = QLabel(tr("cookie_guide.method2_title"), manual_card)
        manual_title.setObjectName("previewSectionTitle")
        manual_title.setWordWrap(True)
        manual_layout.addWidget(manual_title)
        for key in (
            "cookie_guide.step1",
            "cookie_guide.step2",
            "cookie_guide.step3",
            "cookie_guide.step4",
        ):
            lbl = QLabel(tr(key), manual_card)
            lbl.setWordWrap(True)
            manual_layout.addWidget(lbl)
        body.addWidget(manual_card)

        # Minimal cookie & maintenance tips
        tips_card = QFrame(body_host)
        tips_card.setObjectName("previewInfoCard")
        tips_layout = QVBoxLayout(tips_card)
        tips_layout.setContentsMargins(14, 12, 14, 12)
        tips_layout.setSpacing(6)
        tips_title = QLabel(tr("cookie_guide.tips_title"), tips_card)
        tips_title.setObjectName("previewSectionTitle")
        tips_layout.addWidget(tips_title)
        for key in ("cookie_guide.tip_minimal", "cookie_guide.tip_refresh", "cookie_guide.tip_save"):
            lbl = QLabel(tr(key), tips_card)
            lbl.setWordWrap(True)
            tips_layout.addWidget(lbl)
        body.addWidget(tips_card)

        warn_card = QFrame(body_host)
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
        body.addWidget(warn_card)
        body.addStretch()

        scroll.setWidget(body_host)
        root.addWidget(scroll, stretch=1)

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

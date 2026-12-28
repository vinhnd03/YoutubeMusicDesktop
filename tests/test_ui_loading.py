from __future__ import annotations

from PyQt6.QtGui import QColor

from src.ui.widgets.loading import IndeterminateProgressBar, LoadingSpinner
from src.ui.widgets.url_input_bar import UrlInputBar


def test_loading_spinner_lifecycle_and_paint(qtbot) -> None:
    spinner = LoadingSpinner(size=20, color="#60a5fa")
    qtbot.addWidget(spinner)

    assert spinner.is_running is False
    assert spinner.isHidden() is True
    assert spinner._timer.isActive() is False

    spinner.start()
    assert spinner.is_running is True
    assert spinner.isVisible() is True
    qtbot.wait(60)
    assert spinner._timer.isActive() is True
    assert spinner._angle_deg > 0.0

    # Paint frame to verify no QPainter errors.
    pixmap = spinner.grab()
    assert not pixmap.isNull()

    # Hiding pauses timer; showing while running resumes it.
    spinner.hide()
    assert spinner._timer.isActive() is False
    spinner.show()
    assert spinner._timer.isActive() is True

    # Theme color update works dynamically.
    spinner.set_color("#ffffff")
    assert spinner._color == QColor("#ffffff")

    spinner.stop()
    assert spinner.is_running is False
    assert spinner.isHidden() is True
    assert spinner._timer.isActive() is False


def test_indeterminate_bar_lifecycle_and_theme_switch(qtbot) -> None:
    bar = IndeterminateProgressBar(theme="dark", height=3)
    bar.resize(320, 3)
    qtbot.addWidget(bar)
    bar.show()
    bar.start()

    assert bar.is_running is True
    assert bar._timer.isActive() is True
    qtbot.wait(60)
    assert bar._phase > 0.0

    bar.set_theme("light")
    assert bar._theme == "light"
    pixmap = bar.grab()
    assert not pixmap.isNull()

    # Invalid theme safely falls back to dark.
    bar.set_theme("unknown")
    assert bar._theme == "dark"

    bar.stop()
    assert bar.is_running is False
    assert bar.isHidden() is True
    assert bar._timer.isActive() is False


def test_url_input_bar_busy_overlays_and_resize(qtbot) -> None:
    bar = UrlInputBar(theme="dark", mode="audio")
    bar.resize(640, 60)
    qtbot.addWidget(bar)
    bar.show()

    assert bar.is_busy is False
    assert bar.spinner.is_running is False
    assert bar.loading_bar.is_running is False
    assert not bar.fetch_button.icon().isNull()

    bar.set_busy(True)
    assert bar.is_busy is True
    assert bar.url_input.isEnabled() is False
    assert bar.mode_combo.isEnabled() is False
    assert bar.fetch_button.isEnabled() is False
    assert bar.settings_button.isEnabled() is True
    assert bar.fetch_button.icon().isNull()
    assert bar.spinner.is_running is True
    assert bar.spinner.isVisible() is True
    assert bar.loading_bar.is_running is True
    assert bar.loading_bar.isVisible() is True
    assert bar.fetch_button.toolTip() == "Đang quét thông tin..."
    assert bar.fetch_button.accessibleName() == "Đang quét thông tin"

    # Resize keeps loading bar pinned flush along bottom edge and spinner centered.
    bar.resize(820, 64)
    assert bar.loading_bar.x() == 0
    assert bar.loading_bar.width() == bar.width()
    assert bar.loading_bar.y() + bar.loading_bar.height() == bar.height()
    expected_sx = (bar.fetch_button.width() - bar.spinner.width()) // 2
    expected_sy = (bar.fetch_button.height() - bar.spinner.height()) // 2
    assert bar.spinner.x() == expected_sx
    assert bar.spinner.y() == expected_sy

    # Theme switch while busy updates overlay colors without bringing back the download icon.
    bar.apply_icon_theme("light")
    assert bar.fetch_button.icon().isNull()
    assert bar.spinner._color == QColor("#ffffff")
    assert bar.loading_bar._theme == "light"

    # Switching back to idle restores icon and stops both timers.
    bar.set_busy(False)
    assert bar.is_busy is False
    assert bar.url_input.isEnabled() is True
    assert bar.mode_combo.isEnabled() is True
    assert bar.fetch_button.isEnabled() is True
    assert not bar.fetch_button.icon().isNull()
    assert bar.spinner.is_running is False
    assert bar.spinner.isHidden() is True
    assert bar.loading_bar.is_running is False
    assert bar.loading_bar.isHidden() is True
    assert bar.fetch_button.accessibleName() == "Tải xuống"

from __future__ import annotations

from src.i18n import set_language, tr
from src.ui.widgets.clipboard_banner import ClipboardBanner


def test_clipboard_banner_show_preview_dismiss_and_retranslate(qtbot) -> None:
    banner = ClipboardBanner()
    qtbot.addWidget(banner)

    assert banner.isHidden() is True
    assert banner.current_url == ""

    url = "https://www.youtube.com/watch?v=dQw4w9WgXcQ"
    banner.show_url(f"  {url}  ")
    assert banner.isHidden() is False
    assert banner.current_url == url
    assert banner._url_label.toolTip() == url

    emitted: list[str] = []
    dismissed: list[bool] = []
    banner.preview_requested.connect(emitted.append)
    banner.dismissed.connect(lambda: dismissed.append(True))

    banner.preview_button.click()
    assert emitted == [url]
    assert banner.isHidden() is True
    assert banner._auto_hide_timer.isActive() is False

    banner.show_url(url)
    banner.dismiss_button.click()
    assert dismissed == [True]
    assert banner.current_url == ""
    assert banner.isHidden() is True

    # Auto-hide timer triggers dismiss
    banner._auto_hide_timer.setInterval(40)
    banner.show_url(url)
    qtbot.waitUntil(lambda: banner.isHidden(), timeout=1000)
    assert len(dismissed) == 2

    # Retranslate updates button and prefix texts
    try:
        set_language("vi")
        banner.retranslate_ui()
        assert banner.preview_button.text() == tr("clip.preview_btn")
        assert banner.dismiss_button.text() == tr("clip.dismiss_btn")
    finally:
        set_language("en")

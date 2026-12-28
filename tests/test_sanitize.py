from __future__ import annotations

from pathlib import Path

from src.utils.sanitize import build_safe_output_path, sanitize_filename


def test_preserves_vietnamese_unicode_and_replaces_illegal_chars() -> None:
    raw = 'Sơn Tùng: "Nơi Này Có Anh?" / Official* MV|<>'
    cleaned = sanitize_filename(raw)
    assert "Sơn Tùng" in cleaned
    for bad in '<>:"/\\|?*':
        assert bad not in cleaned


def test_guards_windows_reserved_names() -> None:
    assert sanitize_filename("CON").startswith("_")
    assert sanitize_filename("nul.mp3").startswith("_")
    assert sanitize_filename("COM1").startswith("_")


def test_strips_trailing_dots_and_spaces_and_handles_empty() -> None:
    assert sanitize_filename("   Track Name. .  ") == "Track Name"
    assert sanitize_filename("   ", fallback="default_song") == "default_song"


def test_build_safe_output_path_respects_max_path(tmp_path: Path) -> None:
    long_title = "Bài hát rất dài " * 40
    out = build_safe_output_path(tmp_path, long_title, ext=".mp3", max_path=180)
    assert len(str(out)) <= 180
    assert out.suffix == ".mp3"
    assert out.parent == tmp_path.resolve()

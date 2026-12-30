from __future__ import annotations

from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QImage
from PyQt6.QtWidgets import QDialogButtonBox, QFileDialog, QMessageBox

from src.core.metadata_editor import EditableMetadata
from src.ui.widgets.edit_metadata_dialog import EditMetadataDialog


def _make_png_bytes(color: Qt.GlobalColor = Qt.GlobalColor.blue) -> bytes:
    img = QImage(32, 32, QImage.Format.Format_ARGB32)
    img.fill(color)
    from PyQt6.QtCore import QBuffer, QIODevice

    buf = QBuffer()
    buf.open(QIODevice.OpenModeFlag.WriteOnly)
    img.save(buf, "PNG")
    return bytes(buf.data())


def test_edit_metadata_dialog_mp3_fields_validation_and_cover(qtbot, tmp_path: Path, monkeypatch) -> None:
    mp3 = tmp_path / "track.mp3"
    mp3.write_bytes(b"mp3")
    cover_file = tmp_path / "cover.png"
    cover_file.write_bytes(_make_png_bytes())

    initial = EditableMetadata(title="Old", artist="Artist", album="Album", year="2025", genre="Pop")
    dlg = EditMetadataDialog(mp3, initial)
    qtbot.addWidget(dlg)

    assert dlg.remux_video_cb is None
    assert hasattr(dlg, "cover_preview")
    assert dlg.cover_modified is False

    warnings: list[str] = []
    monkeypatch.setattr(QMessageBox, "warning", lambda _p, _t, msg: warnings.append(msg))

    # Empty title is rejected
    dlg.title_input.setText("   ")
    dlg._on_save()
    assert len(warnings) == 1
    assert dlg.result() == 0

    # Pick valid cover image
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(cover_file), "Images"))
    dlg._pick_cover()
    assert dlg.cover_modified is True
    assert dlg.metadata().cover_bytes is not None

    # Clear cover image
    dlg._clear_cover()
    assert dlg.cover_modified is True
    assert dlg.metadata().cover_bytes is None

    # Invalid cover file warns without crashing
    bad_cover = tmp_path / "bad.png"
    bad_cover.write_bytes(b"not an image")
    monkeypatch.setattr(QFileDialog, "getOpenFileName", lambda *_a, **_kw: (str(bad_cover), "Images"))
    dlg._pick_cover()
    assert len(warnings) == 2

    # Valid metadata accepts and trims whitespace
    dlg.title_input.setText("  New Title  ")
    dlg.artist_input.setText("  New Artist  ")
    dlg.album_input.setText("  New Album  ")
    dlg.year_input.setText("2026")
    dlg.genre_input.setText("Rock")
    dlg._on_save()
    assert dlg.result() == 1
    meta = dlg.metadata()
    assert meta.title == "New Title"
    assert meta.artist == "New Artist"
    assert meta.album == "New Album"
    assert meta.year == "2026"
    assert meta.genre == "Rock"


def test_edit_metadata_dialog_video_has_remux_option(qtbot, tmp_path: Path) -> None:
    video = tmp_path / "clip.mp4"
    video.write_bytes(b"mp4")
    initial = EditableMetadata(title="Clip", artist="Creator")
    dlg = EditMetadataDialog(video, initial)
    qtbot.addWidget(dlg)

    assert not hasattr(dlg, "cover_preview")
    assert dlg.remux_video_cb is not None
    assert dlg.remux_video is False

    dlg.remux_video_cb.setChecked(True)
    assert dlg.remux_video is True

    buttons = dlg.findChild(QDialogButtonBox)
    assert buttons is not None
    cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
    assert cancel_btn is not None
    cancel_btn.click()
    assert dlg.result() == 0

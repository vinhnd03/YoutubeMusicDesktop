from __future__ import annotations

from pathlib import Path
from typing import Optional

from PyQt6.QtCore import Qt
from PyQt6.QtGui import QPixmap
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDialogButtonBox,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from src.core.metadata_editor import EditableMetadata, VIDEO_EXTENSIONS, load_cover_file_bytes
from src.i18n import tr


class EditMetadataDialog(QDialog):
    """Dialog for editing track title, artist, album, year, genre, and optional cover art."""

    def __init__(
        self,
        file_path: Path | str,
        initial: EditableMetadata,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("meta.title"))
        self.setMinimumWidth(480)
        self._file_path = Path(file_path)
        self._is_video = self._file_path.suffix.lower() in VIDEO_EXTENSIONS
        self._is_mp3 = self._file_path.suffix.lower() == ".mp3"
        self._cover_bytes: Optional[bytes] = initial.cover_bytes
        self._cover_modified = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        form = QFormLayout()
        form.setVerticalSpacing(10)
        form.setHorizontalSpacing(14)

        self.title_input = QLineEdit(initial.title, self)
        self.artist_input = QLineEdit(initial.artist, self)
        self.album_input = QLineEdit(initial.album, self)
        self.year_input = QLineEdit(initial.year, self)
        self.year_input.setMaxLength(10)
        self.genre_input = QLineEdit(initial.genre, self)

        form.addRow(tr("meta.field_title"), self.title_input)
        form.addRow(tr("meta.field_artist"), self.artist_input)
        form.addRow(tr("meta.field_album"), self.album_input)
        form.addRow(tr("meta.field_year"), self.year_input)
        form.addRow(tr("meta.field_genre"), self.genre_input)

        if self._is_mp3:
            cover_row = QHBoxLayout()
            cover_row.setSpacing(10)
            self.cover_preview = QLabel(self)
            self.cover_preview.setFixedSize(64, 64)
            self.cover_preview.setAlignment(Qt.AlignmentFlag.AlignCenter)
            self.cover_preview.setObjectName("previewThumbFrame")
            self._refresh_cover_preview()

            self.change_cover_btn = QPushButton(tr("meta.cover_change"), self)
            self.change_cover_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.change_cover_btn.clicked.connect(self._pick_cover)

            self.clear_cover_btn = QPushButton(tr("meta.cover_clear"), self)
            self.clear_cover_btn.setCursor(Qt.CursorShape.PointingHandCursor)
            self.clear_cover_btn.clicked.connect(self._clear_cover)

            cover_row.addWidget(self.cover_preview)
            cover_row.addWidget(self.change_cover_btn)
            cover_row.addWidget(self.clear_cover_btn)
            cover_row.addStretch()
            form.addRow(tr("meta.cover_label"), cover_row)

        root.addLayout(form)

        self.remux_video_cb: Optional[QCheckBox] = None
        if self._is_video:
            hint = QLabel(tr("meta.video_hint"), self)
            hint.setObjectName("mutedLabel")
            hint.setWordWrap(True)
            root.addWidget(hint)
            self.remux_video_cb = QCheckBox(tr("meta.remux_video"), self)
            self.remux_video_cb.setChecked(False)
            root.addWidget(self.remux_video_cb)

        buttons = QDialogButtonBox(
            QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel,
            self,
        )
        save_btn = buttons.button(QDialogButtonBox.StandardButton.Save)
        cancel_btn = buttons.button(QDialogButtonBox.StandardButton.Cancel)
        if save_btn is not None:
            save_btn.setText(tr("common.save"))
            save_btn.setObjectName("primaryButton")
            save_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        if cancel_btn is not None:
            cancel_btn.setText(tr("common.cancel"))
            cancel_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        buttons.accepted.connect(self._on_save)
        buttons.rejected.connect(self.reject)
        root.addWidget(buttons)

    @property
    def cover_modified(self) -> bool:
        return self._cover_modified

    @property
    def remux_video(self) -> bool:
        return bool(self.remux_video_cb is not None and self.remux_video_cb.isChecked())

    def metadata(self) -> EditableMetadata:
        return EditableMetadata(
            title=self.title_input.text().strip(),
            artist=self.artist_input.text().strip(),
            album=self.album_input.text().strip(),
            year=self.year_input.text().strip(),
            genre=self.genre_input.text().strip(),
            cover_bytes=self._cover_bytes,
        )

    def _refresh_cover_preview(self) -> None:
        if not hasattr(self, "cover_preview"):
            return
        pm = QPixmap()
        if self._cover_bytes:
            pm.loadFromData(self._cover_bytes)
        if not pm.isNull():
            self.cover_preview.setPixmap(
                pm.scaled(64, 64, Qt.AspectRatioMode.KeepAspectRatioByExpanding, Qt.TransformationMode.SmoothTransformation)
            )
            self.cover_preview.setText("")
        else:
            self.cover_preview.setPixmap(QPixmap())
            self.cover_preview.setText("—")

    def _pick_cover(self) -> None:
        selected, _ = QFileDialog.getOpenFileName(
            self,
            tr("meta.pick_cover_title"),
            str(self._file_path.parent),
            tr("meta.pick_cover_filter"),
        )
        if not selected:
            return
        try:
            self._cover_bytes = load_cover_file_bytes(selected)
            self._cover_modified = True
            self._refresh_cover_preview()
        except Exception as exc:
            QMessageBox.warning(self, tr("meta.title"), str(exc))

    def _clear_cover(self) -> None:
        self._cover_bytes = None
        self._cover_modified = True
        self._refresh_cover_preview()

    def _on_save(self) -> None:
        if not self.title_input.text().strip():
            QMessageBox.warning(self, tr("meta.title"), tr("meta.empty_title_err"))
            self.title_input.setFocus()
            return
        self.accept()

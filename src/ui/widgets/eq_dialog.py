from __future__ import annotations

from typing import Optional

from PyQt6.QtCore import Qt, pyqtSignal
from PyQt6.QtWidgets import (
    QCheckBox,
    QDialog,
    QDoubleSpinBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSlider,
    QVBoxLayout,
    QWidget,
)

from src.core.models import EQ_FREQUENCIES_HZ, EQ_PRESETS
from src.i18n import tr
from src.ui.widgets.controls import NoWheelComboBox
from src.utils.paths import get_ffmpeg_path

_BAND_LABELS = ("60 Hz", "230 Hz", "910 Hz", "3.6 kHz", "14 kHz")


class EqDialog(QDialog):
    """5-band Equalizer and EBU R128 loudness normalization settings dialog."""

    eq_changed = pyqtSignal(bool, str, list)  # enabled, preset, bands_db
    loudness_changed = pyqtSignal(bool, float)  # enabled, target_lufs

    def __init__(
        self,
        eq_enabled: bool,
        eq_preset: str,
        eq_bands_db: list[float],
        loudness_enabled: bool,
        target_lufs: float,
        ffmpeg_custom_path: str = "",
        measured_lufs: Optional[float] = None,
        computed_gain: float = 1.0,
        parent: Optional[QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setWindowTitle(tr("eq.title").replace("&&", "&"))
        self.setMinimumWidth(470)
        self._syncing = False

        root = QVBoxLayout(self)
        root.setContentsMargins(18, 16, 18, 16)
        root.setSpacing(12)

        has_ffmpeg = get_ffmpeg_path(ffmpeg_custom_path) is not None

        self.eq_enabled_cb = QCheckBox(tr("eq.enable"), self)
        self.eq_enabled_cb.setChecked(eq_enabled and has_ffmpeg)
        self.eq_enabled_cb.setEnabled(has_ffmpeg)
        self.eq_enabled_cb.toggled.connect(self._emit_eq)
        root.addWidget(self.eq_enabled_cb)

        if not has_ffmpeg:
            warn = QLabel(tr("eq.ffmpeg_missing"), self)
            warn.setObjectName("queueRowMeta")
            warn.setProperty("error", "true")
            warn.setWordWrap(True)
            root.addWidget(warn)

        preset_row = QHBoxLayout()
        preset_row.setSpacing(8)
        preset_row.addWidget(QLabel(tr("eq.preset"), self))
        self.preset_combo = NoWheelComboBox(self)
        self.preset_combo.setMinimumWidth(160)
        for key in (*EQ_PRESETS.keys(), "custom"):
            self.preset_combo.addItem(tr(f"eq.preset_{key}"), key)
        idx = self.preset_combo.findData(eq_preset)
        if idx >= 0:
            self.preset_combo.setCurrentIndex(idx)
        self.preset_combo.currentIndexChanged.connect(self._on_preset_changed)

        self.reset_button = QPushButton(tr("eq.reset"), self)
        self.reset_button.setCursor(Qt.CursorShape.PointingHandCursor)
        self.reset_button.clicked.connect(self._reset_flat)

        preset_row.addWidget(self.preset_combo)
        preset_row.addStretch()
        preset_row.addWidget(self.reset_button)
        root.addLayout(preset_row)

        bands_card = QFrame(self)
        bands_card.setObjectName("previewInfoCard")
        bands_layout = QHBoxLayout(bands_card)
        bands_layout.setContentsMargins(16, 14, 16, 14)
        bands_layout.setSpacing(14)

        self._sliders: list[QSlider] = []
        self._value_labels: list[QLabel] = []
        safe_bands = list(eq_bands_db)[: len(EQ_FREQUENCIES_HZ)]
        while len(safe_bands) < len(EQ_FREQUENCIES_HZ):
            safe_bands.append(0.0)

        for i, label_text in enumerate(_BAND_LABELS):
            col = QVBoxLayout()
            col.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_lbl = QLabel(f"{safe_bands[i]:+.1f} dB", bands_card)
            val_lbl.setObjectName("mutedLabel")
            val_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)
            val_lbl.setMinimumWidth(56)

            slider = QSlider(Qt.Orientation.Vertical, bands_card)
            slider.setRange(-24, 24)  # 0.5 dB steps -> -12.0..+12.0 dB
            slider.setValue(int(round(max(-12.0, min(12.0, safe_bands[i])) * 2)))
            slider.setMinimumHeight(140)
            slider.valueChanged.connect(lambda v, idx=i: self._on_slider_changed(idx, v))

            freq_lbl = QLabel(label_text, bands_card)
            freq_lbl.setAlignment(Qt.AlignmentFlag.AlignCenter)

            col.addWidget(val_lbl)
            col.addWidget(slider, 0, Qt.AlignmentFlag.AlignHCenter)
            col.addWidget(freq_lbl)
            bands_layout.addLayout(col)
            self._sliders.append(slider)
            self._value_labels.append(val_lbl)

        root.addWidget(bands_card)

        note = QLabel(tr("eq.note"), self)
        note.setObjectName("mutedLabel")
        note.setWordWrap(True)
        root.addWidget(note)

        # Loudness normalization card
        norm_card = QFrame(self)
        norm_card.setObjectName("previewInfoCard")
        norm_layout = QVBoxLayout(norm_card)
        norm_layout.setContentsMargins(14, 12, 14, 12)
        norm_layout.setSpacing(8)

        self.loudness_cb = QCheckBox(tr("eq.loudness_enable"), norm_card)
        self.loudness_cb.setChecked(loudness_enabled)
        self.loudness_cb.toggled.connect(self._emit_loudness)

        target_row = QHBoxLayout()
        target_row.addWidget(QLabel(tr("eq.loudness_target"), norm_card))
        self.target_lufs_spin = QDoubleSpinBox(norm_card)
        self.target_lufs_spin.setMinimumWidth(124)
        self.target_lufs_spin.setRange(-24.0, -8.0)
        self.target_lufs_spin.setSingleStep(0.5)
        self.target_lufs_spin.setSuffix(" LUFS")
        self.target_lufs_spin.setValue(max(-24.0, min(-8.0, float(target_lufs))))
        self.target_lufs_spin.valueChanged.connect(self._emit_loudness)
        target_row.addWidget(self.target_lufs_spin)
        target_row.addStretch()

        self.measured_label = QLabel(norm_card)
        self.measured_label.setObjectName("mutedLabel")
        self.update_measured_loudness(measured_lufs, computed_gain)

        norm_layout.addWidget(self.loudness_cb)
        norm_layout.addLayout(target_row)
        norm_layout.addWidget(self.measured_label)
        root.addWidget(norm_card)

        close_row = QHBoxLayout()
        close_row.addStretch()
        close_btn = QPushButton(tr("cookie_guide.close"), self)
        close_btn.setObjectName("primaryButton")
        close_btn.setCursor(Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(self.accept)
        close_row.addWidget(close_btn)
        root.addLayout(close_row)

    def current_bands(self) -> list[float]:
        return [s.value() / 2.0 for s in self._sliders]

    def update_measured_loudness(self, measured_lufs: Optional[float], gain: float = 1.0) -> None:
        if measured_lufs is None:
            self.measured_label.setText(tr("eq.loudness_unmeasured"))
        else:
            self.measured_label.setText(tr("eq.loudness_current", lufs=measured_lufs, gain=gain))

    def _on_preset_changed(self, _index: int) -> None:
        if self._syncing:
            return
        preset = str(self.preset_combo.currentData() or "flat")
        if preset in EQ_PRESETS:
            self._syncing = True
            try:
                for slider, lbl, gain_db in zip(self._sliders, self._value_labels, EQ_PRESETS[preset]):
                    slider.setValue(int(round(gain_db * 2)))
                    lbl.setText(f"{gain_db:+.1f} dB")
            finally:
                self._syncing = False
            self._emit_eq()

    def _on_slider_changed(self, idx: int, raw_val: int) -> None:
        gain_db = raw_val / 2.0
        self._value_labels[idx].setText(f"{gain_db:+.1f} dB")
        if self._syncing:
            return
        self._syncing = True
        try:
            custom_idx = self.preset_combo.findData("custom")
            if custom_idx >= 0:
                self.preset_combo.setCurrentIndex(custom_idx)
        finally:
            self._syncing = False
        self._emit_eq()

    def _reset_flat(self) -> None:
        flat_idx = self.preset_combo.findData("flat")
        if flat_idx >= 0:
            self.preset_combo.setCurrentIndex(flat_idx)
        self._on_preset_changed(flat_idx)

    def _emit_eq(self) -> None:
        preset = str(self.preset_combo.currentData() or "custom")
        self.eq_changed.emit(self.eq_enabled_cb.isChecked(), preset, self.current_bands())

    def _emit_loudness(self) -> None:
        self.loudness_changed.emit(self.loudness_cb.isChecked(), float(self.target_lufs_spin.value()))

#!/usr/bin/env python3
"""
Koe VC — 초저지연 실시간 AI 보이스 체인저 (Beatrice v2) — macOS 전용 GUI
- ~/Library/Application Support/KoeVC/models 및 로컬 models 폴더의 Beatrice v2 모델 자동 탐색·로드
- 실시간 모니터링 체크박스 + 볼륨 조절 + 원본 목소리 비교(바이패스) 토글
- 마이크 / 가상마이크 출력 / 모니터링 출력 장치 개별 선택
- 피치·포먼트·억양·게인 실시간 슬라이더 + 숫자 직접 입력 + 원클릭 초기화 + 실시간 VU 미터
"""

import json
import os
import struct
import subprocess
import sys
import threading
import time
from pathlib import Path

import numpy as np
import sounddevice as sd
from pedalboard import load_plugin
from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QFont
from PySide6.QtWidgets import (
    QAbstractSpinBox,
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QMainWindow,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
    RESOURCE_DIR = Path(sys._MEIPASS)
    APP_RESOURCES = Path(sys.executable).resolve().parent.parent / "Resources"
    VST3_PATH = APP_RESOURCES / "bundled" / "beatrice_2.0.0-rc.3.vst3"
    BUNDLED_DRIVER_DIR = APP_RESOURCES / "bundled"
else:
    RESOURCE_DIR = Path(__file__).resolve().parent
    VST3_PATH = Path.home() / "Library/Audio/Plug-Ins/VST3/beatrice_2.0.0-rc.3.vst3"
    BUNDLED_DRIVER_DIR = RESOURCE_DIR / "drivers"

SETTINGS_DIR = Path.home() / "Library/Application Support/KoeVC"
USER_MODELS_DIR = SETTINGS_DIR / "models"
SETTINGS_DIR.mkdir(parents=True, exist_ok=True)
USER_MODELS_DIR.mkdir(parents=True, exist_ok=True)


def _find_bundled_driver() -> Path | None:
    if BUNDLED_DRIVER_DIR.exists():
        for p in sorted(BUNDLED_DRIVER_DIR.glob("*.driver")):
            if p.is_dir():
                return p
    return None


BUNDLED_DRIVER = _find_bundled_driver()
HAL_DIR = Path("/Library/Audio/Plug-Ins/HAL")
INSTALLED_DRIVER = HAL_DIR / (BUNDLED_DRIVER.name if BUNDLED_DRIVER else "KoeVirtualMic.driver")
SETTINGS_FILE = SETTINGS_DIR / "ui_settings.json"
CHECK_SVG = RESOURCE_DIR / "check.svg"
CHEVRON_SVG = RESOURCE_DIR / "chevron_down.svg"
SR = 48000


def discover_models() -> list[tuple[str, Path]]:
    """Discover Beatrice v2 .toml voice models from user models dir and local/bundled models dir."""
    if os.environ.get("KOE_VC_PREVIEW_MODE") == "1":
        return [("Custom Voice Model (16k)", Path("/dev/null"))]

    found: list[tuple[str, Path]] = []
    seen: set[Path] = set()
    search_roots = [USER_MODELS_DIR, RESOURCE_DIR / "models"]
    for root in search_roots:
        if not root.exists():
            continue
        for toml_path in sorted(root.rglob("*.toml")):
            resolved = toml_path.resolve()
            if resolved in seen:
                continue
            seen.add(resolved)
            rel_parent = toml_path.parent.name if toml_path.parent != root else toml_path.stem
            label = rel_parent.replace("_", " ").strip() or toml_path.stem
            found.append((label, toml_path))
    return found

DEFAULT_PARAMS = {
    "pitch_shift_st": 9.0,
    "formant_shift_st": 0.0,
    "intonation_intensity": 1.0,
    "input_gain_db": 0.0,
    "output_gain_db": 0.0,
}

JUCE_B64_ALPHA = ".ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+"


def juce_b64_encode(data: bytes) -> str:
    out = []
    bits = 0
    nbits = 0
    for b in data:
        bits |= b << nbits
        nbits += 8
        while nbits >= 6:
            out.append(JUCE_B64_ALPHA[bits & 63])
            bits >>= 6
            nbits -= 6
    if nbits > 0:
        out.append(JUCE_B64_ALPHA[bits & 63])
    return f"{len(data)}." + "".join(out)


def build_beatrice_model_state(toml_path: Path) -> bytes:
    """Build Beatrice VST3 raw_state directly to auto-load a .toml model with zero UI clicks."""
    path_bytes = str(toml_path).encode("utf-8")
    inner = struct.pack("<hii", 1, 2, len(path_bytes)) + path_bytes
    blob = struct.pack("<i", len(inner)) + inner
    xml = (
        f'<?xml version="1.0" encoding="UTF-8"?> '
        f"<VST3PluginState><IComponent>{juce_b64_encode(blob)}</IComponent></VST3PluginState>\x00"
    ).encode("latin1")
    return b"VC2!" + struct.pack("<I", len(xml)) + xml


DARK_STYLE = f"""
QMainWindow, QDialog, QMessageBox {{
    background-color: #1b1e26;
    color: #eef1f8;
}}
QMessageBox QLabel {{
    color: #eef1f8;
    font-size: 13px;
}}
QWidget#rootWidget {{
    background-color: #13151a;
    color: #e8ecf4;
    font-family: -apple-system, "Apple SD Gothic Neo", sans-serif;
    font-size: 13px;
}}
QFrame#card {{
    background-color: #1b1e26;
    border: 1px solid #2a2f3d;
    border-radius: 12px;
}}
QLabel, QCheckBox, QSlider {{
    background-color: transparent;
    color: #dfe4f0;
}}
QLabel#sectionTitle {{
    font-size: 13px;
    font-weight: 700;
    color: #9fb0cc;
}}
QLabel#valueLabel {{
    color: #b7c3d9;
}}
QDoubleSpinBox, QSpinBox {{
    background-color: #20242e;
    border: 1px solid #30374a;
    border-radius: 6px;
    padding: 3px 6px;
    color: #eef1f8;
    font-weight: 600;
}}
QDoubleSpinBox:hover, QSpinBox:hover {{
    border-color: #4b556e;
}}
QDoubleSpinBox:focus, QSpinBox:focus {{
    border-color: #3b82f6;
    background-color: #252b38;
}}
QLabel#badgeIdle {{
    background-color: #20242e;
    border: 1px solid #303647;
    border-radius: 11px;
    padding: 4px 11px;
    color: #9aa4b8;
    font-size: 12px;
    font-weight: 600;
}}
QLabel#badgeActive {{
    background-color: rgba(46, 160, 67, 0.16);
    border: 1px solid rgba(63, 185, 80, 0.55);
    border-radius: 11px;
    padding: 4px 11px;
    color: #4ade80;
    font-size: 12px;
    font-weight: 700;
}}
QComboBox {{
    background-color: #242833;
    border: 1px solid #343b4d;
    border-radius: 7px;
    padding: 6px 28px 6px 10px;
    color: #eef1f8;
    min-height: 20px;
}}
QComboBox:hover {{
    border-color: #4b556e;
}}
QComboBox::drop-down {{
    subcontrol-origin: padding;
    subcontrol-position: top right;
    width: 24px;
    border: none;
}}
QComboBox::down-arrow {{
    image: url({CHEVRON_SVG});
    width: 12px;
    height: 12px;
}}
QComboBox QAbstractItemView {{
    background-color: #20242e;
    border: 1px solid #3a4256;
    selection-background-color: #3b82f6;
    color: #eef1f8;
    padding: 4px;
}}
QPushButton {{
    background-color: #252a36;
    border: 1px solid #363d4f;
    border-radius: 7px;
    padding: 6px 12px;
    color: #e4e8f2;
    font-weight: 600;
}}
QPushButton:hover {{
    background-color: #2f3545;
    border-color: #4a546d;
}}
QPushButton#ghostBtn {{
    background-color: transparent;
    border: 1px solid #2e3445;
    border-radius: 6px;
    padding: 3px 9px;
    font-size: 11px;
    color: #9aa4b8;
}}
QPushButton#ghostBtn:hover {{
    background-color: #252a36;
    color: #eef1f8;
}}
QPushButton#startBtn {{
    background-color: #2ea043;
    border: none;
    border-radius: 10px;
    color: white;
    font-size: 15px;
    font-weight: 700;
    padding: 13px 18px;
}}
QPushButton#startBtn:hover {{ background-color: #3fb950; }}
QPushButton#stopBtn {{
    background-color: #da3633;
    border: none;
    border-radius: 10px;
    color: white;
    font-size: 15px;
    font-weight: 700;
    padding: 13px 18px;
}}
QPushButton#stopBtn:hover {{ background-color: #f85149; }}
QCheckBox {{
    spacing: 8px;
    font-weight: 600;
    color: #eef1f8;
}}
QCheckBox::indicator {{
    width: 18px;
    height: 18px;
    border-radius: 5px;
    border: 1px solid #485168;
    background-color: #242833;
}}
QCheckBox::indicator:hover {{
    border-color: #60a5fa;
}}
QCheckBox::indicator:checked {{
    background-color: #3b82f6;
    border-color: #3b82f6;
    image: url({CHECK_SVG});
}}
QProgressBar {{
    background-color: #12141a;
    border: 1px solid #282d3a;
    border-radius: 5px;
    height: 10px;
}}
QProgressBar::chunk {{
    background-color: qlineargradient(x1:0, y1:0, x2:1, y2:0, stop:0 #22c55e, stop:0.8 #4ade80, stop:1 #facc15);
    border-radius: 4px;
}}
QSlider::groove:horizontal {{
    height: 6px;
    background: #282e3b;
    border-radius: 3px;
}}
QSlider::sub-page:horizontal {{
    background: #3b82f6;
    border-radius: 3px;
}}
QSlider::handle:horizontal {{
    background: #f1f5f9;
    border: 2px solid #3b82f6;
    width: 14px;
    height: 14px;
    margin: -6px 0;
    border-radius: 9px;
}}
QSlider::handle:horizontal:hover {{
    background: #ffffff;
    border-color: #60a5fa;
}}
"""


class ResetSlider(QSlider):
    """QSlider that resets to its default value on double-click (DAW style)."""

    def __init__(self, orientation, default_int: int, parent=None) -> None:
        super().__init__(orientation, parent)
        self._default_int = default_int
        self.setToolTip("더블클릭하면 기본값으로 초기화됩니다")

    def mouseDoubleClickEvent(self, event) -> None:
        self.setValue(self._default_int)
        event.accept()


class AudioEngine:
    """Real-time Beatrice v2 audio engine with auto-loaded model, live monitoring, and bypass."""

    def __init__(self) -> None:
        self.plugin = load_plugin(str(VST3_PATH))
        self.lock = threading.Lock()
        self.running = False
        self.in_stream: sd.InputStream | None = None
        self.main_out_stream: sd.OutputStream | None = None
        self.mon_out_stream: sd.OutputStream | None = None

        self.monitor_enabled = True
        self.monitor_volume = 1.0
        self.bypass_enabled = False
        self.input_level = 0.0
        self.output_level = 0.0
        self.proc_ms = 0.0
        self.total_latency_ms = 0.0

    def load_model(self, toml_path: Path) -> None:
        raw = build_beatrice_model_state(toml_path)
        with self.lock:
            self.plugin.raw_state = raw

    def set_param(self, name: str, value: float) -> None:
        if name in self.plugin.parameters:
            with self.lock:
                setattr(self.plugin, name, float(value))

    def start(
        self,
        in_dev: int | None,
        main_out_dev: int | None,
        mon_out_dev: int | None,
        blocksize: int,
    ) -> None:
        self.stop()
        same_out = main_out_dev is not None and mon_out_dev is not None and main_out_dev == mon_out_dev

        if main_out_dev is not None:
            out_ch = min(2, sd.query_devices(main_out_dev, "output")["max_output_channels"])
            self.main_out_stream = sd.OutputStream(
                samplerate=SR,
                blocksize=blocksize,
                device=main_out_dev,
                channels=out_ch,
                dtype="float32",
                latency="low",
            )
            self.main_out_stream.start()

        if mon_out_dev is not None and not same_out:
            mon_ch = min(2, sd.query_devices(mon_out_dev, "output")["max_output_channels"])
            self.mon_out_stream = sd.OutputStream(
                samplerate=SR,
                blocksize=blocksize,
                device=mon_out_dev,
                channels=mon_ch,
                dtype="float32",
                latency="low",
            )
            self.mon_out_stream.start()

        def callback(indata, frames, time_info, status):
            t0 = time.perf_counter()
            mono = indata[:, 0:1].T.astype(np.float32)
            in_rms = float(np.sqrt(np.mean(mono * mono) + 1e-12))
            self.input_level = min(1.0, in_rms * 5.0)

            if self.bypass_enabled:
                out_mono = mono[0]
                self.proc_ms = 0.0
            else:
                with self.lock:
                    processed = self.plugin(mono, SR, reset=False)
                out_mono = processed[0].astype(np.float32)
                self.proc_ms = (time.perf_counter() - t0) * 1000.0

            out_rms = float(np.sqrt(np.mean(out_mono * out_mono) + 1e-12))
            self.output_level = min(1.0, out_rms * 5.0)

            if self.main_out_stream is not None:
                buf = out_mono * (self.monitor_volume if self.monitor_enabled else 0.0) if same_out else out_mono
                ch = self.main_out_stream.channels
                arr = buf[:, None] if ch == 1 else np.column_stack([buf, buf])
                try:
                    self.main_out_stream.write(arr)
                except Exception:
                    pass

            if self.mon_out_stream is not None:
                buf = (out_mono * self.monitor_volume) if self.monitor_enabled else np.zeros_like(out_mono)
                ch = self.mon_out_stream.channels
                arr = buf[:, None] if ch == 1 else np.column_stack([buf, buf])
                try:
                    self.mon_out_stream.write(arr)
                except Exception:
                    pass

        self.in_stream = sd.InputStream(
            samplerate=SR,
            blocksize=blocksize,
            device=in_dev,
            channels=1,
            dtype="float32",
            latency="low",
            callback=callback,
        )
        self.in_stream.start()
        in_lat = self.in_stream.latency * 1000.0
        out_lat = (
            self.mon_out_stream.latency * 1000.0
            if self.mon_out_stream is not None
            else (self.main_out_stream.latency * 1000.0 if self.main_out_stream is not None else 0.0)
        )
        self.total_latency_ms = in_lat + out_lat + 40.0
        self.running = True

    def stop(self) -> None:
        self.running = False
        for s in (self.in_stream, self.main_out_stream, self.mon_out_stream):
            if s is not None:
                try:
                    s.stop()
                    s.close()
                except Exception:
                    pass
        self.in_stream = None
        self.main_out_stream = None
        self.mon_out_stream = None
        self.input_level = 0.0
        self.output_level = 0.0


class KoeVCWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Koe VC — 실시간 보이스 체인저")
        self.setMinimumWidth(540)
        self.engine = AudioEngine()
        self.settings = self._load_settings()

        root = QWidget()
        root.setObjectName("rootWidget")
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setSpacing(14)
        layout.setContentsMargins(18, 18, 18, 18)

        # Header
        header = QHBoxLayout()
        title = QLabel("Koe VC — 실시간 보이스 체인저")
        f = QFont()
        f.setPointSize(17)
        f.setBold(True)
        title.setFont(f)

        self.status_badge = QLabel("● 대기 중")
        self.status_badge.setObjectName("badgeIdle")
        header.addWidget(title)
        header.addStretch()
        header.addWidget(self.status_badge)
        layout.addLayout(header)

        # Model Selector Row
        model_row = QHBoxLayout()
        model_lbl = QLabel("음성 모델")
        model_lbl.setFixedWidth(90)
        self.model_combo = QComboBox()
        self.model_combo.currentIndexChanged.connect(self._on_model_change)
        open_models_btn = QPushButton("모델 폴더")
        open_models_btn.setObjectName("ghostBtn")
        open_models_btn.setToolTip(f"Beatrice v2 모델(.toml)을 넣을 폴더 열기:\n{USER_MODELS_DIR}")
        open_models_btn.clicked.connect(self._open_models_dir)
        reload_models_btn = QPushButton("새로고침")
        reload_models_btn.setObjectName("ghostBtn")
        reload_models_btn.clicked.connect(self._populate_models)
        model_row.addWidget(model_lbl)
        model_row.addWidget(self.model_combo, 1)
        model_row.addWidget(open_models_btn)
        model_row.addWidget(reload_models_btn)
        layout.addLayout(model_row)

        # Card 1: Audio Routing + Monitoring
        io_card = QFrame()
        io_card.setObjectName("card")
        io_vbox = QVBoxLayout(io_card)
        io_vbox.setContentsMargins(16, 14, 16, 14)
        io_vbox.setSpacing(12)

        io_head = QHBoxLayout()
        io_title = QLabel("오디오 장치 및 모니터링")
        io_title.setObjectName("sectionTitle")
        self.driver_btn = QPushButton()
        self.driver_btn.setObjectName("ghostBtn")
        self.driver_btn.clicked.connect(self._toggle_virtual_mic_driver)
        refresh_btn = QPushButton("장치 새로고침")
        refresh_btn.setObjectName("ghostBtn")
        refresh_btn.clicked.connect(self._refresh_audio_devices)
        io_head.addWidget(io_title)
        io_head.addStretch()
        io_head.addWidget(self.driver_btn)
        io_head.addWidget(refresh_btn)
        io_vbox.addLayout(io_head)
        self._update_driver_btn()

        io_grid = QGridLayout()
        io_grid.setHorizontalSpacing(12)
        io_grid.setVerticalSpacing(10)
        io_grid.setColumnMinimumWidth(0, 145)
        io_grid.setColumnStretch(1, 1)
        io_grid.setColumnMinimumWidth(2, 78)

        io_grid.addWidget(QLabel("입력 마이크"), 0, 0)
        self.in_combo = QComboBox()
        io_grid.addWidget(self.in_combo, 0, 1, 1, 2)

        io_grid.addWidget(QLabel("가상 마이크 (디스코드)"), 1, 0)
        self.main_out_combo = QComboBox()
        io_grid.addWidget(self.main_out_combo, 1, 1, 1, 2)

        # Monitoring + Bypass toggle row
        cb_row = QHBoxLayout()
        cb_row.setSpacing(18)
        self.monitor_cb = QCheckBox("내 이어폰/스피커로 모니터링 듣기")
        self.monitor_cb.setChecked(self.settings.get("monitor_enabled", True))
        self.monitor_cb.toggled.connect(self._on_monitor_toggle)

        self.bypass_cb = QCheckBox("원본 목소리 비교")
        self.bypass_cb.setChecked(False)
        self.bypass_cb.toggled.connect(self._on_bypass_toggle)

        cb_row.addWidget(self.monitor_cb)
        cb_row.addStretch()
        cb_row.addWidget(self.bypass_cb)
        io_grid.addLayout(cb_row, 2, 0, 1, 3)

        io_grid.addWidget(QLabel("모니터링 출력 장치"), 3, 0)
        self.mon_out_combo = QComboBox()
        io_grid.addWidget(self.mon_out_combo, 3, 1, 1, 2)

        io_grid.addWidget(QLabel("모니터링 볼륨"), 4, 0)
        self.mon_vol_slider = ResetSlider(Qt.Horizontal, 100)
        self.mon_vol_slider.setRange(0, 150)
        self.mon_vol_spin = QSpinBox()
        self.mon_vol_spin.setRange(0, 150)
        self.mon_vol_spin.setSuffix("%")
        self.mon_vol_spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
        self.mon_vol_spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        self.mon_vol_spin.setFixedWidth(74)

        init_mon_vol = int(self.settings.get("monitor_volume", 100))
        self.mon_vol_slider.setValue(init_mon_vol)
        self.mon_vol_spin.setValue(init_mon_vol)

        def _sync_mon_from_slider(v: int) -> None:
            if self.mon_vol_spin.value() != v:
                self.mon_vol_spin.blockSignals(True)
                self.mon_vol_spin.setValue(v)
                self.mon_vol_spin.blockSignals(False)
            self._on_mon_vol_change(v)

        def _sync_mon_from_spin(v: int) -> None:
            if self.mon_vol_slider.value() != v:
                self.mon_vol_slider.blockSignals(True)
                self.mon_vol_slider.setValue(v)
                self.mon_vol_slider.blockSignals(False)
            self._on_mon_vol_change(v)

        self.mon_vol_slider.valueChanged.connect(_sync_mon_from_slider)
        self.mon_vol_spin.valueChanged.connect(_sync_mon_from_spin)
        io_grid.addWidget(self.mon_vol_slider, 4, 1)
        io_grid.addWidget(self.mon_vol_spin, 4, 2)

        io_grid.addWidget(QLabel("마이크 입력 게이지"), 5, 0)
        self.in_meter = QProgressBar()
        self.in_meter.setRange(0, 100)
        self.in_meter.setTextVisible(False)
        self.in_meter_val = QLabel("0%")
        self.in_meter_val.setObjectName("valueLabel")
        self.in_meter_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        io_grid.addWidget(self.in_meter, 5, 1)
        io_grid.addWidget(self.in_meter_val, 5, 2)

        io_grid.addWidget(QLabel("변환 출력 게이지"), 6, 0)
        self.out_meter = QProgressBar()
        self.out_meter.setRange(0, 100)
        self.out_meter.setTextVisible(False)
        self.out_meter_val = QLabel("0%")
        self.out_meter_val.setObjectName("valueLabel")
        self.out_meter_val.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
        io_grid.addWidget(self.out_meter, 6, 1)
        io_grid.addWidget(self.out_meter_val, 6, 2)

        io_vbox.addLayout(io_grid)
        layout.addWidget(io_card)

        # Card 2: Voice Tuning
        tune_card = QFrame()
        tune_card.setObjectName("card")
        tune_vbox = QVBoxLayout(tune_card)
        tune_vbox.setContentsMargins(16, 14, 16, 14)
        tune_vbox.setSpacing(12)

        tune_head = QHBoxLayout()
        tune_title = QLabel("음색 · 지연시간 튜닝 (실시간 반영)")
        tune_title.setObjectName("sectionTitle")
        reset_btn = QPushButton("기본값 초기화")
        reset_btn.setObjectName("ghostBtn")
        reset_btn.clicked.connect(self._reset_tuning)
        tune_head.addWidget(tune_title)
        tune_head.addStretch()
        tune_head.addWidget(reset_btn)
        tune_vbox.addLayout(tune_head)

        tune_grid = QGridLayout()
        tune_grid.setHorizontalSpacing(12)
        tune_grid.setVerticalSpacing(10)
        tune_grid.setColumnMinimumWidth(0, 145)
        tune_grid.setColumnStretch(1, 1)
        tune_grid.setColumnMinimumWidth(2, 78)

        self.sliders = {}
        specs = [
            ("pitch_shift_st", "피치 시프트 (반음)", -120, 180, 10.0, self.settings.get("pitch_shift_st", 9.0), " st", 0.5),
            ("formant_shift_st", "포먼트 시프트", -60, 60, 10.0, self.settings.get("formant_shift_st", 0.0), " st", 0.1),
            ("intonation_intensity", "억양 강도", 0, 200, 100.0, self.settings.get("intonation_intensity", 1.0), " x", 0.05),
            ("input_gain_db", "입력 게인", -120, 120, 10.0, self.settings.get("input_gain_db", 0.0), " dB", 0.5),
            ("output_gain_db", "출력 게인", -120, 120, 10.0, self.settings.get("output_gain_db", 0.0), " dB", 0.5),
        ]
        for row, (key, label, lo, hi, scale, init_val, suffix, step) in enumerate(specs):
            def_int = int(round(DEFAULT_PARAMS[key] * scale))
            slider = ResetSlider(Qt.Horizontal, def_int)
            slider.setRange(lo, hi)
            slider.setValue(int(round(init_val * scale)))

            spin = QDoubleSpinBox()
            spin.setRange(lo / scale, hi / scale)
            spin.setDecimals(1)
            spin.setSingleStep(step)
            spin.setSuffix(suffix)
            spin.setButtonSymbols(QAbstractSpinBox.NoButtons)
            spin.setAlignment(Qt.AlignRight | Qt.AlignVCenter)
            spin.setFixedWidth(74)
            spin.setValue(init_val)

            tune_grid.addWidget(QLabel(label), row, 0)
            tune_grid.addWidget(slider, row, 1)
            tune_grid.addWidget(spin, row, 2)

            def make_cbs(k=key, sc=scale, sl=slider, sp=spin):
                def _from_slider(v: int) -> None:
                    real_v = v / sc
                    if abs(sp.value() - real_v) > 1e-4:
                        sp.blockSignals(True)
                        sp.setValue(real_v)
                        sp.blockSignals(False)
                    self.engine.set_param(k, real_v)

                def _from_spin(real_v: float) -> None:
                    iv = int(round(real_v * sc))
                    if sl.value() != iv:
                        sl.blockSignals(True)
                        sl.setValue(iv)
                        sl.blockSignals(False)
                    self.engine.set_param(k, real_v)

                return _from_slider, _from_spin

            cb_sl, cb_sp = make_cbs()
            slider.valueChanged.connect(cb_sl)
            spin.valueChanged.connect(cb_sp)
            cb_sl(slider.value())
            self.sliders[key] = (slider, scale)

        tune_grid.addWidget(QLabel("오디오 버퍼 크기"), len(specs), 0)
        self.buf_combo = QComboBox()
        self.buf_combo.addItem("128 samples (2.7ms - 초저지연)", 128)
        self.buf_combo.addItem("256 samples (5.3ms - 권장)", 256)
        self.buf_combo.addItem("512 samples (10.7ms - 안정적)", 512)
        saved_buf = self.settings.get("blocksize", 256)
        idx = self.buf_combo.findData(saved_buf)
        self.buf_combo.setCurrentIndex(idx if idx >= 0 else 1)
        tune_grid.addWidget(self.buf_combo, len(specs), 1, 1, 2)

        tune_vbox.addLayout(tune_grid)
        layout.addWidget(tune_card)

        # Primary Start/Stop Button
        self.toggle_btn = QPushButton("▶  실시간 음성 변환 시작")
        self.toggle_btn.setObjectName("startBtn")
        self.toggle_btn.clicked.connect(self._toggle_stream)
        layout.addWidget(self.toggle_btn)

        # Discover and auto-load first/saved Beatrice v2 model
        self._populate_models()
        self._populate_devices()
        self._on_monitor_toggle(self.monitor_cb.isChecked())
        self._on_mon_vol_change(self.mon_vol_slider.value())

        self.timer = QTimer(self)
        self.timer.timeout.connect(self._update_meters)
        self.timer.start(33)

    def _open_models_dir(self) -> None:
        USER_MODELS_DIR.mkdir(parents=True, exist_ok=True)
        subprocess.run(["open", str(USER_MODELS_DIR)], check=False)

    def _populate_models(self) -> None:
        prev_label = self.model_combo.currentText() or self.settings.get("selected_model", "")
        self.model_combo.blockSignals(True)
        self.model_combo.clear()
        models = discover_models()
        if models:
            for label, path in models:
                self.model_combo.addItem(label, str(path))
            idx = self.model_combo.findText(prev_label)
            self.model_combo.setCurrentIndex(idx if idx >= 0 else 0)
        else:
            self.model_combo.addItem("모델 없음 — '모델 폴더'에 Beatrice v2 모델 추가", "")
        self.model_combo.blockSignals(False)
        self._on_model_change(self.model_combo.currentIndex())

    def _reset_tuning(self) -> None:
        for key, default_val in DEFAULT_PARAMS.items():
            slider, scale = self.sliders[key]
            slider.setValue(int(round(default_val * scale)))

    def _on_model_change(self, index: int) -> None:
        path_str = self.model_combo.itemData(index)
        if not path_str or path_str == "/dev/null":
            return
        self.engine.load_model(Path(path_str))
        for key, (slider, scale) in self.sliders.items():
            self.engine.set_param(key, slider.value() / scale)

    def _load_settings(self) -> dict:
        if SETTINGS_FILE.exists():
            try:
                return json.loads(SETTINGS_FILE.read_text(encoding="utf-8"))
            except Exception:
                pass
        return {}

    def _save_settings(self) -> None:
        data = {
            "selected_model": self.model_combo.currentText(),
            "monitor_enabled": self.monitor_cb.isChecked(),
            "monitor_volume": self.mon_vol_slider.value(),
            "blocksize": self.buf_combo.currentData(),
            "in_dev_name": self.in_combo.currentText(),
            "main_out_name": self.main_out_combo.currentText(),
            "mon_out_name": self.mon_out_combo.currentText(),
        }
        for key, (slider, scale) in self.sliders.items():
            data[key] = slider.value() / scale
        SETTINGS_FILE.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")

    def _update_driver_btn(self) -> None:
        if INSTALLED_DRIVER.exists():
            self.driver_btn.setText("가상 마이크 제거")
            self.driver_btn.setStyleSheet("")
            self.driver_btn.setVisible(True)
        elif BUNDLED_DRIVER and BUNDLED_DRIVER.exists():
            self.driver_btn.setText("가상 마이크 설치")
            self.driver_btn.setStyleSheet(
                "QPushButton { background-color: rgba(59,130,246,0.18); border: 1px solid #3b82f6; color: #93c5fd; }"
                "QPushButton:hover { background-color: rgba(59,130,246,0.32); color: #ffffff; }"
            )
            self.driver_btn.setVisible(True)
        else:
            self.driver_btn.setVisible(False)

    def _refresh_audio_devices(self) -> None:
        was_running = self.engine.running
        if was_running:
            self._toggle_stream()
        try:
            sd._terminate()
            sd._initialize()
        except Exception:
            pass
        self._populate_devices()
        self._update_driver_btn()

    def _toggle_virtual_mic_driver(self) -> None:
        if self.engine.running:
            self._toggle_stream()

        driver_label = INSTALLED_DRIVER.stem
        if INSTALLED_DRIVER.exists():
            reply = QMessageBox.question(
                self,
                "가상 마이크 제거",
                f"시스템에서 '{driver_label}' 가상 마이크 드라이버를 제거할까요?",
                QMessageBox.Yes | QMessageBox.No,
            )
            if reply != QMessageBox.Yes:
                return
            shell_cmd = (
                f"rm -rf '{INSTALLED_DRIVER}' && killall -9 coreaudiod || true"
            )
        else:
            if not BUNDLED_DRIVER or not BUNDLED_DRIVER.exists():
                QMessageBox.critical(self, "드라이버 없음", "내장 가상 마이크 드라이버를 찾을 수 없습니다.")
                return
            shell_cmd = (
                f"mkdir -p /Library/Audio/Plug-Ins/HAL && "
                f"rm -rf '{INSTALLED_DRIVER}' && "
                f"cp -R '{BUNDLED_DRIVER}' '{INSTALLED_DRIVER}' && "
                f"chown -R root:wheel '{INSTALLED_DRIVER}' && "
                f"killall -9 coreaudiod || true"
            )

        osa = f'do shell script "{shell_cmd}" with administrator privileges'
        res = subprocess.run(["osascript", "-e", osa], capture_output=True, text=True)
        if res.returncode != 0:
            if "User canceled" not in res.stderr:
                QMessageBox.warning(self, "권한/설치 취소", res.stderr.strip() or "설치가 취소되었습니다.")
            return

        # Wait briefly for coreaudiod to finish restarting and re-registering HAL plugins
        time.sleep(1.5)
        self._refresh_audio_devices()
        if INSTALLED_DRIVER.exists():
            QMessageBox.information(
                self,
                "설치 완료",
                f"'{driver_label}' 가상 마이크가 설치되었습니다!\n"
                "이제 디스코드·OBS·줌 입력 마이크에서 해당 가상 마이크를 선택하시면 됩니다.",
            )

    def _populate_devices(self) -> None:
        self.in_combo.clear()
        self.main_out_combo.clear()
        self.mon_out_combo.clear()

        self.main_out_combo.addItem("없음 (내 모니터링만 사용)", None)
        devs = sd.query_devices()
        default_in = sd.default.device[0]
        default_out = sd.default.device[1]

        vmic_idx = -1
        blackhole_idx = -1
        for idx, dev in enumerate(devs):
            name = dev["name"]
            if dev["max_input_channels"] > 0:
                self.in_combo.addItem(f"[{idx}] {name}", idx)
            if dev["max_output_channels"] > 0:
                self.main_out_combo.addItem(f"[{idx}] {name}", idx)
                self.mon_out_combo.addItem(f"[{idx}] {name}", idx)
                if "virtual mic" in name.lower():
                    vmic_idx = self.main_out_combo.count() - 1
                elif "blackhole" in name.lower():
                    blackhole_idx = self.main_out_combo.count() - 1

        saved_in = self.settings.get("in_dev_name", "")
        if saved_in and self.in_combo.findText(saved_in) >= 0:
            self.in_combo.setCurrentText(saved_in)
        elif default_in is not None:
            i = self.in_combo.findData(default_in)
            if i >= 0:
                self.in_combo.setCurrentIndex(i)

        saved_main = self.settings.get("main_out_name", "")
        if vmic_idx >= 0 and (not saved_main or "없음" in saved_main):
            self.main_out_combo.setCurrentIndex(vmic_idx)
        elif saved_main and self.main_out_combo.findText(saved_main) >= 0:
            self.main_out_combo.setCurrentText(saved_main)
        elif vmic_idx >= 0:
            self.main_out_combo.setCurrentIndex(vmic_idx)
        elif blackhole_idx >= 0:
            self.main_out_combo.setCurrentIndex(blackhole_idx)

        saved_mon = self.settings.get("mon_out_name", "")
        if saved_mon and self.mon_out_combo.findText(saved_mon) >= 0:
            self.mon_out_combo.setCurrentText(saved_mon)
        elif default_out is not None:
            i = self.mon_out_combo.findData(default_out)
            if i >= 0:
                self.mon_out_combo.setCurrentIndex(i)

    def _on_monitor_toggle(self, checked: bool) -> None:
        self.engine.monitor_enabled = checked
        self.mon_out_combo.setEnabled(checked)
        self.mon_vol_slider.setEnabled(checked)
        self.mon_vol_spin.setEnabled(checked)

    def _on_bypass_toggle(self, checked: bool) -> None:
        self.engine.bypass_enabled = checked

    def _on_mon_vol_change(self, val: int) -> None:
        self.engine.monitor_volume = val / 100.0

    def _set_badge(self, active: bool, text: str) -> None:
        self.status_badge.setText(text)
        self.status_badge.setObjectName("badgeActive" if active else "badgeIdle")
        self.status_badge.style().unpolish(self.status_badge)
        self.status_badge.style().polish(self.status_badge)

    def _toggle_stream(self) -> None:
        if self.engine.running:
            self.engine.stop()
            self.toggle_btn.setText("▶  실시간 음성 변환 시작")
            self.toggle_btn.setObjectName("startBtn")
            self.toggle_btn.style().unpolish(self.toggle_btn)
            self.toggle_btn.style().polish(self.toggle_btn)
            self._set_badge(False, "● 대기 중")
            return

        if not self.model_combo.currentData():
            QMessageBox.warning(
                self,
                "음성 모델 없음",
                f"먼저 '모델 폴더'({USER_MODELS_DIR})에 Beatrice v2 모델(.toml)을 넣고 '새로고침'을 눌러 주세요.",
            )
            return

        in_dev = self.in_combo.currentData()
        main_out = self.main_out_combo.currentData()
        mon_out = self.mon_out_combo.currentData() if self.monitor_cb.isChecked() else None
        if main_out is None and mon_out is None:
            QMessageBox.warning(self, "출력 장치 없음", "가상 마이크 출력 또는 모니터링 체크박스 중 하나 이상을 선택해 주세요.")
            return

        self._save_settings()
        try:
            self.engine.start(in_dev, main_out, mon_out, int(self.buf_combo.currentData()))
        except Exception as e:
            QMessageBox.critical(self, "오디오 시작 오류", str(e))
            return

        self.toggle_btn.setText("⏹  변환 중지")
        self.toggle_btn.setObjectName("stopBtn")
        self.toggle_btn.style().unpolish(self.toggle_btn)
        self.toggle_btn.style().polish(self.toggle_btn)
        self._set_badge(True, f"● 변환 중 · {self.engine.total_latency_ms:.0f}ms")

    def _update_meters(self) -> None:
        in_pct = int(self.engine.input_level * 100)
        out_pct = int(self.engine.output_level * 100)
        self.in_meter.setValue(in_pct)
        self.out_meter.setValue(out_pct)
        self.in_meter_val.setText(f"{in_pct}%")
        self.out_meter_val.setText(f"{out_pct}%")
        if self.engine.running:
            mode = "원본 바이패스" if self.engine.bypass_enabled else f"변환 중 · {self.engine.total_latency_ms:.0f}ms"
            self._set_badge(True, f"● {mode}")

    def closeEvent(self, event) -> None:
        self._save_settings()
        self.engine.stop()
        super().closeEvent(event)


def main() -> None:
    app = QApplication(sys.argv)
    try:
        app.styleHints().setColorScheme(Qt.ColorScheme.Dark)
    except Exception:
        pass
    app.setStyleSheet(DARK_STYLE)
    win = KoeVCWindow()
    win.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

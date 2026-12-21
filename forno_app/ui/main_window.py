"""Janela principal do controlador de rampa/patamar para forno elétrico."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from PySide6.QtCore import QSettings, Qt, Slot
from PySide6.QtGui import QFont, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QCheckBox,
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMainWindow,
    QMessageBox,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QVBoxLayout,
    QWidget,
)

from ..core.engine import EngineConfig, TelemetrySample
from ..core.pid import PIDGains
from ..core.profile import Profile
from ..core.safety import SafetyConfig
from ..core.state_machine import STATE_LABELS_PT, FurnaceState
from ..io.serial_modbus import SerialModbusBackend
from ..io.simulator import SimulatedBackend, SimulatedFurnace
from ..storage.profile_store import ProfileStore
from ..storage.state_store import StateStore
from .icon import app_icon
from .plot import FurnacePlot, format_clock
from .profile_editor import ProfileEditorWidget
from .worker import EngineWorker

APP_TITLE = "Forno Rampa/Patamar — Controlador PID"

STATE_COLORS = {
    "IDLE": ("#343a40", "#e9ecef"),
    "RAMP": ("#ffffff", "#1971c2"),
    "SOAK": ("#ffffff", "#e8590c"),
    "COOL": ("#ffffff", "#0c8599"),
    "HOLD": ("#212529", "#ffd43b"),
    "DONE": ("#ffffff", "#2f9e44"),
    "FAULT": ("#ffffff", "#c92a2a"),
}
STATE_TEXT_COLORS = {
    "IDLE": "#495057",
    "RAMP": "#1971c2",
    "SOAK": "#e8590c",
    "COOL": "#0c8599",
    "HOLD": "#b08900",
    "DONE": "#2f9e44",
    "FAULT": "#c92a2a",
}


def project_root() -> Path:
    """Raiz do repositório, ou diretório atual quando instalado como pacote."""
    here = Path(__file__).resolve()
    candidate = here.parents[2]
    if (candidate / "profiles").is_dir() or (candidate / "pyproject.toml").is_file():
        return candidate
    return Path.cwd()


def data_dir() -> Path:
    import os

    base = os.environ.get("XDG_DATA_HOME")
    root = Path(base) if base else Path.home() / ".local" / "share"
    path = root / "forno-rampa-patamar"
    path.mkdir(parents=True, exist_ok=True)
    return path


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1280, 820)
        self.setMinimumSize(760, 520)

        self.root = project_root()
        self.profiles_dir = self.root / "profiles"
        self.logs_dir = self.root / "logs"
        self.state_path = data_dir() / "session_state.json"
        self.profile_store = ProfileStore(self.profiles_dir)
        self.state_store = StateStore(self.state_path)
        self._settings = QSettings("forno-rampa-patamar", "forno-app")

        self._connected = False
        self._current_state = FurnaceState.IDLE.value
        self._last_sample: TelemetrySample | None = None
        self._just_loaded = False

        self._build_ui()
        self._build_worker()
        self._connect_signals()
        self._load_profiles()
        self._refresh_controls()
        self._set_state_badge("IDLE")

        self.statusBar().showMessage("Pronto. Conecte o simulador ou o hardware serial para começar.", 8000)

    # ---- construção da UI ---------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(8, 8, 8, 8)
        root_layout.setSpacing(8)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        root_layout.addWidget(self.splitter)

        # ----- painel esquerdo (rolável) -------------------------------------
        left_scroll = QScrollArea(self)
        left_scroll.setWidgetResizable(True)
        left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        left_scroll.setMinimumWidth(330)
        left_scroll.setMaximumWidth(480)
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(6)
        left_scroll.setWidget(left_panel)

        # ---- Grupo: conexão ---------------------------------------------------
        conn_box = QGroupBox("Conexão / hardware")
        conn_layout = QGridLayout(conn_box)
        self.backend_combo = QComboBox()
        self._configure_compact_combo(self.backend_combo)
        self.backend_combo.addItem("Simulador (forno virtual)", "sim")
        self.backend_combo.addItem("Serial Modbus RTU (MCU/ESP32)", "serial")
        self.backend_combo.currentIndexChanged.connect(self._on_backend_kind_changed)

        self.port_edit = QLineEdit("/dev/ttyUSB0")
        self.port_edit.setMinimumWidth(80)
        self.baud_combo = QComboBox()
        self._configure_compact_combo(self.baud_combo, 6)
        for baud in (9600, 19200, 38400, 57600, 115200):
            self.baud_combo.addItem(str(baud), baud)
        self.slave_spin = QSpinBox()
        self.slave_spin.setRange(1, 247)
        self.slave_spin.setValue(1)
        self.slave_spin.setMinimumWidth(56)

        self.time_scale_combo = QComboBox()
        self._configure_compact_combo(self.time_scale_combo)
        for label, scale in (("1× (tempo real)", 1.0), ("10×", 10.0), ("30×", 30.0), ("60× (acelerado)", 60.0)):
            self.time_scale_combo.addItem(label, scale)
        self.time_scale_combo.currentIndexChanged.connect(self._on_time_scale_changed)

        conn_layout.addWidget(QLabel("Backend:"), 0, 0)
        conn_layout.addWidget(self.backend_combo, 0, 1, 1, 3)
        conn_layout.addWidget(QLabel("Porta:"), 1, 0)
        conn_layout.addWidget(self.port_edit, 1, 1, 1, 3)
        conn_layout.addWidget(QLabel("Baud:"), 2, 0)
        conn_layout.addWidget(self.baud_combo, 2, 1)
        conn_layout.addWidget(QLabel("Slave:"), 2, 2)
        conn_layout.addWidget(self.slave_spin, 2, 3)
        conn_layout.addWidget(QLabel("Tempo simulado:"), 3, 0, 1, 4)
        conn_layout.addWidget(self.time_scale_combo, 4, 0, 1, 4)

        self.connect_btn = QPushButton("Conectar")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        conn_layout.addWidget(self.connect_btn, 5, 0, 1, 4)
        self.conn_status_label = QLabel("Desconectado")
        self.conn_status_label.setWordWrap(True)
        self.conn_status_label.setStyleSheet("color: #868e96;")
        conn_layout.addWidget(self.conn_status_label, 6, 0, 1, 4)
        left_layout.addWidget(conn_box)

        # ---- Grupo: perfil ----------------------------------------------------
        profile_box = QGroupBox("Perfil de tratamento")
        profile_layout = QGridLayout(profile_box)
        self.profile_combo = QComboBox()
        self._configure_compact_combo(self.profile_combo, 10)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        self.profile_reload_btn = QPushButton("Recarregar")
        self.profile_reload_btn.clicked.connect(lambda: self._load_profiles())
        self.profile_edit_btn = QPushButton("Editar no editor")
        self.profile_edit_btn.clicked.connect(self._on_edit_selected_profile)
        self.profile_summary = QLabel("—")
        self.profile_summary.setWordWrap(True)
        self.profile_summary.setStyleSheet("color: #495057; font-size: 11px;")
        profile_layout.addWidget(self.profile_combo, 0, 0, 1, 2)
        profile_layout.addWidget(self.profile_reload_btn, 1, 0)
        profile_layout.addWidget(self.profile_edit_btn, 1, 1)
        profile_layout.addWidget(self.profile_summary, 2, 0, 1, 2)
        left_layout.addWidget(profile_box)

        # ---- Grupo: execução --------------------------------------------------
        run_box = QGroupBox("Execução")
        run_layout = QGridLayout(run_box)
        self.state_label = QLabel("Aguardando")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_label.setMinimumHeight(34)
        font = QFont(self.state_label.font())
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        self.state_label.setFont(font)
        run_layout.addWidget(self.state_label, 0, 0, 1, 2)

        self.start_btn = QPushButton("Iniciar")
        self.start_btn.setStyleSheet("font-weight: bold; padding: 6px;")
        self.start_btn.clicked.connect(self._on_start_clicked)
        self.pause_btn = QPushButton("Pausar")
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        self.next_btn = QPushButton("Avançar segmento")
        self.next_btn.clicked.connect(self._on_next_clicked)
        self.abort_btn = QPushButton("Abortar")
        self.abort_btn.clicked.connect(self._on_abort_clicked)
        self.reset_btn = QPushButton("Resetar falha (confirmação manual)")
        self.reset_btn.setStyleSheet("color: #c92a2a; font-weight: bold;")
        self.reset_btn.clicked.connect(self._on_reset_fault_clicked)
        run_layout.addWidget(self.start_btn, 1, 0)
        run_layout.addWidget(self.pause_btn, 1, 1)
        run_layout.addWidget(self.next_btn, 2, 0)
        run_layout.addWidget(self.abort_btn, 2, 1)
        run_layout.addWidget(self.reset_btn, 3, 0, 1, 2)
        left_layout.addWidget(run_box)

        # ---- Grupo: PID / SSR -------------------------------------------------
        pid_box = QGroupBox("PID e janela SSR")
        pid_layout = QGridLayout(pid_box)
        self.kp_spin = self._make_gain_spin(0.0, 100.0, 0.05, 3, PIDGains().kp)
        self.ki_spin = self._make_gain_spin(0.0, 5.0, 0.001, 4, PIDGains().ki)
        self.kd_spin = self._make_gain_spin(0.0, 3000.0, 5.0, 2, PIDGains().kd)
        self.ssr_spin = QDoubleSpinBox()
        self.ssr_spin.setRange(1.0, 5.0)
        self.ssr_spin.setSingleStep(0.5)
        self.ssr_spin.setDecimals(1)
        self.ssr_spin.setSuffix(" s")
        self.ssr_spin.setValue(EngineConfig().ssr_window_s)
        self.apply_pid_btn = QPushButton("Aplicar ganhos e janela")
        self.apply_pid_btn.clicked.connect(self._on_apply_pid_clicked)
        pid_layout.addWidget(QLabel("Kp (duty/°C):"), 0, 0)
        pid_layout.addWidget(self.kp_spin, 0, 1)
        pid_layout.addWidget(QLabel("Ki (duty/(°C·s)):"), 1, 0)
        pid_layout.addWidget(self.ki_spin, 1, 1)
        pid_layout.addWidget(QLabel("Kd (-duty/(°C/s)):"), 2, 0)
        pid_layout.addWidget(self.kd_spin, 2, 1)
        pid_layout.addWidget(QLabel("Janela SSR (1–5 s):"), 3, 0)
        pid_layout.addWidget(self.ssr_spin, 3, 1)
        pid_layout.addWidget(self.apply_pid_btn, 4, 0, 1, 2)
        hint = QLabel("Ganhos padrão sintonizados no simulador. Ajuste em bancada antes de operar o forno real.")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: #868e96; font-size: 11px;")
        pid_layout.addWidget(hint, 5, 0, 1, 2)
        left_layout.addWidget(pid_box)

        # ---- Grupo: override manual ------------------------------------------
        manual_box = QGroupBox("Override manual de duty (somente IDLE)")
        manual_layout = QGridLayout(manual_box)
        self.manual_check = QCheckBox("Habilitar override manual")
        self.manual_check.toggled.connect(self._on_manual_toggled)
        self.manual_slider = QSlider(Qt.Orientation.Horizontal)
        self.manual_slider.setRange(0, 100)
        self.manual_slider.setValue(0)
        self.manual_slider.valueChanged.connect(self._on_manual_changed)
        self.manual_spin = QDoubleSpinBox()
        self.manual_spin.setRange(0.0, 100.0)
        self.manual_spin.setDecimals(1)
        self.manual_spin.setSingleStep(1.0)
        self.manual_spin.setSuffix(" %")
        self.manual_spin.valueChanged.connect(self._on_manual_spin_changed)
        manual_layout.addWidget(self.manual_check, 0, 0, 1, 3)
        manual_layout.addWidget(self.manual_slider, 1, 0, 1, 2)
        manual_layout.addWidget(self.manual_spin, 1, 2)
        warn = QLabel("O override só funciona no estado Aguardando (IDLE) e é desligado ao iniciar um perfil.")
        warn.setWordWrap(True)
        warn.setStyleSheet("color: #868e96; font-size: 11px;")
        manual_layout.addWidget(warn, 2, 0, 1, 3)
        left_layout.addWidget(manual_box)

        # ---- Grupo: log -------------------------------------------------------
        log_box = QGroupBox("Log CSV e recuperação")
        log_layout = QGridLayout(log_box)
        self.log_dir_edit = QLineEdit(str(self.logs_dir))
        self.log_dir_edit.setMinimumWidth(80)
        self.log_dir_edit.editingFinished.connect(self._on_log_dir_edited)
        self.log_browse_btn = QPushButton("Alterar...")
        self.log_browse_btn.clicked.connect(self._on_browse_log_dir)
        self.log_path_label = QLabel("—")
        self.log_path_label.setWordWrap(True)
        self.log_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.log_path_label.setStyleSheet("color: #495057; font-size: 11px;")
        log_layout.addWidget(QLabel("Diretório:"), 0, 0)
        log_layout.addWidget(self.log_dir_edit, 0, 1)
        log_layout.addWidget(self.log_browse_btn, 0, 2)
        log_layout.addWidget(QLabel("Arquivo ativo:"), 1, 0)
        log_layout.addWidget(self.log_path_label, 1, 1, 1, 2)
        left_layout.addWidget(log_box)

        left_layout.addStretch(1)
        self.splitter.addWidget(left_scroll)

        # ----- painel direito --------------------------------------------------
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        self.splitter.addWidget(right)

        # Banner de falha (oculto quando não há falha)
        self.fault_banner = QLabel("")
        self.fault_banner.setWordWrap(True)
        self.fault_banner.setStyleSheet(
            "background-color: #c92a2a; color: white; font-weight: bold; padding: 8px; border-radius: 4px;"
        )
        self.fault_banner.setVisible(False)
        right_layout.addWidget(self.fault_banner)

        # Barra de telemetria
        telem_box = QGroupBox("Telemetria")
        telem_layout = QGridLayout(telem_box)
        telem_layout.setHorizontalSpacing(12)
        telem_layout.setVerticalSpacing(3)
        self.telem_labels: dict[str, QLabel] = {}
        specs = [
            ("pv", "PV (temperatura)"),
            ("sp", "SP (setpoint)"),
            ("err", "Erro (SP − PV)"),
            ("duty", "Duty"),
            ("state", "Estado"),
            ("remaining", "Tempo restante"),
            ("segment", "Segmento"),
            ("fault", "Falha"),
        ]
        self._telem_value_labels: dict[str, QLabel] = {}
        # Duas fileiras de 4 colunas: cabe em janelas estreitas (tiling) sem
        # forçar largura mínima grande na janela.
        columns = 4
        for i, (key, title) in enumerate(specs):
            row = (i // columns) * 2
            col = i % columns
            cap = QLabel(title)
            cap.setStyleSheet("color: #868e96; font-size: 11px;")
            val = QLabel("—")
            vfont = QFont(val.font())
            vfont.setBold(True)
            vfont.setPointSize(vfont.pointSize() + 1)
            val.setFont(vfont)
            val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            val.setMinimumWidth(40)
            telem_layout.addWidget(cap, row, col)
            telem_layout.addWidget(val, row + 1, col)
            self._telem_value_labels[key] = val
            telem_layout.setColumnStretch(col, 1)
        right_layout.addWidget(telem_box)

        # Abas: tempo real / perfis
        self.tabs = QTabWidget()
        live_tab = QWidget()
        live_layout = QVBoxLayout(live_tab)
        live_layout.setContentsMargins(4, 4, 4, 4)
        self.plot = FurnacePlot()
        live_layout.addWidget(self.plot, 1)
        legend = QLabel(
            "Gráfico: PV (laranja) • SP (azul tracejado) • Duty (verde, eixo direito). "
            "Roda do mouse: zoom • Arraste: deslocar • Duplo clique: acompanhar ao vivo."
        )
        legend.setWordWrap(True)
        legend.setStyleSheet("color: #868e96; font-size: 11px;")
        live_layout.addWidget(legend)
        self.tabs.addTab(live_tab, "Tempo real")

        self.editor = ProfileEditorWidget(self.profile_store)
        editor_scroll = QScrollArea()
        editor_scroll.setWidgetResizable(True)
        editor_scroll.setWidget(self.editor)
        self.tabs.addTab(editor_scroll, "Editor de perfis")
        right_layout.addWidget(self.tabs, 1)

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([375, 885])
        saved_splitter = self._settings.value("layout/splitter")
        if saved_splitter is not None:
            try:
                self.splitter.restoreState(saved_splitter)
            except (TypeError, ValueError):
                pass

        self.setStatusBar(QStatusBar(self))
        self._quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        self._quit_shortcut.activated.connect(self.close)

    @staticmethod
    def _configure_compact_combo(combo: QComboBox, min_chars: int = 8) -> None:
        """Evita que itens longos (ex.: nome do perfil) forcem largura mínima."""
        combo.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        combo.setMinimumContentsLength(min_chars)
        combo.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
        combo.setMinimumWidth(80)

    def _make_gain_spin(self, low: float, high: float, step: float, decimals: int, value: float) -> QDoubleSpinBox:
        spin = QDoubleSpinBox()
        spin.setRange(low, high)
        spin.setSingleStep(step)
        spin.setDecimals(decimals)
        spin.setValue(value)
        return spin

    # ---- worker e sinais ------------------------------------------------------
    def _build_worker(self) -> None:
        cfg = EngineConfig(
            pid_gains=PIDGains(self.kp_spin.value(), self.ki_spin.value(), self.kd_spin.value()),
            ssr_window_s=float(self.ssr_spin.value()),
            safety=SafetyConfig(),
        )
        self.worker = EngineWorker(cfg, self.logs_dir, self.state_path, parent=self)
        self.worker.start()

    def _connect_signals(self) -> None:
        self.worker.sampleReady.connect(self._on_sample)
        self.worker.stateChanged.connect(self._on_state_changed)
        self.worker.faultRaised.connect(self._on_fault_raised)
        self.worker.backendStatus.connect(self._on_backend_status)
        self.worker.logPathChanged.connect(self._on_log_path_changed)
        self.worker.errorOccurred.connect(self._on_error)
        self.worker.profileCompleted.connect(self._on_profile_completed)
        self.editor.profileSaved.connect(self._on_profile_saved)

    # ---- manipulação de perfis -------------------------------------------------
    def _load_profiles(self, select_name: str | None = None) -> None:
        if not isinstance(select_name, str):
            select_name = None
        if select_name is None:
            current = self.profile_combo.currentData()
            if isinstance(current, Path):
                select_name = current.name
            elif isinstance(current, Profile):
                select_name = current.name
        self._just_loaded = True
        try:
            self.profile_combo.clear()
            files = self.profile_store.list_files()
            for path in files:
                try:
                    profile = self.profile_store.load(path)
                except ValueError:
                    continue
                self.profile_combo.addItem(f"{profile.name}  ({path.name})", path)
            # Reinsere perfil restaurado, se houver e não estiver no diretório
            restored = getattr(self, "_restored_profile", None)
            if restored is not None:
                names = [self.profile_store.load(p).name for p in files if p.exists()]
                if restored.name not in names:
                    self.profile_combo.addItem(f"{restored.name}  (restaurado)", restored)
            index = self.profile_combo.findText(select_name or "")
            if index < 0 and select_name:
                for i in range(self.profile_combo.count()):
                    if (self.profile_combo.itemText(i)).startswith(select_name):
                        index = i
                        break
            if index >= 0:
                self.profile_combo.setCurrentIndex(index)
        finally:
            self._just_loaded = False
        self._on_profile_selected(self.profile_combo.currentIndex())

    def current_profile(self) -> Profile | None:
        data = self.profile_combo.currentData()
        if isinstance(data, Profile):
            return data
        if isinstance(data, Path):
            try:
                return self.profile_store.load(data)
            except ValueError as exc:
                self.statusBar().showMessage(f"Erro ao carregar perfil: {exc}", 6000)
                return None
        return None

    @Slot(int)
    def _on_profile_selected(self, _index: int) -> None:
        profile = self.current_profile()
        if profile is None:
            self.profile_summary.setText("Nenhum perfil selecionado.")
            return
        parts = [f"<b>{profile.name}</b>"]
        seg_bits = []
        for i, seg in enumerate(profile.segments):
            bit = f"{seg.target_c:g} °C @ {seg.ramp_rate_c_h:g} °C/h"
            if seg.soak_min > 0:
                bit += f" ({seg.soak_min:g} min)"
            if seg.controlled_cooling and i == len(profile.segments) - 1:
                bit += f" + resfr. {seg.cooling_rate_c_h:g} °C/h até {seg.cooling_end_c:g} °C"
            seg_bits.append(bit)
        parts.append(" → ".join(seg_bits))
        parts.append(f"T<sub>máx</sub> do perfil: {profile.max_temp_c:g} °C")
        self.profile_summary.setText("<br>".join(parts))

    @Slot()
    def _on_edit_selected_profile(self) -> None:
        profile = self.current_profile()
        if profile is None:
            return
        self.editor.load_profile(profile)
        self.tabs.setCurrentIndex(1)

    @Slot(object)
    def _on_profile_saved(self, profile: Profile) -> None:
        self._load_profiles(select_name=profile.name)
        self.statusBar().showMessage(f"Perfil salvo: {profile.name}", 5000)

    # ---- conexão ---------------------------------------------------------------
    def _on_backend_kind_changed(self, _index: int) -> None:
        is_sim = self.backend_combo.currentData() == "sim"
        self.port_edit.setEnabled(not is_sim)
        self.baud_combo.setEnabled(not is_sim)
        self.slave_spin.setEnabled(not is_sim)
        self.time_scale_combo.setEnabled(is_sim)

    @Slot()
    def _on_connect_clicked(self) -> None:
        if self._connected:
            self.worker.disconnect_backend()
            return
        kind = self.backend_combo.currentData()
        if kind == "sim":
            backend = SimulatedBackend(SimulatedFurnace())
        else:
            port = self.port_edit.text().strip()
            if not port:
                QMessageBox.warning(self, "Conexão", "Informe a porta serial (ex.: /dev/ttyUSB0).")
                return
            try:
                backend = SerialModbusBackend(
                    port=port,
                    baudrate=int(self.baud_combo.currentData()),
                    slave_id=int(self.slave_spin.value()),
                    timeout_s=0.2,
                    retries=1,
                )
            except ValueError as exc:
                QMessageBox.warning(self, "Conexão", str(exc))
                return
        self.connect_btn.setEnabled(False)
        self.conn_status_label.setStyleSheet("color: #868e96;")
        self.conn_status_label.setText("Conectando...")
        self.worker.connect_backend(backend)

    @Slot(bool, str)
    def _on_backend_status(self, connected: bool, message: str) -> None:
        self._connected = connected
        self.connect_btn.setEnabled(True)
        self.connect_btn.setText("Desconectar" if connected else "Conectar")
        if connected:
            self.conn_status_label.setStyleSheet("color: #2b8a3e; font-weight: bold;")
        else:
            self.conn_status_label.setStyleSheet("color: #c92a2a;" if "Falha" in message or "perdida" in message else "color: #868e96;")
        self.conn_status_label.setText(message)
        for w in (self.backend_combo, self.port_edit, self.baud_combo, self.slave_spin):
            w.setEnabled(not connected)
        if connected:
            self.port_edit.setEnabled(False)
            self.baud_combo.setEnabled(False)
            self.slave_spin.setEnabled(False)
            is_sim = self.backend_combo.currentData() == "sim"
            self.time_scale_combo.setEnabled(is_sim)
        else:
            self._on_backend_kind_changed(self.backend_combo.currentIndex())
        self._refresh_controls()

    @Slot()
    def _on_time_scale_changed(self, _index: int) -> None:
        scale = float(self.time_scale_combo.currentData() or 1.0)
        self.worker.set_time_scale(scale)

    # ---- execução ----------------------------------------------------------------
    def _confirm(self, title: str, text: str) -> bool:
        ans = QMessageBox.question(
            self,
            title,
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        return ans == QMessageBox.StandardButton.Yes

    @Slot()
    def _on_start_clicked(self) -> None:
        profile = self.current_profile()
        if profile is None:
            QMessageBox.warning(self, "Iniciar", "Selecione um perfil válido.")
            return
        try:
            profile.validated()
        except ValueError as exc:
            QMessageBox.warning(self, "Iniciar", f"Perfil inválido:\n{exc}")
            return
        if not self._connected:
            QMessageBox.warning(self, "Iniciar", "Conecte o backend (simulador ou serial) antes de iniciar.")
            return
        if self._current_state == FurnaceState.FAULT.value:
            QMessageBox.warning(self, "Iniciar", "Falha ativa: verifique o forno e use 'Resetar falha' antes de iniciar.")
            return
        if self.manual_check.isChecked():
            self.manual_check.setChecked(False)
        extra = ""
        if self.backend_combo.currentData() == "sim":
            extra = f"\nAceleração da simulação: {self.time_scale_combo.currentText()}."
        if not self._confirm(
            "Iniciar perfil",
            f"Iniciar '{profile.name}'?\n\nO forno passará a aquecer conforme o perfil.{extra}\n"
            "Confirme que o corte físico independente (contator/termostato limite) está operante.",
        ):
            return
        self.fault_banner.setVisible(False)
        self.plot.clear(profile.name, profile.max_temp_c)
        self.worker.set_gains(self._gains_from_widgets())
        self.worker.set_ssr_window(float(self.ssr_spin.value()))
        self.worker.start_profile(profile)
        self.statusBar().showMessage(f"Perfil iniciado: {profile.name}", 5000)
        self._refresh_controls()

    def _gains_from_widgets(self) -> PIDGains:
        return PIDGains(kp=float(self.kp_spin.value()), ki=float(self.ki_spin.value()), kd=float(self.kd_spin.value()))

    @Slot()
    def _on_pause_clicked(self) -> None:
        self.worker.toggle_pause()

    @Slot()
    def _on_next_clicked(self) -> None:
        if self._confirm("Avançar segmento", "Avançar manualmente para o próximo segmento do perfil?"):
            self.worker.next_segment()

    @Slot()
    def _on_abort_clicked(self) -> None:
        if self._confirm("Abortar", "Abortar o perfil em execução? O setpoint será removido e o aquecedor será desligado."):
            self.worker.abort()

    @Slot()
    def _on_reset_fault_clicked(self) -> None:
        if self._current_state != FurnaceState.FAULT.value:
            return
        if not self._confirm(
            "Resetar falha",
            "Confirmação manual de falha.\n\n"
            "Antes de resetar: elimine a causa, verifique o termopar/rede e confirme que o forno está em temperatura segura.\n"
            "O perfil NÃO será retomado automaticamente. Deseja resetar para o estado Aguardando?",
        ):
            return
        self.worker.reset_fault()

    @Slot()
    def _on_apply_pid_clicked(self) -> None:
        self.worker.set_gains(self._gains_from_widgets())
        self.worker.set_ssr_window(float(self.ssr_spin.value()))
        self.statusBar().showMessage("Ganhos PID e janela SSR aplicados.", 4000)

    # ---- override manual -----------------------------------------------------------
    @Slot(bool)
    def _on_manual_toggled(self, checked: bool) -> None:
        duty = float(self.manual_spin.value())
        if checked:
            if self._current_state != FurnaceState.IDLE.value:
                self.manual_check.blockSignals(True)
                self.manual_check.setChecked(False)
                self.manual_check.blockSignals(False)
                QMessageBox.warning(self, "Override manual", "O override manual só é permitido no estado Aguardando (IDLE).")
                return
            if not self._connected:
                self.manual_check.blockSignals(True)
                self.manual_check.setChecked(False)
                self.manual_check.blockSignals(False)
                QMessageBox.warning(self, "Override manual", "Conecte o backend antes de usar o override manual.")
                return
            if not self._confirm(
                "Override manual",
                f"Aplicar duty manual de {duty:.1f} % no aquecedor?\n"
                "Use somente com supervisão e com o corte físico independente operante.",
            ):
                self.manual_check.blockSignals(True)
                self.manual_check.setChecked(False)
                self.manual_check.blockSignals(False)
                return
            self.worker.set_manual_override(True, duty)
        else:
            self.worker.set_manual_override(False, 0.0)
        self._refresh_controls()

    @Slot(int)
    def _on_manual_changed(self, value: int) -> None:
        if abs(self.manual_spin.value() - value) > 1e-6:
            self.manual_spin.blockSignals(True)
            self.manual_spin.setValue(float(value))
            self.manual_spin.blockSignals(False)
        if self.manual_check.isChecked():
            self.worker.set_manual_override(True, float(value))

    @Slot(float)
    def _on_manual_spin_changed(self, value: float) -> None:
        ivalue = int(round(value))
        if self.manual_slider.value() != ivalue:
            self.manual_slider.blockSignals(True)
            self.manual_slider.setValue(ivalue)
            self.manual_slider.blockSignals(False)
        if self.manual_check.isChecked():
            self.worker.set_manual_override(True, float(value))

    # ---- log ------------------------------------------------------------------------
    @Slot()
    def _on_browse_log_dir(self) -> None:
        start = self.log_dir_edit.text().strip() or str(self.logs_dir)
        directory = QFileDialog.getExistingDirectory(self, "Diretório de logs CSV", start)
        if not directory:
            return
        self.log_dir_edit.setText(directory)
        self._apply_log_dir(directory)

    @Slot()
    def _on_log_dir_edited(self) -> None:
        directory = self.log_dir_edit.text().strip()
        if not directory:
            self.log_dir_edit.setText(str(self.logs_dir))
            return
        self._apply_log_dir(directory)

    def _apply_log_dir(self, directory: str) -> None:
        try:
            Path(directory).mkdir(parents=True, exist_ok=True)
        except OSError as exc:
            QMessageBox.warning(self, "Log CSV", f"Não foi possível usar '{directory}': {exc}")
            self.log_dir_edit.setText(str(self.logs_dir))
            return
        self.logs_dir = Path(directory)
        self.worker.set_log_dir(self.logs_dir)

    @Slot(str)
    def _on_log_path_changed(self, path: str) -> None:
        self.log_path_label.setText(path)

    # ---- sinais do worker -------------------------------------------------------------
    def _set_state_badge(self, state: str) -> None:
        label = STATE_LABELS_PT.get(state, state)
        fg, bg = STATE_COLORS.get(state, ("#212529", "#dee2e6"))
        self.state_label.setText(label)
        self.state_label.setStyleSheet(f"background-color: {bg}; color: {fg}; border-radius: 4px; padding: 2px;")
        self._telem_value_labels["state"].setText(label)
        self._telem_value_labels["state"].setToolTip(f"{label} ({state})")
        self._telem_value_labels["state"].setStyleSheet(
            f"color: {STATE_TEXT_COLORS.get(state, '#212529')};"
        )

    @Slot(str)
    def _on_state_changed(self, state: str) -> None:
        self._current_state = state
        self._set_state_badge(state)
        if state == FurnaceState.FAULT.value:
            self.fault_banner.setVisible(True)
            self.fault_banner.setText(
                "FALHA ATIVA — saída forçada em 0%. Verifique o forno, elimine a causa e use 'Resetar falha' "
                "(confirmação manual) para voltar a Aguardando. O perfil não é retomado automaticamente."
            )
        elif state == FurnaceState.IDLE.value:
            self._telem_value_labels["pv"].setText("—")
            self._telem_value_labels["sp"].setText("—")
            self._telem_value_labels["err"].setText("—")
            self._telem_value_labels["duty"].setText("—")
            self._telem_value_labels["remaining"].setText("—")
            self._telem_value_labels["segment"].setText("—")
            self.fault_banner.setVisible(False)
        self._refresh_controls()

    @Slot(object)
    def _on_sample(self, sample: TelemetrySample) -> None:
        self._last_sample = sample
        pv = sample.pv_c
        sp = sample.sp_c
        err = sp - pv if (math.isfinite(sp) and math.isfinite(pv)) else math.nan
        vals = self._telem_value_labels
        vals["pv"].setText(f"{pv:.1f} °C" if math.isfinite(pv) else "inválido")
        vals["sp"].setText(f"{sp:.1f} °C" if math.isfinite(sp) else "—")
        vals["err"].setText(f"{err:+.1f} °C" if math.isfinite(err) else "—")
        vals["duty"].setText(f"{sample.duty_pct:.1f} %")
        vals["state"].setText(f"{STATE_LABELS_PT.get(sample.state, sample.state)} ({sample.state})")
        vals["remaining"].setText(format_clock(sample.remaining_s))
        vals["segment"].setText(f"{sample.seg_idx + 1}" if sample.state in ("RAMP", "SOAK", "COOL", "HOLD") else "—")
        if sample.fault_code:
            vals["fault"].setText(sample.fault_code)
            vals["fault"].setStyleSheet("color: #c92a2a;")
        else:
            vals["fault"].setText("—")
            vals["fault"].setStyleSheet("")
        self.plot.add_sample(sample)
        if self._current_state != sample.state:
            self._current_state = sample.state
            self._set_state_badge(sample.state)
            self._refresh_controls()
        # Habilita/desabilita override conforme o estado (sem laço de sinais)
        manual_allowed = (sample.state == FurnaceState.IDLE.value) and self._connected
        if not manual_allowed and self.manual_check.isEnabled():
            self._refresh_controls()

    @Slot(str, str)
    def _on_fault_raised(self, code: str, description: str) -> None:
        self.fault_banner.setText(
            f"FALHA: {code} — {description}. Saída forçada em 0%. Verifique o forno, elimine a causa e use "
            "'Resetar falha' (confirmação manual) para voltar a Aguardando."
        )
        self.fault_banner.setVisible(True)
        QApplication.beep()
        self.statusBar().showMessage(f"FALHA {code}: {description}", 15000)
        self._refresh_controls()

    @Slot(str)
    def _on_profile_completed(self, profile_name: str) -> None:
        self.statusBar().showMessage(f"Perfil concluído: {profile_name}", 15000)
        QApplication.beep()

    @Slot(str)
    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 10000)
        self._refresh_controls()

    # ---- estado dos controles ---------------------------------------------------------
    def _refresh_controls(self) -> None:
        state = self._current_state
        active = state in (FurnaceState.RAMP.value, FurnaceState.SOAK.value, FurnaceState.COOL.value, FurnaceState.HOLD.value)
        idle_like = state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
        connected = self._connected

        self.start_btn.setEnabled(connected and idle_like and not active)
        self.pause_btn.setEnabled(active)
        self.pause_btn.setText("Retomar" if state == FurnaceState.HOLD.value else "Pausar")
        self.next_btn.setEnabled(active)
        self.abort_btn.setEnabled(active)
        self.reset_btn.setEnabled(state == FurnaceState.FAULT.value)

        self.profile_combo.setEnabled(idle_like)
        self.profile_reload_btn.setEnabled(idle_like)
        self.profile_edit_btn.setEnabled(idle_like)

        manual_ok = connected and state == FurnaceState.IDLE.value
        self.manual_check.setEnabled(manual_ok)
        self.manual_slider.setEnabled(manual_ok and self.manual_check.isChecked())
        self.manual_spin.setEnabled(manual_ok and self.manual_check.isChecked())
        if not manual_ok and self.manual_check.isChecked():
            self.manual_check.blockSignals(True)
            self.manual_check.setChecked(False)
            self.manual_check.blockSignals(False)
            self.manual_slider.setEnabled(False)
            self.manual_spin.setEnabled(False)

    # ---- recuperação de sessão interrompida -------------------------------------------
    def check_interrupted_session(self) -> None:
        """Oferece restaurar perfil/ganhos de uma sessão interrompida. Nunca religa o forno."""
        snap: dict[str, Any] | None = None
        try:
            snap = self.state_store.load_interrupted()
        except Exception:
            snap = None
        if not snap:
            return
        profile_data = snap.get("profile")
        try:
            profile = Profile.from_dict(profile_data) if isinstance(profile_data, dict) else None
        except (ValueError, TypeError):
            profile = None
        state_txt = STATE_LABELS_PT.get(str(snap.get("state", "")), str(snap.get("state", "?")))
        name = profile.name if profile is not None else "?"
        elapsed_h = float(snap.get("elapsed_s") or 0.0) / 3600.0
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Sessão interrompida detectada")
        box.setText(
            "O controlador foi encerrado ou perdeu energia enquanto um perfil estava ativo.\n\n"
            f"Perfil: {name}\nEstado no último snapshot: {state_txt}\nTempo decorrido: {elapsed_h:.2f} h\n\n"
            "Por segurança o forno NÃO será religado automaticamente. Confirme fisicamente que o forno está "
            "desligado e em temperatura segura antes de continuar."
        )
        restore_btn = box.addButton("Restaurar perfil e ganhos", QMessageBox.ButtonRole.AcceptRole)
        discard_btn = box.addButton("Descartar", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(discard_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is restore_btn and profile is not None:
            self._restored_profile = profile
            self.editor.load_profile(profile)
            try:
                self.worker.restore_config(snap)
            except Exception:
                pass
            pid = snap.get("pid") or {}
            try:
                self.kp_spin.setValue(float(pid.get("kp", self.kp_spin.value())))
                self.ki_spin.setValue(float(pid.get("ki", self.ki_spin.value())))
                self.kd_spin.setValue(float(pid.get("kd", self.kd_spin.value())))
                win = float(snap.get("ssr_window_s", self.ssr_spin.value()))
                if 1.0 <= win <= 5.0:
                    self.ssr_spin.setValue(win)
            except (TypeError, ValueError):
                pass
            self._load_profiles(select_name=profile.name)
            self.tabs.setCurrentIndex(1)
            self.statusBar().showMessage(
                f"Perfil restaurado no editor: {profile.name}. Revise os parâmetros e inicie manualmente.", 12000
            )
        try:
            self.state_store.clear()
        except OSError:
            pass

    # ---- encerramento --------------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
        state = self._current_state
        active = state in (
            FurnaceState.RAMP.value,
            FurnaceState.SOAK.value,
            FurnaceState.COOL.value,
            FurnaceState.HOLD.value,
        )
        if active:
            if not self._confirm(
                "Sair com perfil ativo",
                "Há um perfil em execução. Ao sair o controlador será encerrado e o aquecedor será desligado "
                "(o snapshot será salvo para restauração manual). Deseja realmente sair?",
            ):
                event.ignore()
                return
        if self._connected and not active:
            self.worker.disconnect_backend()
        self.worker.request_stop()
        if not self.worker.wait(4000):
            self.worker.terminate()
            self.worker.wait(1000)
        try:
            self._settings.setValue("layout/splitter", self.splitter.saveState())
            self._settings.sync()
        except Exception:
            pass
        event.accept()

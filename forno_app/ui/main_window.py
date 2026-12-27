"""Janela principal do controlador de rampa/patamar para forno elétrico."""

from __future__ import annotations

import copy
import json
import math
import time
from html import escape as html_escape
from pathlib import Path
from typing import Any

from PySide6.QtCore import QRect, QSettings, Qt, QTimer, Slot
from PySide6.QtGui import QColor, QFont, QKeySequence, QPainter, QPen, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QButtonGroup,
    QCheckBox,
    QComboBox,
    QDialog,
    QDoubleSpinBox,
    QFileDialog,
    QFrame,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QMainWindow,
    QAbstractItemView,
    QHeaderView,
    QMessageBox,
    QProgressBar,
    QPushButton,
    QRadioButton,
    QScrollArea,
    QSizePolicy,
    QSlider,
    QSpinBox,
    QSplitter,
    QStackedWidget,
    QStatusBar,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from ..core.carburizing import (
    CASE_DEPTH_DISCLAIMER_PT,
    DEFAULT_PREFLIGHT_ITEMS,
    estimate_profile_case_depth_mm,
)
from ..core.catalog import (
    MATERIAL_FAMILY_ORDER,
    CatalogError,
    OpenCatalog,
    default_catalog,
)
from ..core.engine import EngineConfig, TelemetrySample
from ..core.geometry import (
    CAD_SOURCE_LABELS_PT,
    CAD_UNITS,
    DEFAULT_SHAPE_FACTOR,
    GEOMETRY_LABELS_PT,
    GEOMETRY_TYPES,
    MATERIAL_APPLICATION_ORDER,
    UNIT_LABELS_PT,
    WorkpieceSpec,
    group_materials_by_application,
    group_materials_by_family_and_application,
    known_material_density_kg_m3,
    material_application_key,
    material_application_label,
    material_family_key,
    material_family_label,
    normalize_material_key,
)
from ..core.load_profiles import resolve_load_tuning
from ..core.pid import PIDGains
from ..core.profile import Profile
from ..core.profile_scaler import (
    SCALING_PRESET_LABELS_PT,
    ScalingPolicy,
    compute_soak_min,
    detect_scaling_preset,
    estimate_profile_duration_s,
    format_duration_pt,
    scale_profile,
    scale_profile_all_segments,
    scaling_preset_policy,
)
from ..core.process_sheet import build_process_sheet
from ..core.safety import SafetyConfig
from ..core.state_machine import STATE_LABELS_PT, FurnaceState
from ..core.task_record import TaskRecord
from ..core.task_template import TaskTemplate, load_task_template, save_task_template
from ..core.taxonomy import PieceState, build_taxonomy_tree
from ..io.cad_loader import (
    CAD_FILE_FILTER,
    CadLoadError,
    CadLoadResult,
    CadPreview,
    CadInspection,
    detect_source_type,
    inspect_cad,
    workpiece_from_inspection,
)
from ..io.drivers import (
    FAMILY_LABELS_PT,
    ROLE_LABELS_PT,
    DriverBackend,
    DriverConfigError,
    DriverProfile,
    DriverRole,
    create_driver,
    load_profiles as load_driver_profiles,
)
from ..storage.csv_logger import CsvLogger
from ..storage.profile_list import (
    ProfileListPreferences,
    material_list_key,
    profile_list_key,
)
from ..storage.profile_store import ProfileStore
from ..storage.report_store import (
    FORMAT_FILE_FILTERS,
    SUPPORTED_FORMATS_PT,
    build_ramp_report_from_csv,
    default_process_sheet_path,
    default_ramp_report_path,
    default_reports_dir,
    normalize_format,
    save_process_sheet,
    save_ramp_report,
)
from ..storage.state_store import StateStore
from .audio_alerts import ALERT_STANDARDS_PT, PATTERNS, AudioAlertPlayer
from .catalog_widgets import CatalogTreeWidget, GuidedProfileSelector
from .signal_leds import SignalLedWidget
from .cad_preview import CadPreviewWidget
from .cad_worker import CadLoadWorker
from .collapsible import CollapsibleSection
from .icon import app_icon
from .plot import FurnacePlot, format_clock
from .profile_editor import PreviewPlot, ProfileEditorWidget
from .workflow_stepper import WORKFLOW_STEPS, WorkflowStepper
from .profile_manager import ProfileManagerDialog, ProfileManagerEntry
from .theme import apply_theme, set_widget_variant
from .worker import EngineWorker

APP_TITLE = "Forno Rampa/Patamar — Controlador PID"

STATE_COLORS = {
    "IDLE": ("#b6c6d8", "#1b2836"),
    "RAMP": ("#ffffff", "#1971c2"),
    "SOAK": ("#ffffff", "#e8590c"),
    "COOL": ("#ffffff", "#0c8599"),
    "HOLD": ("#1a1200", "#ffd43b"),
    "DONE": ("#ffffff", "#2f9e44"),
    "FAULT": ("#ffffff", "#c92a2a"),
}
STATE_TEXT_COLORS = {
    "IDLE": "#9fb3c8",
    "RAMP": "#4da3ff",
    "SOAK": "#ff922b",
    "COOL": "#22d3ee",
    "HOLD": "#ffd43b",
    "DONE": "#51cf66",
    "FAULT": "#ff6b6b",
}
TELEMETRY_VALUE_COLORS = {
    "pv": "#ff922b",
    "sp": "#4da3ff",
    "err": "#ffd43b",
    "duty": "#51cf66",
    "remaining": "#e6f0f8",
    "segment": "#dbe6f0",
    "fault": "#ff8787",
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


class ScalingChartWidget(QWidget):
    """Curva patamar×espessura da política atual, com piso/teto e ponto da peça."""

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._policy = ScalingPolicy()
        self._current_mm = 25.0
        self.setMinimumHeight(110)
        self.setToolTip(
            "Patamar calculado (min) em função da espessura da seção (mm). "
            "O ponto amarelo é a peça atual; linhas tracejadas são piso e teto da política."
        )

    def set_data(self, policy: ScalingPolicy, current_mm: float) -> None:
        self._policy = copy.deepcopy(policy)
        self._current_mm = max(float(current_mm or 0.0), 0.0)
        self.update()

    def _soak_at(self, thickness_mm: float) -> float:
        policy = self._policy
        if policy.soak_min_per_mm > 0.0:
            raw = policy.soak_base_min + policy.soak_min_per_mm * thickness_mm
        else:
            raw = policy.soak_base_min + policy.soak_min_per_in * (thickness_mm / 25.4)
        return max(policy.soak_floor_min, min(policy.soak_ceiling_min, raw))

    def paintEvent(self, event: Any) -> None:  # noqa: N802 - assinatura Qt
        painter = QPainter(self)
        if painter is None:
            return
        try:
            width = max(self.width(), 1)
            height = max(self.height(), 1)
            painter.fillRect(self.rect(), QColor("#141e2a"))
            left, right, top, bottom = 44, width - 10, 10, height - 22
            plot_w = max(right - left, 10)
            plot_h = max(bottom - top, 10)
            xmax = min(max(self._current_mm * 1.5, 100.0), 500.0)
            ymax = max(self._soak_at(xmax), self._policy.soak_ceiling_min if self._policy.soak_ceiling_min > 0 else 0.0, 10.0)

            def px(x_mm: float) -> float:
                return left + plot_w * (float(x_mm) / xmax)

            def py(minutes: float) -> float:
                return bottom - plot_h * (float(minutes) / ymax)

            axis_pen = QPen(QColor("#64748b"))
            painter.setPen(axis_pen)
            painter.setBrush(Qt.BrushStyle.NoBrush)
            painter.drawLine(left, bottom, right, bottom)
            painter.drawLine(left, top, left, bottom)
            text_pen = QPen(QColor("#8ea1b5"))
            painter.setPen(text_pen)
            painter.drawText(left, height - 4, f"espessura (mm) → máx {xmax:g}")
            painter.drawText(2, top + 4, f"{ymax:.0f} min")
            painter.drawText(2, bottom, "0")
            dash = QPen(QColor("#64748b"))
            dash.setStyle(Qt.PenStyle.DashLine)
            painter.setPen(dash)
            for value in (self._policy.soak_floor_min, self._policy.soak_ceiling_min):
                if 0.0 < float(value) <= ymax:
                    painter.drawLine(left, int(py(float(value))), right, int(py(float(value))))
            curve_pen = QPen(QColor("#74c0fc"))
            curve_pen.setWidth(2)
            painter.setPen(curve_pen)
            points = []
            steps = 48
            for i in range(steps + 1):
                x_mm = xmax * i / steps
                points.append((px(x_mm), py(self._soak_at(x_mm))))
            for (x1, y1), (x2, y2) in zip(points, points[1:]):
                painter.drawLine(int(x1), int(y1), int(x2), int(y2))
            if self._current_mm > 0.0:
                cx = px(min(self._current_mm, xmax))
                cy = py(self._soak_at(min(self._current_mm, xmax)))
                painter.setPen(QPen(QColor("#ffd43b")))
                painter.setBrush(QColor("#ffd43b"))
                painter.drawEllipse(int(cx) - 4, int(cy) - 4, 8, 8)
                painter.setBrush(Qt.BrushStyle.NoBrush)
                label = f"peça: {self._current_mm:.1f} mm → {self._soak_at(self._current_mm):.0f} min"
                painter.drawText(int(min(cx + 6, max(left, right - 170))), int(max(cy - 8, top + 8)), label)
        finally:
            painter.end()


class MainWindow(QMainWindow):
    def __init__(self) -> None:
        super().__init__()
        apply_theme(QApplication.instance())
        self.setWindowTitle(APP_TITLE)
        self.setWindowIcon(app_icon())
        self.resize(1280, 820)
        self.setMinimumSize(760, 520)

        self.root = project_root()
        self.profiles_dir = self.root / "profiles"
        self.logs_dir = self.root / "logs"
        self.last_document_path: Path | None = None
        self.state_path = data_dir() / "session_state.json"
        self.profile_store = ProfileStore(self.profiles_dir)
        self.state_store = StateStore(self.state_path)
        self.profile_list_prefs_path = data_dir() / "profile_list.json"
        self.profile_list_prefs = ProfileListPreferences.load(self.profile_list_prefs_path)
        self._settings = QSettings("forno-rampa-patamar", "forno-app")
        self.audio_alerts = AudioAlertPlayer(self)

        self._connected = False
        self._current_state = FurnaceState.IDLE.value
        self._last_sample: TelemetrySample | None = None
        self._just_loaded = False
        self._loading_geometry = False

        # Estado da importação CAD da peça (template = métricas normalizadas do CAD).
        self._cad_spec_template: WorkpieceSpec | None = None
        self._cad_inspection: CadInspection | None = None
        self._cad_pending_inspection: CadInspection | None = None
        self._cad_notes: list[str] = []
        self._cad_worker: CadLoadWorker | None = None
        self._cad_load_seq = 0
        self._cad_loading = False
        self._cad_new_import = False
        self._cad_stale_workers: list[CadLoadWorker] = []
        # Campos manuais anteriores à importação, restaurados ao remover o CAD.
        self._manual_piece_snapshot: dict[str, Any] | None = None

        # Ligas dos perfis e atalhos dinâmicos do painel de peça.
        self._material_profiles: dict[str, list[str]] = {}
        self._extra_materials: set[str] = set()
        self._material_groups: list[tuple[str, str, list[str]]] = []
        self._material_family_groups: list[
            tuple[str, str, list[tuple[str, str, list[str]]]]
        ] = []
        self._material_buttons: list[QPushButton] = []
        self._material_group_labels: list[QLabel] = []
        self._material_family_labels: list[QLabel] = []
        # Catálogo completo de perfis (para filtrar por material / material+peça).
        self._profile_catalog: list[dict[str, Any]] = []
        self._populating_profiles = False
        # Catálogo aberto/taxonomia (carregado sob demanda do dataset local).
        self._open_catalog_loaded = False
        self._open_catalog_obj: OpenCatalog | None = None
        # Cementação em caixa: pré-voo, retomada pendente e espaço em disco.
        self._preflight_checks: list[QCheckBox] = []
        self._preflight_items_key: tuple[str, ...] | None = None
        self._preflight_profile_name: str | None = None
        self._pending_resume: tuple[dict[str, Any], str] | None = None
        self._last_cycle_duration_s = 0.0
        self._completed_profile_name = ""
        self._workflow_step = 0
        self._last_disk_refresh = 0.0
        self._awaiting_fault_checkpoint = False
        self._signal_hardware_supported = False
        self.signal_bench_dialog = None
        self._last_signal_command = None
        self._last_signal_sent = False
        self._last_signal_detail = ""

        self._build_ui()
        self.audio_alerts.alertStarted.connect(self._on_audio_alert_started)
        self.audio_alerts.alertEnded.connect(self._on_audio_alert_ended)
        self._build_worker()
        self._connect_signals()
        self._load_profiles()
        self._restore_workflow_draft()
        self._refresh_controls()
        self._set_state_badge("IDLE")

        self.statusBar().showMessage("Pronto. Conecte o simulador ou o hardware serial para começar.", 8000)

    def _update_responsive_toolbar(self) -> None:
        """Em janelas estreitas oculta a legenda e empilha os cartões de resumo."""
        if not hasattr(self, "view_caption"):
            return
        self.view_caption.setVisible(self.width() >= 1020)
        if not hasattr(self, "summary_grid"):
            return
        if not hasattr(self, "overview_material_box") or not hasattr(self, "overview_process_box"):
            return
        stacked = self.width() < 900
        if getattr(self, "_summary_stacked", None) == stacked:
            return
        self._summary_stacked = stacked
        grid = self.summary_grid
        grid.removeWidget(self.overview_material_box)
        grid.removeWidget(self.overview_process_box)
        grid.addWidget(self.overview_material_box, 0, 0)
        if stacked:
            grid.addWidget(self.overview_process_box, 1, 0)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 0)
        else:
            grid.addWidget(self.overview_process_box, 0, 1)
            grid.setColumnStretch(0, 1)
            grid.setColumnStretch(1, 1)

    def resizeEvent(self, event: Any) -> None:  # noqa: N802 - API Qt
        super().resizeEvent(event)
        self._update_responsive_toolbar()
        if hasattr(self, "context_label"):
            QTimer.singleShot(0, self._fit_context_label)

    def _fit_context_label(self) -> None:
        """Reserva altura suficiente para o texto quebrado do cartão contextual."""
        if not hasattr(self, "context_label") or not hasattr(self, "context_card"):
            return
        label = self.context_label
        width = label.width()
        if width <= 0:
            width = max(160, self.left_scroll.width() - 32)
        metrics = label.fontMetrics()
        rect = metrics.boundingRect(
            QRect(0, 0, max(120, width), 10000),
            Qt.TextFlag.TextWordWrap,
            label.text() or " ",
        )
        label.setMinimumHeight(rect.height() + 4)
        label.updateGeometry()
        self.context_card.layout().invalidate()
        self.context_card.updateGeometry()
        parent = self.context_card.parentWidget()
        if parent is not None and parent.layout() is not None:
            parent.layout().invalidate()

    # ---- construção da UI ---------------------------------------------------
    def _build_ui(self) -> None:
        central = QWidget(self)
        central.setObjectName("centralRoot")
        self.setCentralWidget(central)
        root_layout = QHBoxLayout(central)
        root_layout.setContentsMargins(10, 10, 10, 10)
        root_layout.setSpacing(10)

        self.splitter = QSplitter(Qt.Orientation.Horizontal, self)
        self.splitter.setChildrenCollapsible(False)
        self.splitter.setHandleWidth(6)
        root_layout.addWidget(self.splitter)

        # ----- painel esquerdo (rolável) -------------------------------------
        self.left_scroll = QScrollArea(self)
        self.left_scroll.setObjectName("leftScroll")
        self.left_scroll.setWidgetResizable(True)
        self.left_scroll.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.left_scroll.setMinimumWidth(300)
        self.left_scroll.setMaximumWidth(380)
        left_panel = QWidget()
        left_layout = QVBoxLayout(left_panel)
        left_layout.setContentsMargins(4, 4, 4, 4)
        left_layout.setSpacing(6)
        self.left_scroll.setWidget(left_panel)

        # ---- Grupo: conexão ---------------------------------------------------
        conn_layout = QGridLayout()
        self.section_connection = CollapsibleSection(
            "Conexão / hardware",
            layout=conn_layout,
            settings=self._settings,
            settings_key="connection",
        )
        conn_box = self.section_connection
        self._driver_profiles: dict[str, DriverProfile] = {}

        # Seletor de hardware em dois níveis: família (MCU / controladora PID /
        # simulação) e modelo ou perfil de registradores declarativo.
        self.hardware_family_combo = QComboBox()
        self._configure_compact_combo(self.hardware_family_combo, 10)
        for family in ("simulation", "mcu", "pid_controller"):
            self.hardware_family_combo.addItem(FAMILY_LABELS_PT.get(family, family), family)
        self.hardware_family_combo.currentIndexChanged.connect(self._on_hardware_family_changed)
        # Compatibilidade com código/testes antigos que consultam backend_combo.
        self.backend_combo = self.hardware_family_combo

        self.hardware_profile_combo = QComboBox()
        self._configure_compact_combo(self.hardware_profile_combo, 10)
        self.hardware_profile_combo.currentIndexChanged.connect(self._on_hardware_profile_changed)

        self.hardware_role_combo = QComboBox()
        self._configure_compact_combo(self.hardware_role_combo, 10)
        self.hardware_role_combo.currentIndexChanged.connect(self._on_hardware_role_changed)

        self.port_edit = QLineEdit("/dev/ttyUSB0")
        self.port_edit.setMinimumWidth(80)
        self.baud_combo = QComboBox()
        self._configure_compact_combo(self.baud_combo, 6)
        for baud in (9600, 19200, 38400, 57600, 115200):
            self.baud_combo.addItem(str(baud), baud)
        self.parity_combo = QComboBox()
        self._configure_compact_combo(self.parity_combo, 4)
        for label, value in (("N (nenhuma)", "N"), ("E (par)", "E"), ("O (ímpar)", "O")):
            self.parity_combo.addItem(label, value)
        self.slave_spin = QSpinBox()
        self.slave_spin.setRange(1, 247)
        self.slave_spin.setValue(1)
        self.slave_spin.setMinimumWidth(56)
        self.host_edit = QLineEdit("127.0.0.1")
        self.host_edit.setMinimumWidth(80)
        self.tcp_port_spin = QSpinBox()
        self.tcp_port_spin.setRange(1, 65535)
        self.tcp_port_spin.setValue(502)
        self.tcp_port_spin.setMinimumWidth(70)

        self.time_scale_combo = QComboBox()
        self._configure_compact_combo(self.time_scale_combo)
        for label, scale in (("1× (tempo real)", 1.0), ("10×", 10.0), ("30×", 30.0), ("60× (acelerado)", 60.0)):
            self.time_scale_combo.addItem(label, scale)
        self.time_scale_combo.currentIndexChanged.connect(self._on_time_scale_changed)

        # Rótulos guardados para ocultar linhas irrelevantes conforme o enlace
        # (simulação não mostra porta/baud/host; Modbus mostra só o que usa).
        self.hw_family_label = QLabel("Família:")
        self.hw_model_label = QLabel("Modelo:")
        self.hw_role_label = QLabel("Papel:")
        self.hw_port_label = QLabel("Porta:")
        self.hw_baud_label = QLabel("Baud:")
        self.hw_parity_label = QLabel("Paridade:")
        self.hw_slave_label = QLabel("Slave/ID:")
        self.hw_host_label = QLabel("Host:")
        self.hw_tcp_port_label = QLabel("Porta TCP:")
        self.hw_time_label = QLabel("Tempo simulado:")
        conn_layout.addWidget(self.hw_family_label, 0, 0)
        conn_layout.addWidget(self.hardware_family_combo, 0, 1, 1, 3)
        conn_layout.addWidget(self.hw_model_label, 1, 0)
        conn_layout.addWidget(self.hardware_profile_combo, 1, 1, 1, 3)
        conn_layout.addWidget(self.hw_role_label, 2, 0)
        conn_layout.addWidget(self.hardware_role_combo, 2, 1, 1, 3)
        conn_layout.addWidget(self.hw_port_label, 3, 0)
        conn_layout.addWidget(self.port_edit, 3, 1, 1, 3)
        conn_layout.addWidget(self.hw_baud_label, 4, 0)
        conn_layout.addWidget(self.baud_combo, 4, 1)
        conn_layout.addWidget(self.hw_parity_label, 4, 2)
        conn_layout.addWidget(self.parity_combo, 4, 3)
        conn_layout.addWidget(self.hw_slave_label, 5, 0)
        conn_layout.addWidget(self.slave_spin, 5, 1)
        conn_layout.addWidget(self.hw_host_label, 6, 0)
        conn_layout.addWidget(self.host_edit, 6, 1)
        conn_layout.addWidget(self.hw_tcp_port_label, 6, 2)
        conn_layout.addWidget(self.tcp_port_spin, 6, 3)
        conn_layout.addWidget(self.hw_time_label, 7, 0, 1, 4)
        conn_layout.addWidget(self.time_scale_combo, 8, 0, 1, 4)

        conn_buttons = QHBoxLayout()
        self.connect_btn = QPushButton("Conectar")
        self.connect_btn.setProperty("variant", "primary")
        self.connect_btn.clicked.connect(self._on_connect_clicked)
        self.test_comm_btn = QPushButton("Testar comunicação")
        self.test_comm_btn.clicked.connect(self._on_test_comm_clicked)
        conn_buttons.addWidget(self.test_comm_btn)
        conn_layout.addLayout(conn_buttons, 9, 0, 1, 4)

        self.signal_bench_btn = QPushButton("Teste de beep e sinalizadores físicos…")
        self.signal_bench_btn.setToolTip(
            "Abre a bancada de teste dos padrões sonoros e das saídas físicas "
            "(LEDs verde/laranja/vermelho, baliza e buzzer). Funciona em simulação e "
            "com o hardware conectado; alarmes reais têm prioridade."
        )
        self.signal_bench_btn.clicked.connect(self._on_signal_bench_clicked)
        conn_layout.addWidget(self.signal_bench_btn, 10, 0, 1, 4)

        self.conn_status_label = QLabel("Desconectado")
        self.conn_status_label.setWordWrap(True)
        self.conn_status_label.setStyleSheet("color: #8ea1b5; font-size: 11px; font-weight: 600;")

        self.hardware_info_label = QLabel("")
        self.hardware_info_label.setWordWrap(True)
        self.hardware_info_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.hardware_info_label.setStyleSheet("color: #7f96ad; font-size: 9pt;")
        conn_layout.addWidget(self.hardware_info_label, 12, 0, 1, 4)

        self._populate_hardware_profiles()

        # Cartão compacto de conexão no painel esquerdo (sempre visível).
        connection_quick = QFrame(self)
        connection_quick.setObjectName("sideCard")
        quick_layout = QVBoxLayout(connection_quick)
        quick_layout.setContentsMargins(10, 8, 10, 8)
        quick_layout.setSpacing(6)
        quick_layout.addWidget(self.conn_status_label)
        quick_layout.addWidget(self.connect_btn)
        left_layout.addWidget(connection_quick)

        # ---- Grupo: perfil ----------------------------------------------------
        profile_layout = QGridLayout()
        self.section_profile = CollapsibleSection(
            "Perfil de tratamento",
            layout=profile_layout,
            settings=self._settings,
            settings_key="profile_sidebar",
        )
        profile_box = self.section_profile
        # Método de seleção do perfil: todos, por material ou por material + tamanho da peça.
        self.profile_method_group = QButtonGroup(self)
        self.profile_method_group.setExclusive(True)
        self.profile_method_all_radio = QRadioButton("Todos")
        self.profile_method_all_radio.setProperty("selection_method", "all")
        self.profile_method_all_radio.setToolTip(
            "Mostra todos os perfis cadastrados, sem filtro."
        )
        self.profile_method_material_radio = QRadioButton("Por material")
        self.profile_method_material_radio.setProperty("selection_method", "material")
        self.profile_method_material_radio.setToolTip(
            "Mostra apenas os perfis compatíveis com a liga escolhida no painel Peça."
        )
        self.profile_method_size_radio = QRadioButton("Material + peça")
        self.profile_method_size_radio.setProperty("selection_method", "material_size")
        self.profile_method_size_radio.setToolTip(
            "Filtra pela liga, prioriza perfis adequados à geometria/tamanho da peça "
            "e ativa o escalonamento por geometria/massa ao carregar o perfil."
        )
        for radio in (
            self.profile_method_all_radio,
            self.profile_method_material_radio,
            self.profile_method_size_radio,
        ):
            radio.setMinimumWidth(0)
            radio.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
            self.profile_method_group.addButton(radio)
            radio.toggled.connect(self._on_profile_method_changed)
        self.profile_method_all_radio.setChecked(True)
        self._profile_method_radios = [
            self.profile_method_all_radio,
            self.profile_method_material_radio,
            self.profile_method_size_radio,
        ]
        method_row = QWidget()
        method_layout = QHBoxLayout(method_row)
        method_layout.setContentsMargins(0, 0, 0, 0)
        method_layout.setSpacing(6)
        for radio in self._profile_method_radios:
            method_layout.addWidget(radio)
        self.profile_method_label = QLabel("Método de seleção:")
        self.profile_method_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        self.profile_method_row = method_row

        self.profile_combo = QComboBox()
        self._configure_compact_combo(self.profile_combo, 10)
        self.profile_combo.currentIndexChanged.connect(self._on_profile_selected)
        self.profile_reload_btn = QPushButton("Recarregar")
        self.profile_reload_btn.clicked.connect(lambda: self._load_profiles())
        self.profile_edit_btn = QPushButton("Editar no editor")
        self.profile_edit_btn.clicked.connect(self._on_edit_selected_profile)
        self.profile_manage_btn = QPushButton("Gerenciar perfis…")
        self.profile_manage_btn.setToolTip(
            "Escolha quais perfis aparecem na lista principal, no seletor guiado e "
            "no catálogo em árvore; marque favoritos. Nenhum arquivo é excluído."
        )
        self.profile_manage_btn.clicked.connect(self._open_profile_manager)
        self.profile_hidden_label = QLabel("")
        self.profile_hidden_label.setWordWrap(True)
        self.profile_hidden_label.setStyleSheet("color: #ffd43b; font-size: 10px;")
        self.profile_hidden_label.setVisible(False)
        profile_layout.addWidget(self.profile_combo, 0, 0, 1, 2)
        profile_layout.addWidget(self.profile_manage_btn, 1, 0, 1, 2)
        profile_layout.addWidget(self.profile_hidden_label, 2, 0, 1, 2)
        left_layout.addWidget(profile_box)

        # ---- Grupo: peça / geometria e massa ----------------------------------
        geom_layout = QGridLayout()
        self.section_workpiece = CollapsibleSection(
            "Peça e escalonamento",
            layout=geom_layout,
            settings=self._settings,
            settings_key="workpiece_overview",
        )
        geom_box = self.section_workpiece
        self.geom_material_combo = QComboBox()
        self.geom_material_combo.setEditable(True)
        self.geom_material_combo.setInsertPolicy(QComboBox.InsertPolicy.NoInsert)
        self.geom_material_combo.addItem("SAE_4140")
        self.geom_material_combo.setToolTip(
            "Liga da peça. As opções são carregadas dos perfis disponíveis; "
            "também é possível digitar uma liga personalizada."
        )
        self._configure_compact_combo(self.geom_material_combo, 10)
        # Alias para compatibilidade com código que consultava o campo de texto.
        self.geom_material_edit = self.geom_material_combo.lineEdit()
        # Atalhos de liga ficam em uma subseção recolhível para manter o painel
        # lateral enxuto; o combo editável acima continua sempre acessível.
        self.geom_material_shortcuts_host = QWidget()
        self.geom_material_shortcuts_layout = QVBoxLayout(self.geom_material_shortcuts_host)
        self.geom_material_shortcuts_layout.setContentsMargins(0, 0, 0, 0)
        self.geom_material_shortcuts_layout.setSpacing(3)
        self.geom_material_shortcuts_caption = QLabel("Ligas dos perfis por aplicação (clique para selecionar):")
        self.geom_material_shortcuts_caption.setStyleSheet("color: #7d90a6; font-size: 10px;")
        self.geom_material_shortcuts_layout.addWidget(self.geom_material_shortcuts_caption)
        self.geom_material_buttons_grid = QGridLayout()
        self.geom_material_buttons_grid.setContentsMargins(0, 0, 0, 0)
        self.geom_material_buttons_grid.setHorizontalSpacing(4)
        self.geom_material_buttons_grid.setVerticalSpacing(3)
        self.geom_material_shortcuts_layout.addLayout(self.geom_material_buttons_grid)
        shortcuts_layout = QVBoxLayout()
        self.section_material_shortcuts = CollapsibleSection(
            "Atalhos de ligas por aplicação",
            layout=shortcuts_layout,
            expanded=False,
            settings=self._settings,
            settings_key="material_shortcuts_overview",
        )
        shortcuts_layout.addWidget(self.geom_material_shortcuts_host)
        self.geom_type_combo = QComboBox()
        self._configure_compact_combo(self.geom_type_combo, 10)
        for key in GEOMETRY_TYPES:
            self.geom_type_combo.addItem(GEOMETRY_LABELS_PT.get(key, key), key)

        def mm_spin(maximum: float = 5000.0, value: float = 0.0) -> QDoubleSpinBox:
            spin = QDoubleSpinBox()
            spin.setRange(0.0, maximum)
            spin.setDecimals(2)
            spin.setSingleStep(1.0)
            spin.setSuffix(" mm")
            spin.setValue(value)
            return spin

        self.geom_diam_spin = mm_spin(5000.0, 25.0)
        self.geom_diam_int_spin = mm_spin(5000.0, 0.0)
        self.geom_len_spin = mm_spin(5000.0, 100.0)
        self.geom_width_spin = mm_spin(5000.0, 0.0)
        self.geom_height_spin = mm_spin(5000.0, 0.0)
        self.geom_thick_spin = mm_spin(5000.0, 0.0)
        self.geom_volume_spin = QDoubleSpinBox()
        self.geom_volume_spin.setRange(0.0, 1.0e9)
        self.geom_volume_spin.setDecimals(1)
        self.geom_volume_spin.setSuffix(" mm³")
        self.geom_volume_spin.setValue(0.0)
        self.geom_density_spin = QDoubleSpinBox()
        self.geom_density_spin.setRange(100.0, 25000.0)
        self.geom_density_spin.setDecimals(0)
        self.geom_density_spin.setSingleStep(50.0)
        self.geom_density_spin.setSuffix(" kg/m³")
        self.geom_density_spin.setValue(7850.0)
        self.geom_mass_spin = QDoubleSpinBox()
        self.geom_mass_spin.setRange(0.0, 100000.0)
        self.geom_mass_spin.setDecimals(3)
        self.geom_mass_spin.setSingleStep(0.1)
        self.geom_mass_spin.setSuffix(" kg")
        self.geom_mass_spin.setValue(0.0)
        self.geom_mass_spin.setToolTip("0 = massa calculada pela geometria/densidade; > 0 = sobrescrita explícita")
        self.geom_soak_base_spin = QDoubleSpinBox()
        self.geom_soak_base_spin.setRange(0.0, 480.0)
        self.geom_soak_base_spin.setDecimals(1)
        self.geom_soak_base_spin.setSuffix(" min")
        self.geom_soak_base_spin.setValue(20.0)
        self.geom_soak_per_in_spin = QDoubleSpinBox()
        self.geom_soak_per_in_spin.setRange(0.0, 240.0)
        self.geom_soak_per_in_spin.setDecimals(1)
        self.geom_soak_per_in_spin.setSuffix(" min/in")
        self.geom_soak_per_in_spin.setValue(15.0)
        self.geom_delay_per_in_spin = QDoubleSpinBox()
        self.geom_delay_per_in_spin.setRange(0.0, 120.0)
        self.geom_delay_per_in_spin.setDecimals(2)
        self.geom_delay_per_in_spin.setSuffix(" min/in")
        self.geom_delay_per_in_spin.setValue(0.0)
        self.geom_soak_per_mm_spin = QDoubleSpinBox()
        self.geom_soak_per_mm_spin.setRange(0.0, 20.0)
        self.geom_soak_per_mm_spin.setDecimals(2)
        self.geom_soak_per_mm_spin.setSingleStep(0.5)
        self.geom_soak_per_mm_spin.setSuffix(" min/mm")
        self.geom_soak_per_mm_spin.setValue(0.0)
        self.geom_soak_per_mm_spin.setToolTip(
            "Regra de patamar por milímetro (> 0 tem prioridade sobre min/pol). "
            "Ex.: 2 min/mm ≈ 51 min/pol."
        )
        self.geom_ramp_cap_spin = QDoubleSpinBox()
        self.geom_ramp_cap_spin.setRange(10.0, 6000.0)
        self.geom_ramp_cap_spin.setDecimals(0)
        self.geom_ramp_cap_spin.setSingleStep(50.0)
        self.geom_ramp_cap_spin.setSuffix(" °C/h")
        self.geom_ramp_cap_spin.setValue(600.0)
        self.geom_ramp_cap_spin.setToolTip(
            "Teto de rampa de referência (a 25 mm / 1 kg); o teto efetivo cai com espessura e massa. "
            "O escalonamento nunca acelera além da taxa do perfil."
        )
        self.geom_cooling_cap_spin = QDoubleSpinBox()
        self.geom_cooling_cap_spin.setRange(10.0, 6000.0)
        self.geom_cooling_cap_spin.setDecimals(0)
        self.geom_cooling_cap_spin.setSingleStep(50.0)
        self.geom_cooling_cap_spin.setSuffix(" °C/h")
        self.geom_cooling_cap_spin.setValue(300.0)
        self.geom_cooling_cap_spin.setToolTip(
            "Teto de resfriamento controlado de referência (a 25 mm / 1 kg); cai com espessura e massa."
        )
        self.geom_scale_check = QCheckBox("Escalonar perfil pela geometria/massa")
        self.geom_scale_check.setToolTip(
            "Ligado: aplica a fórmula aos segmentos na prévia e na execução desta sessão "
            "(sem alterar o JSON). Desligado: valores-base do perfil."
        )
        self.geom_preset_combo = QComboBox()
        self.geom_preset_combo.setToolTip(
            "Preset da fórmula de escalonamento. Editar qualquer parâmetro avançado "
            "volta para 'Personalizado'."
        )
        for _preset_key in ("padrao", "conservador", "rapido", "personalizado"):
            self.geom_preset_combo.addItem(SCALING_PRESET_LABELS_PT.get(_preset_key, _preset_key), _preset_key)
        self.geom_size_slider = QSlider(Qt.Orientation.Horizontal)
        self.geom_size_slider.setRange(10, 5000)
        self.geom_size_slider.setSingleStep(5)
        self.geom_size_slider.setPageStep(50)
        self.geom_size_slider.setValue(250)
        self.geom_size_slider.setToolTip(
            "Arraste para variar a dimensão principal da peça e ver a prévia atualizar na hora. "
            "Vale para cilindro, tubo (Ø externo) e bloco (lado A)."
        )
        self.geom_size_value_label = QLabel("25,0 mm")
        self.geom_mass_auto_label = QLabel("")
        self.geom_mass_auto_label.setWordWrap(True)
        self.geom_thick_auto_label = QLabel("")
        self.geom_thick_auto_label.setWordWrap(True)
        self.geom_diam_label = QLabel("Diâmetro / lado A:")
        self.geom_len_label = QLabel("Comprimento / lado B:")
        self.geom_diam_int_label = QLabel("Diâmetro interno (tubo):")
        self.geom_width_label = QLabel("Largura (bloco, 0=diâm.):")
        self.geom_height_label = QLabel("Altura (bloco, 0=diâm.):")
        self.geom_volume_label = QLabel("Volume (custom):")

        # ---- subgrupo CAD (STL/STEP/DXF/SVG) ----------------------------------
        cad_layout = QGridLayout()
        self.section_cad = CollapsibleSection(
            "CAD da peça (STL/STEP/DXF/SVG)",
            layout=cad_layout,
            settings=self._settings,
            settings_key="cad_overview",
        )
        cad_box = self.section_cad
        self.geom_cad_import_btn = QPushButton("Importar CAD (STEP/STL/DXF/SVG)")
        self.geom_cad_import_btn.setToolTip(
            "Escolha um arquivo .step/.stp, .stl, .dxf ou .svg. O processamento roda em segundo plano."
        )
        self.geom_cad_remove_btn = QPushButton("Remover CAD")
        self.geom_cad_remove_btn.setProperty("variant", "danger-soft")
        self.geom_cad_remove_btn.setToolTip(
            "Remove a peça CAD carregada (ou cancela a importação em andamento) e volta à geometria manual."
        )
        self.geom_cad_remove_btn.setVisible(False)
        self.geom_cad_remove_btn.clicked.connect(self._on_cad_remove_clicked)
        cad_buttons = QHBoxLayout()
        cad_buttons.setContentsMargins(0, 0, 0, 0)
        cad_buttons.setSpacing(4)
        cad_buttons.addWidget(self.geom_cad_import_btn, 1)
        cad_buttons.addWidget(self.geom_cad_remove_btn, 0)
        self.geom_cad_file_label = QLabel("Nenhum arquivo CAD importado")
        self.geom_cad_file_label.setWordWrap(True)
        self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        self.geom_cad_unit_combo = QComboBox()
        self._configure_compact_combo(self.geom_cad_unit_combo, 8)
        for unit_key in CAD_UNITS:
            self.geom_cad_unit_combo.addItem(UNIT_LABELS_PT.get(unit_key, unit_key), unit_key)
        self.geom_cad_unit_combo.setToolTip(
            "Unidade de entrada do arquivo CAD (explícita). Convertida internamente para mm/"
            "cm³; 'px' (96 dpi) só se aplica a SVG."
        )
        self.geom_cad_ext_spin = mm_spin(100000.0, 0.0)
        self.geom_cad_ext_spin.setKeyboardTracking(False)
        self.geom_cad_ext_spin.setToolTip(
            "Profundidade/comprimento de extrusão em mm — obrigatório para DXF/SVG (2D)."
        )
        self.geom_cad_factor_spin = QDoubleSpinBox()
        self.geom_cad_factor_spin.setRange(0.1, 10.0)
        self.geom_cad_factor_spin.setDecimals(2)
        self.geom_cad_factor_spin.setSingleStep(0.1)
        self.geom_cad_factor_spin.setSuffix(" ×V/A")
        self.geom_cad_factor_spin.setValue(DEFAULT_SHAPE_FACTOR)
        self.geom_cad_factor_spin.setKeyboardTracking(False)
        self.geom_cad_factor_spin.setToolTip(
            "Fator de forma da seção crítica estimada: seção ≈ fator × volume / área superficial "
            "(padrão 2,0). Para um cilindro longo, V/A = R/2 e o fator 2 devolve o raio."
        )
        self.geom_cad_body_label = QLabel("Corpo STEP:")
        self.geom_cad_body_combo = QComboBox()
        self._configure_compact_combo(self.geom_cad_body_combo, 10)
        self.geom_cad_body_combo.addItem("Somar todos os corpos", None)
        self.geom_cad_body_combo.setToolTip(
            "Em arquivos STEP com vários sólidos, some todos ou escolha um corpo alvo."
        )
        self.geom_cad_origin_label = QLabel("Origem: entrada manual (geometria informada nos campos)")
        self.geom_cad_origin_label.setWordWrap(True)
        self.geom_cad_origin_label.setStyleSheet("color: #a9bccf; font-size: 11px; font-weight: bold;")
        self.geom_cad_summary_label = QLabel(
            "Importe um arquivo STL/STEP/DXF/SVG para calcular volume, área superficial, "
            "bbox, massa, S/V e seção crítica."
        )
        self.geom_cad_summary_label.setWordWrap(True)
        self.geom_cad_summary_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        self.geom_cad_preview = CadPreviewWidget()

        cad_options_layout = QGridLayout()
        self.section_cad_options = CollapsibleSection(
            "Opções CAD (unidade, extrusão, fator e corpo)",
            layout=cad_options_layout,
            expanded=False,
            settings=self._settings,
            settings_key="cad_options_overview",
        )
        cad_options_layout.addWidget(QLabel("Unidade de entrada:"), 0, 0)
        cad_options_layout.addWidget(self.geom_cad_unit_combo, 0, 1)
        cad_options_layout.addWidget(QLabel("Extrusão (2D, mm):"), 1, 0)
        cad_options_layout.addWidget(self.geom_cad_ext_spin, 1, 1)
        cad_options_layout.addWidget(QLabel("Fator forma seção:"), 2, 0)
        cad_options_layout.addWidget(self.geom_cad_factor_spin, 2, 1)
        cad_options_layout.addWidget(self.geom_cad_body_label, 3, 0)
        cad_options_layout.addWidget(self.geom_cad_body_combo, 3, 1)
        cad_layout.addLayout(cad_buttons, 0, 0, 1, 2)
        cad_layout.addWidget(self.geom_cad_file_label, 1, 0, 1, 2)
        cad_layout.addWidget(self.geom_cad_origin_label, 2, 0, 1, 2)
        cad_layout.addWidget(self.geom_cad_summary_label, 3, 0, 1, 2)
        cad_layout.addWidget(self.section_cad_options, 4, 0, 1, 2)
        cad_layout.addWidget(self.geom_cad_preview, 5, 0, 1, 2)
        self._cad_body_row_visible = False
        self.geom_cad_body_label.setVisible(False)
        self.geom_cad_body_combo.setVisible(False)

        advanced_layout = QGridLayout()
        self.section_geom_advanced = CollapsibleSection(
            "Peça — paredes, volume e overrides",
            layout=advanced_layout,
            expanded=False,
            settings=self._settings,
            settings_key="geom_advanced_overview",
        )
        advanced_layout.addWidget(self.geom_diam_int_label, 0, 0)
        advanced_layout.addWidget(self.geom_diam_int_spin, 0, 1)
        advanced_layout.addWidget(self.geom_width_label, 1, 0)
        advanced_layout.addWidget(self.geom_width_spin, 1, 1)
        advanced_layout.addWidget(self.geom_height_label, 2, 0)
        advanced_layout.addWidget(self.geom_height_spin, 2, 1)
        advanced_layout.addWidget(self.geom_volume_label, 3, 0)
        advanced_layout.addWidget(self.geom_volume_spin, 3, 1)
        advanced_layout.addWidget(QLabel("Espessura seção (0=auto):"), 4, 0)
        advanced_layout.addWidget(self.geom_thick_spin, 4, 1)
        advanced_layout.addWidget(self.geom_thick_auto_label, 4, 2)
        # Fórmula de escalonamento fica só junto ao preset/toggle (não aqui),
        # para não duplicar a mesma política em dois lugares.
        advanced_layout.addWidget(QLabel("Densidade:"), 5, 0)
        advanced_layout.addWidget(self.geom_density_spin, 5, 1)
        advanced_layout.addWidget(QLabel("Massa (0=calculada):"), 6, 0)
        advanced_layout.addWidget(self.geom_mass_spin, 6, 1)
        advanced_layout.addWidget(self.geom_mass_auto_label, 6, 2)
        geom_layout.addWidget(QLabel("Liga:"), 1, 0)
        geom_layout.addWidget(self.geom_material_combo, 1, 1)
        geom_layout.addWidget(QLabel("Geometria:"), 2, 0)
        geom_layout.addWidget(self.geom_type_combo, 2, 1)
        geom_layout.addWidget(self.geom_diam_label, 3, 0)
        geom_layout.addWidget(self.geom_diam_spin, 3, 1)
        geom_layout.addWidget(self.geom_len_label, 4, 0)
        geom_layout.addWidget(self.geom_len_spin, 4, 1)
        scale_host = QWidget()
        scale_host_layout = QVBoxLayout(scale_host)
        scale_host_layout.setContentsMargins(0, 0, 0, 0)
        scale_host_layout.setSpacing(2)
        scale_host_layout.addWidget(self.geom_scale_check)
        preset_row = QHBoxLayout()
        preset_row.addWidget(QLabel("Preset:"))
        preset_row.addWidget(self.geom_preset_combo, 1)
        scale_host_layout.addLayout(preset_row)
        formula_layout = QGridLayout()
        self.section_scaling_formula = CollapsibleSection(
            "Personalizar fórmula (nesta sessão)",
            layout=formula_layout,
            expanded=False,
            settings=self._settings,
            settings_key="scaling_formula_overview",
        )
        formula_layout.addWidget(QLabel("Patamar base:"), 0, 0)
        formula_layout.addWidget(self.geom_soak_base_spin, 0, 1)
        formula_layout.addWidget(QLabel("Adicional por mm:"), 1, 0)
        formula_layout.addWidget(self.geom_soak_per_mm_spin, 1, 1)
        self.geom_soak_per_in_label = QLabel("Adicional por pol.:")
        formula_layout.addWidget(self.geom_soak_per_in_label, 2, 0)
        formula_layout.addWidget(self.geom_soak_per_in_spin, 2, 1)
        formula_layout.addWidget(QLabel("Atraso por pol.:"), 3, 0)
        formula_layout.addWidget(self.geom_delay_per_in_spin, 3, 1)
        formula_layout.addWidget(QLabel("Teto rampa ref.:"), 4, 0)
        formula_layout.addWidget(self.geom_ramp_cap_spin, 4, 1)
        formula_layout.addWidget(QLabel("Teto resfr. ref.:"), 5, 0)
        formula_layout.addWidget(self.geom_cooling_cap_spin, 5, 1)
        formula_layout.setColumnStretch(1, 1)
        scale_host_layout.addWidget(self.section_scaling_formula)
        task_row = QHBoxLayout()
        task_row.addWidget(QLabel("ID da tarefa:"))
        self.workflow_task_edit = QLineEdit()
        self.workflow_task_edit.setPlaceholderText("lote/OS, amostra ou experimento (opcional)")
        self.workflow_task_edit.setToolTip(
            "Identificação livre da tarefa (lote/ordem de serviço na indústria, amostra no "
            "laboratório, experimento na pesquisa). Salva como rascunho local automático."
        )
        self.workflow_task_edit.textChanged.connect(self._on_workflow_task_changed)
        task_row.addWidget(self.workflow_task_edit, 1)
        scale_host_layout.addLayout(task_row)
        roles_grid = QGridLayout()
        roles_grid.setContentsMargins(0, 0, 0, 0)
        self.workflow_operator_edit = QLineEdit()
        self.workflow_reviewer_edit = QLineEdit()
        self.workflow_supervisor_edit = QLineEdit()
        for _edit, _tip in (
            (self.workflow_operator_edit, "Pessoa que executa a operação."),
            (self.workflow_reviewer_edit, "Quem revisa (pode ser o próprio executante)."),
            (self.workflow_supervisor_edit, "Supervisor acima na cadeia de comando."),
        ):
            _edit.setToolTip(_tip)
            _edit.textChanged.connect(self._on_workflow_task_changed)
        roles_grid.addWidget(QLabel("Executante:"), 0, 0)
        roles_grid.addWidget(self.workflow_operator_edit, 0, 1)
        roles_grid.addWidget(QLabel("Revisor:"), 1, 0)
        roles_grid.addWidget(self.workflow_reviewer_edit, 1, 1)
        roles_grid.addWidget(QLabel("Supervisor:"), 2, 0)
        roles_grid.addWidget(self.workflow_supervisor_edit, 2, 1)
        self.workflow_use_operator_btn = QPushButton("Usar executante")
        self.workflow_use_operator_btn.setToolTip("Copia o nome do executante para o campo Revisor.")
        self.workflow_use_operator_btn.clicked.connect(self._on_workflow_use_operator_as_reviewer)
        roles_grid.addWidget(self.workflow_use_operator_btn, 1, 2)
        self.workflow_import_task_btn = QPushButton("Importar…")
        self.workflow_import_task_btn.setToolTip(
            "Preenche ID e responsáveis a partir de um arquivo JSON de tarefa/metadata "
            "(campos já digitados são preservados)."
        )
        self.workflow_import_task_btn.clicked.connect(self._on_import_task_file)
        roles_grid.addWidget(self.workflow_import_task_btn, 2, 2)
        roles_grid.setColumnStretch(1, 1)
        scale_host_layout.addLayout(roles_grid)
        self.workflow_task_warning_label = QLabel("")
        self.workflow_task_warning_label.setWordWrap(True)
        self.workflow_task_warning_label.setStyleSheet("color: #ffd43b; font-size: 11px;")
        self.workflow_task_warning_label.setVisible(False)
        scale_host_layout.addWidget(self.workflow_task_warning_label)
        template_row = QHBoxLayout()
        template_row.addWidget(QLabel("Modelo de tarefa:"))
        self.workflow_template_combo = QComboBox()
        self.workflow_template_combo.setToolTip(
            "Modelo reutilizável (perfil, peça, escalonamento e responsáveis). "
            "Aplicar mostra as diferenças para revisão antes de confirmar."
        )
        self.workflow_template_combo.currentIndexChanged.connect(self._on_template_selection_changed)
        template_row.addWidget(self.workflow_template_combo, 1)
        scale_host_layout.addLayout(template_row)
        template_buttons = QHBoxLayout()
        self.workflow_template_apply_btn = QPushButton("Aplicar modelo")
        self.workflow_template_apply_btn.setToolTip("Revisa as diferenças e aplica o modelo selecionado.")
        self.workflow_template_apply_btn.clicked.connect(self._on_apply_task_template)
        template_buttons.addWidget(self.workflow_template_apply_btn)
        self.workflow_template_save_btn = QPushButton("Salvar como modelo…")
        self.workflow_template_save_btn.setToolTip(
            "Grava o perfil, a peça, o escalonamento e os responsáveis atuais como modelo do usuário."
        )
        self.workflow_template_save_btn.clicked.connect(self._on_save_task_template)
        template_buttons.addWidget(self.workflow_template_save_btn)
        self.workflow_template_delete_btn = QPushButton("Excluir")
        self.workflow_template_delete_btn.setToolTip("Exclui o modelo selecionado (só modelos do usuário).")
        self.workflow_template_delete_btn.clicked.connect(self._on_delete_task_template)
        template_buttons.addWidget(self.workflow_template_delete_btn)
        scale_host_layout.addLayout(template_buttons)
        self.geom_scaling_summary_label = QLabel("Escalonamento desligado — valores-base do perfil.")
        self.geom_scaling_summary_label.setWordWrap(True)
        self.geom_scaling_summary_label.setTextFormat(Qt.TextFormat.RichText)
        self.geom_scaling_summary_label.setStyleSheet("color: #b6c6d8; font-size: 11px;")
        slider_row = QHBoxLayout()
        slider_row.addWidget(QLabel("Dimensão (prévia):"))
        slider_row.addWidget(self.geom_size_slider, 1)
        slider_row.addWidget(self.geom_size_value_label)
        scale_host_layout.addLayout(slider_row)
        scale_host_layout.addWidget(self.geom_scaling_summary_label)
        geom_layout.addWidget(scale_host, 5, 0, 1, 2)
        geom_layout.addWidget(cad_box, 6, 0, 1, 2)
        geom_layout.addWidget(self.section_geom_advanced, 8, 0, 1, 2)
        geom_layout.addWidget(self.section_material_shortcuts, 9, 0, 1, 2)
        # A seção de peça é exibida na Visão geral (preparação do ciclo).
        self._geom_widgets = [
            self.geom_material_combo,
            self.geom_type_combo,
            self.geom_diam_spin,
            self.geom_diam_int_spin,
            self.geom_len_spin,
            self.geom_width_spin,
            self.geom_height_spin,
            self.geom_volume_spin,
            self.geom_thick_spin,
            self.geom_density_spin,
            self.geom_mass_spin,
            self.geom_soak_base_spin,
            self.geom_soak_per_in_spin,
            self.geom_delay_per_in_spin,
            self.geom_scale_check,
            self.workflow_task_edit,
            self.workflow_operator_edit,
            self.workflow_reviewer_edit,
            self.workflow_supervisor_edit,
            self.workflow_use_operator_btn,
            self.workflow_import_task_btn,
            self.workflow_template_combo,
            self.workflow_template_apply_btn,
            self.workflow_template_save_btn,
            self.workflow_template_delete_btn,
        ]

        for widget in (
            self.geom_diam_spin,
            self.geom_diam_int_spin,
            self.geom_len_spin,
            self.geom_width_spin,
            self.geom_height_spin,
            self.geom_volume_spin,
            self.geom_thick_spin,
            self.geom_density_spin,
            self.geom_mass_spin,
            self.geom_soak_base_spin,
            self.geom_soak_per_in_spin,
            self.geom_soak_per_mm_spin,
            self.geom_ramp_cap_spin,
            self.geom_cooling_cap_spin,
            self.geom_delay_per_in_spin,
        ):
            widget.valueChanged.connect(self._on_geometry_changed)
        for _param_spin in (
            self.geom_soak_base_spin,
            self.geom_soak_per_in_spin,
            self.geom_soak_per_mm_spin,
            self.geom_ramp_cap_spin,
            self.geom_cooling_cap_spin,
            self.geom_delay_per_in_spin,
        ):
            _param_spin.valueChanged.connect(self._on_scaling_param_edited)
        self.geom_preset_combo.currentIndexChanged.connect(self._on_scaling_preset_changed)
        self.geom_size_slider.valueChanged.connect(self._on_size_slider_changed)
        self.geom_material_combo.currentTextChanged.connect(self._on_geometry_changed)
        self.geom_material_combo.currentTextChanged.connect(self._sync_material_buttons)
        self.geom_material_combo.activated.connect(self._on_material_activated)
        if self.geom_material_combo.lineEdit() is not None:
            self.geom_material_combo.lineEdit().editingFinished.connect(
                self._on_material_editing_finished
            )
        self.geom_type_combo.currentIndexChanged.connect(self._on_geometry_changed)
        self.geom_scale_check.toggled.connect(self._on_geometry_changed)

        self._geom_cad_widgets = [
            self.geom_cad_import_btn,
            self.geom_cad_unit_combo,
            self.geom_cad_ext_spin,
            self.geom_cad_factor_spin,
            self.geom_cad_body_combo,
        ]
        self.geom_cad_import_btn.clicked.connect(self._on_import_cad_clicked)
        self.geom_cad_unit_combo.currentIndexChanged.connect(self._on_cad_unit_changed)
        self.geom_cad_ext_spin.valueChanged.connect(self._on_cad_extrusion_changed)
        self.geom_cad_factor_spin.valueChanged.connect(self._on_cad_factor_changed)
        self.geom_cad_body_combo.currentIndexChanged.connect(self._on_cad_body_changed)

        # ---- Grupo: execução --------------------------------------------------
        run_layout = QGridLayout()
        self.section_run = CollapsibleSection(
            "Execução",
            layout=run_layout,
            settings=self._settings,
            settings_key="run_sidebar",
        )
        run_box = self.section_run
        self.state_label = QLabel("Aguardando")
        self.state_label.setAlignment(Qt.AlignmentFlag.AlignCenter)
        self.state_label.setMinimumHeight(34)
        font = QFont(self.state_label.font())
        font.setBold(True)
        font.setPointSize(font.pointSize() + 2)
        self.state_label.setFont(font)
        run_layout.addWidget(self.state_label, 0, 0, 1, 2)

        self.start_btn = QPushButton("Iniciar")
        self.start_btn.setProperty("variant", "start")
        self.start_btn.clicked.connect(self._on_start_clicked)
        self.pause_btn = QPushButton("Pausar")
        self.pause_btn.clicked.connect(self._on_pause_clicked)
        self.next_btn = QPushButton("Avançar segmento")
        self.next_btn.setProperty("variant", "subtle")
        self.next_btn.clicked.connect(self._on_next_clicked)
        self.finish_btn = QPushButton("Concluir ciclo")
        self.finish_btn.setProperty("variant", "start")
        self.finish_btn.setToolTip(
            "Conclui o ciclo ativo como concluído (DONE), desliga o aquecedor e registra o ciclo na telemetria."
        )
        self.finish_btn.clicked.connect(self._on_finish_clicked)
        self.abort_btn = QPushButton("Abortar")
        self.abort_btn.setProperty("variant", "danger-soft")
        self.abort_btn.setToolTip(
            "Aborta o ciclo ativo, desliga o aquecedor, volta para Aguardando (IDLE) e registra o ciclo como abortado."
        )
        self.abort_btn.clicked.connect(self._on_abort_clicked)
        self.reset_btn = QPushButton("Resetar falha (confirmação manual)")
        self.reset_btn.setProperty("variant", "danger")
        self.reset_btn.clicked.connect(self._on_reset_fault_clicked)
        run_layout.addWidget(self.start_btn, 1, 0, 1, 2)
        run_layout.addWidget(self.pause_btn, 2, 0)
        run_layout.addWidget(self.next_btn, 2, 1)
        run_layout.addWidget(self.finish_btn, 3, 0)
        run_layout.addWidget(self.abort_btn, 3, 1)
        run_layout.addWidget(self.reset_btn, 4, 0, 1, 2)
        left_layout.addWidget(run_box)

        # Nota contextual do painel esquerdo: sem caixa extra, apenas uma linha
        # discreta que muda conforme o estado (desconectado, pronto, ciclo, falha).
        self.context_card = QFrame(self)
        self.context_card.setObjectName("contextCard")
        self.context_card.setStyleSheet(
            "QFrame#contextCard { background-color: transparent; border: none; }"
        )
        context_layout = QVBoxLayout(self.context_card)
        context_layout.setContentsMargins(4, 6, 4, 4)
        context_layout.setSpacing(4)
        self.context_label = QLabel("")
        self.context_label.setWordWrap(True)
        self.context_label.setStyleSheet("color: #b6c6d8; font-size: 11px;")
        context_layout.addWidget(self.context_label)
        self.context_action_btn = QPushButton("")
        self.context_action_btn.setProperty("variant", "subtle")
        self.context_action_btn.setStyleSheet("text-align: left; padding: 2px 0;")
        self.context_action_btn.setVisible(False)
        self.context_action_btn.clicked.connect(self._on_context_action_clicked)
        context_layout.addWidget(self.context_action_btn)
        left_layout.addWidget(self.context_card)
        self._context_action = ""

        # ---- Grupo: cementação em caixa (pré-voo) ----------------------------
        carb_layout = QVBoxLayout()
        self.section_carburizing = CollapsibleSection(
            "Cementação em caixa (pré-voo)",
            layout=carb_layout,
            expanded=False,
            settings=self._settings,
            settings_key="carburizing_overview",
        )
        carb_box = self.section_carburizing
        self.carb_status_label = QLabel("Selecione um perfil de cementação em caixa.")
        self.carb_status_label.setWordWrap(True)
        self.carb_status_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        carb_layout.addWidget(self.carb_status_label)
        self.carb_checklist_title = QLabel("Checklist de pré-voo (obrigatório antes de iniciar):")
        self.carb_checklist_title.setWordWrap(True)
        self.carb_checklist_title.setStyleSheet("color: #c4d2e0; font-size: 11px; font-weight: bold;")
        carb_layout.addWidget(self.carb_checklist_title)
        self.carb_checklist_host = QWidget()
        self.carb_checklist_layout = QVBoxLayout(self.carb_checklist_host)
        self.carb_checklist_layout.setContentsMargins(0, 0, 0, 0)
        self.carb_checklist_layout.setSpacing(2)
        carb_layout.addWidget(self.carb_checklist_host)
        self.carb_seal_ack_check = QCheckBox(
            "Confirmo a vedação da caixa cementante e a folga de expansão antes de iniciar"
        )
        self.carb_seal_ack_check.setChecked(False)
        self.carb_seal_ack_check.setStyleSheet("font-size: 11px;")
        self.carb_seal_ack_check.setToolTip(
            "A vedação (pasta/argila refratária), a folga de expansão e o corte físico independente "
            "devem ser conferidos fisicamente a cada ciclo."
        )
        self.carb_seal_ack_check.toggled.connect(self._on_preflight_changed)
        carb_layout.addWidget(self.carb_seal_ack_check)
        self.carb_estimate_label = QLabel("")
        self.carb_estimate_label.setWordWrap(True)
        self.carb_estimate_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.carb_estimate_label.setStyleSheet("color: #5cb8ee; font-size: 11px;")
        carb_layout.addWidget(self.carb_estimate_label)
        self.carb_live_label = QLabel("")
        self.carb_live_label.setWordWrap(True)
        self.carb_live_label.setStyleSheet("color: #c4d2e0; font-size: 11px;")
        carb_layout.addWidget(self.carb_live_label)
        self.carb_disclaimer_label = QLabel(CASE_DEPTH_DISCLAIMER_PT)
        self.carb_disclaimer_label.setWordWrap(True)
        self.carb_disclaimer_label.setStyleSheet("color: #7f96ad; font-size: 10px;")
        carb_layout.addWidget(self.carb_disclaimer_label)
        self.disk_space_label = QLabel("Espaço em disco: —")
        self.disk_space_label.setWordWrap(True)
        self.disk_space_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        carb_layout.addWidget(self.disk_space_label)
        # O painel de cementação é exibido na Visão geral apenas quando o perfil
        # selecionado é de cementação em caixa (controlado por _refresh_contextual_ui).

        # ---- Grupo: PID / SSR -------------------------------------------------
        pid_layout = QGridLayout()
        self.section_pid = CollapsibleSection(
            "PID e janela SSR",
            layout=pid_layout,
            expanded=False,
            settings=self._settings,
            settings_key="pid_config",
        )
        pid_box = self.section_pid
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
        hint.setStyleSheet("color: #7f96ad; font-size: 11px;")
        pid_layout.addWidget(hint, 5, 0, 1, 2)
        for widget in (self.kp_spin, self.ki_spin, self.kd_spin, self.ssr_spin):
            widget.valueChanged.connect(self._on_geometry_changed)

        # ---- Grupo: override manual ------------------------------------------
        manual_layout = QGridLayout()
        self.section_manual = CollapsibleSection(
            "Override manual de duty (somente IDLE)",
            layout=manual_layout,
            expanded=False,
            settings=self._settings,
            settings_key="manual_config",
        )
        manual_box = self.section_manual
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
        warn.setStyleSheet("color: #7f96ad; font-size: 11px;")
        manual_layout.addWidget(warn, 2, 0, 1, 3)

        # ---- Grupo: log -------------------------------------------------------
        log_layout = QGridLayout()
        self.section_log = CollapsibleSection(
            "Log CSV e recuperação",
            layout=log_layout,
            expanded=False,
            settings=self._settings,
            settings_key="log_config",
        )
        log_box = self.section_log
        self.log_dir_edit = QLineEdit(str(self.logs_dir))
        self.log_dir_edit.setMinimumWidth(80)
        self.log_dir_edit.editingFinished.connect(self._on_log_dir_edited)
        self.log_browse_btn = QPushButton("Alterar...")
        self.log_browse_btn.clicked.connect(self._on_browse_log_dir)
        self.log_path_label = QLabel("—")
        self.log_path_label.setWordWrap(True)
        self.log_path_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.log_path_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        log_layout.addWidget(QLabel("Diretório:"), 0, 0)
        log_layout.addWidget(self.log_dir_edit, 0, 1)
        log_layout.addWidget(self.log_browse_btn, 0, 2)
        log_layout.addWidget(QLabel("Arquivo ativo:"), 1, 0)
        log_layout.addWidget(self.log_path_label, 1, 1, 1, 2)

        left_layout.addStretch(1)
        self.splitter.addWidget(self.left_scroll)

        # ----- viewport (material/processo, telemetria e editor sob demanda) ---
        right = QWidget()
        right_layout = QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.setSpacing(6)
        self.splitter.addWidget(right)

        # Banner de falha (oculto quando não há falha; visível em qualquer view)
        self.fault_banner = QLabel("")
        self.fault_banner.setWordWrap(True)
        self.fault_banner.setStyleSheet(
            "background-color: #c92a2a; color: white; font-weight: 700;"
            " font-size: 12px; padding: 12px 14px; border-radius: 10px;"
        )
        self.fault_banner.setVisible(False)
        right_layout.addWidget(self.fault_banner)

        # Barra de navegação do viewport: visão geral sempre acessível,
        # telemetria só aparece quando há backend/dados e o editor é aberto
        # sob demanda por botão.
        self.view_toolbar = QFrame(self)
        self.view_toolbar.setObjectName("viewToolbar")
        view_bar = QHBoxLayout(self.view_toolbar)
        view_bar.setContentsMargins(14, 8, 10, 8)
        view_bar.setSpacing(6)
        self.view_caption = QLabel("Painel do ciclo")
        self.view_caption.setObjectName("hmiTitle")
        view_bar.addWidget(self.view_caption)
        view_bar.addStretch(1)
        self.view_button_group = QButtonGroup(self)
        self.view_button_group.setExclusive(True)
        self.view_buttons: dict[str, QPushButton] = {}
        for key, label, tip in (
            ("overview", "Visão geral", "Material selecionado, processo, preparação, peça e preview do ciclo."),
            ("telemetry", "Telemetria", "Painel de telemetria e gráfico ao vivo do ciclo."),
            ("editor", "Editor de perfis", "Abre o editor de perfis e a prévia da curva teórica."),
            ("config", "Configuração", "Hardware, teste de comunicação, PID/SSR, override manual e logs CSV."),
        ):
            btn = QPushButton(label)
            btn.setObjectName("viewButton")
            btn.setCheckable(True)
            btn.setToolTip(tip)
            btn.clicked.connect(lambda _checked=False, view=key: self._show_view(view))
            self.view_button_group.addButton(btn)
            view_bar.addWidget(btn)
            self.view_buttons[key] = btn
        self.overview_btn = self.view_buttons["overview"]
        self.telemetry_btn = self.view_buttons["telemetry"]
        self.editor_btn = self.view_buttons["editor"]
        self.config_btn = self.view_buttons["config"]
        self.overview_btn.setChecked(True)
        self.telemetry_btn.setVisible(False)
        self._current_view_name = "overview"
        right_layout.addWidget(self.view_toolbar)

        # ----- página 0: visão geral (viewport de material e processo) --------
        self.overview_page = QScrollArea(self)
        self.overview_page.setObjectName("overviewPage")
        self.overview_page.setWidgetResizable(True)
        self.overview_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.overview_content = QWidget()
        overview_layout = QVBoxLayout(self.overview_content)
        overview_layout.setContentsMargins(2, 2, 4, 2)
        overview_layout.setSpacing(0)

        summary_grid = QGridLayout()
        summary_grid.setHorizontalSpacing(10)
        summary_grid.setVerticalSpacing(10)
        summary_grid.setColumnStretch(0, 1)
        summary_grid.setColumnStretch(1, 1)
        self.summary_grid = summary_grid

        material_box = QGroupBox("Material")
        self.overview_material_box = material_box
        material_layout = QVBoxLayout(material_box)
        self.overview_material_label = QLabel("—")
        self.overview_material_label.setWordWrap(True)
        self.overview_material_label.setTextFormat(Qt.TextFormat.RichText)
        self.overview_material_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.overview_material_label.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        material_layout.addWidget(self.overview_material_label)
        self.overview_provenance_badge = QLabel("")
        self.overview_provenance_badge.setWordWrap(True)
        self.overview_provenance_badge.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.overview_provenance_badge.setStyleSheet(
            "color: #4fd1c5; font-size: 11px; font-weight: 600;"
        )
        material_layout.addWidget(self.overview_provenance_badge)
        self.overview_safety_label = QLabel("")
        self.overview_safety_label.setWordWrap(True)
        self.overview_safety_label.setTextFormat(Qt.TextFormat.RichText)
        self.overview_safety_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.overview_safety_label.setStyleSheet("color: #ffb74d; font-size: 11px;")
        material_layout.addWidget(self.overview_safety_label)
        summary_grid.addWidget(material_box, 0, 0)

        process_box = QGroupBox("Processo")
        self.overview_process_box = process_box
        process_layout = QVBoxLayout(process_box)
        self.profile_summary = QLabel("—")
        self.profile_summary.setWordWrap(True)
        self.profile_summary.setTextFormat(Qt.TextFormat.RichText)
        self.profile_summary.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.profile_summary.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        self.overview_description_label = QLabel(
            "Selecione um perfil para ver as instruções do processo."
        )
        self.overview_description_label.setWordWrap(True)
        self.overview_description_label.setTextFormat(Qt.TextFormat.RichText)
        self.overview_description_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.overview_description_label.setStyleSheet("color: #b6c6d8; font-size: 12px;")
        process_layout.addWidget(self.profile_summary)
        # Descrição longa do processo fica sob demanda para não pesar o cartão.
        description_layout = QVBoxLayout()
        self.section_process_description = CollapsibleSection(
            "Descrição do processo",
            layout=description_layout,
            expanded=False,
            settings=self._settings,
            settings_key="process_description_overview",
        )
        description_layout.addWidget(self.overview_description_label)
        process_layout.addWidget(self.section_process_description)
        summary_grid.addWidget(process_box, 0, 1)

        # Pré-voo de cementação: contextual, aparece apenas para perfis de cementação.
        overview_layout.addWidget(carb_box)
        overview_layout.addLayout(summary_grid)

        preview_box = QGroupBox("Curva do ciclo")
        preview_layout = QVBoxLayout(preview_box)
        self.overview_preview_caption = QLabel(
            "Selecione um perfil para ver a curva teórica do ciclo."
        )
        self.overview_preview_caption.setWordWrap(True)
        self.overview_preview_caption.setTextFormat(Qt.TextFormat.RichText)
        self.overview_preview_caption.setStyleSheet("color: #8ea1b5; font-size: 11px; padding-bottom: 2px;")
        self.overview_plot = PreviewPlot(None, self)
        self.overview_plot.setMinimumWidth(240)
        self.overview_plot.setMinimumHeight(280)
        preview_layout.addWidget(self.overview_preview_caption)
        preview_layout.addWidget(self.overview_plot, 1)
        overview_layout.addWidget(preview_box, 1)

        # Peça: geometria, massa e escalonamento (editável na Visão geral).
        # O cartão de resumo (peso/seção) e a prévia detalhada são preenchidos
        # no próprio bloco da peça, sem um cartão extra só de metadados.
        self.geom_info_label = QLabel("—")
        self.geom_info_label.setWordWrap(True)
        self.geom_info_label.setTextFormat(Qt.TextFormat.RichText)
        self.geom_info_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.geom_info_label.setStyleSheet("color: #b6c6d8; font-size: 11px;")
        self.geom_preview_label = QLabel("—")
        self.geom_preview_label.setWordWrap(True)
        self.geom_preview_label.setTextFormat(Qt.TextFormat.RichText)
        self.geom_preview_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.geom_preview_label.setStyleSheet("color: #cbd5e1; font-size: 11px;")
        geom_layout.addWidget(self.geom_info_label, 0, 0, 1, 2)
        scaling_details_layout = QVBoxLayout()
        self.section_scaling_details = CollapsibleSection(
            "Prévia detalhada do escalonamento",
            layout=scaling_details_layout,
            expanded=False,
            settings=self._settings,
            settings_key="scaling_details_overview",
        )
        self.geom_scaling_chart = ScalingChartWidget()
        scaling_details_layout.addWidget(self.geom_scaling_chart)
        self.geom_diff_table = QTableWidget(0, 4)
        self.geom_diff_table.setHorizontalHeaderLabels(["Segmento", "Campo", "Perfil → Ajustado", "Regra"])
        self.geom_diff_table.setSelectionMode(QAbstractItemView.SelectionMode.NoSelection)
        self.geom_diff_table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.geom_diff_table.verticalHeader().setVisible(False)
        self.geom_diff_table.horizontalHeader().setSectionResizeMode(0, QHeaderView.ResizeMode.ResizeToContents)
        self.geom_diff_table.horizontalHeader().setSectionResizeMode(1, QHeaderView.ResizeMode.ResizeToContents)
        self.geom_diff_table.horizontalHeader().setSectionResizeMode(2, QHeaderView.ResizeMode.ResizeToContents)
        self.geom_diff_table.horizontalHeader().setSectionResizeMode(3, QHeaderView.ResizeMode.Stretch)
        self.geom_diff_table.setMaximumHeight(170)
        scaling_details_layout.addWidget(self.geom_diff_table)
        scaling_details_layout.addWidget(self.geom_preview_label)
        geom_layout.addWidget(self.section_scaling_details, 7, 0, 1, 2)
        overview_layout.addWidget(geom_box)

        # Seleção de perfil e ações de edição (recolhida: o seletor rápido fica
        # no painel esquerdo; o catálogo guiado abre sob demanda).
        profile_tools_layout = QGridLayout()
        self.section_profile_selection = CollapsibleSection(
            "Escolher perfil e preparação",
            layout=profile_tools_layout,
            expanded=False,
            settings=self._settings,
            settings_key="profile_selection",
        )
        profile_tools_layout.addWidget(self.profile_method_label, 0, 0, 1, 2)
        profile_tools_layout.addWidget(self.profile_method_row, 1, 0, 1, 2)
        profile_tools_buttons = QHBoxLayout()
        profile_tools_buttons.setContentsMargins(0, 0, 0, 0)
        profile_tools_buttons.setSpacing(6)
        self.profile_reload_btn.setProperty("variant", "subtle")
        self.profile_edit_btn.setProperty("variant", "subtle")
        self.profile_manage_overview_btn = QPushButton("Gerenciar perfis…")
        self.profile_manage_overview_btn.setProperty("variant", "subtle")
        self.profile_manage_overview_btn.setToolTip(
            "Escolha quais perfis aparecem na lista principal, no seletor guiado e "
            "no catálogo em árvore; marque favoritos sem apagar arquivos."
        )
        self.profile_manage_overview_btn.clicked.connect(self._open_profile_manager)
        self.profile_new_material_btn = QPushButton("Criar novo perfil para o material")
        self.profile_new_material_btn.setProperty("variant", "subtle")
        self.profile_new_material_btn.setToolTip(
            "Abre o editor em branco com o material escolhido no painel Peça "
            "(inclusive ligas sem perfil e vidros), sem inventar temperaturas ou taxas."
        )
        self.profile_new_material_btn.clicked.connect(self._on_new_profile_for_material)
        profile_tools_buttons.addWidget(self.profile_reload_btn)
        profile_tools_buttons.addWidget(self.profile_edit_btn)
        profile_tools_buttons.addWidget(self.profile_manage_overview_btn)
        profile_tools_buttons.addStretch(1)
        profile_tools_layout.addLayout(profile_tools_buttons, 2, 0, 1, 2)
        profile_tools_row2 = QHBoxLayout()
        profile_tools_row2.setContentsMargins(0, 0, 0, 0)
        profile_tools_row2.setSpacing(6)
        profile_tools_row2.addWidget(self.profile_new_material_btn)
        profile_tools_row2.addStretch(1)
        profile_tools_layout.addLayout(profile_tools_row2, 3, 0, 1, 2)
        self.profile_visibility_label = QLabel("")
        self.profile_visibility_label.setObjectName("hintLabel")
        self.profile_visibility_label.setWordWrap(True)
        profile_tools_layout.addWidget(self.profile_visibility_label, 4, 0, 1, 2)
        self.guided_profile_selector = GuidedProfileSelector()
        self.guided_profile_selector.applyRequested.connect(self._on_guided_apply_requested)
        self.guided_profile_selector.manageProfilesRequested.connect(self._open_profile_manager)
        profile_tools_layout.addWidget(self.guided_profile_selector, 5, 0, 1, 2)
        overview_layout.addWidget(self.section_profile_selection)

        # Catálogo em árvore: Processo → Finalidade → Liga/Perfil (busca e duplo clique).
        catalog_tree_layout = QVBoxLayout()
        self.catalog_tree = CatalogTreeWidget()
        self.catalog_tree.profileActivated.connect(self._on_tree_profile_activated)
        self.catalog_tree.applyRequested.connect(self._on_tree_apply_requested)
        self.catalog_tree.openInEditorRequested.connect(self._on_tree_open_editor_requested)
        self.catalog_tree.materialActivated.connect(self._on_tree_material_activated)
        self.catalog_tree.manageProfilesRequested.connect(self._open_profile_manager)
        catalog_tree_layout.addWidget(self.catalog_tree)
        self.section_catalog_tree = CollapsibleSection(
            "Catálogo em árvore (processo → finalidade → liga/perfil)",
            layout=catalog_tree_layout,
            expanded=False,
            settings=self._settings,
            settings_key="catalog_tree_overview",
        )
        self.section_catalog_tree.setToolTip(
            "Navegue pelos três níveis do catálogo aberto; a busca e a compatibilidade "
            "com a peça atual são indicativas e não bloqueiam a inspeção."
        )
        overview_layout.addWidget(self.section_catalog_tree)

        # Documentos opcionais do ciclo (recolhidos por padrão): nada é gerado
        # nem gravado automaticamente; o operador decide formato/destino.
        docs_layout = QGridLayout()
        docs_layout.setHorizontalSpacing(8)
        docs_layout.setVerticalSpacing(6)
        docs_caption = QLabel(
            "Gere sob demanda a ficha de processo ou o relatório de rampas pós-tratamento "
            "a partir do perfil/peça e do CSV de telemetria. Nada é gravado sem confirmação."
        )
        docs_caption.setWordWrap(True)
        docs_caption.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        docs_layout.addWidget(docs_caption, 0, 0, 1, 2)
        docs_format_row = QHBoxLayout()
        docs_format_row.setContentsMargins(0, 0, 0, 0)
        docs_format_row.setSpacing(6)
        docs_format_label = QLabel("Formato:")
        docs_format_label.setStyleSheet("color: #b6c6d8; font-size: 12px;")
        self.doc_format_combo = QComboBox()
        self.doc_format_combo.setToolTip(
            "HTML é autocontido e pronto para imprimir ou salvar em PDF pelo navegador; "
            "Markdown serve para edição e versionamento."
        )
        for fmt in ("html", "md"):
            self.doc_format_combo.addItem(SUPPORTED_FORMATS_PT.get(fmt, fmt), fmt)
        docs_format_row.addWidget(docs_format_label)
        docs_format_row.addWidget(self.doc_format_combo)
        docs_format_row.addStretch(1)
        docs_layout.addLayout(docs_format_row, 1, 0, 1, 2)
        docs_buttons_row = QHBoxLayout()
        docs_buttons_row.setContentsMargins(0, 0, 0, 0)
        docs_buttons_row.setSpacing(8)
        self.gen_sheet_btn = QPushButton("Gerar ficha de processo...")
        self.gen_sheet_btn.setToolTip(
            "Gera a ficha do perfil selecionado com peça, escalonamento, etapas, "
            "segurança e pré-voo de cementação (quando aplicável)."
        )
        self.gen_sheet_btn.clicked.connect(self._on_generate_process_sheet)
        self.gen_report_btn = QPushButton("Gerar relatório de rampas...")
        self.gen_report_btn.setToolTip(
            "Analisa o CSV de telemetria do ciclo (log ativo ou arquivo escolhido) e gera "
            "o relatório pós-tratamento de rampas, patamares, resfriamento, desvios e falhas."
        )
        self.gen_report_btn.clicked.connect(self._on_generate_ramp_report)
        docs_buttons_row.addWidget(self.gen_sheet_btn)
        docs_buttons_row.addWidget(self.gen_report_btn)
        docs_buttons_row.addStretch(1)
        docs_layout.addLayout(docs_buttons_row, 2, 0, 1, 2)
        self.doc_status_label = QLabel("Nenhum documento gerado.")
        self.doc_status_label.setWordWrap(True)
        self.doc_status_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.doc_status_label.setStyleSheet("color: #64748b; font-size: 11px;")
        docs_layout.addWidget(self.doc_status_label, 3, 0, 1, 2)
        self.section_documents = CollapsibleSection(
            "Documentos do ciclo (opcional)",
            layout=docs_layout,
            expanded=False,
        )
        self.section_documents.setToolTip(
            "Ficha de processo e relatório de rampas pós-tratamento (opcionais)."
        )
        overview_layout.addWidget(self.section_documents)
        overview_layout.addStretch(1)
        self.overview_page.setWidget(self.overview_content)

        # ----- página 1: telemetria (contextual, acionada por botão) ----------
        self.telemetry_page = QWidget()
        telemetry_layout = QVBoxLayout(self.telemetry_page)
        telemetry_layout.setContentsMargins(2, 2, 4, 2)
        telemetry_layout.setSpacing(10)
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
            cap.setObjectName("telemCaption")
            val = QLabel("—")
            vfont = QFont(val.font())
            vfont.setBold(True)
            vfont.setPointSize(vfont.pointSize() + (7 if key == "pv" else 1))
            val.setFont(vfont)
            val.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
            val.setMinimumWidth(40)
            val.setObjectName("telemValue")
            telem_color = TELEMETRY_VALUE_COLORS.get(key)
            if telem_color:
                val.setStyleSheet(f"color: {telem_color};")
            telem_layout.addWidget(cap, row, col)
            telem_layout.addWidget(val, row + 1, col)
            self._telem_value_labels[key] = val
            telem_layout.setColumnStretch(col, 1)
        self.telem_task_label = QLabel("Tarefa sem identificação")
        self.telem_task_label.setWordWrap(True)
        self.telem_task_label.setStyleSheet("color: #ffd43b; font-size: 11px; font-weight: bold;")
        telemetry_layout.addWidget(self.telem_task_label)
        telemetry_layout.addWidget(telem_box)
        progress_row = QHBoxLayout()
        progress_row.addWidget(QLabel("Progresso do ciclo:"))
        self.telem_progress = QProgressBar()
        self.telem_progress.setRange(0, 1000)
        self.telem_progress.setValue(0)
        self.telem_progress.setFormat("%p%")
        progress_row.addWidget(self.telem_progress, 1)
        telemetry_layout.addLayout(progress_row)
        self.telem_end_label = QLabel("Telemetria: sem ciclo registrado nesta sessão.")
        self.telem_end_label.setWordWrap(True)
        self.telem_end_label.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        telemetry_layout.addWidget(self.telem_end_label)

        self.plot = FurnacePlot()
        plot_toolbar = QHBoxLayout()
        self.telem_show_pv_check = QCheckBox("PV")
        self.telem_show_sp_check = QCheckBox("SP")
        self.telem_show_duty_check = QCheckBox("Duty")
        for _chk in (self.telem_show_pv_check, self.telem_show_sp_check, self.telem_show_duty_check):
            _chk.setChecked(True)
            _chk.toggled.connect(self._on_telem_series_toggled)
            plot_toolbar.addWidget(_chk)
        self.telem_live_btn = QPushButton("Ao vivo")
        self.telem_live_btn.setToolTip("Volta a acompanhar a última amostra (como o duplo clique no gráfico).")
        self.telem_live_btn.clicked.connect(self.plot.follow_live)
        plot_toolbar.addWidget(self.telem_live_btn)
        self.telem_recenter_btn = QPushButton("Recentrar")
        self.telem_recenter_btn.setToolTip("Enquadra todas as amostras do ciclo no gráfico.")
        self.telem_recenter_btn.clicked.connect(self.plot.fit_all)
        plot_toolbar.addWidget(self.telem_recenter_btn)
        self.telem_probe_label = QLabel("Cursor: PV/SP/Duty")
        self.telem_probe_label.setWordWrap(True)
        self.telem_probe_label.setMinimumWidth(0)
        self.telem_probe_label.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.telem_probe_label.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        plot_toolbar.addWidget(self.telem_probe_label, 1)
        self.plot.probeChanged.connect(self._on_plot_probe)
        telemetry_layout.addLayout(plot_toolbar)
        telemetry_layout.addWidget(self.plot, 1)
        legend = QLabel(
            "PV (laranja) • SP (azul tracejado) • Duty (verde, eixo direito) • "
            "Marcadores: transição (cinza) • HOLD (laranja) • alarme (amarelo) • falha (vermelho) • "
            "Roda: zoom • Arraste: deslocar • Duplo clique: ao vivo"
        )
        legend.setObjectName("plotLegend")
        legend.setWordWrap(True)
        telemetry_layout.addWidget(legend)
        self.telemetry_log_label = QLabel("Log CSV ativo: —")
        self.telemetry_log_label.setWordWrap(True)
        self.telemetry_log_label.setTextInteractionFlags(
            Qt.TextInteractionFlag.TextSelectableByMouse
        )
        self.telemetry_log_label.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        telemetry_layout.addWidget(self.telemetry_log_label)

        # ----- página 2: editor de perfis (contextual, acionado por botão) ----
        self.editor = ProfileEditorWidget(self.profile_store)
        self.editor_page = QScrollArea()
        self.editor_page.setObjectName("editorPage")
        self.editor_page.setWidgetResizable(True)
        self.editor_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self.editor_page.setWidget(self.editor)

        # ----- página 3: configuração (hardware, PID/SSR, manual, logs) -------
        self.config_page = QScrollArea(self)
        self.config_page.setObjectName("configPage")
        self.config_page.setWidgetResizable(True)
        self.config_page.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        config_content = QWidget()
        config_layout = QVBoxLayout(config_content)
        config_layout.setContentsMargins(2, 2, 4, 2)
        config_layout.setSpacing(8)
        config_caption = QLabel(
            "Configuração de bancada: conexão detalhada, teste de comunicação e sinalizadores, "
            "PID/SSR, override manual e logs CSV. Conectar/Desconectar fica sempre no painel esquerdo."
        )
        config_caption.setWordWrap(True)
        config_caption.setStyleSheet("color: #8ea1b5; font-size: 11px;")
        config_layout.addWidget(config_caption)
        config_layout.addWidget(conn_box)
        config_layout.addWidget(pid_box)
        config_layout.addWidget(manual_box)
        config_layout.addWidget(log_box)
        config_layout.addStretch(1)
        self.config_page.setWidget(config_content)

        self.view_stack = QStackedWidget()
        self.view_stack.addWidget(self.overview_page)
        self.view_stack.addWidget(self.telemetry_page)
        self.view_stack.addWidget(self.editor_page)
        self.view_stack.addWidget(self.config_page)
        self.view_stack.setCurrentIndex(0)
        self.workflow_stepper = WorkflowStepper(self)
        self.workflow_stepper.stepClicked.connect(self._on_workflow_step_clicked)
        right_layout.addWidget(self.workflow_stepper)
        right_layout.addWidget(self.view_stack, 1)
        workflow_footer = QFrame(self)
        workflow_footer.setObjectName("workflowFooter")
        footer_bar = QHBoxLayout(workflow_footer)
        footer_bar.setContentsMargins(10, 6, 10, 6)
        footer_bar.setSpacing(8)
        self.workflow_back_btn = QPushButton("← Voltar")
        self.workflow_back_btn.setToolTip("Voltar para a etapa anterior do workflow.")
        self.workflow_back_btn.clicked.connect(self._on_workflow_back_clicked)
        footer_bar.addWidget(self.workflow_back_btn)
        self.workflow_status_label = QLabel("")
        self.workflow_status_label.setWordWrap(True)
        self.workflow_status_label.setTextFormat(Qt.TextFormat.RichText)
        self.workflow_status_label.setStyleSheet("color: #b6c6d8; font-size: 11px;")
        footer_bar.addWidget(self.workflow_status_label, 1)
        self.workflow_next_btn = QPushButton("Continuar: Conferir ›")
        self.workflow_next_btn.setToolTip("Avançar para a próxima etapa do workflow.")
        self.workflow_next_btn.clicked.connect(self._on_workflow_next_clicked)
        footer_bar.addWidget(self.workflow_next_btn)
        right_layout.addWidget(workflow_footer)

        self.splitter.setStretchFactor(0, 0)
        self.splitter.setStretchFactor(1, 1)
        self.splitter.setSizes([340, 900])
        saved_splitter = self._settings.value("layout/splitter")
        if saved_splitter is not None:
            try:
                self.splitter.restoreState(saved_splitter)
            except (TypeError, ValueError):
                pass

        self.setStatusBar(QStatusBar(self))
        self.signal_leds = SignalLedWidget(self, compact=True)
        self.signal_leds.setToolTip(
            "LEDs de sinalização (verde=operação/conclusão, laranja=pausa/aviso, "
            "vermelho=falha). Anel tracejado indica estado simulado ainda não confirmado no hardware."
        )
        self.alert_indicator_label = QLabel("")
        self.alert_indicator_label.setVisible(False)
        self.alert_indicator_label.setToolTip(ALERT_STANDARDS_PT)
        self.silence_alert_btn = QPushButton("Silenciar alerta")
        self.silence_alert_btn.setVisible(False)
        self.silence_alert_btn.setToolTip(
            "Reconhece e silencia o padrão sonoro ativo. O banner/indicador visual "
            "permanece até a falha ser corrigida e resetada."
        )
        self.silence_alert_btn.clicked.connect(self._on_silence_alert_clicked)
        self.statusBar().addPermanentWidget(self.signal_leds)
        self.statusBar().addPermanentWidget(self.alert_indicator_label)
        self.statusBar().addPermanentWidget(self.silence_alert_btn)
        self._quit_shortcut = QShortcut(QKeySequence("Ctrl+Q"), self)
        self._quit_shortcut.activated.connect(self.close)

    # ---- navegação do viewport -------------------------------------------------
    def _telemetry_context_available(self) -> bool:
        """Telemetria só aparece quando há conexão, ciclo ativo/falha ou histórico."""
        if getattr(self, "_connected", False):
            return True
        if getattr(self, "_current_state", FurnaceState.IDLE.value) not in (
            FurnaceState.IDLE.value,
            FurnaceState.DONE.value,
        ):
            return True
        plot = getattr(self, "plot", None)
        return bool(getattr(plot, "has_samples", False))

    def _current_view(self) -> str:
        return getattr(self, "_current_view_name", "overview")

    def _show_view(self, name: str) -> None:
        pages = {
            "overview": self.overview_page,
            "telemetry": self.telemetry_page,
            "editor": self.editor_page,
            "config": self.config_page,
        }
        if name not in pages:
            name = "overview"
        state = getattr(self, "_current_state", FurnaceState.IDLE.value)
        idle_like = state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
        if name == "telemetry" and not self._telemetry_context_available():
            name = "overview"
        elif name == "editor" and not idle_like:
            name = "telemetry" if self._telemetry_context_available() else "overview"
        self._current_view_name = name
        self.view_stack.setCurrentWidget(pages[name])
        for key, button in self.view_buttons.items():
            button.setChecked(key == name)
        if hasattr(self, "context_card"):
            self._refresh_contextual_ui()

    # ---- workflow em etapas ---------------------------------------------------t
    def _workflow_active(self) -> bool:
        return getattr(self, "_current_state", FurnaceState.IDLE.value) in (
            FurnaceState.RAMP.value,
            FurnaceState.SOAK.value,
            FurnaceState.COOL.value,
            FurnaceState.HOLD.value,
        )

    def _workflow_piece_profile_ok(self) -> tuple[bool, str]:
        if self.current_profile() is None:
            return False, "Selecione um perfil válido para continuar."
        try:
            self._panel_workpiece()
        except Exception as exc:  # peça inválida (dimensões/CAD pendente)
            return False, f"Peça inválida: {exc}"
        return True, ""

    def _workflow_register_ready(self) -> bool:
        return (
            getattr(self, "_current_state", "") == FurnaceState.DONE.value
            or bool(getattr(self, "_completed_profile_name", ""))
        )

    def _workflow_step_unlocked(self, index: int, *, strict: bool = False) -> bool:
        if index <= 0:
            return True
        if self._workflow_active():
            return index == 2
        ok, _msg = self._workflow_piece_profile_ok()
        if index in (1, 2):
            if not ok:
                return False
            if strict and index == 2:
                profile = self.current_profile()
                if profile is None:
                    return False
                try:
                    self._configured_profile_and_preview(profile)
                except Exception:
                    return False
            return True
        if index >= 3:
            return self._workflow_register_ready()
        return False

    def _set_workflow_step(self, index: int, *, force: bool = False) -> bool:
        index = max(0, min(int(index), len(WORKFLOW_STEPS) - 1))
        current = int(getattr(self, "_workflow_step", 0))
        if index != current:
            if self._workflow_active() and index != 2 and not force:
                self.statusBar().showMessage(
                    "Ciclo em andamento: fique na etapa Executar até concluir/abortar.", 6000
                )
                self._refresh_workflow_ui()
                return False
            if index > current and not force and not self._workflow_step_unlocked(index, strict=True):
                _ok, msg = self._workflow_piece_profile_ok()
                self.statusBar().showMessage(
                    msg or "Conclua a etapa atual antes de avançar.", 6000
                )
                self._refresh_workflow_ui()
                return False
        self._workflow_step = index
        if not self._workflow_active():
            self._settings.setValue("workflow/step", index)
        # Navegação: reaproveita as views/seções atuais.
        if index == 2:
            self._show_view("telemetry")
        else:
            self._show_view("overview")
            targets = {
                0: "section_workpiece",
                1: "section_scaling_details",
                3: "section_documents",
            }
            widget = getattr(self, targets.get(index, ""), None)
            if widget is not None:
                if hasattr(widget, "set_expanded"):
                    widget.set_expanded(True)
                if index == 1 and hasattr(self, "section_carburizing") and self.section_carburizing.isVisible():
                    self.section_carburizing.set_expanded(True)
                self.overview_page.ensureWidgetVisible(widget)
        self._refresh_workflow_ui()
        return True

    @Slot(int)
    def _on_workflow_step_clicked(self, index: int) -> None:
        self._set_workflow_step(int(index))

    @Slot()
    def _on_workflow_back_clicked(self) -> None:
        self._set_workflow_step(int(getattr(self, "_workflow_step", 0)) - 1)

    @Slot()
    def _on_workflow_next_clicked(self) -> None:
        current = int(getattr(self, "_workflow_step", 0))
        if current >= len(WORKFLOW_STEPS) - 1:
            self._start_new_workflow_task()
            return
        self._set_workflow_step(current + 1)

    def _start_new_workflow_task(self) -> None:
        self._completed_profile_name = ""
        if hasattr(self, "workflow_task_edit"):
            self.workflow_task_edit.clear()
        self._set_workflow_step(0, force=True)

    @Slot(str)
    def _current_task_record(self) -> TaskRecord:
        """Registro da tarefa a partir dos campos da etapa Preparar."""
        if not hasattr(self, "workflow_task_edit"):
            return TaskRecord(
                task_id=str(self._settings.value("workflow/task_id", "") or ""),
                operator=str(self._settings.value("workflow/operator", "") or ""),
                reviewer=str(self._settings.value("workflow/reviewer", "") or ""),
                supervisor=str(self._settings.value("workflow/supervisor", "") or ""),
            )
        return TaskRecord(
            task_id=self.workflow_task_edit.text(),
            operator=self.workflow_operator_edit.text(),
            reviewer=self.workflow_reviewer_edit.text(),
            supervisor=self.workflow_supervisor_edit.text(),
            source=str(self._settings.value("workflow/task_source", "manual") or "manual"),
        )

    def _apply_task_record(self, record: TaskRecord) -> None:
        if not hasattr(self, "workflow_task_edit"):
            return
        for edit, value in (
            (self.workflow_task_edit, record.task_id),
            (self.workflow_operator_edit, record.operator),
            (self.workflow_reviewer_edit, record.reviewer),
            (self.workflow_supervisor_edit, record.supervisor),
        ):
            edit.blockSignals(True)
            try:
                edit.setText(value)
            finally:
                edit.blockSignals(False)
        self._settings.setValue("workflow/task_source", record.source)
        self._on_workflow_task_changed("")

    @Slot(str)
    def _on_workflow_task_changed(self, _text: str = "") -> None:
        if not hasattr(self, "workflow_task_edit"):
            self._settings.setValue("workflow/task_id", _text)
            return
        record = self._current_task_record()
        self._settings.setValue("workflow/task_id", record.task_id)
        self._settings.setValue("workflow/operator", record.operator)
        self._settings.setValue("workflow/reviewer", record.reviewer)
        self._settings.setValue("workflow/supervisor", record.supervisor)
        for role, value in (
            ("operator", record.operator),
            ("reviewer", record.reviewer),
            ("supervisor", record.supervisor),
        ):
            if value:
                self._settings.setValue(f"workflow/last_{role}", value)
        self._refresh_task_warning()
        self._refresh_telemetry_task_chip()

    @Slot()
    def _on_workflow_use_operator_as_reviewer(self) -> None:
        if hasattr(self, "workflow_operator_edit"):
            self.workflow_reviewer_edit.setText(self.workflow_operator_edit.text())

    @staticmethod
    def _task_record_from_imported(data: Any) -> TaskRecord:
        """Aceita dict direto, ``{"task": {...}}`` ou sidecar com ``cycles``."""
        if isinstance(data, dict):
            nested = data.get("task")
            if isinstance(nested, dict):
                return TaskRecord.from_dict(nested)
            cycles = data.get("cycles")
            if isinstance(cycles, list):
                for cycle in reversed(cycles):
                    if isinstance(cycle, dict) and isinstance(cycle.get("task"), dict):
                        return TaskRecord.from_dict(cycle["task"])
            return TaskRecord.from_dict(data)
        return TaskRecord()

    @Slot()
    def _on_import_task_file(self) -> None:
        path, _selected = QFileDialog.getOpenFileName(
            self,
            "Importar tarefa (JSON)",
            str(Path.home() / "Documentos"),
            "JSON de tarefa/metadata (*.json);;Todos os arquivos (*)",
        )
        if not path:
            return
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
        except (OSError, ValueError) as exc:
            self.statusBar().showMessage(f"Falha ao importar tarefa: {exc}", 8000)
            return
        imported = self._task_record_from_imported(data)
        if imported.is_empty():
            self.statusBar().showMessage("Arquivo sem ID/responsáveis reconhecíveis.", 8000)
            return
        imported.source = f"arquivo:{Path(path).name}"
        merged = self._current_task_record().filled_from(imported)
        if merged.source == "manual":
            merged.source = imported.source
        self._apply_task_record(merged)
        self.statusBar().showMessage(
            f"Tarefa importada de {Path(path).name}: ID={merged.task_id or '—'} · "
            f"executante={merged.operator or '—'}",
            8000,
        )

    def _task_templates_user_dir(self) -> Path:
        return data_dir() / "task_templates"

    def _task_templates_repo_dir(self) -> Path:
        return project_root() / "templates"

    def _refresh_task_template_combo(self, select_path: str | None = None) -> None:
        if not hasattr(self, "workflow_template_combo"):
            return
        combo = self.workflow_template_combo
        combo.blockSignals(True)
        try:
            combo.clear()
            combo.addItem("— selecionar modelo —", None)
            user_dir = self._task_templates_user_dir()
            entries: list[tuple[str, str, str]] = []  # (nome, caminho, origem)
            for origin, directory in (("exemplo", self._task_templates_repo_dir()), ("usuário", user_dir)):
                if not directory.is_dir():
                    continue
                for path in sorted(directory.glob("*.json")):
                    try:
                        label = load_task_template(path).name or path.stem
                    except ValueError:
                        label = path.stem
                    entries.append((label, str(path), origin))
            for label, path, origin in entries:
                combo.addItem(f"{label} ({origin})", path)
            target = select_path
            if target is None:
                last_name = str(self._settings.value("workflow/template_name", "") or "")
                for label, path, _origin in entries:
                    if label == last_name:
                        target = path
                        break
            if target is not None:
                idx = combo.findData(target)
                if idx >= 0:
                    combo.setCurrentIndex(idx)
        finally:
            combo.blockSignals(False)
        self._on_template_selection_changed()

    @Slot(int)
    def _on_template_selection_changed(self, _index: int = 0) -> None:
        if not hasattr(self, "workflow_template_delete_btn"):
            return
        data = self.workflow_template_combo.currentData()
        is_user = False
        if data:
            try:
                is_user = Path(str(data)).resolve().parent == self._task_templates_user_dir().resolve()
            except OSError:
                is_user = False
        self.workflow_template_delete_btn.setEnabled(bool(data) and is_user)
        self.workflow_template_apply_btn.setEnabled(bool(data))

    @Slot()
    def _on_apply_task_template(self) -> None:
        data = self.workflow_template_combo.currentData() if hasattr(self, "workflow_template_combo") else None
        if not data:
            self.statusBar().showMessage("Selecione um modelo de tarefa para aplicar.", 6000)
            return
        try:
            template = load_task_template(str(data))
        except ValueError as exc:
            self.statusBar().showMessage(f"Modelo inválido: {exc}", 8000)
            return
        problems = template.problems(self.profiles_dir)
        current = self._current_task_record()
        diffs: list[str] = []

        def _diff(label: str, before: str, after: str) -> None:
            if after and str(before or "") != str(after):
                diffs.append(f"• {label}: {before or '—'} → {after}")

        _diff("ID do lote/peça", current.task_id, template.task.task_id)
        _diff("Executante", current.operator, template.task.operator)
        _diff("Revisor", current.reviewer, template.task.reviewer)
        _diff("Supervisor", current.supervisor, template.task.supervisor)
        if template.profile_file:
            _diff("Perfil", self._current_profile_file() or "", template.profile_file)
        spec = template.workpiece_spec()
        if spec is not None:
            try:
                current_summary = self._panel_workpiece().summary_pt()
            except Exception:
                current_summary = ""
            _diff("Peça", current_summary, spec.summary_pt())
        preset_key = str(template.scaling.get("preset") or "")
        if preset_key:
            _diff(
                "Preset de escalonamento",
                str(self.geom_preset_combo.currentText()),
                SCALING_PRESET_LABELS_PT.get(preset_key, preset_key),
            )
        text = f"Aplicar o modelo “{template.name or Path(str(data)).stem}”?\n\n"
        text += "\n".join(diffs) if diffs else "Nenhuma diferença em relação ao estado atual."
        if template.notes:
            text += f"\n\nObservação do modelo: {template.notes}"
        if problems:
            text += "\n\n⚠ Problemas (o restante será aplicado):\n" + "\n".join(f"• {p}" for p in problems)
        answer = QMessageBox.question(
            self,
            "Aplicar modelo de tarefa",
            text,
            QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
            QMessageBox.StandardButton.No,
        )
        if answer != QMessageBox.StandardButton.Yes:
            return
        # 1) Perfil (se existir nesta instalação).
        if template.profile_file and (self.profiles_dir / Path(template.profile_file).name).is_file():
            self._activate_catalog_profile(template.profile_file)
        # 2) Peça sobre o painel (depois do perfil, que recarrega a geometria dele).
        if spec is not None:
            self._loading_geometry = True
            try:
                self._set_material(spec.material_liga)
                idx = self.geom_type_combo.findData(spec.geometria)
                self.geom_type_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self.geom_diam_spin.setValue(float(spec.diametro_mm or 0.0))
                self.geom_diam_int_spin.setValue(float(spec.diametro_interno_mm or 0.0))
                self.geom_len_spin.setValue(float(spec.comprimento_mm or 0.0))
                self.geom_width_spin.setValue(float(spec.largura_mm or 0.0))
                self.geom_height_spin.setValue(float(spec.altura_mm or 0.0))
                self.geom_volume_spin.setValue(float(spec.volume_mm3 or 0.0))
                self.geom_thick_spin.setValue(float(spec.espessura_secao_mm or 0.0))
                self.geom_density_spin.setValue(float(spec.densidade_kg_m3 or 7850.0))
                self.geom_mass_spin.setValue(float(spec.massa_kg) if spec.massa_override else 0.0)
            finally:
                self._loading_geometry = False
        # 3) Escalonamento: preset e sobrescritas do modelo.
        if template.scaling:
            self.geom_scale_check.blockSignals(True)
            try:
                self.geom_scale_check.setChecked(True)
            finally:
                self.geom_scale_check.blockSignals(False)
            if preset_key:
                idx = self.geom_preset_combo.findData(preset_key)
                if idx >= 0:
                    self.geom_preset_combo.setCurrentIndex(idx)
            for spin, key in (
                (self.geom_soak_base_spin, "soak_base_min"),
                (self.geom_soak_per_mm_spin, "soak_min_per_mm"),
                (self.geom_soak_per_in_spin, "soak_min_per_in"),
                (self.geom_delay_per_in_spin, "soak_delay_per_in_min"),
                (self.geom_ramp_cap_spin, "ramp_cap_base_c_h"),
                (self.geom_cooling_cap_spin, "cooling_cap_base_c_h"),
            ):
                if key in template.scaling:
                    try:
                        spin.setValue(float(template.scaling[key]))
                    except (TypeError, ValueError):
                        pass
        # 4) Identificação/responsáveis (carimba a origem no registro).
        record = TaskRecord(**template.task.to_dict())
        record.source = f"modelo:{template.name or Path(str(data)).stem}"
        self._apply_task_record(record)
        self._settings.setValue("workflow/template_name", template.name)
        self._update_geometry_preview()
        self.statusBar().showMessage(
            f"Modelo “{template.name}” aplicado — revise ID, peça e perfil antes de continuar."
            + (f" ({len(problems)} problema(s) listados no diálogo.)" if problems else ""),
            10000,
        )

    @Slot()
    def _on_save_task_template(self) -> None:
        name, ok = QInputDialog.getText(self, "Salvar modelo de tarefa", "Nome do modelo:")
        if not ok or not name.strip():
            return
        slug = "".join(ch if ch.isalnum() else "-" for ch in name.strip().lower()).strip("-")
        while "--" in slug:
            slug = slug.replace("--", "-")
        target = self._task_templates_user_dir() / f"{slug or 'modelo'}.json"
        if target.exists() and not self._confirm(
            "Sobrescrever modelo",
            f"Já existe um modelo em {target.name}. Sobrescrever com o estado atual?",
        ):
            return
        try:
            workpiece = self._panel_workpiece().to_dict()
        except Exception:
            workpiece = None
        scaling = {
            "preset": str(self.geom_preset_combo.currentData() or "personalizado"),
            "soak_base_min": float(self.geom_soak_base_spin.value()),
            "soak_min_per_mm": float(self.geom_soak_per_mm_spin.value()),
            "soak_min_per_in": float(self.geom_soak_per_in_spin.value()),
            "soak_delay_per_in_min": float(self.geom_delay_per_in_spin.value()),
            "ramp_cap_base_c_h": float(self.geom_ramp_cap_spin.value()),
            "cooling_cap_base_c_h": float(self.geom_cooling_cap_spin.value()),
        }
        template = TaskTemplate(
            name=name.strip(),
            task=self._current_task_record(),
            profile_file=self._current_profile_file() or "",
            workpiece=workpiece,
            scaling=scaling,
        )
        try:
            save_task_template(template, target)
        except OSError as exc:
            self.statusBar().showMessage(f"Falha ao salvar o modelo: {exc}", 8000)
            return
        self._settings.setValue("workflow/template_name", template.name)
        self._refresh_task_template_combo(select_path=str(target))
        self.statusBar().showMessage(f"Modelo “{template.name}” salvo em {target.name}.", 8000)

    @Slot()
    def _on_delete_task_template(self) -> None:
        data = self.workflow_template_combo.currentData() if hasattr(self, "workflow_template_combo") else None
        if not data:
            return
        target = Path(str(data))
        try:
            is_user = target.resolve().parent == self._task_templates_user_dir().resolve()
        except OSError:
            is_user = False
        if not is_user:
            self.statusBar().showMessage("Só modelos do usuário podem ser excluídos.", 6000)
            return
        if not self._confirm("Excluir modelo", f"Excluir o arquivo {target.name}?"):
            return
        try:
            target.unlink()
        except OSError as exc:
            self.statusBar().showMessage(f"Falha ao excluir o modelo: {exc}", 8000)
            return
        self._refresh_task_template_combo()
        self.statusBar().showMessage(f"Modelo {target.name} excluído.", 6000)

    def _refresh_task_warning(self) -> None:
        if not hasattr(self, "workflow_task_warning_label"):
            return
        warnings = self._current_task_record().warnings_pt()
        if warnings:
            shown = warnings[:2]
            suffix = f" (+{len(warnings) - 2})" if len(warnings) > 2 else ""
            self.workflow_task_warning_label.setText(
                "⚠ Identificação incompleta: " + "; ".join(shown) + suffix
            )
            self.workflow_task_warning_label.setVisible(True)
        else:
            self.workflow_task_warning_label.setVisible(False)

    def _refresh_telemetry_task_chip(self) -> None:
        if not hasattr(self, "telem_task_label"):
            return
        record = self._current_task_record()
        bits = []
        if record.task_id:
            bits.append(f"Tarefa {record.task_id}")
        if record.operator:
            bits.append(f"executante: {record.operator}")
        bits.append("sem ID de lote/peça — rastreabilidade incompleta" if not record.task_id else "")
        text = " · ".join(bit for bit in bits if bit)
        self.telem_task_label.setText(text or "Tarefa sem identificação")
        self.telem_task_label.setStyleSheet(
            "color: #ffd43b; font-size: 11px; font-weight: bold;"
            if not record.task_id
            else "color: #b6c6d8; font-size: 11px;"
        )

    def _restore_workflow_draft(self) -> None:
        if not hasattr(self, "workflow_task_edit"):
            return
        self._apply_task_record(
            TaskRecord(
                task_id=str(self._settings.value("workflow/task_id", "") or ""),
                operator=str(self._settings.value("workflow/operator", "") or ""),
                reviewer=str(self._settings.value("workflow/reviewer", "") or ""),
                supervisor=str(self._settings.value("workflow/supervisor", "") or ""),
                source=str(self._settings.value("workflow/task_source", "manual") or "manual"),
            )
        )
        self._refresh_task_template_combo()
        try:
            step = int(self._settings.value("workflow/step", 0) or 0)
        except (TypeError, ValueError):
            step = 0
        step = max(0, min(step, len(WORKFLOW_STEPS) - 1))
        if step > 0 and self._workflow_step_unlocked(step):
            self._set_workflow_step(step, force=True)
        else:
            self._workflow_step = 0
            self._refresh_workflow_ui()

    def _refresh_workflow_ui(self) -> None:
        self._refresh_task_warning()
        self._refresh_telemetry_task_chip()
        if not hasattr(self, "workflow_stepper"):
            return
        current = int(getattr(self, "_workflow_step", 0))
        active = self._workflow_active()
        unlocked = {i for i in range(len(WORKFLOW_STEPS)) if self._workflow_step_unlocked(i)}
        ready = {3} if self._workflow_register_ready() and current < 3 else set()
        self.workflow_stepper.set_state(current, unlocked, ready)
        self.workflow_back_btn.setEnabled(current > 0 and not active)
        labels_next = (
            "Continuar: Conferir ›",
            "Continuar: Executar ›",
            "Registrar ciclo ›",
            "Nova tarefa",
        )
        self.workflow_next_btn.setText(labels_next[min(current, 3)])
        if current == 2:
            self.workflow_next_btn.setEnabled(self._workflow_register_ready())
            self.workflow_next_btn.setToolTip(
                "Gerar a ficha/relatório do ciclo." if self._workflow_register_ready()
                else "Disponível quando o ciclo for concluído (DONE)."
            )
        else:
            self.workflow_next_btn.setEnabled(not active)
        if active:
            status = "Ciclo em andamento — acompanhe a telemetria; preparação fica bloqueada."
        elif current == 0:
            status = "Informe liga/geometria, selecione o perfil e avance para conferir."
        elif current == 1:
            status = "Confira curva, escalonamento e alertas; checklist de cementação continua obrigatório no Iniciar."
        elif current == 2:
            status = (
                "Ciclo concluído — avance para registrar os documentos."
                if self._workflow_register_ready()
                else "Conecte o backend (simulador/serial) e clique em Iniciar."
            )
        else:
            status = "Gere a ficha/relatório em Documentos do ciclo; depois inicie uma nova tarefa."
        self.workflow_status_label.setText(status)

    def _on_preflight_changed(self, _checked: bool = False) -> None:
        self._refresh_contextual_ui()

    def _on_context_action_clicked(self) -> None:
        action = getattr(self, "_context_action", "")
        if action == "config":
            self._show_view("config")
        elif action == "telemetry":
            self._show_view("telemetry")
        elif action in ("preflight", "overview", "documents"):
            self._show_view("overview")
            if action == "preflight":
                self.section_carburizing.set_expanded(True)
                self.overview_page.ensureWidgetVisible(self.section_carburizing)
            elif action == "documents":
                self.section_documents.set_expanded(True)
                self.overview_page.ensureWidgetVisible(self.section_documents)

    def _refresh_contextual_ui(self) -> None:
        """Atualiza o cartão de contexto à esquerda e a visibilidade contextual."""
        if not hasattr(self, "context_card"):
            return
        state = getattr(self, "_current_state", FurnaceState.IDLE.value)
        connected = bool(getattr(self, "_connected", False))
        active_states = (
            FurnaceState.RAMP.value,
            FurnaceState.SOAK.value,
            FurnaceState.COOL.value,
            FurnaceState.HOLD.value,
        )
        active = state in active_states
        profile = self.current_profile() if hasattr(self, "profile_combo") else None
        is_carb = bool(
            profile is not None and (profile.is_carburizing or profile.carburizing is not None)
        )
        if hasattr(self, "section_carburizing"):
            self.section_carburizing.setVisible(is_carb)

        text = ""
        tone = "muted"
        action = ""
        action_label = ""
        if state == FurnaceState.FAULT.value:
            text = (
                "Falha ativa — saída forçada em 0 %. Verifique o forno, elimine a causa e "
                "use 'Resetar falha' (confirmação manual)."
            )
            tone = "danger"
        elif active:
            name = profile.name if profile is not None else "perfil"
            seg_txt = ""
            sample = getattr(self, "_last_sample", None)
            if sample is not None and sample.state in active_states:
                seg_txt = f" • segmento {sample.seg_idx + 1}"
            text = (
                f"Ciclo ativo ({STATE_LABELS_PT.get(state, state)}): {name}{seg_txt}. "
                "Acompanhe a telemetria e os sinalizadores."
            )
            tone = "active"
            action = "telemetry"
            action_label = "Ver telemetria"
        elif self.manual_check.isChecked():
            text = (
                f"Override manual ativo — duty {self.manual_spin.value():.1f} % "
                "(somente em IDLE; use com supervisão)."
            )
            tone = "warning"
            action = "config"
            action_label = "Ajustar"
        elif state == FurnaceState.DONE.value:
            done_name = getattr(self, "_completed_profile_name", "") or (
                profile.name if profile is not None else "ciclo"
            )
            text = (
                f"Ciclo concluído (DONE): {done_name}. Telemetria registrada; inicie um novo "
                "ciclo ou gere o relatório de rampas."
            )
            tone = "ok"
            action = "documents"
            action_label = "Abrir documentos"
        elif not connected:
            text = "Desconectado — configure o hardware/backend e clique em Conectar."
            tone = "warning"
            action = "config"
            action_label = "Configurar conexão"
        elif is_carb:
            total = len(getattr(self, "_preflight_checks", []))
            checked = sum(1 for cb in getattr(self, "_preflight_checks", []) if cb.isChecked())
            seal = bool(getattr(self, "carb_seal_ack_check", None) and self.carb_seal_ack_check.isChecked())
            if total == 0:
                text = "Perfil de cementação selecionado — revise o pré-voo antes de iniciar."
                tone = "warning"
            elif checked == total and seal:
                text = (
                    f"Pré-voo de cementação completo ({checked}/{total} itens + vedação). "
                    "Pronto para iniciar."
                )
                tone = "ok"
            else:
                seal_txt = "vedação ok" if seal else "vedação pendente"
                text = f"Pré-voo de cementação: {checked}/{total} itens • {seal_txt}."
                tone = "warning" if checked or seal else "muted"
            action = "preflight"
            action_label = "Abrir pré-voo"
        elif profile is None:
            text = "Selecione um perfil de tratamento para preparar o ciclo."
        else:
            text = f"Pronto para preparar/iniciar: {profile.name}."
            action = "overview"
            action_label = "Revisar preparação"

        colors = {
            "muted": "#9fb3c8",
            "active": "#5cb8ee",
            "warning": "#ffd43b",
            "ok": "#51cf66",
            "danger": "#ff6b6b",
        }
        self.context_label.setText(text)
        self.context_label.setStyleSheet(
            f"color: {colors.get(tone, colors['muted'])}; font-size: 11px;"
        )
        self._context_action = action
        self.context_action_btn.setText(action_label)
        self.context_action_btn.setVisible(bool(action_label))
        self._fit_context_label()

    def _refresh_view_controls(self) -> None:
        if not hasattr(self, "view_stack"):
            return
        telemetry_available = self._telemetry_context_available()
        self.telemetry_btn.setVisible(telemetry_available)
        idle_like = self._current_state in (
            FurnaceState.IDLE.value,
            FurnaceState.DONE.value,
        )
        self.editor_btn.setEnabled(idle_like)
        if self._current_view() == "telemetry" and not telemetry_available:
            self._show_view("overview")
        elif self._current_view() == "editor" and not idle_like:
            # Ciclo ativo: sai do editor para o contexto operacional.
            self._show_view("telemetry" if telemetry_available else "overview")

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
        self.worker.audioAlert.connect(self._on_audio_alert)
        self.worker.guardRaised.connect(self._on_guard_raised)
        self.worker.backendSignalSupport.connect(self._on_backend_signal_support)
        self.worker.signalChanged.connect(self._on_signal_changed)
        self.editor.profileSaved.connect(self._on_profile_saved)

    # ---- catálogo aberto / taxonomia ------------------------------------------
    def _get_open_catalog(self) -> OpenCatalog | None:
        if not getattr(self, "_open_catalog_loaded", False):
            self._open_catalog_loaded = True
            try:
                self._open_catalog_obj = default_catalog()
            except (CatalogError, OSError, ValueError):
                self._open_catalog_obj = None
        return self._open_catalog_obj

    def _catalog_profile_map(self) -> dict[str, Profile]:
        result: dict[str, Profile] = {}
        for item in getattr(self, "_profile_catalog", []):
            filename = str(item.get("filename") or "")
            profile = item.get("profile")
            if not filename or not isinstance(profile, Profile):
                continue
            if not self._profile_entry_is_visible(item):
                continue
            result[filename] = profile
        return result

    def _all_profile_map(self) -> dict[str, Profile]:
        """Todos os perfis carregados (o editor não depende da visibilidade)."""
        result: dict[str, Profile] = {}
        for item in getattr(self, "_profile_catalog", []):
            profile = item.get("profile")
            if not isinstance(profile, Profile):
                continue
            filename = str(item.get("filename") or "")
            key = filename or f"restored:{item.get('name') or profile.name}"
            result[key] = profile
        return result

    def _current_profile_file(self) -> str | None:
        if not hasattr(self, "profile_combo"):
            return None
        data = self.profile_combo.currentData()
        if isinstance(data, Path):
            return data.name
        if isinstance(data, Profile):
            for item in getattr(self, "_profile_catalog", []):
                if item.get("name") == data.name and item.get("filename"):
                    return str(item["filename"])
        return None

    def _current_hardware_t_max_c(self) -> float | None:
        if not hasattr(self, "hardware_profile_combo"):
            return None
        try:
            prof = self._current_driver_profile()
            if prof is None:
                return None
            role = self._selected_role() if hasattr(self, "hardware_role_combo") else None
            caps = prof.capabilities(role=role)
            return float(caps.range_max_c)
        except Exception:
            return None

    def _current_piece_state(self) -> PieceState:
        material = self._current_material() if hasattr(self, "geom_material_combo") else None
        t_max = self._current_hardware_t_max_c()
        spec = None
        try:
            spec = self._panel_workpiece()
        except Exception:
            spec = None
        if spec is None:
            return PieceState(t_max_c=t_max, material_liga=material)
        return PieceState.from_workpiece(spec, t_max_c=t_max)

    def _sync_guided_selector_to_profile(self, profile_file: str) -> None:
        """Posiciona o seletor guiado no caminho do perfil atualmente carregado."""
        if not hasattr(self, "guided_profile_selector"):
            return
        catalog = self._get_open_catalog()
        self.guided_profile_selector.set_catalog(
            catalog,
            self._catalog_profile_map(),
            self._current_piece_state(),
            selected_profile_file=profile_file,
            exclude_profile_files=self._hidden_profile_keys(),
            hidden_count=self._hidden_profile_count(),
        )

    def _refresh_catalog_ui(self, *, rebuild: bool = True) -> None:
        """Atualiza seletor guiado e árvore com o estado atual da peça/hardware."""
        catalog = self._get_open_catalog()
        profiles = self._catalog_profile_map()
        piece = self._current_piece_state()
        selected_file = self._current_profile_file()
        hidden_keys = self._hidden_profile_keys()
        hidden_count = len(hidden_keys)
        if hasattr(self, "guided_profile_selector"):
            if rebuild:
                self.guided_profile_selector.set_catalog(
                    catalog,
                    profiles,
                    piece,
                    selected_profile_file=selected_file,
                    exclude_profile_files=hidden_keys,
                    hidden_count=hidden_count,
                )
            else:
                self.guided_profile_selector.update_piece(profiles, piece)
        if hasattr(self, "catalog_tree"):
            if rebuild:
                tree = (
                    build_taxonomy_tree(
                        catalog,
                        profiles,
                        piece=piece,
                        selected_profile_file=selected_file,
                        exclude_profile_files=hidden_keys,
                        include_empty=(hidden_count == 0),
                    )
                    if catalog is not None
                    else None
                )
                self.catalog_tree.set_tree(
                    tree,
                    profiles=profiles,
                    selected_profile_file=selected_file,
                    hidden_count=hidden_count,
                )
            else:
                self.catalog_tree.update_compatibility(profiles, piece)
        if hasattr(self, "overview_provenance_badge"):
            self._render_overview_material(
                self.current_profile() if hasattr(self, "profile_combo") else None
            )

    def _refresh_catalog_piece_state(self) -> None:
        """Atualiza apenas a compatibilidade sinalizada (sem reconstruir a árvore)."""
        if not hasattr(self, "catalog_tree") or not hasattr(self, "guided_profile_selector"):
            return
        if self._get_open_catalog() is None:
            return
        profiles = self._catalog_profile_map()
        piece = self._current_piece_state()
        self.guided_profile_selector.update_piece(profiles, piece)
        self.catalog_tree.update_compatibility(profiles, piece)
        if hasattr(self, "overview_provenance_badge"):
            self._render_overview_material(
                self.current_profile() if hasattr(self, "profile_combo") else None
            )

    def _catalog_item_for(
        self, profile_file: str = "", profile_name: str = ""
    ) -> dict[str, Any] | None:
        for item in getattr(self, "_profile_catalog", []):
            if profile_file and str(item.get("filename") or "") == profile_file:
                return item
        if profile_name:
            for item in getattr(self, "_profile_catalog", []):
                if str(item.get("name") or "") == profile_name:
                    return item
        return None

    def _activate_catalog_profile(
        self,
        profile_file: str,
        profile_name: str = "",
        *,
        enable_scaling: bool = False,
    ) -> bool:
        """Carrega um perfil do catálogo/árvore no seletor principal.

        ``enable_scaling=True`` é usado pelo botão "Aplicar ao perfil e
        escalonamento" e pelo atalho equivalente da árvore; o duplo clique usa
        o carregamento normal do perfil.
        """
        item = self._catalog_item_for(profile_file, profile_name)
        if item is None or not isinstance(item.get("profile"), Profile):
            self.statusBar().showMessage(
                f"Perfil do catálogo não encontrado: {profile_file or profile_name}", 6000
            )
            return False
        if not self._profile_entry_is_visible(item):
            self.statusBar().showMessage(
                "Perfil oculto na lista principal — use Gerenciar perfis… para exibi-lo.",
                6000,
            )
            return False
        catalog = self._get_open_catalog()
        entry = None
        if catalog is not None:
            entry = catalog.entry_for_profile_file(profile_file)
            if entry is None and profile_name:
                entry = catalog.entry_for_profile_name(profile_name)
        material = catalog.material(entry.material_id) if (catalog and entry) else None
        if material is not None:
            self._loading_geometry = True
            try:
                self._set_material(material.id)
                if abs(float(self.geom_density_spin.value()) - material.nominal_density_kg_m3) > 0.5:
                    self.geom_density_spin.setValue(float(material.nominal_density_kg_m3))
                self._sync_material_buttons()
            finally:
                self._loading_geometry = False
        method = self._profile_selection_method()
        if method != "all" and not self._profile_matches_material(
            item["profile"], self._current_material()
        ):
            # Mantém o fallback disponível e garante que o perfil escolhido
            # apareça no combo mesmo fora do filtro atual.
            self._loading_geometry = True
            try:
                self.profile_method_all_radio.setChecked(True)
            finally:
                self._loading_geometry = False
        self._populate_profile_combo(select_name=str(item["name"]), keep_current=False)
        target_index = -1
        target_path = item.get("data")
        target_name = str(item["name"])
        for idx in range(self.profile_combo.count()):
            data = self.profile_combo.itemData(idx)
            if isinstance(data, Profile) and data.name == target_name:
                target_index = idx
                break
            if isinstance(data, Path) and target_path is not None and data == target_path:
                target_index = idx
                break
        if target_index < 0 and self._profile_selection_method() != "all":
            self._loading_geometry = True
            try:
                self.profile_method_all_radio.setChecked(True)
            finally:
                self._loading_geometry = False
            self._populate_profile_combo(select_name=target_name, keep_current=False)
            for idx in range(self.profile_combo.count()):
                data = self.profile_combo.itemData(idx)
                if isinstance(data, Profile) and data.name == target_name:
                    target_index = idx
                    break
                if isinstance(data, Path) and target_path is not None and data == target_path:
                    target_index = idx
                    break
        if target_index < 0:
            self.statusBar().showMessage(
                f"Perfil do catálogo não está disponível no seletor: {target_name}", 6000
            )
            return False
        self.profile_combo.setCurrentIndex(target_index)
        self._on_profile_selected(target_index)
        selected = self.current_profile()
        if enable_scaling:
            self._loading_geometry = True
            try:
                if not self.geom_scale_check.isChecked():
                    self.geom_scale_check.setChecked(True)
            finally:
                self._loading_geometry = False
            self._update_geometry_preview(selected)
        if selected is not None:
            self.statusBar().showMessage(
                f"Perfil do catálogo carregado: {selected.name}"
                + (" (escalonamento ativo)" if enable_scaling else ""),
                5000,
            )
        return True

    @Slot(str, str)
    def _on_guided_apply_requested(self, profile_file: str, profile_name: str) -> None:
        self._activate_catalog_profile(profile_file, profile_name, enable_scaling=True)

    @Slot(str, str)
    def _on_tree_profile_activated(self, profile_file: str, profile_name: str) -> None:
        self._activate_catalog_profile(profile_file, profile_name, enable_scaling=False)

    @Slot(str, str)
    def _on_tree_apply_requested(self, profile_file: str, profile_name: str) -> None:
        self._activate_catalog_profile(profile_file, profile_name, enable_scaling=True)

    @Slot(str, str)
    def _on_tree_open_editor_requested(self, profile_file: str, profile_name: str) -> None:
        if self._activate_catalog_profile(profile_file, profile_name, enable_scaling=False):
            self._on_edit_selected_profile()

    @Slot(str)
    def _on_tree_material_activated(self, material_id: str) -> None:
        # Reaproveita o atalho de liga já existente (mesmo modelo de aplicação).
        self._on_material_shortcut(str(material_id))
        catalog = self._get_open_catalog()
        material = catalog.resolve_material(material_id) if catalog is not None else None
        if material is not None:
            self.statusBar().showMessage(
                f"Liga do catálogo: {material.id} — {material.provenance_badge_pt}", 5000
            )

    # ---- visibilidade/favoritos da lista principal ---------------------------
    @staticmethod
    def _profile_list_key(item: dict[str, Any]) -> str:
        return profile_list_key(
            str(item.get("filename") or ""),
            str(item.get("name") or ""),
        )

    def _profile_entry_is_visible(self, item: dict[str, Any]) -> bool:
        return self.profile_list_prefs.is_visible(self._profile_list_key(item))

    @staticmethod
    def _material_list_key(material_id: str) -> str:
        return material_list_key(material_id)

    def _material_has_profile(self, material_id: str) -> bool:
        """Indica se o material do catálogo já tem algum perfil carregado."""
        wanted = normalize_material_key(material_id)
        if not wanted:
            return False
        for key in self._material_profiles:
            if normalize_material_key(key) == wanted:
                return True
        catalog = self._get_open_catalog()
        return bool(catalog is not None and catalog.entries_for(material_id=material_id))

    def _material_entry_is_visible(self, material_id: str) -> bool:
        """Materiais sem perfil ficam ocultos por padrão até serem marcados."""
        return self.profile_list_prefs.is_visible(
            self._material_list_key(material_id),
            default_hidden=True,
        )

    def _hidden_profile_keys(self) -> set[str]:
        return {
            self._profile_list_key(item)
            for item in getattr(self, "_profile_catalog", [])
            if not self._profile_entry_is_visible(item)
        }

    def _hidden_profile_count(self) -> int:
        return sum(
            1 for item in getattr(self, "_profile_catalog", [])
            if not self._profile_entry_is_visible(item)
        )

    def _persist_profile_list_preferences(self) -> bool:
        try:
            self.profile_list_prefs.save(self.profile_list_prefs_path)
            return True
        except OSError as exc:
            self.statusBar().showMessage(f"Não foi possível salvar preferências de perfis: {exc}", 8000)
            return False

    def _update_profile_visibility_ui(self) -> None:
        total = len(getattr(self, "_profile_catalog", []))
        hidden = self._hidden_profile_count()
        if hasattr(self, "profile_hidden_label"):
            self.profile_hidden_label.setText(
                f"{hidden} perfil(is) oculto(s) — Gerenciar perfis…" if hidden else ""
            )
            self.profile_hidden_label.setVisible(bool(hidden))
            self.profile_hidden_label.setToolTip(
                "Perfis ocultos continuam salvos em profiles/ e no catálogo; "
                "use Gerenciar perfis… para exibi-los novamente."
                if hidden else ""
            )
        if hasattr(self, "profile_visibility_label"):
            if total:
                text = f"{total - hidden} de {total} perfil(is) visível(is) na lista principal"
                if hidden:
                    text += f" · {hidden} oculto(s) — use Gerenciar perfis…"
                self.profile_visibility_label.setText(text + ".")
            else:
                self.profile_visibility_label.setText("")

    def _profile_manager_entries(self) -> list[ProfileManagerEntry]:
        catalog = self._get_open_catalog()
        family_order = {key: idx for idx, key in enumerate(MATERIAL_FAMILY_ORDER)}
        app_order = {key: idx for idx, key in enumerate(MATERIAL_APPLICATION_ORDER)}
        entries: list[ProfileManagerEntry] = []
        for item in getattr(self, "_profile_catalog", []):
            profile = item.get("profile")
            if not isinstance(profile, Profile):
                continue
            filename = str(item.get("filename") or "")
            material_text = ""
            if getattr(profile, "workpiece", None) is not None:
                material_text = str(profile.workpiece.material_liga or "").strip()
            if not material_text:
                material_text = str(profile.material or "").strip()
            material = catalog.resolve_material(material_text) if (catalog and material_text) else None
            if material is not None:
                family_key = material.material_family
                family_label = material.material_family_label_pt
                app_key = material_application_key(material.id)
                app_label = material_application_label(material.id)
                display_material = material.canonical_name
            else:
                family_key = material_family_key(material_text)
                family_label = material_family_label(material_text)
                app_key = material_application_key(material_text)
                app_label = material_application_label(material_text)
                display_material = material_text or "—"
            source = "Local / repositório"
            if not filename:
                source = "Restaurado (memória)"
            elif catalog is not None:
                entry = catalog.entry_for_profile_file(filename) or catalog.entry_for_profile_name(profile.name)
                if entry is not None:
                    source = f"Catálogo aberto {entry.catalog_version}"
            entries.append(
                ProfileManagerEntry(
                    key=self._profile_list_key(item),
                    name=str(item.get("name") or profile.name),
                    material=display_material,
                    family=family_label,
                    application=app_label,
                    source=source,
                    filename=filename,
                    family_order=family_order.get(family_key, 99),
                    application_order=app_order.get(app_key, 99),
                )
            )
        if catalog is not None:
            for material in catalog.materials:
                if self._material_has_profile(material.id):
                    continue
                app_key = material_application_key(material.id)
                entries.append(
                    ProfileManagerEntry(
                        key=self._material_list_key(material.id),
                        name=material.canonical_name,
                        material=material.canonical_name,
                        family=material.material_family_label_pt,
                        application=material_application_label(material.id),
                        source=(
                            f"Catálogo aberto {catalog.catalog_version} · sem perfil de forno"
                        ),
                        filename="",
                        family_order=family_order.get(material.material_family, 99),
                        application_order=app_order.get(app_key, 99),
                        default_hidden=True,
                    )
                )
        return entries

    def _create_profile_manager_dialog(self) -> ProfileManagerDialog:
        return ProfileManagerDialog(
            self._profile_manager_entries(),
            self.profile_list_prefs,
            self,
        )

    def _apply_profile_manager_dialog(self, dialog: ProfileManagerDialog) -> None:
        self.profile_list_prefs = dialog.preferences()
        self._persist_profile_list_preferences()
        self._refresh_profile_visibility()

    @Slot()
    def _open_profile_manager(self) -> None:
        if self._current_state not in (FurnaceState.IDLE.value, FurnaceState.DONE.value):
            self.statusBar().showMessage(
                "Gerencie os perfis somente com o forno ocioso ou após o ciclo.", 6000
            )
            return
        dialog = self._create_profile_manager_dialog()
        if dialog.exec() == QDialog.DialogCode.Accepted:
            self._apply_profile_manager_dialog(dialog)

    def _refresh_profile_visibility(self, *, select_name: str | None = None) -> None:
        self._update_profile_visibility_ui()
        self._update_material_options(self._material_profiles)
        self._populate_profile_combo(
            select_name=select_name,
            keep_current=select_name is None,
        )
        self._on_profile_selected(self.profile_combo.currentIndex())
        self._refresh_catalog_ui(rebuild=True)

    @Slot()
    def _on_new_profile_for_material(self) -> None:
        if self._current_state not in (FurnaceState.IDLE.value, FurnaceState.DONE.value):
            self.statusBar().showMessage(
                "Crie ou edite perfis somente com o forno ocioso ou após o ciclo.", 6000
            )
            return
        material = self._current_material() if hasattr(self, "geom_material_combo") else "SAE 4140"
        self.editor.new_profile_for_material(material)
        self._show_view("editor")
        self.statusBar().showMessage(
            f"Novo perfil em branco para o material {material} — adicione os segmentos e valide.",
            6000,
        )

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
        material_map: dict[str, list[str]] = {}
        catalog: list[dict[str, Any]] = []
        try:
            files = self.profile_store.list_files()
            loaded_profiles: list[Profile] = []
            for path in files:
                try:
                    profile = self.profile_store.load(path)
                except ValueError:
                    continue
                loaded_profiles.append(profile)
                catalog.append({
                    "label": f"{profile.name}  ({path.name})",
                    "data": path,
                    "profile": profile,
                    "name": profile.name,
                    "filename": path.name,
                })
                self._collect_profile_materials(profile, material_map)
            # Reinsere perfil restaurado, se houver e não estiver no diretório
            restored = getattr(self, "_restored_profile", None)
            if restored is not None:
                names = [p.name for p in loaded_profiles]
                if restored.name not in names:
                    catalog.append({
                        "label": f"{restored.name}  (restaurado)",
                        "data": restored,
                        "profile": restored,
                        "name": restored.name,
                        "filename": "",
                    })
                self._collect_profile_materials(restored, material_map)
            self._profile_catalog = catalog
            if hasattr(self, "editor"):
                self.editor.set_catalog(self._get_open_catalog(), self._all_profile_map())
            self._update_material_options(material_map)
            self._update_profile_visibility_ui()
            self._populate_profile_combo(select_name=select_name)
        finally:
            self._just_loaded = False
        self._on_profile_selected(self.profile_combo.currentIndex())
        self._refresh_catalog_ui(rebuild=True)

    # ---- método de seleção de perfil (todos / material / material+peça) -------
    def _profile_selection_method(self) -> str:
        if not hasattr(self, "profile_method_group"):
            return "all"
        for method, radio in (
            ("all", self.profile_method_all_radio),
            ("material", self.profile_method_material_radio),
            ("material_size", self.profile_method_size_radio),
        ):
            if radio.isChecked():
                return method
        return "all"

    def _profile_matches_material(self, profile: Profile, material: str) -> bool:
        wanted = normalize_material_key(material)
        if not wanted:
            return True
        keys = self._material_key_from_profile(profile)
        return any(normalize_material_key(key) == wanted for key in keys)

    def _piece_size_short_text(self) -> str:
        """Descrição curta da peça atual para rótulos/prévia (sem levantar exceção)."""
        try:
            spec = self._panel_workpiece()
        except ValueError:
            return "peça inválida"
        gtype = str(self.geom_type_combo.currentData() or "cilindro_solido")
        label = GEOMETRY_LABELS_PT.get(gtype, gtype)
        dims: list[str] = []
        if spec.diametro_mm:
            dims.append(f"Ø{spec.diametro_mm:g}")
        if spec.comprimento_mm:
            dims.append(f"{spec.comprimento_mm:g} mm")
        size_txt = "×".join(dims) if dims else "dimensões atuais"
        return f"{label} {size_txt}, {spec.massa_efetiva_kg:.3f} kg, seção {spec.espessura_secao_efetiva_mm:.2f} mm"

    def _profile_size_score(self, profile: Profile) -> tuple[int, int, int]:
        """Prioridade na seleção por material + peça (maior = mais adequado)."""
        wp = profile.workpiece
        policy = profile.scaling_policy
        has_profile_piece = 1 if wp is not None else 0
        scaling_active = 1 if (policy is not None and policy.enabled) else 0
        geometry_match = 0
        if wp is not None:
            gtype = str(self.geom_type_combo.currentData() or "cilindro_solido")
            if wp.geometria == gtype:
                geometry_match = 1
        return (has_profile_piece, geometry_match, scaling_active)

    def _profile_selector_label(self, entry: dict[str, Any], method: str) -> str:
        label = str(entry["label"])
        if method != "material_size":
            return label
        profile: Profile = entry["profile"]
        notes: list[str] = []
        if profile.workpiece is not None:
            wp = profile.workpiece
            geom_label = GEOMETRY_LABELS_PT.get(wp.geometria, wp.geometria)
            dims = []
            if wp.diametro_mm:
                dims.append(f"Ø{wp.diametro_mm:g}")
            if wp.comprimento_mm:
                dims.append(f"{wp.comprimento_mm:g} mm")
            ref = f"ref. {geom_label} {'×'.join(dims)}" if dims else f"ref. {geom_label}"
            notes.append(ref)
        if profile.scaling_policy is not None and profile.scaling_policy.enabled:
            notes.append("escalonamento ativo")
        if not notes:
            notes.append("escala pela peça ao selecionar")
        return f"{label}  ·  {' · '.join(notes)}"

    def _populate_profile_combo(
        self,
        select_name: str | None = None,
        *,
        keep_current: bool = True,
    ) -> None:
        """Reconstrói o combo de perfis conforme visibilidade e método ativo."""
        if not hasattr(self, "profile_combo"):
            return
        method = self._profile_selection_method()
        material = self._current_material() if hasattr(self, "geom_material_combo") else "SAE_4140"
        all_entries = list(self._profile_catalog)
        visible_entries = [e for e in all_entries if self._profile_entry_is_visible(e)]

        def eligible(entry: dict[str, Any]) -> bool:
            if method not in ("material", "material_size"):
                return True
            return self._profile_matches_material(entry["profile"], material)

        eligible_all = [e for e in all_entries if eligible(e)]
        entries = [e for e in visible_entries if eligible(e)]
        if method == "material_size":
            entries.sort(key=lambda e: (-self._profile_size_score(e["profile"])[0],
                                     -self._profile_size_score(e["profile"])[1],
                                     -self._profile_size_score(e["profile"])[2],
                                     str(e["name"]).lower()))
        current_name = None
        if keep_current:
            current = self.current_profile() if hasattr(self, "profile_combo") else None
            if current is not None:
                current_name = current.name
        wanted = select_name or current_name

        favorites = [
            e for e in entries
            if self.profile_list_prefs.is_favorite(self._profile_list_key(e))
        ]
        regular = [
            e for e in entries
            if not self.profile_list_prefs.is_favorite(self._profile_list_key(e))
        ]

        self._populating_profiles = True
        self.profile_combo.blockSignals(True)
        try:
            self.profile_combo.clear()
            model = self.profile_combo.model()

            def add_header(text: str) -> None:
                self.profile_combo.addItem(text)
                idx = self.profile_combo.count() - 1
                item = model.item(idx) if model is not None and hasattr(model, "item") else None
                if item is not None:
                    item.setEnabled(False)
                    item.setSelectable(False)

            selected_index = -1
            first_entry_row = -1

            def add_entry(entry: dict[str, Any]) -> None:
                nonlocal selected_index, first_entry_row
                row = self.profile_combo.count()
                self.profile_combo.addItem(
                    self._profile_selector_label(entry, method), entry["data"]
                )
                if first_entry_row < 0:
                    first_entry_row = row
                if wanted and str(entry["name"]) == str(wanted):
                    selected_index = row

            if not entries:
                if all_entries and not visible_entries:
                    text = "Nenhum perfil visível — abra Gerenciar perfis…"
                elif eligible_all:
                    text = f"(nenhum perfil visível para a liga {material or '—'})"
                else:
                    text = f"(nenhum perfil para a liga {material or '—'})"
                self.profile_combo.addItem(text, None)
                if model is not None and hasattr(model, "item") and model.item(0) is not None:
                    model.item(0).setEnabled(False)
                    model.item(0).setSelectable(False)
                self.profile_combo.setCurrentIndex(-1)
            else:
                if favorites:
                    add_header("— ★ Favoritos —")
                    for entry in favorites:
                        add_entry(entry)
                    if regular:
                        add_header("— Demais perfis —")
                for entry in (regular if favorites else entries):
                    add_entry(entry)
                if selected_index < 0:
                    selected_index = first_entry_row if first_entry_row >= 0 else 0
                self.profile_combo.setCurrentIndex(selected_index)
        finally:
            self.profile_combo.blockSignals(False)
            self._populating_profiles = False

    def _profile_method_summary_html(self, profile: Profile | None) -> str:
        method = self._profile_selection_method()
        if method == "all":
            return ""
        material = self._current_material() if hasattr(self, "geom_material_combo") else "SAE_4140"
        if method == "material":
            count = sum(
                1 for item in self._profile_catalog
                if self._profile_matches_material(item["profile"], material)
                and self._profile_entry_is_visible(item)
            )
            hidden = sum(
                1 for item in self._profile_catalog
                if self._profile_matches_material(item["profile"], material)
                and not self._profile_entry_is_visible(item)
            )
            note = f" ({hidden} oculto(s) na lista principal)" if hidden else ""
            return (
                f"<span style='color:#7dd3fc;'>Seleção por material <b>{material}</b>: "
                f"{count} perfil(is) compatível(is){note}.</span>"
            )
        size_txt = self._piece_size_short_text()
        mark = "<b>escalonamento ativo</b>" if self.geom_scale_check.isChecked() else "escalonamento desligado"
        return (
            f"<span style='color:#7dd3fc;'>Seleção por material + tamanho da peça: "
            f"<b>{material}</b>, {size_txt} — {mark}.</span>"
        )

    def _apply_material_size_scaling(self) -> None:
        if not hasattr(self, "geom_scale_check"):
            return
        if not self.geom_scale_check.isChecked():
            self._loading_geometry = True
            try:
                self.geom_scale_check.setChecked(True)
            finally:
                self._loading_geometry = False
            self._update_geometry_preview()

    @Slot(bool)
    def _on_profile_method_changed(self, checked: bool = False) -> None:
        # O sinal toggled dispara duas vezes (radio desmarcado e marcado).
        if not checked or self._loading_geometry or self._populating_profiles:
            return
        if not hasattr(self, "profile_combo") or getattr(self, "_just_loaded", False):
            return
        self._populate_profile_combo(keep_current=True)
        self._on_profile_selected(self.profile_combo.currentIndex())

    def _refresh_profile_selection_for_piece(self) -> None:
        """Atualiza filtro/rótulos do combo quando liga ou dimensões mudam."""
        if not hasattr(self, "profile_method_group") or self._populating_profiles:
            return
        method = self._profile_selection_method()
        if method == "all":
            return
        material = self._current_material()
        current = self.current_profile()
        if current is not None and self._profile_matches_material(current, material):
            # Mantém a seleção; em material+peça apenas atualiza anotações/rótulos.
            self._populate_profile_combo(keep_current=True)
            self._render_profile_summary(current)
            return
        self._populate_profile_combo(keep_current=False)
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

    # ---- peça: geometria/massa, CAD e prévia escalonada ------------------------
    @staticmethod
    def _material_key_from_profile(profile: Profile) -> list[str]:
        """Ligas associadas a um perfil (peça CAD/manual e campo ``material``)."""
        keys: list[str] = []
        if profile.workpiece is not None and profile.workpiece.material_liga.strip():
            keys.append(profile.workpiece.material_liga.strip())
        if profile.material and profile.material.strip():
            spaced = profile.material.strip().replace(" ", "_")
            if spaced not in keys:
                keys.append(spaced)
        return keys

    def _collect_profile_materials(self, profile: Profile, material_map: dict[str, list[str]]) -> None:
        for key in self._material_key_from_profile(profile):
            names = material_map.setdefault(key, [])
            if profile.name not in names:
                names.append(profile.name)

    def _material_option_names(self) -> list[str]:
        current = self._current_material() if hasattr(self, "geom_material_combo") else ""
        names = set(self._material_profiles) | set(self._extra_materials) | {"SAE_4140"}
        # Materiais com perfil aparecem normalmente. Materiais do catálogo sem
        # perfil (65 ligas de alumínio e 2 vidros) ficam em "Ocultos" por padrão
        # e só entram no combo/atalhos quando o usuário os exibe em Gerenciar
        # perfis… — densidade/massa e avisos continuam vindo do catálogo.
        catalog = self._get_open_catalog()
        if catalog is not None:
            for material in catalog.materials:
                if (
                    self._material_has_profile(material.id)
                    or self._material_entry_is_visible(material.id)
                ):
                    names.add(material.id)
        if current:
            catalog_material = (
                catalog.resolve_material(current) if catalog is not None else None
            )
            if (
                catalog_material is None
                or self._material_has_profile(catalog_material.id)
                or self._material_entry_is_visible(catalog_material.id)
            ):
                names.add(current)
        return sorted(names)

    def _find_material_index(self, material: str) -> int:
        """Índice de uma liga selecionável (ignora cabeçalhos de aplicação)."""
        model = self.geom_material_combo.model()
        for idx in range(self.geom_material_combo.count()):
            if self.geom_material_combo.itemText(idx) != material:
                continue
            item = model.item(idx) if model is not None and hasattr(model, "item") else None
            if item is None or item.isEnabled():
                return idx
        return -1

    def _rebuild_material_options(self, current: str | None = None) -> None:
        """Reconstrói combo e atalhos agrupados por família ampla e aplicação."""
        if not hasattr(self, "geom_material_combo"):
            return
        text = (current if current is not None else self._current_material()).strip() or "SAE_4140"
        ordered = self._material_option_names()
        self._material_family_groups = group_materials_by_family_and_application(ordered)
        self._material_groups = group_materials_by_application(ordered)
        self.geom_material_combo.blockSignals(True)
        try:
            self.geom_material_combo.clear()
            model = self.geom_material_combo.model()
            for _family_key, family_label, app_groups in self._material_family_groups:
                self._add_disabled_combo_header(f"— {family_label} —", model)
                for _key, label, names in app_groups:
                    # Cabeçalho desabilitado separa os grupos no dropdown sem poder
                    # ser escolhido como se fosse um material.
                    self._add_disabled_combo_header(f"— {label} —", model)
                    for material in names:
                        self.geom_material_combo.addItem(material)
            idx = self._find_material_index(text)
            if idx >= 0:
                self.geom_material_combo.setCurrentIndex(idx)
            else:
                self.geom_material_combo.setCurrentText(text)
        finally:
            self.geom_material_combo.blockSignals(False)
        self._rebuild_material_buttons(ordered)

    def _add_disabled_combo_header(self, text: str, model: Any) -> None:
        combo = self.geom_material_combo
        combo.addItem(text)
        idx = combo.count() - 1
        item = model.item(idx) if model is not None and hasattr(model, "item") else None
        if item is not None:
            item.setEnabled(False)
            item.setSelectable(False)

    def _update_material_options(self, material_map: dict[str, list[str]]) -> None:
        """Recarrega as opções de liga e os botões atalho a partir dos perfis."""
        if not hasattr(self, "geom_material_combo"):
            return
        self._material_profiles = {k: list(v) for k, v in material_map.items()}
        current = self.geom_material_combo.currentText().strip() or "SAE_4140"
        self._rebuild_material_options(current)

    def _rebuild_material_buttons(self, materials: list[str]) -> None:
        if not hasattr(self, "geom_material_buttons_grid"):
            return
        layout = self.geom_material_buttons_grid
        while layout.count():
            item = layout.takeAt(0)
            widget = item.widget()
            if widget is not None:
                widget.deleteLater()
        self._material_buttons = []
        self._material_group_labels = []
        self._material_family_labels = []
        columns = 3
        row = 0
        if not self._material_family_groups:
            self._material_family_groups = group_materials_by_family_and_application(materials)
        for _family_key, family_label, app_groups in self._material_family_groups:
            family_header = QLabel(family_label)
            family_header.setStyleSheet(
                "color: #7dd3fc; font-size: 11px; font-weight: 800; padding-top: 6px;"
            )
            family_header.setToolTip(f"Família ampla: {family_label}")
            layout.addWidget(family_header, row, 0, 1, columns)
            self._material_family_labels.append(family_header)
            row += 1
            for _app_key, app_label, group_materials in app_groups:
                header = QLabel(app_label)
                header.setStyleSheet(
                    "color: #7f96ad; font-size: 11px; font-weight: 700; padding-top: 4px;"
                )
                header.setToolTip(f"Aplicação: {app_label}")
                layout.addWidget(header, row, 0, 1, columns)
                self._material_group_labels.append(header)
                row += 1
                for index, material in enumerate(group_materials):
                    btn = QPushButton(material)
                    btn.setCheckable(True)
                    btn.setMinimumWidth(0)
                    btn.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)
                    btn.setObjectName("materialShortcut")
                    profile_names = self._material_profiles.get(material) or []
                    tip = (
                        f"Selecionar o material {material}\n"
                        f"Família: {family_label}\nAplicação: {app_label}"
                    )
                    if profile_names:
                        tip += "\nPerfis: " + ", ".join(profile_names[:8])
                        if len(profile_names) > 8:
                            tip += f" (+{len(profile_names) - 8})"
                    else:
                        tip += (
                            "\nSem perfil cadastrado — use “Criar novo perfil para o material” "
                            "ou o editor para criar um perfil local."
                        )
                    btn.setToolTip(tip)
                    btn.clicked.connect(
                        lambda _checked=False, m=material: self._on_material_shortcut(m)
                    )
                    layout.addWidget(btn, row + index // columns, index % columns)
                    self._material_buttons.append(btn)
                if group_materials:
                    row += (len(group_materials) + columns - 1) // columns
        for col in range(columns):
            layout.setColumnStretch(col, 1)
        idle_like = self._current_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
        for btn in self._material_buttons:
            btn.setEnabled(idle_like)
        self._sync_material_buttons()

    def _sync_material_buttons(self, *_args: Any) -> None:
        if not hasattr(self, "geom_material_combo"):
            return
        current = normalize_material_key(self._current_material())
        for btn in getattr(self, "_material_buttons", []):
            try:
                btn.setChecked(normalize_material_key(btn.text()) == current)
            except RuntimeError:
                pass

    def _current_material(self) -> str:
        if hasattr(self, "geom_material_combo"):
            text = self.geom_material_combo.currentText().strip()
            if text:
                return text
        return "SAE_4140"

    def _set_material(self, material: str, *, add_if_missing: bool = True) -> None:
        if not hasattr(self, "geom_material_combo"):
            return
        text = (material or "SAE_4140").strip() or "SAE_4140"
        idx = self._find_material_index(text)
        if idx < 0 and add_if_missing:
            self._extra_materials.add(text)
            self._rebuild_material_options(text)
            return
        if idx >= 0:
            self.geom_material_combo.setCurrentIndex(idx)
        else:
            self.geom_material_combo.setCurrentText(text)
        self._sync_material_buttons()

    def _apply_known_material_density(self, material: str) -> None:
        density = known_material_density_kg_m3(material)
        if density is None:
            return
        if abs(float(self.geom_density_spin.value()) - density) > 0.5:
            self.geom_density_spin.setValue(float(density))
            self.statusBar().showMessage(
                f"Liga {material}: densidade ajustada para {density:g} kg/m³.", 4000
            )

    @Slot()
    def _on_material_editing_finished(self) -> None:
        if self._loading_geometry:
            return
        material = self._current_material()
        self._apply_known_material_density(material)
        self._sync_material_buttons()

    @Slot(int)
    def _on_material_activated(self, _index: int) -> None:
        if self._loading_geometry:
            return
        material = self._current_material()
        self._apply_known_material_density(material)
        self._sync_material_buttons()

    def _on_material_shortcut(self, material: str) -> None:
        if self._current_state not in (FurnaceState.IDLE.value, FurnaceState.DONE.value):
            self._sync_material_buttons()
            return
        if self._loading_geometry:
            return
        self._set_material(material)
        self._apply_known_material_density(material)
        self._sync_material_buttons()
        self._update_geometry_preview()

    def _capture_manual_piece_snapshot(self) -> dict[str, Any]:
        return {
            "geometria": str(self.geom_type_combo.currentData() or "cilindro_solido"),
            "diametro_mm": float(self.geom_diam_spin.value()),
            "diametro_interno_mm": float(self.geom_diam_int_spin.value()),
            "comprimento_mm": float(self.geom_len_spin.value()),
            "largura_mm": float(self.geom_width_spin.value()),
            "altura_mm": float(self.geom_height_spin.value()),
            "volume_mm3": float(self.geom_volume_spin.value()),
            "espessura_secao_mm": float(self.geom_thick_spin.value()),
            "massa_kg": float(self.geom_mass_spin.value()),
        }

    def _restore_manual_piece_snapshot(self, snapshot: dict[str, Any]) -> None:
        geom = str(snapshot.get("geometria") or "cilindro_solido")
        idx = self.geom_type_combo.findData(geom)
        self.geom_type_combo.setCurrentIndex(idx if idx >= 0 else 0)
        self.geom_diam_spin.setValue(float(snapshot.get("diametro_mm") or 0.0))
        self.geom_diam_int_spin.setValue(float(snapshot.get("diametro_interno_mm") or 0.0))
        self.geom_len_spin.setValue(float(snapshot.get("comprimento_mm") or 0.0))
        self.geom_width_spin.setValue(float(snapshot.get("largura_mm") or 0.0))
        self.geom_height_spin.setValue(float(snapshot.get("altura_mm") or 0.0))
        self.geom_volume_spin.setValue(float(snapshot.get("volume_mm3") or 0.0))
        self.geom_thick_spin.setValue(float(snapshot.get("espessura_secao_mm") or 0.0))
        self.geom_mass_spin.setValue(float(snapshot.get("massa_kg") or 0.0))

    def _clear_cad_panel_widgets(self) -> None:
        self._set_cad_unit_combo("mm")
        self.geom_cad_ext_spin.setValue(0.0)
        self.geom_cad_factor_spin.setValue(DEFAULT_SHAPE_FACTOR)
        self.geom_cad_body_combo.blockSignals(True)
        self.geom_cad_body_combo.clear()
        self.geom_cad_body_combo.addItem("Somar todos os corpos", None)
        self.geom_cad_body_combo.setCurrentIndex(0)
        self.geom_cad_body_combo.blockSignals(False)
        self._set_cad_body_row_visible(False)
        self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        self.geom_cad_file_label.setText("Nenhum arquivo CAD importado")
        self.geom_cad_file_label.setToolTip("")
        self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        self.geom_cad_summary_label.setText(
            "Importe um arquivo STL/STEP/DXF/SVG para calcular volume, área superficial, "
            "bbox, massa, S/V e seção crítica."
        )
        self.geom_cad_preview.clear("Sem arquivo CAD carregado")

    def _set_cad_body_row_visible(self, visible: bool) -> None:
        self._cad_body_row_visible = bool(visible)
        self.geom_cad_body_label.setVisible(bool(visible))
        self.geom_cad_body_combo.setVisible(bool(visible))

    def _current_cad_unit(self) -> str:
        unit = str(self.geom_cad_unit_combo.currentData() or "mm")
        return unit if unit in CAD_UNITS else "mm"

    def _set_cad_unit_combo(self, unit: str) -> None:
        idx = self.geom_cad_unit_combo.findData(unit)
        if idx >= 0:
            self.geom_cad_unit_combo.setCurrentIndex(idx)

    def _format_cad_file_label(self, spec: WorkpieceSpec) -> str:
        name = Path(spec.source_path).name if spec.source_path else "(sem caminho)"
        return self._format_cad_label(spec.source_type, spec.source_path, spec.hash_sha256, spec.unidade_entrada, name)

    def _format_cad_label(
        self,
        source_type: str,
        source_path: str | None,
        hash_sha256: str | None,
        unit: str,
        name: str | None = None,
    ) -> str:
        label = CAD_SOURCE_LABELS_PT.get(source_type, source_type.upper())
        sha = (hash_sha256 or "")[:12]
        text = f"{name or (Path(source_path).name if source_path else '(sem caminho)')} — {label}"
        if sha:
            text += f" • sha256 {sha}…"
        text += f" • unidade {unit}"
        return text

    def _preview_from_bbox(self, bbox: tuple[float, float, float], label: str) -> CadPreview:
        w = max(float(bbox[0]), 1e-6)
        h = max(float(bbox[1]), 1e-6)
        loop = [(0.0, 0.0), (w, 0.0), (w, h), (0.0, h), (0.0, 0.0)]
        return CadPreview(loops=[loop], bbox_2d=(0.0, 0.0, w, h), label=label)

    def _set_origin_label(self, spec: WorkpieceSpec | None) -> None:
        if spec is None or spec.source_type == "manual":
            text = "Origem: entrada manual (geometria informada nos campos)"
            color = "#a9bccf"
        else:
            text = spec.origin_label_pt()
            overridden = spec.espessura_secao_mm is not None or spec.massa_override
            color = "#ffb74d" if overridden else "#51cf66"
        self.geom_cad_origin_label.setStyleSheet(
            f"color: {color}; font-size: 11px; font-weight: bold;"
        )
        self.geom_cad_origin_label.setText(text)

    def _abandon_cad_worker(self) -> None:
        """Descarta um carregamento CAD em andamento ao trocar de perfil."""
        worker = self._cad_worker
        self._cad_load_seq += 1
        if worker is not None and worker.isRunning():
            for signal in (worker.loaded, worker.inspected, worker.failed):
                try:
                    signal.disconnect()
                except (RuntimeError, TypeError):
                    pass
            if not worker.wait(1500):
                worker.requestInterruption()
                self._cad_stale_workers.append(worker)
        self._cad_worker = None
        self._cad_loading = False

    def _load_geometry_from_profile(self, profile: Profile) -> None:
        # Qualquer resultado CAD ainda em voo pertence ao perfil anterior.
        self._abandon_cad_worker()
        self._loading_geometry = True
        try:
            self._cad_new_import = False
            self._cad_inspection = None
            self._cad_pending_inspection = None
            self._manual_piece_snapshot = None
            profile_wp = profile.workpiece
            material_from_profile = (
                profile.material.strip().replace(" ", "_") if profile.material else ""
            )
            policy = profile.scaling_policy if profile.scaling_policy is not None else ScalingPolicy()
            was_custom_geometry = str(self.geom_type_combo.currentData() or "") == "custom"
            if profile_wp is not None:
                wp = profile_wp
                liga = wp.material_liga or material_from_profile or "SAE_4140"
                density = float(wp.densidade_kg_m3 or 7850.0)
                self._set_material(liga)
                idx = self.geom_type_combo.findData(wp.geometria)
                self.geom_type_combo.setCurrentIndex(idx if idx >= 0 else 0)
                self.geom_diam_spin.setValue(float(wp.diametro_mm or 0.0))
                self.geom_diam_int_spin.setValue(float(wp.diametro_interno_mm or 0.0))
                self.geom_len_spin.setValue(float(wp.comprimento_mm or 0.0))
                self.geom_width_spin.setValue(float(wp.largura_mm or 0.0))
                self.geom_height_spin.setValue(float(wp.altura_mm or 0.0))
                self.geom_volume_spin.setValue(float(wp.volume_mm3 or 0.0))
                self.geom_thick_spin.setValue(float(wp.espessura_secao_mm or 0.0))
                self.geom_density_spin.setValue(density)
                self.geom_mass_spin.setValue(float(wp.massa_kg) if wp.massa_override else 0.0)
                self.geom_scale_check.setChecked(bool(policy.enabled))
            else:
                # Sem workpiece no JSON: a liga vem do perfil e a geometria manual
                # configurada no painel é preservada (não é zerada).
                liga = material_from_profile or self._current_material() or "SAE_4140"
                self._set_material(liga)
                self.geom_density_spin.setValue(known_material_density_kg_m3(liga) or 7850.0)
                if was_custom_geometry:
                    idx = self.geom_type_combo.findData("cilindro_solido")
                    self.geom_type_combo.setCurrentIndex(idx if idx >= 0 else 0)
                    if self.geom_diam_spin.value() <= 0.0:
                        self.geom_diam_spin.setValue(25.0)
                    if self.geom_len_spin.value() <= 0.0:
                        self.geom_len_spin.setValue(100.0)
                    self.geom_volume_spin.setValue(0.0)
                    self.geom_thick_spin.setValue(0.0)
                    self.geom_mass_spin.setValue(0.0)
                self.geom_scale_check.setChecked(False)
            self.geom_soak_base_spin.setValue(float(policy.soak_base_min))
            self.geom_soak_per_mm_spin.setValue(float(policy.soak_min_per_mm))
            self.geom_soak_per_in_spin.setValue(float(policy.soak_min_per_in))
            self.geom_ramp_cap_spin.setValue(float(policy.ramp_cap_base_c_h))
            self.geom_cooling_cap_spin.setValue(float(policy.cooling_cap_base_c_h))
            self.geom_delay_per_in_spin.setValue(float(policy.soak_delay_per_in_min))
            self._set_scaling_preset_combo(detect_scaling_preset(policy))

            # ---- controles CAD ----------------------------------------------------
            cad_spec = profile_wp if profile_wp is not None and profile_wp.is_cad else None
            self._cad_spec_template = copy.deepcopy(cad_spec) if cad_spec is not None else None
            self._cad_notes = (
                ["métricas calculadas persistidas no perfil (arquivo CAD não é relido ao abrir)"]
                if cad_spec is not None
                else []
            )
            self._clear_cad_panel_widgets()
            if cad_spec is not None:
                self._set_cad_unit_combo(wp.unidade_entrada if wp.unidade_entrada in CAD_UNITS else "mm")
                self.geom_cad_ext_spin.setValue(float(cad_spec.extrusao_mm or 0.0))
                try:
                    fator = float(wp.fator_forma_secao)
                except (TypeError, ValueError):
                    fator = DEFAULT_SHAPE_FACTOR
                if not (math.isfinite(fator) and fator > 0.0):
                    fator = DEFAULT_SHAPE_FACTOR
                self.geom_cad_factor_spin.setValue(fator)
                self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
                self.geom_cad_file_label.setText(self._format_cad_file_label(cad_spec))
                self.geom_cad_file_label.setToolTip(cad_spec.source_path or "")
                self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
                self.geom_cad_summary_label.setText(
                    cad_spec.cad_metrics_summary_pt()
                    + " • métricas calculadas persistidas no perfil (arquivo CAD não é relido ao abrir)"
                )
                if cad_spec.bbox_mm is not None:
                    label = CAD_SOURCE_LABELS_PT.get(cad_spec.source_type, cad_spec.source_type.upper())
                    self.geom_cad_preview.set_preview(
                        self._preview_from_bbox(cad_spec.bbox_mm, f"{label} — bbox do JSON (mm)")
                    )
                else:
                    self.geom_cad_preview.clear("CAD do JSON sem bbox — prévia indisponível")
        finally:
            self._loading_geometry = False
        # No método "material + tamanho da peça" o escalonamento fica sempre ativo.
        if self._profile_selection_method() == "material_size":
            self._loading_geometry = True
            try:
                self.geom_scale_check.setChecked(True)
            finally:
                self._loading_geometry = False
        self._refresh_geometry_fields()
        self._refresh_cad_control_states()
        self._update_geometry_preview(profile)

    def _has_cad_piece(self) -> bool:
        return any(
            item is not None
            for item in (
                self._cad_inspection,
                self._cad_spec_template,
                self._cad_pending_inspection,
            )
        )

    def _refresh_cad_control_states(self) -> None:
        """Habilita/desabilita controles CAD conforme origem, carregamento e estado."""
        if not hasattr(self, "geom_cad_import_btn"):
            return
        idle_like = self._current_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
        has_cad = self._has_cad_piece()
        self.geom_cad_preview.setVisible(has_cad)
        self.geom_cad_remove_btn.setVisible(bool(has_cad or self._cad_loading))
        # Os metadados CAD só ocupam espaço quando há CAD carregado ou em carga.
        show_details = bool(has_cad or self._cad_loading)
        self.geom_cad_file_label.setVisible(show_details)
        self.geom_cad_origin_label.setVisible(show_details)
        self.geom_cad_summary_label.setVisible(show_details)
        if self._cad_loading:
            for widget in self._geom_cad_widgets:
                widget.setEnabled(False)
            self.geom_cad_remove_btn.setText("Cancelar")
            self.geom_cad_remove_btn.setToolTip("Cancelar a importação CAD em andamento.")
            self.geom_cad_remove_btn.setEnabled(idle_like)
            return
        if not idle_like:
            for widget in self._geom_cad_widgets:
                widget.setEnabled(False)
            self.geom_cad_remove_btn.setEnabled(False)
            return
        self.geom_cad_remove_btn.setText("Remover CAD")
        self.geom_cad_remove_btn.setToolTip(
            "Remove a peça CAD carregada e volta à geometria manual (os campos anteriores são restaurados)."
        )
        self.geom_cad_remove_btn.setEnabled(has_cad)
        insp = self._cad_inspection
        template = self._cad_spec_template
        pending = self._cad_pending_inspection
        if pending is not None:
            source_type: str | None = pending.source_type
        elif insp is not None:
            source_type = insp.source_type
        elif template is not None:
            source_type = template.source_type
        else:
            source_type = None
        is_2d = bool(
            (pending is not None and pending.is_2d)
            or (insp is not None and insp.is_2d)
            or (template is not None and template.is_2d_cad)
        )
        self.geom_cad_import_btn.setEnabled(True)
        self.geom_cad_unit_combo.setEnabled(True)
        self.geom_cad_factor_spin.setEnabled(True)
        self.geom_cad_ext_spin.setEnabled(is_2d)
        body_count = len(insp.bodies) if insp is not None else 0
        show_body = source_type == "step" and body_count > 1
        self._set_cad_body_row_visible(show_body)
        self.geom_cad_body_combo.setEnabled(show_body)
        geom = str(self.geom_type_combo.currentData() or "cilindro_solido")
        cad_active = template is not None and template.is_cad and geom == "custom"
        self.geom_volume_spin.setEnabled(not cad_active)

    def _set_cad_loading(self, loading: bool, path: str = "") -> None:
        self._cad_loading = bool(loading)
        if loading:
            for widget in self._geom_cad_widgets:
                widget.setEnabled(False)
            self.geom_cad_remove_btn.setVisible(True)
            self.geom_cad_remove_btn.setText("Cancelar")
            self.geom_cad_remove_btn.setToolTip("Cancelar a importação CAD em andamento.")
            self.geom_cad_remove_btn.setEnabled(
                self._current_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
            )
            name = Path(path).name if path else "arquivo"
            self.geom_cad_file_label.setVisible(True)
            self.geom_cad_file_label.setStyleSheet("color: #5cb8ee; font-size: 11px;")
            self.geom_cad_file_label.setText(f"Carregando {name}… (processamento em segundo plano)")
        else:
            self._restore_cad_file_label()
            self._refresh_cad_control_states()

    def _restore_cad_file_label(self) -> None:
        """Restaura o rótulo do arquivo CAD aplicado (após falha/cancelamento)."""
        self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
        template = self._cad_spec_template
        insp = self._cad_pending_inspection or self._cad_inspection
        if template is not None:
            self.geom_cad_file_label.setText(self._format_cad_file_label(template))
            self.geom_cad_file_label.setToolTip(template.source_path or "")
        elif insp is not None:
            self.geom_cad_file_label.setText(
                self._format_cad_label(
                    insp.source_type, insp.source_path, insp.hash_sha256, insp.unit
                )
            )
            self.geom_cad_file_label.setToolTip(insp.source_path or "")
        else:
            self.geom_cad_file_label.setText("Nenhum arquivo CAD importado")
            self.geom_cad_file_label.setToolTip("")

    def _cad_signal_is_current(self) -> bool:
        worker = self.sender()
        if isinstance(worker, CadLoadWorker):
            if worker is not self._cad_worker or worker.request_id != self._cad_load_seq:
                return False
        return True

    def _start_cad_load(
        self,
        path: str | Path,
        *,
        unit: str = "mm",
        extrusion_mm: float | None = None,
        body_index: int | None = None,
        new_import: bool = False,
    ) -> None:
        if self._cad_loading:
            self.statusBar().showMessage("Já existe uma importação CAD em andamento.", 3000)
            return
        try:
            detect_source_type(path)
        except CadLoadError as exc:
            self._on_cad_failed(str(exc))
            return
        if new_import and not self._has_cad_piece():
            # Guarda a geometria manual atual para restaurar em "Remover CAD".
            self._manual_piece_snapshot = self._capture_manual_piece_snapshot()
        self._cad_load_seq += 1
        seq = self._cad_load_seq
        self._cad_new_import = bool(new_import)
        thick = float(self.geom_thick_spin.value())
        worker = CadLoadWorker(
            path,
            unit=unit,
            extrusion_mm=extrusion_mm,
            body_index=body_index,
            densidade_kg_m3=float(self.geom_density_spin.value()),
            material_liga=self._current_material(),
            fator_forma_secao=float(self.geom_cad_factor_spin.value()),
            secao_override_mm=thick if thick > 0.0 else None,
            request_id=seq,
            parent=self,
        )
        worker.loaded.connect(self._on_cad_loaded)
        worker.inspected.connect(self._on_cad_inspected)
        worker.failed.connect(self._on_cad_failed)
        self._cad_worker = worker
        self._set_cad_loading(True, str(path))
        worker.start()

    @Slot(object)
    def _on_cad_loaded(self, result: CadLoadResult) -> None:
        if not self._cad_signal_is_current():
            return
        self._set_cad_loading(False)
        was_new = self._cad_new_import
        self._cad_new_import = False
        self._apply_cad_result(result, new_import=was_new)

    @Slot(object)
    def _on_cad_inspected(self, inspection: CadInspection) -> None:
        if not self._cad_signal_is_current():
            return
        self._set_cad_loading(False)
        was_new = self._cad_new_import
        self._cad_new_import = False
        self._cad_inspection = inspection
        self._cad_spec_template = None
        self._cad_pending_inspection = inspection
        self._cad_notes = list(inspection.notes or [])
        self._loading_geometry = True
        try:
            self._set_cad_unit_combo(inspection.unit)
            if was_new:
                self.geom_thick_spin.setValue(0.0)
                self.geom_mass_spin.setValue(0.0)
                self.geom_cad_ext_spin.setValue(0.0)
            self._populate_cad_bodies(inspection, None)
            self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
            self.geom_cad_file_label.setText(
                self._format_cad_label(
                    inspection.source_type,
                    inspection.source_path,
                    inspection.hash_sha256,
                    inspection.unit,
                )
            )
            self.geom_cad_file_label.setToolTip(inspection.source_path)
            self.geom_cad_preview.set_preview(inspection.preview)
            self._show_cad_pending(inspection)
        finally:
            self._loading_geometry = False
        self._refresh_cad_control_states()
        self.statusBar().showMessage(
            "CAD 2D carregado: informe a extrusão em mm para calcular volume, massa e seção.", 8000
        )

    def _show_cad_pending(self, inspection: CadInspection) -> None:
        bw, bh, _ = inspection.bbox_mm
        area = float(inspection.area_2d_mm2 or 0.0)
        label = CAD_SOURCE_LABELS_PT.get(inspection.source_type, inspection.source_type.upper())
        notes = " • ".join(self._cad_notes)
        text = (
            f"{label} 2D — bbox {bw:.1f} × {bh:.1f} mm • área líquida {area:.2f} mm² "
            "(externo − furos) • informe a extrusão em mm para calcular volume, área superficial, "
            "massa e seção crítica."
        )
        if notes:
            text += f" • {notes}"
        self.geom_cad_summary_label.setStyleSheet("color: #ffb74d; font-size: 11px;")
        self.geom_cad_summary_label.setText(text)
        self.geom_cad_origin_label.setStyleSheet("color: #ffb74d; font-size: 11px; font-weight: bold;")
        self.geom_cad_origin_label.setText(
            f"Origem: CAD 2D ({label}) lido — aguardando extrusão (mm) para calcular a peça"
        )

    @Slot(str)
    def _on_cad_failed(self, message: str) -> None:
        if not self._cad_signal_is_current():
            return
        self._set_cad_loading(False)
        self._cad_new_import = False
        # Restaura a unidade efetivamente aplicada (se havia um CAD carregado).
        applied_unit: str | None = None
        if self._cad_pending_inspection is not None:
            applied_unit = self._cad_pending_inspection.unit
        elif self._cad_inspection is not None:
            applied_unit = self._cad_inspection.unit
        elif self._cad_spec_template is not None:
            applied_unit = self._cad_spec_template.unidade_entrada
        if applied_unit:
            self.geom_cad_unit_combo.blockSignals(True)
            self._set_cad_unit_combo(applied_unit)
            self.geom_cad_unit_combo.blockSignals(False)
        self.geom_cad_summary_label.setStyleSheet("color: #ff6b6b; font-size: 11px;")
        self.geom_cad_summary_label.setText(f"Falha ao importar CAD: {message}")
        self.statusBar().showMessage(f"Falha ao importar CAD: {message}", 10000)
        self._refresh_cad_control_states()
        QMessageBox.warning(self, "Importar CAD", message)

    def _populate_cad_bodies(self, inspection: CadInspection, selected_index: int | None) -> None:
        self.geom_cad_body_combo.blockSignals(True)
        try:
            self.geom_cad_body_combo.clear()
            self.geom_cad_body_combo.addItem("Somar todos os corpos", None)
            bodies = inspection.bodies
            if inspection.source_type == "step" and len(bodies) > 1:
                for body in bodies:
                    bx, by, bz = body.bbox_mm
                    self.geom_cad_body_combo.addItem(
                        f"Corpo {body.index + 1} — {body.volume_cm3:.3f} cm³ "
                        f"({bx:.1f}×{by:.1f}×{bz:.1f} mm)",
                        body.index,
                    )
                target = 0 if selected_index is None else selected_index + 1
                if 0 <= target < self.geom_cad_body_combo.count():
                    self.geom_cad_body_combo.setCurrentIndex(target)
            else:
                self.geom_cad_body_combo.setCurrentIndex(0)
        finally:
            self.geom_cad_body_combo.blockSignals(False)

    def _apply_cad_result(self, result: CadLoadResult, *, new_import: bool = False) -> None:
        template = copy.deepcopy(result.workpiece)
        template.espessura_secao_mm = None
        template.massa_kg = None
        self._cad_inspection = result.inspection
        self._cad_spec_template = template
        self._cad_pending_inspection = None
        self._cad_notes = list(result.notes or [])
        self._loading_geometry = True
        try:
            idx = self.geom_type_combo.findData("custom")
            if idx >= 0:
                self.geom_type_combo.setCurrentIndex(idx)
            self._set_cad_unit_combo(template.unidade_entrada)
            if template.extrusao_mm is not None:
                self.geom_cad_ext_spin.setValue(float(template.extrusao_mm))
            elif new_import:
                self.geom_cad_ext_spin.setValue(0.0)
            if new_import:
                self.geom_thick_spin.setValue(0.0)
                self.geom_mass_spin.setValue(0.0)
            self.geom_volume_spin.setValue(float(template.volume_mm3 or 0.0))
            self._populate_cad_bodies(result.inspection, result.selected_body_index)
            self.geom_cad_file_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
            self.geom_cad_file_label.setText(self._format_cad_file_label(template))
            self.geom_cad_file_label.setToolTip(template.source_path or "")
            self.geom_cad_preview.set_preview(result.preview)
        finally:
            self._loading_geometry = False
        self._refresh_cad_control_states()
        self._update_geometry_preview()
        name = Path(template.source_path or "").name
        self.statusBar().showMessage(
            f"CAD carregado: {name} — {template.massa_efetiva_kg:.3f} kg, "
            f"seção {template.secao_critica_estimada_mm:.2f} mm", 8000
        )

    @Slot()
    def _on_cad_remove_clicked(self) -> None:
        if self._cad_loading:
            # Cancelar importação/releitura em andamento sem tocar no CAD aplicado.
            self._abandon_cad_worker()
            self._cad_new_import = False
            self._set_cad_loading(False)
            self._revert_cad_unit_combo()
            self._refresh_cad_control_states()
            self.statusBar().showMessage("Importação CAD cancelada.", 4000)
            return
        if not self._has_cad_piece():
            return
        if not self._confirm(
            "Remover peça CAD",
            "Remover a peça importada (CAD)?\n\n"
            "As métricas CAD serão descartadas e o painel volta à geometria manual. "
            "O arquivo CAD original não é alterado.",
        ):
            return
        self._remove_cad_piece()

    def _remove_cad_piece(self) -> None:
        """Descarta a peça CAD e restaura a geometria manual anterior."""
        self._abandon_cad_worker()
        was_cad_geometry = str(self.geom_type_combo.currentData() or "") == "custom"
        self._cad_inspection = None
        self._cad_spec_template = None
        self._cad_pending_inspection = None
        self._cad_notes = []
        self._cad_new_import = False
        self._cad_loading = False
        self._loading_geometry = True
        try:
            if was_cad_geometry:
                if self._manual_piece_snapshot is not None:
                    self._restore_manual_piece_snapshot(self._manual_piece_snapshot)
                else:
                    idx = self.geom_type_combo.findData("cilindro_solido")
                    self.geom_type_combo.setCurrentIndex(idx if idx >= 0 else 0)
                    if self.geom_diam_spin.value() <= 0.0:
                        self.geom_diam_spin.setValue(25.0)
                    if self.geom_len_spin.value() <= 0.0:
                        self.geom_len_spin.setValue(100.0)
                    self.geom_volume_spin.setValue(0.0)
                    self.geom_thick_spin.setValue(0.0)
                    self.geom_mass_spin.setValue(0.0)
            self._manual_piece_snapshot = None
            self._clear_cad_panel_widgets()
            self._set_origin_label(None)
        finally:
            self._loading_geometry = False
        self._refresh_cad_control_states()
        self._update_geometry_preview()
        self.statusBar().showMessage(
            "Peça CAD removida; painel restaurado para geometria manual.", 5000
        )

    @Slot()
    def _on_import_cad_clicked(self) -> None:
        if self._cad_loading:
            return
        start_dir = str(self._settings.value("cad/last_dir", str(Path.home() / "Documentos")) or "")
        path, _ = QFileDialog.getOpenFileName(
            self, "Importar CAD (STEP/STL/DXF/SVG)", start_dir, CAD_FILE_FILTER
        )
        if not path:
            return
        self._settings.setValue("cad/last_dir", str(Path(path).parent))
        try:
            source_type = detect_source_type(path)
        except CadLoadError as exc:
            self._on_cad_failed(str(exc))
            return
        unit = self._current_cad_unit()
        if unit == "px" and source_type != "svg":
            unit = "mm"
            self.geom_cad_unit_combo.blockSignals(True)
            self._set_cad_unit_combo(unit)
            self.geom_cad_unit_combo.blockSignals(False)
        self._start_cad_load(path, unit=unit, extrusion_mm=None, body_index=None, new_import=True)

    def _revert_cad_unit_combo(self) -> None:
        unit: str | None = None
        if self._cad_pending_inspection is not None:
            unit = self._cad_pending_inspection.unit
        elif self._cad_inspection is not None:
            unit = self._cad_inspection.unit
        elif self._cad_spec_template is not None:
            unit = self._cad_spec_template.unidade_entrada
        if not unit:
            return
        self.geom_cad_unit_combo.blockSignals(True)
        self._set_cad_unit_combo(unit)
        self.geom_cad_unit_combo.blockSignals(False)

    @Slot(int)
    def _on_cad_unit_changed(self, _index: int) -> None:
        if self._loading_geometry or self._cad_loading:
            return
        unit = self._current_cad_unit()
        insp = self._cad_inspection
        template = self._cad_spec_template
        if insp is not None:
            if unit == "px" and insp.source_type != "svg":
                self._revert_cad_unit_combo()
                self.statusBar().showMessage("Unidade 'px' só é aplicável a arquivos SVG; unidade mantida.", 5000)
                return
            extrusion: float | None = None
            if insp.is_2d:
                val = float(self.geom_cad_ext_spin.value())
                extrusion = val if val > 0.0 else None
            body_index = None
            if insp.source_type == "step":
                data = self.geom_cad_body_combo.currentData()
                body_index = data if isinstance(data, int) else None
            self._start_cad_load(
                insp.source_path,
                unit=unit,
                extrusion_mm=extrusion,
                body_index=body_index,
                new_import=False,
            )
            return
        if template is not None and template.is_cad:
            if unit == "px" and template.source_type != "svg":
                self._revert_cad_unit_combo()
                self.statusBar().showMessage("Unidade 'px' só é aplicável a arquivos SVG; unidade mantida.", 5000)
                return
            path = template.source_path
            if not path or not Path(path).is_file():
                self._revert_cad_unit_combo()
                self.statusBar().showMessage(
                    "Arquivo CAD original não está mais disponível; unidade das métricas persistidas mantida.",
                    6000,
                )
                return
            self._start_cad_load(
                path,
                unit=unit,
                extrusion_mm=template.extrusao_mm if template.is_2d_cad else None,
                body_index=None,
                new_import=False,
            )
        # Sem CAD carregado: a unidade fica apenas pré-selecionada para a próxima importação.

    @Slot(float)
    def _on_cad_extrusion_changed(self, _value: float) -> None:
        if self._loading_geometry or self._cad_loading:
            return
        if self._cad_inspection is not None and self._cad_inspection.is_2d:
            self._rebuild_cad_from_inspection()

    @Slot(int)
    def _on_cad_body_changed(self, _index: int) -> None:
        if self._loading_geometry or self._cad_loading:
            return
        if self._cad_inspection is not None and not self._cad_inspection.is_2d:
            self._rebuild_cad_from_inspection()

    @Slot(float)
    def _on_cad_factor_changed(self, _value: float) -> None:
        if self._loading_geometry or self._cad_loading:
            return
        if self._cad_inspection is not None:
            if self._cad_inspection.is_2d and float(self.geom_cad_ext_spin.value()) <= 0.0:
                return
            self._rebuild_cad_from_inspection()
        else:
            self._update_geometry_preview()

    def _rebuild_cad_from_inspection(self) -> None:
        inspection = self._cad_inspection
        if inspection is None:
            return
        ext = float(self.geom_cad_ext_spin.value())
        if inspection.is_2d and ext <= 0.0:
            self._cad_spec_template = None
            self._cad_pending_inspection = inspection
            self._cad_notes = list(inspection.notes or [])
            self._loading_geometry = True
            try:
                self._show_cad_pending(inspection)
            finally:
                self._loading_geometry = False
            self._refresh_cad_control_states()
            self._update_geometry_preview()
            return
        body_index = None
        if inspection.source_type == "step":
            data = self.geom_cad_body_combo.currentData()
            body_index = data if isinstance(data, int) else None
        thick = float(self.geom_thick_spin.value())
        try:
            result = workpiece_from_inspection(
                inspection,
                extrusion_mm=ext if inspection.is_2d else None,
                body_index=body_index,
                densidade_kg_m3=float(self.geom_density_spin.value()),
                material_liga=self._current_material(),
                fator_forma_secao=float(self.geom_cad_factor_spin.value()),
                secao_override_mm=thick if thick > 0.0 else None,
            )
        except (CadLoadError, ValueError) as exc:
            self.geom_cad_summary_label.setStyleSheet("color: #ff6b6b; font-size: 11px;")
            self.geom_cad_summary_label.setText(f"Não foi possível calcular a peça: {exc}")
            return
        self._apply_cad_result(result, new_import=False)

    def _panel_workpiece(self) -> WorkpieceSpec:
        di = float(self.geom_diam_int_spin.value())
        width = float(self.geom_width_spin.value())
        height = float(self.geom_height_spin.value())
        thick = float(self.geom_thick_spin.value())
        vol = float(self.geom_volume_spin.value())
        mass = float(self.geom_mass_spin.value())
        geom = str(self.geom_type_combo.currentData() or "cilindro_solido")
        template = self._cad_spec_template
        if template is not None and template.is_cad and geom == "custom":
            spec = WorkpieceSpec(
                material_liga=self._current_material(),
                geometria="custom",
                diametro_mm=float(self.geom_diam_spin.value()),
                diametro_interno_mm=di if di > 0.0 else None,
                comprimento_mm=float(self.geom_len_spin.value()),
                largura_mm=width if width > 0.0 else None,
                altura_mm=height if height > 0.0 else None,
                volume_mm3=float(template.volume_mm3) if template.volume_mm3 is not None else None,
                espessura_secao_mm=thick if thick > 0.0 else None,
                densidade_kg_m3=float(self.geom_density_spin.value()),
                massa_kg=mass if mass > 0.0 else None,
                gain_profile=template.gain_profile,
                source_type=template.source_type,
                source_path=template.source_path,
                hash_sha256=template.hash_sha256,
                unidade_entrada=template.unidade_entrada,
                extrusao_mm=template.extrusao_mm,
                area_2d_mm2=template.area_2d_mm2,
                area_superficial_cm2=template.area_superficial_cm2,
                bbox_mm=template.bbox_mm,
                fator_forma_secao=float(self.geom_cad_factor_spin.value()),
            )
        else:
            spec = WorkpieceSpec(
                material_liga=self._current_material(),
                geometria=geom,
                diametro_mm=float(self.geom_diam_spin.value()),
                diametro_interno_mm=di if di > 0.0 else None,
                comprimento_mm=float(self.geom_len_spin.value()),
                largura_mm=width if width > 0.0 else None,
                altura_mm=height if height > 0.0 else None,
                volume_mm3=vol if vol > 0.0 else None,
                espessura_secao_mm=thick if thick > 0.0 else None,
                densidade_kg_m3=float(self.geom_density_spin.value()),
                massa_kg=mass if mass > 0.0 else None,
            )
        spec.validated()
        return spec

    def _configured_profile_and_preview(self, profile: Profile) -> tuple[Profile, Any]:
        """Cópia do perfil com a peça/política do painel e prévia escalonada (não modifica o original)."""
        configured = copy.deepcopy(profile)
        policy = copy.deepcopy(profile.scaling_policy) if profile.scaling_policy is not None else ScalingPolicy()
        policy.soak_base_min = float(self.geom_soak_base_spin.value())
        policy.soak_min_per_mm = float(self.geom_soak_per_mm_spin.value())
        policy.soak_min_per_in = float(self.geom_soak_per_in_spin.value())
        policy.ramp_cap_base_c_h = float(self.geom_ramp_cap_spin.value())
        policy.cooling_cap_base_c_h = float(self.geom_cooling_cap_spin.value())
        policy.soak_delay_per_in_min = float(self.geom_delay_per_in_spin.value())
        enabled = self.geom_scale_check.isChecked()
        if enabled:
            configured.workpiece = self._panel_workpiece()
            policy.enabled = True
            configured.scaling_policy = policy
            # Toggle da Visão geral: escala todos os segmentos nesta sessão,
            # sem alterar os modos gravados no JSON do perfil.
            result = scale_profile_all_segments(
                configured, workpiece=configured.workpiece, policy=policy
            )
            return configured, result
        # Mantém a peça carregada do JSON (se houver), mas desliga o escalonamento.
        policy.enabled = False
        configured.scaling_policy = policy
        result = scale_profile(configured)
        return configured, result

    def _refresh_geometry_fields(self) -> None:
        """Mostra só os campos da geometria escolhida e rotula a dimensão principal."""
        if not hasattr(self, "geom_type_combo"):
            return
        geom = str(self.geom_type_combo.currentData() or "cilindro_solido")
        diam_labels = {
            "cilindro_solido": "Diâmetro:",
            "tubo_oco": "Diâmetro externo:",
            "bloco": "Lado A:",
            "custom": "Diâmetro ref.:",
        }
        len_labels = {
            "cilindro_solido": "Comprimento:",
            "tubo_oco": "Comprimento:",
            "bloco": "Lado B:",
            "custom": "Comprimento ref.:",
        }
        self.geom_diam_label.setText(diam_labels.get(geom, "Diâmetro / lado A:"))
        self.geom_len_label.setText(len_labels.get(geom, "Comprimento / lado B:"))
        for widget in (self.geom_diam_int_label, self.geom_diam_int_spin):
            widget.setVisible(geom == "tubo_oco")
        for widget in (self.geom_width_label, self.geom_width_spin, self.geom_height_label, self.geom_height_spin):
            widget.setVisible(geom == "bloco")
        for widget in (self.geom_volume_label, self.geom_volume_spin):
            widget.setVisible(geom == "custom")
        self.geom_size_slider.setEnabled(geom != "custom")

    def _refresh_soak_rule_inputs(self) -> None:
        """min/mm (> 0) tem prioridade sobre min/pol: desabilita o campo inativo."""
        if not hasattr(self, "geom_soak_per_in_spin"):
            return
        per_mm_active = float(self.geom_soak_per_mm_spin.value()) > 0.0
        self.geom_soak_per_in_spin.setEnabled(not per_mm_active)
        if hasattr(self, "geom_soak_per_in_label"):
            self.geom_soak_per_in_label.setEnabled(not per_mm_active)
        self.geom_soak_per_in_spin.setToolTip(
            "Desabilitado: 'Adicional por mm' (> 0) tem prioridade. Zere o min/mm para usar min/pol."
            if per_mm_active
            else "Usado quando 'Adicional por mm' está zerado."
        )

    def _set_scaling_preset_combo(self, key: str) -> None:
        idx = self.geom_preset_combo.findData(key)
        self.geom_preset_combo.blockSignals(True)
        try:
            if idx >= 0:
                self.geom_preset_combo.setCurrentIndex(idx)
        finally:
            self.geom_preset_combo.blockSignals(False)

    @Slot()
    def _on_scaling_param_edited(self, *_args: Any) -> None:
        if self._loading_geometry:
            return
        self._set_scaling_preset_combo("personalizado")

    @Slot(int)
    def _on_scaling_preset_changed(self, _index: int) -> None:
        if self._loading_geometry:
            return
        key = str(self.geom_preset_combo.currentData() or "padrao")
        if key == "personalizado":
            return
        try:
            preset = scaling_preset_policy(key)
        except ValueError:
            return
        self._loading_geometry = True
        try:
            self.geom_soak_base_spin.setValue(float(preset.soak_base_min))
            self.geom_soak_per_mm_spin.setValue(float(preset.soak_min_per_mm))
            self.geom_soak_per_in_spin.setValue(float(preset.soak_min_per_in))
            self.geom_ramp_cap_spin.setValue(float(preset.ramp_cap_base_c_h))
            self.geom_cooling_cap_spin.setValue(float(preset.cooling_cap_base_c_h))
            self.geom_delay_per_in_spin.setValue(float(preset.soak_delay_per_in_min))
        finally:
            self._loading_geometry = False
        self._update_geometry_preview()

    @Slot(int)
    def _on_size_slider_changed(self, value: int) -> None:
        if self._loading_geometry:
            return
        if str(self.geom_type_combo.currentData() or "") == "custom":
            return
        self.geom_diam_spin.setValue(float(value) / 10.0)

    def _sync_size_slider(self) -> None:
        if not hasattr(self, "geom_size_slider"):
            return
        geom = str(self.geom_type_combo.currentData() or "")
        if geom == "custom":
            self.geom_size_value_label.setText("— (custom/CAD)")
            return
        diam = float(self.geom_diam_spin.value())
        self.geom_size_value_label.setText(f"{diam:.1f} mm".replace(".", ","))
        self.geom_size_slider.blockSignals(True)
        try:
            self.geom_size_slider.setValue(int(round(diam * 10.0)))
        finally:
            self.geom_size_slider.blockSignals(False)

    def _render_scaling_diffs(self, result: Any) -> None:
        if not hasattr(self, "geom_diff_table"):
            return
        diffs = list(getattr(result, "changed_diffs", []) or [])
        if not diffs:
            self.geom_diff_table.setRowCount(1)
            note = (
                "Escalonamento ativo — nenhum valor alterado para esta peça."
                if result is not None and getattr(result.profile.scaling_policy, "enabled", False)
                else "Escalonamento desligado — ligue o toggle acima para ver os ajustes."
            )
            for col, text in enumerate(( "—", "Sem alterações", "valores-base", note)):
                self.geom_diff_table.setItem(0, col, QTableWidgetItem(text))
            return
        self.geom_diff_table.setRowCount(len(diffs))
        for row, diff in enumerate(diffs):
            cells = (
                f"Seg {diff.segment_index + 1} — {diff.segment_name}",
                diff.label,
                f"{diff.base_value:g} → {diff.adjusted_value:g} {diff.unit}",
                (f"{diff.rule} (limitado: {diff.clamped})" if diff.clamped else diff.rule),
            )
            for col, text in enumerate(cells):
                item = QTableWidgetItem(text)
                if col == 2:
                    item.setForeground(QColor("#ffd43b"))
                item.setToolTip(text)
                self.geom_diff_table.setItem(row, col, item)

    def _reset_scaling_panels(self, summary_text: str) -> None:
        if hasattr(self, "geom_scaling_summary_label"):
            self.geom_scaling_summary_label.setText(summary_text)
        if hasattr(self, "geom_diff_table"):
            self.geom_diff_table.setRowCount(0)
        if hasattr(self, "geom_scaling_chart"):
            self.geom_scaling_chart.set_data(ScalingPolicy(), 0.0)
        self._sync_size_slider()

    @Slot()
    def _on_geometry_changed(self, *_args: Any) -> None:
        if self._loading_geometry:
            return
        self._refresh_geometry_fields()
        self._refresh_profile_selection_for_piece()
        self._update_geometry_preview()

    def _update_geometry_preview(self, profile: Profile | None = None) -> None:
        if not hasattr(self, "geom_preview_label"):
            return
        self._refresh_soak_rule_inputs()
        self._sync_material_buttons()
        self._refresh_catalog_piece_state()
        if profile is None:
            profile = self.current_profile()
        if profile is None:
            self.geom_info_label.setText("—")
            self.geom_preview_label.setText("—")
            self._reset_scaling_panels("Selecione um perfil para ver o escalonamento.")
            self._render_overview_material(None)
            self._render_overview_process(None)
            self._render_overview_preview(None)
            self._render_carburizing_panel(None)
            self._refresh_cad_control_states()
            return
        pending = self._cad_pending_inspection
        spec: WorkpieceSpec | None = None
        try:
            spec = self._panel_workpiece()
            info = (
                f"<b>{spec.material_liga}</b> — massa {spec.massa_efetiva_kg:.3f} kg "
                f"({'sobrescrita' if spec.massa_override else 'calculada'}) • seção "
                f"{spec.espessura_secao_efetiva_mm:.2f} mm ({spec.secao_critica_in:.3f} in) • "
                f"massa térmica relativa {spec.massa_termica_relativa:.2f}×"
            )
            self.geom_info_label.setStyleSheet("color: #51cf66; font-size: 12px;")
            self.geom_info_label.setText(info)
            self.geom_mass_auto_label.setText(f"automático: {spec.massa_calculada_kg:.3f} kg")
            self.geom_thick_auto_label.setText(f"automática: {spec.secao_critica_estimada_mm:.2f} mm")
        except ValueError as exc:
            self.geom_info_label.setStyleSheet("color: #ff6b6b; font-size: 12px;")
            self.geom_info_label.setText(f"Peça inválida: {exc}")
        if pending is not None:
            self.geom_info_label.setStyleSheet("color: #ffb74d; font-size: 12px;")
            self.geom_info_label.setText(
                "Peça 2D aguardando extrusão em mm — volume, massa e seção serão calculados ao informar o valor."
            )
        elif spec is not None:
            self._set_origin_label(spec)
            notes = " • ".join(self._cad_notes)
            if spec.is_cad:
                text = spec.cad_metrics_summary_pt() + (f" • {notes}" if notes else "")
                self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
                self.geom_cad_summary_label.setText(text)
            elif self._cad_spec_template is not None and self._cad_spec_template.is_cad:
                template = self._cad_spec_template
                text = "CAD importado inativo (geometria manual selecionada): " + template.cad_metrics_summary_pt()
                if notes:
                    text += f" • {notes}"
                self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
                self.geom_cad_summary_label.setText(text)
            else:
                self.geom_cad_summary_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
                self.geom_cad_summary_label.setText(
                    "Importe um arquivo STL/STEP/DXF/SVG para calcular volume, área superficial, "
                    "bbox, massa, S/V e seção crítica."
                )
        else:
            self._set_origin_label(None)
        try:
            configured, result = self._configured_profile_and_preview(profile)
        except ValueError as exc:
            self.geom_preview_label.setStyleSheet("color: #ff6b6b; font-size: 12px;")
            self.geom_preview_label.setText(f"Prévia indisponível: {exc}")
            self._reset_scaling_panels("Prévia indisponível — verifique a peça/geometria.")
            self._render_overview_material(profile)
            self._render_overview_process(profile)
            self._render_overview_preview(None)
            self._refresh_cad_control_states()
            return

        base_segs = configured.segments
        eff_segs = result.profile.segments
        adjusted = set(result.adjusted_segments)
        lines: list[str] = ["<b>Prévia recalculada</b>"]
        for i, seg in enumerate(eff_segs):
            base_seg = base_segs[i]
            mark = " <span style='color:#ff922b;'><b>● AJUSTADO</b></span>" if i in adjusted else ""
            text = (
                f"Seg {i + 1}: {base_seg.target_c:g} °C @ {seg.ramp_rate_c_h:g} °C/h"
                + (f" + patamar {seg.soak_min:g} min" if seg.soak_min > 0 else "")
            )
            if float(getattr(seg, "soak_delay_min", 0.0)) > 0.0:
                text += f" (+atraso {seg.soak_delay_min:g} min)"
            if i == len(eff_segs) - 1 and seg.controlled_cooling:
                text += f" + resfr. {seg.cooling_rate_c_h:g} °C/h até {seg.cooling_end_c:g} °C"
            if i in adjusted:
                text = f"<span style='color:#ff922b;'>{text}</span>"
            lines.append(text + mark)

        if result.changed_diffs:
            lines.append("<b>Ajustes (base → ajustado):</b>")
            for diff in result.changed_diffs:
                lines.append(f"• {diff.format_pt()}")
        elif result.profile.scaling_policy.enabled:
            lines.append("Escalonamento ativo, sem alterações nos valores-base.")
        else:
            lines.append("Escalonamento desligado — usando valores-base do perfil.")

        if result.quench_alert:
            lines.append(f"<span style='color:#ff8787;'><b>⚠ {result.quench_alert}</b></span>")

        gains, window, band = resolve_load_tuning(
            configured, self._gains_from_widgets(), float(self.ssr_spin.value())
        )
        band_txt = band.name if band is not None else "ganhos manuais/UI"
        factor = 1.0
        if configured.workpiece is not None:
            factor = SafetyConfig().load_scale_for_mass(configured.workpiece.massa_efetiva_kg)
        lines.append(
            f"Ganhos efetivos: Kp={gains.kp:g}, Ki={gains.ki:g}, Kd={gains.kd:g}, SSR={window:g} s ({band_txt}); "
            f"limites de segurança ×{factor:.2f}"
        )
        lines.append(f"<b>Tempo total estimado (fases controladas): {format_duration_pt(result.total_duration_s)}</b>")
        self.geom_preview_label.setStyleSheet("color: #cbd5e1; font-size: 12px;")
        self.geom_preview_label.setText("<br>".join(lines))
        self._render_scaling_diffs(result)
        thickness_mm = 0.0
        if spec is not None:
            thickness_mm = float(spec.espessura_secao_efetiva_mm)
        elif configured.workpiece is not None:
            thickness_mm = float(configured.workpiece.espessura_secao_efetiva_mm)
        self.geom_scaling_chart.set_data(result.profile.scaling_policy, thickness_mm)
        self._sync_size_slider()
        if result.profile.scaling_policy.enabled:
            preset_label = self.geom_preset_combo.currentText() if hasattr(self, "geom_preset_combo") else ""
            summary_text = (
                f"<b>Escalonamento ativo</b> ({preset_label}) — "
                f"{len(result.adjusted_segments)} segmento(s) ajustado(s) • duração "
                f"{format_duration_pt(result.base_duration_s)} → {format_duration_pt(result.total_duration_s)}"
            )
            if result.quench_alert:
                summary_text += f"<br><span style='color:#ff8787;'><b>⚠ {result.quench_alert}</b></span>"
            self.geom_scaling_summary_label.setText(summary_text)
        else:
            self.geom_scaling_summary_label.setText(
                "Escalonamento desligado — <b>valores-base do perfil</b>. "
                "Ligue o toggle para escalar pela peça (todos os segmentos, nesta sessão)."
            )
        self._render_overview_material(profile)
        self._render_overview_process(profile)
        self._render_overview_preview(profile, result)
        self._render_carburizing_panel(profile)
        self._refresh_cad_control_states()

    def _render_overview_material(self, profile: Profile | None = None) -> None:
        """Cartão de material selecionado no viewport (liga, aplicação, densidade e perfis)."""
        if not hasattr(self, "overview_material_label"):
            return
        if profile is None:
            profile = self.current_profile()
        material = self._current_material()
        app_label = material_application_label(material)
        family_label = material_family_label(material)
        nominal = known_material_density_kg_m3(material)
        used = float(self.geom_density_spin.value())
        catalog = self._get_open_catalog()
        catalog_material = catalog.resolve_material(material) if catalog is not None else None
        if catalog_material is not None:
            family_label = catalog_material.material_family_label_pt
        display_material = html_escape(material)
        if catalog_material is not None and catalog_material.canonical_name:
            canonical = catalog_material.canonical_name.strip()
            if canonical and canonical != material:
                display_material = (
                    f"{html_escape(canonical)} "
                    f"<span style='font-size:11px; color:#9fb3c8;'>({html_escape(material)})</span>"
                )
        lines = [
            f"<span style='color:#9fb3c8;'>Liga:</span> "
            f"<span style='font-size:15px; font-weight:700; color:#f1f5f9;'>{display_material}</span>"
            f" <span style='color:#9fb3c8;'>·</span> "
            f"<span style='color:#7dd3fc; font-weight:600;'>{html_escape(app_label)}</span>"
            f" <span style='color:#9fb3c8;'>·</span> "
            f"<span style='color:#94a3b8;'>Família:</span> "
            f"<span style='color:#cbd5e1; font-weight:600;'>{html_escape(family_label)}</span>"
        ]
        if nominal is None:
            lines.append(
                f"<span style='color:#9fb3c8;'>Densidade nominal:</span> liga personalizada (não tabelada) · "
                f"<span style='color:#9fb3c8;'>em uso:</span> <b>{used:g} kg/m³</b>"
            )
        elif abs(used - nominal) > 0.5:
            lines.append(
                f"<span style='color:#9fb3c8;'>Densidade nominal:</span> <b>{nominal:g} kg/m³</b> · "
                f"<span style='color:#ff922b;'>em uso: {used:g} kg/m³ (ajustada)</span>"
            )
        else:
            lines.append(
                f"<span style='color:#9fb3c8;'>Densidade nominal:</span> <b>{nominal:g} kg/m³</b>"
            )
        matching = [
            item
            for item in getattr(self, "_profile_catalog", [])
            if self._profile_matches_material(item["profile"], material)
        ]
        if matching:
            names = [str(item["name"]) for item in matching]
            lines.append(
                f"<span style='color:#9fb3c8;'>Perfis cadastrados:</span> {len(names)}"
            )
            self.overview_material_label.setToolTip("\n".join(names))
        else:
            lines.append("Nenhum perfil cadastrado para esta liga.")
            self.overview_material_label.setToolTip("")
        self.overview_material_label.setText("<br>".join(lines))

        # Badge compacto de proveniência/licença do catálogo aberto; detalhes no tooltip.
        if catalog is not None and catalog_material is not None:
            license_short = catalog_material.license.split("(")[0].strip().rstrip(";,")
            badge = (
                f"{catalog_material.canonical_name} ({catalog_material.id}) · "
                f"catálogo {catalog.catalog_version} · {license_short} · indicativo"
            )
            self.overview_provenance_badge.setText(badge)
            self.overview_provenance_badge.setToolTip(
                f"Família: {catalog_material.material_family_label_pt}\n"
                f"Fonte: {catalog_material.source_name}\n"
                f"Referência: {catalog_material.standard_ref}\n"
                f"Licença: {catalog_material.license}\n"
                f"Registro: {catalog.data_source_ref}\n"
                f"Notas: {catalog_material.notes}"
            )
            warnings = list(catalog_material.safety_warnings)
            if profile is not None and profile.max_target_c > catalog_material.temp_max_c:
                warnings.insert(
                    0,
                    f"Temperatura-alvo máxima do perfil {profile.max_target_c:g} °C acima da faixa "
                    f"típica indicativa da liga ({catalog_material.temp_min_c:g}–"
                    f"{catalog_material.temp_max_c:g} °C).",
                )
            if catalog_material.is_indicative or catalog_material.requires_user_validation:
                warnings.append(
                    "Valores indicativos do catálogo aberto: requer validação do usuário "
                    "em norma/fabricante antes do uso."
                )
            if warnings:
                highlight_idx = 0
                for idx, warning in enumerate(warnings):
                    low = warning.lower()
                    if "insuficiente" in low or "termopar" in low or "0,5%" in low:
                        highlight_idx = idx
                        break
                highlight = warnings[highlight_idx]
                if len(warnings) == 1:
                    safety_text = (
                        f"<b>⚠ Segurança / validação:</b><br>"
                        f"• {html_escape(highlight)}"
                    )
                else:
                    safety_text = (
                        f"<b>⚠ Segurança / validação ({len(warnings)} avisos · requer validação):</b><br>"
                        f"• {html_escape(highlight)} "
                        f"<span style='color:#9fb3c8;'>· +{len(warnings) - 1} (veja o tooltip)</span>"
                    )
                self.overview_safety_label.setText(safety_text)
                self.overview_safety_label.setToolTip(
                    "\n".join(f"• {w}" for w in warnings)
                )
            else:
                self.overview_safety_label.setText("")
                self.overview_safety_label.setToolTip("")
            self.overview_safety_label.setVisible(bool(warnings))
        else:
            self.overview_provenance_badge.setText(
                "Fora do catálogo aberto — liga/perfil personalizado sem proveniência catalogada."
            )
            self.overview_provenance_badge.setToolTip("")
            self.overview_safety_label.setText(
                "<b>⚠ Segurança / validação:</b> confirme densidade, faixa térmica e processo "
                "em norma/fabricante antes de usar; não há dados de catálogo para esta liga."
            )
            self.overview_safety_label.setToolTip(
                "Confirme densidade, faixa térmica e processo em norma/fabricante antes de usar."
            )
            self.overview_safety_label.setVisible(True)

    def _render_overview_process(self, profile: Profile | None) -> None:
        """Descrição/normas e avisos do processo selecionado no viewport."""
        if not hasattr(self, "overview_description_label"):
            return
        if profile is None:
            self.overview_description_label.setText(
                "Selecione um perfil para ver as instruções do processo."
            )
            self.overview_description_label.setToolTip("")
            return
        description = (profile.description or "").strip()
        if not description:
            description = "Sem descrição cadastrada para este perfil."
        html_lines: list[str] = []
        for raw_line in description.splitlines():
            line = html_escape(raw_line.strip())
            if not line:
                html_lines.append("<br>")
            elif "ATENÇÃO" in raw_line.upper() or "⚠" in raw_line or "NÃO" in raw_line.upper()[:12]:
                html_lines.append(
                    f"<span style='color:#ffd43b;'><b>{line}</b></span><br>"
                )
            else:
                html_lines.append(f"{line}<br>")
        self.overview_description_label.setText("".join(html_lines))
        self.overview_description_label.setToolTip(description)

    def _render_overview_preview(self, profile: Profile | None, result: Any = None) -> None:
        """Preview geral do ciclo no viewport (curva teórica já escalonada)."""
        if not hasattr(self, "overview_plot"):
            return
        if profile is None:
            self.overview_plot.set_profile(None)
            self.overview_preview_caption.setText(
                "Selecione um perfil para ver a curva teórica do ciclo."
            )
            return
        shown = profile
        adjusted: list[int] = []
        if result is not None and hasattr(result, "profile"):
            shown = result.profile
            adjusted = list(getattr(result, "adjusted_segments", []) or [])
        self.overview_plot.set_profile(shown, adjusted_segments=adjusted)
        bits = [f"Curva teórica de <b>{html_escape(profile.name)}</b>"]
        if adjusted:
            bits.append(f"{len(adjusted)} segmento(s) ajustado(s) pela geometria/massa")
        elif getattr(getattr(shown, "scaling_policy", None), "enabled", False):
            bits.append("escalonamento ativo sem alterações")
        else:
            bits.append("sem escalonamento")
        bits.append(f"T<sub>máx</sub> {profile.max_temp_c:g} °C")
        self.overview_preview_caption.setText(" • ".join(bits) + ".")

    @Slot(int)
    def _on_profile_selected(self, _index: int) -> None:
        profile = self.current_profile()
        if profile is None:
            self.profile_summary.setText("Nenhum perfil selecionado.")
            self._loading_geometry = True
            try:
                self.geom_info_label.setText("—")
                self.geom_preview_label.setText("—")
                self.plot.set_profile(None)
                self._render_overview_material(None)
                self._render_overview_process(None)
                self._render_overview_preview(None)
                self._render_carburizing_panel(None)
            finally:
                self._loading_geometry = False
            return
        self._load_geometry_from_profile(profile)
        self._render_profile_summary(profile)
        self.plot.set_profile(profile)
        self._render_carburizing_panel(profile)
        selected_file = self._current_profile_file()
        if selected_file and hasattr(self, "catalog_tree"):
            self.catalog_tree.select_profile_file(selected_file)
        if selected_file:
            self._sync_guided_selector_to_profile(selected_file)

    def _render_profile_summary(self, profile: Profile) -> None:
        parts = [
            f"<span style='font-size:15px; font-weight:700; color:#f1f5f9;'>"
            f"{html_escape(profile.name)}</span>"
        ]
        seg_bits = []
        for i, seg in enumerate(profile.segments):
            bit = f"{seg.target_c:g} °C @ {seg.ramp_rate_c_h:g} °C/h"
            if seg.soak_min > 0:
                bit += f" · patamar {seg.soak_min:g} min"
            if seg.controlled_cooling and i == len(profile.segments) - 1:
                bit += f" · resfr. {seg.cooling_rate_c_h:g} °C/h até {seg.cooling_end_c:g} °C"
            seg_bits.append(f"<span style='color:#9fb3c8;'>{i + 1}.</span> {bit}")
        if seg_bits:
            parts.append("<br>".join(seg_bits))
        parts.append(
            f"<span style='color:#9fb3c8;'>T<sub>máx</sub> do perfil:</span> "
            f"<b>{profile.max_temp_c:g} °C</b>"
        )
        # Linhas estruturadas do cartão Processo (paridade com a ficha).
        _taxonomy = " › ".join(
            part.strip() for part in str(profile.taxonomy_path or "").split(">") if part.strip()
        )
        if _taxonomy:
            parts.append(
                f"<span style='color:#9fb3c8;'>Processo › finalidade:</span> "
                f"{html_escape(_taxonomy)}"
            )
        parts.append(
            f"<span style='color:#9fb3c8;'>Duração estimada (base):</span> "
            f"{format_duration_pt(estimate_profile_duration_s(profile))} · "
            f"<span style='color:#9fb3c8;'>{len(profile.segments)} segmento(s)</span>"
        )
        _medium = " · ".join(
            value
            for value in (profile.cooling_medium or "", profile.atmosphere or "")
            if value
        )
        parts.append(
            f"<span style='color:#9fb3c8;'>Meio / atmosfera:</span> "
            f"{html_escape(_medium) if _medium else 'não informado no perfil'}"
        )
        if getattr(profile, "soak_rule_min_per_mm", None):
            parts.append(
                f"<span style='color:#9fb3c8;'>Regra de patamar:</span> "
                f"≥ {float(profile.soak_rule_min_per_mm):g} min/mm de seção"
            )
        scaling_on = bool(
            self.geom_scale_check.isChecked()
            or (profile.scaling_policy is not None and profile.scaling_policy.enabled)
        )
        if scaling_on:
            parts.append("<span style='color:#ff922b;'><b>Escalonamento por geometria/massa ativo</b></span>")
        method_note = self._profile_method_summary_html(profile)
        if method_note:
            parts.append(method_note)
        self.profile_summary.setText("<br>".join(parts))

    @Slot()
    def _on_edit_selected_profile(self) -> None:
        profile = self.current_profile()
        if profile is None:
            return
        self.editor.load_profile(profile)
        if self._current_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value):
            self._show_view("editor")
        elif self._current_view() == "editor":
            self._show_view("overview")

    @Slot(object)
    def _on_profile_saved(self, profile: Profile) -> None:
        saved_filename = ""
        saved_path = getattr(self.editor, "last_saved_path", None)
        if saved_path is not None:
            saved_filename = Path(saved_path).name
        key = profile_list_key(saved_filename, profile.name)
        known_keys = {self._profile_list_key(item) for item in self._profile_catalog}
        changed = False
        if key in self.profile_list_prefs.hidden:
            # Perfil salvo pelo editor volta a ficar visível na lista principal.
            self.profile_list_prefs.hidden.discard(key)
            changed = True
        if key not in known_keys and key in self.profile_list_prefs.favorites:
            # Novo perfil entra visível e sem favorito.
            self.profile_list_prefs.favorites.discard(key)
            changed = True
        if changed:
            self._persist_profile_list_preferences()
        self._load_profiles(select_name=profile.name)
        self.statusBar().showMessage(f"Perfil salvo: {profile.name}", 5000)

    # ---- conexão / drivers -----------------------------------------------------
    def _current_driver_profile(self) -> DriverProfile | None:
        profile_id = self.hardware_profile_combo.currentData()
        if not profile_id:
            return None
        return self._driver_profiles.get(str(profile_id))

    def _populate_hardware_profiles(self, select_profile_id: str | None = None) -> None:
        family = self.hardware_family_combo.currentData()
        try:
            self._driver_profiles = load_driver_profiles()
        except Exception:
            self._driver_profiles = {}
        defaults = {"simulation": "simulated_furnace", "mcu": "esp32", "pid_controller": "modbus_generic"}
        wanted = select_profile_id or defaults.get(str(family), "")
        profiles = sorted(
            (p for p in self._driver_profiles.values() if p.family == family),
            key=lambda p: p.display_name.lower(),
        )
        self.hardware_profile_combo.blockSignals(True)
        self.hardware_profile_combo.clear()
        selected_index = 0
        for idx, prof in enumerate(profiles):
            self.hardware_profile_combo.addItem(prof.display_name, prof.profile_id)
            if prof.profile_id == wanted:
                selected_index = idx
        if profiles:
            self.hardware_profile_combo.setCurrentIndex(selected_index)
        self.hardware_profile_combo.blockSignals(False)
        self._on_hardware_profile_changed(self.hardware_profile_combo.currentIndex())

    @Slot(int)
    def _on_hardware_family_changed(self, _index: int) -> None:
        if getattr(self, "_connected", False):
            return
        self._populate_hardware_profiles()

    @Slot(int)
    def _on_hardware_profile_changed(self, _index: int = 0) -> None:
        prof = self._current_driver_profile()
        if prof is None:
            return
        defaults = prof.defaults
        # Papéis suportados pelo perfil (FULL_LOOP / SUPERVISED_DUTY / READ_ONLY_MONITOR).
        self.hardware_role_combo.blockSignals(True)
        self.hardware_role_combo.clear()
        for role in prof.supported_roles:
            self.hardware_role_combo.addItem(ROLE_LABELS_PT.get(role, role), role)
        idx = self.hardware_role_combo.findData(prof.default_role)
        if idx >= 0:
            self.hardware_role_combo.setCurrentIndex(idx)
        self.hardware_role_combo.blockSignals(False)
        self._refresh_catalog_piece_state()
        if getattr(self, "_connected", False):
            self._refresh_hardware_field_states()
            return
        if "port" in defaults and prof.transport == "serial":
            self.port_edit.setText(str(defaults.get("port")))
        if defaults.get("baudrate") is not None:
            bidx = self.baud_combo.findData(int(defaults["baudrate"]))
            if bidx >= 0:
                self.baud_combo.setCurrentIndex(bidx)
        parity = str(defaults.get("parity", "N")).upper()
        pidx = self.parity_combo.findData(parity)
        if pidx >= 0:
            self.parity_combo.setCurrentIndex(pidx)
        if defaults.get("slave_id") is not None:
            self.slave_spin.setValue(int(defaults["slave_id"]))
        host = prof.tcp_host or defaults.get("host")
        if host:
            self.host_edit.setText(str(host))
        tcp_port = prof.tcp_port
        if tcp_port:
            self.tcp_port_spin.setValue(int(tcp_port))
        self._refresh_hardware_field_states()
        self._update_hardware_info_label()

    @Slot(int)
    def _on_hardware_role_changed(self, _index: int) -> None:
        self._update_hardware_info_label()

    def _selected_role(self) -> str:
        prof = self._current_driver_profile()
        role = self.hardware_role_combo.currentData()
        if role:
            return str(role)
        return prof.default_role if prof is not None else DriverRole.SUPERVISED_DUTY.value

    def _update_hardware_info_label(self) -> None:
        prof = self._current_driver_profile()
        if prof is None:
            self.hardware_info_label.setText("")
            return
        role = self._selected_role()
        caps = prof.capabilities(role=role)
        lines = [
            f"{FAMILY_LABELS_PT.get(prof.family, prof.family)} · driver {prof.driver} · mapa {prof.register_map_version}",
            f"Canais: {caps.max_channels} — {caps.control_channel} + "
            f"{', '.join(caps.aux_channels) if caps.aux_channels else 'nenhum auxiliar'} | "
            f"termopar {'/'.join(caps.thermocouple_types)} [{caps.range_min_c:g}, {caps.range_max_c:g}] °C",
        ]
        extras = []
        if caps.supports_duty:
            extras.append("duty")
        if caps.supports_setpoint:
            extras.append("SP")
        if caps.pid_in_driver:
            extras.append("PID no controlador")
        if caps.local_watchdog_timeout_s:
            extras.append(f"watchdog local {caps.local_watchdog_timeout_s:g} s")
        if caps.max_payload_bytes:
            extras.append(f"payload ≤ {caps.max_payload_bytes} B")
        if extras:
            lines.append("Recursos: " + " · ".join(extras))
        for lim in prof.limitations:
            lines.append(f"• {lim}")
        self.hardware_info_label.setText("\n".join(lines))

    def _set_hardware_row_visible(self, visible: bool, *widgets: QWidget) -> None:
        for widget in widgets:
            widget.setVisible(bool(visible))

    def _refresh_hardware_field_states(self) -> None:
        prof = self._current_driver_profile()
        connected = bool(getattr(self, "_connected", False))
        if prof is None:
            for w in (self.hardware_family_combo, self.hardware_profile_combo, self.hardware_role_combo,
                      self.port_edit, self.baud_combo, self.parity_combo, self.slave_spin,
                      self.host_edit, self.tcp_port_spin, self.time_scale_combo, self.connect_btn,
                      self.test_comm_btn):
                w.setEnabled(False)
            for row in (
                (self.hw_port_label, self.port_edit),
                (self.hw_baud_label, self.baud_combo, self.hw_parity_label, self.parity_combo),
                (self.hw_slave_label, self.slave_spin),
                (self.hw_host_label, self.host_edit, self.hw_tcp_port_label, self.tcp_port_spin),
                (self.hw_time_label, self.time_scale_combo),
            ):
                self._set_hardware_row_visible(False, *row)
            return
        serial_link = prof.transport == "serial"
        tcp_link = prof.transport == "tcp"
        sim_link = prof.transport in ("simulation", "replay")
        modbus_link = (serial_link or tcp_link) and prof.driver in ("modbus_rtu", "modbus_tcp")
        self._set_hardware_row_visible(serial_link, self.hw_port_label, self.port_edit)
        self._set_hardware_row_visible(
            serial_link, self.hw_baud_label, self.baud_combo, self.hw_parity_label, self.parity_combo
        )
        self._set_hardware_row_visible(modbus_link, self.hw_slave_label, self.slave_spin)
        self._set_hardware_row_visible(
            tcp_link, self.hw_host_label, self.host_edit, self.hw_tcp_port_label, self.tcp_port_spin
        )
        self._set_hardware_row_visible(sim_link, self.hw_time_label, self.time_scale_combo)
        self.hardware_family_combo.setEnabled(not connected)
        self.hardware_profile_combo.setEnabled(not connected)
        self.hardware_role_combo.setEnabled(not connected)
        self.port_edit.setEnabled(not connected and serial_link)
        self.baud_combo.setEnabled(not connected and serial_link)
        self.parity_combo.setEnabled(not connected and serial_link)
        self.slave_spin.setEnabled(not connected and (serial_link or tcp_link) and prof.driver in ("modbus_rtu", "modbus_tcp"))
        self.host_edit.setEnabled(not connected and tcp_link)
        self.tcp_port_spin.setEnabled(not connected and tcp_link)
        self.time_scale_combo.setEnabled(not connected and sim_link)
        self.connect_btn.setEnabled(True)
        self.test_comm_btn.setEnabled(not connected)

    def _selected_profile_is_simulation(self) -> bool:
        prof = self._current_driver_profile()
        return bool(prof is not None and prof.transport in ("simulation", "replay"))

    def _build_selected_backend(self) -> DriverBackend:
        prof = self._current_driver_profile()
        if prof is None:
            raise ValueError("Nenhum modelo/controladora selecionado.")
        role = self._selected_role()
        defaults = prof.defaults
        kwargs: dict[str, Any] = {"role": role}
        if prof.transport == "serial":
            port = self.port_edit.text().strip()
            if not port:
                raise ValueError("Informe a porta serial (ex.: /dev/ttyUSB0 ou /dev/ttyACM0).")
            kwargs.update(
                port=port,
                baudrate=int(self.baud_combo.currentData()),
                parity=str(self.parity_combo.currentData()),
                timeout_s=float(defaults.get("timeout_s", 0.5)),
                retries=int(defaults.get("retries", 1)),
            )
            if prof.driver in ("modbus_rtu",):
                kwargs["slave_id"] = int(self.slave_spin.value())
        elif prof.transport == "tcp":
            host = self.host_edit.text().strip()
            if not host:
                raise ValueError("Informe o host/IP do controlador (TCP).")
            kwargs.update(
                host=host,
                tcp_port=int(self.tcp_port_spin.value()),
                timeout_s=float(defaults.get("timeout_s", 0.5)),
                retries=int(defaults.get("retries", 1)),
            )
            if prof.driver == "modbus_tcp":
                kwargs["slave_id"] = int(self.slave_spin.value())
        driver = create_driver(prof, **kwargs)
        return DriverBackend(driver)

    @Slot()
    def _on_backend_kind_changed(self, _index: int = 0) -> None:
        """Compatibilidade: atualiza os campos habilitados para o hardware atual."""
        self._refresh_hardware_field_states()

    @Slot()
    def _on_test_comm_clicked(self) -> None:
        if self._connected:
            return
        try:
            backend = self._build_selected_backend()
        except (ValueError, DriverConfigError) as exc:
            QMessageBox.warning(self, "Testar comunicação", str(exc))
            return
        self.test_comm_btn.setEnabled(False)
        try:
            backend.open()
            try:
                info = backend.test_communication()
            finally:
                backend.close()
        except Exception as exc:
            self.conn_status_label.setStyleSheet("color: #ff6b6b;")
            self.conn_status_label.setText(f"Teste de comunicação falhou: {exc}")
            self._refresh_hardware_field_states()
            return
        pv = info.get("pv_c")
        parts = []
        if info.get("ok") and pv is not None:
            parts.append(f"OK — PV {float(pv):.1f} °C")
        else:
            parts.append(f"Atenção — {info.get('fault') or 'leitura inválida'}")
        parts.append(f"ID {info.get('device_id') or '—'}")
        if info.get("firmware_version"):
            parts.append(f"FW {info['firmware_version']}")
        channels = info.get("channels") or {}
        if len(channels) > 1:
            ch_txt = ", ".join(
                f"{name}={val.get('temp_c'):.1f} °C" if isinstance(val.get("temp_c"), (int, float)) else f"{name}=falha"
                for name, val in channels.items()
            )
            parts.append(f"Canais: {ch_txt}")
        self.conn_status_label.setStyleSheet(
            "color: #51cf66; font-weight: bold;" if info.get("ok") else "color: #ffb74d; font-weight: bold;"
        )
        self.conn_status_label.setText(" | ".join(parts))
        self._refresh_hardware_field_states()

    @Slot()
    def _on_connect_clicked(self) -> None:
        if self._connected:
            self.worker.disconnect_backend()
            return
        try:
            backend = self._build_selected_backend()
        except (ValueError, DriverConfigError) as exc:
            QMessageBox.warning(self, "Conexão", str(exc))
            return
        self.connect_btn.setEnabled(False)
        self.test_comm_btn.setEnabled(False)
        self.conn_status_label.setStyleSheet("color: #8ea1b5;")
        self.conn_status_label.setText("Conectando...")
        self.worker.connect_backend(backend)

    @Slot(bool, str)
    def _on_backend_status(self, connected: bool, message: str) -> None:
        self._connected = connected
        self.connect_btn.setText("Desconectar" if connected else "Conectar")
        set_widget_variant(self.connect_btn, "danger-soft" if connected else "primary")
        if connected:
            self.conn_status_label.setStyleSheet("color: #51cf66; font-weight: bold;")
        else:
            self.conn_status_label.setStyleSheet("color: #ff6b6b;" if "Falha" in message or "perdida" in message else "color: #8ea1b5;")
        self.conn_status_label.setText(message)
        self._refresh_hardware_field_states()
        self._refresh_controls()
        if connected and self._pending_resume is not None:
            QTimer.singleShot(0, self._continue_pending_resume)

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

    # ---- cementação em caixa: pré-voo, retomada e disco ----------------------
    def _preflight_items_for(self, profile: Profile) -> list[str]:
        carb = profile.carburizing
        if carb is not None and carb.preflight_items:
            return list(carb.preflight_items)
        return list(DEFAULT_PREFLIGHT_ITEMS)

    def _rebuild_preflight_checklist(self, items: list[str]) -> None:
        key = tuple(items)
        if key == self._preflight_items_key and self._preflight_checks:
            return
        self._preflight_items_key = key
        for cb in self._preflight_checks:
            self.carb_checklist_layout.removeWidget(cb)
            cb.setParent(None)
            cb.deleteLater()
        self._preflight_checks = []
        for text in items:
            cb = QCheckBox(text)
            cb.setChecked(False)
            cb.setStyleSheet("font-size: 11px;")
            cb.toggled.connect(self._on_preflight_changed)
            self.carb_checklist_layout.addWidget(cb)
            self._preflight_checks.append(cb)

    def _reset_preflight_checks(self) -> None:
        for cb in self._preflight_checks:
            cb.blockSignals(True)
            cb.setChecked(False)
            cb.blockSignals(False)
        self.carb_seal_ack_check.blockSignals(True)
        self.carb_seal_ack_check.setChecked(False)
        self.carb_seal_ack_check.blockSignals(False)
        self._refresh_contextual_ui()

    def _preflight_ready(self) -> bool:
        return (
            bool(self._preflight_checks)
            and all(cb.isChecked() for cb in self._preflight_checks)
            and self.carb_seal_ack_check.isChecked()
        )

    def _configured_carburizing_profile(
        self, profile: Profile
    ) -> tuple[Profile, float]:
        """Perfil configurado (com peça/escalonamento) e duração total estimada."""
        try:
            configured, preview = self._configured_profile_and_preview(profile)
            return configured, float(preview.total_duration_s)
        except ValueError:
            return profile, 0.0

    def _render_carburizing_panel(self, profile: Profile | None) -> None:
        if not hasattr(self, "carb_status_label"):
            return
        carb = profile.carburizing if profile is not None else None
        is_carb = bool(profile is not None and (profile.is_carburizing or carb is not None))
        for widget in (
            self.carb_checklist_title,
            self.carb_checklist_host,
            self.carb_seal_ack_check,
            self.carb_estimate_label,
            self.carb_live_label,
            self.carb_disclaimer_label,
        ):
            widget.setVisible(is_carb)
        if not is_carb:
            self.carb_live_label.setText("")
        if profile is None or not is_carb:
            self._preflight_profile_name = None
            self._last_cycle_duration_s = 0.0
            if profile is None:
                self.carb_status_label.setText("Selecione um perfil de cementação em caixa.")
            else:
                duration_s = 0.0
                try:
                    _, duration_s = self._configured_carburizing_profile(profile)
                except Exception:
                    duration_s = 0.0
                self._last_cycle_duration_s = duration_s
                self.carb_status_label.setText(
                    f"Perfil selecionado ('{profile.name}') não é de cementação em caixa; "
                    "o pré-voo de cementação não se aplica."
                )
            self.carb_status_label.setStyleSheet("color: #a9bccf; font-size: 11px;")
            self._update_disk_space_label(self._last_cycle_duration_s)
            self._refresh_contextual_ui()
            return

        items = self._preflight_items_for(profile)
        self._rebuild_preflight_checklist(items)
        profile_changed = self._preflight_profile_name != profile.name
        if profile_changed:
            self._preflight_profile_name = profile.name
            self._reset_preflight_checks()
            # Ao escolher um perfil de cementação, abre o pré-voo na Visão geral.
            self.section_carburizing.set_expanded(True)

        configured, duration_s = self._configured_carburizing_profile(profile)
        self._last_cycle_duration_s = duration_s
        depth_mm = estimate_profile_case_depth_mm(configured)
        target = carb.case_depth_target_mm if carb is not None else None
        target_txt = (
            f" <span style='color:#4ade80;'>(alvo {target:.2f} mm)</span>"
            if target is not None
            else ""
        )
        n_seg = len(profile.segments)
        self.carb_status_label.setStyleSheet("color: #c4d2e0; font-size: 11px;")
        self.carb_status_label.setText(
            f"<b>Ciclo de cementação em caixa:</b> {format_duration_pt(duration_s)} no total "
            f"({n_seg} segmento{'s' if n_seg != 1 else ''}).<br>"
            f"Camada cementada indicativa: <b>≈ {depth_mm:.2f} mm</b> {target_txt}<br>"
            f"<span style='color:#7f96ad;'>d ∝ √t — confirmar por metalografia/amostra de teste.</span>"
        )
        strategies = sorted({str(seg.soak_strategy) for seg in profile.segments})
        self.carb_estimate_label.setText(
            f"Estratégia de patamar: {', '.join(strategies)} • "
            f"duração exata em relógio monotônico (sem drift) • "
            f"checkpoint atômico e retomada manual após queda de energia."
        )
        self._update_disk_space_label(duration_s)
        self._refresh_contextual_ui()

    def _update_disk_space_label(self, duration_s: float) -> None:
        if not hasattr(self, "disk_space_label"):
            return
        free = CsvLogger.disk_free_bytes(self.logs_dir)
        # CSV de 8 colunas ~ 90 B/linha a 4 Hz (CONTROL_PERIOD_S = 0,25 s).
        csv_bytes_per_s = 90.0 * 4.0
        estimate_bytes = int(max(0.0, float(duration_s)) * csv_bytes_per_s)
        free_gb = free / 1e9
        est_mb = estimate_bytes / 1e6
        max_bytes = int(getattr(self.worker, "_log_max_bytes", 0) or 0)
        retention = int(getattr(self.worker, "_log_retention_files", 0) or 0)
        if max_bytes > 0:
            rotation_txt = (
                f"rotação a cada {max_bytes / 1e6:.1f} MB, retenção de {retention} arquivo(s)"
            )
        else:
            rotation_txt = "sem rotação por tamanho"
        low = free < max(200_000_000, estimate_bytes * 2)
        text = (
            f"Espaço em disco ({self.logs_dir}): {free_gb:.2f} GB livres • "
            f"CSV estimado do ciclo: {est_mb:.1f} MB ({rotation_txt})."
        )
        if low:
            text += (
                " ⚠ Espaço em disco insuficiente para o ciclo com folga — "
                "libere espaço ou altere o diretório de logs."
            )
        self.disk_space_label.setText(text)
        self.disk_space_label.setStyleSheet(
            "color: #c92a2a; font-size: 11px; font-weight: bold;"
            if low
            else "color: #a9bccf; font-size: 11px;"
        )
        if hasattr(self, "telemetry_log_label") and hasattr(self, "log_path_label"):
            path_txt = self.log_path_label.text().strip() or "—"
            self.telemetry_log_label.setText(f"Log CSV ativo: {path_txt}\n{text}")
            self.telemetry_log_label.setStyleSheet(
                "color: #c92a2a; font-size: 11px; font-weight: bold;"
                if low
                else "color: #8ea1b5; font-size: 11px;"
            )

    @Slot()
    def _on_start_clicked(self) -> None:
        profile = self.current_profile()
        if profile is None:
            QMessageBox.warning(self, "Iniciar", "Selecione um perfil válido.")
            return
        try:
            profile.validated()
            configured, preview = self._configured_profile_and_preview(profile)
        except ValueError as exc:
            QMessageBox.warning(self, "Iniciar", f"Perfil/peça inválido:\n{exc}")
            return
        if not self._connected:
            QMessageBox.warning(self, "Iniciar", "Conecte o backend (simulador ou serial) antes de iniciar.")
            return
        if self._current_state == FurnaceState.FAULT.value:
            QMessageBox.warning(self, "Iniciar", "Falha ativa: verifique o forno e use 'Resetar falha' antes de iniciar.")
            return
        is_carburizing = bool(profile.is_carburizing or configured.is_carburizing)
        if is_carburizing:
            self._render_carburizing_panel(profile)
            if not self._preflight_ready():
                if not self.section_carburizing.is_expanded():
                    self.section_carburizing.toggle()
                QMessageBox.warning(
                    self,
                    "Pré-voo de cementação em caixa",
                    "Antes de iniciar o ciclo de cementação, marque todos os itens do checklist de "
                    "pré-voo e confirme a vedação da caixa na seção 'Cementação em caixa (pré-voo)'.",
                )
                return
        if self.manual_check.isChecked():
            self.manual_check.setChecked(False)
        extra = ""
        if self._selected_profile_is_simulation():
            extra = f"\nAceleração da simulação: {self.time_scale_combo.currentText()}."
        adjust_lines = preview.changed_lines_pt()
        adjust_text = ""
        if adjust_lines:
            shown = adjust_lines[:10]
            adjust_text = "\n\nAjustes de escalonamento (valor base → ajustado):\n" + "\n".join(f"• {ln}" for ln in shown)
            if len(adjust_lines) > len(shown):
                adjust_text += f"\n• ... e mais {len(adjust_lines) - len(shown)} ajustes."
        elif configured.scaling_policy.enabled:
            adjust_text = "\n\nEscalonamento ativo (sem alterações em relação aos valores-base)."
        alert_text = f"\n\n⚠ {preview.quench_alert}" if preview.quench_alert else ""
        _task_record = self._current_task_record()
        if not _task_record.task_id:
            alert_text += "\n\n⚠ ID do lote/peça não informado (rastreabilidade incompleta; opcional)."
        elif _task_record.task_id:
            alert_text += f"\n\nTarefa: {_task_record.task_id}" + (
                f" · executante {_task_record.operator}" if _task_record.operator else ""
            )
        if is_carburizing:
            depth_mm = estimate_profile_case_depth_mm(configured)
            alert_text += (
                f"\n\nPré-voo de cementação confirmado ({len(self._preflight_checks)} itens + vedação).\n"
                f"Camada cementada indicativa: ≈ {depth_mm:.2f} mm (d ∝ √t).\n"
                f"⚠ {CASE_DEPTH_DISCLAIMER_PT}"
            )
        total_text = f"\nTempo total estimado: {format_duration_pt(preview.total_duration_s)}."
        if not self._confirm(
            "Iniciar perfil",
            f"Iniciar '{configured.name}'?\n\nO forno passará a aquecer conforme o perfil.{total_text}{adjust_text}{alert_text}{extra}\n\n"
            "Confirme que o corte físico independente (contator/termostato limite) está operante.",
        ):
            return
        self._completed_profile_name = ""
        self.fault_banner.setVisible(False)
        self.plot.clear(configured.name, configured.max_temp_c)
        if hasattr(self, "telem_end_label"):
            self.telem_end_label.setText("Telemetria ativa — aguardando a primeira amostra do ciclo…")
        self.plot.set_profile(configured)
        self.worker.set_gains(self._gains_from_widgets())
        self.worker.set_ssr_window(float(self.ssr_spin.value()))
        box_seal_ack = bool(
            (not is_carburizing)
            or (self.carb_seal_ack_check.isChecked() and self._preflight_ready())
        )
        self.worker.start_profile(
            configured, box_seal_ack=box_seal_ack, task_record=_task_record
        )
        self._set_workflow_step(2, force=True)
        if is_carburizing:
            self._reset_preflight_checks()
        self._last_cycle_duration_s = float(preview.total_duration_s)
        self._last_disk_refresh = time.monotonic()
        self._update_disk_space_label(float(preview.total_duration_s))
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
    def _on_finish_clicked(self) -> None:
        if self._current_state not in (
            FurnaceState.RAMP.value,
            FurnaceState.SOAK.value,
            FurnaceState.COOL.value,
            FurnaceState.HOLD.value,
        ):
            return
        if not self._confirm(
            "Concluir ciclo",
            "Concluir o ciclo ativo manualmente?\n\n"
            "O perfil será encerrado como CONCLUÍDO (DONE), o setpoint será removido e o aquecedor "
            "será desligado (duty 0 %). O ciclo ficará registrado na telemetria como concluído pelo "
            "operador. Acompanhe o resfriamento físico fora do controlador e confira o corte físico "
            "independente.",
        ):
            return
        self.worker.finish_cycle()

    @Slot()
    def _on_abort_clicked(self) -> None:
        if not self._confirm(
            "Abortar ciclo",
            "Abortar o ciclo ativo?\n\n"
            "O setpoint será removido, o aquecedor será desligado (duty 0 %) e o controlador voltará "
            "para Aguardando (IDLE). A telemetria registrará o ciclo como abortado.",
        ):
            return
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
        self._awaiting_fault_checkpoint = True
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
            self._refresh_contextual_ui()

    @Slot(float)
    def _on_manual_spin_changed(self, value: float) -> None:
        ivalue = int(round(value))
        if self.manual_slider.value() != ivalue:
            self.manual_slider.blockSignals(True)
            self.manual_slider.setValue(ivalue)
            self.manual_slider.blockSignals(False)
        if self.manual_check.isChecked():
            self.worker.set_manual_override(True, float(value))
            self._refresh_contextual_ui()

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
        self._update_disk_space_label(self._last_cycle_duration_s)

    @Slot(str)
    def _on_log_path_changed(self, path: str) -> None:
        self.log_path_label.setText(path)
        self._update_disk_space_label(self._last_cycle_duration_s)

    # ---- documentos opcionais do ciclo (ficha / relatório de rampas) ---------
    def _reports_dir(self) -> Path:
        return default_reports_dir(self.logs_dir)

    def _document_format(self) -> str:
        try:
            return normalize_format(self.doc_format_combo.currentData())
        except ValueError:
            return "html"

    def _set_document_status(self, text: str, *, tone: str = "muted") -> None:
        colors = {"muted": "#64748b", "ok": "#2b8a3e", "error": "#c92a2a"}
        color = colors.get(tone, colors["muted"])
        self.doc_status_label.setStyleSheet(f"color: {color}; font-size: 11px;")
        self.doc_status_label.setText(text)
        self.statusBar().showMessage(text, 12000)

    @staticmethod
    def _resolve_document_target(path: str, fmt: str) -> tuple[Path, str]:
        target = Path(path).expanduser()
        suffix = target.suffix.lower()
        if suffix in (".html", ".htm"):
            return target, "html"
        if suffix in (".md", ".markdown"):
            return target, "md"
        if suffix == "":
            target = target.with_suffix(".md" if fmt == "md" else ".html")
        return target, fmt

    @Slot()
    def _on_generate_process_sheet(self) -> None:
        profile = self.current_profile()
        if profile is None:
            self._set_document_status("Ficha não gerada: nenhum perfil selecionado.", tone="error")
            return
        try:
            _configured, result = self._configured_profile_and_preview(profile)
            sheet = build_process_sheet(
                profile, result=result, task_record=self._current_task_record()
            )
        except (ValueError, TypeError) as exc:
            self._set_document_status(f"Ficha não gerada: {exc}", tone="error")
            return
        fmt = self._document_format()
        default_path = default_process_sheet_path(
            profile, fmt=fmt, reports_dir=self._reports_dir()
        )
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Salvar ficha de processo",
            str(default_path),
            FORMAT_FILE_FILTERS.get(fmt, "Documento (*)"),
        )
        if not chosen:
            self._set_document_status("Geração da ficha cancelada; nenhum arquivo foi gravado.")
            return
        target, chosen_fmt = self._resolve_document_target(chosen, fmt)
        try:
            saved = save_process_sheet(sheet, target, fmt=chosen_fmt)
        except (OSError, ValueError) as exc:
            self._set_document_status(f"Falha ao gravar a ficha: {exc}", tone="error")
            return
        self.last_document_path = saved
        self._set_document_status(
            f"Ficha de processo salva em {saved} ({chosen_fmt.upper()}).", tone="ok"
        )

    @Slot()
    def _on_generate_ramp_report(self) -> None:
        active_text = self.log_path_label.text().strip()
        csv_path: Path | None = None
        if active_text and active_text != "—":
            candidate = Path(active_text).expanduser()
            if candidate.is_file():
                csv_path = candidate
        if csv_path is None:
            start_dir = self.logs_dir if self.logs_dir.is_dir() else self.logs_dir.parent
            chosen_csv, _selected_filter = QFileDialog.getOpenFileName(
                self,
                "Selecionar CSV de telemetria",
                str(start_dir),
                "CSV de telemetria (*.csv);;Todos os arquivos (*)",
            )
            if not chosen_csv:
                self._set_document_status(
                    "Geração do relatório cancelada; nenhum arquivo foi gravado."
                )
                return
            csv_path = Path(chosen_csv)
        try:
            report = build_ramp_report_from_csv(
                csv_path, task_record=self._current_task_record()
            )
        except (OSError, ValueError, TypeError) as exc:
            self._set_document_status(f"Relatório não gerado: {exc}", tone="error")
            return
        fmt = self._document_format()
        default_path = default_ramp_report_path(
            csv_path, fmt=fmt, reports_dir=self._reports_dir()
        )
        chosen, _selected_filter = QFileDialog.getSaveFileName(
            self,
            "Salvar relatório de rampas",
            str(default_path),
            FORMAT_FILE_FILTERS.get(fmt, "Documento (*)"),
        )
        if not chosen:
            self._set_document_status(
                "Geração do relatório cancelada; nenhum arquivo foi gravado."
            )
            return
        target, chosen_fmt = self._resolve_document_target(chosen, fmt)
        try:
            saved = save_ramp_report(report, target, fmt=chosen_fmt)
        except (OSError, ValueError) as exc:
            self._set_document_status(f"Falha ao gravar o relatório: {exc}", tone="error")
            return
        self.last_document_path = saved
        self._set_document_status(
            f"Relatório de rampas salvo em {saved} ({chosen_fmt.upper()}).", tone="ok"
        )

    @Slot(str)
    def _on_audio_alert_started(self, key: str) -> None:
        pattern = PATTERNS.get(key)
        if pattern is None:
            return
        colors = {
            3: ("#ffffff", "#c92a2a"),
            2: ("#212529", "#ffd43b"),
            1: ("#ffffff", "#2b8a3e"),
        }
        fg, bg = colors.get(pattern.priority, ("#212529", "#e9ecef"))
        self.alert_indicator_label.setText(
            f"Alerta sonoro — {pattern.label_pt}: {pattern.description_pt()}"
        )
        self.alert_indicator_label.setToolTip(f"{pattern.use_pt}\n{ALERT_STANDARDS_PT}")
        self.alert_indicator_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border-radius: 6px; "
            "padding: 2px 8px; font-size: 11px; font-weight: 700;"
        )
        self.alert_indicator_label.setVisible(True)
        self.silence_alert_btn.setVisible(True)

    @Slot(str, bool)
    def _on_audio_alert_ended(self, key: str, acknowledged: bool) -> None:
        if acknowledged and self._current_state == FurnaceState.FAULT.value:
            self.alert_indicator_label.setText(
                "Alerta sonoro silenciado — falha ativa (aviso visual permanece)"
            )
            self.alert_indicator_label.setStyleSheet(
                "background-color: #1c2836; color: #94a3b8; border-radius: 3px; "
                "padding: 2px 8px; font-size: 11px;"
            )
            self.alert_indicator_label.setVisible(True)
        else:
            self.alert_indicator_label.setVisible(False)
        self.silence_alert_btn.setVisible(False)

    @Slot()
    def _on_silence_alert_clicked(self) -> None:
        self.worker.acknowledge_signal()
        key = self.audio_alerts.acknowledge()
        if not key:
            return
        pattern = PATTERNS.get(key)
        label = pattern.label_pt if pattern is not None else key
        self.statusBar().showMessage(
            f"Alerta sonoro e buzzer físico silenciados ({label}); o aviso visual permanece "
            "até a correção/reset.",
            10000,
        )

    @Slot(object, bool, str)
    def _on_signal_changed(self, command: object, sent: bool, detail: str) -> None:
        self._last_signal_command = command if hasattr(command, "mode") else None
        self._last_signal_sent = bool(sent)
        self._last_signal_detail = str(detail or "")
        try:
            self.signal_leds.set_command(
                self._last_signal_command,
                sent=self._last_signal_sent,
                detail=self._last_signal_detail,
            )
        except RuntimeError:
            pass

    @Slot(bool)
    def _on_backend_signal_support(self, supported: bool) -> None:
        self._signal_hardware_supported = bool(supported)
        dialog = self.signal_bench_dialog
        if dialog is not None:
            try:
                dialog.update_hardware_support(self._signal_hardware_supported)
            except RuntimeError:
                self.signal_bench_dialog = None

    @Slot()
    def _on_signal_bench_clicked(self) -> None:
        from .signal_bench import SignalBenchDialog

        dialog = self.signal_bench_dialog
        if dialog is not None:
            try:
                dialog.show()
                dialog.raise_()
                dialog.activateWindow()
                return
            except RuntimeError:
                self.signal_bench_dialog = None
        dialog = SignalBenchDialog(self)
        dialog.setAttribute(Qt.WidgetAttribute.WA_DeleteOnClose, True)
        dialog.destroyed.connect(
            lambda *_, d=dialog: setattr(
                self, "signal_bench_dialog", None if self.signal_bench_dialog is d else self.signal_bench_dialog
            )
        )
        self.signal_bench_dialog = dialog
        dialog.show()
        dialog.raise_()
        dialog.activateWindow()

    @Slot(str)
    def _on_audio_alert(self, text: str) -> None:
        self.audio_alerts.play("warning")
        self.statusBar().showMessage(f"Alarme sonoro de processo: {text}", 15000)

    @Slot(str, str)
    def _on_guard_raised(self, action: str, codes: str) -> None:
        self.statusBar().showMessage(
            f"Supervisão de processo: {codes} → {action} (verifique a carga e o forno)",
            15000,
        )

    # ---- sinais do worker -------------------------------------------------------------
    def _set_state_badge(self, state: str) -> None:
        label = STATE_LABELS_PT.get(state, state)
        fg, bg = STATE_COLORS.get(state, ("#212529", "#dee2e6"))
        self.state_label.setText(label)
        self.state_label.setStyleSheet(
            f"background-color: {bg}; color: {fg}; border: 1px solid rgba(255, 255, 255, 0.22);"
            " border-radius: 3px; padding: 9px 10px; font-weight: 800;"
            ' font-family: "DejaVu Sans Mono", "Liberation Mono", monospace;'
        )
        self._telem_value_labels["state"].setText(label)
        self._telem_value_labels["state"].setToolTip(f"{label} ({state})")
        self._telem_value_labels["state"].setStyleSheet(
            f"color: {STATE_TEXT_COLORS.get(state, '#212529')};"
        )

    @Slot(str)
    def _on_state_changed(self, state: str) -> None:
        previous_state = self._current_state
        self._current_state = state
        self._set_state_badge(state)
        active_states = (
            FurnaceState.RAMP.value,
            FurnaceState.SOAK.value,
            FurnaceState.COOL.value,
            FurnaceState.HOLD.value,
        )
        if (
            previous_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
            and state in active_states
            and self._telemetry_context_available()
        ):
            # Ao iniciar/retomar um ciclo, leva o operador direto à telemetria.
            self._show_view("telemetry")
        if state == FurnaceState.FAULT.value:
            self.fault_banner.setVisible(True)
            self.fault_banner.setText(
                "FALHA ATIVA — saída forçada em 0%. Verifique o forno, elimine a causa e use 'Resetar falha' "
                "(confirmação manual) para voltar a Aguardando. O perfil não é retomado automaticamente."
            )
        elif state == FurnaceState.IDLE.value:
            self.audio_alerts.stop()
            self.alert_indicator_label.setVisible(False)
            self.silence_alert_btn.setVisible(False)
            self._telem_value_labels["pv"].setText("—")
            self._telem_value_labels["sp"].setText("—")
            self._telem_value_labels["err"].setText("—")
            self._telem_value_labels["duty"].setText("—")
            self._telem_value_labels["remaining"].setText("—")
            self._telem_value_labels["segment"].setText("—")
            self.fault_banner.setVisible(False)
        if state == FurnaceState.IDLE.value and self._awaiting_fault_checkpoint:
            self._awaiting_fault_checkpoint = False
            QTimer.singleShot(0, self._check_resume_after_fault_reset)
        self._refresh_controls()

    @Slot(bool)
    def _on_telem_series_toggled(self, _checked: bool = False) -> None:
        if hasattr(self, "plot"):
            self.plot.set_series_visible(
                pv=self.telem_show_pv_check.isChecked(),
                sp=self.telem_show_sp_check.isChecked(),
                duty=self.telem_show_duty_check.isChecked(),
            )

    @Slot(dict)
    def _on_plot_probe(self, probe: dict) -> None:
        if not probe:
            self.telem_probe_label.setText("Cursor: PV/SP/Duty")
            return

        def _fmt(value: Any, digits: int = 1) -> str:
            try:
                number = float(value)
            except (TypeError, ValueError):
                return "—"
            return f"{number:.{digits}f}" if math.isfinite(number) else "—"

        self.telem_probe_label.setText(
            f"t={_fmt(probe.get('t'), 0)} s · PV {_fmt(probe.get('pv'))} °C · "
            f"SP {_fmt(probe.get('sp'))} °C · Duty {_fmt(probe.get('duty'), 0)}%"
        )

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
        seg_txt = f"{sample.seg_idx + 1}" if sample.state in ("RAMP", "SOAK", "COOL", "HOLD") else "—"
        if sample.state == "HOLD" and sample.hold_reason:
            seg_txt += f" ({sample.hold_reason})"
        vals["segment"].setText(seg_txt)
        if sample.state == "HOLD" and sample.hold_reason:
            vals["state"].setText(f"HOLD — {sample.hold_reason}")
        if hasattr(self, "carb_live_label"):
            parts: list[str] = []
            if sample.soak_duration_s > 0.0 and sample.state in ("SOAK", "HOLD"):
                parts.append(
                    f"Patamar: {sample.soak_accum_s:.0f} / {sample.soak_duration_s:.0f} s "
                    f"(restante {format_clock(sample.soak_remaining_s)})"
                )
            if sample.guard_action or sample.alarm_codes:
                action_txt = sample.guard_action or "—"
                codes_txt = sample.alarm_codes or "—"
                parts.append(f"Supervisão: {action_txt} • {codes_txt}")
            if sample.state == "HOLD" and sample.hold_reason:
                parts.append(f"Pausa: {sample.hold_reason}")
            self.carb_live_label.setText(" | ".join(parts))
            self.carb_live_label.setStyleSheet(
                "color: #c92a2a; font-size: 11px; font-weight: bold;"
                if sample.guard_action in ("FAULT", "HOLD_SOAK") or sample.state == "FAULT"
                else "color: #a9bccf; font-size: 11px;"
            )
            self.carb_live_label.setToolTip(" | ".join(parts))
        if sample.fault_code:
            vals["fault"].setText(sample.fault_code)
            vals["fault"].setStyleSheet("color: #c92a2a;")
        else:
            vals["fault"].setText("—")
            vals["fault"].setStyleSheet("")
        if hasattr(self, "telem_progress"):
            _remaining = sample.remaining_s
            total_s = (
                float(sample.elapsed_s) + float(_remaining)
                if _remaining is not None and math.isfinite(float(_remaining))
                else 0.0
            )
            if sample.state == FurnaceState.DONE.value:
                self.telem_progress.setValue(1000)
            elif total_s > 0:
                self.telem_progress.setValue(
                    max(0, min(1000, int(round(float(sample.elapsed_s) / total_s * 1000))))
                )
        if hasattr(self, "telem_end_label"):
            _st = str(sample.state)
            _previous = str(getattr(self, "_current_state", "") or "")
            _prefix = None
            if _st == FurnaceState.DONE.value:
                _prefix = "Telemetria encerrada (concluído)"
            elif _st == FurnaceState.FAULT.value:
                _prefix = "Telemetria encerrada (falha)"
            elif _st == FurnaceState.IDLE.value and _previous in (
                FurnaceState.RAMP.value,
                FurnaceState.SOAK.value,
                FurnaceState.COOL.value,
                FurnaceState.HOLD.value,
            ):
                _prefix = "Telemetria encerrada (abortado/interrompido)"
            elif _st in (
                FurnaceState.RAMP.value,
                FurnaceState.SOAK.value,
                FurnaceState.COOL.value,
                FurnaceState.HOLD.value,
            ):
                _prefix = "Telemetria gravando"
            if _prefix is not None:
                self.telem_end_label.setText(
                    f"{_prefix} · última amostra {sample.timestamp_iso} · "
                    f"t={float(sample.elapsed_s):.0f}s · PV {float(sample.pv_c):.1f} °C · "
                    f"SP {float(sample.sp_c):.1f} °C · Duty {float(sample.duty_pct):.0f}%"
                )
        self.plot.add_sample(sample)
        if self._current_state != sample.state:
            previous_state = self._current_state
            self._current_state = sample.state
            self._set_state_badge(sample.state)
            if (
                previous_state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
                and sample.state in ("RAMP", "SOAK", "COOL", "HOLD")
                and self._telemetry_context_available()
            ):
                self._show_view("telemetry")
            self._refresh_controls()
        # Habilita/desabilita override conforme o estado (sem laço de sinais)
        manual_allowed = (sample.state == FurnaceState.IDLE.value) and self._connected
        if not manual_allowed and self.manual_check.isEnabled():
            self._refresh_controls()
        now_mono = time.monotonic()
        if now_mono - self._last_disk_refresh >= 5.0:
            self._last_disk_refresh = now_mono
            self._update_disk_space_label(self._last_cycle_duration_s)

    @Slot(str, str)
    def _on_fault_raised(self, code: str, description: str) -> None:
        process_fault = code in (
            "PROCESS_DEVIATION",
            "LOAD_TEMP_DEVIATION",
            "SENSOR_LAG",
            "RUNAWAY_RATE",
        )
        extra = (
            " Falha de supervisão de processo (cementação): o checkpoint foi preservado; após eliminar a "
            "causa e resetar a falha manualmente, retome do último estado válido ou reinicie o segmento."
            if process_fault
            else ""
        )
        self.fault_banner.setText(
            f"FALHA: {code} — {description}. Saída forçada em 0%. Verifique o forno, elimine a causa e use "
            f"'Resetar falha' (confirmação manual) para voltar a Aguardando.{extra}"
        )
        self.fault_banner.setVisible(True)
        self.audio_alerts.play("danger")
        self.statusBar().showMessage(f"FALHA {code}: {description}", 15000)
        self._refresh_controls()

    @Slot(str)
    def _on_profile_completed(self, profile_name: str) -> None:
        self._completed_profile_name = profile_name
        self.statusBar().showMessage(f"Perfil concluído: {profile_name}", 15000)
        self.audio_alerts.play("notice")
        self._refresh_contextual_ui()
        self._refresh_workflow_ui()

    @Slot(str)
    def _on_error(self, message: str) -> None:
        self.statusBar().showMessage(message, 10000)
        self._refresh_controls()

    # ---- estado dos controles ---------------------------------------------------------
    def _refresh_controls(self) -> None:
        state = self._current_state
        active = state in (FurnaceState.RAMP.value, FurnaceState.SOAK.value, FurnaceState.COOL.value, FurnaceState.HOLD.value)
        if active:
            self._workflow_step = 2
        idle_like = state in (FurnaceState.IDLE.value, FurnaceState.DONE.value)
        connected = self._connected

        self.start_btn.setEnabled(connected and idle_like and not active)
        self.pause_btn.setEnabled(active)
        self.pause_btn.setText("Retomar" if state == FurnaceState.HOLD.value else "Pausar")
        self.next_btn.setEnabled(active)
        self.finish_btn.setEnabled(active)
        self.abort_btn.setEnabled(active)
        self.reset_btn.setEnabled(state == FurnaceState.FAULT.value)
        # Ações contextuais: no dia a dia só aparece o botão pertinente ao estado.
        self.start_btn.setVisible(not active)
        self.pause_btn.setVisible(active)
        self.next_btn.setVisible(active)
        self.finish_btn.setVisible(active)
        self.abort_btn.setVisible(active)
        self.reset_btn.setVisible(state == FurnaceState.FAULT.value)

        self.profile_combo.setEnabled(idle_like)
        self.profile_reload_btn.setEnabled(idle_like)
        self.profile_edit_btn.setEnabled(idle_like)
        if hasattr(self, "profile_manage_btn"):
            self.profile_manage_btn.setEnabled(idle_like)
        if hasattr(self, "profile_manage_overview_btn"):
            self.profile_manage_overview_btn.setEnabled(idle_like)
        if hasattr(self, "profile_new_material_btn"):
            self.profile_new_material_btn.setEnabled(idle_like)
        if hasattr(self, "guided_profile_selector"):
            self.guided_profile_selector.set_manage_enabled(idle_like)
        if hasattr(self, "catalog_tree"):
            self.catalog_tree.set_manage_enabled(idle_like)
        for radio in getattr(self, "_profile_method_radios", []):
            radio.setEnabled(idle_like)
        for widget in getattr(self, "_geom_widgets", []):
            widget.setEnabled(idle_like)
        for btn in list(getattr(self, "_material_buttons", [])):
            try:
                btn.setEnabled(idle_like)
            except RuntimeError:
                pass
        for widget in getattr(self, "_geom_cad_widgets", []):
            widget.setEnabled(idle_like)
        self._refresh_cad_control_states()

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
        self._refresh_view_controls()
        self._refresh_contextual_ui()
        self._refresh_workflow_ui()

    # ---- recuperação de sessão interrompida -------------------------------------------
    def _check_resume_after_fault_reset(self) -> None:
        """Após reset manual de falha de processo, oferece retomar/reiniciar/descartar."""
        try:
            snap = self.state_store.load_interrupted()
        except Exception:
            snap = None
        if not snap or not isinstance(snap.get("profile"), dict):
            return
        try:
            profile = Profile.from_dict(snap["profile"])
        except (ValueError, TypeError):
            return
        if profile.is_carburizing or profile.carburizing is not None:
            self._prompt_carburizing_resume(snap, profile)

    def _discard_checkpoint(self, snap: dict[str, Any] | None = None) -> None:
        self._pending_resume = None
        try:
            if self.worker.isRunning():
                self.worker.resume_from_snapshot(dict(snap or {}), mode="discard", box_seal_ack=False)
            else:
                self.state_store.clear()
        except Exception:
            try:
                self.state_store.clear()
            except OSError:
                pass
        self.state_store.clear()
        self.statusBar().showMessage("Checkpoint descartado; ciclo encerrado. O forno não será religado.", 10000)

    def _continue_pending_resume(self) -> None:
        pending = self._pending_resume
        if pending is None or not self._connected:
            return
        self._pending_resume = None
        snap, mode = pending
        if not self._perform_resume(snap, mode):
            # Confirmação de vedação recusada: mantém checkpoint para nova tentativa.
            self._pending_resume = (snap, mode)

    def _perform_resume(self, snap: dict[str, Any], mode: str) -> bool:
        """Retoma ('resume') ou reinicia o segmento ('restart_segment') a partir do checkpoint."""
        if mode not in ("resume", "restart_segment"):
            return False
        if not isinstance(snap, dict) or not isinstance(snap.get("profile"), dict):
            self.statusBar().showMessage("Checkpoint inválido para retomada.", 10000)
            return False
        try:
            profile = Profile.from_dict(snap["profile"])
        except (ValueError, TypeError):
            profile = None
        if profile is None:
            self.statusBar().showMessage("Perfil do checkpoint inválido; retomada cancelada.", 10000)
            return False
        if not self._connected:
            self._pending_resume = (dict(snap), mode)
            self.statusBar().showMessage(
                "Retomada pendente: conecte o simulador/hardware para retomar o ciclo com segurança.",
                12000,
            )
            return False
        if profile.is_carburizing or profile.carburizing is not None:
            mode_txt = "Retomar do último estado válido" if mode == "resume" else "Reiniciar segmento"
            if not self._confirm(
                "Retomada de cementação — vedação da caixa",
                "⚠ A caixa cementante pode estar em alta temperatura após a queda de energia.\n\n"
                "Antes de retomar, verifique fisicamente: vedação da caixa (pasta/argila refratária) sem "
                "trincas ou vazamento de carvão, folga de expansão entre peças/caixa/resistências, "
                "termopar íntegro e corte físico independente ativo. Use EPI adequado.\n\n"
                f"Perfil: {profile.name}\nModo: {mode_txt}\n\n"
                "O forno NÃO será religado automaticamente: só será comandado após esta confirmação. Continuar?",
            ):
                self.statusBar().showMessage("Retomada cancelada; checkpoint preservado.", 10000)
                return False
        try:
            if self._current_state == FurnaceState.FAULT.value:
                self.statusBar().showMessage(
                    "Falha ativa: use 'Resetar falha' (confirmação manual) antes de retomar o checkpoint.",
                    12000,
                )
                return False
        except Exception:
            pass
        pid = snap.get("pid") or {}
        try:
            self.worker.restore_config(snap)
            self.kp_spin.setValue(float(pid.get("kp", self.kp_spin.value())))
            self.ki_spin.setValue(float(pid.get("ki", self.ki_spin.value())))
            self.kd_spin.setValue(float(pid.get("kd", self.kd_spin.value())))
            win = float(snap.get("ssr_window_s", self.ssr_spin.value()))
            if 1.0 <= win <= 5.0:
                self.ssr_spin.setValue(win)
        except (TypeError, ValueError):
            pass
        self.fault_banner.setVisible(False)
        _, duration_s = self._configured_carburizing_profile(profile)
        self._last_cycle_duration_s = duration_s
        self.plot.clear(profile.name, profile.max_temp_c)
        self.plot.set_profile(profile)
        self.worker.resume_from_snapshot(snap, mode=mode, box_seal_ack=True)
        mode_txt = "último estado válido" if mode == "resume" else "reinício do segmento"
        self.statusBar().showMessage(f"Retomando '{profile.name}' ({mode_txt})...", 10000)
        self._reset_preflight_checks()
        self._refresh_controls()
        return True

    def _ask_carburizing_resume_mode(
        self, snap: dict[str, Any], profile: Profile
    ) -> str:
        """Diálogo de retomada pós-queda. Retorna 'resume', 'restart_segment' ou 'discard'."""
        state_txt = STATE_LABELS_PT.get(str(snap.get("state", "")), str(snap.get("state", "?")))
        elapsed_txt = format_duration_pt(float(snap.get("elapsed_s") or 0.0))
        try:
            soak_s = max(0.0, float(snap.get("elapsed_soak_s") or 0.0))
        except (TypeError, ValueError):
            soak_s = 0.0
        try:
            seg_idx = int(snap.get("segment_idx", snap.get("seg_idx", 0)) or 0) + 1
        except (TypeError, ValueError):
            seg_idx = 1
        seg_idx = max(1, min(len(profile.segments), seg_idx))
        fault_state = str(snap.get("fault_state") or "")
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Ciclo de cementação interrompido")
        box.setText(
            "O controlador foi encerrado ou perdeu energia durante um ciclo de cementação em caixa.\n\n"
            f"Perfil: {profile.name}\n"
            f"Estado no último checkpoint: {state_txt}"
            + (f" (falha: {fault_state})" if fault_state else "")
            + f"\nSegmento: {seg_idx}/{len(profile.segments)} • tempo total decorrido: {elapsed_txt}\n"
            f"Patamar acumulado no segmento: {format_clock(soak_s)} ({format_duration_pt(soak_s)})\n\n"
            "⚠ A caixa cementante pode estar em alta temperatura. Por segurança o forno NÃO será religado "
            "automaticamente. Antes de retomar, verifique fisicamente a vedação/integridade da caixa, a folga "
            "de expansão, o termopar e o corte físico independente.\n\n"
            "• Retomar do último estado válido: preserva o acumulado do patamar e o integral do PID.\n"
            "• Reiniciar segmento: recomeça o segmento atual a partir da temperatura medida.\n"
            "• Descartar/Abortar: encerra o ciclo e remove o checkpoint."
        )
        resume_btn = box.addButton("Retomar do último estado válido", QMessageBox.ButtonRole.AcceptRole)
        restart_btn = box.addButton("Reiniciar segmento", QMessageBox.ButtonRole.ActionRole)
        discard_btn = box.addButton("Descartar/Abortar", QMessageBox.ButtonRole.DestructiveRole)
        box.setDefaultButton(discard_btn)
        box.exec()
        clicked = box.clickedButton()
        if clicked is resume_btn:
            return "resume"
        if clicked is restart_btn:
            return "restart_segment"
        return "discard"

    def _prompt_carburizing_resume(self, snap: dict[str, Any], profile: Profile) -> None:
        mode = self._ask_carburizing_resume_mode(snap, profile)
        if mode == "discard":
            self._discard_checkpoint(snap)
        else:
            self._perform_resume(snap, mode)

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
        if profile is not None and (profile.is_carburizing or profile.carburizing is not None):
            self._prompt_carburizing_resume(snap, profile)
            return
        state_txt = STATE_LABELS_PT.get(str(snap.get("state", "")), str(snap.get("state", "?")))
        name = profile.name if profile is not None else "?"
        elapsed_txt = format_duration_pt(float(snap.get("elapsed_s") or 0.0))
        box = QMessageBox(self)
        box.setIcon(QMessageBox.Icon.Warning)
        box.setWindowTitle("Sessão interrompida detectada")
        box.setText(
            "O controlador foi encerrado ou perdeu energia enquanto um perfil estava ativo.\n\n"
            f"Perfil: {name}\nEstado no último snapshot: {state_txt}\nTempo decorrido: {elapsed_txt}\n\n"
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
            self._show_view("editor")
            self.statusBar().showMessage(
                f"Perfil restaurado no editor: {profile.name}. Revise os parâmetros e inicie manualmente.", 12000
            )
        try:
            self.state_store.clear()
        except OSError:
            pass

    # ---- encerramento --------------------------------------------------------------------
    def closeEvent(self, event) -> None:  # noqa: N802
        self.audio_alerts.stop()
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
        pending_cad_workers = []
        current_cad_worker = getattr(self, "_cad_worker", None)
        if current_cad_worker is not None:
            pending_cad_workers.append(current_cad_worker)
        pending_cad_workers.extend(getattr(self, "_cad_stale_workers", []))
        for cad_worker in pending_cad_workers:
            if cad_worker is not None and cad_worker.isRunning():
                cad_worker.requestInterruption()
                if not cad_worker.wait(3000):
                    cad_worker.terminate()
                    cad_worker.wait(1000)
        if hasattr(self, "_cad_stale_workers"):
            self._cad_stale_workers.clear()
        try:
            self._settings.setValue("layout/splitter", self.splitter.saveState())
            self._settings.sync()
        except Exception:
            pass
        event.accept()

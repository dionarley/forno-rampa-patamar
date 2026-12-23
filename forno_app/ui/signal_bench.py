"""Bancada de teste de beep e sinalizadores físicos (diálogo não modal).

Permite ensaiar os padrões sonoros e as saídas físicas (buzzer + baliza) sem
iniciar um ciclo térmico. Funciona em três modos:

* **sem hardware conectado** — modo simulado: registra os comandos e estados
  físicos que seriam enviados, útil para conferir a lógica e a montagem;
* **simulador conectado** — os comandos são aplicados ao driver simulado, que
  mantém histórico de ``SignalCommand``;
* **hardware conectado com sinalização** — envia o comando JSON ``signal`` ao
  MCU (perfis com ``json.set_signaling``) ou à saída física implementada pelo
  driver.

Alarmes reais do forno têm prioridade sobre o teste de bancada: um `FAULT`
ativo continua com baliza vermelha e o teste não consegue silenciá-lo.
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Slot
from PySide6.QtGui import QTextCursor
from PySide6.QtWidgets import (
    QCheckBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from ..core.signaling import SignalCommand
from .audio_alerts import ALERT_STANDARDS_PT, PATTERNS
from .signal_leds import SignalLedWidget

# (ação, pausa até o próximo passo em segundos, na escala 1×)
SEQUENCE_STEPS: tuple[tuple[str, float], ...] = (
    ("danger", 2.2),
    ("silence", 0.6),
    ("off", 0.3),
    ("warning", 1.8),
    ("off", 0.3),
    ("notice", 1.0),
    ("off", 0.2),
)


class SignalBenchDialog(QDialog):
    """Diálogo de teste/simulação de beep e sinalizadores (não modal)."""

    def __init__(self, window: QWidget) -> None:
        super().__init__(window)
        self._window = window
        self.setWindowTitle("Bancada de beep e sinalizadores")
        self.setModal(False)
        self.setMinimumWidth(560)
        self.resize(680, 560)

        self._sequence_index = -1
        self._sequence_scale = 1.0
        self._bench_audio_active = False
        self._sequence_timer = QTimer(self)
        self._sequence_timer.setSingleShot(True)
        self._sequence_timer.timeout.connect(self._run_next_sequence_step)

        self._build_ui()
        audio = getattr(self._window, "audio_alerts", None)
        if audio is not None:
            audio.alertStarted.connect(self._on_audio_started)
            audio.alertEnded.connect(self._on_audio_ended)
        worker = getattr(self._window, "worker", None)
        if worker is not None:
            worker.signalChanged.connect(self._on_signal_changed)
        self.update_hardware_support(bool(getattr(self._window, "_signal_hardware_supported", False)))
        self._refresh_physical_idle()
        initial_cmd = getattr(self._window, "_last_signal_command", None)
        if initial_cmd is not None:
            self._on_signal_changed(
                initial_cmd,
                bool(getattr(self._window, "_last_signal_sent", False)),
                str(getattr(self._window, "_last_signal_detail", "")),
            )

    # ---- construção -----------------------------------------------------------
    def _build_ui(self) -> None:
        layout = QVBoxLayout(self)
        layout.setContentsMargins(14, 12, 14, 12)
        layout.setSpacing(8)

        intro = QLabel(
            "Teste os padrões de aviso/alerta e as saídas físicas (buzzer e baliza) "
            "antes de montar ou operar o forno. O beep do PC é complementar: a "
            "sinalização física deve ser testada na bancada com o hardware conectado."
        )
        intro.setWordWrap(True)
        intro.setStyleSheet("color: #475569; font-size: 11px;")
        intro.setToolTip(ALERT_STANDARDS_PT)
        layout.addWidget(intro)

        self.hardware_label = QLabel("")
        self.hardware_label.setWordWrap(True)
        self.hardware_label.setStyleSheet(
            "background-color: #f8fafc; color: #334155; border: 1px solid #dbe3ec; "
            "border-radius: 8px; padding: 6px 8px; font-size: 11px;"
        )
        layout.addWidget(self.hardware_label)

        options = QHBoxLayout()
        self.beep_check = QCheckBox("Tocar beep no PC")
        self.beep_check.setChecked(True)
        self.physical_check = QCheckBox("Acionar sinalizadores físicos")
        self.physical_check.setChecked(True)
        self.beep_check.setToolTip("Toca o padrão sonoro pelo player de áudio da aplicação.")
        self.physical_check.setToolTip(
            "Envia o comando de buzzer/baliza ao driver conectado; sem hardware, "
            "registra o estado simulado no log."
        )
        options.addWidget(self.beep_check)
        options.addWidget(self.physical_check)
        options.addStretch(1)
        layout.addLayout(options)

        patterns_box = QGroupBox("Padrões de alerta")
        grid = QGridLayout(patterns_box)
        grid.setHorizontalSpacing(8)
        grid.setVerticalSpacing(6)
        self.danger_btn = QPushButton("Falha: LED vermelho + baliza vermelha (3 pulsos)")
        self.danger_btn.setProperty("variant", "danger")
        self.danger_btn.setToolTip(
            "Padrão de perigo: LED vermelho e baliza vermelha acesos; buzzer com 3 pulsos de "
            "250 ms a 1000 Hz, repetindo até silenciar/reset."
        )
        self.warning_btn = QPushButton("Aviso: LED laranja + baliza âmbar (2 pulsos)")
        self.warning_btn.setToolTip(
            "Padrão de aviso: LED laranja e baliza âmbar acesos; buzzer com 2 pulsos de "
            "300 ms a 700 Hz em 2 rajadas."
        )
        self.notice_btn = QPushButton("Conclusão: LED verde + baliza verde (2 pulsos)")
        self.notice_btn.setToolTip(
            "Padrão de conclusão: LED verde e baliza verde acesos; buzzer com 2 pulsos breves "
            "de 100 ms a 1200 Hz."
        )
        self.sequence_btn = QPushButton("Sequência automática")
        self.sequence_btn.setProperty("variant", "primary")
        self.sequence_btn.setToolTip(
            "Executa falha (LED vermelho) → silenciar buzzer (LED/baliza permanecem) → "
            "aviso (LED laranja) → conclusão (LED verde) → desligar."
        )
        self.silence_btn = QPushButton("Silenciar buzzer")
        self.silence_btn.setToolTip(
            "Reconhece o som/buzzer; LED e baliza de perigo/aviso permanecem acesos."
        )
        self.off_btn = QPushButton("Desligar sinalizadores")
        self.off_btn.setToolTip(
            "Encerra o teste e desliga LEDs, buzzer e baliza (um alarme real ativo continua)."
        )
        grid.addWidget(self.danger_btn, 0, 0)
        grid.addWidget(self.warning_btn, 0, 1)
        grid.addWidget(self.notice_btn, 1, 0)
        grid.addWidget(self.sequence_btn, 1, 1)
        grid.addWidget(self.silence_btn, 2, 0)
        grid.addWidget(self.off_btn, 2, 1)
        layout.addWidget(patterns_box)

        status_box = QGroupBox("Estado atual")
        status_layout = QVBoxLayout(status_box)
        self.led_panel = SignalLedWidget(status_box, compact=False)
        status_layout.addWidget(self.led_panel)
        self.beep_status_label = QLabel("Beep PC: inativo")
        self.beep_status_label.setWordWrap(True)
        self.physical_status_label = QLabel("Sinalizadores físicos: desligados")
        self.physical_status_label.setWordWrap(True)
        self.physical_status_label.setTextInteractionFlags(Qt.TextInteractionFlag.TextSelectableByMouse)
        self.sequence_status_label = QLabel("Sequência: parada")
        self.sequence_status_label.setStyleSheet("color: #64748b; font-size: 11px;")
        status_layout.addWidget(self.beep_status_label)
        status_layout.addWidget(self.physical_status_label)
        status_layout.addWidget(self.sequence_status_label)
        layout.addWidget(status_box)

        self.log_view = QPlainTextEdit()
        self.log_view.setReadOnly(True)
        self.log_view.setMaximumHeight(150)
        self.log_view.setStyleSheet("font-size: 10px;")
        self.log_view.setPlaceholderText("Eventos da bancada aparecem aqui…")
        layout.addWidget(QLabel("Registro da bancada"))
        layout.addWidget(self.log_view)

        self.danger_btn.clicked.connect(lambda: self.trigger("danger"))
        self.warning_btn.clicked.connect(lambda: self.trigger("warning"))
        self.notice_btn.clicked.connect(lambda: self.trigger("notice"))
        self.sequence_btn.clicked.connect(self.start_sequence)
        self.silence_btn.clicked.connect(self.silence)
        self.off_btn.clicked.connect(lambda: self.trigger("off"))

        self._log(
            "Bancada pronta. Use os botões ou a sequência automática para ensaiar beep e sinalizadores."
        )

    # ---- utilidades -----------------------------------------------------------
    def _log(self, message: str) -> None:
        from PySide6.QtCore import QTime

        stamp = QTime.currentTime().toString("HH:mm:ss.zzz")
        self.log_view.appendPlainText(f"[{stamp}] {message}")
        cursor = self.log_view.textCursor()
        cursor.movePosition(QTextCursor.MoveOperation.End)
        self.log_view.setTextCursor(cursor)

    @staticmethod
    def _pattern_text(key: str) -> str:
        pattern = PATTERNS.get(key)
        if pattern is None:
            return key
        return f"{pattern.label_pt}: {pattern.description_pt()}"

    def update_hardware_support(self, supported: bool) -> None:
        connected = bool(getattr(self._window, "_connected", False))
        if supported and connected:
            text = "Saída física: hardware conectado com sinalização — comandos serão enviados ao driver."
            color = "#2b8a3e"
        elif connected:
            text = (
                "Saída física: hardware conectado sem saída de sinalização configurada — "
                "comandos ficam em modo simulado (use um perfil MCU com comando 'signal')."
            )
            color = "#e8590c"
        else:
            text = (
                "Saída física: sem hardware conectado — modo simulado; os estados de "
                "buzzer/baliza são registrados no log para conferir a lógica e a montagem."
            )
            color = "#64748b"
        self.hardware_label.setText(text)
        self.hardware_label.setStyleSheet(
            "background-color: #f8fafc; border: 1px solid #dbe3ec; border-radius: 8px; "
            f"padding: 6px 8px; font-size: 11px; color: {color};"
        )

    def _refresh_physical_idle(self) -> None:
        self.physical_status_label.setText(
            "Sinalizadores físicos: desligados (LEDs apagados, buzzer off, baliza apagada)"
        )
        self.physical_status_label.setStyleSheet("color: #495057; font-size: 11px;")
        self.beep_status_label.setText("Beep PC: inativo")
        self.beep_status_label.setStyleSheet("color: #495057; font-size: 11px;")
        self.led_panel.set_command(None, sent=False, detail="")

    def _set_sequence_label(self, text: str, tone: str = "idle") -> None:
        colors = {"idle": "#64748b", "run": "#1971c2", "done": "#2b8a3e", "error": "#c92a2a"}
        self.sequence_status_label.setText(text)
        self.sequence_status_label.setStyleSheet(
            f"color: {colors.get(tone, '#64748b')}; font-size: 11px;"
        )

    # ---- ações ----------------------------------------------------------------
    def trigger(
        self,
        key: str,
        *,
        beep: bool | None = None,
        physical: bool | None = None,
        source: str = "manual",
    ) -> None:
        """Aciona um padrão: ``danger``/``warning``/``notice`` ou ``off``."""
        normalized = str(key).strip().lower()
        if normalized not in ("off", "notice", "warning", "danger"):
            raise ValueError(f"padrão de teste desconhecido: {key!r}")
        if source != "sequence":
            self._stop_sequence(reset_label=False)
        use_beep = self.beep_check.isChecked() if beep is None else bool(beep)
        use_physical = self.physical_check.isChecked() if physical is None else bool(physical)
        audio = getattr(self._window, "audio_alerts", None)
        worker = getattr(self._window, "worker", None)
        prefix = "Sequência" if source == "sequence" else "Teste"

        if normalized == "off":
            self._bench_audio_active = False
            if use_beep and audio is not None:
                audio.stop()
            if use_physical and worker is not None:
                worker.clear_test_signal()
            if worker is None or not use_physical:
                self._refresh_physical_idle()
            self._log(f"{prefix}: desligar beep, LEDs, buzzer e baliza.")
            return

        pattern_txt = self._pattern_text(normalized)
        if use_beep and audio is not None:
            started = bool(audio.play(normalized))
            self._bench_audio_active = self._bench_audio_active or started
            if started:
                self._log(f"{prefix}: beep PC iniciado — {pattern_txt}")
            else:
                self._log(f"{prefix}: beep PC não iniciado (já há padrão de prioridade igual/maior ativo).")
        elif use_beep:
            self._log(f"{prefix}: player de áudio indisponível; beep não tocado.")
        if use_physical and worker is not None:
            worker.test_signal(normalized)
            self._log(f"{prefix}: comando físico solicitado — {pattern_txt}")
        self._set_sequence_label(
            f"Último padrão: {PATTERNS[normalized].label_pt}" if normalized in PATTERNS else
            f"Último padrão: {normalized}",
            "run",
        )

    def silence(self, *, source: str = "manual") -> None:
        """Reconhece/silencia o buzzer (PC e físico) mantendo a baliza pertinente."""
        audio = getattr(self._window, "audio_alerts", None)
        worker = getattr(self._window, "worker", None)
        ack = ""
        if audio is not None:
            ack = str(audio.acknowledge() or "")
        if worker is not None:
            worker.acknowledge_signal()
        self._bench_audio_active = False
        label = PATTERNS[ack].label_pt if ack in PATTERNS else (ack or "alerta")
        prefix = "Sequência" if source == "sequence" else "Teste"
        self._log(
            f"{prefix}: silenciar buzzer ({label}); LED e baliza permanecem acesos se perigo/aviso."
        )
        self.beep_status_label.setText(f"Beep PC: silenciado ({label})")
        self.beep_status_label.setStyleSheet("color: #495057; font-size: 11px;")

    # ---- sequência automática -------------------------------------------------
    @property
    def sequence_running(self) -> bool:
        return self._sequence_index >= 0

    def start_sequence(self) -> None:
        if self.sequence_running:
            return
        self._sequence_index = 0
        self.sequence_btn.setEnabled(False)
        self._set_sequence_label("Sequência: em execução…", "run")
        self._log("Sequência automática iniciada: falha → silenciar → aviso → conclusão → desligar.")
        self._run_next_sequence_step()

    def _stop_sequence(self, *, reset_label: bool = True, completed: bool = False) -> None:
        if self._sequence_timer.isActive():
            self._sequence_timer.stop()
        was_running = self.sequence_running
        self._sequence_index = -1
        self.sequence_btn.setEnabled(True)
        if completed:
            self._set_sequence_label("Sequência: concluída", "done")
            self._log("Sequência automática concluída.")
        elif reset_label and was_running:
            self._set_sequence_label("Sequência: interrompida", "idle")
            self._log("Sequência automática interrompida.")

    def _run_next_sequence_step(self) -> None:
        if self._sequence_index < 0:
            return
        if self._sequence_index >= len(SEQUENCE_STEPS):
            self._stop_sequence(completed=True)
            return
        action, pause_s = SEQUENCE_STEPS[self._sequence_index]
        self._sequence_index += 1
        if action == "silence":
            self.silence(source="sequence")
        else:
            self.trigger(action, source="sequence")
        delay_ms = max(0, int(round(pause_s * self._sequence_scale * 1000.0)))
        self._sequence_timer.start(delay_ms)

    # ---- retornos de sinais ---------------------------------------------------
    @Slot(str)
    def _on_audio_started(self, key: str) -> None:
        self.beep_status_label.setText(f"Beep PC ativo — {self._pattern_text(key)}")
        colors = {"danger": "#c92a2a", "warning": "#e67700", "notice": "#2b8a3e"}
        self.beep_status_label.setStyleSheet(
            f"color: {colors.get(key, '#495057')}; font-size: 11px; font-weight: 700;"
        )

    @Slot(str, bool)
    def _on_audio_ended(self, key: str, acknowledged: bool) -> None:
        label = PATTERNS[key].label_pt if key in PATTERNS else key
        suffix = "silenciado pelo operador" if acknowledged else "concluído"
        self.beep_status_label.setText(f"Beep PC: {label} — {suffix}")
        self.beep_status_label.setStyleSheet("color: #495057; font-size: 11px;")
        if acknowledged:
            self._bench_audio_active = False

    @Slot(object, bool, str)
    def _on_signal_changed(self, command: object, sent: bool, detail: str) -> None:
        if not isinstance(command, SignalCommand):
            return
        try:
            self.led_panel.set_command(command, sent=bool(sent), detail=str(detail or ""))
        except RuntimeError:
            return
        if command.active:
            colors = {
                "danger": "#c92a2a",
                "warning": "#e67700",
                "hold": "#e67700",
                "notice": "#2b8a3e",
                "run": "#2b8a3e",
            }
            color = colors.get(command.mode, "#495057")
        else:
            color = "#495057"
        suffix = "enviado ao hardware" if sent else detail
        self.physical_status_label.setText(
            f"Sinalizadores físicos: {command.label_pt()} — {suffix}"
        )
        self.physical_status_label.setStyleSheet(
            f"color: {color}; font-size: 11px; font-weight: {'700' if command.active else '400'};"
        )
        self._log(
            "Sinal físico: modo="
            f"{command.mode}, LED=vermelho:{int(command.led_red)}/laranja:{int(command.led_amber)}/"
            f"verde:{int(command.led_green)}, buzzer={'on' if command.buzzer else 'off'}, "
            f"baliza={command.beacon} — {suffix}."
        )

    # ---- ciclo de vida --------------------------------------------------------
    def _cleanup(self) -> None:
        self._stop_sequence(reset_label=False)
        window = self._window
        sample = getattr(window, "_last_sample", None)
        real_alert = bool(getattr(window, "_current_state", "") == "FAULT") or bool(
            sample is not None and (getattr(sample, "fault_code", "") or getattr(sample, "alarm_codes", ""))
        )
        if self._bench_audio_active and not real_alert:
            audio = getattr(window, "audio_alerts", None)
            if audio is not None:
                audio.stop()
        worker = getattr(window, "worker", None)
        if worker is not None:
            worker.clear_test_signal()
        self._bench_audio_active = False

    def done(self, result: int) -> None:  # noqa: D401
        self._cleanup()
        super().done(result)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._cleanup()
        super().closeEvent(event)

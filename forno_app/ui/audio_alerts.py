"""Sinais sonoros de aviso/alerta para o forno (beeps em padrões normativos).

Base de projeto (software apenas; não constitui certificação nem laudo):

* **ABNT NBR IEC 60204-1 / IEC 60204-1** — equipamento elétrico de máquinas:
  sinais audíveis e visuais devem ser distinguíveis e usados em conjunto;
  o alarme de falha/emergência precisa ser perceptível e não depender só da
  tela.
* **ABNT NBR ISO 7731 / ISO 7731** — sinais auditivos de perigo: tons na
  faixa audível de 300–3000 Hz (preferencialmente 500–2500 Hz), padrão
  temporal pulsante (não contínuo) e nível acima do ruído ambiente.
* **IEC 60073** — codificação de indicadores por prioridade/cor (perigo,
  aviso, informação), aqui refletida no padrão sonoro e no indicador visual.
* **NR-12** — segurança de máquinas: alarme sonoro é complementar à
  sinalização visual e à proteção física independente (corte do aquecedor).

O módulo gera tons senoidais suaves em WAV PCM 16 bits (sem dependências
externas) e os reproduz pelo player disponível no sistema (PipeWire
``pw-play``, PulseAudio ``paplay`` ou ALSA ``aplay``); sem player, usa o beep
do Qt. Em plataformas ``offscreen``/``minimal`` (testes headless) o som é
silencioso por padrão; ``FORNO_AUDIO_BACKEND`` aceita ``external``, ``qt`` ou
``silent``. O reconhecimento manual (``acknowledge()``) silencia o padrão
ativo sem apagar o banner visual; uma nova ocorrência volta a soar.

Limitações: o volume final depende do mixer do sistema; para conformidade
em instalação industrial, use buzzer/sirene e baliza física redundantes,
com nível sonoro medido acima do ruído ambiente (ISO 7731).
"""

from __future__ import annotations

import io
import math
import os
import shutil
import struct
import subprocess
import tempfile
import threading
import time
import wave
from dataclasses import dataclass
from pathlib import Path

from PySide6.QtCore import QObject, Qt, QTimer, Signal
from PySide6.QtWidgets import QApplication

# Faixa audível e faixa preferencial para sinais de perigo (ISO 7731).
AUDIBLE_BAND_HZ = (300.0, 3000.0)
PREFERRED_BAND_HZ = (500.0, 2500.0)
MIN_PULSE_MS = 50
MAX_PULSE_MS = 1000
MIN_INTERNAL_GAP_MS = 50

ALERT_STANDARDS_PT = (
    "Padrão sonoro por prioridade baseado em ABNT NBR IEC 60204-1/IEC 60204-1 "
    "(sinais audíveis e visuais), ABNT NBR ISO 7731/ISO 7731 (faixa preferencial "
    "500–2500 Hz e padrão pulsante distinguível do ruído ambiente) e IEC 60073; "
    "complementa o banner visual (NR-12) e não substitui sirene/baliza físicas "
    "nem proteção independente."
)


@dataclass(frozen=True)
class AlertPattern:
    """Padrão temporal de um alerta sonoro.

    ``on_ms`` e ``off_ms`` têm o mesmo tamanho: cada pulso ligado é seguido
    pela pausa correspondente. A última pausa é o intervalo antes da próxima
    rajada (ou silêncio final). ``repeat_until_ack`` repete as rajadas até o
    operador silenciar/resetar; caso contrário executa ``max_bursts`` rajadas.
    """

    key: str
    priority: int  # 3 = perigo/falha, 2 = aviso, 1 = informação
    label_pt: str
    use_pt: str
    frequency_hz: float
    on_ms: tuple[int, ...]
    off_ms: tuple[int, ...]
    repeat_until_ack: bool = False
    max_bursts: int = 1

    def steps(self) -> tuple[tuple[bool, int], ...]:
        """Passos ``(ligado, duração_ms)`` de uma rajada, sem pausas nulas."""
        out: list[tuple[bool, int]] = []
        for on, off in zip(self.on_ms, self.off_ms):
            out.append((True, int(on)))
            if off > 0:
                out.append((False, int(off)))
        return tuple(out)

    @property
    def burst_ms(self) -> int:
        return int(sum(self.on_ms) + sum(self.off_ms))

    @property
    def pulse_count(self) -> int:
        return len(self.on_ms)

    @property
    def pulse_width_ms(self) -> int:
        return int(self.on_ms[0]) if self.on_ms else 0

    @property
    def gap_ms(self) -> int:
        if len(self.off_ms) > 1:
            return int(self.off_ms[0])
        return 0

    def description_pt(self) -> str:
        n = self.pulse_count
        width = self.on_ms[0] if self.on_ms else 0
        gap = self.gap_ms
        pauses = ", ".join(f"{ms} ms" for ms in self.off_ms[:-1]) or "—"
        if self.repeat_until_ack:
            repeat = "repete até reconhecimento/reset"
        elif self.max_bursts > 1:
            repeat = f"{self.max_bursts} rajadas"
        else:
            repeat = "1 rajada"
        base = f"{n}× {width} ms a {self.frequency_hz:.0f} Hz (pausa {pauses}; {repeat})"
        return base


def validate_pattern(pattern: AlertPattern) -> list[str]:
    """Valida um padrão contra as boas práticas de sinalização audível."""
    errors: list[str] = []
    if pattern.priority not in (1, 2, 3):
        errors.append(f"prioridade inválida: {pattern.priority!r}")
    lo, hi = PREFERRED_BAND_HZ
    if not (lo <= float(pattern.frequency_hz) <= hi):
        errors.append(
            f"{pattern.key}: frequência {pattern.frequency_hz:g} Hz fora da faixa preferencial "
            f"{lo:g}–{hi:g} Hz (ISO 7731)"
        )
    if not pattern.on_ms or len(pattern.on_ms) != len(pattern.off_ms):
        errors.append(f"{pattern.key}: on_ms/off_ms devem ter o mesmo tamanho e ser não vazios")
    for ms in pattern.on_ms:
        if not (MIN_PULSE_MS <= int(ms) <= MAX_PULSE_MS):
            errors.append(
                f"{pattern.key}: pulso de {ms} ms fora de {MIN_PULSE_MS}–{MAX_PULSE_MS} ms"
            )
    for index, ms in enumerate(pattern.off_ms):
        if int(ms) < 0:
            errors.append(f"{pattern.key}: pausa negativa ({ms} ms)")
        elif index < len(pattern.off_ms) - 1 and int(ms) < MIN_INTERNAL_GAP_MS:
            errors.append(
                f"{pattern.key}: pausa interna de {ms} ms < {MIN_INTERNAL_GAP_MS} ms"
            )
    if pattern.repeat_until_ack:
        if pattern.max_bursts not in (0,):
            errors.append(f"{pattern.key}: padrão repetitivo deve usar max_bursts=0")
        if pattern.off_ms and int(pattern.off_ms[-1]) < MIN_INTERNAL_GAP_MS:
            errors.append(f"{pattern.key}: pausa entre repetições curta demais")
    elif pattern.max_bursts < 1:
        errors.append(f"{pattern.key}: max_bursts deve ser >= 1")
    elif pattern.max_bursts > 1 and int(pattern.off_ms[-1]) < MIN_INTERNAL_GAP_MS:
        errors.append(f"{pattern.key}: pausa entre rajadas curta demais")
    return errors


# ---------------------------------------------------------------------------
# Padrões por prioridade
# ---------------------------------------------------------------------------
PATTERNS: dict[str, AlertPattern] = {
    # Perigo/falha: 3 pulsos curtos a 1000 Hz, repetidos até reconhecer/resetar.
    # Distinto e mais urgente que o aviso; também é reconhecível como padrão
    # de três pulsos (referência ao padrão T3 da ISO 8201, sem ser sinal de
    # evacuação).
    "danger": AlertPattern(
        key="danger",
        priority=3,
        label_pt="Falha / perigo",
        use_pt="FAULT, sobretemperatura, falha de sensor/comunicação ou emergência",
        frequency_hz=1000.0,
        on_ms=(250, 250, 250),
        off_ms=(150, 150, 1600),
        repeat_until_ack=True,
        max_bursts=0,
    ),
    # Aviso: 2 pulsos a 700 Hz, duas rajadas (mais grave que informação,
    # menos urgente que falha).
    "warning": AlertPattern(
        key="warning",
        priority=2,
        label_pt="Aviso / atenção",
        use_pt="supervisão de processo (NOTIFY_AUDIO_CMD / HOLD_SOAK / desvio de patamar)",
        frequency_hz=700.0,
        on_ms=(300, 300),
        off_ms=(180, 1200),
        repeat_until_ack=False,
        max_bursts=2,
    ),
    # Informação/conclusão: 2 pulsos breves a 1200 Hz, uma única vez.
    "notice": AlertPattern(
        key="notice",
        priority=1,
        label_pt="Conclusão / informação",
        use_pt="perfil concluído (DONE)",
        frequency_hz=1200.0,
        on_ms=(100, 100),
        off_ms=(120, 0),
        repeat_until_ack=False,
        max_bursts=1,
    ),
}

for _pattern in PATTERNS.values():
    _errors = validate_pattern(_pattern)
    if _errors:  # pragma: no cover - proteção contra edição futura inválida
        raise ValueError("; ".join(_errors))


def generate_tone_wav(
    frequency_hz: float,
    duration_ms: int,
    *,
    sample_rate: int = 44100,
    amplitude: float = 0.4,
    fade_ms: int = 5,
) -> bytes:
    """Gera um tom senoidal em WAV PCM 16 bits mono (com fade suave)."""
    if not math.isfinite(frequency_hz) or frequency_hz <= 0.0:
        raise ValueError("frequência do tom inválida")
    if duration_ms <= 0:
        raise ValueError("duração do tom inválida")
    n_samples = max(1, int(round(sample_rate * duration_ms / 1000.0)))
    fade_n = max(1, min(n_samples // 4, int(round(sample_rate * max(0, fade_ms) / 1000.0))))
    amp = max(0.0, min(1.0, float(amplitude)))
    omega = 2.0 * math.pi * float(frequency_hz) / float(sample_rate)
    frames = bytearray()
    for i in range(n_samples):
        env = 1.0
        if i < fade_n:
            env = i / float(fade_n)
        elif i >= n_samples - fade_n:
            env = (n_samples - 1 - i) / float(fade_n)
        value = amp * env * math.sin(omega * i)
        sample = int(round(max(-1.0, min(1.0, value)) * 32767.0))
        frames.extend(struct.pack("<h", sample))
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wav:
        wav.setnchannels(1)
        wav.setsampwidth(2)
        wav.setframerate(sample_rate)
        wav.writeframes(bytes(frames))
    return buf.getvalue()


def pattern_from_key(key: str) -> AlertPattern:
    try:
        return PATTERNS[key]
    except KeyError as exc:
        raise ValueError(f"padrão de alerta desconhecido: {key!r}") from exc


class AudioAlertPlayer(QObject):
    """Reproduz padrões de beep em pulsos, sem bloquear a thread da UI."""

    alertStarted = Signal(str)          # chave do padrão (danger/warning/notice)
    alertEnded = Signal(str, bool)      # chave, silenciado pelo operador?

    EXTERNAL_PLAYERS: tuple[tuple[str, tuple[str, ...]], ...] = (
        ("pw-play", ()),
        ("paplay", ()),
        ("aplay", ("-q",)),
    )

    def __init__(
        self,
        parent: QObject | None = None,
        *,
        tone_sink: object | None = None,
        backend: str | None = None,
        patterns: dict[str, AlertPattern] | None = None,
    ) -> None:
        super().__init__(parent)
        self._patterns = dict(patterns or PATTERNS)
        self._tone_sink = tone_sink
        self._backend, self._external_player, self._external_prefix = self._choose_backend(backend)
        self._wav_dir = Path(tempfile.gettempdir()) / "forno-rampa-patamar-alerts"
        self._proc: subprocess.Popen[bytes] | None = None
        # Processos externos já terminados aguardando coleta não bloqueante.
        self._stale_procs: list[tuple[subprocess.Popen[bytes], float, bool]] = []

        self._timer = QTimer(self)
        self._timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._timer.setSingleShot(True)
        self._timer.timeout.connect(self._on_step_timeout)

        self._reap_timer = QTimer(self)
        self._reap_timer.setInterval(80)
        self._reap_timer.timeout.connect(self._reap_processes)

        self._current: AlertPattern | None = None
        self._steps: tuple[tuple[bool, int], ...] = ()
        self._step_idx = 0
        self._bursts_done = 0
        self._last_acknowledged = ""

        if self._backend == "external" and not callable(self._tone_sink):
            # Pré-aquece o cache de WAV fora da thread da UI para que o
            # primeiro alerta não pague a geração do tom no caminho crítico.
            threading.Thread(
                target=self._prewarm_tones,
                name="forno-alert-prewarm",
                daemon=True,
            ).start()

    # ---- configuração/consulta ------------------------------------------------
    @property
    def backend(self) -> str:
        return self._backend

    @property
    def current_key(self) -> str:
        return self._current.key if self._current is not None else ""

    @property
    def current_pattern(self) -> AlertPattern | None:
        return self._current

    @property
    def is_active(self) -> bool:
        return self._current is not None

    @property
    def last_acknowledged(self) -> str:
        return self._last_acknowledged

    def pattern(self, key: str) -> AlertPattern:
        try:
            return self._patterns[key]
        except KeyError as exc:
            raise ValueError(f"padrão de alerta desconhecido: {key!r}") from exc

    # ---- reprodução -----------------------------------------------------------
    def play(self, key: str) -> bool:
        """Inicia o padrão ``key``; devolve True se efetivamente iniciou."""
        return self.play_pattern(self.pattern(key))

    def play_pattern(self, pattern: AlertPattern) -> bool:
        # Um aviso de menor prioridade não interrompe um de maior prioridade.
        if self._current is not None:
            if pattern.key == self._current.key:
                return False
            if pattern.priority < self._current.priority:
                return False
        self._clear_sound()
        self._last_acknowledged = ""
        self._current = pattern
        self._bursts_done = 0
        self.alertStarted.emit(pattern.key)
        self._start_burst()
        return True

    def acknowledge(self) -> str:
        """Silencia o padrão ativo (reconhecimento do operador)."""
        if self._current is None:
            return ""
        key = self._current.key
        self._last_acknowledged = key
        self._clear_sound()
        self.alertEnded.emit(key, True)
        return key

    def stop(self) -> None:
        """Encerra o som sem marcar reconhecimento (reset/IDLE/fechamento)."""
        if self._current is None and not self._timer.isActive():
            self._stop_tone_process()
            return
        key = self._current.key if self._current is not None else ""
        self._clear_sound()
        self.alertEnded.emit(key, False)

    def play_test(self, key: str = "warning") -> bool:
        """Atalho utilitário para testar um padrão pelo operador."""
        return self.play(key)

    # ---- máquina temporal -----------------------------------------------------
    def _start_burst(self) -> None:
        pattern = self._current
        if pattern is None:
            return
        self._steps = pattern.steps()
        self._step_idx = 0
        self._run_next_step()

    def _run_next_step(self) -> None:
        pattern = self._current
        if pattern is None:
            return
        if self._step_idx >= len(self._steps):
            self._on_burst_end()
            return
        is_on, duration_ms = self._steps[self._step_idx]
        if is_on:
            self._emit_tone(pattern.frequency_hz, duration_ms)
        self._timer.start(max(1, int(duration_ms)))

    def _on_step_timeout(self) -> None:
        if self._current is None:
            return
        self._step_idx += 1
        self._run_next_step()

    def _on_burst_end(self) -> None:
        pattern = self._current
        if pattern is None:
            return
        self._bursts_done += 1
        if pattern.repeat_until_ack:
            self._bursts_done = 0
            self._start_burst()
            return
        if self._bursts_done < pattern.max_bursts:
            self._start_burst()
            return
        key = pattern.key
        self._clear_sound()
        self.alertEnded.emit(key, False)

    def _clear_sound(self) -> None:
        self._timer.stop()
        self._stop_tone_process()
        self._current = None
        self._steps = ()
        self._step_idx = 0
        self._bursts_done = 0

    # ---- saída de áudio -------------------------------------------------------
    @classmethod
    def _choose_backend(cls, requested: str | None) -> tuple[str, str, tuple[str, ...]]:
        env = os.environ.get("FORNO_AUDIO_BACKEND", "").strip().lower()
        choice = (requested or env or "auto").strip().lower()
        if choice == "silent":
            return "silent", "", ()
        if choice == "qt":
            return "qt", "", ()
        found_name = ""
        found_prefix: tuple[str, ...] = ()
        for name, prefix in cls.EXTERNAL_PLAYERS:
            if shutil.which(name):
                found_name, found_prefix = name, prefix
                break
        if choice == "external":
            if found_name:
                return "external", found_name, found_prefix
            return "qt", "", ()
        if choice != "auto":
            return "qt", "", ()
        app = QApplication.instance()
        platform = str(app.platformName()).lower() if app is not None else ""
        if platform in ("offscreen", "minimal"):
            return "silent", "", ()
        if found_name:
            return "external", found_name, found_prefix
        return "qt", "", ()

    def _emit_tone(self, frequency_hz: float, duration_ms: int) -> None:
        sink = self._tone_sink
        if callable(sink):
            sink(float(frequency_hz), int(duration_ms))
            return
        if self._backend == "silent":
            return
        if self._backend == "qt":
            self._qt_beep()
            return
        try:
            wav_path = self._tone_wav_path(frequency_hz, duration_ms)
            cmd = [self._external_player, *self._external_prefix, str(wav_path)]
            self._stop_tone_process()
            self._proc = subprocess.Popen(
                cmd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        except Exception:
            self._qt_beep()

    @staticmethod
    def _qt_beep() -> None:
        try:
            QApplication.beep()
        except Exception:
            pass

    def _tone_wav_path(self, frequency_hz: float, duration_ms: int) -> Path:
        self._wav_dir.mkdir(parents=True, exist_ok=True)
        freq = int(round(float(frequency_hz)))
        ms = int(round(float(duration_ms)))
        path = self._wav_dir / f"tone_{freq}hz_{ms}ms.wav"
        if not path.is_file():
            data = generate_tone_wav(float(freq), ms)
            tmp = path.with_name(
                f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp"
            )
            try:
                tmp.write_bytes(data)
                os.replace(tmp, path)
            except OSError:
                try:
                    tmp.unlink()
                except OSError:
                    pass
                raise
        return path

    def _prewarm_tones(self) -> None:
        """Gera os WAV dos padrões configurados (roda em thread de fundo)."""
        seen: set[tuple[int, int]] = set()
        try:
            for pattern in self._patterns.values():
                freq = int(round(float(pattern.frequency_hz)))
                for on_ms in pattern.on_ms:
                    key = (freq, int(round(float(on_ms))))
                    if key in seen:
                        continue
                    seen.add(key)
                    self._tone_wav_path(float(key[0]), key[1])
        except Exception:
            # Pré-aquecimento é otimização: o caminho síncrono de _tone_wav_path
            # continua sendo o fallback se algo falhar aqui.
            pass

    def _reap_processes(self) -> None:
        """Coleta processos externos sem esperar (não bloqueia a thread da UI)."""
        now = time.monotonic()
        alive: list[tuple[subprocess.Popen[bytes], float, bool]] = []
        for proc, deadline, kill_sent in self._stale_procs:
            try:
                finished = proc.poll() is not None
            except Exception:
                finished = True
            if finished:
                continue
            if not kill_sent and now >= deadline:
                try:
                    proc.kill()
                except Exception:
                    pass
                kill_sent = True
            # Após o SIGKILL, mantém na fila até poll() confirmar a coleta;
            # isso evita processos zumbis sem chamar wait() na thread da UI.
            alive.append((proc, deadline, kill_sent))
        self._stale_procs = alive
        if not alive:
            self._reap_timer.stop()

    def _stop_tone_process(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is None:
            return
        try:
            if proc.poll() is None:
                proc.terminate()
                # Não bloqueia a UI com wait(): a morte é coletada pelo timer.
                self._stale_procs.append((proc, time.monotonic() + 0.25, False))
                if not self._reap_timer.isActive():
                    self._reap_timer.start()
        except Exception:
            try:
                proc.poll()
            except Exception:
                pass

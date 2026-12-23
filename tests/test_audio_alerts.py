"""Testes dos sinais sonoros de aviso/alerta (padrões, player e integração UI)."""

from __future__ import annotations

import io
import math
import os
import struct
import tempfile
import threading
import time
import unittest
import wave
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from forno_app.ui.audio_alerts import (
    ALERT_STANDARDS_PT,
    AUDIBLE_BAND_HZ,
    PREFERRED_BAND_HZ,
    AlertPattern,
    AudioAlertPlayer,
    PATTERNS,
    generate_tone_wav,
    pattern_from_key,
    validate_pattern,
)

try:
    from PySide6.QtWidgets import QApplication

    _HAS_QT = True
except Exception:  # pragma: no cover - depende do ambiente
    QApplication = None  # type: ignore[assignment]
    _HAS_QT = False


def _wait(app, condition, timeout: float = 5.0, step: float = 0.01) -> bool:  # type: ignore[no-untyped-def]
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        app.processEvents()
        if condition():
            return True
        time.sleep(step)
    app.processEvents()
    return bool(condition())


class AlertPatternTests(unittest.TestCase):
    def test_all_patterns_follow_auditory_signal_rules(self) -> None:
        self.assertEqual(set(PATTERNS), {"danger", "warning", "notice"})
        self.assertTrue(ALERT_STANDARDS_PT)
        self.assertIn("ISO 7731", ALERT_STANDARDS_PT)
        self.assertIn("60204-1", ALERT_STANDARDS_PT)
        self.assertIn("60073", ALERT_STANDARDS_PT)
        self.assertEqual(AUDIBLE_BAND_HZ, (300.0, 3000.0))
        self.assertEqual(PREFERRED_BAND_HZ, (500.0, 2500.0))
        for key, pattern in PATTERNS.items():
            with self.subTest(key=key):
                self.assertEqual(pattern.key, key)
                self.assertEqual(validate_pattern(pattern), [])
                self.assertTrue(
                    PREFERRED_BAND_HZ[0] <= pattern.frequency_hz <= PREFERRED_BAND_HZ[1]
                )
                self.assertTrue(
                    AUDIBLE_BAND_HZ[0] <= pattern.frequency_hz <= AUDIBLE_BAND_HZ[1]
                )
                self.assertEqual(len(pattern.on_ms), len(pattern.off_ms))
                self.assertTrue(all(ms >= 50 for ms in pattern.on_ms))
                self.assertGreater(pattern.burst_ms, 0)
                self.assertIn("Hz", pattern.description_pt())
        # Prioridades estritamente decrescentes: perigo > aviso > informação.
        self.assertGreater(PATTERNS["danger"].priority, PATTERNS["warning"].priority)
        self.assertGreater(PATTERNS["warning"].priority, PATTERNS["notice"].priority)
        # Falha é repetitiva até reconhecimento; aviso é intermitente limitado;
        # conclusão é uma única rajada curta.
        self.assertTrue(PATTERNS["danger"].repeat_until_ack)
        self.assertEqual(PATTERNS["danger"].max_bursts, 0)
        self.assertEqual(PATTERNS["danger"].pulse_count, 3)
        self.assertFalse(PATTERNS["warning"].repeat_until_ack)
        self.assertEqual(PATTERNS["warning"].pulse_count, 2)
        self.assertEqual(PATTERNS["warning"].max_bursts, 2)
        self.assertFalse(PATTERNS["notice"].repeat_until_ack)
        self.assertEqual(PATTERNS["notice"].max_bursts, 1)
        # Padrões distinguíveis entre si (frequência e/ou estrutura temporal).
        frequencies = {p.frequency_hz for p in PATTERNS.values()}
        self.assertEqual(len(frequencies), 3)
        self.assertNotEqual(PATTERNS["danger"].pulse_count, PATTERNS["warning"].pulse_count)

    def test_pattern_steps_and_lookup(self) -> None:
        danger = pattern_from_key("danger")
        steps = danger.steps()
        self.assertEqual(steps[0], (True, 250))
        self.assertEqual(steps[1], (False, 150))
        self.assertEqual(sum(duration for _on, duration in steps), danger.burst_ms)
        notice = PATTERNS["notice"]
        # Pausa final zero é omitida da sequência temporal.
        self.assertEqual(notice.steps()[-1], (True, 100))
        self.assertEqual(sum(1 for on, _d in notice.steps() if on), 2)
        with self.assertRaises(ValueError):
            pattern_from_key("inexistente")

    def test_validate_pattern_reports_violations(self) -> None:
        bad_freq = AlertPattern("x", 2, "x", "x", 200.0, (100,), (100,))
        self.assertTrue(any("frequência" in e for e in validate_pattern(bad_freq)))
        bad_priority = AlertPattern("x", 9, "x", "x", 800.0, (100,), (100,))
        self.assertTrue(any("prioridade" in e for e in validate_pattern(bad_priority)))
        bad_pulse = AlertPattern("x", 2, "x", "x", 800.0, (10,), (100,))
        self.assertTrue(any("pulso" in e for e in validate_pattern(bad_pulse)))
        bad_gap = AlertPattern("x", 2, "x", "x", 800.0, (100, 100), (10, 100))
        self.assertTrue(any("pausa interna" in e for e in validate_pattern(bad_gap)))
        bad_repeat = AlertPattern("x", 3, "x", "x", 800.0, (100,), (0,), True, 2)
        self.assertTrue(any("repetitivo" in e for e in validate_pattern(bad_repeat)))
        bad_bursts = AlertPattern("x", 2, "x", "x", 800.0, (100,), (100,), False, 0)
        self.assertTrue(any("max_bursts" in e for e in validate_pattern(bad_bursts)))


class ToneWavTests(unittest.TestCase):
    def test_generate_tone_wav_is_valid_pcm_sine_with_fade(self) -> None:
        data = generate_tone_wav(1000.0, 250, sample_rate=44100, amplitude=0.4, fade_ms=5)
        self.assertTrue(data.startswith(b"RIFF"))
        with wave.open(io.BytesIO(data), "rb") as wav:
            self.assertEqual(wav.getnchannels(), 1)
            self.assertEqual(wav.getsampwidth(), 2)
            self.assertEqual(wav.getframerate(), 44100)
            self.assertEqual(wav.getnframes(), 11025)
            frames = wav.readframes(wav.getnframes())
        samples = struct.unpack(f"<{len(frames) // 2}h", frames)
        self.assertEqual(len(samples), 11025)
        peak = max(abs(s) for s in samples)
        self.assertGreater(peak, 10000)
        self.assertLessEqual(peak, int(0.4 * 32767) + 1)
        # Fade nas bordas: primeiras/últimas amostras próximas de zero.
        self.assertLess(abs(samples[0]), 50)
        self.assertLess(abs(samples[-1]), 50)
        # Frequência aproximada por contagem de cruzamentos de zero.
        crossings = sum(
            1
            for i in range(1, len(samples))
            if (samples[i - 1] < 0 <= samples[i]) or (samples[i - 1] > 0 >= samples[i])
        )
        approx_hz = crossings / 2.0 / 0.25
        self.assertAlmostEqual(approx_hz, 1000.0, delta=25.0)

    def test_generate_tone_wav_rejects_invalid_input(self) -> None:
        for freq, ms in ((0.0, 100), (-1.0, 100), (float("nan"), 100), (1000.0, 0), (1000.0, -5)):
            with self.subTest(freq=freq, ms=ms):
                with self.assertRaises(ValueError):
                    generate_tone_wav(freq, ms)


@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class AudioAlertPlayerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        cls._settings_dir = tempfile.TemporaryDirectory()
        QSettings.setPath(
            QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls._settings_dir.name
        )
        cls.app = QApplication.instance() or QApplication([])

    @classmethod
    def tearDownClass(cls) -> None:
        cls._settings_dir.cleanup()

    @staticmethod
    def _short_patterns() -> dict[str, AlertPattern]:
        return {
            "danger": AlertPattern(
                "danger", 3, "Perigo", "teste", 1000.0, (30,), (40,), True, 0
            ),
            "warning": AlertPattern(
                "warning", 2, "Aviso", "teste", 700.0, (20, 20), (20, 40), False, 2
            ),
            "notice": AlertPattern(
                "notice", 1, "Aviso curto", "teste", 1200.0, (15,), (0,), False, 1
            ),
        }

    def test_warning_pattern_pulses_twice_and_finishes(self) -> None:
        played: list[tuple[float, int]] = []
        started: list[str] = []
        ended: list[tuple[str, bool]] = []
        player = AudioAlertPlayer(
            tone_sink=lambda f, ms: played.append((f, ms)),
            backend="silent",
            patterns=self._short_patterns(),
        )
        player.alertStarted.connect(started.append)
        player.alertEnded.connect(lambda key, ack: ended.append((key, ack)))
        self.assertTrue(player.play("warning"))
        self.assertEqual(player.current_key, "warning")
        self.assertTrue(player.is_active)
        # 2 pulsos x 2 rajadas = 4 tons de 20 ms a 700 Hz.
        self.assertTrue(_wait(self.app, lambda: len(ended) == 1, 2.0))
        self.assertEqual(played, [(700.0, 20)] * 4)
        self.assertEqual(started, ["warning"])
        self.assertEqual(ended, [("warning", False)])
        self.assertFalse(player.is_active)
        self.assertEqual(player.current_key, "")

    def test_danger_repeats_until_acknowledge_and_silences(self) -> None:
        played: list[tuple[float, int]] = []
        ended: list[tuple[str, bool]] = []
        player = AudioAlertPlayer(
            tone_sink=lambda f, ms: played.append((f, ms)),
            backend="silent",
            patterns=self._short_patterns(),
        )
        player.alertEnded.connect(lambda key, ack: ended.append((key, ack)))
        self.assertTrue(player.play("danger"))
        # Espera ao menos 2 rajadas (2 pulsos de 1000 Hz).
        self.assertTrue(_wait(self.app, lambda: len(played) >= 2, 2.0))
        self.assertTrue(player.is_active)
        # Aviso e informação não interrompem perigo ativo.
        self.assertFalse(player.play("warning"))
        self.assertFalse(player.play("notice"))
        self.assertFalse(player.play("danger"))  # mesmo padrão não reinicia
        self.assertEqual(player.current_key, "danger")
        # Reconhecimento silencia e não repete mais.
        self.assertEqual(player.acknowledge(), "danger")
        self.assertEqual(player.last_acknowledged, "danger")
        self.assertEqual(ended, [("danger", True)])
        count_at_ack = len(played)
        _wait(self.app, lambda: False, 0.15)
        self.assertEqual(len(played), count_at_ack)
        self.assertFalse(player.is_active)
        # Nova ocorrência posterior volta a soar.
        self.assertTrue(player.play("danger"))
        self.assertTrue(player.is_active)
        player.stop()
        self.assertEqual(ended[-1], ("danger", False))
        self.assertFalse(player.is_active)

    def test_notice_priority_and_unknown_key(self) -> None:
        played: list[tuple[float, int]] = []
        ended: list[tuple[str, bool]] = []
        player = AudioAlertPlayer(
            tone_sink=lambda f, ms: played.append((f, ms)),
            backend="silent",
            patterns=self._short_patterns(),
        )
        player.alertEnded.connect(lambda key, ack: ended.append((key, ack)))
        with self.assertRaises(ValueError):
            player.play("nao_existe")
        self.assertTrue(player.play("notice"))
        self.assertEqual(player.current_key, "notice")
        self.assertTrue(_wait(self.app, lambda: len(ended) == 1, 1.0))
        self.assertEqual(played, [(1200.0, 15)])
        self.assertEqual(ended[0], ("notice", False))

    def test_backend_selection_and_env_override(self) -> None:
        self.assertEqual(AudioAlertPlayer._choose_backend("silent"), ("silent", "", ()))
        self.assertEqual(AudioAlertPlayer._choose_backend("qt"), ("qt", "", ()))
        with patch.dict(os.environ, {"FORNO_AUDIO_BACKEND": "silent"}):
            self.assertEqual(AudioAlertPlayer._choose_backend(None), ("silent", "", ()))
        with patch("forno_app.ui.audio_alerts.shutil.which", return_value=None), patch.dict(
            os.environ, {"FORNO_AUDIO_BACKEND": "external"}
        ):
            self.assertEqual(AudioAlertPlayer._choose_backend(None), ("qt", "", ()))
        with patch(
            "forno_app.ui.audio_alerts.shutil.which",
            side_effect=lambda name: "/usr/bin/paplay" if name == "paplay" else None,
        ), patch.dict(os.environ, {"FORNO_AUDIO_BACKEND": "external"}):
            self.assertEqual(
                AudioAlertPlayer._choose_backend(None), ("external", "paplay", ())
            )

    def test_qt_fallback_beeps_and_tone_wav_cache(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            player = AudioAlertPlayer(backend="qt", patterns=self._short_patterns())
            player._wav_dir = Path(tmp)
            with patch.object(QApplication, "beep") as beep:
                player._emit_tone(1000.0, 50)
                self.assertEqual(beep.call_count, 1)
            path = player._tone_wav_path(1000.0, 50)
            self.assertTrue(path.is_file())
            self.assertEqual(path.name, "tone_1000hz_50ms.wav")
            self.assertTrue(path.read_bytes().startswith(b"RIFF"))
            # Cache: segunda chamada reutiliza o mesmo arquivo.
            self.assertEqual(player._tone_wav_path(1000.0, 50), path)
            self.assertEqual(
                sorted(p.name for p in Path(tmp).iterdir()), ["tone_1000hz_50ms.wav"]
            )

    def test_tone_process_stop_and_reap_do_not_block_ui(self) -> None:
        class FakeProc:
            def __init__(self) -> None:
                self.rc: int | None = None
                self.terminated = 0
                self.killed = 0
                self.wait_calls = 0

            def poll(self) -> int | None:
                return self.rc

            def terminate(self) -> None:
                self.terminated += 1

            def kill(self) -> None:
                self.killed += 1
                self.rc = -9

            def wait(self, timeout: float | None = None) -> int:
                self.wait_calls += 1
                raise AssertionError("wait() bloqueante não deve ser chamado na UI")

        player = AudioAlertPlayer(backend="silent", patterns=self._short_patterns())
        proc = FakeProc()
        player._proc = proc
        player._stop_tone_process()
        self.assertEqual(proc.terminated, 1)
        self.assertEqual(proc.wait_calls, 0)
        self.assertIsNone(player._proc)
        self.assertEqual(len(player._stale_procs), 1)
        self.assertTrue(player._reap_timer.isActive())

        # Antes do prazo, o processo continua na fila sem receber SIGKILL.
        player._reap_processes()
        self.assertEqual(proc.killed, 0)
        self.assertEqual(len(player._stale_procs), 1)

        # Passado o prazo, envia SIGKILL mas só remove após poll confirmar.
        queued, _deadline, kill_sent = player._stale_procs[0]
        player._stale_procs[0] = (queued, 0.0, kill_sent)
        player._reap_processes()
        self.assertEqual(proc.killed, 1)
        self.assertEqual(len(player._stale_procs), 1)
        player._reap_processes()
        self.assertEqual(player._stale_procs, [])
        self.assertFalse(player._reap_timer.isActive())

        # Processo que encerra sozinho após terminate é coletado sem kill.
        exiting = FakeProc()
        exiting.terminate = lambda: setattr(exiting, "rc", 0)  # type: ignore[method-assign]
        player._proc = exiting
        player._stop_tone_process()
        player._reap_processes()
        self.assertEqual(exiting.killed, 0)
        self.assertEqual(player._stale_procs, [])
        self.assertFalse(player._reap_timer.isActive())

    def test_external_backend_prewarm_runs_in_background(self) -> None:
        from forno_app.ui import audio_alerts as audio_module

        gate = threading.Event()
        started = threading.Event()
        original = audio_module.generate_tone_wav

        def slow_generate(freq: float, ms: int, **kwargs: object) -> bytes:
            started.set()
            gate.wait(2.0)
            return original(freq, ms, **kwargs)  # type: ignore[arg-type]

        with tempfile.TemporaryDirectory() as tmp, patch.object(
            audio_module.tempfile, "gettempdir", return_value=tmp
        ), patch.object(
            audio_module.shutil,
            "which",
            side_effect=lambda name: "/usr/bin/paplay" if name == "paplay" else None,
        ), patch.dict(
            os.environ, {"FORNO_AUDIO_BACKEND": "external"}
        ), patch.object(
            audio_module, "generate_tone_wav", side_effect=slow_generate
        ):
            t0 = time.monotonic()
            player = audio_module.AudioAlertPlayer()
            elapsed = time.monotonic() - t0
            try:
                self.assertEqual(player.backend, "external")
                # O construtor retorna enquanto a geração dos WAVs ainda espera.
                self.assertLess(elapsed, 0.2)
                self.assertTrue(started.wait(1.0))
                cache = Path(tmp) / "forno-rampa-patamar-alerts"
                self.assertFalse(cache.exists() and list(cache.glob("*.wav")))
            finally:
                gate.set()
            expected = {
                "tone_1000hz_250ms.wav",
                "tone_700hz_300ms.wav",
                "tone_1200hz_100ms.wav",
            }
            deadline = time.monotonic() + 2.0
            while time.monotonic() < deadline:
                names = {p.name for p in cache.glob("*.wav")} if cache.is_dir() else set()
                if expected.issubset(names):
                    break
                time.sleep(0.02)
            self.assertTrue(expected.issubset({p.name for p in cache.glob("*.wav")}))
            self.assertEqual(list(cache.glob("*.tmp")), [])
            player.stop()

    def test_concurrent_tone_wav_cache_is_atomic(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            player = AudioAlertPlayer(backend="qt", patterns=self._short_patterns())
            player._wav_dir = Path(tmp)
            barrier = threading.Barrier(6)
            results: list[Path] = []
            errors: list[BaseException] = []

            def worker() -> None:
                try:
                    barrier.wait(2.0)
                    results.append(player._tone_wav_path(1000.0, 20))
                except BaseException as exc:  # pragma: no cover - diagnóstico
                    errors.append(exc)

            threads = [threading.Thread(target=worker) for _ in range(6)]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join(5.0)
            self.assertEqual(errors, [])
            self.assertEqual(set(results), {Path(tmp) / "tone_1000hz_20ms.wav"})
            self.assertEqual(
                [p.name for p in Path(tmp).iterdir()], ["tone_1000hz_20ms.wav"]
            )


@unittest.skipUnless(_HAS_QT, "PySide6 não disponível neste ambiente")
class AudioAlertUiTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        from PySide6.QtCore import QSettings

        cls._settings_dir = tempfile.TemporaryDirectory()
        QSettings.setPath(
            QSettings.Format.NativeFormat, QSettings.Scope.UserScope, cls._settings_dir.name
        )
        cls.app = QApplication.instance() or QApplication([])
        from forno_app.ui.main_window import MainWindow

        cls.MainWindow = MainWindow

    @classmethod
    def tearDownClass(cls) -> None:
        cls._settings_dir.cleanup()

    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        self.window = self.MainWindow()
        self.window._confirm = lambda *a, **k: True
        self.played: list[tuple[float, int]] = []
        self.window.audio_alerts._tone_sink = lambda f, ms: self.played.append((f, ms))
        self.window.audio_alerts._backend = "silent"
        self.window.show()
        self.app.processEvents()
        self.window._apply_log_dir(str(self.root / "logs"))
        self.window.worker.set_time_scale(60.0)
        self.assertTrue(
            _wait(
                self.app,
                lambda: self.window.log_path_label.text().startswith(self.tmp.name),
                5.0,
            )
        )

    def tearDown(self) -> None:
        self.window.audio_alerts.stop()
        self.window._confirm = lambda *a, **k: True
        self.window.close()
        self.app.processEvents()
        self.window.worker.wait(4000)
        self.tmp.cleanup()

    def test_fault_danger_pattern_visual_indicator_silence_and_reset(self) -> None:
        w = self.window
        self.assertFalse(w.alert_indicator_label.isVisible())
        self.assertFalse(w.silence_alert_btn.isVisible())
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        w._on_state_changed("FAULT")
        w._on_fault_raised("OVERTEMP", "Temperatura acima do limite")
        self.app.processEvents()
        self.assertEqual(w.audio_alerts.current_key, "danger")
        self.assertTrue(w.audio_alerts.is_active)
        self.assertEqual(self.played[0], (1000.0, 250))
        self.assertTrue(w.fault_banner.isVisible())
        self.assertTrue(w.alert_indicator_label.isVisible())
        text = w.alert_indicator_label.text()
        self.assertIn("Falha / perigo", text)
        self.assertIn("3× 250 ms a 1000 Hz", text)
        self.assertIn("#c92a2a", w.alert_indicator_label.styleSheet())
        self.assertIn("60204-1", w.alert_indicator_label.toolTip())
        self.assertIn("ISO 7731", w.alert_indicator_label.toolTip())
        self.assertTrue(w.silence_alert_btn.isVisible())
        self.assertLessEqual(w.minimumSizeHint().width(), 900)

        # Conclusão de perfil não interrompe o padrão de perigo ativo.
        w._on_profile_completed("Perfil X")
        self.app.processEvents()
        self.assertEqual(w.audio_alerts.current_key, "danger")
        self.assertIn("Falha / perigo", w.alert_indicator_label.text())

        # Silenciar reconhece o som, mantém o banner visual e para o timer.
        w.silence_alert_btn.click()
        self.app.processEvents()
        self.assertFalse(w.audio_alerts.is_active)
        self.assertEqual(w.audio_alerts.last_acknowledged, "danger")
        self.assertTrue(w.alert_indicator_label.isVisible())
        self.assertIn("silenciado", w.alert_indicator_label.text())
        self.assertFalse(w.silence_alert_btn.isVisible())
        self.assertTrue(w.fault_banner.isVisible())
        self.assertIn("silenciado", w.statusBar().currentMessage())
        count_after_silence = len(self.played)
        _wait(self.app, lambda: False, 0.1)
        self.assertEqual(len(self.played), count_after_silence)

        # Resetar (volta a IDLE) encerra o indicador e o som.
        w._on_state_changed("IDLE")
        self.app.processEvents()
        self.assertFalse(w.alert_indicator_label.isVisible())
        self.assertFalse(w.silence_alert_btn.isVisible())
        self.assertFalse(w.audio_alerts.is_active)

    def test_warning_and_notice_patterns(self) -> None:
        w = self.window
        w._on_audio_alert("DEVIATION_WARN,LOAD")
        self.app.processEvents()
        self.assertEqual(w.audio_alerts.current_key, "warning")
        self.assertEqual(self.played[0], (700.0, 300))
        text = w.alert_indicator_label.text()
        self.assertIn("Aviso / atenção", text)
        self.assertIn("2× 300 ms a 700 Hz", text)
        self.assertIn("#ffd43b", w.alert_indicator_label.styleSheet())
        self.assertTrue(w.silence_alert_btn.isVisible())
        self.assertIn("Alarme sonoro de processo: DEVIATION_WARN,LOAD", w.statusBar().currentMessage())
        # Repetir o mesmo evento não reinicia/reempilha rajadas.
        self.assertFalse(w.audio_alerts.play("warning"))
        self.assertEqual(w.audio_alerts.current_key, "warning")
        w.silence_alert_btn.click()
        self.app.processEvents()
        self.assertFalse(w.alert_indicator_label.isVisible())

        w._on_profile_completed("Perfil Y")
        self.app.processEvents()
        self.assertEqual(w.audio_alerts.current_key, "notice")
        self.assertEqual(self.played[-1], (1200.0, 100))
        self.assertIn("Conclusão / informação", w.alert_indicator_label.text())
        self.assertIn("2× 100 ms a 1200 Hz", w.alert_indicator_label.text())
        self.assertIn("Perfil concluído: Perfil Y", w.statusBar().currentMessage())
        w.silence_alert_btn.click()
        self.app.processEvents()
        self.assertFalse(w.alert_indicator_label.isVisible())

    def test_close_stops_audio_and_static_patterns_are_documented(self) -> None:
        w = self.window
        w._on_state_changed("FAULT")
        w._on_fault_raised("SENSOR_OPEN", "Termopar aberto")
        self.assertTrue(w.audio_alerts.is_active)
        self.assertIn("NR-12", ALERT_STANDARDS_PT)
        w.close()
        self.app.processEvents()
        self.assertFalse(w.audio_alerts.is_active)


if __name__ == "__main__":
    unittest.main()

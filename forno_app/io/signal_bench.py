"""Bancada de sinalização física (CLI) — testa buzzer/baliza sem rodar o forno.

Uso típico em bancada (simulado, sem hardware)::

    python -m forno_app.io.signal_bench --profile simulated_furnace --scale 1

Com um MCU conectado (perfil com ``json.set_signaling``)::

    python -m forno_app.io.signal_bench --profile esp32 --port /dev/ttyACM0

O teste percorre a sequência: falha/perigo (buzzer + baliza vermelha) →
silenciar buzzer (baliza vermelha permanece) → desligar → aviso (âmbar) →
desligar → conclusão (verde) → desligar. O comando final ``off`` é sempre
enviado ao final (inclusive em erro), para não deixar o painel em alarme.

Isto é uma ferramenta de bancada: não substitui o teste do corte físico
independente, nem sirene/baliza certificados, nem a avaliação de risco/NR-12.
"""

from __future__ import annotations

import argparse
import sys
import time
from typing import Callable, Sequence

from ..core.signaling import (
    OFF_SIGNAL,
    SignalCommand,
    signal_for_alert,
    silence_signal,
)
from .drivers import (
    DriverRole,
    FurnaceDriver,
    create_driver,
    get_profile,
    load_profiles,
)

# (chave do padrão, ação, pausa após o comando em segundos na escala 1×)
BENCH_SEQUENCE: tuple[tuple[str, str, float], ...] = (
    ("danger", "start", 2.4),
    ("danger", "silence", 0.6),
    ("danger", "off", 0.2),
    ("warning", "start", 2.2),
    ("warning", "off", 0.2),
    ("notice", "start", 1.2),
    ("notice", "off", 0.0),
)


def _command_for_step(key: str, action: str) -> SignalCommand:
    if action == "start":
        return signal_for_alert(key, buzzer=True)
    if action == "silence":
        return silence_signal(key)
    return OFF_SIGNAL


def run_signal_sequence(
    driver: FurnaceDriver,
    *,
    sleep_fn: Callable[[float], None] = time.sleep,
    scale: float = 1.0,
    out: Callable[[str], None] = print,
    sequence: Sequence[tuple[str, str, float]] = BENCH_SEQUENCE,
) -> list[SignalCommand]:
    """Executa a sequência de bancada no driver e devolve os comandos enviados."""
    if not driver.connected:
        raise RuntimeError(f"{driver.driver_id}: conecte o driver antes do teste")
    if not driver.capabilities().supports_signaling:
        raise RuntimeError(
            f"{driver.driver_id}: perfil sem saída de sinalização física configurada "
            "(use um perfil com 'json.set_signaling' ou o simulador)"
        )
    if scale < 0.0:
        raise ValueError("scale deve ser >= 0")
    emitted: list[SignalCommand] = []
    caps = driver.capabilities()

    def keepalive() -> None:
        # Mantém o watchdog do MCU alimentado com duty 0 % durante as pausas da
        # bancada (o forno não aquece; só o enlace Modbus continua vivo).
        if caps.supports_duty and driver.role is DriverRole.SUPERVISED_DUTY:
            try:
                driver.set_output(0.0)
            except Exception:
                pass

    def hold(delay_s: float) -> None:
        if not (caps.supports_duty and driver.role is DriverRole.SUPERVISED_DUTY):
            sleep_fn(delay_s)
            return
        remaining = delay_s
        while remaining > 1e-9:
            chunk = min(0.4, remaining)
            sleep_fn(chunk)
            remaining -= chunk
            keepalive()

    out(
        "Sequência de sinalização: falha (LED vermelho) → silenciar buzzer (LED/baliza mantidos) → "
        "desligar → aviso (LED laranja) → desligar → conclusão (LED verde) → desligar"
    )
    try:
        for key, action, hold_s in sequence:
            keepalive()
            command = _command_for_step(key, action)
            driver.write_signaling(command)
            emitted.append(command)
            out(
                f"  [{key}/{action}] modo={command.mode} LEDs(verde={int(command.led_green)},"
                f"laranja={int(command.led_amber)},vermelho={int(command.led_red)}) buzzer="
                f"{'on' if command.buzzer else 'off'} baliza={command.beacon} — {command.label_pt()}"
            )
            delay = float(hold_s) * float(scale)
            if delay > 0.0:
                hold(delay)
        keepalive()
        driver.write_signaling(OFF_SIGNAL)
        emitted.append(OFF_SIGNAL)
        out(
            f"  [fim] modo=off LEDs(verde=0,laranja=0,vermelho=0) buzzer=off baliza=off — "
            f"{OFF_SIGNAL.label_pt()}"
        )
    except Exception:
        try:
            driver.write_signaling(OFF_SIGNAL)
        except Exception:
            pass
        raise
    return emitted


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="forno-signal-bench",
        description=(
            "Bancada de teste de beep/sinalizadores físicos do forno (buzzer + baliza) "
            "via driver simulado ou MCU JSON serial/TCP."
        ),
    )
    parser.add_argument("--list", action="store_true", help="lista perfis e se suportam sinalização")
    parser.add_argument("--profile", default="simulated_furnace", help="perfil de driver (padrão: simulated_furnace)")
    parser.add_argument("--role", default=None, help="papel do driver (SUPERVISED_DUTY/FULL_LOOP/READ_ONLY_MONITOR)")
    parser.add_argument("--port", default=None, help="porta serial (ex.: /dev/ttyACM0)")
    parser.add_argument("--baudrate", type=int, default=None, help="baudrate serial")
    parser.add_argument("--parity", default=None, help="paridade serial (N/E/O)")
    parser.add_argument("--slave-id", type=int, default=None, help="slave-id Modbus")
    parser.add_argument("--host", default=None, help="host TCP (perfis tcp_json/modbus_tcp)")
    parser.add_argument("--tcp-port", type=int, default=None, help="porta TCP")
    parser.add_argument("--timeout", type=float, default=None, help="timeout de comunicação (s)")
    parser.add_argument("--retries", type=int, default=None, help="tentativas por transação")
    parser.add_argument(
        "--scale",
        type=float,
        default=1.0,
        help="escala das pausas (1.0 = tempo real; 0 = sem espera; útil em simulação)",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)

    if args.list:
        for profile in sorted(load_profiles().values(), key=lambda p: (p.family, p.profile_id)):
            cap = profile.capabilities(role=profile.default_role)
            mark = "sinalização física" if cap.supports_signaling else "sem saída de sinalização"
            print(f"{profile.profile_id:20s} {profile.family:14s} {profile.driver:16s} {mark}")
        return 0

    if args.scale < 0.0:
        parser.error("--scale deve ser >= 0")

    try:
        profile = get_profile(args.profile)
    except Exception as exc:
        print(f"erro: {exc}", file=sys.stderr)
        return 2

    kwargs: dict[str, object] = {}
    if args.role:
        try:
            DriverRole(args.role)
        except ValueError:
            print(
                "erro: --role deve ser SUPERVISED_DUTY, FULL_LOOP ou READ_ONLY_MONITOR",
                file=sys.stderr,
            )
            return 2
        kwargs["role"] = args.role
    for name in ("port", "baudrate", "parity", "slave_id", "host", "tcp_port", "timeout_s", "retries"):
        arg_name = name if name not in ("timeout_s", "tcp_port", "slave_id") else {
            "timeout_s": "timeout",
            "tcp_port": "tcp_port",
            "slave_id": "slave_id",
        }[name]
        value = getattr(args, arg_name, None)
        if value is not None:
            kwargs[name] = value

    driver: FurnaceDriver | None = None
    try:
        driver = create_driver(profile, **kwargs)  # type: ignore[arg-type]
        driver.connect()
        print(f"Perfil: {profile.profile_id} ({profile.display_name}) — papel {driver.role.value}")
        if not driver.capabilities().supports_signaling:
            print(
                "Aviso: este perfil não tem saída de sinalização física configurada "
                "(use o simulador ou um perfil MCU com 'json.set_signaling').",
                file=sys.stderr,
            )
        run_signal_sequence(driver, scale=float(args.scale))
        print("Teste concluído; sinalizadores desligados.")
        return 0
    except KeyboardInterrupt:
        print("\nTeste interrompido pelo operador.", file=sys.stderr)
        return 130
    except Exception as exc:
        print(f"Falha no teste de sinalização: {exc}", file=sys.stderr)
        return 1
    finally:
        if driver is not None:
            try:
                driver.disconnect()
            except Exception:
                pass


if __name__ == "__main__":  # pragma: no cover - execução via CLI
    raise SystemExit(main())

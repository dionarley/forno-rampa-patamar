"""Driver para microcontroladores (ESP32/RP2040/AVR/STM32) via JSON serial/TCP.

O firmware do MCU expõe um protocolo simples de linhas JSON (USB-CDC/UART ou
gateway TCP local). Os nomes dos comandos/campos vêm do perfil declarativo
(``json`` no JSON do driver), evitando ``if/else`` por placa.

Exemplo de diálogo (perfil padrão):

    -> {"id": 1, "cmd": "read"}\\n
    <- {"id": 1, "ok": true, "channels": {"tc0": 25.1, "tc1": 24.8}}\\n
    -> {"id": 2, "cmd": "duty", "duty_pct": 42.5}\\n
    <- {"id": 2, "ok": true}\\n
    -> {"id": 3, "cmd": "ping"}\\n
    <- {"id": 3, "ok": true, "wd": 1}\\n

Em ``SUPERVISED_DUTY`` cada escrita de duty é seguida de heartbeat; o MCU
aplica o watchdog local e zera o SSR se o heartbeat expirar. Em ``FULL_LOOP``
o Qt apenas envia setpoints e lê canais/status. ``READ_ONLY_MONITOR`` bloqueia
qualquer escrita.
"""

from __future__ import annotations

import json
import math
import time
from typing import Any, Callable

from ...core.safety import SensorReading
from ...core.signaling import BEACON_CODES, OFF_SIGNAL, SIGNAL_MODE_CODES, SignalCommand
from .base import (
    DriverCapabilities,
    DriverConfigError,
    DriverConfirmationRequired,
    DriverError,
    DriverProtocolError,
    DriverReadOnlyError,
    DriverRole,
    DriverStatus,
    DriverTimeoutError,
    DriverWriteBlockedError,
    FurnaceDriver,
)
from .profiles import DriverProfile
from .transports import PARITY_MAP_PT, PortRegistry, TcpLineTransport, Transport


class McuDriver(FurnaceDriver):
    """MCU com firmware JSON (ESP32, RP2040, AVR, STM32) — Serial ou TCP local."""

    driver_id = "mcu"

    def __init__(
        self,
        profile: DriverProfile,
        *,
        role: str | DriverRole | None = None,
        port: str | None = None,
        baudrate: int | None = None,
        parity: str | None = None,
        stopbits: float | None = None,
        bytesize: int | None = None,
        host: str | None = None,
        tcp_port: int | None = None,
        timeout_s: float | None = None,
        retries: int | None = None,
        backoff_base_s: float = 0.05,
        backoff_max_s: float = 2.0,
        transport_factory: Callable[[], Transport] | None = None,
        clock_fn: Callable[[], float] = time.monotonic,
        sleep_fn: Callable[[float], None] = time.sleep,
    ) -> None:
        super().__init__(role=role or profile.default_role, driver_id=profile.profile_id)
        self.profile = profile
        defaults = profile.defaults
        self.driver_id = profile.profile_id
        self.transport = "tcp" if profile.driver == "tcp_json" else "serial"
        self.port = str(port if port is not None else defaults.get("port", "/dev/ttyACM0"))
        self.baudrate = int(baudrate if baudrate is not None else defaults.get("baudrate", 115200))
        parity_raw = parity if parity is not None else defaults.get("parity", "N")
        self.parity = PARITY_MAP_PT.get(str(parity_raw), str(parity_raw).upper())
        self.stopbits = float(stopbits if stopbits is not None else defaults.get("stopbits", 1))
        self.bytesize = int(bytesize if bytesize is not None else defaults.get("bytesize", 8))
        self.host = str(host if host is not None else defaults.get("host", "127.0.0.1"))
        self.tcp_port = int(tcp_port if tcp_port is not None else defaults.get("tcp_port", defaults.get("port_tcp", 8765)))
        self.timeout_s = float(timeout_s if timeout_s is not None else defaults.get("timeout_s", 0.4))
        self.retries = max(0, int(retries if retries is not None else defaults.get("retries", 1)))
        self.backoff_base_s = max(0.0, float(backoff_base_s))
        self.backoff_max_s = max(0.0, float(backoff_max_s))
        self._transport_factory = transport_factory
        self._transport: Transport | None = None
        self._clock = clock_fn
        self._sleep = sleep_fn
        self._next_id = 0
        if self.transport == "tcp":
            self._bus_key = f"tcp:{self.host}:{self.tcp_port}"
        else:
            self._bus_key = f"serial:{self.port}"
        self._bus = PortRegistry.guard(self._bus_key)
        json_conf = profile.json_map
        self._terminator = str(json_conf.get("terminator") or "\n").encode("ascii")
        self._max_payload = self.capabilities().max_payload_bytes

    # ---- capacidades/estado --------------------------------------------------
    def capabilities(self) -> DriverCapabilities:
        caps = self.profile.capabilities(role=self.role.value)
        caps.family = "mcu"
        caps.transport = self.transport
        return caps

    @property
    def connected(self) -> bool:
        return self._connected and self._transport is not None and bool(getattr(self._transport, "is_open", True))

    def connect(self) -> None:
        if self.connected:
            return
        if self._transport_factory is not None:
            transport = self._transport_factory()
        elif self.transport == "tcp":
            transport = TcpLineTransport(self.host, self.tcp_port, timeout_s=self.timeout_s)
        else:
            from .transports import PyserialTransport

            transport = PyserialTransport(
                self.port,
                baudrate=self.baudrate,
                bytesize=self.bytesize,
                parity=self.parity,
                stopbits=self.stopbits,
                timeout_s=self.timeout_s,
            )
        try:
            transport.open()
        except DriverError:
            raise
        except Exception as exc:
            raise DriverError(f"{self.driver_id}: falha ao abrir transporte {self.transport}: {exc}") from exc
        self._transport = transport
        self._connected = True
        self._last_error = ""

    def disconnect(self) -> None:
        transport = self._transport
        if transport is None:
            self._connected = False
            return
        # Fail-safe: em SUPERVISED_DUTY tenta zerar o duty antes de fechar.
        if self.role is DriverRole.SUPERVISED_DUTY and self.capabilities().supports_duty:
            try:
                self._command("set_output", value=0.0, critical=True)
            except Exception:
                pass
        try:
            transport.close()
        except Exception:
            pass
        self._transport = None
        self._connected = False

    # ---- protocolo JSON de linhas -------------------------------------------
    def _backoff_delay(self, attempt: int) -> float:
        if self.backoff_base_s <= 0.0:
            return 0.0
        return min(self.backoff_max_s, self.backoff_base_s * (2 ** attempt))

    def _json_conf(self, key: str) -> dict[str, Any]:
        conf = self.profile.json_map.get(key)
        return dict(conf) if isinstance(conf, dict) else {}

    def _build_request(self, key: str, *, value: float | None = None, extra: dict[str, Any] | None = None) -> dict[str, Any]:
        conf = self._json_conf(key)
        if not conf:
            raise DriverWriteBlockedError(
                f"{self.driver_id}: comando JSON {key!r} não mapeado no perfil {self.profile.profile_id}"
            )
        req: dict[str, Any] = {"cmd": str(conf.get("cmd") or key)}
        if value is not None:
            field = str(conf.get("value_field") or "value")
            req[field] = round(float(value), 3) if float(value).is_integer() is False else int(round(value))
        if extra:
            req.update(extra)
        return req

    def _transact(self, request: dict[str, Any]) -> dict[str, Any]:
        transport = self._transport
        if transport is None or not self._connected:
            raise DriverError(f"{self.driver_id}: porta não está aberta")
        self._next_id += 1
        req_id = self._next_id
        if self._json_conf("read").get("request_id_field", True):
            request = dict(request)
            request.setdefault("id", req_id)
        line = json.dumps(request, ensure_ascii=False, separators=(",", ":")).encode("utf-8") + self._terminator
        if self._max_payload is not None and len(line) > self._max_payload:
            self._framing_errors += 1
            raise DriverConfigError(
                f"{self.driver_id}: payload de requisição {len(line)} bytes excede limite de {self._max_payload} bytes"
            )
        last_error: DriverError | None = None
        for attempt in range(self.retries + 1):
            try:
                with self._bus.transaction():
                    try:
                        transport.reset_input_buffer()
                    except Exception:
                        pass
                    transport.write(line)
                    read_limit = (self._max_payload or 2048) + 1
                    raw = transport.readline(max_bytes=read_limit)
                if not raw:
                    self._timeout_errors += 1
                    raise DriverTimeoutError(f"{self.driver_id}: sem resposta do MCU (timeout)")
                if self._max_payload is not None and len(raw) > self._max_payload:
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"{self.driver_id}: resposta {len(raw)} bytes excede limite de {self._max_payload} bytes"
                    )
                try:
                    data = json.loads(raw.decode("utf-8").strip())
                except (UnicodeDecodeError, json.JSONDecodeError) as exc:
                    self._framing_errors += 1
                    raise DriverProtocolError(f"{self.driver_id}: resposta JSON inválida: {exc}") from exc
                if not isinstance(data, dict):
                    self._framing_errors += 1
                    raise DriverProtocolError(f"{self.driver_id}: resposta JSON deve ser um objeto")
                if "id" in data and data.get("id") is not None and int(data["id"]) != req_id:
                    self._framing_errors += 1
                    raise DriverProtocolError(
                        f"{self.driver_id}: id de resposta inesperado {data.get('id')} (esperado {req_id})"
                    )
                if data.get("ok") is False or data.get("error"):
                    self._framing_errors += 1
                    raise DriverProtocolError(f"{self.driver_id}: MCU recusou o comando: {data.get('error')}")
                self._last_error = ""
                return data
            except DriverError as exc:
                last_error = exc
                self._last_error = str(exc)
                if attempt < self.retries:
                    self._retry_count += 1
                    delay = self._backoff_delay(attempt)
                    if delay > 0.0:
                        self._sleep(delay)
            except Exception as exc:
                self._framing_errors += 1
                last_error = DriverError(f"{self.driver_id}: erro de comunicação serial/TCP: {exc}")
                self._last_error = str(last_error)
                if attempt < self.retries:
                    self._retry_count += 1
                    delay = self._backoff_delay(attempt)
                    if delay > 0.0:
                        self._sleep(delay)
        assert last_error is not None
        raise last_error

    def _command(self, key: str, *, value: float | None = None, extra: dict[str, Any] | None = None, critical: bool = True) -> dict[str, Any]:
        request = self._build_request(key, value=value, extra=extra)
        return self._transact(request)

    # ---- API FurnaceDriver ---------------------------------------------------
    def read_channels(self) -> dict[str, SensorReading]:
        caps = self.capabilities()
        conf = self._json_conf("read")
        if not conf:
            raise DriverConfigError(f"{self.driver_id}: perfil sem mapeamento 'json.read'")
        data = self._transact({"cmd": str(conf.get("cmd") or "read")})
        container_key = conf.get("channels_field")
        source = data.get(str(container_key)) if container_key else data
        if not isinstance(source, dict):
            raise DriverProtocolError(f"{self.driver_id}: resposta sem objeto de canais")
        channel_map = conf.get("channel_map") or {}
        out: dict[str, SensorReading] = {}
        root_fault = data.get(conf.get("fault_field") or "fault")
        canonical_names = [caps.control_channel] + list(caps.aux_channels)
        for name in canonical_names:
            mapping = channel_map.get(name, name)
            alias = mapping.get("alias") if isinstance(mapping, dict) else mapping
            scale = float(mapping.get("scale", 1.0)) if isinstance(mapping, dict) else 1.0
            if alias in source:
                raw = source[alias]
            elif name in source:
                raw = source[name]
            elif name == caps.control_channel and "pv_c" in data:
                raw = data["pv_c"]
            else:
                if name == caps.control_channel:
                    raise DriverProtocolError(f"{self.driver_id}: canal de controle {name!r} ausente na resposta")
                continue
            fault: str | None = None
            if isinstance(raw, dict):
                fault = raw.get("fault") or root_fault
                temp_val = raw.get("temp_c", raw.get("value"))
            else:
                fault = root_fault
                temp_val = raw
            if fault is not None and str(fault).lower() in ("", "none", "ok", "0", "null"):
                fault = None
            if fault is not None:
                out[name] = SensorReading(temp_c=math.nan, fault=str(fault))
                continue
            try:
                temp_c = float(temp_val) * scale
            except (TypeError, ValueError) as exc:
                raise DriverProtocolError(f"{self.driver_id}: valor inválido no canal {name!r}: {temp_val!r}") from exc
            out[name] = SensorReading(temp_c=temp_c, fault=None)
        return out

    def set_output(self, duty_pct: float) -> None:
        duty = self._apply_duty_guard(duty_pct)
        self._command("set_output", value=duty)
        if self.role is DriverRole.SUPERVISED_DUTY:
            self.heartbeat()

    def set_setpoint(self, sp_c: float) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite setpoint")
        caps = self.capabilities()
        if not caps.supports_setpoint:
            raise DriverWriteBlockedError(f"{self.driver_id}: perfil não suporta escrita de setpoint")
        self._command("set_setpoint", value=float(sp_c))
        if self.role is DriverRole.SUPERVISED_DUTY:
            self.heartbeat()

    def heartbeat(self) -> None:
        if self._json_conf("heartbeat"):
            self._command("heartbeat")

    def write_signaling(self, command: SignalCommand | None = None) -> None:
        """Envia o comando JSON de sinalização (buzzer/baliza) ao MCU."""
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(
                f"{self.driver_id}: READ_ONLY_MONITOR não permite comandar sinalizadores"
            )
        conf = self._json_conf("set_signaling")
        if not conf:
            raise DriverWriteBlockedError(
                f"{self.driver_id}: perfil sem mapeamento 'json.set_signaling'"
            )
        cmd = command or OFF_SIGNAL
        if not isinstance(cmd, SignalCommand):
            raise ValueError("comando de sinalização inválido")
        mode_values = conf.get("mode_values")
        beacon_values = conf.get("beacon_values")
        mode = (
            mode_values.get(cmd.mode, cmd.mode_code)
            if isinstance(mode_values, dict)
            else SIGNAL_MODE_CODES[cmd.mode]
        )
        beacon = (
            beacon_values.get(cmd.beacon, cmd.beacon_code)
            if isinstance(beacon_values, dict)
            else BEACON_CODES[cmd.beacon]
        )
        extra = {
            str(conf.get("mode_field") or "mode"): mode,
            str(conf.get("buzzer_field") or "buzzer"): 1 if cmd.buzzer else 0,
            str(conf.get("beacon_field") or "beacon"): beacon,
            str(conf.get("led_red_field") or "led_red"): 1 if cmd.led_red else 0,
            str(conf.get("led_amber_field") or "led_amber"): 1 if cmd.led_amber else 0,
            str(conf.get("led_green_field") or "led_green"): 1 if cmd.led_green else 0,
        }
        self._command("set_signaling", extra=extra)

    def set_mode(self, mode: str, *, confirm: bool = False) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite troca de modo")
        if not confirm:
            raise DriverConfirmationRequired(
                "troca AUTO/MANUAL em hardware conectado exige confirmação explícita (confirm=True)"
            )
        normalized = str(mode).strip().lower()
        if normalized not in ("auto", "manual"):
            raise ValueError("modo deve ser 'auto' ou 'manual'")
        conf = self._json_conf("mode")
        if not conf:
            raise DriverWriteBlockedError(f"{self.driver_id}: perfil não mapeia comando de modo")
        values = conf.get("values") or {}
        value = values.get(normalized, normalized)
        self._command("mode", extra={str(conf.get("value_field") or "mode"): value})

    def set_alarm_limits(self, *, high: float | None = None, low: float | None = None, confirm: bool = False) -> None:
        if self.role is DriverRole.READ_ONLY_MONITOR:
            raise DriverReadOnlyError(f"{self.driver_id}: READ_ONLY_MONITOR não permite alterar alarmes")
        if not confirm:
            raise DriverConfirmationRequired(
                "alteração de limites de alarme em hardware conectado exige confirmação explícita (confirm=True)"
            )
        if high is None and low is None:
            raise ValueError("informe ao menos um limite (high ou low)")
        if high is not None:
            self._command("set_alarm_high", value=float(high))
        if low is not None:
            self._command("set_alarm_low", value=float(low))

    def read_status(self) -> DriverStatus:
        status = DriverStatus(
            connected=self.connected,
            driver_id=self.driver_id,
            role=self.role.value,
            transport=self.transport,
            register_map_version=self.profile.register_map_version,
            device_id=self.port if self.transport != "tcp" else f"{self.host}:{self.tcp_port}",
            comm_ok=self.connected,
            crc_errors=self._crc_errors,
            framing_errors=self._framing_errors,
            timeout_errors=self._timeout_errors,
            retry_count=self._retry_count,
            writes_throttled=self._writes_throttled,
            last_error=self._last_error,
        )
        if not self.connected:
            status.comm_ok = False
            return status
        conf = self._json_conf("status")
        if not conf:
            return status
        try:
            data = self._transact({"cmd": str(conf.get("cmd") or "status")})
            status.firmware_version = str(
                data.get(conf.get("firmware_field") or "firmware")
                or data.get("firmware_version")
                or ""
            )
            status.device_id = str(data.get(conf.get("device_id_field") or "device_id") or status.device_id)
            fault = data.get(conf.get("fault_field") or "fault")
            if fault not in (None, "", "none", "NONE", 0, False):
                status.fault_code = str(fault)
                status.fault_description = str(data.get("fault_description") or fault)
            if "watchdog_expired" in data:
                status.watchdog_expired = bool(data.get("watchdog_expired"))
            status.comm_ok = True
        except DriverError as exc:
            status.comm_ok = False
            status.last_error = str(exc)
            self._last_error = str(exc)
        status.crc_errors = self._crc_errors
        status.framing_errors = self._framing_errors
        status.timeout_errors = self._timeout_errors
        status.retry_count = self._retry_count
        return status

    # ---- fingerprint/sessão --------------------------------------------------
    def config_fingerprint(self) -> dict[str, Any]:
        data = super().config_fingerprint()
        if self.transport == "tcp":
            data.pop("port", None)
            data.pop("baudrate", None)
            data["host"] = self.host
            data["tcp_port"] = self.tcp_port
        data.update(
            {
                "transport": self.transport,
                "profile_id": self.profile.profile_id,
                "register_map_version": self.profile.register_map_version,
            }
        )
        return data

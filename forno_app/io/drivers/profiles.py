"""Carregamento dos perfis declarativos de drivers (``io/profiles/*.json``)."""

from __future__ import annotations

import json
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .base import DriverCapabilities, DriverConfigError, DriverRole

PROFILES_DIR = Path(__file__).resolve().parent.parent / "profiles"
SUPPORTED_FAMILIES = ("simulation", "mcu", "pid_controller")
SUPPORTED_DRIVERS = (
    "simulated_furnace",
    "hil_replay",
    "modbus_rtu",
    "modbus_tcp",
    "serial_json",
    "tcp_json",
)


@dataclass(frozen=True)
class DriverProfile:
    path: Path
    raw: dict[str, Any]

    @property
    def profile_id(self) -> str:
        return str(self.raw["profile_id"])

    @property
    def display_name(self) -> str:
        return str(self.raw.get("display_name") or self.profile_id)

    @property
    def family(self) -> str:
        return str(self.raw.get("family") or "pid_controller")

    @property
    def model(self) -> str:
        return str(self.raw.get("model") or self.profile_id)

    @property
    def driver(self) -> str:
        return str(self.raw["driver"])

    @property
    def transport(self) -> str:
        """Tipo de enlace do perfil: ``serial``, ``tcp``, ``simulation`` ou ``replay``."""
        raw_transport = self.raw.get("transport")
        if isinstance(raw_transport, dict):
            tipo = str(raw_transport.get("type") or "tcp").lower()
            return "serial" if tipo in ("serial", "modbus_rtu", "serial_json") else "tcp"
        if raw_transport:
            tipo = str(raw_transport).lower()
            return "serial" if tipo in ("serial", "modbus_rtu", "serial_json") else "tcp"
        mapping = {
            "modbus_rtu": "serial",
            "serial_json": "serial",
            "modbus_tcp": "tcp",
            "tcp_json": "tcp",
            "simulated_furnace": "simulation",
            "hil_replay": "replay",
        }
        return mapping.get(self.driver, "serial")

    @property
    def tcp_host(self) -> str | None:
        raw_transport = self.raw.get("transport")
        if isinstance(raw_transport, dict):
            host = raw_transport.get("host")
            if host:
                return str(host)
        host = self.defaults.get("host")
        return str(host) if host else None

    @property
    def tcp_port(self) -> int | None:
        raw_transport = self.raw.get("transport")
        if isinstance(raw_transport, dict):
            port = raw_transport.get("port")
            if port is not None:
                return int(port)
        port = self.defaults.get("tcp_port", self.defaults.get("port_tcp"))
        if port is not None:
            return int(port)
        if self.driver == "modbus_tcp":
            return int(self.defaults.get("port", 502))
        return None

    @property
    def defaults(self) -> dict[str, Any]:
        data = self.raw.get("defaults")
        return dict(data) if isinstance(data, dict) else {}

    @property
    def default_role(self) -> str:
        return str(self.raw.get("role") or DriverRole.SUPERVISED_DUTY.value)

    @property
    def supported_roles(self) -> tuple[str, ...]:
        roles = self.raw.get("supported_roles")
        if isinstance(roles, list) and roles:
            return tuple(str(r) for r in roles)
        return (self.default_role,)

    @property
    def register_map_version(self) -> str:
        return str(self.raw.get("register_map_version") or self.raw.get("version") or "1.0")

    @property
    def limitations(self) -> tuple[str, ...]:
        raw = self.raw.get("limitations")
        if not isinstance(raw, list):
            return ()
        return tuple(str(x) for x in raw)

    @property
    def registers(self) -> dict[str, dict[str, Any]]:
        regs = self.raw.get("registers")
        if not isinstance(regs, dict):
            return {}
        return {str(k): dict(v) for k, v in regs.items() if isinstance(v, dict)}

    @property
    def json_map(self) -> dict[str, Any]:
        data = self.raw.get("json")
        return dict(data) if isinstance(data, dict) else {}

    @property
    def signaling(self) -> dict[str, Any]:
        """Configuração opcional de sinalização física (LEDs/baliza/buzzer)."""
        data = self.raw.get("signaling")
        return dict(data) if isinstance(data, dict) else {}

    @property
    def write_rate_limit_hz(self) -> float | None:
        value = self.raw.get("write_rate_limit_hz", self.defaults.get("write_rate_limit_hz"))
        if value is None:
            return None
        try:
            hz = float(value)
        except (TypeError, ValueError):
            return None
        return hz if hz > 0 else None

    def capabilities(self, role: str | None = None) -> DriverCapabilities:
        raw_caps = self.raw.get("capabilities") if isinstance(self.raw.get("capabilities"), dict) else {}
        role_value = role or self.default_role
        tc_types_raw = raw_caps.get("thermocouple_types") or ["K"]
        tc_types = tuple(str(t).upper() for t in tc_types_raw)
        range_raw = raw_caps.get("range_c") or [-50.0, 1250.0]
        try:
            range_min, range_max = float(range_raw[0]), float(range_raw[1])
        except (TypeError, ValueError, IndexError):
            range_min, range_max = -50.0, 1250.0
        control_channel = str(raw_caps.get("control_channel") or "pv_control")
        aux_raw = raw_caps.get("aux_channels") or []
        support_duty = bool(raw_caps.get("supports_duty", self.driver in ("modbus_rtu", "modbus_tcp", "serial_json", "tcp_json", "simulated_furnace")))
        support_sp = bool(raw_caps.get("supports_setpoint", self.driver in ("modbus_rtu", "modbus_tcp", "serial_json", "tcp_json")))
        support_signaling = bool(
            raw_caps.get(
                "supports_signaling",
                "set_signaling" in self.json_map
                or bool(self.signaling)
                or self.driver == "simulated_furnace",
            )
        )
        pid_in_driver = bool(raw_caps.get("pid_in_driver", False))
        if role_value == DriverRole.FULL_LOOP.value:
            pid_in_driver = True
            support_duty = False
        if role_value == DriverRole.READ_ONLY_MONITOR.value:
            support_duty = False
            support_sp = False
        watchdog = raw_caps.get("local_watchdog_timeout_s")
        max_payload = raw_caps.get("max_payload_bytes")
        extra = {k: v for k, v in raw_caps.items() if k not in {
            "thermocouple_types", "range_c", "control_channel", "aux_channels",
            "supports_duty", "supports_setpoint", "supports_ramp_programs",
            "supports_alarm_limits", "supports_mode_switch", "supports_signaling",
            "pid_in_driver", "local_watchdog_timeout_s", "max_payload_bytes",
        }}
        return DriverCapabilities(
            family=self.family,
            transport=self.transport,
            max_channels=int(raw_caps.get("max_channels", 1)),
            thermocouple_types=tc_types,
            thermocouple_type=str(raw_caps.get("thermocouple_type", tc_types[0] if tc_types else "K")).upper(),
            range_min_c=range_min,
            range_max_c=range_max,
            control_channel=control_channel,
            aux_channels=tuple(str(c) for c in aux_raw),
            supports_duty=support_duty,
            supports_setpoint=support_sp,
            supports_ramp_programs=bool(raw_caps.get("supports_ramp_programs", False)),
            supports_alarm_limits=bool(raw_caps.get("supports_alarm_limits", self.driver in ("modbus_rtu", "modbus_tcp"))),
            supports_mode_switch=bool(raw_caps.get("supports_mode_switch", self.driver in ("modbus_rtu", "modbus_tcp"))),
            supports_signaling=support_signaling,
            pid_in_driver=pid_in_driver,
            local_watchdog_timeout_s=float(watchdog) if watchdog is not None else None,
            max_payload_bytes=int(max_payload) if max_payload is not None else None,
            write_rate_limit_hz=self.write_rate_limit_hz,
            limitations=self.limitations,
            simulation=self.family == "simulation" and self.driver == "simulated_furnace",
            extra=extra,
        )


def validate_profile(raw: dict[str, Any]) -> None:
    if not isinstance(raw, dict):
        raise DriverConfigError("perfil de driver deve ser um objeto JSON")
    for key in ("profile_id", "display_name", "family", "driver"):
        if not raw.get(key):
            raise DriverConfigError(f"perfil de driver sem campo obrigatório: {key}")
    if raw["family"] not in SUPPORTED_FAMILIES:
        raise DriverConfigError(f"família inválida: {raw['family']!r}")
    if raw["driver"] not in SUPPORTED_DRIVERS:
        raise DriverConfigError(f"driver inválido: {raw['driver']!r}")
    role = str(raw.get("role") or DriverRole.SUPERVISED_DUTY.value)
    roles = [str(r) for r in (raw.get("supported_roles") or [role])]
    for r in roles:
        if r not in {x.value for x in DriverRole}:
            raise DriverConfigError(f"role inválido no perfil {raw['profile_id']}: {r!r}")
    if role not in roles:
        roles.append(role)
    if raw["driver"] in ("modbus_rtu", "modbus_tcp"):
        regs = raw.get("registers")
        if not isinstance(regs, dict) or "pv" not in regs:
            raise DriverConfigError(f"perfil Modbus {raw['profile_id']} precisa mapear o registro 'pv'")
    defaults = raw.get("defaults")
    if defaults is not None and not isinstance(defaults, dict):
        raise DriverConfigError(f"defaults inválido no perfil {raw['profile_id']}")


def load_profile_file(path: str | Path) -> DriverProfile:
    p = Path(path)
    try:
        raw = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError) as exc:
        raise DriverConfigError(f"falha ao ler perfil {p.name}: {exc}") from exc
    validate_profile(raw)
    return DriverProfile(path=p, raw=raw)


def load_profiles(directory: str | Path | None = None) -> dict[str, DriverProfile]:
    base = Path(directory) if directory is not None else PROFILES_DIR
    result: dict[str, DriverProfile] = {}
    if not base.is_dir():
        return result
    for path in sorted(base.glob("*.json")):
        profile = load_profile_file(path)
        if profile.profile_id in result:
            raise DriverConfigError(f"profile_id duplicado: {profile.profile_id}")
        result[profile.profile_id] = profile
    return result


def get_profile(profile_id: str, directory: str | Path | None = None) -> DriverProfile:
    profiles = load_profiles(directory)
    try:
        return profiles[profile_id]
    except KeyError as exc:
        raise DriverConfigError(f"perfil de driver desconhecido: {profile_id!r}") from exc


def profiles_by_family(family: str, directory: str | Path | None = None) -> list[DriverProfile]:
    profiles = load_profiles(directory)
    out = [p for p in profiles.values() if p.family == family]
    return sorted(out, key=lambda p: (p.family, p.display_name))

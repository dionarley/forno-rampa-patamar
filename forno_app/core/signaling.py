"""Lógica pura de sinalização física (buzzer + baliza) por prioridade de alerta.

Este módulo não conhece Qt, relógio nem hardware: traduz o estado de alerta do
forno em um comando de saída para o painel/sinalizadores físicos. A mesma
semântica é usada pela UI, pelo worker e pelo simulador de bancada.

Codificação (compatível com o comando JSON ``signal`` dos perfis MCU e com o
registro de sinalização Modbus):

* ``mode``: 0 = off, 1 = notice (conclusão), 2 = warning (aviso), 3 = danger (falha);
* ``buzzer``: 0/1 (habilita o padrão sonoro local do MCU/sirene; 0 silencia);
* ``beacon``: 0 = off, 1 = verde, 2 = âmbar, 3 = vermelho (torre/baliza física);
* ``led_red``, ``led_amber``, ``led_green``: 0/1 — três LEDs físicos distintos,
  acesos conforme a prioridade (vermelho=falha, laranja=aviso, verde=conclusão).
  O LED e a baliza permanecem acesos quando apenas o buzzer é silenciado.

O alarme de perigo mantém a baliza vermelha mesmo após o silenciamento do
buzzer; a falha continua travada até o reset manual. Aviso mantém a baliza
âmbar enquanto a condição de processo estiver presente. Conclusão usa verde
até o próximo início/reset. Em falha de comunicação, o firmware/ hardware de
sinalização deve assumir localmente o estado de perigo (ver docs/seguranca.md).
"""

from __future__ import annotations

from dataclasses import dataclass

SIGNAL_MODES: tuple[str, ...] = ("off", "notice", "warning", "danger")
SIGNAL_MODE_CODES: dict[str, int] = {"off": 0, "notice": 1, "warning": 2, "danger": 3}
BEACON_COLORS: tuple[str, ...] = ("off", "green", "amber", "red")
BEACON_CODES: dict[str, int] = {"off": 0, "green": 1, "amber": 2, "red": 3}
BEACON_BY_MODE: dict[str, str] = {
    "off": "off",
    "notice": "green",
    "warning": "amber",
    "danger": "red",
}
LED_COLORS: tuple[str, ...] = ("green", "amber", "red")
LED_BY_MODE: dict[str, tuple[str, ...]] = {
    "off": (),
    "notice": ("green",),
    "warning": ("amber",),
    "danger": ("red",),
}
# Mapa padrão de bits do registro Modbus de sinalização (função 0x06, endereço 1).
DEFAULT_SIGNAL_BITS: dict[str, int] = {
    "led_red": 0,
    "led_amber": 1,
    "led_green": 2,
    "beacon": 3,
    "buzzer": 4,
}

MODE_LABELS_PT: dict[str, str] = {
    "off": "Desligado",
    "notice": "Conclusão / informação",
    "warning": "Aviso / atenção",
    "danger": "Falha / perigo",
}
BEACON_LABELS_PT: dict[str, str] = {
    "off": "apagada",
    "green": "verde",
    "amber": "âmbar",
    "red": "vermelha",
}
LED_LABELS_PT: dict[str, str] = {
    "green": "verde",
    "amber": "laranja",
    "red": "vermelho",
}


@dataclass(frozen=True)
class SignalCommand:
    """Estado desejado para os sinalizadores físicos."""

    mode: str = "off"
    buzzer: bool = False
    beacon: str = "off"

    def __post_init__(self) -> None:
        if self.mode not in SIGNAL_MODES:
            raise ValueError(f"modo de sinalização inválido: {self.mode!r}")
        if self.beacon not in BEACON_COLORS:
            raise ValueError(f"cor de baliza inválida: {self.beacon!r}")
        object.__setattr__(self, "buzzer", bool(self.buzzer))

    @property
    def mode_code(self) -> int:
        return SIGNAL_MODE_CODES[self.mode]

    @property
    def beacon_code(self) -> int:
        return BEACON_CODES[self.beacon]

    @property
    def active(self) -> bool:
        return self.mode != "off" or self.buzzer or self.beacon != "off"

    @property
    def leds(self) -> tuple[str, ...]:
        """Cores dos LEDs físicos acesos por este comando (derivadas da prioridade)."""
        return LED_BY_MODE[self.mode]

    @property
    def led_red(self) -> bool:
        return "red" in self.leds

    @property
    def led_amber(self) -> bool:
        return "amber" in self.leds

    @property
    def led_green(self) -> bool:
        return "green" in self.leds

    def to_wire(self) -> dict[str, int]:
        """Payload numérico compacto para o comando JSON ``signal`` do MCU."""
        return {
            "mode": self.mode_code,
            "buzzer": 1 if self.buzzer else 0,
            "beacon": self.beacon_code,
            "led_red": 1 if self.led_red else 0,
            "led_amber": 1 if self.led_amber else 0,
            "led_green": 1 if self.led_green else 0,
        }

    def bitmask(self, bits: dict[str, int] | None = None) -> int:
        """Máscara de bits para o registro Modbus de sinalização (LEDs, baliza, buzzer)."""
        mapping = dict(DEFAULT_SIGNAL_BITS)
        if bits:
            mapping.update({str(k): int(v) for k, v in bits.items()})
        active = {
            "led_red": self.led_red,
            "led_amber": self.led_amber,
            "led_green": self.led_green,
            "beacon": self.beacon != "off",
            "buzzer": self.buzzer,
        }
        value = 0
        for name, on in active.items():
            if on:
                pos = int(mapping.get(name, -1))
                if 0 <= pos <= 15:
                    value |= 1 << pos
        return value

    def label_pt(self) -> str:
        if not self.active:
            return "sinalizadores desligados"
        parts = [MODE_LABELS_PT[self.mode]]
        if self.leds:
            parts.append("LED " + "/".join(LED_LABELS_PT[c] for c in self.leds) + " aceso")
        else:
            parts.append("LEDs apagados")
        parts.append("buzzer ligado" if self.buzzer else "buzzer silenciado")
        parts.append(f"baliza {BEACON_LABELS_PT[self.beacon]}")
        return " · ".join(parts)


OFF_SIGNAL = SignalCommand()


def signal_for_alert(key: str, *, buzzer: bool = True) -> SignalCommand:
    """Comando físico correspondente a um padrão de alerta (danger/warning/notice)."""
    mode = str(key).strip().lower()
    if mode == "off":
        return OFF_SIGNAL
    if mode not in ("notice", "warning", "danger"):
        raise ValueError(f"alerta de sinalização desconhecido: {key!r}")
    return SignalCommand(mode=mode, buzzer=bool(buzzer), beacon=BEACON_BY_MODE[mode])


def silence_signal(key: str) -> SignalCommand:
    """Reconhece/silencia o buzzer mantendo a indicação visual pertinente.

    Perigo mantém a baliza vermelha (falha travada); aviso mantém a baliza âmbar
    enquanto a condição existir. Conclusão/informação é apenas momentânea e
    desliga por completo ao ser reconhecida.
    """
    mode = str(key).strip().lower()
    if mode == "danger":
        return SignalCommand("danger", False, "red")
    if mode == "warning":
        return SignalCommand("warning", False, "amber")
    return OFF_SIGNAL


def automatic_signal_for_sample(
    *,
    state: str,
    fault_code: str = "",
    guard_action: str = "",
    alarm_codes: str = "",
    profile_name: str = "",
    event: str = "",
) -> tuple[str, str]:
    """Deriva ``(chave_origem, modo)`` a partir de uma amostra de telemetria.

    ``state`` é o valor textual de ``FurnaceState``. A chave de origem permite
    ao worker saber quando uma ocorrência nova deve voltar a soar mesmo após um
    silenciamento anterior.
    """
    fault = str(fault_code or "").strip()
    action = str(guard_action or "").strip()
    codes = str(alarm_codes or "").strip()
    state_txt = str(state or "").strip()
    if fault:
        return f"FAULT:{fault}", "danger"
    if codes or action in ("HOLD_SOAK", "NOTIFY_AUDIO_CMD"):
        mode = "danger" if action == "FAULT" else "warning"
        return f"GUARD:{action}:{codes}", mode
    if state_txt == "DONE" and str(event or "") == "profile_complete":
        return f"DONE:{profile_name}", "notice"
    if action == "FAULT":
        return "GUARD:FAULT", "danger"
    return "", "off"


__all__ = [
    "BEACON_BY_MODE",
    "BEACON_CODES",
    "BEACON_COLORS",
    "BEACON_LABELS_PT",
    "DEFAULT_SIGNAL_BITS",
    "LED_BY_MODE",
    "LED_COLORS",
    "LED_LABELS_PT",
    "MODE_LABELS_PT",
    "OFF_SIGNAL",
    "SIGNAL_MODES",
    "SIGNAL_MODE_CODES",
    "SignalCommand",
    "automatic_signal_for_sample",
    "signal_for_alert",
    "silence_signal",
]

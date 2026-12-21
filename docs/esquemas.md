# Esquemas de dados e protocolos

## 1. Perfil JSON (`profiles/*.json`)

Arquivo UTF-8, `schema_version = 1`. Escrito de forma atômica pelo
`ProfileStore` (arquivo `.tmp` + `fsync` + `os.replace`).

```json
{
  "schema_version": 1,
  "name": "SAE 4140 — Normalização",
  "description": "Normalização de aço SAE 4140: aquecimento a 300 °C/h até 870 °C, patamar de 45 min e resfriamento natural até 100 °C.",
  "material": "SAE 4140",
  "max_temp_c": 1000.0,
  "segments": [
    {
      "name": "Aquecimento e patamar de normalização",
      "target_c": 870.0,
      "ramp_rate_c_h": 300.0,
      "soak_min": 45.0,
      "controlled_cooling": false,
      "cooling_rate_c_h": 120.0,
      "cooling_end_c": 100.0
    }
  ]
}
```

### Campos

| Campo | Tipo | Unidade | Regra |
|---|---|---|---|
| `schema_version` | int | — | Deve ser `1`. |
| `name` | string | — | Obrigatório, não vazio. |
| `description` | string | — | Opcional (padrão `""`). |
| `material` | string | — | Opcional (padrão `""`). |
| `max_temp_c` | number | °C | `50 ≤ max_temp_c ≤ 1200` (teto absoluto `HARD_MAX_TEMP_C`). |
| `segments` | array | — | Pelo menos 1 segmento. |
| `segments[].name` | string | — | Obrigatório, não vazio. |
| `segments[].target_c` | number | °C | `0 < target_c ≤ max_temp_c`. |
| `segments[].ramp_rate_c_h` | number | °C/h | `0 < taxa ≤ 6000` (100 °C/min). No editor pode ser digitada em °C/min; é convertida para °C/h ao salvar. |
| `segments[].soak_min` | number | min | `0 ≤ soak_min ≤ 10000`. `0` elimina o patamar. |
| `segments[].controlled_cooling` | bool | — | Permitido **somente no último segmento**. |
| `segments[].cooling_rate_c_h` | number | °C/h | Usado quando `controlled_cooling=true`: `0 < taxa ≤ 6000`. |
| `segments[].cooling_end_c` | number | °C | Se controlado: `20 ≤ cooling_end_c < target_c`. Se natural: `20 ≤ cooling_end_c ≤ 1200`. |

### Semântica dos segmentos

- O primeiro segmento parte da temperatura medida no início (`PV`), sem degrau de
  setpoint. Cada segmento seguinte parte do setpoint do segmento anterior.
- **Rampa**: `SP` sobe (ou desce) linearmente a `ramp_rate_c_h` até `target_c`.
- **Patamar**: `SP = target_c` por `soak_min` minutos; o cronômetro só conta enquanto
  `|PV − SP| ≤ 3 °C` (tolerância padrão de `EngineConfig.soak_tolerance_c`).
- **Resfriamento** (somente após o último segmento):
  - `controlled_cooling=true`: `SP` desce a `cooling_rate_c_h` até `cooling_end_c`
    (o PID só aquece; segura a taxa limitando a perda); `DONE` quando o `SP` chega a
    `cooling_end_c` e `PV ≤ cooling_end_c + 2 °C` (`cool_tolerance_c`);
  - `controlled_cooling=false`: aquecedor desligado (duty 0 %); `DONE` quando
    `PV ≤ cooling_end_c`.
- Unidades: internamente as taxas são sempre °C/h; `Segment.ramp_rate_c_min` e
  `set_ramp_rate(valor, RateUnit.C_PER_MIN)` fazem a conversão (×60 / ÷60).

### Limites absolutos de segurança

Independentes do perfil: leitura válida em `[-10, 1250] °C`, teto absoluto do forno
`1150 °C`, margem de sobretemperatura sobre `max_temp_c` de `+20 °C`. O perfil rejeita
`max_temp_c > 1200 °C` e o motor de segurança corta acima de 1150 °C.

---

## 2. CSV de telemetria

Arquivo append-only (`logs/forno_AAAAMMDD_HHMMSS.csv`; no modo headless,
`<log-dir>/headless_sim.csv`). Uma linha por passo de controle (~4 Hz no tempo real).
Cabeçalho fixo, oito colunas na ordem:

```csv
timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code
2026-12-20T22:00:00.250-03:00,0.250,RAMP,0,25.2,25.1,76.0,
2026-12-20T22:00:00.500-03:00,0.500,RAMP,0,25.2,25.2,76.0,
2026-12-20T22:00:00.750-03:00,0.750,FAULT,0,25.2,nan,0.0,SENSOR_OPEN
```

| Coluna | Formato | Descrição |
|---|---|---|
| `timestamp_iso` | ISO 8601 com fuso e milissegundos | Horário local do passo. |
| `elapsed_s` | decimal (`.`), 3 casas | Tempo acumulado do controlador desde a abertura (s). |
| `state` | `IDLE`, `RAMP`, `SOAK`, `COOL`, `HOLD`, `DONE`, `FAULT` | Estado da máquina. |
| `seg_idx` | inteiro ≥ 0 | Índice do segmento atual (base 0). |
| `sp_c` | decimal, 2 casas | Setpoint em °C. |
| `pv_c` | decimal, 2 casas ou `nan` | Temperatura medida em °C (`nan` em falha de sensor). |
| `duty_pct` | decimal, 2 casas | Duty comandado ao SSR em % (0–100). |
| `fault_code` | vazio ou código | `SENSOR_OPEN`, `SENSOR_SHORT`, `SENSOR_RANGE`, `SENSOR_FREEZE`, `THERMAL_RUNAWAY`, `OVERTEMP`, `COMM_LOSS`. |

Gravação: `flush` a cada ~1 s, `fsync` a cada ~5 s e no fechamento; abertura em modo
`append` (nunca sobrescreve logs anteriores; o cabeçalho só é escrito em arquivo novo).

---

## 3. Protocolo serial Modbus RTU

`SerialModbusBackend` (`forno_app/io/serial_modbus.py`) atua como **mestre Modbus RTU**
sobre serial 8N1 (padrão 9600 baud, slave 1, timeout 0,2 s, 1 retry).

### Função `0x04` — Read Input Registers

Requisição (8 bytes): `[slave_id][0x04][0x0000][0x0002][CRC16 lo][CRC16 hi]`

Resposta (9 bytes): `[slave_id][0x04][0x04][reg0 hi][reg0 lo][reg1 hi][reg1 lo][CRC lo][CRC hi]`

| Registro | Endereço | Tipo | Conteúdo |
|---|---|---|---|
| 0 | `0x0000` | int16 com sinal | Temperatura × 10 (°C). Ex.: `8505` → 850,5 °C. `-32768` é tratado como leitura inválida. |
| 1 | `0x0001` | int16 (usa byte baixo) | Status do sensor: `0` ok, `1` aberto (→ `SENSOR_OPEN`), `2` curto (→ `SENSOR_SHORT`), `3` fora de faixa (→ `SENSOR_RANGE`). |

### Função `0x06` — Write Single Register

Requisição (8 bytes): `[slave_id][0x06][0x0000][0x0001 se ligado / 0x0000 se desligado][CRC lo][CRC hi]`

A resposta deve ser o **eco exato** da requisição (8 bytes); qualquer divergência
gera `BackendError` → `COMM_LOSS` → `FAULT`. Cada escrita serve também como
**watchdog kick** do MCU: se o mestre ficar > 2 s sem escrever, o firmware deve
desligar o SSR localmente.

### Erros

Timeout/leitura curta, CRC inválido, `slave_id` inesperado, exceção Modbus
(`func | 0x80`) ou eco inválido levantam `BackendError`; o worker converte em leitura
com `fault = "comm"`, o que leva o motor a `FAULT` (duty 0 %). O backend usa
`pyserial` (import tardio; sem `pyserial` instalado, `open()` levanta `BackendError`).

CRC: Modbus CRC-16 (polinômio `0xA001`, inicial `0xFFFF`), transmitido little-endian
(`lo`, `hi`). Vetor de teste: `01 03 00 00 00 0A` → `0xC5CD` no fio (`0xCDC5` em
inteiro).

---

## 4. Snapshot de sessão (`session_state.json`)

Local padrão: `$XDG_DATA_HOME/forno-rampa-patamar/session_state.json` (ou
`~/.local/share/forno-rampa-patamar/session_state.json`). Escrita atômica
(`.tmp` + `fsync` + `os.replace`).

```json
{
  "timestamp_iso": "2026-12-20T22:10:00.000-03:00",
  "state": "SOAK",
  "profile": { "schema_version": 1, "name": "…", "segments": [ … ] },
  "seg_idx": 0,
  "elapsed_s": 7200.0,
  "pv_c": 868.9,
  "sp_c": 870.0,
  "pid": { "kp": 3.0, "ki": 0.04, "kd": 400.0 },
  "ssr_window_s": 2.0,
  "manual_duty_pct": 0.0
}
```

- Gravado ao iniciar e a cada ~5 s enquanto o estado está em
  `RAMP/SOAK/COOL/HOLD/FAULT`.
- Removido em `DONE`, `abort`, `reset_fault` e ao descartar na restauração.
- Na abertura, se existir snapshot com `state` ativo e `profile` presente, a UI
  oferece **Restaurar perfil e ganhos** (carrega o perfil no editor e aplica
  ganhos/janela via `ControlEngine.restore_config_from_snapshot`) ou **Descartar**.
  O forno nunca é religado automaticamente e o perfil não é retomado de onde parou.

---

## 5. Arquivos e diretórios

| Caminho | Conteúdo |
|---|---|
| `profiles/*.json` | Repositório de perfis (editável na UI, recarregável). |
| `logs/forno_*.csv` | Telemetria por sessão (diretório configurável na UI). |
| `~/.local/share/forno-rampa-patamar/session_state.json` | Snapshot de recuperação. |

# Esquemas de dados e protocolos

## 1. Perfil JSON (`profiles/*.json`)

Arquivo UTF-8, `schema_version = 2` (versões `1` e `2` são aceitas na leitura; um
arquivo v1 é migrado em memória para o schema atual com `workpiece = null`,
`scaling_policy.enabled = false` e `scale_mode = "fixed"` nos segmentos). Escrito de
forma atômica pelo `ProfileStore` (arquivo `.tmp` + `fsync` + `os.replace`).

```json
{
  "schema_version": 2,
  "name": "SAE 4140 — Normalização",
  "description": "Normalização de aço SAE 4140: aquecimento a 300 °C/h até 870 °C, patamar de 45 min e resfriamento natural até 100 °C.",
  "material": "SAE 4140",
  "max_temp_c": 1000.0,
  "workpiece": null,
  "scaling_policy": {"version": 1, "enabled": false},
  "gain_profiles": [],
  "segments": [
    {
      "name": "Aquecimento e patamar de normalização",
      "target_c": 870.0,
      "ramp_rate_c_h": 300.0,
      "soak_min": 45.0,
      "soak_delay_min": 0.0,
      "scale_mode": "fixed",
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
| `schema_version` | int | — | Deve ser `1` ou `2` (novos perfis são salvos como `2`). |
| `name` | string | — | Obrigatório, não vazio. |
| `description` | string | — | Opcional (padrão `""`). |
| `material` | string | — | Opcional (padrão `""`). |
| `max_temp_c` | number | °C | `50 ≤ max_temp_c ≤ 1200` (teto absoluto `HARD_MAX_TEMP_C`). |
| `segments` | array | — | Pelo menos 1 segmento. |
| `segments[].name` | string | — | Obrigatório, não vazio. |
| `segments[].target_c` | number | °C | `0 < target_c ≤ max_temp_c`. |
| `segments[].ramp_rate_c_h` | number | °C/h | `0 < taxa ≤ 6000` (100 °C/min). No editor pode ser digitada em °C/min; é convertida para °C/h ao salvar. |
| `segments[].soak_min` | number | min | `0 ≤ soak_min ≤ 10000`. `0` elimina o patamar. |
| `segments[].soak_delay_min` | number | min | Opcional (padrão `0`). Atraso antes de contar o patamar; com escalonamento ativo é recalculado por `soak_delay_per_in_min × seção_critica_in` (limitado a `soak_delay_max_min`). |
| `segments[].scale_mode` | string | — | `fixed` (override explícito, não escalonar) ou `geometry` (aplicar a política à peça ativa). Padrão `fixed`. |
| `workpiece` | object ou null | — | Opcional. Ver bloco `workpiece` abaixo. Obrigatório quando `scaling_policy.enabled = true`. |
| `scaling_policy` | object ou null | — | Opcional. Política de escalonamento (padrão desativada). |
| `gain_profiles` | array | — | Opcional. Faixas de ganho PID/SSR por massa/liga/geometria; se vazio, o motor usa as faixas padrão internas. |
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

### Bloco `workpiece`

| Campo | Tipo | Unidade | Regra |
|---|---|---|---|
| `material_liga` | string | — | Obrigatório, ex.: `SAE_4140`. |
| `geometria` | string | — | `cilindro_solido`, `tubo_oco`, `bloco` ou `custom`. |
| `diametro_mm` | number | mm | Diâmetro externo (cilindro/tubo) ou lado A do bloco. |
| `diametro_interno_mm` | number/null | mm | Obrigatório em `tubo_oco`; deve ser menor que `diametro_mm`. |
| `comprimento_mm` | number | mm | Comprimento (ou lado B do bloco). |
| `largura_mm`, `altura_mm` | number/null | mm | Opcionais para `bloco` (padrão: usa `diametro_mm` como lado quadrado). |
| `volume_mm3` | number/null | mm³ | Obrigatório em `custom` sem sobrescrita de massa. |
| `espessura_secao_mm` | number/null | mm | Se omitida: raio no cilindro, `(D−d)/2` no tubo, metade da menor dimensão no bloco. |
| `densidade_kg_m3` | number | kg/m³ | Padrão `7850`. |
| `massa_kg` + `massa_override` | number + bool | kg | Com `massa_override=true`, usa a massa informada; caso contrário calcula pelo volume × densidade. |
| `source_type` | string | — | Origem: `manual` (padrão), `stl`, `step`, `dxf` ou `svg`. Peças CAD usam `geometria="custom"` com `volume_mm3` preenchido. |
| `source_path` | string/null | — | Caminho local do arquivo no momento da importação (informativo; o arquivo não é relido ao abrir o perfil). |
| `hash_sha256` | string/null | — | SHA-256 do arquivo CAD importado, para reprodutibilidade. |
| `unidade_entrada` | string | — | `mm` (padrão), `cm`, `in`; `px` (25,4/96 mm) apenas para `svg`. |
| `extrusao_mm` | number/null | mm | Profundidade/comprimento de extrusão; obrigatório (> 0) para `dxf`/`svg`. |
| `area_2d_mm2` | number/null | mm² | Área líquida do perfil 2D (contorno externo − furos/ilhas). Obrigatória em `dxf`/`svg`. |
| `area_superficial_cm2` | number/null | cm² | Área superficial do sólido (malha fechada, STEP ou `2×área + perímetro×extrusão`). |
| `bbox_mm` | `[x,y,z]`/null | mm | Dimensões da caixa envolvente; em 2D, `z = extrusao_mm`. |
| `fator_forma_secao` | number | — | Padrão `2.0`: seção crítica estimada = `fator × volume / área superficial` (mm). |
| `secao_critica_override_mm` | number/null | mm | Alias informativo de `espessura_secao_mm` (override manual da seção). |

Derivados (informativos no JSON): `massa_calculada_kg`, `espessura_secao_efetiva_mm`,
`secao_critica_in` (`espessura_secao_efetiva_mm / 25,4`), `secao_critica_mm`,
`secao_critica_estimada_mm`, `volume_cm3`, `razao_sv_cm` (área superficial / volume) e
`massa_termica_relativa` (`massa_kg / 1 kg`). `gain_profile` (opcional) força um perfil
de ganhos pelo nome. Como todas as métricas calculadas e overrides ficam gravados no
JSON, o perfil continua reproduzível mesmo se o arquivo CAD original for movido ou
apagado.

### Bloco `scaling_policy`

Versão atual `version = 1`. Campos principais e padrões: `enabled=false`;
patamar `soak_base_min=20`, `soak_min_per_in=15`, `soak_floor_min=10`,
`soak_ceiling_min=480`, `soak_respect_base_min=true` (nunca reduz o patamar literal);
rampa `ramp_cap_base_c_h=600`, `ramp_ref_thickness_mm=25`, `ramp_ref_mass_kg=1`,
expoentes `0,7` (espessura) e `0,25` (massa), piso/teto `20/6000 °C/h`; resfriamento
controlado com a mesma forma e base `300 °C/h`; atraso `soak_delay_per_in_min=0`,
`soak_delay_max_min=60`; alerta de têmpera `quench_air_max_in=0,25` e
`quench_oil_threshold_in=0,60`; `use_load_gain_profiles=true`.

- **Patamar:** `max(soak_min_base, clamp(soak_base_min + soak_min_per_in × seção_in))`
  (ou o valor calculado puro se `soak_respect_base_min=false`).
- **Rampa/resfriamento:** `teto = base × (ref_espessura/espessura)^exp_t ×
  (ref_massa/massa)^exp_m` limitado a `[piso, teto]`; a taxa final é `min(taxa_base,
  teto)` (a política nunca acelera o perfil).
- **Alertas:** `seção_in ≤ quench_air_max_in` → ar calmo; `≥ quench_oil_threshold_in`
  → alerta para usar óleo aquecido/agitado; entre ambos → resfriamento rápido.

### Bloco `gain_profiles`

Lista de faixas `{name, min_mass_kg, max_mass_kg (null = sem teto), kp, ki, kd,
ssr_window_s, material_liga?, geometria?}`. A seleção prioriza `workpiece.gain_profile`
(nome exato), depois a faixa que contém a massa efetiva com maior especificidade
(liga/geometria) e menor `min_mass_kg`. As faixas padrão internas vão de carga leve
(até 0,5 kg) a muito pesada (> 25 kg). Os limites de sensor congelado/runaway do
`SafetyConfig` são multiplicados por `min(4, max(1, massa_kg^0,35))`.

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

### Metadados laterais do ciclo (`<stem>.meta.json`)

Ao iniciar cada perfil, o worker (e o simulador headless) grava ao lado do CSV um
arquivo JSON com escrita atômica, preservando as 8 colunas do CSV:

```json
{
  "schema_version": 1,
  "csv_file": "forno_20261221_002115.csv",
  "cycles": [
    {
      "timestamp_iso": "2026-12-21T00:21:15.538-03:00",
      "controller_version": "0.1.0",
      "profile": {"name": "…", "material": "SAE 4140", "schema_version": 2, "max_temp_c": 1000.0},
      "workpiece": {"geometria": "cilindro_solido", "massa_kg": 4.624032, "secao_critica_in": 0.984252, "...": "..."},
      "scaling": {"policy_enabled": true, "adjusted_segments": [0, 1], "changed_diffs": ["..."], "warnings": ["..."], "total_duration_s": 29572.1},
      "effective_profile": {"schema_version": 2, "segments": ["..."]},
      "effective_config": {"kp": 3.2, "ki": 0.04, "kd": 450.0, "ssr_window_s": 2.5, "gain_profile": "Eixo médio (2 a 8 kg)", "load_scale_factor": 1.71, "safety": {"...": "..."}, "workpiece": {"...": "..."}}
    }
  ]
}
```

Cada novo ciclo no mesmo CSV acrescenta uma entrada em `cycles`.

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

## 3b. Drivers declarativos e JSON de sessão de hardware

Os perfis de driver ficam em `forno_app/io/profiles/*.json` e descrevem cada enlace
sem código específico por modelo:

```json
{
  "profile_id": "novus_n1040",
  "display_name": "Novus N1040/N1100/N2000 — Modbus-RTU",
  "family": "pid_controller",
  "driver": "modbus_rtu",
  "register_map_version": "novus-n1040-1.0",
  "role": "FULL_LOOP",
  "supported_roles": ["FULL_LOOP", "SUPERVISED_DUTY", "READ_ONLY_MONITOR"],
  "write_rate_limit_hz": 1.0,
  "defaults": {
    "port": "/dev/ttyUSB0", "baudrate": 9600, "parity": "N",
    "stopbits": 1, "bytesize": 8, "slave_id": 1,
    "timeout_s": 0.5, "retries": 2
  },
  "capabilities": {
    "max_channels": 1, "thermocouple_types": ["K", "N", "J", "S", "R"],
    "range_c": [-50.0, 1250.0], "control_channel": "pv_control",
    "aux_channels": [], "pid_in_driver": true
  },
  "registers": {
    "pv":  { "address": 0, "function": 3, "data_type": "int16", "scale": 0.1, "access": 1 },
    "sp":  { "address": 1, "function": 3, "data_type": "int16", "scale": 0.1, "access": 3 },
    "out": { "address": 2, "function": 3, "data_type": "uint16", "scale": 1.0, "access": 3 }
  },
  "limitations": ["Escrita limitada a 1 Hz para proteger a EEPROM."]
}
```

Campos de registro: `address`, `function` (3/4 leitura; 6/16 escrita), `data_type`
(`int16`, `uint16`, `int32`, `uint32`), `scale`, `offset`, `endianness` e
`byte_order` (`big`/`little`), `access` (1 = somente leitura, 3 = leitura/escrita),
`min`/`max`, `values` (mapa de estados, ex.: `mode` auto/manual), `write_rate_limit_s`
e sentinelas `fault_open_value`/`fault_short_value`. Perfis MCU usam o bloco `json`
(`read`, `set_output`, `set_setpoint`, `heartbeat`, `status`, `mode`,
`set_alarm_high`/`set_alarm_low`), com `capabilities.local_watchdog_timeout_s` e
`max_payload_bytes` (AVR: 96 B). Enlaces TCP indicam `defaults.host`/`tcp_port` ou
`transport: {"type": "modbus_tcp", "host": ..., "port": ...}`.
O papel (`FULL_LOOP`, `SUPERVISED_DUTY`, `READ_ONLY_MONITOR`) é escolhido na conexão
e altera as capacidades negociadas. A UI oferece família → modelo, porta/baud/
paridade/slave-ID (serial) ou host/porta TCP, e `Testar comunicação` lê PV, ID/versão
e canais.

Ao conectar com sucesso, o worker grava atomicamente (`.tmp` + `fsync` +
`os.replace`) `hardware_session.json` ao lado de `session_state.json`:

```json
{
  "schema_version": 1,
  "timestamp_iso": "2026-12-21T10:00:00-03:00",
  "driver_id": "novus_n1040",
  "transport": "serial",
  "register_map_version": "novus-n1040-1.0",
  "role": "FULL_LOOP",
  "config_hash": "<sha256 da configuração efetiva>",
  "device_id": "/dev/ttyUSB0@9600",
  "firmware_version": "…",
  "session": { "driver_id": "…", "role": "…", "config_hash": "…" },
  "capabilities": { "control_channel": "pv_control", "aux_channels": [], "thermocouple_types": ["K", "…"], "pid_in_driver": true, "max_payload_bytes": null, "local_watchdog_timeout_s": null }
}
```

### Exemplo de replay HIL (`hil_replay`)

CSV com cabeçalho `elapsed_s,pv_c` e colunas opcionais `pv_aux_c`, `fault_code`
(ver `examples/hil_replay_exemplo.csv`). O replay é determinístico: cada
`read_channels()` retorna a linha correspondente ao tempo de bancada e `advance(dt)`
anda com `dt × speed`; `loop=true` recomeça do início, `loop=false` permanece na
última linha.

## 4. Snapshot de sessão (`session_state.json`)

Local padrão: `$XDG_DATA_HOME/forno-rampa-patamar/session_state.json` (ou
`~/.local/share/forno-rampa-patamar/session_state.json`). Escrita atômica
(`.tmp` + `fsync` + `os.replace`).

```json
{
  "timestamp_iso": "2026-12-20T22:10:00.000-03:00",
  "state": "SOAK",
  "profile": { "schema_version": 2, "name": "…", "segments": [ … ] },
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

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
      "soak_duration_s": 2700.0,
      "soak_delay_min": 0.0,
      "soak_strategy": "strict_soak",
      "soak_tolerance_c": null,
      "deviation_warn_c": 10.0,
      "deviation_crit_c": 25.0,
      "delta_t_max_c": 40.0,
      "max_dpvdt_c_min": 40.0,
      "sensor_lag_max_s": 600.0,
      "warn_action": "NOTIFY_AUDIO_CMD",
      "crit_action": "HOLD_SOAK",
      "runaway_action": "FAULT",
      "delta_t_action": "FAULT",
      "sensor_lag_action": "HOLD_SOAK",
      "scale_mode": "fixed",
      "controlled_cooling": false,
      "cooling_rate_c_h": 120.0,
      "cooling_end_c": 100.0
    }
  ],
  "carburizing": null
}
```

Para perfis de cementação em caixa, `schema_version` é `2` com o bloco
`carburizing` preenchido e os campos de processo/supervisão nos segmentos (exemplo
completo em `profiles/sae1020_cementacao_caixa_ciclo_longo.json`).

### Campos

| Campo | Tipo | Unidade | Regra |
|---|---|---|---|
| `schema_version` | int | — | Deve ser `1` ou `2` (novos perfis são salvos como `2`). |
| `name` | string | — | Obrigatório, não vazio. |
| `description` | string | — | Opcional (padrão `""`). |
| `material` | string | — | Opcional (padrão `""`). |
| `max_temp_c` | number | °C | `50 ≤ max_temp_c ≤ 1200` (teto absoluto `HARD_MAX_TEMP_C`). É o teto de segurança do perfil; a compatibilidade com a liga compara `max_target_c` (derivado = maior `segments[].target_c`, não serializado). |
| `segments` | array | — | Pelo menos 1 segmento. |
| `segments[].name` | string | — | Obrigatório, não vazio. |
| `segments[].target_c` | number | °C | `0 < target_c ≤ max_temp_c`. |
| `segments[].ramp_rate_c_h` | number | °C/h | `0 < taxa ≤ 6000` (100 °C/min). No editor pode ser digitada em °C/min; é convertida para °C/h ao salvar. |
| `segments[].soak_min` | number | min | `0 ≤ soak_min ≤ 10000`. `0` elimina o patamar. Sincronizado a partir de `soak_duration_s` na leitura. |
| `segments[].soak_duration_s` | number/null | s | Duração **exata** do patamar (`0 ≤ x ≤ 600000`, ou seja `MAX_SOAK_MIN × 60`). Quando presente, prevalece sobre `soak_min`, que é recalculado (`soak_duration_s / 60`) em `from_dict()`; `to_dict()` sempre serializa o valor efetivo. |
| `segments[].soak_strategy` | string | — | `strict_soak` (padrão; zera o progresso ao sair da banda de tolerância) ou `accumulated_soak` (preserva o acumulado; pausa automática em desvio grave). |
| `segments[].soak_tolerance_c` | number/null | °C | `null` usa `EngineConfig.soak_tolerance_c` (3 °C); quando informado, `(0, 100]`. |
| `segments[].deviation_warn_c` | number | °C | Limite de aviso de desvio do patamar (`> 0`, padrão `10`, deve ser `≤ deviation_crit_c`). |
| `segments[].deviation_crit_c` | number | °C | Limite crítico de desvio do patamar (`≥ deviation_warn_c`, padrão `25`). |
| `segments[].delta_t_max_c` | number | °C | Diferença máxima entre `PV_controle` e `PV_aux`/carga (`> 0`, padrão `40`). |
| `segments[].max_dpvdt_c_min` | number | °C/min | Limite de subida (`dPV/dt`) para detecção de runaway com pouco aquecimento (`> 0`, padrão `40`). |
| `segments[].sensor_lag_max_s` | number | s | Tempo máximo de atraso do termopar de carga em relação ao controle durante `RAMP`/`SOAK` (`≥ 0`, padrão `600`; `0` desativa). |
| `segments[].warn_action`, `crit_action`, `runaway_action`, `delta_t_action`, `sensor_lag_action` | string | — | Ações de supervisão em `LOG_ONLY`, `NOTIFY_AUDIO_CMD`, `HOLD_SOAK` ou `FAULT`. Padrões: `NOTIFY_AUDIO_CMD`, `HOLD_SOAK`, `FAULT`, `FAULT`, `HOLD_SOAK`. |
| `carburizing` | object ou null | — | Opcional. Bloco de cementação em caixa (ver abaixo). Sua presença libera resfriamento controlado em segmentos intermediários e ativa pré-voo/supervisão/checkpoint na UI. |
| `segments[].soak_delay_min` | number | min | Opcional (padrão `0`). Atraso antes de contar o patamar; com escalonamento ativo é recalculado por `soak_delay_per_in_min × seção_critica_in` (limitado a `soak_delay_max_min`). |
| `segments[].scale_mode` | string | — | `fixed` (override explícito, não escalonar) ou `geometry` (aplicar a política à peça ativa). Padrão `fixed`. Exceção de sessão: com o toggle da Visão geral ligado, todos os segmentos escalonam na cópia em memória, sem alterar este campo no arquivo. |
| `workpiece` | object ou null | — | Opcional. Ver bloco `workpiece` abaixo. Obrigatório quando `scaling_policy.enabled = true`. |
| `scaling_policy` | object ou null | — | Opcional. Política de escalonamento (padrão desativada); presets Padrão/Conservador/Rápido na UI apenas preenchem estes campos. |
| `gain_profiles` | array | — | Opcional. Faixas de ganho PID/SSR por massa/liga/geometria; se vazio, o motor usa as faixas padrão internas. |
| `taxonomy_path`, `catalog_version`, `data_source_ref` | string/null | — | Opcionais (somente metadados do catálogo aberto). Só são serializados quando não vazios; perfis legados sem essas chaves continuam válidos e idênticos no roundtrip. `data_source_ref` tem o formato `data/alloys_open/catalog.json#<entry_id>`. |
| `cooling_medium` | string/null | — | Opcional (metadado de processo, indicativo). Valores aceitos: `ar`, `ar_forcado`, `oleo`, `agua`, `salmoura`, `sal`, `gas`, `forno`; lido em minúsculas, só serializado quando presente. |
| `atmosphere` | string/null | — | Opcional (metadado de processo, indicativo). Valores aceitos: `ar`, `protetora`, `endotermica`, `caixa`, `vacuo`, `gas`, `sal`; lido em minúsculas, só serializado quando presente. |
| `soak_rule_min_per_mm` | number/null | min/mm | Opcional (metadado de processo, `0 < x ≤ 20`). Ex.: 3 min/mm para austenitização de aço-liga, ~2,362 min/mm para PWHT 1 h/25,4 mm; só serializado quando presente. Diferente de `scaling_policy.soak_min_per_mm`, não altera cálculo por si só. |
| `segments[].controlled_cooling` | bool | — | Permitido no **último segmento** ou em segmento intermediário quando o perfil tem `carburizing` (ex.: resfriamento em caixa antes do reaquecimento para têmpera). |
| `segments[].cooling_rate_c_h` | number | °C/h | Usado quando `controlled_cooling=true`: `0 < taxa ≤ 6000`. |
| `segments[].cooling_end_c` | number | °C | Se controlado: `20 ≤ cooling_end_c < target_c`. Se natural: `20 ≤ cooling_end_c ≤ 1200`. |

### Semântica dos segmentos

- O primeiro segmento parte da temperatura medida no início (`PV`), sem degrau de
  setpoint. Cada segmento seguinte parte do setpoint do segmento anterior.
- **Rampa**: `SP` sobe (ou desce) linearmente a `ramp_rate_c_h` até `target_c`.
- **Patamar**: `SP = target_c` por `soak_duration_s` (ou `soak_min × 60`). O tempo é
  contado por relógio monotônico âncora + diferença quando o motor recebe
  `monotonic_s` (sem deriva em ciclos de 12–48+ h) e só avança enquanto
  `|PV − SP| ≤ soak_tolerance_c` (padrão 3 °C). Em `strict_soak`, sair da banda zera o
  acumulado; em `accumulated_soak`, o acumulado é preservado. O patamar fecha
  exatamente em `duration_s`.
- **Supervisão multiponto** (por passo, quando há `carburizing`/regras de processo):
  - `SOAK`: `|PV − target| > deviation_warn_c` → `DEVIATION_WARN`;
    `> deviation_crit_c` → `DEVIATION_CRIT`;
  - com `PV_aux`/carga: `|PV_controle − PV_aux| > delta_t_max_c` → `DELTA_T_MAX`;
    leitura auxiliar inválida → `AUX_SENSOR_FAULT`; atraso `PV_controle − PV_aux >
    deviation_warn_c` por `sensor_lag_max_s` em `RAMP`/`SOAK` → `SENSOR_LAG`;
  - `dPV/dt > max_dpvdt_c_min` com duty anterior ≤ 5 % ou em resfriamento/`HOLD` →
    `RUNAWAY_DPVDT`.
  A ação resultante é a mais severa: `FAULT > HOLD_SOAK > NOTIFY_AUDIO_CMD > LOG_ONLY`.
  `HOLD_SOAK` pausa o patamar (estado `HOLD`, `hold_reason`) preservando o acumulado e
  retoma quando a condição cessa; `FAULT` mapeia para `PROCESS_DEVIATION`,
  `LOAD_TEMP_DEVIATION`, `SENSOR_LAG` ou `RUNAWAY_RATE`.
- **Resfriamento** (após o último segmento ou em segmento intermediário com
  `controlled_cooling=true` quando há `carburizing`):
  - `controlled_cooling=true`: `SP` desce a `cooling_rate_c_h` até `cooling_end_c`
    (o PID só aquece; segura a taxa limitando a perda); ao atingir `cooling_end_c`,
    conclui o segmento (`DONE` no último ou segue para o próximo a partir de
    `cooling_end_c`);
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

### Bloco `carburizing`

Opção ativada em perfis de cementação em caixa (`version = 1`). Campos e padrões:

| Campo | Tipo | Unidade | Regra |
|---|---|---|---|
| `version` | int | — | Deve ser `1`. |
| `box_seal_required` | bool | — | Padrão `true`; exige confirmação de vedação (`box_seal_ack`) no início e na retomada. |
| `case_depth_target_mm` | number/null | mm | Alvo informativo (`> 0` quando presente). |
| `case_depth_k_mm_sqrt_h` | number | mm/√h | Coeficiente da estimativa (`> 0`, padrão `0.45`). |
| `case_depth_ref_temp_c` | number | °C | Temperatura de referência da difusão (`[-50, 1200]`, padrão `900`). |
| `activation_energy_j_mol` | number | J/mol | Energia de ativação aproximada (`≥ 0`, padrão `140000`). |
| `require_aux_sensor` | bool | — | Padrão `false`; quando `true`, ausência de canal auxiliar gera `AUX_SENSOR_FAULT` com a ação `delta_t_action`. |
| `preflight_items` | string[] | — | Itens do checklist de pré-voo; padrão com 4 itens (vedação da caixa, folga de expansão, termopar, corte físico independente). |

A estimativa de camada é `d ≈ k · √(Σ t_i · f(T_i)²)` com
`f(T) = exp(−Q/(2R)·(1/T − 1/T_ref))` (d ∝ √t): **indicativa**, para ordem de
grandeza; confirmar por metalografia/amostra de teste.

### Bloco `scaling_policy`

Versão atual `version = 1`. Campos principais e padrões: `enabled=false`;
patamar `soak_base_min=20`, `soak_min_per_in=15`, `soak_min_per_mm=0` (0 mantém a
regra em min/in; > 0 tem prioridade e usa a espessura em mm), `soak_floor_min=10`,
`soak_ceiling_min=480`, `soak_respect_base_min=true` (nunca reduz o patamar literal);
rampa `ramp_cap_base_c_h=600`, `ramp_ref_thickness_mm=25`, `ramp_ref_mass_kg=1`,
expoentes `0,7` (espessura) e `0,25` (massa), piso/teto `20/6000 °C/h`; resfriamento
controlado com a mesma forma e base `300 °C/h`; atraso `soak_delay_per_in_min=0`,
`soak_delay_max_min=60`; alerta de têmpera `quench_air_max_in=0,25` e
`quench_oil_threshold_in=0,60`; `use_load_gain_profiles=true`.

- **Patamar:** `max(soak_min_base, clamp(base))`, onde `base = soak_base_min +
  soak_min_per_in × seção_in` (padrão) ou, se `soak_min_per_mm > 0`, `soak_base_min +
  soak_min_per_mm × espessura_mm`; ou o valor calculado puro se
  `soak_respect_base_min=false`.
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
| `fault_code` | vazio ou código | `SENSOR_OPEN`, `SENSOR_SHORT`, `SENSOR_RANGE`, `SENSOR_FREEZE`, `THERMAL_RUNAWAY`, `OVERTEMP`, `COMM_LOSS`, `PROCESS_DEVIATION`, `LOAD_TEMP_DEVIATION`, `SENSOR_LAG`, `RUNAWAY_RATE`. |

Gravação: `flush` a cada ~1 s, `fsync` a cada ~5 s e no fechamento; abertura em modo
`append` (nunca sobrescreve logs anteriores; o cabeçalho só é escrito em arquivo novo).

**Rotação e retenção**: quando o arquivo ativo atinge `max_bytes` (padrão do worker:
5 MB), ele é fechado, renomeado para `<stem>.rotNNNN.csv` (`NNNN` crescente) e um novo
arquivo `<stem>.csv` com cabeçalho é aberto em `append`. Nenhuma linha é descartada
nem o laço de controle é bloqueado; um thread daemon copia `<stem>.meta.json` para o
lado da parte rotacionada (se existir) e mantém apenas os `retention_files` (padrão 20)
arquivos `.rotNNNN.csv` mais recentes. Se o rename falhar, o logger continua no
arquivo antigo em append. A rotação não afeta as 8 colunas obrigatórias; `guard_action`,
`alarm_codes`, `hold_reason`, `soak_accum_s`, `soak_remaining_s`, `pv_aux_c` e
`audio_alert` ficam apenas no `TelemetrySample`/UI.

### Metadados laterais do ciclo (`<stem>.meta.json`)

Ao iniciar cada perfil, o worker (e o simulador headless) grava ao lado do CSV um
arquivo JSON com escrita atômica, preservando as 8 colunas do CSV:

```json
{
  "schema_version": 1,
  "csv_file": "forno_20261221_002115.csv",
  "profile_id": "sae4140_tempera_oleo",
  "source_ref": "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
  "catalog_version": "2026.12-open.9",
  "cycles": [
    {
      "timestamp_iso": "2026-12-21T00:21:15.538-03:00",
      "controller_version": "0.9.2",
      "profile_id": "sae4140_tempera_oleo",
      "source_ref": "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
      "catalog_version": "2026.12-open.9",
      "profile": {
        "name": "…",
        "material": "SAE 4140",
        "schema_version": 2,
        "max_temp_c": 1000.0,
        "profile_id": "sae4140_tempera_oleo",
        "source_ref": "data/alloys_open/catalog.json#tempera_revenimento/desgaste_eixos/sae4140_tempera_oleo",
        "taxonomy_path": "Têmpera e revenimento > Resistência ao desgaste / eixos > SAE 4140 (SAE_4140)",
        "catalog_version": "2026.12-open.9"
      },
      "workpiece": {"geometria": "cilindro_solido", "massa_kg": 4.624032, "secao_critica_in": 0.984252, "...": "..."},
      "scaling": {"policy_enabled": true, "adjusted_segments": [0, 1], "changed_diffs": ["..."], "warnings": ["..."], "total_duration_s": 29572.1},
      "effective_profile": {"schema_version": 2, "segments": ["..."]},
      "effective_config": {"kp": 3.2, "ki": 0.04, "kd": 450.0, "ssr_window_s": 2.5, "gain_profile": "Eixo médio (2 a 8 kg)", "load_scale_factor": 1.71, "safety": {"...": "..."}, "workpiece": {"...": "..."}},
      "profile_hash": "sha256-hex-do-perfil-base",
      "box_seal_ack": false,
      "carburizing": {"enabled": true, "case_depth_estimate_mm": 1.88},
      "finished_at": "2026-12-21T03:19:40.114-03:00",
      "outcome": "completed",
      "final_state": "DONE",
      "final_elapsed_s": 10704.75,
      "final_pv_c": 48.9,
      "final_sp_c": 50.0,
      "fault_code": ""
    }
  ]
}
```

Cada novo ciclo no mesmo CSV acrescenta uma entrada em `cycles`; o cabeçalho do
documento (`profile_id`, `source_ref`, `catalog_version`) ecoa o ciclo mais recente.
`profile_id` e `source_ref` vêm dos metadados opcionais do perfil ou do catálogo
aberto local (`catalog_reference_for_profile()`; perfis sem correspondência usam o
próprio nome como `profile_id`, sem `source_ref`). `profile_hash` é o
SHA-256 do `profile.to_dict()` canônico (mesma base usada no checkpoint de sessão);
`carburizing.enabled` é `false` em perfis comuns.

Ao encerrar o ciclo (sem criar outra entrada), o worker acrescenta à mesma entrada os
campos de fechamento (`CsvLogger.finalize_cycle()`): `finished_at` (ISO 8601),
`outcome` (`completed`, `completed_manual`, `aborted`, `fault`, `interrupted` ou
`incomplete` no headless sem estado terminal), `final_state`, `final_elapsed_s`,
`final_pv_c`, `final_sp_c` e `fault_code`. O CSV recebe a linha final correspondente
(`DONE` com duty 0 % em conclusão, `IDLE` em aborto) e o arquivo é sincronizado antes
de a UI anunciar o fim do ciclo. Todas as conclusões e abortos ficam assim
registrados tanto no CSV quanto no sidecar, mantendo as 8 colunas obrigatórias.

---

## 3. Protocolo serial Modbus RTU

`SerialModbusBackend` (`forno_app/io/serial_modbus.py`) atua como **mestre Modbus RTU**
sobre serial 8N1 (padrão 9600 baud, slave 1, timeout 0,2 s, 1 retry).

### Função `0x04` — Read Input Registers

O firmware `firmware/src/main.cpp` (perfil `esp32_modbus`, mapa `esp32-modbus-1.1`)
aceita leituras individuais de 1 registrador e também a leitura legada de 2
registradores a partir de 0:

| Requisição | Resposta | Conteúdo |
|---|---|---|
| `0x04` endereço `0x0000`, qtd. 1 | 7 bytes (1 registro) | Temperatura × 10 (°C), int16 com sinal. Ex.: `8505` → 850,5 °C. `-32768` → leitura inválida. |
| `0x04` endereço `0x0001`, qtd. 1 | 7 bytes (1 registro) | Status do sensor: `0` ok, `1` aberto (→ `SENSOR_OPEN`), `2` curto (→ `SENSOR_SHORT`), `3` fora de faixa (→ `SENSOR_RANGE`). |
| `0x04` endereço `0x0000`, qtd. 2 | 9 bytes (legado) | `[slave][0x04][0x04][temp hi][temp lo][status hi][status lo][CRC lo][CRC hi]` — usado pelo `SerialModbusBackend` legado. |

O `ModbusRTUDriver` do perfil `esp32_modbus` lê o PV no registro 0 e o status no
registro 1 (`fault_values` 1/2/3 → `open`/`short`/`range`).

### Função `0x06` — Write Single Register

A resposta deve ser o **eco exato** da requisição (8 bytes); qualquer divergência
gera `BackendError` → `COMM_LOSS` → `FAULT`. Cada escrita válida serve também como
**watchdog kick** do MCU: se o mestre ficar > 2 s sem escrever, o firmware desliga o
SSR localmente e acende LED vermelho + baliza (fail-safe).

| Endereço | Valor | Função |
|---|---|---|
| `0x0000` | `0`/`1` | SSR desligado/ligado (legado). No firmware atual equivale a duty 0/100 %. |
| `0x0001` | `0..31` | **Sinalizadores físicos** (máscara de bits): bit 0 = LED vermelho, bit 1 = LED laranja, bit 2 = LED verde, bit 3 = baliza, bit 4 = buzzer. |
| `0x0002` | `0..1000` | Duty do SSR em pontos por mil (0–100 %); proporção de tempo em janela fixa de 1 s (perfil `esp32_modbus`). |

O `SerialModbusBackend` legado continua usando apenas os endereços 0 (SSR) e 1
(sinalização, com os mesmos bits, quando `write_signaling()` é chamado). O perfil
`esp32_modbus` declara o bloco `signaling` com função `6`, endereço `1`, encoding
`bitmask` e o mapa de bits; perfis sem esse bloco respondem
`DriverWriteBlockedError` a `write_signaling()`.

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
`set_alarm_high`/`set_alarm_low` e `set_signaling`), com
`capabilities.local_watchdog_timeout_s` e `max_payload_bytes` (AVR: 96 B). Em
`json.set_signaling` (comando `signal`), os campos padrão são `mode` (0 off, 1
notice, 2 warning, 3 danger), `buzzer` (0/1), `beacon` (0 off, 1 verde, 2 âmbar,
3 vermelho) e `led_red`/`led_amber`/`led_green` (0/1), com nomes
configuráveis (`*_field`). O bloco opcional top-level `signaling` declara a saída
Modbus (`function`, `address`, `encoding: "bitmask"`, `bits`) e também ativa
`capabilities.supports_signaling`; `simulated_furnace` suporta sinalização em
memória (`driver.signal_history`). Enlaces TCP indicam `defaults.host`/`tcp_port` ou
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
  "effective_profile": { "schema_version": 2, "segments": [ … ] },
  "profile_hash": "sha256-hex-do-perfil-base",
  "seg_idx": 1,
  "segment_idx": 1,
  "elapsed_s": 7200.0,
  "elapsed_soak_s": 3600.0,
  "pv_c": 868.9,
  "sp_c": 870.0,
  "last_pv": 868.9,
  "pv_aux_c": 862.4,
  "pid": { "kp": 3.0, "ki": 0.04, "kd": 400.0 },
  "pid_integral": 42.5,
  "ssr_window_s": 2.0,
  "manual_duty_pct": 0.0,
  "fault_state": "",
  "box_seal_ack": true,
  "runner": {
    "seg_idx": 1, "phase": "SOAK", "phase_before_pause": "",
    "setpoint_c": 870.0, "held_sp": 0.0, "target_c": 870.0,
    "soak_accum_s": 3600.0, "soak_base_s": 0.0, "soak_delay_accum_s": 0.0,
    "soak_duration_s": 172800.0, "soak_strategy": "accumulated_soak",
    "paused": false, "paused_reason": "", "ramp_heating": false
  },
  "effective_config": { "…": "…" },
  "timestamp_audit_utc": "2026-12-21T01:10:00+00:00"
}
```

- Gravado ao iniciar e a cada ~5 s enquanto o estado está em
  `RAMP/SOAK/COOL/HOLD/FAULT` (inclui o checkpoint preservado em falhas de processo).
- Removido em `DONE`, `abort`, `reset_fault` sem checkpoint pendente e ao descartar na
  restauração.
- Na abertura, se existir snapshot com `state` ativo e `profile` presente, a UI
  oferece restauração manual (ver `docs/arquitetura.md`). Em perfis comuns:
  **Restaurar perfil e ganhos** (carrega o perfil no editor e aplica ganhos/janela via
  `ControlEngine.restore_config_from_snapshot`) ou **Descartar**. Em perfis de
  cementação (`carburizing`/regras de processo): **Retomar do último estado válido**
  (valida `profile_hash`, exige `box_seal_ack`, restaura segmento, `elapsed_soak_s`,
  `pid_integral`, `last_pv` e ganhos), **Reiniciar segmento** (mesma restauração com
  `restart_segment=True`, zerando o acumulado do segmento) ou **Descartar/Abortar**.
  O forno nunca é religado automaticamente, e `FAULT` exige reset manual antes de
  qualquer retomada.

---

## 5. Arquivos e diretórios

| Caminho | Conteúdo |
|---|---|
| `profiles/*.json` | Repositório de perfis (editável na UI, recarregável). |
| `logs/forno_*.csv` | Telemetria por sessão (diretório configurável na UI). |
| `logs/forno_*.rotNNNN.csv` | Partes rotacionadas por tamanho (retenção padrão: 20 mais recentes) + `.meta.json` copiado. |
| `~/.local/share/forno-rampa-patamar/session_state.json` | Snapshot de recuperação / checkpoint de cementação. |
| `hardware_session.json` | Última sessão de hardware/driver (ao lado do snapshot). |

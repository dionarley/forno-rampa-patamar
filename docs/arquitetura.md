# Arquitetura

O projeto separa estritamente **regras de controle** (`forno_app/core`), **hardware**
(`forno_app/io`), **persistência** (`forno_app/storage`) e **interface** (`forno_app/ui`).
O núcleo não importa Qt, relógio, serial nem arquivos: recebe uma leitura de sensor e um
intervalo `dt_s`, devolve uma amostra de telemetria e o comando do aquecedor. Isso torna
o controle determinístico e testável em `unittest` sem hardware nem display.

## Camadas

```text
┌──────────────────────────── forno_app/ui (PySide6) ────────────────────────────┐
│ MainWindow ──(sinais Qt)── EngineWorker (QThread)                              │
│   │  botões/spins           ▲          │ fila thread-safe de comandos           │
│   ▼                         │          ▼                                        │
│ ProfileEditor / FurnacePlot │   ┌──────────────────────────────┐                │
└─────────────────────────────┼───│ forno_app/core (sem Qt)      │                │
                              │   │ ControlEngine                │                │
        TelemetrySample /     │   │  ├─ ProfileRunner (setpoint) │                │
        estado / falha        │   │  ├─ PIDController            │                │
                              │   │  ├─ TimeProportioner (SSR)   │                │
                              │   │  └─ SafetyMonitor            │                │
                              │   └───────┬──────────────┬───────┘                │
                              │           │ SensorReading│ heater_on              │
                              │           ▼              ▼                        │
                              │   forno_app/io: DriverBackend(FurnaceDriver)       │
                              │     MCU JSON | Modbus RTU/TCP | Simulação/HIL       │
                              │     (perfis em io/profiles/*.json)                  │
                              │           │                                       │
                              │   forno_app/storage: CsvLogger, StateStore        │
                              └───────────────────────────────────────────────────┘
```

### `core/`

| Módulo | Responsabilidade |
|---|---|
| `geometry.py` | `WorkpieceSpec`: volume/massa calculada ou sobrescrita, espessura/seção crítica (mm → pol) e massa térmica relativa para cilindro sólido, tubo oco, bloco e custom; para peças CAD guarda origem (`source_type`, `source_path`, `hash_sha256`), unidade de entrada, extrusão, área 2D, área superficial, bbox, fator de forma e deriva `volume_cm3`, `razao_sv_cm`, `secao_critica_estimada_mm`/`secao_critica_mm` (com override manual em `espessura_secao_mm`). Também mantém as densidades nominais (incluindo vidros), o grupo de aplicação (`material_application_key`, `material_application_label`, `group_materials_by_application`) e a família ampla (`material_family_key`, `material_family_label`, `group_materials_by_family`, `group_materials_by_family_and_application`: ferrosos, não ferrosos, outros/não metais; custom cai em não metais), usados para agrupar combo e atalhos da UI. |
| `profile.py` | `Profile`/`Segment` (dataclasses), validação de limites, conversão °C/h ↔ °C/min, JSON (`schema_version=2`, lê v1), blocos `workpiece`/`scaling_policy`/`gain_profiles`/`carburizing`, campos de patamar exato/estratégia/supervisão, `preview_curve()`, `max_target_c` (maior `target_c` dos segmentos, usado na compatibilidade) e metadados opcionais do catálogo/processo (`taxonomy_path`, `catalog_version`, `data_source_ref`, `cooling_medium`, `atmosphere`, `soak_rule_min_per_mm`) só serializados quando presentes. |
| `catalog.py` | Catálogo aberto local/versionado (`data/alloys_open/catalog.json`, schema `1`, versão `2026.12-open.9`, 109 materiais — 107 ligas metálicas, das quais 65 sem perfil próprio, e 2 vidros sem perfil; 25 ferrosos, 82 não ferrosos e 2 não metais; 88 entradas, 15 processos e 10 finalidades): `OpenCatalog`, `load_catalog()`, `default_catalog()`, proveniência explícita por material (`source_name`, `standard_ref`, `license`, densidade nominal, faixa térmica típica, notas, `is_indicative`, `requires_user_validation`, avisos, `application_group` e `material_family` com constantes/rótulos `MATERIAL_FAMILIES`/`MATERIAL_FAMILY_LABELS_PT`), resolução normalizada de IDs/aliases (ignorando acentos), `data_source_ref`, validação sem rede (`validate_catalog_data()`/`validate_catalog_dataset()`) e helpers de agrupamento (`materials_by_application`, `materials_by_family`). Todo o dataset é indicativo. |
| `taxonomy.py` | `PieceState`, `Compatibility`, `check_compatibility()` (sinaliza `t_max_hardware`, `liga_diferente`, `fora_faixa_tipica_liga` usando `max_target_c`, `revenido_fragilizacao` em revenido 250–350 °C no processo `tempera_revenimento`, `secao_exige_oleo`, `massa_fora_faixas_ganhos`, `massa_distante_referencia` sem bloquear), `build_taxonomy_tree()` (Processo → Finalidade → Liga/Perfil; ramos sem perfis omitidos; personalizados em `Outros / não classificados`) e `guided_options()` para as quatro etapas do seletor. |
| `signaling.py` | Lógica pura de sinalização física: `SignalCommand(mode, buzzer, beacon)` com LEDs derivados por prioridade (`led_red`/`led_amber`/`led_green`, `bitmask()` para o registro Modbus, `to_wire()` para o comando JSON `signal`), `signal_for_alert()`, `silence_signal()` (mantém LED + baliza em perigo/aviso, desliga só o buzzer), modos silenciosos `run` (verde em `RAMP`/`SOAK`/`COOL`/`DONE` mantido) e `hold` (laranja em `HOLD` sem alarme) e `automatic_signal_for_sample()` (`FAULT:*` → danger, `GUARD:*` → warning, `DONE` com `profile_complete` → notice, execução normal → run). Sem Qt, relógio ou hardware. |
| `profile_scaler.py` | `ScalingPolicy`, presets (`scaling_preset_policy()`/`detect_scaling_preset()`), `scale_profile()` (modos `fixed`/`geometry` por segmento) e `scale_profile_all_segments()` (runtime da Visão geral: todos os segmentos, sem mutar o perfil), patamar por encharque (regra `soak_min_per_in` ou, se `soak_min_per_mm > 0`, prioridade `soak_min_per_mm × espessura_mm`), tetos de rampa/resfriamento, atraso de patamar, alerta de meio de têmpera, diffs `base → ajustado` e `base_duration_s`; preserva `carburizing` e metadados do perfil e recalcula `soak_duration_s` ao escalonar. |
| `task_record.py` | `TaskRecord` tolerante (ID do lote/peça + executante/revisor/supervisor opcionais com `warnings_pt()`), carimbado pelo motor no sidecar do ciclo (`cycle_metadata()["task"]`) e consumido pela ficha (`build_process_sheet(task_record=)`) e pelo relatório (`analyze_telemetry(task_record=)`, com precedência do sidecar); CSV de 8 colunas inalterado. |
| `task_template.py` | `TaskTemplate` (`modelo_tarefa` v1: `TaskRecord` + `profile_file` + `workpiece` + `scaling` preset/valores), tolerante com `problems(profiles_dir)`; biblioteca em `templates/` (exemplos) + `data_dir()/task_templates/` (usuário), aplicação revisada na Visão geral antes de montar perfil/peça/escalonamento/papéis. |
| `carburizing.py` | Domínio de cementação em caixa: `CarburizingConfig`, `SoakStrategy` (`strict_soak`/`accumulated_soak`), `GuardAction` (`LOG_ONLY`/`NOTIFY_AUDIO_CMD`/`HOLD_SOAK`/`FAULT`), `CarburizingSupervisor` multiponto (`PV_controle` × `PV_aux`/carga: desvio, `delta_t_max`, atraso de sensor, runaway `dPV/dt`), mapeamento para `FaultCode`, estimativa indicativa de camada (`d ∝ √t` + Arrhenius) e checklist de pré-voo. |
| `load_profiles.py` | `LoadGainProfile`, faixas padrão de ganhos/SSR por massa e `resolve_load_tuning()` para a peça ativa. |
| `process_sheet.py` | Ficha de processo opcional: `plan_profile_segments()` (rampa, patamar exato + atraso, resfriamento controlado e natural final), `build_process_sheet()` (cabeçalho, peça/escalonamento com diffs, etapas/durações, supervisão/ações, segurança, avisos e bloco de cementação com pré-voo/estimativa de camada) e renderizadores autocontidos `render_process_sheet_html()` (A4/print) e `render_process_sheet_markdown()`, com escape de HTML. |
| `process_report.py` | Relatório de rampas pós-tratamento: `analyze_telemetry()` aceita linhas do CSV (8 colunas, tolerando inválidas/NaN), separa ciclos quando `elapsed_s` reinicia (`cycle_index`, padrão último), usa perfil efetivo/peça dos metadados laterais e calcula por segmento taxas reais por regressão linear (PV/SP) × planejadas, durações real × planejada, tempo na banda do patamar, desvio máximo, duty, `HOLD` e eventos de falha; status indicativo `ok`/`atencao`/`falha`/`incompleto`. Renderiza HTML e Markdown com metodologia/limitações. |
| `state_machine.py` | `FurnaceState` (`IDLE`, `RAMP`, `SOAK`, `COOL`, `HOLD`, `DONE`, `FAULT`), `ProfileRunner` (fases `RAMP`, `SOAK`, `COOL_CONTROLLED`, `COOL_NATURAL`), pausa/retomada, avanço manual de segmento, `finish()` (encerra como concluído) e `abort()`, estimativa de tempo restante. Patamares contam por âncora monotônica (`monotonic_s`) e fecham exatos em `soak_duration_s`; `strict_soak` zera o acumulado ao sair da banda, `accumulated_soak` preserva; resfriamento controlado é permitido em segmentos intermediários quando há `carburizing`; `snapshot_state()`/`restore_state(restart_segment=...)`. |
| `pid.py` | `PIDGains` e `PIDController`: PID posicional, derivada na medição com filtro de 1ª ordem (`τ = 10 s`), anti-windup condicional, saída 0–100 %; `restore(integral, prev_measurement)` para retomada sem *kick*. |
| `ssr.py` | `TimeProportioner`: janela 1–5 s, liga o SSR nos primeiros `duty% × janela` segundos, quantização ao passo de amostragem com transporte de erro. |
| `safety.py` | `SafetyMonitor`, `SafetyConfig` (com `scaled_for_mass()` para limites de sensor/runaway proporcionais à inércia), `FaultCode`, `SensorReading` e `FAULT_DESCRIPTIONS_PT`. Falhas com latch até `reset()`. |
| `engine.py` | `ControlEngine`: integra runner, PID, SSR, segurança e `CarburizingSupervisor`; aplica perfil escalado, ganhos por carga e limites de segurança por massa no `start()` sem alterar o perfil-base; `compute_profile_hash()` (SHA-256 do `profile.to_dict()` canônico), `catalog_reference_for_profile()` (`profile_id`/`source_ref`/`taxonomy_path`/`catalog_version` a partir dos metadados do perfil ou do catálogo local), `start(..., box_seal_ack)`, `restore_from_snapshot(..., restart_segment, box_seal_ack)`, `finish_cycle()` (conclusão manual → `DONE`, amostra final), `abort()` (→ `IDLE`, amostra terminal), `process_checkpoint`; `effective_config_dict()`, `cycle_metadata()` (inclui `profile_id`, `source_ref`, `catalog_version` e metadados no bloco `profile`); override manual; snapshot/restauração; `TelemetrySample` com `guard_action`/`alarm_codes`/`hold_reason`/`soak_*`/`audio_alert`. |

### `io/`

- `backend.py`: contrato `HardwareBackend` (`open`, `close`, `connected`,
  `read_temperature`, `write_heater`, `tick`) e `supports_signaling`/
  `write_signaling()` opcional para LEDs, baliza e buzzer físicos.
- `simulator.py`: `SimulatedFurnace` (1ª ou 2ª ordem, atraso de transporte em fila,
  ruído gaussiano, injeção de `sensor_fault` `open`/`short`/`comm`, `frozen`,
  `heater_stuck_on`) e `SimulatedBackend` (aceita duty médio via `write_duty` para
  simulação acelerada).
- `serial_modbus.py`: `SerialModbusBackend` (pyserial, Modbus RTU, CRC16, retries) e
  `modbus_crc16`. Ver `docs/esquemas.md`.
- `headless_sim.py`: CLI de simulação offline reutilizando `ControlEngine` e o
  simulador (sem Qt).
- `signal_bench.py`: CLI de bancada (`python -m forno_app.io.signal_bench --profile
  <perfil> [--scale S]`) que executa falha → silenciar → desligar → aviso →
  conclusão → desligar em qualquer driver com sinalização, mantendo o watchdog vivo
  com duty 0 % quando o perfil suporta duty; imprime LEDs, baliza, buzzer e máscara.
- `cad_loader.py`: parsers isolados para CAD → `WorkpieceSpec` + `CadPreview` +
  `CadInspection`. STL via `trimesh` (validação `watertight`, winding e volume > 0),
  DXF via `ezdxf` (polilinhas, círculos, elipses, splines, cadeias de linhas/arcos,
  blocos `INSERT`), SVG com parser XML nativo (`circle`, `ellipse`, `rect`,
  `polygon`, `polyline`, `path` com M/L/H/V/C/S/Q/T/A/Z e transforms), ambos 2D com
  área líquida por par-ímpar (externo − ilhas) e extrusão obrigatória em mm; STEP via
  backend opcional `cadquery` ou `OCP`/`pythonocc-core` (corpo único ou soma), com
  `CadMissingDependencyError` quando ausente. Normaliza unidades (`mm`, `cm`, `in`,
  `px` só SVG), gera hash SHA-256 e preview 2D leve. `workpiece_from_inspection()`
  permite recalcular a peça (extrusão, corpo, fator) sem reler o arquivo.

- `drivers/`: interface comum `FurnaceDriver` (`connect`/`disconnect`,
  `read_channels`, `set_output`, `read_status`, `capabilities`) e exceções
  (`DriverError`, `DriverTimeoutError`, `DriverProtocolError`, `DriverChannelError`,
  `DriverWriteBlockedError`, `DriverConfirmationRequired`, `DriverReadOnlyError`,
  `DriverWriteThrottled`).
  - `base.py`: `DriverRole` (`FULL_LOOP`, `SUPERVISED_DUTY`, `READ_ONLY_MONITOR`),
    `DriverCapabilities`, `DriverStatus` e `validate_thermocouple_reading()` (tipos
    `K/S/R/N/J` com faixas físicas; leitura aberta/curta ou fora da faixa levanta
    `DriverChannelError`).
  - `profiles.py`: carrega/valida `forno_app/io/profiles/*.json`
    (`profile_id`, `family`, `driver`, `transport`, `register_map_version`, `defaults`,
    `registers`, `limitations`) e negocia capacidades por papel; `create_driver()` é a
    fábrica usada pela UI e pelos testes.
  - `transports.py`: `PyserialTransport`, `TcpLineTransport`, registry de porta única
    (`PortGuard`, lock por porta) e `WriteRateLimiter` (throttle de escrita para EEPROM,
    com modo crítico que aguarda o intervalo).
  - `modbus_rtu.py`: `ModbusRTUDriver` genérico dirigido pelo mapa JSON
    (funções 0x03/0x04/0x06/0x10, CRC16, endianness/byte order, escala/offset, int16/
    uint16/int32/uint32, sentinelas de sensor aberto/curto), retries com backoff
    exponencial, contadores de timeout/CRC/framing/retry, rate limit e bloqueio de
    duty em `FULL_LOOP`.
  - `modbus_tcp.py`: `ModbusTCPDriver` + `TcpSocketTransport` (MBAP com transaction ID,
    validação de comprimento/unidade/TX ID).
  - `mcu.py`: `McuDriver` sobre linhas JSON (`{"id":…,"cmd":"read"|"duty"|"sp"|"ping"|
    "mode"|"alarm"|"status"|"signal","…"}`), com `max_channels`/`max_payload_bytes`
    (AVR = 96 B, 1 canal), watchdog local, heartbeat (`duty` + `ping`) e
    `write_signaling()` (modo, buzzer, baliza e os três LEDs).
  - `modbus_rtu.py`: além do mapa de registradores, `write_signaling()` envia a
    máscara de bits (LEDs, baliza, buzzer) ao endereço declarado no bloco
    `signaling` do perfil (ex.: `esp32_modbus`, endereço 1).
  - `simulation.py`: `SimulatedFurnaceDriver` (modelo térmico offline, 2 canais,
    registra `signal`/`signal_history` e apaga os sinalizadores no `disconnect`) e
    `HilReplayDriver` (replay determinístico de CSV com `elapsed_s`/`pv_c`/`pv_aux_c`
    opcional, `speed` e `loop`).
  - `adapter.py`: `DriverBackend` adapta `FurnaceDriver` ao contrato legado
    `HardwareBackend` (inclui `tick`, `validate_channels`, `test_communication`,
    `session_record`, `capabilities` e `supports_signaling`/`write_signaling`),
    expõe `full_loop` e envia SP em `FULL_LOOP` versus duty/on-off em
    `SUPERVISED_DUTY`.
  - Perfis em `io/profiles/`: `simulated_furnace`, `hil_replay`, `esp32`, `esp32_s3`,
    `esp32_modbus` (firmware Modbus com LEDs/baliza/buzzer + duty), `rp2040`,
    `rp2350`, `avr_atmega328p`, `stm32`, `modbus_generic`, `novus_n1040`,
    `autonics_tk4s`, `omron_e5cc`, `watlow_ezzone_pm` (TCP) e `eurotherm_epack`.

- `serial_modbus.py` e `simulator.py` continuam disponíveis como backends legados;
  o fluxo novo da UI usa `DriverBackend` sobre o driver selecionado.

### `storage/`

- `csv_logger.py`: CSV append-only com cabeçalho fixo de 8 colunas, `flush` a cada
  ~1 s e `fsync` a cada ~5 s (e no `close()`), `nan` para valores não finitos; grava
  metadados iniciais de cada ciclo em `<stem>.meta.json` (`write_metadata()`) e
  encerra o ciclo em `finalize_cycle()` (atualiza a última entrada com `finished_at`,
  `outcome`, `final_state`, `final_elapsed_s`, `final_pv_c`, `final_sp_c` e
  `fault_code`, sem criar novo ciclo).
  O cabeçalho do sidecar ecoa `profile_id`, `source_ref` e `catalog_version` do ciclo
  mais recente (quando presentes), mantendo o CSV com 8 colunas fixas.
  Rotação opcional por tamanho (`max_bytes`, padrão do worker 5 MB): o arquivo ativo é
  renomeado para `<stem>.rotNNNN.csv` e um novo arquivo com cabeçalho é aberto em modo
  append, sem descartar linhas nem bloquear o laço; um thread daemon copia os metadados
  para a parte rotacionada e aplica `retention_files` (padrão 20). `disk_free_bytes()`
  consulta `shutil.disk_usage()` para o indicador de espaço da UI.
- `report_store.py`: lê o CSV de telemetria e suas rotações `<stem>.rotNNNN.csv`
  anteriores (ordem de índice) mais o sidecar `<stem>.meta.json`, validando o cabeçalho
  de 8 colunas e devolvendo linhas + metadados + avisos; monta o relatório a partir do
  CSV (`build_ramp_report_from_csv()`); resolve caminhos/nomes padrão (slug + data,
  diretório `reports/` irmão de `logs/`) e grava ficha/relatório em HTML ou Markdown
  com escrita atômica (`mkstemp` no mesmo diretório + `flush`/`fsync` + `os.replace`,
  limpeza do temporário em falha). Cancelar ou falhar na leitura/análise não grava
  nada.
- `profile_store.py`: repositório de perfis com escrita atômica (`tmp` + `fsync` +
  `os.replace`), importação/exportação; preserva os metadados opcionais do catálogo.
- `profile_list.py`: `ProfileListPreferences` com `hidden` e `favorites` para perfis
  (chave = nome do arquivo em `profiles/` ou `restored:<nome>`) e
  `visible_overrides` para materiais do catálogo sem perfil (chave
  `material:<id>` via `material_list_key()`, ocultos por padrão). JSON com
  `schema_version` 1 em `data_dir()/profile_list.json`; `load/save` atômico
  (`tmp` + `fsync` + `os.replace`); `set_visible`/`set_favorite` aceitam
  `default_hidden` e mantêm as invariantes (favorito implica visível; ocultar remove
  favorito), além de `reset_defaults` e `copy`. Arquivo ausente/corrompido/versão
  desconhecida volta ao padrão; chaves desconhecidas são preservadas sem apagar
  arquivos.
- `state_store.py`: snapshot atômico da sessão e `load_interrupted()` (snapshot com
  estado ativo e perfil presente).

### `ui/`

- `app.py`: `main()` — cria `QApplication`, aplica estilo Fusion, abre a janela e
  agenda `check_interrupted_session()`.
- `main_window.py`: painel esquerdo enxuto (~300–380 px) com cartão compacto de
  **Conexão** (`conn_status_label` e `connect_btn`; não há botão dedicado de
  configuração na lateral), perfil selecionado (`profile_combo`), bloco **Execução**
  com botões contextuais em `_refresh_controls` (em `IDLE`, **Iniciar**; em ciclo ativo,
  Pausar/Retomar, Avançar segmento, Concluir ciclo e Abortar; em `FAULT`, **Resetar
  falha**) e uma nota contextual discreta (`context_label` + ação única: configurar
  conexão, abrir pré-voo, ver telemetria, ajustar override, abrir documentos ou revisar
  preparação). A área principal é um **viewport** (`QStackedWidget`) com barra de
  abas: **Visão geral** (padrão), **Telemetria** (habilitada apenas quando há contexto
  operacional: backend conectado, estado ativo/falha ou dados no gráfico), **Editor de
  perfis** (apenas em `IDLE`/`DONE`) e **Configuração** (sempre acessível). A Visão
  geral contém o pré-voo de cementação contextual (visível apenas para perfis de
  cementação), os cartões do material selecionado (liga, aplicação, família ampla,
  densidade nominal/em uso, perfis, badge compacto de proveniência e avisos de
  segurança com detalhes em tooltip) e do processo (etapas e descrição/norma
  recolhida), o **workflow em etapas** (`WorkflowStepper`: Preparar → Conferir →
  Executar → Registrar sobre as views atuais, gates em `_set_workflow_step()` e
  rascunho `workflow/step`+`workflow/task_id` em `QSettings`), o
  **preview da curva do ciclo** (`PreviewPlot`, curva teórica do perfil escalonado),
  o bloco **Peça e escalonamento** com resumo integrado (massa/seção), combo de liga
  editável (por padrão os 42 materiais do catálogo com perfil; os 67 sem perfil ficam
  em **Ocultos** no gerenciador até serem exibidos por `visible_overrides`, e então
  entram no combo/atalhos com o aviso **Sem perfil cadastrado** no tooltip; ligas
  personalizadas continuam aceitas), geometria, subgrupo CAD (importar/remover ou cancelar, arquivo, indicador
  de origem, resumo numérico, **Opções CAD** recolhidas com unidade, extrusão 2D,
  fator de forma e corpo STEP, preview), **Personalizar fórmula** recolhido junto ao
  toggle/preset (fonte única dos parâmetros de escalonamento da sessão; min/mm desabilita
  min/pol) e **Peça — paredes, volume e overrides** recolhidos com paredes, volume,
  densidade e massa/seção, além das seções recolhidas por
  padrão **Escolher perfil e preparação** (rádios **Todos** / **Por material** /
  **Material + peça** que filtram o combo pelo material e, no último modo, priorizam
  perfis adequados à geometria/tamanho e ativam o escalonamento; recarregar, editar no
  editor, **Gerenciar perfis…**, **Criar novo perfil para o material** e seletor
  guiado), **Catálogo em árvore** e **Documentos do ciclo (opcional)**
  com formato HTML/Markdown e geração sob demanda da ficha de processo e do relatório
  de rampas (diálogos de salvar/selecionar CSV; erros e cancelamentos aparecem no
  rótulo de status/barra de status, sem modal e sem gravar). A página **Telemetria**
  exibe os 8 campos em estilo de instrumento (`telemCaption`/`telemValue`, valores
  monoespaçados com cores PV/SP/Duty/erro/estado) + `FurnacePlot` e o rótulo com o
  caminho do log CSV ativo e o status de espaço em disco (alerta destacado quando
  livre < 200 MB ou < 2× o CSV estimado do ciclo). A aba **Configuração** reúne os
  grupos colapsáveis **Conexão / hardware** (incluindo testar comunicação, testar beep
  e sinalizadores físicos e informações do driver), **PID e janela SSR**, **Override
  manual de duty (somente IDLE)** e **Log CSV e recuperação**. Ao iniciar ou retomar um
  ciclo (`RAMP`/`SOAK`/`COOL`/`HOLD`) a UI troca automaticamente para a Telemetria,
  sem forçar troca de aba em `DONE`/`FAULT`; em ciclo ativo a aba **Editor de perfis**
  fica desabilitada e o viewport volta ao contexto operacional. O banner de falha
  permanece acima do viewport em qualquer página. A lista principal de perfis é
  filtrada por `ProfileListPreferences` (ocultos fora do combo, seletor guiado, árvore,
  mapa do catálogo e ativação por árvore/atalhos; favoritos no topo do combo em seção
  própria; fallback para o primeiro visível quando o perfil atual é ocultado; combo
  vazio informa **Nenhum perfil visível**). O editor recebe todos os perfis (inclusive
  ocultos) via `_all_profile_map()`; ao salvar, `last_saved_path` identifica a chave
  para manter/restaurar a visibilidade sem alterar `catalog.json`. Em ciclo ativo os
  botões de gerenciamento/novo perfil também ficam desabilitados. Em janelas estreitas
  a legenda do
  painel é ocultada e os cartões de material/processo empilham; ao remover o CAD, os
  campos manuais anteriores (snapshot) são restaurados; ligas conhecidas atualizam a
  densidade sugerida, sem sobrescrever valores explícitos do JSON.
- `catalog_widgets.py`: `GuidedProfileSelector` (quatro etapas encadeadas
  `Finalidade → Processo → Liga → Perfil recomendado`, aviso de proveniência,
  compatibilidade da peça e botão **Aplicar ao perfil e escalonamento**; a lista de
  ligas é agrupada por família ampla com cabeçalhos desabilitados) e
  `CatalogTreeWidget` (`QTreeWidget` de três níveis com busca textual sem acento,
  expansão por processo, cor/estado de compatibilidade, duplo clique para carregar e
  menu contextual com carregar, aplicar + escalonamento, abrir no editor e usar liga;
  a busca também encontra a família); tooltips e detalhe exibem família, proveniência
  e o resumo dos metadados de processo (`_profile_process_metadata_text`) quando o
  perfil os declara.
  Ambos consomem apenas `core/catalog.py`/`core/taxonomy.py` locais, sem rede, e são
  integrados à **Visão geral** de `main_window.py`; o cartão de material exibe
  família, badge de origem/licença e avisos de segurança. Ambos aceitam
  `exclude_profile_files`/`hidden_count` de `main_window.py` (preferências de
  visibilidade): ramos sem perfis visíveis são podados, contagens/busca são
  recalculadas e o estado vazio mostra **Gerenciar perfis…** (`manageProfilesRequested`)
  e menção aos perfis ocultos.
- `cad_worker.py`: `CadLoadWorker(QThread)` — inspeciona/carrega CAD fora da thread
  da UI; para 2D sem extrusão emite `inspected` (aguarda o campo de extrusão), senão
  `loaded` com `CadLoadResult` ou `failed` com a mensagem de erro.
- `cad_preview.py`: `CadPreviewWidget` — desenha os contornos 2D em `QPainter` com
  escala automática e rótulo/dimensões (sem OpenGL).
- `collapsible.py`: `CollapsibleSection` — cabeçalho clicável que recolhe/expande o
  conteúdo e persiste o estado em `QSettings` (`sections/<chave>`); usado nos grupos do
  painel esquerdo, nas seções à direita (Visão geral e Configuração) e no subgrupo CAD.
- `theme.py`: paleta e QSS global de **IHM industrial escura** (`apply_theme`),
  incluindo cartões com moldura aço, campos/tabelas escuros, setas SVG próprias de
  combo/spin, indicadores de checkbox/rádio em SVG, barras de rolagem, estilos de
  leitura (`hmiTitle`, `telemCaption`, `telemValue`) e variantes de botão (`primary`,
  `start`, `danger`, `danger-soft`, `subtle`, `link`); `app.py` e `MainWindow` aplicam
  o tema de forma idempotente.
- `audio_alerts.py`: padrões de beep por prioridade (`danger`/`warning`/`notice`,
  `AlertPattern`, `validate_pattern`, `generate_tone_wav`) e `AudioAlertPlayer(QObject)`
  não bloqueante com `QTimer`, fila temporal de pulsos, reconhecimento (`acknowledge`),
  parada (`stop`), prioridade (aviso não interrompe perigo ativo) e saída por
  `pw-play`/`paplay`/`aplay`, beep do Qt ou silenciosa (`FORNO_AUDIO_BACKEND`); emite
  `alertStarted`/`alertEnded` para o indicador visual e o botão **Silenciar alerta**.
  Base: IEC 60204-1, ISO 7731 (500–2500 Hz, pulsante), IEC 60073 e NR-12.
- `signal_leds.py`: `SignalLedWidget` em `QPainter` — três LEDs (verde=operação/
  conclusão, laranja=pausa/aviso, vermelho=falha) compactos na barra de status e ampliados no diálogo
  de bancada; anel tracejado quando o estado é simulado/não confirmado no hardware,
  com propriedades `green`/`amber`/`red` e tooltip do comando ativo.
- `signal_bench.py`: `SignalBenchDialog` não modal aberto pelo botão **Teste de beep
  e sinalizadores físicos...** — botões de falha/aviso/conclusão, sequência
  automática, silenciar buzzer, desligar, checkboxes de beep do PC e sinal físico,
  painel de LEDs, estado atual e log; ao fechar interrompe a sequência, para o áudio
  de teste e limpa o teste de sinal (alarme real do worker permanece prioritário).
- `plot.py`: `FurnacePlot` em `QPainter` — PV, SP tracejado, duty com preenchimento e
  eixo direito 0–100 %, marcadores de segmento/transição, zoom com roda, pan com
  arraste, duplo clique volta ao acompanhamento ao vivo. Mantém todos os pontos em
  listas Python (o gráfico só desenha a janela visível, com *stride* adaptativo).
  `set_profile(profile)` alimenta as faixas sombreadas de tolerância dos patamares
  (`soak_bands`: início, fim, alvo, tolerância) e os marcadores de `HOLD`, alarmes e
  `FAULT`; o eixo de tempo usa `s`/`min`/`h` conforme a janela (ciclos longos em horas).
  Expõe `has_samples` para a UI decidir se há histórico de telemetria a mostrar.
- `profile_editor.py`: `ProfileEditorWidget` (inclui colunas de atraso e modo de ajuste
  por segmento e preserva `workpiece`/`scaling_policy`/`gain_profiles`/`carburizing`
  e todos os campos de processo/supervisão dos segmentos no roundtrip e na
  reordenação; grupo **Escalonamento pela geometria/massa** com preset/política
  gravável e seletor Fixo/Geometria por segmento), `ProfilePreviewDialog` (mostra a curva já escalonada e diffs),
  `PreviewPlot` (reutilizado no diálogo e no preview geral do viewport; aceita perfil
  opcional e segmentos ajustados). `set_catalog(catalog, profiles)` popula o combo
  editável de materiais (109 materiais agrupados por família/aplicação, mantendo o
  texto atual), metadados/proveniência/avisos e a lista de perfis existentes;
  `new_profile_for_material(material)` abre o formulário em branco (0 segmentos, nome
  vazio, `max_temp_spin` com texto especial `—`, linhas novas sem valores padrão) e
  `last_saved_path` registra o arquivo salvo para `MainWindow` ajustar visibilidade.
- `profile_manager.py`: `ProfileManagerEntry` e `ProfileManagerDialog` — janela
  **Gerenciar perfis…** com busca, filtros Todos/Visíveis/Ocultos/Favoritos, árvore
  Família → Aplicação → Perfil e colunas Perfil/Material/Origem/★ Favorito; checkbox
  de visibilidade, estrela de favorito (invariantes via `ProfileListPreferences`),
  botões Marcar todos/Desmarcar todos (sobre o filtro atual), Restaurar padrão,
  Aplicar/Cancelar, resumo e aviso de que nada é excluído (sem botão de exclusão).
  Inclui os 67 materiais do catálogo sem perfil como entradas `default_hidden=True`,
  exibidas em **Ocultos** por padrão. Trabalha sobre cópia (`preferences()`) até
  **Aplicar**.
- `worker.py`: `EngineWorker(QThread)` com fila thread-safe, subpassos de simulação,
  retomada/checkpoint, leitura multiponto (`read_channels()`) e sinais `audioAlert`,
  `guardRaised`, `signalChanged(command, enviado, detalhe)` e
  `backendSignalSupport(bool)`. Cada amostra deriva o sinal automático
  (`FAULT:*`/`GUARD:*`/`DONE:*`), com prioridade sobre o teste de bancada; comandos
  `test_signal`/`ack_signal`/`clear_test_signal` controlam os padrões manuais e o
  silenciamento (buzzer off, LEDs e baliza mantidos); `_close_backend()` desliga os
  sinalizadores físicos e limpa o estado.

## Máquina de estados

```text
                  iniciar perfil                    fim do último segmento
   IDLE ─────────────────────────────► RAMP ⇄ SOAK ──────────┬─► COOL (controlado ou natural) ─► DONE
    ▲  ▲                                │   ▲                │                                     │
    │  │ pausar                         ▼   │ retomar        │                                     │
    │  └────────────────────────────── HOLD ─┘                │                                     │
    │                                                         │                                     │
    │  abortar (de RAMP/SOAK/COOL/HOLD)                       │                                     │
    └─────────────────────────────────────────────────────────┘◄────────────────────────────────────┘
    ▲
    │ reset_fault() — confirmação manual (nunca retoma o perfil)
   FAULT ◄──────── qualquer falha de SafetyMonitor / perda de comunicação
   (duty = 0 %, heater_on = False, latch até reset manual)
```

- **Sequência de controles em Execução**: `Iniciar` (conectado, `IDLE`/`DONE`) →
  `Pausar`/`Retomar` (`RAMP`/`SOAK`/`COOL`/`HOLD`) → `Avançar segmento` (ativo) →
  `Concluir ciclo` (ativo: vai para `DONE`, duty 0 %, registra
  `outcome=completed_manual`) → `Abortar` (ativo: vai para `IDLE`, cancela o
  checkpoint e registra `outcome=aborted`) → `Resetar falha` (somente `FAULT`).
  Em `DONE`/`IDLE` os controles de ciclo ficam desabilitados e `Iniciar` é
  reabilitado; em `FAULT` somente o reset manual fica habilitado.
- **Encerramento e telemetria**: `ControlEngine.finish_cycle()` conclui o ciclo
  ativo como `DONE` (aquecedor desligado, PID/SSR resetados, `profile_complete`) e
  `abort()` devolve a amostra terminal `IDLE`; o worker publica essa amostra, grava
  a linha final no CSV e fecha a entrada do ciclo em `<stem>.meta.json`
  (`finished_at`, `outcome`, `final_state`, `final_elapsed_s`, `final_pv_c`,
  `final_sp_c`, `fault_code`) com `flush(fsync=True)` antes de anunciar o estado.
  Conclusão automática (`completed`), falha (`fault`), aborto (`aborted`) e
  encerramento do app com ciclo ativo (`interrupted`) usam o mesmo fechamento.

- `ProfileRunner.start(profile, pv)` inicia na fase `RAMP` do segmento 0 com
  `setpoint = pv` (sem degrau). A cada `tick(pv, dt)`:
  - **RAMP**: `sp` varia a `ramp_rate_c_h` até `target_c`; ao atingir, passa a `SOAK`
    (ou direto para resfriamento, se `soak_min == 0` e não houver segmento seguinte).
  - **SOAK**: `SP = target_c` por `soak_duration_s` (ou `soak_min × 60`); quando o
    chamador fornece `monotonic_s`, o progresso é a diferença de marcas monotônicas a
    partir de uma âncora, fechando **exatamente** em `duration_s`. O cronômetro só
    avança dentro da banda `soak_tolerance_c` (padrão 3 °C): `strict_soak` zera o
    acumulado ao sair da banda (evento `soak_reset`); `accumulated_soak` mantém o
    acumulado. Ao completar, segue para o próximo segmento ou para o resfriamento.
    O atraso opcional `soak_delay_min` é contado antes do patamar.
  - **COOL controlado** (último segmento, ou intermediário em perfis com
    `carburizing`): `sp` desce a `cooling_rate_c_h` a partir do alvo até
    `cooling_end_c`; `heater_allowed=True` (o PID só aquece, então segura a queda
    limitando a perda; com **PV acima do SP o duty é forçado a 0**, evitando que o
    termo derivativo positivo freie a queda e trave o perfil acima de
    `cooling_end_c`); ao chegar em `cooling_end_c` conclui o segmento (`DONE` ou
    inicia o segmento seguinte a partir de `cooling_end_c`).
  - **COOL natural**: `heater_allowed=False` (duty 0), `sp = cooling_end_c`; aguarda
    `pv ≤ cooling_end_c` → `DONE` (ou próximo segmento em perfil de cementação).
- `pause()` guarda o `sp` e pausa os temporizadores; `resume()` retoma de onde parou
  com `dt=0` para não dar salto. `advance_segment()` encerra o segmento atual e inicia
  o próximo a partir do `sp` corrente (evita degrau). `snapshot_state()` guarda fase,
  segmento, acumulado do patamar, âncora, atraso e razão de pausa; `restore_state(...,
  restart_segment=...)` restaura sem religar o forno (`restart_segment=True` zera o
  acumulado do segmento atual).
- Tempo restante: soma das rampas, patamares e resfriamentos controlados restantes
  usando o `sp`/`pv` correntes; `soak_remaining_s` isola o que falta do patamar.

## Controle

### PID

Saída em % de duty (0–100):

```text
erro(t) = SP − PV
P = Kp · erro
D = −Kd · dPV/dt  (derivada filtrada na medição, τ = 10 s)
I(t) = clamp( I(t−dt) + Ki · erro · dt , 0 , 100 )
saída = clamp(P + I + D, 0, 100)
```

- **Anti-windup condicional**: a integral só é atualizada se a saída não estiver
  saturando no sentido do erro (ou se a saturação estiver sendo aliviada). O
  integrador é limitado a `[0, 100]`.
- **Derivada na medição**: mudanças de setpoint (início de rampa, transição de
  segmento) não geram *kick* derivativo; a derivada reage à temperatura real.
- **Ganhos padrão**: `Kp = 3.0 %/°C`, `Ki = 0.04 %/(°C·s)`, `Kd = 400 %·s/°C`,
  sintonizados no `SimulatedFurnace` (2ª ordem, 3,5 kW, τ térmica de dezenas de
  minutos) com os perfis SAE 4140. Resultado verificado: normalização (870 °C) atinge
  o pico ~879 °C (~1 % de overshoot) e o patamar assenta em 870 ± 1,5 °C; todos os
  perfis terminam em `DONE` (incluindo os ciclos longos de cementação e os perfis
  aeronáuticos de duas etapas). **Ajuste em bancada para o forno real** — a planta real
  tem massa térmica, potência e atraso diferentes.
- O PID é resetado (integral e derivada) quando o aquecedor é desligado
  (resfriamento natural), ao entrar em `DONE`, em `FAULT` e ao iniciar/abortar.

### SSR (time-proportioning)

`TimeProportioner.command(duty_pct, elapsed_s, enabled)` retorna o estado
liga/desliga do SSR. A cada janela de `window_s` (1–5 s, padrão 2 s), o tempo ligado é
`duty% × janela`; se o passo de amostragem for maior que a janela, o tempo ligado é
quantizado ao passo e o erro é transportado (`carry_s`) para a janela seguinte — o
duty médio de longo prazo converge para o comandado (o modo acelerado do simulador
contorna o SSR usando o duty médio diretamente). Duty 0 % e `enabled=False` desligam
imediatamente; duty 100 % mantém ligado.

## Segurança (resumo)

`ControlEngine.step()` avalia o `SafetyMonitor` **antes** de calcular a saída,
usando o duty comandado no passo anterior (para detectar sensor congelado sob
potência). Em qualquer falha: `state = FAULT`, `fault_code = <código>`, `duty = 0 %`,
`heater_on = False`, runner abortado, PID resetado, override manual cancelado e
latch ativado. Nos passos seguintes em `FAULT`, a saída permanece 0 % mesmo que as
leituras voltem ao normal; somente `reset_fault()` (confirmação manual na UI) retorna
para `IDLE`. Detalhes em `docs/seguranca.md`.

Condições monitoradas:

1. `SENSOR_OPEN`, `SENSOR_SHORT`, `COMM_LOSS`: reportadas pelo backend
   (`SensorReading.fault`); exceções/timeout no backend serial viram `comm`.
2. `SENSOR_RANGE`: `NaN`/inf, `pv < −10 °C` ou `pv > 1250 °C`.
3. `OVERTEMP`: `pv > 1150 °C` (teto absoluto) ou `pv > max_temp_c do perfil + 20 °C`.
4. `THERMAL_RUNAWAY`:
   - (4a) em aquecimento/patamar (`runner.heating_watch`), `pv > sp + 30 °C` por
     ≥ 10 s;
   - (4b) em `COOL`/`DONE` com duty anterior ≤ 5 %, subida ≥ 8 °C a partir do mínimo
     observado (SSR preso ligado ou fonte externa de calor).
5. `SENSOR_FREEZE`: em `RAMP`, `SOAK` fora da banda (sp − pv > 10 °C), `HOLD` ou
   override manual, com duty anterior ≥ 50 %, `|pv − pv_ref| < 0,5 °C` por 120 s.

## Worker, UI e threading

- A UI (thread principal) nunca toca no motor nem no backend: envia comandos
  (`connect`, `start`, `toggle_pause`, `next_segment`, `abort`, `reset_fault`,
  `set_gains`, `set_window`, `set_manual`, `set_time_scale`, `set_log_dir`,
  `restore_config`, `stop`) por uma `queue.Queue` e recebe `TelemetrySample`, estado,
  falhas, status do backend, caminho do log e erros por sinais Qt (conexão enfileirada).
- `EngineWorker.run()` acorda a cada `CONTROL_PERIOD_S = 0,25 s` (ou antes, ao chegar
  comando), processa a fila, executa um passo de E/S + controle, grava a linha no CSV
  e emite o sinal. Exceções em comandos viram `errorOccurred` e nunca derrubam o laço.
- **Drivers/backend**: antes de iniciar o ciclo o worker chama
  `validate_channels()`/`validate_thermopar()` do adaptador (termopar, faixa e canais);
  em cada passo faz `read_temperature()` → `engine.step()` → `_apply_output()`. Em
  `FULL_LOOP` a saída é o SP (`write_setpoint`), em `SUPERVISED_DUTY` é duty médio
  (`write_duty`) ou on/off (`write_heater`). Timeout/CRC/framing/eco inválido viram
  `BackendError` → leitura `comm` → `FAULT` (duty 0 %); falha na escrita também força
  um passo `comm` e nova tentativa de saída desligada. A escrita do duty alimenta o
  watchdog local do MCU (heartbeat). Ao conectar, `_write_hardware_session()` grava
  atomicamente `hardware_session.json` ao lado de `session_state.json`; os metadados
  do ciclo (`.meta.json`) incluem o registro `driver`.
- **Backend simulado**: em `time_scale > 1`, o passo simulado total
  (`0,25 s × escala`) é subdividido em subpassos de até 1 s simulado, cada um com
  `backend.tick`, leitura, `engine.step` e `write_duty` — PID e segurança mantêm a
  mesma resolução do modo 1×; apenas o último sample do bloco é publicado.
- **Snapshot**: ao iniciar e a cada ~5 s em estado ativo, o worker salva o snapshot
  atômico; em `DONE` limpa o snapshot. Em `abort` e `reset_fault` (quando não há
  checkpoint de processo pendente) também limpa; em falha de processo
  (`PROCESS_DEVIATION`, `LOAD_TEMP_DEVIATION`, `SENSOR_LAG`, `RUNAWAY_RATE`) o
  `ControlEngine` preserva `process_checkpoint` (estado do runner, integral do PID,
  `last_pv`, `profile_hash`, `elapsed_soak_s`) e o worker o salva no `StateStore`, de
  modo que a retomada/restart/descarte é oferecida após o reset manual. Ao fechar a
  janela com perfil ativo, o worker salva o snapshot e desliga o backend.
- **Cementação em caixa na UI**: a seção colapsável **Cementação em caixa (pré-voo)**
  mostra checklist dinâmico (`carburizing.preflight_items` ou padrão), confirmação de
  vedação (`box_seal_ack`), duração total formatada, estratégias de patamar, camada
  estimada com disclaimer, espaço em disco (alerta se livre < 200 MB ou < 2× a
  estimativa de CSV do ciclo) e status ao vivo (`soak_accum_s`/restante/`guard_action`/
  `alarm_codes`/`hold_reason`). O início exige checklist + vedação; após iniciar, os
  checkboxes são zerados. Sinais `audioAlert` e `guardRaised` do worker disparam o
  padrão sonoro de aviso (`AudioAlertPlayer.play("warning")`, 2 rajadas limitadas) e
  atualizam a barra de status; `faultRaised` dispara `danger` repetitivo até
  reconhecimento/reset e `profileCompleted` dispara `notice`. O indicador visual do
  status bar mostra o padrão ativo e o botão **Silenciar alerta** reconhece o som sem
  apagar o banner visual; `IDLE`/fechamento encerram o áudio. O worker lê o canal de
  controle + auxiliar via `read_channels()` e publica `TelemetrySample` com os campos
  de guarda/patamar.
- **Sinalização física e LEDs lógicos**: o worker emite `signalChanged` a cada
  mudança de estado/prioridade — operação normal (`RAMP`/`SOAK`/`COOL`) acende o
  LED verde + baliza verde sem buzzer, `HOLD` sem alarme acende laranja silencioso,
  `GUARD`/`FAULT`/`DONE` usam laranja/vermelho/verde com buzzer e o `DONE`
  reconhecido mantém o verde silencioso; a barra de status atualiza o widget
  `SignalLedWidget` (verde/laranja/vermelho) e o diálogo de bancada espelha o
  mesmo comando. Se o
  backend conectado expõe `supports_signaling` (`DriverBackend`, `McuDriver`,
  `ModbusRTUDriver` com bloco `signaling`, `simulated_furnace`), o comando é escrito
  no hardware (JSON `signal` com `mode`/`buzzer`/`beacon`/`led_*` ou registro Modbus
  `0x0001`); caso contrário o detalhe informa “simulado: …” e a UI marca o estado com
  anel tracejado. **Silenciar alerta** envia `ack_signal`: só o buzzer para, LED e
  baliza permanecem em perigo/aviso. Alarme real (`FAULT`/`GUARD`) sempre prevalece
  sobre o teste manual e volta a soar quando ocorre um novo alarme; transições entre
  modos silenciosos (`run`/`hold`/`off`) preservam o silenciamento de um teste de
  bancada em curso. Em headless/offscreen não há áudio nem hardware reais, mas a
  lógica e os estados são idênticos.

## Recuperação após queda de energia

O snapshot (`StateStore`) guarda estado, perfil, segmento, tempo decorrido, PV/SP,
ganhos e janela SSR. Para perfis de cementação em caixa, o checkpoint inclui ainda
`profile_hash` (SHA-256 canônico), `segment_idx`, `elapsed_soak_s`, `pid_integral`,
`last_pv`, `fault_state`, `box_seal_ack`, `pv_aux_c` e o estado completo do runner.
Na próxima abertura, `MainWindow.check_interrupted_session()` verifica
`load_interrupted()` e mostra um diálogo informando perfil, estado e tempo:

- **perfis comuns**: **Restaurar perfil e ganhos** (carrega o perfil no editor e aplica
  ganhos/janela ao motor, sem aquecer) ou **Descartar**;
- **perfis de cementação**: **Retomar do último estado válido** (restaura segmento,
  acumulado do patamar, integral do PID e último PV; exige nova confirmação de vedação
  e só age após conectar ao backend), **Reiniciar segmento** (mesma restauração, mas
  zera o progresso do patamar atual) ou **Descartar/Abortar** (remove o checkpoint).
  Se a UI ainda não estiver conectada, a escolha fica pendente até a conexão. Após
  falha de processo e reset manual, a mesma oferta aparece ao voltar a `IDLE`. O estado
  restaurado nunca é `FAULT` sem reset e nenhuma dessas ações religa o forno
  automaticamente; o operador deve inspecionar o forno, a caixa e a carga antes de
  retomar.

O CSV é append-only com rotação por tamanho; as linhas dos ciclos anteriores
permanecem nos arquivos `.rotNNNN.csv` (e os metadados do ciclo, incluindo
`profile_hash`, `box_seal_ack` e `carburizing`, ficam em `<stem>.meta.json`).

## Cementação em caixa (pack carburizing)

Perfis de cementação usam `schema_version: 2` com o bloco opcional `carburizing` e
campos opcionais por segmento (`soak_duration_s`, `soak_strategy`,
`soak_tolerance_c`, `deviation_warn_c`, `deviation_crit_c`, `delta_t_max_c`,
`max_dpvdt_c_min`, `sensor_lag_max_s` e as cinco ações `*_action`). O bloco
`carburizing` define `box_seal_required`, `require_aux_sensor`, itens de pré-voo e os
parâmetros da estimativa de camada (`case_depth_k_mm_sqrt_h`, `case_depth_ref_temp_c`,
`activation_energy_j_mol`, `case_depth_target_mm`).

No passo de controle, depois do runner e do PID e antes de emitir a amostra, o motor
alimenta `CarburizingSupervisor.evaluate()` com `PV_controle`, `PV_aux` (canal de
carga/auxiliar), estado de falha do auxiliar, `dt_s`, segmento ativo, fase, setpoint,
duty anterior e latch de `HOLD_SOAK`. O supervisor:

1. suaviza `dPV/dt` e detecta `RUNAWAY_DPVDT` quando a subida excede
   `max_dpvdt_c_min` com pouco/no aquecimento (duty ≤ 5 %) ou em resfriamento/`HOLD`;
2. em `SOAK`, compara `|PV − target|` com `deviation_warn_c` (`DEVIATION_WARN`) e
   `deviation_crit_c` (`DEVIATION_CRIT`);
3. com termopar auxiliar, compara `|PV_controle − PV_aux|` com `delta_t_max_c`
   (`DELTA_T_MAX`) e reporta `AUX_SENSOR_FAULT` em leitura inválida;
4. detecta `SENSOR_LAG` quando `PV_aux` fica atrasado em relação ao controle por
   `sensor_lag_max_s` durante `SOAK`/`RAMP`;
5. agrega pela ação mais severa (`FAULT > HOLD_SOAK > NOTIFY_AUDIO_CMD > LOG_ONLY`)
   e devolve `GuardDecision` com códigos, detalhe, `delta_t`, inclinação, `is_new` e
   `audio`.

Ações no motor: `LOG_ONLY` apenas registra `guard_action`/`alarm_codes` na amostra;
`NOTIFY_AUDIO_CMD` aciona beep/alerta na UI; `HOLD_SOAK` pausa o runner com razão
`HOLD_SOAK:<códigos>` (estado `HOLD`), preserva o acumulado e retoma automaticamente
quando a condição cessa (o latch evita re-disparo imediato); `FAULT` mapeia o alarme
para `FaultCode` (`PROCESS_DEVIATION`, `LOAD_TEMP_DEVIATION`, `SENSOR_LAG`,
`RUNAWAY_RATE`), entra em `FAULT` com latch, forçando duty 0 %, e salva o checkpoint
de processo para a retomada manual após o reset.

A **estimativa de camada** integra a exposição difusiva dos patamares:
`d ≈ k · √(Σ t_i · f(T_i)²)`, com `f(T) = exp(−Q/(2R)·(1/T − 1/T_ref))` (d ∝ √t).
É apenas indicativa (não modela teor de carbono do meio, exaustão do carvão ou
geometria); a UI exibe o aviso para confirmar por metalografia/amostra de teste.

## Modelo do simulador

`SimulatedFurnace` padrão (2ª ordem, duas massas acopladas):

| Parâmetro | Valor padrão | Significado |
|---|---|---|
| `power_max_w` | 3500 W | potência do aquecedor a 100 % |
| `c1_j_per_k` | 2500 J/K | capacidade térmica da massa do aquecedor/resistência |
| `c2_j_per_k` | 16000 J/K | capacidade térmica da câmara/carga |
| `h1_w_per_k` | 0,8 W/K | perda da massa 1 para o ambiente |
| `h2_w_per_k` | 0,5 W/K | perda da câmara para o ambiente |
| `k12_w_per_k` | 250 W/K | acoplamento térmico entre massa 1 e câmara |
| `transport_delay_s` | 4 s | atraso de transporte do termopar (fila) |
| `noise_sigma_c` | 0,2 °C | ruído gaussiano da leitura |
| `t_initial_c` | 25 °C | temperatura inicial |

Integração em subpassos de ≤ 0,5 s. Em ordem 1 há uma única massa (`c_j_per_k`,
`h_w_per_k`). O simulador permite injetar falhas (`sensor_fault = "open"|"short"|"comm"`,
`frozen = True`, `heater_stuck_on = True`) para validar a supervisão de segurança
e o comportamento da UI. O modelo é uma aproximação simplificada — não substitui ensaios
térmicos no forno real (identificação de planta em bancada é recomendada).


## Escalonamento por geometria/massa e segurança adaptativa

No início do ciclo (`ControlEngine.start`), o perfil-base é validado e copiado; a cópia
é passada por `scale_profile()`, que aplica a `ScalingPolicy` apenas aos segmentos com
`scale_mode="geometry"` (segmentos `fixed` são overrides explícitos). O perfil-base
nunca é mutado e o resultado escalonado, os diffs e os avisos ficam disponíveis para a
UI e para o `cycle_metadata()`.

Em seguida, `resolve_load_tuning()` escolhe a faixa de ganhos PID/SSR para o
`WorkpieceSpec` ativo (ou mantém os ganhos-base do usuário) e `SafetyConfig.scaled_for_mass()`
multiplica os tempos/limiares de sensor congelado, runaway e overshoot por
`min(max_load_scale, max(1, massa_kg^load_lag_exponent))`. Os ganhos-base continuam em
`EngineConfig`; um ciclo seguinte sem peça restaura ganhos, janela SSR e limites-base.
O worker grava no `.meta.json` a peça, a seção crítica, os diffs, o perfil efetivo e os
ganhos/limites aplicados.

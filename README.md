# Forno Rampa/Patamar — Controlador PID para forno elétrico

Aplicação desktop Linux (x86_64) em **Python + PySide6 (Qt Widgets)** para controle de
rampa/patamar de um forno elétrico de tratamentos térmicos — normalização, recozimento,
têmpera, revenido, **cementação em caixa (pack carburizing, ciclos de 12–48+ h)**,
**ligas aeronáuticas** (aços PH e 300M, superligas de níquel A286/Inconel 718 e titânio
Ti-6Al-4V) e **ligas navais** (alumínio marítimo AA 5083, cobre-níquel C70600/C71500,
latão naval C46400, bronze alumínio-níquel C95800, inox duplex 2205/superduplex 2507 e
316L, aços HY-80/HY-100 e Monel 400/K-500) — para aços como o **SAE 4140** e o
**SAE 1020** (até ~1000–1180 °C).

O sistema foi projetado para rodar em hardware modesto, **sem nuvem e sem GPU**, com
gráfico próprio em `QPainter` (sem Matplotlib/pyqtgraph), logging CSV append-only com
`flush`/`fsync`, recuperação de sessão após queda de energia e um **simulador offline**
para desenvolver e validar o controle antes de ligar o forno real.

> ⚠️ **AVISO DE SEGURANÇA — LEIA `docs/seguranca.md` ANTES DE LIGAR QUALQUER COISA**
>
> Este software **não é certificado** e **não substitui** proteção física independente.
> A rede 127/220 V é letal. O forno **deve** ter **corte físico independente** do
> aquecedor (contator com bobina comandada por termostato de segurança / limite
> independente, fusível e DR) que corte a potência mesmo se o computador, o SSR ou o
> firmware falharem. Use tomada NBR 14136 com aterramento. Siga as normas aplicáveis
> (NBR 60335-1 / IEC 60335-2-45, NBR 14136, exigências INMETRO). Comece sempre pelo
> comissionamento em bancada com carga simulada (lâmpada em série / autotransformador).

---

## Recursos

- **Máquina de estados** `IDLE → RAMP → SOAK → (…segmentos…) → COOL → DONE`, mais
  `HOLD` (pausa) e `FAULT` (travado).
- **Gerador de setpoint** por segmento: rampa em °C/h ou °C/min até `target_c`, patamar
  em minutos com banda de tolerância, e resfriamento:
  - **controlado** (`controlled_cooling = true`): o forno só aquece; PID segura a queda
    a `cooling_rate_c_h` até `cooling_end_c`;
  - **natural**: aquecedor desligado, aguarda `PV ≤ cooling_end_c`.
- **PID** com anti-windup condicional, derivada na medição (sem *derivative kick*),
  filtro passa-baixas na derivada e saturação 0–100 %.
- **Time-proportioning para SSR zero-crossing** com janela configurável de 1–5 s e
  transporte de erro (duty médio de longo prazo fiel mesmo com período de amostragem
  grosseiro).
- **Geometria/massa da peça e escalonamento do perfil** (`WorkpieceSpec` +
  `ScalingPolicy`): cilindro sólido, tubo oco, bloco ou volume `custom`, com liga,
  densidade e massa calculada ou sobrescrita. Calcula seção crítica (mm → pol) e massa
  térmica relativa; ajusta patamar pelo encharque (`base + por_pol × seção`, com piso e
  teto), limita rampas/resfriamento por espessura e massa, adiciona atraso opcional de
  patamar, alerta quando a seção exige óleo aquecido/agitação e permite override
  explícito por segmento (`fixed` vs `geometry`). Antes de iniciar, a UI mostra a prévia
  recalculada e o diff (`valor_base → valor_ajustado`) com destaque dos segmentos
  ajustados.
- **Importação CAD da peça** (`io/cad_loader.py`): botão **Importar CAD
  (STEP/STL/DXF/SVG)** no painel de peça, com processamento em `QThread` (não trava
  a UI), resumo numérico (bbox, volume, área superficial, S/V, massa e seção crítica),
  indicador visual **calculado via CAD** × **override manual** e prévia 2D em
  `QPainter`. Formatos: **STL** fechado (`trimesh`; exige malha *watertight* e normais
  consistentes — malha aberta ou invertida é rejeitada com erro claro, sem inventar
  volume); **DXF** (`ezdxf`) e **SVG** (parser XML nativo, sem dependência extra;
  `circle`, `ellipse`, `rect`, `polygon`, `polyline`, `path` com curvas/arcos e
  `transform`) com extrusão em mm obrigatória e furos internos (contorno externo −
  ilhas por par-ímpar); **STEP/STP** pelo extra opcional `step` (volume/área exatos,
  corpo alvo ou soma de todos) — sem o extra, o app continua funcionando e exibe a
  instrução de instalação. Unidade de entrada explícita (`mm`, `cm`, `in`; `px` a
  96 dpi só para SVG); seção crítica estimada por `fator_forma_secao × volume / área`
  (padrão 2,0) com override manual. Metadados (`source_type`, `source_path`,
  `hash_sha256`, `unidade_entrada`, `extrusao_mm`, métricas e overrides) são gravados
  no JSON do perfil, reproduzíveis mesmo se o arquivo CAD for movido. O botão
  **Remover CAD** (ou **Cancelar** durante a leitura) descarta a peça importada e
  restaura a geometria manual anterior.
- **Sinais sonoros de aviso/alerta (beeps)**: padrões pulsantes por prioridade,
  baseados em ABNT NBR IEC 60204-1/IEC 60204-1, ABNT NBR ISO 7731/ISO 7731 (faixa
  preferencial 500–2500 Hz, padrão temporal distinguível do ruído de fundo) e IEC 60073,
  complementando o banner visual (NR-12). **Falha/perigo** (`FAULT`, sobretemperatura,
  sensor/comunicação): 3 pulsos de 250 ms a 1000 Hz repetidos até reconhecimento/reset;
  **aviso/atenção** (supervisão de processo `NOTIFY_AUDIO_CMD`/`HOLD_SOAK`): 2 pulsos de
  300 ms a 700 Hz em 2 rajadas; **conclusão** (`DONE`): 2 pulsos breves de 100 ms a
  1200 Hz. Há indicador visual persistente do padrão ativo e botão **Silenciar alerta**
  (o banner de falha permanece até corrigir/resetar). Tons senoidais WAV são gerados
  internamente e reproduzidos por `pw-play`/`paplay`/`aplay`, com fallback para o beep
  do Qt (`FORNO_AUDIO_BACKEND=external|qt|silent`); em modo headless/offscreen o áudio
  fica silencioso por padrão. O software não certifica nível sonoro nem substitui
  sirene/buzzer/baliza física — veja `docs/seguranca.md`.
- **Sinalizadores físicos e LEDs lógicos (verde, laranja e vermelho)**: a lógica pura
  em `core/signaling.py` traduz cada prioridade em um `SignalCommand` com buzzer,
  **baliza física** (`off`/verde/âmbar/vermelho), **três LEDs distintos** (verde =
  operação normal/conclusão, laranja = pausa/aviso, vermelho = falha) e máscara de
  bits para o registro Modbus/firmware. O worker aplica o estado automaticamente a
  partir da telemetria: durante o ciclo ativo (`RAMP`/`SOAK`/`COOL`) o **LED verde
  fica aceso** (baliza verde, sem buzzer); `HOLD` sem alarme acende o **LED laranja**
  silencioso; `FAULT:*` → vermelho com buzzer; `GUARD:*` → laranja com buzzer;
  `DONE` → rajada verde de conclusão e depois verde permanente até novo ciclo/reset.
  O alarme real tem prioridade sobre o teste de bancada; **Silenciar alerta**
  desliga o buzzer e **mantém LED e baliza** acesos em perigo/aviso. A barra de status mostra um widget
  compacto de LEDs (anel tracejado indica estado simulado ainda não confirmado no
  hardware). A seção **Conexão** ganha o botão **Teste de beep e sinalizadores
  físicos...**, que abre a bancada não modal (padrões de falha/aviso/conclusão,
  sequência automática, silenciar, desligar, LEDs ampliados, beep do PC e sinal
  físico com prioridade preservada); o mesmo ensaio pode ser feito sem GUI por
  `python -m forno_app.io.signal_bench --profile <perfil> [--scale 0.2]`. Os perfis
  MCU JSON enviam `mode`/`buzzer`/`beacon`/`led_*` no comando `signal`, o perfil
  **`esp32_modbus`** (firmware `esp32-modbus-1.1`) comanda LEDs, baliza, buzzer e duty
  pelo registro Modbus `0x0001`, e o firmware `firmware/src/main.cpp` aciona os GPIOs
  correspondentes com fail-safe local (sem comunicação ou falha de sensor → SSR
  desligado + LED vermelho + baliza). Em headless/offscreen tudo funciona com
  fallback seguro (o áudio fica silencioso e o estado é marcado como simulado). LEDs,
  baliza e buzzer são sinalização **complementar**: não são certificados e não
  substituem sirene/baliza certificados nem o corte físico independente — veja
  `docs/seguranca.md` e `docs/firmware.md`.
- **Documentos opcionais do ciclo (ficha de processo e relatório de rampas)**:
  seção **Documentos do ciclo (opcional)** recolhida por padrão na Visão geral, com
  seletor de formato (**HTML** autocontido e pronto para imprimir/PDF pelo navegador ou
  **Markdown**) e dois botões sob demanda — **Gerar ficha de processo...** e **Gerar
  relatório de rampas...**. Nada é gerado nem gravado automaticamente, e cancelar o
  diálogo não cria arquivo.
  - **Ficha de processo** (`core/process_sheet.py`): cabeçalho (perfil, descrição/
    instruções, liga e aplicação), peça e escalonamento (massa, seção, volume, origem
    CAD, `valor_base → valor_ajustado` com regra/limite), etapas com rampa em °C/h e
    °C/min, patamar (duração exata, atraso, tolerância e estratégia), resfriamento,
    duração estimada por etapa e acumulada, supervisão/ações, segurança e limites,
    avisos, assinaturas e aviso de responsabilidade. Para perfis com `carburizing`
    inclui o bloco de cementação em caixa: estimativa indicativa de camada
    (`d ∝ √t`), alvo informado, exigência de vedação, termopar auxiliar e checklist de
    pré-voo, com o aviso de que só metalografia/amostra confirma a camada.
  - **Relatório de rampas pós-tratamento** (`core/process_report.py`): lê o CSV de
    telemetria do ciclo ativo (ou um CSV escolhido), incluindo rotações
    `<stem>.rotNNNN.csv` anteriores e o sidecar `<stem>.meta.json` (perfil efetivo,
    peça e `profile_hash`). Separa ciclos quando `elapsed_s` reinicia (usa o último
    ciclo por padrão; `cycle_index` seleciona outro) e calcula por segmento: taxa real
    de rampa e de resfriamento controlado por regressão linear de PV (comparada à
    planejada), duração real × planejada de rampa/patamar/resfriamento, tempo e
    percentual do patamar dentro da banda (`effective_soak_tolerance_c`), desvio
    máximo |SP−PV|, duty médio/máximo, tempo em `HOLD`/pausas e falhas agrupadas em
    eventos. Status **indicativo** geral/por segmento: `ok`, `atencao`, `falha` ou
    `incompleto` (ciclo sem `DONE`), com motivos listados. Inclui tempo por estado,
    resumo e detalhamento por segmento, eventos de falha e metodologia/limitações.
  - **Gravação e erros** (`storage/report_store.py`): destino padrão
    `<pai do diretório de logs>/reports/` com nomes `ficha_processo_<slug>_<data>.ext`
    e `relatorio_rampas_<slug>_<data>.ext`; escrita atômica (temporário no mesmo
    diretório + `fsync` + `os.replace`). CSV ausente/vazio/Sem as 8 colunas ou sem
    amostras válidas (ex.: `elapsed_s` `nan`) mostra erro claro no rótulo de status e
    na barra de status, **sem diálogo modal e sem gravar arquivo**.
- **Lateral enxuta + painel direito em abas**: o painel esquerdo (~300–380 px) mantém
  sempre visíveis apenas a **Conexão** compacta (status, **Conectar/Desconectar** e
  **Configurar**), o seletor de perfil e o bloco **Execução** (Iniciar, Pausar/Retomar,
  Avançar segmento, Concluir ciclo, Abortar e Resetar falha), além de um cartão
  **Próximo passo / contexto** que muda conforme o estado (desconectado, pré-voo de
  cementação pendente/completo, override manual, ciclo ativo, `DONE` ou `FAULT`) com
  uma ação única. O hardware detalhado, teste de comunicação, teste de beep e
  sinalizadores físicos, PID/SSR, override manual e log/recuperação ficam na aba
  **Configuração**, sempre acessível. A área principal é um **viewport** com abas:
  **Visão geral** (padrão), **Telemetria** (contextual, só aparece com backend
  conectado, ciclo ativo/falha ou histórico), **Editor de perfis** (habilitado apenas
  em `IDLE`/`DONE`) e **Configuração**. A Visão geral traz o pré-voo de cementação
  (visível apenas quando o perfil selecionado é de cementação), os cartões de material
  e processo selecionados, a seção **Perfil e preparação** (método de seleção, recarregar
  e editar no editor), o **preview geral da curva do ciclo**, a seção **Peça: geometria,
  massa e escalonamento** (campos básicos à vista; atalhos de ligas, opções CAD e
  parâmetros avançados recolhidos por padrão) e os documentos opcionais do ciclo. Ao
  iniciar ou retomar um ciclo a UI vai automaticamente para **Telemetria**, sem forçar
  troca de aba em `DONE`/`FAULT`; a Telemetria também exibe o caminho do **log CSV
  ativo** e o status de espaço em disco (com alerta destacado se livre < 200 MB ou
  < 2× o CSV estimado). As seções colapsáveis lembram o estado expandido/recolhido em
  `QSettings`. O tema visual (`ui/theme.py`) unifica cartões, campos, setas de
  combo/spin, tabelas e gráficos em toda a aplicação.
- **Ligas agrupadas por aplicação**: combo de liga editável preenchido dinamicamente
  com os materiais de todos os perfis e atalhos clicáveis para cada liga, ambos
  **agrupados por aplicação**: aços carbono e liga (SAE 1020/1045/4140/4340/5160/52100),
  aços ferramenta (AISI D2/H13/O1), aeronáutica — alumínio (AA 2024/6061/7075), aços
  PH e 300M (15-5PH/17-4PH/300M), superligas (A286, Inconel 718) e titânio (Ti-6Al-4V)
  — e naval (AA 5083, C70600/C71500, C46400, C95800, duplex 2205, superduplex 2507,
  316L, HY-80, HY-100, Monel 400 e Monel K-500); ligas personalizadas/de novos perfis
  ficam em **Outras ligas / personalizadas**. No combo os cabeçalhos de grupo são itens
  desabilitados/não selecionáveis, e os mesmos grupos aparecem como títulos no painel
  de atalhos. Ao escolher uma liga conhecida, a densidade nominal é sugerida
  automaticamente e continua editável.
- **Ganhos e segurança por carga**: perfis de ganho PID/SSR por faixa de massa/liga/
  geometria (`gain_profiles`, com padrões internos) e limites de sensor congelado/
  runaway proporcionais à massa/inércia da peça ativa.
- **Seleção de perfil por rádio**: na seção **Perfil e preparação** (Visão geral), escolha o método
  **Todos** (catálogo completo), **Por material** (filtra pela liga da seção de peça) ou
  **Material + peça** (filtra pela liga, prioriza perfis com `workpiece`/escalonamento
  compatíveis com a geometria/tamanho informados e ativa o escalonamento pela peça ao
  carregar). O filtro reage à troca de liga/dimensões e o combo mostra as anotações de
  referência/escalonamento.
- **Editor de perfis sob demanda** em tabela editável (`nome`, `temp_alvo_c`,
  `taxa_rampa_c_h`, `patamar_min`, atraso de patamar, ajuste `fixed`/`geometry`,
  `resfriamento_controlado`, taxa e temperatura final de resfriamento), com validação,
  prévia da curva teórica, importação/exportação JSON e repositório em `profiles/`.
  Abre pelo botão **Editor de perfis** no viewport (ou **Editar no editor** na seção
  Perfil e preparação da Visão geral), habilitado apenas em `IDLE`/`DONE`; em ciclo
  ativo o viewport volta ao contexto operacional.
- **Telemetria ao vivo sob demanda**: o botão **Telemetria** só aparece quando há
  contexto operacional (backend conectado, ciclo ativo/falha ou dados no histórico) e
  revela `PV`, `SP`, `Erro`, `Duty %`, `Estado`, `Tempo restante`, segmento e falha,
  além do gráfico PV × SP × Duty com zoom (roda), deslocamento (arraste), duplo clique
  para voltar ao vivo e marcadores de transição de segmento. O banner de falha fica
  visível em qualquer página do viewport.
- **Segurança** com travamento (latch): termopar aberto/curto, `NaN`/fora de faixa,
  sensor congelado sob potência, runaway térmico (overshoot sustentado acima do SP em
  aquecimento/patamar e subida com aquecedor desligado em resfriamento/concluído),
  sobretemperatura (teto absoluto e `max_temp_c` do perfil + margem) e perda de
  comunicação serial. Em `FAULT` o duty é forçado a 0 %, o motivo é registrado no CSV e
  a retomada fica travada até **confirmação manual** — o perfil não é retomado
  automaticamente.
- **Cementação em caixa e ciclos longos** (`core/carburizing.py` + `Command` no motor):
  - perfis compostos (aquecimento → difusão longa → resfriamento controlado/em caixa →
    reaquecimento e têmpera → revenido) com bloco opcional `carburizing`, `schema_version: 2`;
  - patamar de duração **exata em segundos** (`soak_duration_s`) contado por relógio
    monotônico (`time.monotonic()`), sem deriva em 12–48+ h; estratégias `strict_soak`
    (zera o progresso ao sair da banda de tolerância) e `accumulated_soak` (preserva o
    acumulado, com pausa automática em desvios graves);
  - **supervisão multiponto** (`PV_controle` + `PV_carga`/`PV_aux`): limites por segmento
    de `deviation_warn`/`deviation_crit`, `delta_t_max`, `SENSOR_LAG` (atraso do termopar
    de carga em relação ao controle) e runaway por `dPV/dt`; ações configuráveis
    `LOG_ONLY`, `NOTIFY_AUDIO_CMD`, `HOLD_SOAK` (pausa automática que preserva o
    progresso e retoma sozinha ao voltar à banda) e `FAULT` (sempre com latch/reset
    manual), com precedência `FAULT > HOLD_SOAK > NOTIFY_AUDIO_CMD > LOG_ONLY`;
  - **checkpoint atômico** (`session_state.json` com `profile_hash` SHA-256,
    `segment_idx`, `elapsed_soak_s`, `pid_integral`, `last_pv`, `fault_state` e
    `box_seal_ack`) e retomada manual pós-queda ou pós-falha de processo: **Retomar do
    último estado válido**, **Reiniciar segmento** ou **Descartar/Abortar**; o forno
    nunca religa sozinho e a vedação é confirmada novamente;
  - **pré-voo obrigatório** na UI em seção contextual da Visão geral (visível apenas
    para perfis de cementação; checklist dinâmico do perfil: caixa vedada, folga de
    expansão, termopar íntegro, corte físico independente ativo + confirmação de
    vedação), duração total formatada, **estimativa indicativa de camada** (`d ∝ √t`
    com fator de Arrhenius aproximado, com aviso explícito de que só metalografia/amostra
    de teste confirma), faixas sombreadas de tolerância e marcadores de
    `HOLD`/alarme/`FAULT` no gráfico, escala de tempo em horas e indicador de espaço em
    disco (alerta se livre < 200 MB ou < 2× o CSV estimado do ciclo);
  - **rotação e retenção de CSV** por tamanho (5 MB, 20 arquivos) em segundo plano, sem
    perder linhas nem bloquear o laço de controle; exemplo de ciclo longo em
    `profiles/sae1020_cementacao_caixa_ciclo_longo.json` (~38 h).
- **Persistência**:
  - CSV append-only com as colunas obrigatórias
    `timestamp_iso,elapsed_s,state,seg_idx,sp_c,pv_c,duty_pct,fault_code` e rotação por
    tamanho com retenção (`<stem>.rotNNNN.csv` + `.meta.json` copiado);
  - perfis JSON (`schema_version = 2`, com leitura retrocompatível de perfis
    `schema_version = 1`), incluindo blocos opcionais `workpiece`, `scaling_policy` e
    `gain_profiles`;
  - arquivo lateral `<stem>.meta.json` por CSV registrando os metadados iniciais de cada
    ciclo (geometria/massa, seção crítica, diffs de escalonamento e ganhos/limites
    efetivos) e o encerramento do ciclo (`finished_at`, `outcome`, `final_state`,
    `final_elapsed_s`, `final_pv_c`, `final_sp_c`, `fault_code`), sem alterar as 8
    colunas obrigatórias do CSV;
  - snapshot atômico de sessão para oferecer restauração de perfil/ganhos após queda
    (o forno nunca religa sozinho).
- **Camada de drivers de hardware** (`forno_app/io/drivers/` + perfis declarativos em
  `forno_app/io/profiles/*.json`): interface comum `FurnaceDriver` para **simulação e
  replay HIL** (`simulated_furnace`, `hil_replay`), **microcontroladores** (ESP32,
  ESP32-S3, RP2040, RP2350, AVR ATmega328P e STM32 via Serial/USB-CDC ou TCP, protocolo
  JSON por linha, e o firmware de referência `esp32_modbus` via Modbus RTU com LEDs,
  baliza, buzzer e duty) e **controladoras PID dedicadas** (Modbus-RTU genérico/clones
  REX-C100-MYPIN, Novus N1040, Autonics TK4S, Omron E5CC e Modbus-TCP para Watlow
  EZ-ZONE PM / Eurotherm EPC3000). Os mapas de registradores (endereço, função,
  tipo/escala, endianness, sentinelas de falha, timeout, retries, `write_rate_limit_s`)
  são dados nos JSON — sem `if/else` por modelo. Papéis `FULL_LOOP` (PID no
  controlador; a UI supervisiona, registra e envia SP), `SUPERVISED_DUTY` (a UI gera
  SP/rampa/duty e o MCU aplica watchdog local que zera o SSR sem heartbeat) e
  `READ_ONLY_MONITOR`; escrita de duty bloqueada em `FULL_LOOP`, qualquer escrita
  bloqueada em `READ_ONLY_MONITOR`, confirmação explícita (`confirm=True`) para
  AUTO/MANUAL e limites de alarme, backoff exponencial em retries, fila única por
  porta, contadores de CRC/framing/timeout e validação de termopar (`K/S/R/N/J`) e
  faixa antes de iniciar. A seção **Conexão** da UI oferece família → modelo/perfil,
  papel, porta/baud/paridade/slave-ID ou host/porta TCP, **Testar comunicação** (lê PV,
  ID/versão e canais) e exibe limitações do perfil. Ao conectar, é gravado
  `hardware_session.json` (`driver_id`, `transport`, `register_map_version`, `role`,
  `config_hash`, capacidades) e os metadados do ciclo incluem o driver. O backend
  legado `SimulatedBackend`/`SerialModbusBackend` permanece compatível.
- **Núcleo embarcado C++** complementar em `firmware/lib/nucleo/` (interpretador de
  perfil PRF, executador, PID e supervisão de segurança), pensado para porta Modbus RTU
  watchdog no MCU.

---

## Estrutura do repositório

```text
forno-rampa-patamar/
├── forno_app/
│   ├── core/                  # sem Qt: regras de controle e segurança
│   │   ├── geometry.py        # WorkpieceSpec: massa, seção crítica, massa térmica relativa
│   │   ├── signaling.py       # LEDs/baliza/buzzer por prioridade (puro, sem Qt/hardware)
│   │   ├── profile.py         # Profile/Segment, validação, JSON (v2 + legado v1), preview_curve
│   │   ├── carburizing.py     # cementação em caixa: supervisor multiponto, estratégias de patamar, camada e checklist
│   │   ├── profile_scaler.py  # ScalingPolicy, scale_profile, diffs, alerta de têmpera
│   │   ├── load_profiles.py   # perfis de ganho PID/SSR por faixa de carga/peça
│   │   ├── process_sheet.py   # ficha de processo: dados estruturados + HTML printável/Markdown
│   │   ├── process_report.py  # relatório de rampas pós-tratamento a partir da telemetria
│   │   ├── state_machine.py   # ProfileRunner, FurnaceState (RAMP/SOAK/COOL/HOLD/…)
│   │   ├── pid.py             # PID anti-windup, derivada na medição
│   │   ├── ssr.py             # TimeProportioner (janela 1–5 s, transporte de erro)
│   │   ├── safety.py          # SafetyMonitor, FaultCode, SafetyConfig
│   │   └── engine.py          # ControlEngine: orquestra runner + PID + SSR + segurança
│   ├── io/                    # abstração de hardware e leitura de arquivos
│   │   ├── backend.py         # HardwareBackend (contrato legado)
│   │   ├── drivers/           # FurnaceDriver, MCU JSON, Modbus RTU/TCP, simulação/HIL
│   │   ├── profiles/          # 15 perfis declarativos de driver (JSON)
│   │   ├── simulator.py       # SimulatedFurnace + SimulatedBackend
│   │   ├── serial_modbus.py   # Modbus RTU legado (CRC16, funções 0x04/0x06 + sinalização)
│   │   ├── signal_bench.py    # CLI de bancada: sequência de LEDs/baliza/buzzer
│   │   ├── cad_loader.py      # STL/STEP/DXF/SVG → métricas normalizadas + preview
│   │   └── headless_sim.py    # CLI de simulação offline (sem Qt)
│   ├── storage/
│   │   ├── csv_logger.py      # CSV append-only (8 colunas) + metadados laterais .meta.json
│   │   ├── report_store.py    # leitura CSV+rotações+sidecar, escrita atômica de ficha/relatório
│   │   ├── profile_store.py   # repositório de perfis JSON (atômico)
│   │   └── state_store.py     # snapshot de sessão + detecção de interrupção
│   └── ui/                    # PySide6
│       ├── app.py             # main() / ponto de entrada
│       ├── main_window.py     # janela principal, telemetria, controles
│       ├── profile_editor.py  # editor de perfis + prévia da curva
│       ├── plot.py            # gráfico ao vivo em QPainter (zoom/pan/marcadores)
│       ├── cad_preview.py     # prévia 2D de contornos CAD em QPainter
│       ├── cad_worker.py      # QThread de leitura/inspeção CAD
│       ├── collapsible.py     # seções colapsáveis dos painéis laterais
│       ├── signal_leds.py     # widget dos 3 LEDs lógicos (verde/laranja/vermelho)
│       ├── signal_bench.py    # diálogo de teste de beep + sinalizadores físicos
│       └── worker.py          # QThread de controle, fila thread-safe, sinais Qt
├── profiles/                  # perfis prontos: aços (4140, 1045, 4340, 52100, 5160, D2, H13, O1) e alumínio (6061, 7075, 2024)
├── tests/                     # unittest da stdlib + smoke test Qt offscreen (pytest-compatível)
├── docs/
│   ├── arquitetura.md         # camadas, máquina de estados, controle, worker
│   ├── esquemas.md            # JSON de perfil, CSV, Modbus, snapshot
│   ├── seguranca.md           # falhas, corte físico independente, comissionamento
│   └── firmware.md            # camada embarcada C++ e formato PRF
├── firmware/
│   ├── lib/nucleo/            # núcleo C++ embarcado (complementar)
│   └── platformio.ini         # esqueleto de projeto PlatformIO (ESP32)
├── pyproject.toml             # empacotamento e scripts forno-app / forno-sim
├── requirements.txt
└── LICENSE
```

---

## Instalação

Requisitos: Python ≥ 3.10, Linux x86_64. Para a interface gráfica: `PySide6` e
`pyserial` (para o backend serial). O núcleo, o simulador, os testes e a CLI de
simulação funcionam **apenas com a biblioteca padrão**.

O projeto é gerenciado com **[uv](https://docs.astral.sh/uv/)** (`pyproject.toml` +
`uv.lock`). O grupo de dependências `dev` inclui `pytest`.

```bash
cd ~/Documentos/forno-rampa-patamar

# com uv (recomendado): cria .venv e instala PySide6, pyserial e pytest
uv sync

# rodar a aplicação / simulação / testes dentro do ambiente uv
uv run forno-app
uv run forno-sim profiles/sae4140_normalizacao.json --log-dir /tmp/forno_logs
uv run python -m unittest discover -s tests -v
uv run pytest
```

Alternativa sem uv: `python3 -m venv .venv && source .venv/bin/activate && pip install -e .`
(ou `pip install PySide6 pyserial`). Sem instalar nada, os módulos rodam direto do
repositório com `python3 -m ...` (desde que `PySide6`/`pyserial` estejam disponíveis
para a UI/backend serial).

Em ambientes com pouco espaço em disco, `uv sync` instala o pacote `PySide6` completo
(inclui WebEngine/PDF, desnecessários aqui). Alternativamente, instale só o essencial
no `.venv` e execute com o Python do venv (sem `uv run`, que ressincronizaria o
ambiente):

```bash
uv venv && uv pip install pyside6-essentials pyserial
.venv/bin/python -m forno_app.ui.app
```

---

## Como executar

### Aplicação desktop

```bash
uv run forno-app           # ou: uv run python -m forno_app.ui.app
# fora do uv, com as dependências já disponíveis:
python3 -m forno_app.ui.app
```

### Ícone e atalho no menu do sistema

O ícone-fonte fica em `forno_app/assets/` (PNGs de 32 a 512 px + `.ico`, gerados a
partir da arte do projeto). Para instalar o atalho `.desktop`, o ícone no tema
`hicolor` e o lançador `~/.local/bin/forno-rampa-patamar` (que já seleciona Wayland e
o caminho da `libGL` quando necessário):

```bash
./packaging/install-desktop.sh
```

Depois disso o app abre pelo menu de aplicativos (procure por **Forno Rampa/Patamar**)
e a janela usa o `app_id`/ícone `forno-rampa-patamar` na barra de tarefas e no
alternador de janelas (Umbriel, GNOME, KDE etc.). Ao atualizar o checkout, rode o
script de novo apenas se mover a pasta do projeto.

Fluxo típico:

1. **Conexão**: na aba **Configuração** (ou pelo botão **Configurar** no cartão
   **Conexão** da lateral esquerda) escolha a **família** (`Simulação / bancada`,
   `Microcontrolador (MCU)` ou `Controladora PID dedicada`), o **modelo/perfil**, o
   **papel** (`FULL_LOOP`, `SUPERVISED_DUTY` ou `READ_ONLY_MONITOR`) e, conforme o
   enlace, porta/baud/paridade/slave-ID ou host/porta TCP. Use **Testar comunicação**
   para ler PV, ID/versão e canais sem conectar o ciclo; o painel mostra as capacidades
   e limitações do perfil (canais, termopar, watchdog, payload máximo etc.). Clique
   **Conectar** (sempre disponível na lateral esquerda): a UI cria o driver a partir
   do JSON, grava `hardware_session.json` e passa a operar pelo adaptador
   `DriverBackend`. Em simulação/replay é possível acelerar o tempo simulado (1×, 10×,
   30×, 60×) — o worker subdivide o passo para manter PID e segurança na mesma
   resolução de 1 s.
2. **Perfil e viewport**: selecione um perfil no combo da lateral esquerda ou na seção
   **Perfil e preparação** da **Visão geral**; a Visão geral atualiza os cartões de
   material e processo (etapas, descrição/norma) e o preview geral da curva. Para
   editar, abra o botão **Editor de perfis** (valide e veja a **Prévia da curva**) ou
   importe/exporte JSON; use **Visão geral** para voltar. Na seção **Peça: geometria,
   massa e escalonamento** (Visão geral) informe liga/geometria/dimensões
   (ou use o `workpiece` do JSON) ou clique em **Importar CAD (STEP/STL/DXF/SVG)** para
   calcular volume, área superficial, bbox, S/V, massa e seção crítica (unidade de
   entrada, extrusão 2D e demais opções no subgrupo recolhível **Opções CAD**; o
   indicador mostra **calculado via CAD** ou **override manual**; use **Remover CAD**
   para desfazer uma importação). A liga pode ser escolhida no combo (com as ligas
   separadas por aplicação) ou nos atalhos agrupados por aplicação; paredes, volume e
   parâmetros de patamar ficam em **Parâmetros avançados**. Ative o escalonamento e
   confira a prévia recalculada com o diff e os segmentos marcados como **● AJUSTADO**.
3. **PID/SSR**: na aba **Configuração**, abra **PID e janela SSR**, revise `Kp`, `Ki`,
   `Kd` e a janela SSR (1–5 s) e clique **Aplicar**. Se
   houver peça ativa com perfis de ganho, o motor aplica os ganhos da faixa de carga
   correspondente no início do ciclo e registra os ganhos efetivos no `.meta.json`.
4. **Iniciar**: confirme o diálogo (inclui o resumo do tempo estimado, os diffs de
   escalonamento, eventual alerta de meio de têmpera e o lembrete do corte físico
   independente). Para **cementação em caixa**, a seção **Cementação em caixa
   (pré-voo)** aparece no topo da **Visão geral** (apenas para perfis de cementação):
   marque todo o checklist (vedação da caixa, folga de expansão, termopar íntegro,
   corte físico independente testado) e a confirmação de vedação: sem isso o início é
   bloqueado. O painel mostra a duração total, a camada estimada (indicativa,
   d ∝ √t), o espaço em disco com alerta de insuficiência e o status ao vivo do
   patamar/supervisão (`soak_accum_s`, restante, `guard_action` e códigos de alarme).
   Ao iniciar, a UI muda automaticamente para a aba **Telemetria** (que exibe também o
   caminho do log CSV ativo e o espaço em disco); o CSV é gravado no diretório de logs
   configurado (padrão `logs/`, nome `forno_AAAAMMDD_HHMMSS.csv`) e rotacionado a cada
   5 MB mantendo os 20 arquivos mais recentes.
5. **Pausar/Retomar** congela o setpoint (`HOLD`) e pausa os temporizadores de patamar;
   **Avançar segmento** pula para o próximo; **Concluir ciclo** encerra o ciclo ativo
   como `DONE` (setpoint removido, aquecedor em 0 %, sem retomar) e registra o
   desfecho `completed_manual` no `.meta.json` + linha final `DONE` no CSV;
   **Abortar** cancela o ciclo e vai para `IDLE`, registrando `outcome=aborted` e a
   linha final `IDLE`. O ciclo também é fechado automaticamente como `completed` em
   `DONE`, `fault` em `FAULT` (com o código da falha) ou `interrupted` se o
   controlador for encerrado com o ciclo ativo.
6. Em **FAULT** o duty vai a 0 %, o banner vermelho mostra código e descrição, e o botão
   **Resetar falha (confirmação manual)** só libera após o diálogo de confirmação —
   voltando para `IDLE` sem retomar o perfil. Em falhas de processo de cementação
   (`PROCESS_DEVIATION`, `LOAD_TEMP_DEVIATION`, `SENSOR_LAG`, `RUNAWAY_RATE`) o
   checkpoint é preservado e, após o reset, a UI oferece **Retomar do último estado
   válido** (com nova confirmação de vedação), **Reiniciar segmento** ou **Descartar**.
   Após queda de energia ou fechamento com ciclo ativo, a abertura da UI faz a mesma
   oferta; o forno nunca religa automaticamente.
7. **Override manual** de duty (0–100 %) só é habilitado em `IDLE` com backend conectado.

### Importação CAD (STL/DXF/SVG/STEP)

As dependências obrigatórias já incluem `numpy`, `trimesh` (STL) e `ezdxf` (DXF);
o SVG usa um parser XML nativo (sem biblioteca extra). O suporte a **STEP/STP** é um
extra opcional pesado (OpenCascade/cadquery), separado para manter o app base leve:

```bash
uv sync                       # instala STL/DXF/SVG + app
uv sync --extra step          # adiciona cadquery/OCP para STEP/STP
# ou via requirements: pip install -r requirements-step.txt
```

Sem o extra `step`, a importação de STEP mostra uma mensagem clara com a instrução de
instalação e o restante do aplicativo (inclusive STL/DXF/SVG) segue funcionando.
Também é possível inspecionar um CAD pela linha de comando:

```bash
uv run python -m forno_app.io.cad_loader anel.dxf --unit mm --extrusion 5 --json
uv run python -m forno_app.io.cad_loader eixo.stl --unit in --factor 2
```

Regras e limitações:

- **STL**: precisa ser fechado (*watertight*) e com normais consistentes; malha
  aberta, degenerada ou invertida gera `CadMeshError` e o volume **não** é calculado.
- **DXF/SVG**: são perfis 2D; exigem `extrusao_mm > 0` (o campo é habilitado
  automaticamente na UI). O volume é `área_líquida × extrusão`, onde a área líquida
  desconta furos/ilhas internos (critério par-ímpar) e a área superficial do sólido é
  `2×área + perímetro×extrusão`. Unidades: `mm`, `cm`, `in`; `px` (25,4/96 mm) só vale
  para SVG.
- **STEP**: extrai volume/área exatos de cada sólido e permite selecionar um corpo
  alvo no combo **Corpo STEP** ou somar todos.
- **Seção crítica estimada**: `fator_forma_secao × volume / área_superficial` (em mm;
  padrão 2,0; para um cilindro longo isso devolve o raio). O campo **Espessura seção**
  do painel atua como override manual e nunca altera a estimativa CAD original; a
  massa também pode ser sobrescrita. Todas as métricas e o hash SHA-256 do arquivo são
  persistidos no JSON do perfil, então o ciclo continua reproduzível mesmo se o CAD
  for movido/apagado (ao reabrir o perfil, o arquivo não é relido automaticamente).

### Simulação offline (sem Qt)

```bash
uv run python -m forno_app.io.headless_sim profiles/sae4140_normalizacao.json \
    --log-dir /tmp/forno_logs --max-hours 30
# ou: uv run forno-sim profiles/sae4140_normalizacao.json --log-dir /tmp/forno_logs
# opcional: --gains 3.0,0.04,400 --ssr-window 2 --dt 1 --order 2
```

A saída mostra estado final, tempo simulado, amostras, temperatura máxima, PV final,
energia e tempo de parede; o CSV fica em `<log-dir>/headless_sim.csv` e os metadados do
ciclo em `<log-dir>/headless_sim.meta.json`. Os perfis SAE 4140 (incluindo o exemplo
escalonado de eixo) concluem em `DONE` sem falha na simulação nominal.

### Testes

```bash
uv run python -m unittest discover -s tests -v
# ou: uv run pytest
```

Cobrem: perfil/validação/conversão de unidades/JSON/prévia, rampa/patamar/tempos,
pausa/retomada/avanço, PID (saturação, anti-windup, derivada na medição), SSR
(janela, duty médio, transporte de erro), falhas de segurança e latch/reset manual,
execução completa no simulador, persistência CSV/perfis/snapshot, CRC Modbus e backend
serial com serial falsa, geometria sólido × tubo × bloco/custom, escalonamento de
patamares/rampas/resfriamento com *clamping*, override por segmento, alerta de têmpera,
ganhos e segurança adaptativos por massa, JSON legado v1 e metadados laterais do CSV,
importação CAD (STL fechado/aberto/invertido, DXF/SVG em anel com furo, unidades
mm/cm/in/px, fator de forma e override de seção, fallback de STEP sem dependência,
STEP multi-corpo simulado, roundtrip JSON pós-movimento do arquivo) e fluxo assíncrono
do painel CAD na UI, além do viewport (visão geral de material/processo/preview,
telemetria e editor sob demanda, aba Configuração, cartão contextual, painel de
cementação condicional, troca automática para telemetria, largura mínima responsiva).
`tests/test_carburizing.py`
cobre cementação em caixa: deriva zero em patamar de 48 h, estratégias
`strict_soak`/`accumulated_soak`, supervisão multiponto (`HOLD_SOAK`/`FAULT`/runaway/
`delta_t_max`/atraso), checkpoint atômico e retomada (hash, vedação, reinício/descarte),
rotação/retenção de CSV sem perda de linhas, pré-voo, gráfico (faixas/marcadores),
roundtrip do editor e diálogo de retomada na UI. `tests/test_process_report.py` cobre
a ficha de processo (etapas/durações, escalonamento e diffs, cementação/pré-voo,
HTML escapado e Markdown), o relatório de rampas (ciclo completo, patamar fora da
banda/`HOLD`/desvio, falhas agrupadas, status `ok`/`atencao`/`falha`/`incompleto`,
múltiplos ciclos e `cycle_index`, metadados laterais), a leitura de CSV com rotações e
sidecar, a escrita atômica e a geração opcional na UI (seção recolhida, log ativo,
cancelamento e erros sem gravar nem abrir diálogo modal).

---

## Perfis incluídos

Todos os perfis abaixo validam no schema atual (`schema_version = 2`; arquivos legados
`schema_version = 1` continuam sendo lidos com valores padrão) e terminam em `DONE` na
simulação headless. São **pontos de partida**: ajuste taxas, patamares e temperaturas
conforme a norma, a seção da peça, o meio de resfriamento e o forno real. O perfil
`sae4140_tempera_oleo_eixo_escalonado.json` é um exemplo completo de `workpiece` +
`scaling_policy` + `gain_profiles` ativos para um eixo maciço Ø50 × 300 mm (~4,62 kg).

### Aços — SAE 4140

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `sae4140_normalizacao.json` | Normalização | 300 °C/h até 870 °C | 45 min | natural até 100 °C |
| `sae4140_recozimento.json` | Recozimento | 300 °C/h até 840 °C | 120 min | controlado 50 °C/h até 300 °C |
| `sae4140_tempera_oleo.json` | Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 850 °C | 20 min + 45 min | natural (retirar a peça e mergulhar em óleo) |
| `sae4140_tempera_oleo_eixo_escalonado.json` | Têmpera (óleo) — eixo Ø50×300 com escalonamento | base 150/200 °C/h limitada a ~123 °C/h por seção/massa | base 20/45 min → ~35/45 min + atraso ~4,9 min | natural (retirar a peça e mergulhar em óleo aquecido/agitado) |
| `sae4140_revenido_550.json` | Revenido 550 °C | 300 °C/h até 550 °C | 60 min | natural até 80 °C |
| `sae4140_alivio_tensoes.json` | Alívio de tensões | 200 °C/h até 620 °C | 60 min | natural até 100 °C |

### Aços — têmpera e revenido (carbono, liga e ferramenta)

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `sae1020_cementacao_caixa.json` | SAE 1020 — Cementação em caixa (longo patamar) | 150 °C/h até 900 °C | 360 min (6 h) a 900 °C (`strict_soak`) | natural (retirar a caixa; seguir para têmpera) |
| `sae1020_cementacao_caixa_ciclo_longo.json` | SAE 1020 — Cementação em caixa (ciclo longo 24 h + têmpera e revenido) | 150 °C/h até 900 °C; reaquecimento 150 °C/h até 880 °C (após resfriamento controlado a 600 °C) | difusão 24 h (`accumulated_soak`, 86 400 s exatos) + austenitização 45 min + revenido 60 min a 180 °C | controlado 120 °C/h até 600 °C; controlado 400 °C/h até 100 °C ao final (~38 h no total) |
| `sae1020_tempera_agua.json` | SAE 1020 — Têmpera (água) | 150 °C/h até 650 °C; 200 °C/h até 880 °C | 20 + 30 min | retirar e resfriar em água agitada |
| `sae1020_revenido_180.json` | SAE 1020 — Revenido 180 °C | 250 °C/h até 180 °C | 60 min | natural até 80 °C |
| `sae1045_tempera_agua.json` | SAE 1045 — Têmpera (água) | 150 °C/h até 650 °C; 200 °C/h até 830 °C | 20 + 30 min | retirar e resfriar em água (óleo em seções > ~25 mm) |
| `sae1045_revenido_500.json` | SAE 1045 — Revenido 500 °C | 250 °C/h até 500 °C | 60 min | natural até 80 °C |
| `sae4340_tempera_oleo.json` | SAE 4340 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 850 °C | 20 + 45 min | retirar e resfriar em óleo |
| `sae4340_revenido_450.json` | SAE 4340 — Revenido 450 °C | 250 °C/h até 450 °C | 60 min | natural até 80 °C |
| `sae52100_tempera_oleo.json` | SAE 52100 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 840 °C | 20 + 30 min | retirar e resfriar em óleo |
| `sae52100_revenido_170.json` | SAE 52100 — Revenido 170 °C | 150 °C/h até 170 °C | 120 min | natural até 60 °C |
| `sae5160_tempera_oleo.json` | SAE 5160 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 840 °C | 20 + 30 min | retirar e resfriar em óleo |
| `sae5160_revenido_450.json` | SAE 5160 — Revenido 450 °C | 250 °C/h até 450 °C | 60 min | natural até 80 °C |
| `d2_tempera_oleo_ar.json` | AISI D2 — Têmpera (óleo/ar) | 150 °C/h até 650, 850 e 1020 °C | 20 + 20 + 40 min | retirar e resfriar em óleo morno/ar forçado |
| `d2_revenido_200.json` | AISI D2 — Revenido 200 °C | 200 °C/h até 200 °C | 120 min (repetir 2×) | natural até 60 °C |
| `h13_tempera_ar.json` | AISI H13 — Têmpera (ar/óleo) | 150 °C/h até 650, 850 e 1010 °C | 20 + 20 + 40 min | retirar e resfriar em ar forçado/óleo morno |
| `h13_revenido_550.json` | AISI H13 — Revenido 550 °C | 200 °C/h até 550 °C | 120 min (repetir 2×) | natural até 80 °C |
| `o1_tempera_oleo.json` | AISI O1 — Têmpera (óleo) | 150 °C/h até 650 °C; 180 °C/h até 800 °C | 20 + 20 min | retirar e resfriar em óleo |
| `o1_revenido_180.json` | AISI O1 — Revenido 180 °C | 150 °C/h até 180 °C | 120 min | natural até 60 °C |

### Alumínio — solubilização e envelhecimento

Nas ligas de alumínio, a solubilização termina com **retirada imediata da peça e
resfriamento em água** (o forno não executa o *quench*); o envelhecimento artificial
é uma segunda carga no forno.

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `aa6061_solubilizacao.json` | AA 6061 — Solubilização (T6) | 200 °C/h até 530 °C | 120 min | retirar e resfriar em água |
| `aa6061_envelhecimento_t6.json` | AA 6061 — Envelhecimento T6 | 150 °C/h até 175 °C | 480 min (8 h) | natural até 60 °C |
| `aa7075_solubilizacao.json` | AA 7075 — Solubilização (T6) | 200 °C/h até 485 °C | 120 min | retirar e resfriar em água (não exceder ~500 °C) |
| `aa7075_envelhecimento_t6.json` | AA 7075 — Envelhecimento T6 | 150 °C/h até 120 °C | 1440 min (24 h) | natural até 60 °C |
| `aa2024_solubilizacao.json` | AA 2024 — Solubilização | 200 °C/h até 493 °C | 120 min | retirar e resfriar em água (não exceder ~500 °C) |
| `aa2024_envelhecimento_t6.json` | AA 2024 — Envelhecimento T6 | 150 °C/h até 190 °C | 720 min (12 h) | natural até 60 °C |

> ⚠️ **Segurança na têmpera e na solubilização**: óleo quente, água e peças a
> 500–1020 °C representam risco de queimadura e incêndio. Use EPI adequado
> (luvas, avental, protetor facial), recipientes e extintores apropriados, e
> mantenha o óleo de têmpera longe de umidade e dentro da faixa de uso. Após o
> resfriamento, seque as peças de alumínio antes de voltar ao forno para o
> envelhecimento (umidade dentro do forno é perigosa).

### Ligas aeronáuticas — aços PH/300M, superligas de níquel e titânio

Perfis de ponto de partida baseados em AMS 5643 (17-4PH), AMS 5659 (15-5PH),
AMS 6417/6419 (300M), AMS 5731/5732 (A286), AMS 5662/5663 (Inconel 718) e
AMS 4911 (Ti-6Al-4V). Confirme sempre a especificação da peça e a seção crítica antes
de executar; as densidades nominais (7800, 7850, 7940, 8190 e 4430 kg/m³) já estão
mapeadas no painel Peça.

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `ph174_solubilizacao.json` | 17-4PH — Solubilização (Condição A) | 150 °C/h até 1040 °C | 60 min | retirar e resfriar rapidamente abaixo de 32 °C (forno aguarda 30 °C) |
| `ph174_envelhecimento_h900.json` | 17-4PH — Envelhecimento H900 | 150 °C/h até 482 °C | 60 min | retirar e resfriar ao ar (60 °C) |
| `ph174_envelhecimento_h1025.json` | 17-4PH — Envelhecimento H1025 | 150 °C/h até 552 °C | 240 min (4 h) | retirar e resfriar ao ar (60 °C) |
| `ph155_solubilizacao.json` | 15-5PH — Solubilização (Condição A) | 150 °C/h até 1040 °C | 30 min | retirar e resfriar rapidamente abaixo de 32 °C (forno aguarda 30 °C) |
| `ph155_envelhecimento_h900.json` | 15-5PH — Envelhecimento H900 | 150 °C/h até 482 °C | 60 min | retirar e resfriar ao ar (60 °C) |
| `alloy_a286_solubilizacao.json` | A286 — Solubilização (982 °C) | 150 °C/h até 982 °C | 60 min | retirar e resfriar rapidamente em óleo/água |
| `alloy_a286_envelhecimento_718.json` | A286 — Envelhecimento 718 °C (16 h) | 150 °C/h até 718 °C | 960 min (16 h) | retirar e resfriar ao ar (60 °C) |
| `inconel718_solubilizacao.json` | Inconel 718 — Solubilização (980 °C) | 150 °C/h até 980 °C | 60 min | retirar e resfriar rapidamente (ar forçado/óleo/água) |
| `inconel718_envelhecimento_duplo.json` | Inconel 718 — Envelhecimento duplo (720/620 °C) | 150 °C/h até 720 °C; descida a 50 °C/h até 620 °C | 480 min (8 h) + 480 min (8 h) | retirar e resfriar ao ar (60 °C) |
| `steel300m_tempera_oleo.json` | 300M — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 871 °C | 20 min + 60 min | retirar e mergulhar em óleo agitado |
| `steel300m_revenido_302.json` | 300M — Revenido 302 °C | 250 °C/h até 302 °C | 120 min (duplo: repetir) | retirar e resfriar ao ar (80 °C) |
| `ti6al4v_alivio_tensoes.json` | Ti-6Al-4V — Alívio de tensões (595 °C) | 150 °C/h até 595 °C | 120 min | lento no forno/ar (100 °C) — **somente vácuo/argônio** |
| `ti6al4v_recozimento.json` | Ti-6Al-4V — Recozimento (705 °C) | 150 °C/h até 705 °C | 120 min | lento no forno (100 °C) — **somente vácuo/argônio** |

> ⚠️ **Segurança — ligas aeronáuticas**:
> - **Titânio (Ti-6Al-4V)**: acima de ~425–600 °C absorve oxigênio e nitrogênio do ar
>   (camada alfa frágil) e pode inflamar. Use **exclusivamente forno a vácuo ou com
>   atmosfera inerte limpa** (argônio); nunca execute estes perfis em forno a ar comum.
> - **Solubilização rápida**: os perfis de 17-4PH/15-5PH exigem retirada imediata ao fim
>   do patamar e resfriamento rápido até abaixo de 32 °C para formar martensita; deixar
>   resfriar lentamente no forno compromete o envelhecimento. Nos demais aços/superligas,
>   retire a peça ao fim do patamar e faça o *quench* conforme a seção.
> - **Inconel 718**: a descida 720 → 620 °C a ~50 °C/h é feita por rampa descendente de
>   setpoint; valide em bancada se o forno consegue segurar essa taxa. Use vácuo ou
>   atmosfera protetora para peças acabadas.
> - **Óleo de têmpera**: 300M exige óleo agitado; risco de incêndio e queimadura —
>   mantenha o óleo dentro da faixa de uso, longe de umidade e com extintor adequado.

### Ligas navais — cobre-níquel, bronzes, inox, aços HY, Monel e alumínio 5083

Perfis de ponto de partida para aplicações navais/marítimas baseados em ASTM B466/B171
(C70600/C71500), ASTM B21/B171 (C46400), ASTM B148/NAVSEA (C95800), ASTM B928/B209
(AA 5083), ASTM A240 (duplex 2205, superduplex 2507, 316L), NAVSEA
T9074-BD-GIB-010/0300 e MIL-S-16216/MIL-S-23008 (HY-80/HY-100), ASTM B164/B564
(Monel 400) e AMS 4676/ASTM B865 (Monel K-500). Confirme sempre a especificação da peça,
a seção crítica e o meio de resfriamento antes de executar; as densidades nominais
(2660, 8940, 8410, 7640, 7800, 8000, 7870, 8800 e 8440 kg/m³) já estão mapeadas no
painel Peça.

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `aa5083_recozimento.json` | AA 5083 — Recozimento pleno (O) | 150 °C/h até 345 °C | 60 min | natural até 60 °C (taxa não crítica) |
| `c70600_alivio_tensoes.json` | C70600 (CuNi 90/10) — Alívio de tensões (350 °C) | 150 °C/h até 350 °C | 60 min | retirar e resfriar ao ar (60 °C) |
| `c70600_recozimento.json` | C70600 (CuNi 90/10) — Recozimento (775 °C) | 150 °C/h até 775 °C | 60 min | retirar e resfriar rapidamente (água/ar forçado); forno aguarda 40 °C |
| `c71500_alivio_tensoes.json` | C71500 (CuNi 70/30) — Alívio de tensões (350 °C) | 150 °C/h até 350 °C | 60 min | retirar e resfriar ao ar (60 °C) |
| `c71500_recozimento.json` | C71500 (CuNi 70/30) — Recozimento (775 °C) | 150 °C/h até 775 °C | 60 min | retirar e resfriar rapidamente (água/ar forçado); forno aguarda 40 °C |
| `c46400_alivio_tensoes.json` | C46400 (Latão naval) — Alívio de tensões (450 °C) | 150 °C/h até 450 °C | 60 min | retirar e resfriar ao ar (60 °C) |
| `c95800_recozimento_estabilizacao.json` | C95800 (Bronze alumínio-níquel) — Recozimento de estabilização (675 °C, 6 h) | 150 °C/h até 675 °C | 360 min (6 h) | retirar e resfriar o mais rápido possível sem distorção (ar forçado/água) |
| `duplex2205_solubilizacao.json` | Duplex 2205 — Solubilização (1050 °C) | 150 °C/h até 1050 °C | 60 min | retirar e resfriar em água (forno aguarda 30 °C) |
| `superduplex2507_solubilizacao.json` | Superduplex 2507 — Solubilização (1080 °C) | 150 °C/h até 1080 °C | 60 min | retirar e resfriar em água agitada (forno aguarda 30 °C) |
| `ss316l_solubilizacao.json` | 316L — Solubilização (1060 °C) | 150 °C/h até 1060 °C | 60 min | retirar e resfriar em água (forno aguarda 30 °C) |
| `hy80_tempera_agua.json` | HY-80 — Têmpera (água) | 150 °C/h até 650 °C; 200 °C/h até 900 °C | 20 min + 60 min | retirar e mergulhar em água agitada (≤ 27 °C) |
| `hy80_revenido_650.json` | HY-80 — Revenido 650 °C | 250 °C/h até 650 °C | 60 min | retirar e resfriar ao ar (80 °C) |
| `hy100_tempera_agua.json` | HY-100 — Têmpera (água) | 150 °C/h até 650 °C; 200 °C/h até 900 °C | 20 min + 60 min | retirar e mergulhar em água agitada (≤ 27 °C) |
| `hy100_revenido_615.json` | HY-100 — Revenido 615 °C | 250 °C/h até 615 °C | 60 min | retirar e resfriar ao ar (80 °C) |
| `monel400_alivio_tensoes.json` | Monel 400 — Alívio de tensões (600 °C) | 150 °C/h até 600 °C | 60 min | retirar e resfriar ao ar (80 °C) |
| `monel400_recozimento.json` | Monel 400 — Recozimento (900 °C) | 150 °C/h até 900 °C | 60 min | retirar e resfriar rapidamente (água; ar em seções grossas) |
| `monelk500_solubilizacao.json` | Monel K-500 — Solubilização (1000 °C) | 150 °C/h até 1000 °C | 30 min | retirar e resfriar em água (forno aguarda 30 °C) |
| `monelk500_envelhecimento_595.json` | Monel K-500 — Envelhecimento 595 °C (16 h) | 150 °C/h até 595 °C | 960 min (16 h) | descida controlada a 12 °C/h até 480 °C e então retirar e resfriar ao ar |

> ⚠️ **Segurança — ligas navais**:
> - **Resfriamento em água**: solubilização de duplex/superduplex/316L, têmpera de
>   HY-80/HY-100, recozimento de cobre-níquel/Monel e têmpera de 17-4PH/15-5PH exigem
>   retirada imediata da peça ao fim do patamar e imersão em água (ou óleo, quando
>   indicado). Peça a 900–1100 °C e água geram vapor/explosão por vapor e risco grave de
>   queimadura: use EPI (luvas térmicas, protetor facial, avental), ferramentas secas,
>   recipiente metálico firme e área ventilada; nunca introduza peça úmida no forno.
> - **Cobre-níquel, latão naval e bronze**: aqueça em atmosfera neutra/levemente
>   redutora e **isenta de enxofre**, com a peça desengraxada. O C46400 deve ser aliviado
>   no extremo inferior da faixa 427–593 °C para não perder encruamento; o C95800 exige
>   675 °C por no mínimo 6 h e resfriamento o mais rápido possível sem distorcer/trincar.
> - **Duplex 2205 / superduplex 2507**: o resfriamento em água é obrigatório (ar/óleo não
>   são aceitos) para atravessar em segundos a faixa de precipitação de fase sigma
>   (~600–1000 °C); faixas típicas de solubilização 1020–1100 °C e 1040–1120 °C.
> - **316L**: retire e resfrie rapidamente para evitar sensitização (~425–850 °C) e faça
>   passivação/limpeza após o tratamento; o aço não endurece por têmpera.
> - **HY-80 / HY-100**: a têmpera em água agitada (≤ 27 °C) forma martensita frágil; o
>   revenido é **obrigatório** em seguida (HY-80 ≥ 643 °C em fundidos; HY-100 607–621 °C
>   conforme o produto). Nunca use a peça temperada sem revenir.
> - **Monel K-500**: só envelheça material previamente solubilizado a 1000 °C e resfriado
>   em água (≤ 30 min em temperatura para não crescer grão); o envelhecimento é 595 °C
>   por 16 h com descida controlada a 12 °C/h até 480 °C.
> - **AA 5083**: o recozimento pleno (345 °C) produz o tempero O e **não recupera** os
>   temperos marítimos H116/H321 — exposição prolongada acima de ~65 °C degrada a
>   resistência à corrosão intergranular.

---

## Documentação

- [`docs/arquitetura.md`](docs/arquitetura.md) — camadas, máquina de estados, PID,
  SSR, worker/UI, drivers de hardware, simulação e recuperação.
- [`docs/esquemas.md`](docs/esquemas.md) — schema JSON de perfil, CSV de telemetria,
  protocolo Modbus RTU e snapshot de sessão.
- [`docs/seguranca.md`](docs/seguranca.md) — matriz de falhas, corte físico
  independente, boas práticas elétricas e **roteiro de comissionamento em bancada**.
- [`docs/firmware.md`](docs/firmware.md) — núcleo C++ embarcado, pinagem dos LEDs/
  baliza/buzzer, protocolo Modbus do firmware e formato de perfil PRF.

## Licença

MIT — ver [`LICENSE`](LICENSE).

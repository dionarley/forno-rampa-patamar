# Recursos detalhados

Voltar ao [README](../README.md).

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
- **Modelos de tarefa JSON** (`core/task_template.py`): modelo reúne tarefa
  (ID/papéis), perfil, peça e preset/valores de escalonamento; biblioteca do
  usuário em `~/.local/share/forno-rampa-patamar/task_templates/` mais
  exemplos versionados em `templates/`, com aplicação revisada (diálogo de
  diferenças, problemas listados sem derrubar o restante) e salvamento do
  estado atual como modelo.
- **Rastreabilidade da tarefa** (`core/task_record.py`): ID do lote/peça +
  executante, revisor e supervisor (opcionais, com aviso quando ausentes),
  capturados manualmente na Preparação ou importados de JSON/metadata,
  persistidos no rascunho e carimbados no sidecar `.meta.json` do ciclo —
  e daí para a ficha de processo e o relatório de rampas (cabeçalho e
  assinaturas por papel), sem alterar o CSV de telemetria.
- **Workflow da tarefa em etapas** (`ui/workflow_stepper.py`): stepper
  Preparar → Conferir → Executar → Registrar com gates (peça/perfil válidos;
  Registrar só após `DONE`), barra Voltar/Continuar, ID livre da tarefa
  (lote/OS, amostra ou experimento) e rascunho local automático em
  `QSettings` (`workflow/step`, `workflow/task_id`) restaurado na abertura;
  durante o ciclo a etapa fica travada em Executar.
- **Time-proportioning para SSR zero-crossing** com janela configurável de 1–5 s e
  transporte de erro (duty médio de longo prazo fiel mesmo com período de amostragem
  grosseiro).
- **Geometria/massa da peça e escalonamento do perfil** (`WorkpieceSpec` +
  `ScalingPolicy`): cilindro sólido, tubo oco, bloco ou volume `custom`, com liga,
  densidade e massa calculada ou sobrescrita. Calcula seção crítica (mm → pol) e massa
  térmica relativa; ajusta patamar pelo encharque (`base + por_pol × seção`, com piso e
  teto, ou regra alternativa `soak_min_per_mm × espessura_mm` quando configurada),
  limita rampas/resfriamento por espessura e massa, adiciona atraso opcional de
  patamar, alerta quando a seção exige óleo aquecido/agitação e permite override
  explícito por segmento (`fixed` vs `geometry`). Na Visão geral, o toggle de
  escalonamento aplica a fórmula a **todos os segmentos nesta sessão** (sem
  alterar o JSON), com presets Padrão/Conservador/Rápido/Personalizado,
  slider de dimensão com prévia ao vivo, gráfico patamar×espessura, tabela de
  diffs e resumo de duração base→ajustada; no Editor, painel da política com
  preset e seletor Fixo/Geometria por segmento. Antes de iniciar, a UI mostra a prévia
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
    O encerramento é explícito (`telemetry_end`): desfecho do sidecar
    (`completed`/`completed_manual`/`aborted`/`fault`/`interrupted`) ou inferido
    do estado final, última amostra (timestamp, t, PV/SP/duty) e aviso de
    telemetria truncada quando o sidecar indica fim depois do último ponto do
    CSV; o relatório traz ainda **“O que ocorreu no ciclo”** (linha do tempo
    resumida), sem despejar a telemetria inteira nos registros.
  - **Gravação e erros** (`storage/report_store.py`): destino padrão
    `<pai do diretório de logs>/reports/` com nomes `ficha_processo_<slug>_<data>.ext`
    e `relatorio_rampas_<slug>_<data>.ext`; escrita atômica (temporário no mesmo
    diretório + `fsync` + `os.replace`). CSV ausente/vazio/Sem as 8 colunas ou sem
    amostras válidas (ex.: `elapsed_s` `nan`) mostra erro claro no rótulo de status e
    na barra de status, **sem diálogo modal e sem gravar arquivo**.
- **Lateral enxuta + painel direito em abas (IHM industrial)**: o painel esquerdo
  (~300–380 px) mantém sempre visíveis apenas o cartão compacto de **Conexão** (status
  e **Conectar/Desconectar**), o seletor de perfil e o bloco **Execução**, cujos
  botões mudam conforme o estado (em `IDLE`, **Iniciar**; em ciclo ativo,
  Pausar/Retomar, Avançar segmento, Concluir ciclo e Abortar; em `FAULT`, **Resetar
  falha**), além de uma nota contextual discreta com uma ação única que muda conforme
  o estado (desconectado, pré-voo de cementação pendente/completo, override manual,
  ciclo ativo, `DONE` ou `FAULT`). O hardware detalhado, teste de comunicação, teste
  de beep e sinalizadores físicos, PID/SSR, override manual e log/recuperação ficam na
  aba **Configuração**, sempre acessível pela barra de abas. A área principal é um
  **viewport** com abas: **Visão geral** (padrão), **Telemetria** (contextual, só
  aparece com backend conectado, ciclo ativo/falha ou histórico), **Editor de perfis**
  (habilitado apenas em `IDLE`/`DONE`) e **Configuração**. A Visão geral traz o
  pré-voo de cementação (visível apenas quando o perfil selecionado é de cementação),
  os cartões **Material** e **Processo** (descrição longa recolhida), o **preview da
  curva do ciclo** logo em seguida, o bloco **Peça e escalonamento** (campos básicos à
  vista, CAD integrado; atalhos de ligas, opções CAD, fórmula personalizável junto ao
  preset e overrides da peça (paredes/volume/densidade/massa), recolhidos por padrão) e as seções recolhidas **Escolher perfil e
  preparação** (método de seleção, recarregar/editar e seletor guiado), **Catálogo em
  árvore** e **Documentos do ciclo**. Ao iniciar ou retomar um ciclo a UI vai
  automaticamente para **Telemetria**, sem forçar troca de aba em `DONE`/`FAULT`; a
  Telemetria exibe leituras em estilo de instrumento (valores monoespaçados com PV/SP/
  Duty/erro coloridos) e o caminho do **log CSV ativo** com o status de espaço em
  disco (alerta destacado se livre < 200 MB ou < 2× o CSV estimado). As seções
  colapsáveis lembram o estado expandido/recolhido em `QSettings`. O tema visual
  (`ui/theme.py`) usa **IHM industrial escura** (fundo grafite, painéis com moldura
  aço, botões biselados, variantes `primary`/`start`/`danger`/`danger-soft`/`subtle`/
  `link`, campos e tabelas escuros, checkboxes/rádios próprios, setas SVG e gráficos
  QPainter coerentes) em toda a aplicação.
- **Materiais agrupados por família ampla e aplicação**: combo de liga editável
  preenchido dinamicamente com os materiais de todos os perfis e, quando exibidos
  em **Gerenciar perfis…**, com os materiais do catálogo sem perfil (antes em
  **Ocultos**), mais atalhos clicáveis para cada material visível, ambos
  **agrupados primeiro pela família ampla** — **Ferrosos**, **Não ferrosos** e
  **Outros / não metais** — e, dentro dela, por aplicação:
  ferrosos: aços carbono e liga (SAE 1020/1045/4140/4340/5160/52100, SAE 8620/8640 e
  16MnCr5), aços ferramenta (AISI D2/H13/O1 e aço rápido M2), aços especiais
  (Maraging 300), ferros fundidos (FC 250 e FCD 450), aços PH e 300M
  (15-5PH/17-4PH/300M), superligas (A286) e naval (316L, Duplex 2205, Superduplex
  2507, HY-80 e HY-100); não ferrosos: aeronáutica — alumínio (AA 2024/6061/7075),
  alumínio geral/extrusão (AA 6063), superligas (Inconel 718), titânio (Ti-6Al-4V),
  naval (AA 5083, C70600/C71500, C46400, C95800, Monel 400 e Monel K-500), cobre-
  berílio (C17200), magnésio (AZ31B/AZ91D) e zinco (Zamak 3); outros/não metais:
  vidros — alívio de tensões (`Vidro_SodaLime` e `Vidro_Borosilicato_3_3`, sem
  perfil de forno) e ligas personalizadas (**Outras ligas / personalizadas**). No
  combo os cabeçalhos de família e de grupo são itens desabilitados/não
  selecionáveis, e os mesmos títulos aparecem no painel de atalhos. Ao escolher um
  material conhecido, a densidade nominal é sugerida automaticamente e continua
  editável; o cartão **Material** exibe a família ampla e os avisos do catálogo.
- **Ganhos e segurança por carga**: perfis de ganho PID/SSR por faixa de massa/liga/
  geometria (`gain_profiles`, com padrões internos) e limites de sensor congelado/
  runaway proporcionais à massa/inércia da peça ativa.
- **Seleção de perfil por rádio**: na seção recolhível **Escolher perfil e preparação** (Visão geral), escolha o método
  **Todos** (catálogo completo), **Por material** (filtra pela liga da seção de peça) ou
  **Material + peça** (filtra pela liga, prioriza perfis com `workpiece`/escalonamento
  compatíveis com a geometria/tamanho informados e ativa o escalonamento pela peça ao
  carregar). O filtro reage à troca de liga/dimensões e o combo mostra as anotações de
  referência/escalonamento. O combo traz no topo a seção **— ★ Favoritos —** (cabeçalho
  não selecionável) e, quando há favoritos, **— Demais perfis —**; perfis ocultos ficam
  fora do combo, do seletor guiado e da árvore. Se o perfil atual for ocultado, a
  seleção passa ao primeiro visível; se todos estiverem ocultos, o combo informa
  **Nenhum perfil visível** e o seletor/árvore exibem **Gerenciar perfis…**.
- **Gerenciar perfis, favoritos e visibilidade**: botão **Gerenciar perfis…** (lateral,
  Visão geral e estado vazio do seletor/árvore; habilitado só em `IDLE`/`DONE`) abre
  uma janela com busca, filtros **Todos / Visíveis / Ocultos / Favoritos**, árvore
  `Família → Aplicação → Perfil` (colunas Perfil, Material, Origem e ★ Favorito) e
  caixas de seleção por perfil. Os **67 materiais do catálogo sem perfil** (65 ligas
  de alumínio e 2 vidros) também são listados, em **Ocultos** por padrão; marcá-los
  os exibe no combo **Liga** e nos atalhos da peça, e desmarcá-los os devolve a
  **Ocultos**. Desmarcar **apenas oculta** das superfícies principais (combo, seletor
  guiado e árvore para perfis; combo/atalhos para materiais; ramos vazios são podados
  e contagens recalculadas); arquivos em `profiles/` e `catalog.json` permanecem
  intactos e não há botão de exclusão. Favorito implica visível (favoritar reexibe;
  ocultar remove a estrela); **Marcar todos**, **Desmarcar todos** e **Restaurar
  padrão** atuam sobre o filtro/busca atual ou sobre tudo (restaurar mantém os
  materiais sem perfil em **Ocultos**), e **Aplicar** grava as preferências em
  `data_dir()/profile_list.json` (fora do repositório; JSON ausente/corrompido volta ao
  padrão). Chaves desconhecidas não removem arquivos. O editor continua carregando
  perfis ocultos; perfis salvos pelo editor ficam visíveis, e um perfil novo entra sem
  favorito.
- **Catálogo aberto e taxonomia navegável**: `data/alloys_open/catalog.json`
  (`schema_version = 1`, `catalog_version = 2026.12-open.9`) reúne 109 materiais
  classificados por família ampla `material_family` (`ferrous`, `nonferrous` ou
  `nonmetal`: 25 ferrosos, 82 não ferrosos e 2 vidros), sendo 107 ligas metálicas
  (65 delas apenas como referência, sem perfil próprio) e 2 vidros sem perfil,
  além de 88 entradas de perfil, 15 processos e 10 finalidades com proveniência
  explícita por material e/ou fonte (`source_name`, `standard_ref`, `license`,
  `nominal_density_kg_m3`, `typical_temp_range_c`, `notes`, `is_indicative`,
  `requires_user_validation`, `safety_warnings`), incluindo as fontes
  `livros-normas-metalurgia`, `aluminio-normas-oficiais` e
  `livros-normas-vidros-ceramicas` (livros, handbooks e normas). Todo o dataset é
  marcado como **indicativo** e requer validação do usuário em
  norma/certificado; não há acesso à rede em runtime.
  Perfis podem declarar metadados opcionais de processo (`cooling_medium`,
  `atmosphere`, `soak_rule_min_per_mm`), somente serializados quando presentes e
  resumidos no tooltip/detalhe da árvore e no seletor guiado. `core/catalog.py` valida
  estrutura, referências e cobertura dos perfis, resolve aliases atuais (`AA_2024`,
  `SAE_1020`, `SAE_4140`, `AISI_D2`, `AISI_H13`, `AISI_O1` etc.) e expõe
  `data_source_ref = data/alloys_open/catalog.json#<entry_id>`; `core/taxonomy.py`
  deriva a árvore de três níveis (`Processo/Tratamento → Finalidade/Aplicação →
  Liga/Perfil`) e as opções encadeadas do seletor guiado (`Finalidade → Processo →
  Liga → Perfil recomendado`), ocultando ramos sem perfis (ex.: austêmpera,
  homogeneização, indução/chama e criogenia), mantendo
  perfis personalizados em **Outros / não classificados**. Na **Visão geral**, o
  seletor guiado e a seção recolhível **Catálogo em árvore** permitem busca textual
  nos três níveis, duplo clique para carregar, atalhos de contexto (carregar, aplicar
  perfil + escalonamento, abrir no editor, usar liga) e **Aplicar ao perfil e
  escalonamento**; o estado da peça/hardware (`massa_kg`, `secao_critica_mm`,
  `T_max` do driver conectado, liga atual) sinaliza alertas/incompatibilidades
  (`t_max_hardware`, `liga_diferente`, `fora_faixa_tipica_liga` via `max_target_c`,
  `revenido_fragilizacao` em 250–350 °C no processo de têmpera e revenimento,
  `secao_exige_oleo`, `massa_fora_faixas_ganhos`, `massa_distante_referencia`) sem
  bloquear nem esconder a inspeção. O cartão de material mostra a família ampla,
  a aplicação, o badge de origem/licença junto à densidade nominal e os avisos de
  segurança/validação; o seletor guiado e a árvore também exibem a família nos
  itens/tooltips. Vidros e as 65 ligas de alumínio sem perfil ficam fora do seletor
  guiado/árvore (não há perfis) e em **Ocultos** no gerenciador; quando exibidos pelo
  gerenciador, entram no combo **Liga** e nos atalhos da peça com densidade nominal,
  proveniência e avisos explícitos. Os 67 materiais sem perfil exibem **Nenhum perfil
  cadastrado** no cartão e **Sem perfil cadastrado** no tooltip do atalho, e podem
  originar um perfil local pelo editor ou por **Criar novo perfil para o material**.
  O schema do dataset fica em
  `data/alloys_open/schema.json` e a validação de integridade roda em
  `tests/test_catalog_taxonomy.py` (`validate_catalog_dataset()`).
- **Editor de perfis sob demanda** em tabela editável (`nome`, `temp_alvo_c`,
  `taxa_rampa_c_h`, `patamar_min`, atraso de patamar, ajuste `fixed`/`geometry`,
  `resfriamento_controlado`, taxa e temperatura final de resfriamento), com validação,
  prévia da curva teórica, importação/exportação JSON e repositório em `profiles/`.
  É **ciente do catálogo aberto**: o campo **Material** vira combo editável com os 109
  materiais agrupados por família/aplicação (aceita nome personalizado), mostra o bloco
  de metadados/proveniência/avisos do material e lista os **Perfis existentes** para o
  material (incluindo ocultos) com **Carregar perfil existente** e **Criar novo perfil
  para este material**. O novo perfil abre em branco (sem segmentos, sem temperatura
  máxima preenchida e sem valores 500/300/30 em linhas novas), mantendo apenas a
  identidade do material; vidros recebem aviso explícito de que o catálogo não define
  perfil nem sugere temperaturas/taxas. Salvar registra o arquivo local (visível e sem
  favorito para chave nova; chave existente volta a ficar visível preservando favorito)
  sem alterar `catalog.json`.
  Abre pelo botão **Editor de perfis** no viewport (ou **Editar no editor** na seção
  Escolher perfil e preparação da Visão geral), habilitado apenas em `IDLE`/`DONE`; em ciclo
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
    `schema_version = 1`), incluindo blocos opcionais `workpiece`, `scaling_policy`
    (`soak_min_per_mm` opcional, padrão `0` usa a regra histórica em min/in),
    `gain_profiles` e os metadados opcionais do catálogo/processo (`taxonomy_path`,
    `catalog_version`, `data_source_ref`, `cooling_medium`, `atmosphere`,
    `soak_rule_min_per_mm`, só gravados quando presentes);
  - arquivo lateral `<stem>.meta.json` por CSV registrando os metadados iniciais de cada
    ciclo (geometria/massa, seção crítica, diffs de escalonamento e ganhos/limites
    efetivos), a rastreabilidade do perfil (`profile_id`, `source_ref`,
    `catalog_version`, `taxonomy_path` no ciclo e ecoados no cabeçalho da sessão) e o
    encerramento do ciclo (`finished_at`, `outcome`, `final_state`,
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

Veja também: [Uso e estrutura](uso.md) · [Perfis incluídos](perfis.md) · [Referências](referencias.md) · [Segurança](seguranca.md) · [Arquitetura](arquitetura.md).

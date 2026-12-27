# Uso, instalação e estrutura do repositório

Voltar ao [README](../README.md).

## Tour visual e capturas de tela

As imagens abaixo estão em [`img/`](img/) e foram capturadas da aplicação real em
modo offscreen, com o simulador embutido, perfis do repositório e diretório de logs
temporário. Elas servem como mapa da interface; o passo a passo de cada fluxo está
nas seções seguintes.

### Workflow da tarefa (passo a passo)

No topo da área principal, o **stepper do workflow** organiza o trabalho em
**1 Preparar → 2 Conferir → 3 Executar → 4 Registrar**, com barra
**Voltar/Continuar** na base: Preparar cobre liga/geometria/perfil e o campo
**ID da tarefa** (lote/OS, amostra ou experimento — opcional, mesmo workflow
para operação industrial, laboratório e pesquisa); Conferir reúne curva,
escalonamento e alertas; Executar leva à telemetria (durante o ciclo as
demais etapas travam); Registrar abre **Documentos do ciclo** após o `DONE`.
Avanços são validados (peça/perfil válidos; Registrar só após concluir) e o
rascunho (etapa + ID) é salvo localmente e restaurado ao reabrir — em
`Nova tarefa` ele é limpo. As abas Visão geral/Telemetria/Editor/Configuração
continuam acessíveis pelos botões superiores.

**Modelos de tarefa (repetir sem redigitar):** em **Peça e escalonamento**,
o seletor **Modelo de tarefa** reúne modelos do usuário
(`~/.local/share/forno-rampa-patamar/task_templates/`, fora do Git) e
exemplos versionados em `templates/` (perfil + peça + preset de
escalonamento + ID/papéis). **Aplicar modelo** mostra as diferenças para
revisão antes de montar a tarefa — depois é só trocar o ID do lote e
conferir; **Salvar como modelo…** grava o estado atual como novo modelo e
**Excluir** remove só modelos do usuário.

**Identificação e responsáveis (rastreabilidade):** em **Peça e
escalonamento**, além do ID da tarefa (lote/peça/OS/amostra), informe
**Executante**, **Revisor** (pode ser o próprio executante — botão
**Usar executante**) e **Supervisor**, ou clique em **Importar…** para
preencher a partir de um JSON de tarefa/metadata (campos já digitados são
preservados). Tudo é **opcional com aviso** (chip âmbar quando falta —
nada bloqueia o Iniciar). O registro é carimbado nos metadados do ciclo
(sidecar `.meta.json`, sem mudar o CSV) e aparece na ficha de processo e no
relatório de rampas, com assinaturas por papel; a telemetria mostra um chip
com ID/executante ao vivo.

### 1. Visão geral ao conectar o simulador

![Visão geral com cartões de material e processo, controles de execução e preview do ciclo](img/01-visao-geral.png)

A interface usa tema escuro de **IHM industrial** (fundo grafite, painéis com moldura
metálica, leituras numéricas monoespaçadas e cores de estado). Use a coluna esquerda
para **Conectar**, escolher o **Perfil de tratamento** e operar a execução: os botões
do bloco **Execução** aparecem conforme o estado (em `IDLE`, só **Iniciar**; em ciclo
ativo, Pausar/Retomar, Avançar segmento, Concluir ciclo e Abortar; em `FAULT`,
**Resetar falha**). Logo abaixo fica uma nota contextual discreta que resume o próximo
passo. Na área principal, os cartões **Material** e **Processo** (com a descrição
longa recolhida) vêm seguidos do preview teórico da curva e do bloco **Peça e
escalonamento** (geometria, massa e CAD). As seções **Escolher perfil e preparação**,
**Catálogo em árvore** e **Documentos do ciclo** ficam recolhidas por padrão.

### 2. Seletor guiado pelo catálogo aberto

![Seletor guiado com quatro etapas e origem do perfil na Visão geral](img/07-catalogo-seletor-guiado.png)

Na seção recolhível **Escolher perfil e preparação**, o seletor guiado percorre
**1. Finalidade → 2. Processo → 3. Liga → 4. Perfil recomendado**. Escolher uma liga atualiza o cartão de material e
as compatibilidades com a peça atual; **Aplicar ao perfil e escalonamento** carrega o
perfil, seleciona a liga e ativa o escalonamento. A linha de origem mostra fonte,
norma de referência, licença e versão do catálogo; o aviso em amarelo indica
incompatibilidades (aqui, seção crítica que pede óleo aquecido/agitado) sem bloquear a
operação. Dados do catálogo são **indicativos** e exigem validação do usuário.

Use **Gerenciar perfis…** (na lateral, na Visão geral ou no aviso de perfis
ocultos) para escolher quais perfis aparecem no combo principal, no seletor guiado
e no catálogo em árvore. A janela agrupa os perfis por família e aplicação e oferece
busca e filtros **Todos / Visíveis / Ocultos / Favoritos**; marque **★ Favorito**
para fixar um perfil na seção **— ★ Favoritos —** no topo do combo. Desmarcar a
visibilidade apenas **oculta** o perfil da interface: nenhum arquivo é apagado,
a janela não tem botão de exclusão e o editor continua podendo carregá-lo. Favoritar
um perfil oculto o torna visível; ocultar um favorito remove a estrela. Os 67
materiais do catálogo sem perfil de forno (65 ligas de alumínio e 2 vidros) também
aparecem nessa janela, em **Ocultos** por padrão; marcar **Na lista principal** os
exibe no combo **Liga** e nos atalhos da peça, e desmarcar os devolve a **Ocultos**.
As escolhas ficam em `~/.local/share/forno-rampa-patamar/profile_list.json` (fora do
repositório), e **Restaurar padrão** volta a mostrar todos os perfis sem favoritos,
mantendo os materiais sem perfil em **Ocultos**. Perfis novos salvos pelo editor
entram visíveis e sem favorito.

Na **Peça e escalonamento**, o combo **Liga** e os atalhos listam por padrão os
materiais do catálogo que têm perfil de forno (42 materiais) mais ligas
personalizadas. Os 67 materiais sem perfil (as 65 ligas de alumínio e os 2 vidros)
só entram no combo/atalhos quando são exibidos em **Gerenciar perfis…** (de **Ocultos**
para **Na lista principal**). Ao exibir e escolher um material sem perfil, o cartão
**Material** mostra família, aplicação, densidade nominal, proveniência e avisos de
segurança, com **Nenhum perfil cadastrado**; o tooltip do atalho também indica
**Sem perfil cadastrado**. Para criar uma receita local para essa liga use **Criar novo
perfil para o material** (Visão geral) ou o editor de perfis — nada é inventado nem
gravado em `catalog.json`.

### 3. Catálogo em árvore e busca

![Catálogo em árvore filtrado por 'Têmpera 4140', com ramo expandido e detalhe do perfil](img/08-catalogo-arvore.png)

Abra **Catálogo em árvore** para navegar em `Processo → Finalidade → Liga/Perfil`.
A busca filtra os três níveis (aqui, `Têmpera 4140` mostra 3 de 88 perfis) sem alterar
o perfil selecionado. Duplo clique carrega o perfil; o botão direito abre atalhos para
aplicar com escalonamento, abrir no editor ou usar a liga. A coluna **Peça** e a
linha de detalhe sinalizam compatibilidade, origem e metadados de processo.

### 4. Avisos de ligas especiais

![Seletor guiado no caminho C17200 (Cu-Be) com aviso de berílio e proveniência](img/09-catalogo-cube.png)

Ligas com riscos específicos exibem avisos no cartão de material e no seletor — por
exemplo, a poeira e os fumos de **berílio** do C17200 (Cu-Be) exigem exaustão/filtro
absoluto, EPI e validação do procedimento. O mesmo vale para aços de cementação,
nitretação gasosa (amônia) e PWHT; consulte [`seguranca.md`](seguranca.md).

### 5. Cementação em caixa (pré-voo contextual)

![Pré-voo de cementação em caixa no topo da Visão geral, com checklist obrigatório](img/02-cementacao.png)

O painel de pré-voo aparece apenas quando o perfil selecionado é de cementação. Marque
todo o checklist físico (vedação, folga de expansão, termopar e corte físico
independente) e confirme a vedação; sem isso o início fica bloqueado. O painel também
mostra duração total, estimativa indicativa de camada, espaço em disco e status ao
vivo do patamar.

### 6. Telemetria ao vivo

![Aba Telemetria com PV, SP, duty, gráfico e log CSV ativo](img/05-telemetria.png)

Durante o ciclo, a aba **Telemetria** mostra PV, SP, erro, duty, estado e tempo
restante, além do gráfico de temperatura e duty (zoom, arrasto e duplo clique para
recentralizar). O rodapé indica o CSV ativo, espaço livre e política de rotação.
O progresso do ciclo e o rótulo **Telemetria gravando/encerrada** dizem onde a
gravação parou: no `DONE`, na falha, no abortado ou concluído manualmente, o
rótulo registra **desfecho, horário e última amostra** (t, PV/SP/duty), e o
gráfico ganha o marcador **FIM** no ponto final. O CSV guarda a telemetria
bruta; os registros do ciclo (ficha, relatório e metadados) guardam só o
resumo do que ocorreu — eventos por segmento, extremos, falhas e o
encerramento —, não a série inteira.

### 7. Editor de perfis

![Editor de perfis com tabela de segmentos, validação e prévia da curva](img/04-editor-perfis.png)

Use **Editor de perfis** para editar nome, material, temperatura máxima, unidade das
taxas e segmentos (alvo, rampa, patamar, resfriamento, ajuste e atraso). Os botões
permitem adicionar/remover/reordenar segmentos, validar, abrir a prévia da curva,
salvar no repositório e importar/exportar JSON.

O campo **Material** é um combo editável com os **109 materiais** do catálogo aberto,
agrupados por família (Ferrosos, Não ferrosos, Outros / não metais) e aplicação; também
aceita um nome personalizado. Ao escolher um material, o bloco **Material do catálogo
aberto** mostra família, aplicação, densidade nominal, faixa típica, proveniência
(origem, licença, fonte e referência em tooltip) e avisos de segurança/validação. Para
materiais com perfis cadastrados, selecione o perfil em **Perfis existentes** e use
**Carregar perfil existente** (inclusive perfis ocultos). Para materiais sem perfil
(65 ligas de alumínio e os 2 vidros) ou para criar outra receita, use **Criar novo
perfil para este material**: o editor abre em branco, apenas com a identidade do
material, sem sugerir temperaturas, taxas ou patamares — em especial para vidros, o
catálogo não define perfil. Ao salvar, o perfil vira um arquivo local em `profiles/`
(ex.: junto da instalação local em `~/Documentos/forno-rampa-patamar/profiles/`) e
aparece visível e sem favorito; `catalog.json` não é alterado. **Criar novo perfil para
o material** na Visão geral abre o mesmo editor em branco com a liga selecionada.

### 8. Configuração de bancada

![Aba Configuração com conexão/hardware, PID e SSR, override manual e log CSV](img/03-configuracao.png)

Na aba **Configuração** ficam a conexão detalhada, o teste de comunicação, os
sinalizadores físicos, **PID e janela SSR**, o override manual de duty (somente em
`IDLE`) e o diretório de logs/recuperação. Conectar/Desconectar continua sempre no
painel esquerdo.

### 9. Teste de beep e sinalizadores físicos

![Diálogo de bancada para testar beep, LEDs, baliza e buzzer](img/06-bancada-sinalizadores.png)

O diálogo de bancada testa os padrões de falha, aviso, conclusão e sequência
automática, além de silenciar o buzzer e desligar os sinalizadores. Use-o antes de
montar ou operar o forno real; a sinalização do PC é complementar e não substitui o
corte físico independente nem sirene/baliza certificadas.

## Estrutura do repositório

```text
forno-rampa-patamar/
├── forno_app/
│   ├── core/                  # sem Qt: regras de controle e segurança
│   │   ├── geometry.py        # WorkpieceSpec: massa, seção crítica, famílias amplas e densidades
│   │   ├── signaling.py       # LEDs/baliza/buzzer por prioridade (puro, sem Qt/hardware)
│   │   ├── profile.py         # Profile/Segment, validação, JSON (v2 + legado v1), preview_curve
│   │   ├── catalog.py         # catálogo aberto versionado, proveniência, famílias, aliases e validação
│   │   ├── taxonomy.py        # árvore de 3 níveis, opções guiadas e compatibilidade da peça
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
│   │   ├── profile_list.py    # preferências de visibilidade/favoritos (fora do repo)
│   │   └── state_store.py     # snapshot de sessão + detecção de interrupção
│   └── ui/                    # PySide6
│       ├── app.py             # main() / ponto de entrada
│       ├── main_window.py     # janela principal, telemetria, controles
│       ├── profile_editor.py  # editor de perfis + prévia da curva
│       ├── profile_manager.py # janela de favoritos/visibilidade (sem exclusão)
│       ├── catalog_widgets.py # seletor guiado (4 etapas) e árvore navegável do catálogo
│       ├── plot.py            # gráfico ao vivo em QPainter (zoom/pan/marcadores)
│       ├── cad_preview.py     # prévia 2D de contornos CAD em QPainter
│       ├── cad_worker.py      # QThread de leitura/inspeção CAD
│       ├── collapsible.py     # seções colapsáveis dos painéis laterais
│       ├── signal_leds.py     # widget dos 3 LEDs lógicos (verde/laranja/vermelho)
│       ├── signal_bench.py    # diálogo de teste de beep + sinalizadores físicos
│       └── worker.py          # QThread de controle, fila thread-safe, sinais Qt
├── profiles/                  # 88 perfis prontos (aços, ferros fundidos, alumínio, Mg, Zn, ligas aero/navais, Cu-Be, cementação/PWHT)
├── data/
│   └── alloys_open/           # catálogo aberto indicativo (catalog.json, schema.json, README)
├── tests/                     # unittest da stdlib + smoke test Qt offscreen (pytest-compatível)
├── docs/
│   ├── img/                   # capturas de tela reais da UI (PNG)
│   ├── arquitetura.md         # camadas, máquina de estados, controle, worker
│   ├── esquemas.md            # JSON de perfil, CSV, Modbus, snapshot
│   ├── seguranca.md           # falhas, corte físico independente, comissionamento
│   ├── firmware.md            # camada embarcada C++ e formato PRF
│   ├── recursos.md            # recursos detalhados e limitações
│   ├── perfis.md              # catálogo comentado dos 88 perfis incluídos
│   ├── referencias.md         # livros, normas consultados e limitações
│   ├── catalogo-mestre.md     # lista mestra de materiais e processos
│   └── uso.md                 # instalação, ícone, fluxo de uso, CAD, testes
├── firmware/
│   ├── lib/nucleo/            # núcleo C++ embarcado (complementar)
│   └── platformio.ini         # esqueleto de projeto PlatformIO (ESP32)
├── requirements.txt
├── pyproject.toml             # empacotamento e scripts forno-app / forno-sim
├── uv.lock
├── README.md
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

1. **Conexão**: na aba **Configuração** (ou no cartão compacto de conexão da lateral
   esquerda, para conectar/desconectar direto) escolha a **família** (`Simulação / bancada`,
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
   recolhível **Escolher perfil e preparação** da **Visão geral**; a Visão geral
   atualiza os cartões **Material** e **Processo** (etapas e descrição/norma recolhida)
   e o preview da curva logo em seguida. Para editar, abra **Editor de perfis**
   (valide e veja a **Prévia da curva**) ou importe/exporte JSON; use **Visão geral**
   para voltar. No bloco **Peça e escalonamento** (Visão geral) informe
   liga/geometria/dimensões
   (ou use o `workpiece` do JSON) ou clique em **Importar CAD (STEP/STL/DXF/SVG)** para
   calcular volume, área superficial, bbox, S/V, massa e seção crítica (unidade de
   entrada, extrusão 2D e demais opções no subgrupo recolhível **Opções CAD**; o
   indicador mostra **calculado via CAD** ou **override manual**; use **Remover CAD**
   para desfazer uma importação). O material pode ser escolhido no combo ou nos
   atalhos, ambos agrupados primeiro por família ampla (**Ferrosos**, **Não
   ferrosos**, **Outros / não metais**) e depois por aplicação; paredes, volume,
   densidade e massa/seção (overrides) ficam em **Peça — paredes, volume e
   overrides**, enquanto a fórmula de escalonamento fica só em
   **Personalizar fórmula** junto ao preset (min/mm > 0 desabilita o min/pol,
   sem conflito). O
   cartão **Material** mostra a família e os avisos do catálogo; os dois vidros
   cadastrados aparecem em **Outros / não metais** com densidade nominal indicativa
   e avisos de fragilidade/choque térmico, mas **sem perfil de forno** (não são
   receitas de annealing). Ative **Escalonar perfil pela geometria/massa**:
   nesta sessão o ajuste vale para **todos os segmentos** (sem alterar o JSON
   do perfil) e nunca acelera a rampa além da taxa do perfil nem reduz o
   patamar-base. Use o **preset** (Padrão/Conservador/Rápido; editar a fórmula
   em **Personalizar fórmula** volta a Personalizado), arraste o slider **Dimensão
   (prévia)** e confira o resumo, a tabela de ajustes, o gráfico
   patamar×espessura e os segmentos **● AJUSTADO** em **Prévia detalhada do
   escalonamento**. Os campos mudam conforme a geometria (diâmetro interno
   só no tubo, largura/altura só no bloco, volume só no custom) e os rótulos
   ao lado de massa/espessura mostram o valor automático (edite > 0 só para
   sobrescrever). No **Editor de perfis**, o grupo **Escalonamento pela
   geometria/massa** grava preset/política no JSON e a coluna **Ajuste** é um
   seletor Fixo/Geometria (com botão para marcar todos como Geometria).
   Para escolher pelo catálogo aberto, use o **seletor guiado** em **Escolher perfil
   e preparação** (`Finalidade → Processo → Liga → Perfil recomendado`) e o botão
   **Aplicar ao perfil e escalonamento** (que também seleciona a liga e ativa o
   escalonamento), ou a seção recolhível **Catálogo em árvore** na **Visão geral**:
   a busca filtra os três níveis (`Processo → Finalidade → Liga/Perfil`), o duplo
   clique carrega o perfil e o botão direito oferece carregar, aplicar com
   escalonamento, abrir no editor e usar a liga pelo atalho. Alertas de
   compatibilidade com a peça/hardware (`T_max`, liga, seção crítica, massa) são
   apenas sinalizados e não escondem perfis. O cartão de material exibe o badge de
   origem/licença e avisos de segurança do dataset; os valores numéricos do catálogo
   são **indicativos** e requerem validação em norma/fabricante.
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
cancelamento e erros sem gravar nem abrir diálogo modal). `tests/test_catalog_taxonomy.py`
e `tests/test_catalog_ui.py` cobrem o catálogo aberto, a classificação por família
ampla (ferrosos, não ferrosos e não metais), os vidros sem perfil e seu
comportamento na UI, a taxonomia em três níveis, o seletor guiado, os metadados
opcionais de processo, a compatibilidade por `max_target_c`/`revenido_fragilizacao`
e a seleção guiada/tree na UI.


---

Voltar ao [README](../README.md).

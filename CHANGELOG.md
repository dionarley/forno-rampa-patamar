# Changelog

## [Unreleased]

- **Encerramento explícito da telemetria**: o fim do ciclo agora diz onde a
  telemetria parou — relatório com `telemetry_end` (desfecho do sidecar ou
  inferido do estado final, última amostra com t/PV/SP/duty, aviso de
  telemetria truncada quando CSV e metadados divergem) e seção “O que ocorreu
  no ciclo”; telemetria com rótulo gravando/encerrada (concluído, falha ou
  abortado) e marcador **FIM** no gráfico. Os registros guardam o resumo do
  que ocorreu, não a telemetria inteira (o CSV bruto continua a fonte).
- **Modelos de tarefa JSON**: tarefa completa reutilizável (ID/papéis,
  perfil, peça e preset de escalonamento) em arquivo — biblioteca do
  usuário (`~/.local/share/forno-rampa-patamar/task_templates/`) mais
  exemplos versionados em `templates/`; aplicar mostra as diferenças para
  revisão antes de montar a tarefa, e o estado atual pode ser salvo como
  novo modelo. Repetir um trabalho passa a ser revisar, não redigitar.

## [0.9.7] — 2026-12-27

- **Rastreabilidade, Processo/Ficha/Relatório profissionais e Telemetria**:
  registro único da tarefa (`TaskRecord`: ID do lote/peça + executante,
  revisor e supervisor, opcionais com aviso) capturado na Preparação ou
  importado de JSON/metadata e carimbado no sidecar do ciclo, na ficha
  (cabeçalho, assinaturas por papel, rodapé de impressão) e no relatório
  (veredito, KPIs, gráfico SVG PV×SP×Duty, barras real×planejado, detalhes
  recolhíveis); cartão Processo estruturado com callouts; telemetria com
  PV em destaque, chip da tarefa, progresso do ciclo, toggles de série,
  Ao vivo/Recentrar explícitos e probe sob o cursor no gráfico.
- **Workflow da tarefa em etapas**: stepper Preparar → Conferir → Executar →
  Registrar sobre as views atuais (sem lógica nova de motor), com gates
  (peça/perfil válidos; Registrar só após `DONE`; travado em Executar durante
  o ciclo), barra Voltar/Continuar, campo **ID da tarefa** (lote/OS,
  amostra ou experimento — o mesmo fluxo para indústria, laboratório e
  pesquisa) e rascunho local automático (`QSettings`) restaurado na abertura.
- **Escalonamento mais intuitivo e dinâmico**: na Visão geral, o toggle
  **Escalonar perfil pela geometria/massa** agora vale para **todos os
  segmentos nesta sessão** (sem alterar o JSON), com presets
  Padrão/Conservador/Rápido/Personalizado, resumo de duração base→ajustada,
  slider de dimensão com prévia ao vivo, gráfico patamar×espessura, tabela
  de ajustes e campos conforme a geometria (valores automáticos de
  massa/seção explícitos); fórmula personalizável (min/mm, tetos de
  rampa/resfriamento) só junto ao preset — min/mm > 0 desabilita min/pol — e
  “Parâmetros avançados” renomeado para overrides da peça, sem duplicar a
  política. No Editor, grupo **Escalonamento pela geometria/massa**
  grava a política no JSON e a coluna de ajuste vira seletor Fixo/Geometria
  (com “marcar todos”). Núcleo: `scaling_preset_policy()`/
  `detect_scaling_preset()` e `scale_profile_all_segments()` em
  `profile_scaler.py` (schema dos perfis inalterado), com testes novos.
- **Revisão bibliográfica de alumínio (catálogo `2026.12-open.9`)**: com os
  novos PDFs em `~/Downloads`, `docs/referencias.md` passa a citar o
  **Handbook of Aluminum Vol. 7** (Totten/MacKenzie, 2003, cap. 19), o
  **ASM Handbook Vol. 3 — Alloy Phase Diagrams** (1992, uso qualitativo de
  fases) e, como consulta periférica sem valores incorporados, ASM Vol.
  13A/15/19 e o *Aluminum Electrical Conductor Handbook*; Vol. 14A
  (truncado) e Vol. 7 — Powder Metallurgy (só imagens) registrados como não
  utilizados. Os 9 perfis de AA 2024/5083/6061/6063/7075 e as notas dos
  materiais/entradas correspondentes foram conferidos no Vol. 7 (Tabelas
  7–10/12/22) e no ASM Specialty Handbook: Aluminum (Tabelas 1–4):
  **nenhum alvo, patamar ou teto foi alterado**; as descrições passam a
  explicitar nominais/faixas por forma de produto (p. ex., envelhecimento
  do 2024/6061) mantendo `is_indicative`/`requires_user_validation`. As 65
  ligas sem perfil seguem sem perfil e sem valores térmicos.

## [0.9.2] — 2026-12-26

- **Materiais sem perfil em Ocultos**: os 67 materiais do catálogo aberto sem perfil
  de forno (**65 ligas de alumínio** e **2 vidros**) agora aparecem em **Gerenciar
  perfis…** no filtro **Ocultos**, ocultos por padrão; marcar **Na lista principal**
  os exibe no combo **Liga** e nos atalhos por família/aplicação da Visão geral (e
  desmarcar os devolve a **Ocultos**). Com eles visíveis, selecionar um material sem
  perfil atualiza densidade nominal, massa, família/aplicação, proveniência e avisos
  no cartão **Material**, mostrando **Nenhum perfil cadastrado**; o atalho indica
  **Sem perfil cadastrado** no tooltip e **Criar novo perfil para o material** abre o
  editor em branco com a identidade da liga. As preferências ganham
  `visible_overrides` (`material:<id>`) para persistir os materiais exibidos sem
  alterar o padrão de perfis visíveis; **Restaurar padrão** mantém os materiais sem
  perfil em **Ocultos**. Testes novos/ajustados em `tests/test_profile_visibility.py`
  e `tests/test_ui_smoke.py` (ocultos por padrão, filtro Ocultos, exibir/ocultar e
  persistência, fluxo AA_7050 → perfil em branco); `docs/uso.md`, `docs/recursos.md`
  e `docs/arquitetura.md` atualizados.
- **Gerenciar perfis…**: nova janela (`ui/profile_manager.py`) com busca, filtros
  Todos/Visíveis/Ocultos/Favoritos, árvore Família → Aplicação → Perfil e colunas
  Perfil/Material/Origem/★ Favorito para marcar visibilidade e favoritos, além de
  Marcar todos, Desmarcar todos, Restaurar padrão e Aplicar/Cancelar. **Ocultar não
  exclui**: nenhum botão de exclusão, arquivos em `profiles/` e `catalog.json`
  permanecem intactos. Preferências (`hidden`, `favorites` e `visible_overrides` para
  materiais sem perfil) persistem em
  `data_dir()/profile_list.json` (fora do repositório, fora do catálogo) via
  `storage/profile_list.py` com escrita atômica e reset seguro para JSON
  ausente/corrompido/versão desconhecida; favorito implica visível, ocultar remove a
  estrela e chaves desconhecidas não apagam arquivos. O combo principal ganha a seção
  **— ★ Favoritos —** no topo (seguida de **— Demais perfis —**) e estado vazio com
  **Nenhum perfil visível**; seletor guiado e árvore filtram perfis ocultos em
  `taxonomy.py` (`guided_options`/`build_taxonomy_tree`) e `catalog_widgets.py`,
  podam ramos vazios, recalculam contagens/busca e oferecem **Gerenciar perfis…** no
  estado vazio. Ocultar o perfil atual escolhe o primeiro visível; árvore/atalhos não
  ativam perfis ocultos; botões de gerenciamento/novo perfil só ficam habilitados em
  `IDLE`/`DONE`.
- **Editor de perfis ciente do catálogo aberto**: combo editável de **Material** com
  os 109 materiais agrupados por família/aplicação (e fallback para nome
  personalizado), bloco de família/aplicação/densidade/faixa típica, proveniência
  (origem/licença/fonte/referência) e avisos de segurança/validação; lista de perfis
  existentes do material (inclusive ocultos) com **Carregar perfil existente** e
  **Criar novo perfil para este material**. Criar perfil abre o editor em branco
  apenas com a identidade do material (0 segmentos, nome vazio, temperatura máxima
  `—`, linhas novas sem 500/300/30); vidros/não metálicos mantêm aviso explícito de que
  o catálogo não sugere temperaturas, taxas nem patamares. Salvar gera arquivo local
  sem alterar `catalog.json`: chave nova fica visível e sem favorito (perfil existente
  salvo volta a ficar visível preservando favorito). Botão **Criar novo perfil para o
  material** na Visão geral reutiliza a liga selecionada. Testes novos em
  `tests/test_profile_visibility.py`; `tests/test_catalog_ui.py` e
  `tests/test_ui_smoke.py` isolam `XDG_DATA_HOME`; `docs/uso.md`,
  `docs/recursos.md`, `docs/arquitetura.md` e este changelog atualizados.
- Classificação ampla de materiais em **ferrosos**, **não ferrosos** e **outros /
  não metais** (`material_family` em `data/alloys_open/catalog.json`,
  `schema.json`, `MaterialEntry`/`OpenCatalog` e `geometry.py`), refletida em
  primeiro nível no combo de material, nos atalhos da peça, no seletor guiado, na
  árvore e no cartão **Material** (com a família também nos tooltips/badges). Os
  107 materiais anteriores foram mapeados (25 ferrosos, 82 não ferrosos; A286 é
  ferroso e Inconel 718 não ferroso) e materiais personalizados/desconhecidos
  ficam em **Outros / não metais**.
- Catálogo `2026.12-open.8` (109 materiais, 88 perfis, 15 processos e 10
  finalidades): acrescenta os vidros **soda-lima (float)** e **borossilicato 3.3**
  como referência indicativa de alívio de tensões (fonte
  `livros-normas-vidros-ceramicas`: ASM Engineered Materials Handbook Vol. 4,
  ASTM C336/C598, ISO 7884-4/7884-7 e ISO 3585), com densidade nominal e região
  típica de annealing/strain apenas indicativas e avisos explícitos de
  fragilidade/choque térmico. **Nenhum perfil de forno foi criado para vidros**:
  eles não entram no seletor guiado/árvore, mas podem ser escolhidos como
  material da peça no combo/atalhos para densidade e massa, com aviso de que não
  há receita cadastrada.
- Documentação e testes atualizados: `docs/catalogo-mestre.md`,
  `docs/referencias.md`, `docs/recursos.md`, `docs/arquitetura.md`,
  `docs/uso.md`, `docs/seguranca.md`, `docs/esquemas.md`, `README.md`,
  `data/alloys_open/README.md`, `tests/test_catalog_taxonomy.py`,
  `tests/test_profile_state.py`, `tests/test_catalog_ui.py` e
  `tests/test_ui_smoke.py`.

## [0.9.0] — 2026-12-26

- Reformulação visual e estrutural da UI com **tema escuro de IHM industrial**
  (`forno_app/ui/theme.py`): fundo grafite, painéis com moldura metálica, botões
  biselados com variantes `primary`/`start`/`danger`/`danger-soft`/`subtle`/`link`,
  campos/tabelas escuros, checkboxes/rádios próprios em SVG, leituras numéricas
  monoespaçadas na telemetria (PV/SP/Duty/erro/estado coloridos) e gráficos
  `QPainter` (`plot.py`, `profile_editor.py`, `cad_preview.py`) coerentes com o tema.
  A lateral esquerda perdeu o botão **Configurar** duplicado; os botões de execução
  ficam contextuais ao estado (em `IDLE`, só **Iniciar**; em ciclo ativo, Pausar/
  Retomar, Avançar, Concluir e Abortar; em `FAULT`, Resetar falha) e o antigo cartão
  **Próximo passo / contexto** virou nota contextual discreta. Na **Visão geral**, os
  cartões foram renomeados para **Material** e **Processo** (descrição do processo
  recolhida), o preview da curva foi promovido para logo após os cartões, a peça virou
  o bloco **Peça e escalonamento** (CAD integrado; densidade/massa em **Parâmetros
  avançados**), a seleção virou a seção recolhida **Escolher perfil e preparação** e
  metadados CAD ficam ocultos sem CAD carregado. Badge de proveniência, avisos de
  segurança/validação e metadados do catálogo foram compactados com detalhes em
  tooltip em `main_window.py` e `catalog_widgets.py`. Testes de UI e documentação
  (`docs/uso.md`, `docs/recursos.md`, `docs/arquitetura.md`, `docs/seguranca.md`,
  capturas em `docs/img/`) atualizados.

- Catálogo `2026.12-open.7` (107 ligas, 88 perfis, 15 processos): cadastra 65
  ligas de alumínio citadas na página técnica de contexto (Infomet) **sem criar
  perfis nem incorporar temperaturas**: 1XXX (3), 2XXX (15), 3XXX (3), 5XXX (12),
  6XXX (12), 7XXX (8), fundidos 2xx.x (6), fundidos 3xx.x (5) e o produto
  revestido Alclad 7475. Todas são indicativas, exigem validação, têm aviso de
  que não há perfil de forno nem receita conferida e que os valores térmicos da
  página de contexto não foram adotados. `README.md`, `docs/catalogo-mestre.md`,
  `docs/referencias.md`, `docs/perfis.md`, `docs/recursos.md`, `docs/arquitetura.md`,
  `data/alloys_open/README.md` e testes atualizados.
- Catálogo `2026.12-open.6` (42 ligas, 88 perfis, 15 processos): reforça a
  pirometria do alumínio — termopar/medidor com 0,5% de precisão (~±2,7 °C em
  540 °C) é insuficiente para solubilização/envelhecimento das ligas tratáveis;
  use cadeia de medição calibrada e rastreável, forno de convecção forçada e,
  em aplicações cobertas por AMS 2770R/2771F/2772H, qualificação SAT/TUS
  conforme AMS 2750H (classe mínima do forno: Classe 2 = ±6 °C na solubilização
  e no envelhecimento; Classe 1 = ±3 °C, acima de 149 °C, para envelhecimento de
  7049/7149/7249/7050). Como prática recomendada, uniformidade da carga ~±5 °C,
  gradiente ≤±3 °C e transferência ao tanque ≤7 s (AMS 2770R admite atraso de
  têmpera de 5–15 s conforme liga, produto e espessura). O MAX31855 (resolução
  0,25 °C; datasheet ±2 °C para tipo K entre -200 e +700 °C) é documentado como
  canal de tendência/bancada, não como instrumentação qualificada. Avisos das
  ligas AA tratáveis, `docs/seguranca.md`, `docs/perfis.md`, `docs/firmware.md`
  e `docs/referencias.md` atualizados.
- Catálogo `2026.12-open.5` (sem mudança de contagem: 42 ligas, 88 perfis, 15
  processos): incorpora a **ABNT NBR 12315:2020** à proveniência do alumínio e
  explicita a classificação das ligas trabalháveis — séries 2XXX, 6XXX, 7XXX e
  parte da 8XXX são tratáveis por solubilização + têmpera + envelhecimento
  (natural ou artificial); 1XXX, 3XXX, 4XXX e 5XXX são não tratáveis e endurecem
  por encruamento. Documentação (`catalogo-mestre.md`, `perfis.md`,
  `referencias.md`, `seguranca.md`) atualizada; nenhum perfil novo foi criado sem
  faixa conferida em livro/norma.
- Catálogo `2026.12-open.4` (42 ligas, 88 perfis, 15 processos): preenche lacunas da
  lista mestra com 7 ligas e 13 perfis indicativos — ferros fundidos cinza FC 250 e
  nodular FCD 450 (alívio de tensões e recozimento), magnésio AZ31B (alívio de tensões
  e recozimento) e AZ91D (solubilização T4 e envelhecimento T6), zinc die casting
  Zamak 3 (estabilização dimensional), aço maraging 300 (solubilização e envelhecimento)
  e aço rápido AISI M2 (têmpera e revenido) — além dos processos qualitativos sem
  perfil `homogeneizacao`, `inducao_chama` e `criogenia` (equipamento externo ao forno
  resistivo). Todos citam `livros-normas-metalurgia` e trazem avisos específicos
  (inflamabilidade do magnésio, banho de sal externo para ADI, limite de 1200 °C para
  M2, estabilização sem solubilização para zamak). Densidades, grupos de aplicação,
  testes de cobertura e documentação foram atualizados.
- Catálogo `2026.12-open.3` (35 ligas, 75 perfis): adiciona o perfil de solubilização
  AA 6063 (`aa6063_solubilizacao.json`), revisa os perfis de alumínio contra o Teal
  Sheets 2025, normas AMS/ASTM/ISO/EN e os handbooks ASM, reduz os tetos de
  sobretemperatura para valores específicos por liga e corrige a solubilização
  AA 7075 de 485 °C para 470 °C (dependente da forma do produto). A proveniência
  passa a citar a fonte `aluminio-normas-oficiais` e `docs/referencias.md`
  documenta as normas e ressalvas.
- Revisão bibliográfica: a fonte `fontes-metalurgia-aberta` foi substituída por
  `livros-normas-metalurgia` (ASM Handbook Vol. 4/4A–4F, Heat Treater's Guide,
  ASM Specialty Handbooks, Chiaverini e normas ASTM/SAE AMS/ISO/EN/ABNT/ASME/AWS).
  Fontes externas fora do escopo de livros e normas foram removidas da
  proveniência; os dados de alumínio passam a citar ASM Handbook Vol. 4E, Heat
  Treater's Guide: Nonferrous Alloys, ASM Specialty Handbook: Aluminum e normas
  AMS/ASTM/ISO/EN.
- Novo `docs/catalogo-mestre.md`: lista de famílias de materiais e processos de
  tratamento térmico com a obra/norma de referência e o que já tem perfil no
  catálogo, sem inventar receitas para as lacunas.
- `docs/referencias.md` registra a tentativa de obter o Chiaverini completo
  (272 p.): a cópia examinada termina no cap. XIII e não contém o cap. XIV de
  metais não ferrosos, portanto não foi usada para alumínio.

## [0.8.0] — 2026-12-25

Primeira versão pública do controlador de rampa/patamar.

- Controle PID com SSR zero-crossing, anti-windup, máquina de estados
  `IDLE → RAMP → SOAK → COOL → DONE`, `HOLD`, `FAULT` e retomada de sessão.
- Catálogo aberto e indicativo (`2026.12-open.2`): 35 ligas, 74 perfis, 12 processos
  e 10 finalidades, com taxonomia navegável, busca em árvore, proveniência explícita
  e seletor guiado `Finalidade → Processo → Liga → Perfil`.
- Segurança e sinalização: supervisão de sensor, runaway, sobretemperatura e
  comunicação, com corte físico independente documentado; teste de bancada de LEDs,
  baliza e buzzer.
- Peça, CAD e escalonamento: geometria/massa, seção crítica, importação
  STL/DXF/SVG/STEP, ajuste de rampas/patamares e prévia com diffs.
- Cementação em caixa com pré-voo, supervisão multiponto, estimativa de camada,
  checkpoint/retomada e relatório CSV/HTML.
- Drivers para MCU JSON, Modbus RTU/TCP, simulador e HIL; telemetria CSV com rotação
  e retenção.
- Empacotamento Linux (PySide6) e documentação com tour visual, capturas reais,
  esquemas de dados, referências e aviso de segurança.

### Limitações conhecidas

- Dados metalúrgicos do catálogo são **indicativos** e exigem validação em norma ou
  certificado antes de uso em produção.
- O software não é certificado e não substitui proteção física independente do forno.
- Três PDFs de referência (`feismo.com-*`) não foram lidos por falta de texto/OCR e
  permanecem sem dados extraídos.

[0.8.0]: https://github.com/dionarley/forno-rampa-patamar/releases/tag/v0.8.0

[0.9.0]: https://github.com/dionarley/forno-rampa-patamar/releases/tag/v0.9.0

[0.9.2]: https://github.com/dionarley/forno-rampa-patamar/releases/tag/v0.9.2

[0.9.7]: https://github.com/dionarley/forno-rampa-patamar/releases/tag/v0.9.7

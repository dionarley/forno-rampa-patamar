# Segurança e comissionamento em bancada

> ## ⚠️ Aviso importante
>
> - A rede elétrica **127/220 V é letal**. Qualquer montagem elétrica deve ser feita
>   por pessoa habilitada, com a alimentação desligada e verificada.
> - Este software é um **protótipo de código aberto, não certificado**, e **não
>   substitui** proteção física independente nem laudo de conformidade.
> - O forno **deve** possuir **corte físico independente** do aquecedor (contator com
>   bobina comandada por termostato de segurança/limite independente), além de
>   fusível/disjuntor, DR (dispositivo diferencial residual) e aterramento. O software
>   pode falhar, o SSR pode entrar em curto, o computador pode travar — somente o corte
>   físico garante a desenergização do aquecedor.
> - Verifique as normas e exigências aplicáveis ao seu forno e instalação: proteção
>   contra choque e sobreaquecimento (série **IEC/NBR 60335-1** e **IEC/NBR 60335-2-45**
>   para fornos e aparelhos de aquecimento), plugue/tomada **NBR 14136**, requisitos
>   **INMETRO** aplicáveis, além das normas de instalação elétrica local (NBR 5410) e
>   de segurança contra incêndio.
> - Nunca deixe o forno operando sem supervisão em ambiente doméstico/oficina sem as
>   proteções independentes instaladas e testadas.

---

## 1. Camadas de proteção

| Camada | O que faz | Onde está |
|---|---|---|
| 1. **Corte físico independente** | Termostato de segurança/limite independente (capilar ou bimetálico, contato **NC**, ajuste de disparo acima da máxima temperatura de trabalho e abaixo da temperatura de degradação do forno) em série com a bobina de um **contator** que alimenta o aquecedor. Quando o limite é atingido, o contator abre e só religa por rearme manual/queda da temperatura. | Painel elétrico (fora do software). |
| 2. **Proteção de linha** | Disjuntor/fusível dimensionado para o condutor e o aquecedor; **DR** (ex.: 30 mA) na alimentação; tomada NBR 14136 com **terra** ligado à carcaça metálica; isolação e distâncias elétricas adequadas na caixa do SSR. | Instalação elétrica. |
| 3. **SSR zero-crossing** | Chaveia o aquecedor sem arco; **pode falhar em curto** — por isso a camada 1 não pode ser dispensada. Dissipador dimensionado e proteção térmica do SSR. | Painel. |
| 4. **Firmware/MCU** (opcional) | Watchdog de comunicação: se o mestre parar de enviar comandos Modbus válidos por > 2 s, o MCU desliga o SSR localmente e acende **LED vermelho + baliza** (fail-safe local). O firmware também lê o termopar e corta o SSR em falha de sensor/fora de faixa. | `firmware/` (camada complementar). |
| 5. **Supervisão de software** (`SafetyMonitor`) | Detecta falhas de sensor/comunicação, frozen, runaway e sobretemperatura; força duty 0 % e entra em `FAULT` **travado** até confirmação manual. | `forno_app/core/safety.py` e `engine.py`. |
| 6. **Operação** | Perfil com `max_temp_c` coerente, diálogos de confirmação (iniciar, avançar, concluir ciclo, abortar, resetar falha, override manual), aviso para conferir o corte físico. | UI. |

O corte físico precisa ser **testado na prática** antes de operar o forno: simule uma
sobretemperatura (ex.: reduza temporariamente o setpoint do termostato de limite ou
aqueça em bancada com carga limitada) e confirme que o contator abre e o aquecedor é
desenergizado, **mesmo com o SSR comandado em 100 %**.

---

## 2. Falhas detectadas pelo software

Todas as falhas abaixo levam ao estado **`FAULT`** com **latch**: duty forçado a 0 %
(`heater_on = False`), motivo registrado no CSV (`fault_code`), banner vermelho na UI
com código e descrição, e **retomada travada** até o operador confirmar manualmente
(botão **Resetar falha** → diálogo de confirmação). O perfil **não** é retomado
automaticamente: o motor volta para `IDLE` e é necessário iniciar novamente.

| Código | Condição de disparo | Observações |
|---|---|---|
| `SENSOR_OPEN` | Backend reporta termopar aberto (`fault="open"`; status Modbus = 1). | Também detectado como `SENSOR_RANGE` se o backend devolver `NaN` sem status. |
| `SENSOR_SHORT` | Backend reporta termopar em curto (`fault="short"`; status Modbus = 2). | |
| `SENSOR_RANGE` | Leitura `NaN`/`inf`, ou `pv < −10 °C`, ou `pv > 1250 °C`; status Modbus = 3. | Cobre fio solto/ruído extremo. |
| `SENSOR_FREEZE` | Sensor sem variação (`|pv − pv_ref| < 0,5 °C`) por **120 s**, com duty anterior ≥ **50 %**, em `RAMP`, `SOAK` fora da banda (`sp − pv > 10 °C`), `HOLD` ou override manual. | Detecta termopar desconectado da câmara ou ADC travado sob potência. Não dispara em patamar estável. |
| `THERMAL_RUNAWAY` (4a) | `pv > sp + 30 °C` por ≥ **10 s** em rampa de aquecimento ou patamar (`heating_watch`). | Ex.: SSR travado em curto, ganho excessivo, atraso grande. |
| `THERMAL_RUNAWAY` (4b) | Em `COOL`/`DONE` com duty anterior ≤ 5 %, subida ≥ **8 °C** a partir do mínimo observado. | Ex.: SSR preso ligado ou fonte de calor externa. |
| `OVERTEMP` | `pv > 1150 °C` (teto absoluto) ou `pv > max_temp_c do perfil + 20 °C`. | Limite de software; **não substitui** o termostato de limite. |
| `COMM_LOSS` | Timeout, CRC inválido, exceção Modbus, eco inválido ou falha ao comandar o SSR; também exceção no backend. | `SerialModbusBackend` → `BackendError` → worker registra leitura `fault="comm"`. Se o forno continuar aquecendo por falha do SSR, o watchdog do MCU e o corte físico atuam. |
| `PROCESS_DEVIATION` | Supervisão de processo: em `SOAK`, desvio crítico `|PV − target| > deviation_crit_c` (ou falha/desvio sem mapeamento específico) com ação `FAULT`. | Só em perfis com `carburizing`/regras de processo; `HOLD_SOAK` é a ação padrão para desvio crítico. Checkpoint preservado para retomada manual após reset. |
| `LOAD_TEMP_DEVIATION` | `|PV_controle − PV_aux/carga| > delta_t_max_c` (`DELTA_T_MAX`) ou termopar de carga/auxiliar inválido/ausente quando `require_aux_sensor=true` (`AUX_SENSOR_FAULT`), com ação `FAULT`. | Indica gradiente caixa/carga, termopar de carga mal posicionado ou canal auxiliar defeituoso. |
| `SENSOR_LAG` | `PV_carga`/auxiliar atrasado em relação ao controle (`PV_controle − PV_aux > deviation_warn_c`) por `sensor_lag_max_s` em `RAMP`/`SOAK`, com ação configurada. | Padrão `HOLD_SOAK`; use para detectar termopar de carga solto/fora da carga. |
| `RUNAWAY_RATE` | `dPV/dt > max_dpvdt_c_min` com duty anterior ≤ 5 % ou em resfriamento/`HOLD` (`RUNAWAY_DPVDT`), com ação `FAULT`. | Complementa `THERMAL_RUNAWAY`: detecta subida anormal mesmo abaixo do limiar de temperatura. |

### Ajuste dos limites

Os limites ficam em `SafetyConfig` (`forno_app/core/safety.py`):

| Parâmetro | Padrão | Uso em bancada |
|---|---|---|
| `valid_min_c`, `valid_max_c` | −10, 1250 °C | Faixa elétrica plausível do termopar. |
| `hard_max_c` | 1150 °C | Teto absoluto do forno (deve ficar **abaixo** do termostato de limite físico). |
| `overtemp_margin_c` | 20 °C | Margem sobre `max_temp_c` do perfil. |
| `freeze_time_s`, `freeze_delta_c`, `freeze_min_duty_pct` | 120 s, 0,5 °C, 50 % | Teste em bancada: interrompa o termopar com o forno aquecendo e confirme o disparo. |
| `runaway_rise_c`, `runaway_max_duty_pct` | 8 °C, 5 % | Teste com aquecedor desligado ou duty manual baixo. |
| `sp_overshoot_margin_c`, `sp_overshoot_time_s` | 30 °C, 10 s | Deve acomodar o overshoot normal do forno real; se o seu forno tem muita inércia, aumente a margem **com cautela** (nunca acima do que o limite físico permite). |

Com uma peça ativa no perfil, `SafetyConfig.scaled_for_mass(massa_kg)` aumenta os
limites dependentes de inércia/atraso térmico — `freeze_time_s`,
`sp_overshoot_time_s`, `runaway_rise_c` e `sp_overshoot_margin_c` — por
`min(4, max(1, massa_kg^0,35))` (cargas até a massa de referência de 1 kg não mudam).
`hard_max_c`, `valid_max_c` e `overtemp_margin_c` **não** são relaxados. O fator
aplicado é registrado no `.meta.json` do ciclo; ainda assim, valide em bancada com a
massa real antes de operar o forno, pois o corte físico independente continua sendo a
proteção final.

O ganho padrão do PID foi sintonizado no simulador; em forno real, valide primeiro
em temperaturas baixas e com carga limitada.

### Tempo de resposta e o que o software NÃO faz

- O software **desliga o comando** (duty 0 %) imediatamente ao detectar falha, mas
  **não corta a energia** do aquecedor: se o SSR estiver em curto ou o contator
  colado, o aquecedor continua energizado. Por isso o corte físico independente é
  obrigatório.
- O software **não mede** a temperatura da carcaça, a corrente do aquecedor nem a
  integridade do contator. Não há redundância de termopar: para maior segurança, use
  um segundo termopar/limite dedicado ao corte físico.
- Em queda de energia/reinício, o forno **não** é religado automaticamente; a UI
  apenas oferece restaurar perfil e ganhos no editor (perfis comuns) ou retomar o
  checkpoint de cementação mediante nova confirmação de vedação e escolha explícita do
  operador (ver `docs/arquitetura.md`).

---

## 2b. Segurança em cementação em caixa (pack carburizing)

Ciclos de cementação em caixa duram de 6 h a 48+ h a ~900–950 °C, com uma mistura
carburante (carvão/coque + ativador, ex.: carbonato de bário) dentro de uma caixa
metálica vedada com pasta/argila refratária. Riscos específicos e regras:

- **Monóxido de carbono e atmosfera redutora**: o meio carburante gera CO/CO₂ dentro
  da caixa. Trabalhe em área ventilada, sem fontes de ignição próximo ao forno, e só
  abra a caixa **fria** (abaixo de ~100–150 °C), em local ventilado, com luvas e
  proteção facial. Nunca abra a caixa quente perto do operador.
- **Vedação sem vaso de pressão**: vede com pasta/argila refratária deixando caminho
  de alívio (a caixa não pode ser um recipiente hermético fechado); expansão térmica
  e umidade do meio podem gerar pressão. Pré-aqueça/seque o meio conforme prática do
  fornecedor, use EPI e mantenha distância durante o aquecimento inicial.
- **Folga de expansão**: peças, caixa e resistências não podem se tocar; a caixa precisa
  de folga para dilatar e para o fluxo de calor. O checklist de pré-voo da UI cobre
  vedação, folga de expansão, termopar de controle e corte físico independente — ele
  **não** é decorativo e não pode ser marcado sem inspeção física.
- **Supervisão multiponto**: use o termopar de controle dentro da câmara/carga e, se
  disponível, um segundo termopar de carga/auxiliar (`PV_carga`/`PV_aux`) para detectar
  atraso térmico ou gradiente excessivo (`delta_t_max_c`). `HOLD_SOAK` pausa a contagem
  do patamar preservando o progresso; `FAULT` (desvio crítico, runaway `dPV/dt`,
  `delta_t_max`, atraso de sensor) trava a saída em 0 % e exige reset manual.
- **Queda de energia / falha de processo**: o checkpoint atômico permite **retomar do
  último estado válido** ou **reiniciar o segmento**, mas **nunca** religa o forno
  sozinho. Antes de retomar, inspecione fisicamente o forno, a caixa, a vedação e a
  carga; confirme novamente a vedação na UI. Se houver dúvida sobre a integridade da
  caixa ou do termopar, descarte e reinicie o ciclo.
- **Estimativa de camada**: a profundidade exibida (`d ∝ √t` com fator de Arrhenius
  aproximado) é apenas **indicativa**; depende do meio, do teor de carbono, da
  temperatura real e da exaustão do carvão. Confirme por metalografia ou amostra de
  teste acompanhando a carga. Não use a estimativa como garantia de especificação.
- **Disco e auditoria**: ciclos longos geram muitos dados; a UI alerta se o espaço
  livre for insuficiente (< 200 MB ou < 2× o CSV estimado do ciclo). A rotação a cada
  5 MB mantém os 20 arquivos mais recentes e nunca descarta linhas silenciosamente;
  monitore o indicador e faça backup dos logs.

---

## 2c. Sinais sonoros de aviso/alerta (beeps)

Os beeps da UI (`forno_app/ui/audio_alerts.py`) seguem boas práticas de sinalização
audível industrial, **sem constituir certificação**:

| Referência | O que é aplicado no software |
|---|---|
| **ABNT NBR IEC 60204-1 / IEC 60204-1** | Sinais audíveis distinguíveis, associados a indicação visual (banner/estado/status), com prioridade entre falha, aviso e informação. |
| **ABNT NBR ISO 7731 / ISO 7731** | Tons na faixa preferencial de **500–2500 Hz** (audível 300–3000 Hz), padrão **pulsante** (não contínuo) e distinto do ruído de fundo; o operador deve perceber o alarme acima do ruído ambiente do forno. |
| **IEC 60073** | Codificação por prioridade/cor: perigo (vermelho), aviso (amarelo), informação/conclusão (verde). |
| **NR-12** | O alarme sonoro é complementar à sinalização visual e às proteções físicas independentes (corte do aquecedor); não substitui nenhuma delas. |

Padrões implementados:

| Prioridade | Chave | Quando toca | Padrão sonoro | Repetição |
|---|---|---|---|---|
| Perigo | `danger` | `FAULT` (qualquer código), sobretemperatura, sensor/comunicação, falha de processo | 3 pulsos de 250 ms a **1000 Hz** (pausas 150 ms; intervalo de 1,6 s entre rajadas) | **Repete até** o operador usar **Silenciar alerta** ou resetar a falha |
| Aviso | `warning` | Supervisão de processo (`NOTIFY_AUDIO_CMD`, `HOLD_SOAK`, desvio de patamar/`Delta_T`/sensor lento/runaway) | 2 pulsos de 300 ms a **700 Hz** (pausa 180 ms; intervalo de 1,2 s) | 2 rajadas |
| Conclusão | `notice` | Perfil concluído (`DONE`) | 2 pulsos breves de 100 ms a **1200 Hz** (pausa 120 ms) | 1 rajada |

- **Redundância visual**: além do som, a barra de status mostra o padrão ativo
  (ex.: `Alerta sonoro — Falha / perigo: 3× 250 ms a 1000 Hz...`) e o banner de falha
  vermelho permanece visível. **Silenciar alerta** reconhece o som, mas **não** apaga o
  banner nem libera o reset: a falha continua travada até a confirmação manual de reset.
  Um aviso de prioridade menor não interrompe o padrão de perigo ativo; uma nova
  ocorrência após o silenciamento volta a soar.
- **Saída de áudio**: tons senoidais WAV PCM 16 bits (fade de 5 ms para evitar estalos)
  gerados internamente e reproduzidos por `pw-play` (PipeWire), `paplay` (PulseAudio)
  ou `aplay` (ALSA); sem player externo, usa o beep do Qt. `FORNO_AUDIO_BACKEND=external`
  / `qt` / `silent` força o backend (em `offscreen`/`minimal`, como nos testes, o padrão
  é silencioso). O volume final depende do mixer do sistema — ajuste-o na bancada.
- **Responsividade da UI**: o player não bloqueia a thread gráfica. O indicador e o
  banner são atualizados antes do primeiro tom; os WAVs são pré-gerados em thread de
  fundo (com cache atômico) e os processos dos players externos são encerrados e
  coletados por um timer, sem `wait()` bloqueante. Assim, alertas e pulsos não
  congelam a interface nem atrasam o clique em **Silenciar alerta** ou o registro de
  telemetria; o timer é preciso para manter os pulsos regulares.
- **Limitações e complemento físico**: o software não mede o nível sonoro (dB(A)) nem
  garante audibilidade acima do ruído do forno/ventilação; para operação real,
  recomenda-se buzzer/sirene de painel e baliza luminosa redundantes, com teste de
  audibilidade à distância de operação e, se aplicável, avaliação de risco/NR-12 por
  profissional habilitado. Em falha de energia ou travamento do PC, o corte físico
  independente continua sendo a proteção final.

---

## 2d. Sinalizadores físicos: LEDs, baliza e buzzer

Além dos beeps do PC, o controlador pode comandar **três LEDs lógicos/físicos**
(verde, laranja e vermelho), uma **baliza física** (torre luminosa) e um **buzzer/
sirene** por meio do MCU. A lógica fica em `forno_app/core/signaling.py` e é aplicada
pelo worker a cada amostra, com prioridade do alarme real sobre testes de bancada:

| Prioridade | Origem típica | LED aceso | Baliza | Buzzer | Silenciar alerta |
|---|---|---|---|---|---|
| **Perigo** (`danger`) | `FAULT` (qualquer código), sobretemperatura, falha de sensor/comunicação | **vermelho** | **vermelha** | ligado | desliga o buzzer; **LED vermelho e baliza vermelha permanecem** até reset |
| **Aviso** (`warning`) | supervisão de processo `GUARD:*`/`HOLD_SOAK`/`NOTIFY_AUDIO_CMD`, desvio crítico | **laranja** | **âmbar** | ligado | desliga o buzzer; **LED laranja e baliza âmbar permanecem** enquanto a condição existir |
| **Conclusão** (`notice`) | `DONE` (evento `profile_complete`) | **verde** | **verde** | ligado (rajada) | desliga o buzzer; o verde silencioso de `DONE` permanece até novo ciclo/reset |
| **Operação** (`run`) | `RAMP`/`SOAK`/`COOL` e `DONE` já reconhecido | **verde** | **verde** | **desligado** | já é silencioso; LED/baliza verdes permanecem |
| **Pausa** (`hold`) | `HOLD` sem alarme de processo (pausa manual/standby) | **laranja** | **âmbar** | **desligado** | já é silencioso; LED/baliza âmbar permanecem |
| **Desligado** (`off`) | `IDLE`, reset, desconexão | apagados | apagada | desligado | — |

Assim, durante a execução normal no forno virtual (ou real) o painel fica **verde
aceso** desde o primeiro trecho ativo, sem soar o buzzer; ao final, `DONE` emite a
rajada de conclusão e mantém o verde aceso. Somente `warning`/`notice`/`danger`
acionam o buzzer físico, e o alarme real (`FAULT`/`GUARD`) sempre prevalece sobre o
teste de bancada.

- **Codificação**: comando JSON dos perfis MCU (`mode` 0=off, 1=verde
  `run`/`notice`, 2=âmbar `hold`/`warning`, 3=danger; `buzzer` 0/1, `beacon`
  0–3, `led_red`/`led_amber`/`led_green` 0/1) ou, no perfil **`esp32_modbus`**,
  registro Modbus `0x0001` (função `0x06`) com máscara de bits: bit 0 = LED vermelho,
  bit 1 = LED laranja, bit 2 = LED verde, bit 3 = baliza, bit 4 = buzzer.
- **Pinagem de referência do firmware** (`firmware/src/main.cpp`): LED verde GPIO 25,
  LED laranja GPIO 33, LED vermelho GPIO 32, baliza GPIO 27, buzzer GPIO 14, SSR
  GPIO 26. Use **transistores/relés com flyback** e resistores limitadores: nunca
  alimente LED, baliza ou buzzer diretamente pelo GPIO (3,3 V, poucos mA).
- **Baliza física vs. LEDs**: os três LEDs são sinalização de painel e **não
  substituem a baliza física**; ambos são comandados em paralelo. A baliza/ torre
  deve ser visível à distância de operação e, para instalação industrial, de modelo
  certificado quando exigido pela análise de risco.
- **Fail-safe local**: em perda de comunicação com o PC (> 2 s sem escrita Modbus
  válida) ou falha/fora de faixa do termopar, o firmware desliga o SSR e acende
  **LED vermelho + baliza** localmente, independentemente do PC. O buzzer local fica
  silenciado nesse estado; a decisão de soar sirene certificada deve ser tomada em
  hardware independente.
- **Teste de bancada**: use **Teste de beep e sinalizadores físicos...** na UI (não
  modal; LEDs ampliados, três padrões, sequência falha → silenciar → aviso → conclusão
  → desligar, seleção de beep do PC e sinal físico) ou o CLI
  `python -m forno_app.io.signal_bench --profile esp32_modbus --scale 0.2` com o
  forno vazio/desenergizado. Sem hardware conectado, a UI exibe os LEDs com anel
  tracejado e a barra de status informa “simulado: sem hardware conectado”.
- **Limitações**: LEDs, baliza e buzzer controlados pelo PC/MCU são **sinalização
  complementar não certificada**. Não garantem nível luminoso/sonoro, não substituem
  sirene/baliza certificadas, sinalização de segurança conforme avaliação NR-12 nem o
  **corte físico independente** do aquecedor. Em falha de energia ou travamento do
  PC, a segurança depende do contator/termostato de limite independente.

---

## 2e. Outros processos e ligas do catálogo

Além da cementação em caixa, o catálogo aberto inclui perfis indicativos de
nitretação gasosa, alívio de tensões pós-solda (PWHT), revenido de aços temperados,
ferros fundidos, magnésio, zinco, maraging, aço rápido e ligas de alumínio/cobre-
berílio. Riscos específicos:

- **Fragilidade ao revenido (aços temperados)**: patamares entre ~250 °C e 350 °C
  podem reduzir tenacidade/impacto. O seletor sinaliza `revenido_fragilizacao` no
  processo de têmpera e revenimento; escolha ≤200 °C (dureza) ou ≥360–400 °C
  (tenacidade) conforme o aço e a especificação, e valide o ciclo real.
- **Nitretação gasosa (amônia)**: a amônia é tóxica, irritante e forma mistura
  combustível/explosiva com o ar; o forno precisa de exaustão/queimador adequado,
  ventilação da área, detecção de vazamento, EPI e procedimento de emergência. Nunca
  descarregue o gás em ambiente fechado.
- **PWHT (alívio de tensões pós-solda)**: aqueça e resfrie uniformemente dentro das
  taxas e monitore ΔT entre termopares; consumíveis/óleos/umidade na peça geram fumos.
  Confirme espessura, material e norma aplicável (ASME VIII/AWS/BS) antes de operar;
  o perfil de 595 °C/1 h é indicativo para espessura de referência.
- **Cobre-berílio (C17200, Cu-Be)**: poeira e fumos de berílio são **tóxicos**
  (risco respiratório/crônico). Use exaustão/filtro absoluto e EPI, desengordure a
  peça antes do ciclo, confirme os limites de exposição e o procedimento com o
  fabricante/certificado. A solubilização a 785 °C exige retirada e resfriamento em
  água com EPI.
- **Vidros e não metais (`Vidro_SodaLime`, `Vidro_Borosilicato_3_3`)**:
  **não há perfil de forno cadastrado** para esses materiais — densidade e região
  típica de annealing/strain são apenas referência indicativa. Vidro é frágil e
  sensível a choque térmico: gradientes, carregamento desigual ou resfriamento
  rápido podem trincar a peça. Só trate vidro após confirmar composição, geometria,
  ciclo de alívio de tensões e taxa de resfriamento em norma/fabricante (ASM
  Engineered Materials Handbook Vol. 4, ASTM C336/C598, ISO 7884-7, ISO 3585 e
  ficha do fabricante) e validar em amostra com uniformidade térmica medida; nunca
  reutilize um perfil metálico como receita de vidro.
- **Aços de cementação (SAE 1020, SAE 8620, 16MnCr5)**: não são aços de têmpera
  direta de núcleo; siga cementação + têmpera (óleo; água só para seções muito finas
  ou peças cementadas) + revenido 150–200 °C. O perfil `sae1020_tempera_agua` é uma
  exceção de seção fina/peça cementada e exige validação.
- **Ligas de alumínio (AA 6063, AA 6061, AA 2024, AA 7075)**: não exceda a faixa de
  solubilização do produto; a forma (laminado, extrudado, forjado) e a espessura
  alteram a receita. Sobretemperatura pode causar fusão eutética/irreversível (ex.:
  7075 inicia fusão em ~477 °C; 2024 em ~502 °C). Controle a uniformidade, faça o
  *quench* em água imediatamente ao fim do patamar e evite peça úmida no forno.
  **Classificação térmica (ABNT NBR 12315)**: apenas séries **2XXX, 6XXX, 7XXX** e
  parte da **8XXX** são tratáveis por solubilização + têmpera + envelhecimento; as
  séries **1XXX, 3XXX, 4XXX e 5XXX** não são tratáveis por precipitação (endurecem
  por encruamento). Não aplicar ciclos T6 genéricos a ligas não tratáveis.
  **AA 5083 (5XXX) não é endurecível por precipitação**: recozimento pleno (~345 °C)
  produz o tempero O e não recupera H116/H321.
- **Termopares e pirometria para alumínio**: um termopar calibrado com precisão
  **0,5% ISO (~±2,7 °C a 540 °C) é pouco** para solubilização e envelhecimento de
  ligas tratáveis. A exatidão do sensor/transmissor deve ser **melhor que a
  tolerância de processo** e a cadeia completa (sensor + indicador/controlador +
  carga) precisa ser calibrada e rastreável. Em aplicações cobertas pelo
  **AMS 2770R**, o forno deve atender à classe mínima da **AMS 2750H**, com
  **SAT/TUS**: Classe 2 (**±6 °C**) para solubilização e envelhecimento e Classe 1
  (**±3 °C**, acima de 149 °C) para envelhecimento de 7049/7149/7249/7050. Como
  **prática recomendada** (não requisito normativo), célula dedicada de
  **convecção forçada** busca uniformidade da carga em torno de **±5 °C** e
  gradiente interno **≤±3 °C**. Não confunda resolução de leitura com exatidão: o
  **MAX31855** tem resolução de 0,25 °C, mas o datasheet indica exatidão de
  termopar de **±2 °C** (tipo K, -200 a +700 °C), antes de somar a tolerância do
  próprio termopar e demais incertezas da instalação — não substitui
  instrumentação calibrada e qualificada. A transferência ao tanque de água
  também precisa ser rápida: prática recomendada **≤7 s**; a AMS 2770R limita o
  atraso de têmpera a **5–15 s** conforme liga, produto e espessura.
- **Magnésio (AZ31B, AZ91D)**: magnésio em pó/aparas finas e a liga aquecida são
  **inflamáveis** e podem queimar com chama intensa; nunca use água sobre magnésio em
  chamas (use agente classe D seco ou areia seca, conforme o plano de emergência).
  Mantenha a carga seca e livre de óleo/umidade, use **atmosfera protetora/inerte
  validada**, afaste fontes de ignição e não ultrapasse ~400 °C sem procedimento
  específico. Fundidos sob pressão de AZ91D podem empolar/trincar na solubilização;
  valide o processo e a porosidade com o fabricante.
- **Ferros fundidos (FC 250, FCD 450) e ADI**: peças fundidas são sensíveis a choque
  térmico e distorção; aqueça e resfrie lentamente (taxas indicativas ≤100 °C/h e
  resfriamento controlado a 50 °C/h). Ferro fundido cinza não é temperável para ganhar
  dureza; use recozimento/alívio de tensões. ADI exige austenitização e **austêmpera
  em banho de sal externo ao forno resistivo** e não possui perfil neste catálogo.
- **Zinco (Zamak 3)**: ligas de zinco **não** recebem solubilização nem têmpera e não
  devem exceder ~120 °C (risco de degradação de resistência/creep e estabilidade);
  use apenas estabilização dimensional com peça seca e isenta de umidade.
- **Aço rápido AISI M2 e maraging 300**: M2 austenitiza muito perto do início de
  fusão (1190–1220 °C); no forno resistivo o perfil usa alvo 1190 °C e **teto duro de
  1200 °C**. Faça os pré-aquecimentos, retire e tempere imediatamente em óleo aquecido/
  ar/banho de sal (risco de incêndio) e revina 2–3× a 540–560 °C, evitando patamares
  em 250–350 °C. O maraging 300 usa solubilização ~815–845 °C e envelhecimento
  480–510 °C (não é têmpera/revenido de aço-carbono); use atmosfera protetora ou
  vácuo quando necessário e confirme dureza-alvo/seção em AMS 6514/6515.
- **Processos externos ao forno resistivo**: `homogeneizacao`, `inducao_chama` e
  `criogenia` (além de austêmpera, martêmpera, carbonitretação e boretação) constam
  apenas como referência qualitativa. Indução/chama exige gerador/bobina ou maçarico;
  criogenia exige câmara adequada e avaliação de trinca/risco de oxigênio; banhos de sal
  exigem forno/banho dedicado, ventilação e procedimento específico. Não tente
  executá-los no forno resistivo nem no simulador.

## 3. Boas práticas de montagem elétrica

1. **Caixa elétrica fechada** com abertura apenas por ferramenta, aterramento da
   carcaça e da resistência (se metálica), cabos com isolação adequada à temperatura
   (dentro do forno use cabo para alta temperatura, ex.: silicone/fibra de vidro).
2. **SSR**: zero-crossing, corrente nominal ≥ 1,5–2× a corrente do aquecedor,
   dissipador generoso com pasta térmica, proteção térmica (termostato de 70–80 °C) ou
   ventilação; fusível rápido/semiconductor se recomendado pelo fabricante.
3. **Contator** com bobina na tensão da rede e contatos dimensionados para a carga;
   bobina comandada pelo **termostato de limite independente (NC)** — não passe o
   contato do limite pelo microcontrolador. O contator é a última barreira; o SSR
   pode ficar em série com ele.
4. **Termopar**: tipo K (ou adequado ao forno), junta dentro da câmara o mais perto
   possível da carga, cabo compensado, entrada diferencial/amplificador adequado,
   filtro e proteção contra ruído; **verifique a polaridade** e a referência de junta
   fria. Teste com gelo (0 °C) e água fervente (~100 °C conforme altitude). Para
   **alumínio** (solubilização/envelhecimento), 0,5% de precisão (~±2,7 °C em
   540 °C) é insuficiente: use sensor e transmissor/controlador com exatidão
   declarada e mais apertada, calibração rastreável e forno de convecção forçada;
   em aplicações cobertas por **AMS 2770R/2771F/2772H**, qualifique a cadeia por
   **SAT/TUS conforme AMS 2750H**. O MAX31855 (tipo K, resolução 0,25 °C,
   exatidão de datasheet ±2 °C) **não** é instrumentação qualificada para essa
   faixa.
5. **Separação de cabeamento**: cabos do termopar (sinal) longe dos cabos de potência;
   use malha/shield aterrado em um único ponto.
6. **Tomada NBR 14136** compatível com a corrente; DR de 30 mA; disjuntor dedicado.
7. **Primeira energização** com o aquecedor desconectado ou com **lâmpada em série**
   (limita a corrente) / autotransformador: valide comandos, leituras, failsafe e o
   corte físico antes de aplicar potência total.

---

## 4. Roteiro de comissionamento em bancada

Faça em etapas; **não pule** a etapa sem carga simulada. Registre os resultados.

### Etapa 0 — Revisão sem energia

- [ ] Conferir o esquema elétrico: Fase → disjuntor → DR → contator (contato) →
      SSR → aquecedor; **terminação em neutro** correta (ou fase-fase em 220 V).
- [ ] Continuidade do aterramento da carcaça e do dissipador; resistência de
      isolação do aquecedor para a carcaça (megôhmetro) conforme prática elétrica.
- [ ] Termostato de limite em série apenas com a bobina do contator; ajuste do limite
      definido e lacrado/anotado.
- [ ] Fusível/disjuntor e bitola dos condutores conferidos com a corrente do
      aquecedor.
- [ ] Termopar identificado, polaridade conferida e junta posicionada.
- [ ] Testar o corte físico forçando a abertura do termostato de limite (ou
      desconectando o cabo da bobina): o contator deve abrir e permanecer aberto até
      rearme manual.

### Etapa 1 — Controle sem potência (ou com lâmpada em série / autotransformador)

- [ ] Alimentar apenas o painel de controle/PC/MCU; aquecedor desconectado ou em
      série com lâmpada de 100–200 W (a lâmpada acende proporcionalmente ao duty).
- [ ] Executar `python3 -m unittest discover -s tests -v` na máquina que vai operar
      (todos os testes devem passar) e `python3 -m forno_app.io.headless_sim ...` em
      pelo menos um perfil.
- [ ] Abrir a aplicação (`python3 -m forno_app.ui.app`), conectar o hardware serial e
      confirmar leituras estáveis de temperatura ambiente (erro ≤ ±2 °C).
- [ ] Testar o **override manual** em `IDLE` com 0 %, 25 %, 50 %: a lâmpada em série
      deve piscar segundo o time-proportioning (janela 2 s). Voltar a 0 %.
- [ ] Iniciar um perfil curto (ex.: alvo 40 °C, rampa 60 °C/h, patamar 1 min) com
      lâmpada em série e conferir: estados `RAMP → SOAK → COOL → DONE`, CSV gravado
      com as 8 colunas, gráfico e tempo restante atualizando.
- [ ] Testar **Pausar/Retomar**, **Avançar segmento**, **Concluir ciclo** (deve ir para
      `DONE` com duty 0 %, registrar `completed_manual` no `.meta.json` e a linha
      `DONE` no CSV) e **Abortar** (deve ir para `IDLE`, registrar `aborted`/`IDLE` e
      cancelar o checkpoint).
- [ ] Testar a **perda de comunicação**: desconectar o cabo serial durante um perfil
      → deve ir a `FAULT` / `COMM_LOSS` com duty 0 % (lâmpada apagada), exigir
      confirmação manual para resetar e não retomar sozinho.
- [ ] Testar o **watchdog do MCU** (se usar firmware): com o forno em duty manual e o
      PC desconectado, o SSR deve desligar em ≤ 2–3 s.

### Etapa 2 — Falhas de sensor (com forno em aquecimento baixo, carga limitada)

- [ ] Com duty manual moderado (ex.: 30–40 %), desconectar o termopar → em até ~120 s
      deve ocorrer `SENSOR_FREEZE` (ou `SENSOR_OPEN`/`SENSOR_RANGE` imediato, conforme
      o backend). Duty a 0 % (lâmpada apaga).
- [ ] Simular termopar em curto (curto-circuitar a entrada) → `SENSOR_SHORT` ou
      `SENSOR_RANGE`, conforme backend; duty 0 %.
- [ ] Em `FAULT`, tentar **Iniciar** → a UI deve recusar; somente **Resetar falha**
      com confirmação volta para `IDLE`.
- [ ] Testar `OVERTEMP` reduzindo temporariamente o `max_temp_c` do perfil (ex.:
      perfil com máx. 60 °C, aquecendo a 70 °C) → deve disparar `OVERTEMP` antes de
      o forno passar de ~80 °C; restaurar o limite depois.
- [ ] Com o aquecedor em duty baixo (≤ 5 % em `COOL`), confirmar que o forno não
      sobe: se subir ≥ 8 °C, deve disparar `THERMAL_RUNAWAY` (4b). Em caso de dúvida,
      o corte físico é a barreira.

### Etapa 3 — Potência real (com cautela e supervisão)

- [ ] Com o aquecedor ligado de verdade, comece com um perfil de baixa temperatura
      (ex.: 100 °C) e duty limitado; monitore corrente (alicate amperímetro), temperatura
      do SSR/dissipador e do contator.
- [ ] Confirme que o **termostato de limite** abre o contator com o SSR comandado em
      100 % (teste de corte com o forno aquecendo, em temperatura segura).
- [ ] Faça a **identificação térmica** aproximada: degrau de duty (ex.: 50 %) em
      `IDLE`/override manual, registre a curva de subida no CSV. Compare com o
      simulador; se o forno real for muito mais lento/rápido, reajuste os ganhos do
      PID em patamar baixo (ex.: 200 °C) e repita em 400 °C, 600 °C.
- [ ] Critérios de aceitação sugeridos para o forno real antes de tratamentos:
      - overshoot no primeiro patamar ≤ 25–30 °C (idealmente < 15 °C) sem tocar o
        limite de `THERMAL_RUNAWAY` (30 °C);
      - patamar estável dentro de ±5 °C após a acomodação (banda de patamar padrão 3 °C
        para contagem de tempo);
      - taxa de rampa média dentro de ±10–15 % da programada;
      - todos os testes de falha da Etapa 2 disparando `FAULT` e desligando o duty;
      - CSV íntegro (linhas sem colunas faltando, `fsync` funcionando em queda de
        energia simulada).

### Etapa 4 — Validação de perfis

- [ ] Rodar cada perfil SAE 4140 pretendido em temperatura baixa/ensaio a seco primeiro
      (ou com carga representativa) e revisar o CSV (overshoot, tempo de patamar,
      resfriamento).
- [ ] Lembrar que a **têmpera em óleo** exige retirada manual da peça ao fim do
      patamar e mergulho imediato no óleo; o controlador apenas conduz o forno até o
      fim do patamar. Prepare EPI (luvas, face shield, avental) e recipiente/extintor
      adequados — óleo quente e peça a ~850 °C representam risco de queimadura e
      incêndio.
- [ ] O mesmo vale para **resfriamento em água** (têmpera de aços HY-80/HY-100 e de ligas
      aeronáuticas PH, solubilização de inox duplex/superduplex/316L, recozimento de
      cobre-níquel e Monel): retire a peça imediatamente ao fim do patamar e mergulhe-a
      em água agitada com EPI, ferramentas secas e recipiente estável; água em contato
      com peça a 900–1100 °C pode gerar vapor/explosão. Perfis de ligas navais (C95800,
      C46400, duplex 2507, Monel K-500 etc.) exigem, além do forno, o meio de
      resfriamento e a atmosfera indicados na descrição de cada perfil.
- [ ] Para **nitretação gasosa**, **PWHT** e **Cu-Be**, valide primeiro em bancada:
      exaustão/queimador e detecção de amônia (nitretação), ΔT entre termopares e
      taxa controlada (PWHT), exaustão/filtro e EPI contra poeira/fumos de berílio
      (Cu-Be). Para aços de cementação (SAE 1020/8620/16MnCr5), use o ciclo completo
      cementação + têmpera + revenido 150–200 °C e evite a faixa 250–350 °C.
- [ ] Registrar ganhos finais, limites de segurança e ajuste do termostato de limite
      no livro de manutenção do forno.

### Etapa 5 — Cementação em caixa (bancada / simulação)

- [ ] Antes de qualquer ciclo real, validar no simulador: carregar o perfil de ciclo
      longo, conferir o pré-voo (checklist bloqueando o início), a duração total, as
      faixas sombreadas e a estimativa de camada com o aviso de metalografia.
- [ ] Simular queda de energia/saída forçada no meio do patamar e conferir que, ao
      reabrir, o forno permanece desligado e a UI oferece **Retomar do último estado
      válido**, **Reiniciar segmento** e **Descartar/Abortar**, exigindo nova
      confirmação de vedação; validar que recusar a confirmação mantém o checkpoint
      sem religar o forno.
- [ ] Simular falha de processo (`delta_t_max`, atraso de sensor, desvio crítico ou
      runaway) e confirmar `FAULT` com duty 0 %, latch até reset manual e oferta de
      retomada somente após o reset.
- [ ] Em bancada com carga simulada/forno vazio, testar o canal auxiliar (se usado),
      o padrão de beep de alarme (3 pulsos a 1000 Hz repetindo no `FAULT` até
      **Silenciar alerta**/reset, 2 rajadas a 700 Hz no aviso e 2 pulsos a 1200 Hz no
      `DONE`), o indicador visual/barra de status, `HOLD_SOAK` com retomada automática
      e o indicador de espaço em disco; confirmar a rotação do CSV sem perda de linhas.
      Ajuste o volume do sistema para audibilidade acima do ruído do forno e registre
      o teste; para instalação industrial, complemente com sirene/baliza física.
- [ ] Testar os **sinalizadores físicos** com o aquecedor desenergizado: abrir **Teste
      de beep e sinalizadores físicos...**, conferir LED verde/laranja/vermelho, baliza
      física (verde/âmbar/vermelha) e buzzer em cada padrão e na sequência automática;
      confirmar que **Silenciar alerta** cala apenas o buzzer e mantém LED + baliza em
      perigo/aviso, que **Desligar** apaga tudo e que o estado sem hardware aparece
      tracejado como simulado na UI. Repetir com o perfil `esp32_modbus` ou o CLI
      `python -m forno_app.io.signal_bench --profile <perfil> --scale 0.2`. Desligue o
      cabo/PC durante um comando e confirme que o firmware desliga o SSR e acende LED
      vermelho + baliza em ≤ 2 s (fail-safe), religando somente por comando válido.
      Registrar o teste; isso **não** substitui o teste do corte físico independente.
- [ ] Só então executar um ciclo real curto com caixa vedada, folga de expansão
      conferida, termopar de controle/carga posicionados e corte físico independente
      testado; acompanhar o primeiro aquecimento à distância e registrar os desvios.

---

## 5. Operação e manutenção

- Antes de cada sessão: conferir termopar, contator/termostato de limite, ventilação
  do SSR, integridade dos cabos e espaço livre ao redor do forno.
- Não operar com a porta aberta, gases/pós inflamáveis ou material úmido/oleoso
  escorrendo para dentro da câmara.
- Em qualquer comportamento anormal (cheiro de queimado, fumaça, temperatura
  divergente, ruído no contator), **desligue a alimentação no disjuntor físico** —
  não confie apenas nos botões Abortar/Concluir ciclo (ambos são comandos lógicos;
  o corte físico independente continua sendo a barreira de segurança).
- A reorganização visual da UI (tema escuro de IHM industrial, lateral com
  Conexão/Perfil/Execução, botões de execução contextuais e nota de contexto; abas à
  direita para Visão geral, Telemetria, Editor e Configuração) não
  altera a lógica de segurança: **Execução** (incluindo **Abortar** e **Resetar
  falha**) permanece sempre visível na lateral esquerda, o banner de falha fica acima
  de qualquer aba e o alerta sonoro/visual de `FAULT` continua ativo; a troca
  automática para **Telemetria** ao iniciar um ciclo é apenas navegação e não esconde
  falhas nem impede o reset manual.
- Manutenção periódica: aperto de conexões (com energia desligada), teste do DR,
  teste do termostato de limite/contator, verificação da calibração do termopar.
- O log CSV serve como trilha de auditoria; mantenha backups dos arquivos em `logs/`.

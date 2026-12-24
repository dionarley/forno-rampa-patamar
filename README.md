# Forno Rampa/Patamar — Controlador PID para forno elétrico

Aplicação desktop Linux (x86_64) em **Python + PySide6 (Qt Widgets)** para controle de
rampa/patamar de um forno elétrico de tratamentos térmicos: normalização, recozimento,
têmpera, revenido, cementação em caixa (ciclos de 12–48+ h), aços carbono e liga
(SAE 4140, SAE 1020, ferramentas), alumínio, ligas aeronáuticas e navais — até
~1000–1180 °C.

Roda em hardware modesto, sem nuvem e sem GPU, com gráfico próprio em `QPainter`,
telemetria CSV append-only com `flush`/`fsync`, recuperação de sessão e um
**simulador offline** para validar o controle antes de ligar o forno real.

![Visão geral da aplicação com o simulador conectado](docs/img/01-visao-geral.png)

> ⚠️ **AVISO DE SEGURANÇA — leia [`docs/seguranca.md`](docs/seguranca.md) antes de ligar
> qualquer coisa.**
>
> Este software **não é certificado** e **não substitui** proteção física independente
> (nem sirene/baliza certificadas ou avaliação NR-12). O forno **deve** ter **corte
> físico independente** do aquecedor — contator com bobina comandada por termostato de
> limite independente, fusível e DR — que corte a potência mesmo se o computador, o SSR
> ou o firmware falharem. Use tomada NBR 14136 com aterramento, siga as normas
> aplicáveis (NBR 60335-1 / IEC 60335-2-45, NBR 14136, INMETRO) e comece sempre pelo
> comissionamento em bancada com carga simulada. A segurança do forno independe do
> software.

---

## Capturas de tela

Capturas reais da aplicação em modo offscreen, com o simulador embutido, perfis do
repositório e diretório de logs temporário.

| Visão geral (cartões de material/processo + preview) | Telemetria ao vivo (simulação acelerada) |
|---|---|
| <img src="docs/img/01-visao-geral.png" alt="Aba Visão geral com conexão, perfil, execução e cartões de material, processo e preview do ciclo" width="480"> | <img src="docs/img/05-telemetria.png" alt="Aba Telemetria com PV, SP, duty, gráfico e log ativo" width="480"> |
| **Cementação em caixa (pré-voo contextual)** | **Configuração de bancada** |
| <img src="docs/img/02-cementacao.png" alt="Pré-voo de cementação no topo da Visão geral" width="480"> | <img src="docs/img/03-configuracao.png" alt="Aba Configuração com Conexão, PID, override manual e logs" width="480"> |
| **Editor de perfis** | **Bancada de beep e sinalizadores** |
| <img src="docs/img/04-editor-perfis.png" alt="Editor de perfis com tabela de segmentos e prévia da curva" width="480"> | <img src="docs/img/06-bancada-sinalizadores.png" alt="Diálogo de teste de beep, LEDs, baliza e buzzer" width="480"> |

A captura de telemetria usa o perfil `sae1020_revenido_180` no simulador com escala de
tempo acelerada; na operação real valem as escalas do seletor (1×–60×) e o forno físico
exige o corte independente descrito acima.

## Recursos (resumo)

- **Controle PID + SSR zero-crossing** com anti-windup, derivada na medição e
  time-proportioning (janela 1–5 s, transporte de erro).
- **Perfis versionados** (`profiles/*.json`, `schema_version: 2`, leitura legada v1),
  validados na edição com prévia de curva.
- **Catálogo aberto e taxonomia** (`data/alloys_open/`, `core/catalog.py`,
  `core/taxonomy.py`): 35 ligas, 74 perfis, 12 processos e 10 finalidades com
  proveniência explícita, seletor guiado
  `Finalidade → Processo → Liga → Perfil` e árvore navegável com busca e
  compatibilidade da peça sinalizada sem bloquear (dados **indicativos**: validar em
  norma/certificado).
- **Máquina de estados** `IDLE → RAMP → SOAK → … → COOL → DONE`, `HOLD`, `FAULT`
  travado e conclusão manual de ciclo.
- **Segurança e sinalização**: watchdog, limites de PV/desvio/rampa, latch em falha,
  LEDs lógico/físico, baliza e buzzer (com teste de bancada).
- **Geometria/massa e escalonamento** do perfil por cilindro/tubo/bloco/custom, seção
  crítica e massa térmica relativa, com prévia e diff antes de iniciar.
- **Importação CAD** (STL/DXF/SVG/STEP) com prévia 2D, em `QThread`.
- **Cementação em caixa** com supervisão multiponto, patamar por estratégia, camada
  estimada, checklist e retomada após queda.
- **Telemetria e relatórios** CSV de 8 colunas com rotação/retenção, `.meta.json`,
  ficha de processo HTML/Markdown e relatório de rampas pós-tratamento.
- **Drivers** para MCU JSON, Modbus RTU/TCP, simulação/HIL e 15 perfis de hardware.
- **UI responsiva** com abas `Visão geral`, `Telemetria`, `Editor de perfis` e
  `Configuração`, cartão contextual e fallback seguro em modo headless/offscreen.

Detalhamento completo em [`docs/recursos.md`](docs/recursos.md).

## Instalação e execução

Requisitos: Python ≥ 3.10, Linux x86_64. O projeto usa
[uv](https://docs.astral.sh/uv/) (`pyproject.toml` + `uv.lock`).

```bash
uv sync
uv run forno-app
```

Simulação offline (sem Qt) e testes:

```bash
uv run forno-sim profiles/sae4140_normalizacao.json --log-dir /tmp/forno_logs
uv run pytest
```

Sem uv: `pip install -e .` (ou `pip install PySide6 pyserial`). Em pouco espaço,
`uv venv && uv pip install pyside6-essentials pyserial` e
`.venv/bin/python -m forno_app.ui.app`. Mais opções, atalho de menu, CAD, bancada de
sinalização e fluxo de uso em [`docs/uso.md`](docs/uso.md).

## Documentação

- [`docs/uso.md`](docs/uso.md) — instalação, ícone/atalho, fluxo de uso, CAD, simulação e testes.
- [`docs/arquitetura.md`](docs/arquitetura.md) — camadas, máquina de estados, PID, worker/UI, drivers e recuperação.
- [`docs/esquemas.md`](docs/esquemas.md) — JSON de perfil, CSV de telemetria, Modbus RTU e snapshot.
- [`docs/seguranca.md`](docs/seguranca.md) — matriz de falhas, corte físico independente, boas práticas e comissionamento.
- [`docs/firmware.md`](docs/firmware.md) — núcleo C++ embarcado, pinagem de LEDs/baliza/buzzer, Modbus e formato PRF.
- [`docs/recursos.md`](docs/recursos.md) — recursos detalhados e limitações.
- [`docs/perfis.md`](docs/perfis.md) — catálogo comentado dos 74 perfis incluídos.
- [`docs/referencias.md`](docs/referencias.md) — fontes abertas consultadas, o que embasaram e limitações.

## Licença

MIT — ver [`LICENSE`](LICENSE).

# Forno Rampa/Patamar — Controlador PID para forno elétrico

Aplicação desktop Linux (Python + PySide6) com interface de **IHM industrial escura**
para controlar rampas e patamares de fornos elétricos de tratamento térmico:
normalização, recozimento, têmpera, revenido, cementação em caixa, nitretação, alívio
de tensões pós-solda, ferros fundidos, magnésio, zinco, ligas de alumínio,
cobre-berílio, aços especiais e vidros (alívio de tensões, apenas referência). Funciona
offline, com simulador embutido e catálogo aberto indicativo. Versão atual: **v0.9.7**.

![Visão geral da aplicação com o simulador conectado](docs/img/01-visao-geral.png)

> ⚠️ **Segurança primeiro — leia [`docs/seguranca.md`](docs/seguranca.md) antes de ligar
> o forno.** Este software não é certificado e não substitui proteção física
> independente. O forno deve ter **corte físico do aquecedor** (contator comandado por
> termostato de limite independente, fusível e DR), tomada NBR 14136 aterrada e
> comissionamento em bancada. O SSR pode falhar em curto; somente o corte físico
> garante a desenergização.

## Principais recursos

- **Controle PID + SSR zero-crossing** com anti-windup, derivada na medição e
  time-proportioning; máquina de estados `IDLE → RAMP → SOAK → COOL → DONE`, `HOLD` e
  `FAULT` travado até reset manual.
- **Catálogo aberto, famílias e taxonomia navegável**: 109 materiais — 107 ligas
  metálicas (65 delas cadastradas apenas como referência, sem perfil próprio) e 2
  vidros sem perfil — classificados em **ferrosos**, **não ferrosos** e **outros/não
  metais**; 88 perfis, 15 processos e 10 finalidades, com seletor guiado
  (`Finalidade → Processo → Liga → Perfil`), árvore com busca e proveniência
  explícita. Dados **indicativos**: validar em norma/certificado.
- **Segurança e sinalização**: supervisão de sensor, runaway, sobretemperatura e
  comunicação; LEDs, baliza e buzzer com teste de bancada e watchdogs locais.
- **Peça, CAD e escalonamento**: geometria/massa, seção crítica, importação
  STL/DXF/SVG/STEP, ajuste de patamares/rampas e prévia com diffs antes de iniciar.
- **Cementação em caixa** com pré-voo, supervisão multiponto, estimativa de camada,
  checkpoint e retomada manual; ficha de processo HTML/Markdown e relatório CSV.
- **Interface de IHM industrial**: tema escuro de painel de controle (fundo grafite,
  molduras aço e leituras numéricas monoespaçadas), telemetria em estilo de
  instrumento, botões de execução contextuais ao estado, seções recolhíveis e nota
  contextual de próximo passo; tema centralizado em `forno_app/ui/theme.py`.
- **Drivers** para MCU JSON, Modbus RTU/TCP, simulador e HIL; telemetria CSV com
  rotação/retenção e viewport responsivo em abas (Visão geral, Telemetria, Editor de
  perfis e Configuração).

Detalhes em [`docs/recursos.md`](docs/recursos.md).

## Capturas e guia de uso

O [tour visual e guia de uso](docs/uso.md#tour-visual-e-capturas-de-tela) traz
capturas reais da aplicação com o tema de IHM industrial (Visão geral, catálogo
guiado e árvore, cementação, telemetria, editor de perfis, configuração e bancada de
sinalização) e explica o fluxo passo a passo, incluindo CAD, simulação offline e
testes.

## Início rápido

Requisitos: Python ≥ 3.10, Linux x86_64 e [uv](https://docs.astral.sh/uv/)
(`pyproject.toml` + `uv.lock`).

```bash
uv sync
uv run forno-app
```

Simulação offline sem Qt e testes:

```bash
uv run forno-sim profiles/sae4140_normalizacao.json --log-dir /tmp/forno_logs
uv run pytest
```

Sem uv: `pip install -e .` (ou instale `PySide6` e `pyserial`). Em pouco espaço, veja a
alternativa com `pyside6-essentials` em [`docs/uso.md`](docs/uso.md#instalação).

## Documentação

- [`docs/uso.md`](docs/uso.md) — instalação, tour visual com screenshots, fluxo de uso, CAD, simulação e testes.
- [`docs/recursos.md`](docs/recursos.md) — recursos detalhados e limitações.
- [`docs/seguranca.md`](docs/seguranca.md) — falhas, corte físico independente e comissionamento.
- [`docs/arquitetura.md`](docs/arquitetura.md) — camadas, controle, worker/UI, drivers e recuperação.
- [`docs/esquemas.md`](docs/esquemas.md) — JSON de perfil, CSV de telemetria, Modbus RTU e snapshot.
- [`docs/firmware.md`](docs/firmware.md) — núcleo C++ embarcado, pinagem e protocolo.
- [`docs/perfis.md`](docs/perfis.md) — catálogo comentado dos 88 perfis incluídos.
- [`docs/referencias.md`](docs/referencias.md) — livros, normas, o que embasaram e limitações.
- [`docs/catalogo-mestre.md`](docs/catalogo-mestre.md) — lista mestra de materiais e processos de tratamento térmico.
- [`CHANGELOG.md`](CHANGELOG.md) — versões e notas de lançamento.

## Licença

MIT — ver [`LICENSE`](LICENSE).

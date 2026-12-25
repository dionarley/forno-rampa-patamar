# Changelog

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

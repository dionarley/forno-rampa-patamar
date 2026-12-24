# Referências e origem dos dados indicativos

Voltar ao [README](../README.md).

Este projeto **não distribui nem certifica receitas de tratamento térmico**. Os
perfis de `profiles/` e o catálogo `data/alloys_open/catalog.json` são pontos de
partida indicativos (`is_indicative: true`, `requires_user_validation: true`), com
valores típicos de literatura aberta/didática e das normas citadas de forma genérica
em `standard_ref`. Antes de operar, confirme o material, a espessura, o meio de
resfriamento e a receita na norma vigente (ASTM/ISO/AMS/ASME/AWS), no certificado
do material ou no fabricante.

## Fontes do catálogo

| `source_id` | Fonte declarada | Uso no dataset |
|---|---|---|
| `repo-profiles-indicative` | Perfis de tratamento térmico do próprio repositório | Classificação inicial de ligas, processos, finalidades e perfis já existentes; nomes SAE/AISI/AA/UNS e faixas usuais de literatura aberta. |
| `fontes-metalurgia-aberta` | Apostilas e manuais de metalurgia/tratamento térmico: e-Tec/IFPA, SENAI Mecânica vol. 12, Telecurso 2000, notas UFPR/MMAT-6, manual alemão (43ª ed.) e ASME VIII Div. 1 (1992) comentado, com remissões AWS/BS | Faixas típicas de cementação de aços (SAE 8620, 16MnCr5), têmpera e revenido (SAE 8640), nitretação gasosa, alívio de tensões pós-solda (PWHT), envelhecimento de AA 6063 e solubilização/envelhecimento de Cu-Be (C17200). |

As referências foram usadas de forma **parafraseada**: o repositório guarda apenas
faixas e notas resumidas, sem transcrição integral de tabelas ou receitas
proprietárias. Consulte o documento/norma original e a edição vigente para qualquer
decisão de engenharia.

## O que cada grupo de fontes embasou

- **Aços-carbono e de cementação** (SAE 1020, SAE 8620, 16MnCr5):
  - SAE 1020 é aço baixo carbono (~0,20 % C) de cementação; têmpera direta em água é
    indicada apenas para seções muito finas ou peças já cementadas.
  - SAE 8620: cementação em caixa na faixa de ~900–930 °C, reaquecimento e têmpera em
    óleo (~815–870 °C) e revenido em ~150–200 °C.
  - 16MnCr5 (DIN 1.7131): cementação em ~830–980 °C, têmpera em óleo (~780–820 °C) e
    revenido em ~150–200 °C.
  - A faixa de revenido **250–350 °C** é sinalizada no seletor como atenção
    (`revenido_fragilizacao`) por risco de fragilidade ao revenido.
- **Aços-liga** (SAE 8640): têmpera em óleo por volta de 830–850 °C e revenido de
  ~450–600 °C, com pré-aquecimento em seções grossas.
- **Nitretação gasosa** (SAE 4140): patamar indicativo de 510 °C/30 h em atmosfera
  gasosa, com avisos de toxicidade/explosividade da amônia.
- **Alívio de tensões pós-solda (PWHT)**: temperatura de referência de 595 °C, regra de
  patamar ~1 h/25,4 mm (`soak_rule_min_per_mm` ≈ 2,362 min/mm), taxas de
  aquecimento/resfriamento controladas e atenção a ΔT entre termopares.
- **Alumínio** (AA 6063): solubilização e envelhecimento artificial T6 a ~175 °C por
  ~8 h, após resfriamento em água.
- **Cobre-berílio** (C17200, Cu-Be): solubilização em ~775–1035 °C (perfil indicativo
  em 785 °C/1 h) com resfriamento em água e envelhecimento em ~300–510 °C por 2–5 h
  (perfil indicativo em 315 °C/3 h); avisos explícitos de toxicidade de poeira e
  fumos de berílio.

## Limitações e PDFs não lidos

- Três PDFs digitalizados cujo nome de arquivo começa por `feismo.com-` **não**
  puderam ser usados: não têm texto extraível e não há OCR disponível no ambiente.
  Eles permanecem declarados como não lidos e não embasaram nenhum perfil.
- O catálogo não foi validado contra norma fechada nem contra base proprietária.
  Densidades, faixas térmicas, taxas e tempos são aproximações para pré-visualização
  e planejamento; a validação final exige metalografia/ensaio, certificado do
  material, norma aplicável e comissionamento em bancada com corte físico
  independente (ver [`seguranca.md`](seguranca.md)).
- O `catalog_version` atual é `2026.12-open.2` (35 ligas, 74 perfis, 12 processos e
  10 finalidades). Alterações futuras devem atualizar o dataset e os testes em
  `tests/test_catalog_taxonomy.py`.

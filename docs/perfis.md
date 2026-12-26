Voltar ao [README](../README.md).

# Perfis incluídos

Os 88 perfis abaixo validam no schema atual (`schema_version = 2`; arquivos legados
`schema_version = 1` continuam sendo lidos com valores padrão) e terminam em `DONE` na
simulação headless. Metadados opcionais de processo (`cooling_medium`, `atmosphere`,
`soak_rule_min_per_mm`) aparecem no tooltip/detalhe da árvore e no seletor guiado. São **pontos de partida**: ajuste taxas, patamares e temperaturas
conforme a norma, a seção da peça, o meio de resfriamento e o forno real. O perfil
`sae4140_tempera_oleo_eixo_escalonado.json` é um exemplo completo de `workpiece` +
`scaling_policy` + `gain_profiles` ativos para um eixo maciço Ø50 × 300 mm (~4,62 kg).

## Aços — SAE 4140

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `sae4140_normalizacao.json` | Normalização | 300 °C/h até 870 °C | 45 min | natural até 100 °C |
| `sae4140_recozimento.json` | Recozimento | 300 °C/h até 840 °C | 120 min | controlado 50 °C/h até 300 °C |
| `sae4140_tempera_oleo.json` | Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 850 °C | 20 min + 45 min | natural (retirar a peça e mergulhar em óleo) |
| `sae4140_tempera_oleo_eixo_escalonado.json` | Têmpera (óleo) — eixo Ø50×300 com escalonamento | base 150/200 °C/h limitada a ~123 °C/h por seção/massa | base 20/45 min → ~35/45 min + atraso ~4,9 min | natural (retirar a peça e mergulhar em óleo aquecido/agitado) |
| `sae4140_revenido_550.json` | Revenido 550 °C | 300 °C/h até 550 °C | 60 min | natural até 80 °C |
| `sae4140_alivio_tensoes.json` | Alívio de tensões | 200 °C/h até 620 °C | 60 min | natural até 100 °C |

## Aços — têmpera e revenido (carbono, liga e ferramenta)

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

## Alumínio — solubilização e envelhecimento

Somente as ligas **tratáveis termicamente** — séries **2XXX** (Al-Cu), **6XXX**
(Al-Mg-Si), **7XXX** (Al-Zn-Mg-Cu) e parte da **8XXX** (como Al-Li) — endurecem
por **solubilização seguida de têmpera e envelhecimento** (natural ou artificial,
~150–300 °C). As séries **1XXX, 3XXX, 4XXX e 5XXX** não são tratáveis por
precipitação e endurecem por encruamento; a AA 5083 (5XXX) tem aqui apenas o
perfil de recozimento pleno (O). Classificação conforme **ABNT NBR 12315:2020**,
ASM Handbook Vol. 4E e Teal Sheets. Os perfis representam 2024 (2XXX), 6061 e
6063 (6XXX) e 7075 (7XXX); outras 65 ligas citadas em material técnico de
contexto estão cadastradas no catálogo sem perfil, e qualquer liga tratável
exige perfil próprio pela composição e forma do produto.

Nas ligas de alumínio, a solubilização termina com **retirada imediata da peça e
resfriamento em água** (o forno não executa o *quench*); o envelhecimento artificial
é uma segunda carga no forno. Faixas e tetos são indicativos e dependem da forma do
produto e da espessura — ver [`referencias.md`](referencias.md).

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `aa6061_solubilizacao.json` | AA 6061 — Solubilização (T6) | 200 °C/h até 530 °C | 120 min | retirar e resfriar em água fria |
| `aa6061_envelhecimento_t6.json` | AA 6061 — Envelhecimento T6 | 150 °C/h até 175 °C | 480 min (8 h) | natural até 60 °C |
| `aa7075_solubilizacao.json` | AA 7075 — Solubilização (T6) | 200 °C/h até 470 °C | 120 min | retirar e resfriar em água fria (faixa depende do produto; início de fusão ~477 °C) |
| `aa7075_envelhecimento_t6.json` | AA 7075 — Envelhecimento T6 | 150 °C/h até 120 °C | 1440 min (24 h) | natural até 60 °C |
| `aa2024_solubilizacao.json` | AA 2024 — Solubilização | 200 °C/h até 493 °C | 120 min | retirar e resfriar em água fria (início de fusão ~502 °C) |
| `aa2024_envelhecimento_t6.json` | AA 2024 — Envelhecimento T6 | 150 °C/h até 190 °C | 720 min (12 h) | natural até 60 °C |
| `aa6063_solubilizacao.json` | AA 6063 — Solubilização (T6) | 200 °C/h até 525 °C | 120 min | retirar e resfriar em água fria |
| `aa6063_envelhecimento_t6.json` | AA 6063 — Envelhecimento T6 | 150 °C/h até 175 °C | 480 min (8 h) | natural até 60 °C |

> ⚠️ **Segurança na têmpera e na solubilização**: óleo quente, água e peças a
> 500–1020 °C representam risco de queimadura e incêndio. Use EPI adequado
> (luvas, avental, protetor facial), recipientes e extintores apropriados, e
> mantenha o óleo de têmpera longe de umidade e dentro da faixa de uso. Após o
> resfriamento, seque as peças de alumínio antes de voltar ao forno para o
> envelhecimento (umidade dentro do forno é perigosa).
>
> ⚠️ **Termopares e precisão para alumínio**: um termopar calibrado de **0,5% ISO
> (~±2,7 °C em 540 °C) é pouco** para solubilização/envelhecimento. Use cadeia de
> medição mais precisa (sensor + transmissor/controlador com exatidão declarada e
> calibração rastreável) e forno de **convecção forçada**. Em aplicações cobertas
> pelo **AMS 2770R**, o forno deve atender à **AMS 2750H** com **SAT/TUS**:
> Classe 2 (**±6 °C**) na solubilização e no envelhecimento e Classe 1
> (**±3 °C**, acima de 149 °C) no envelhecimento de 7049/7149/7249/7050. Como
> **prática recomendada**, célula dedicada busca uniformidade ~**±5 °C** e
> gradiente **≤±3 °C**, com transferência ao tanque de água em **≤7 s** (na
> AMS 2770R, atraso de têmpera de **5–15 s** conforme liga, produto e espessura).
> A resolução de 0,25 °C do MAX31855 não é exatidão (datasheet: ±2 °C para tipo K
> entre -200 e +700 °C): ele não qualifica o processo.

## Ligas aeronáuticas — aços PH/300M, superligas de níquel e titânio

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

## Ligas navais — cobre-níquel, bronzes, inox, aços HY, Monel e alumínio 5083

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

## Aços de cementação, nitretação e alívio de tensões pós-solda

Perfis novos embasados em livros e normas (ASM Handbook, Heat Treater's Guide,
ASM Specialty Handbooks e normas ASTM/SAE AMS) — ver [`referencias.md`](referencias.md). O SAE 1020 (`sae1020_*`) é aço de cementação
(~0,20 % C): a têmpera direta em água só se aplica a seções muito finas ou peças já
cementadas — para o ciclo típico, cemente em caixa, tempere e revina a 150–200 °C.
SAE 8620 e 16MnCr5 também são aços de cementação (não de têmpera direta de núcleo);
os arquivos do 16MnCr5 usam o prefixo `din_16mncr5_*`.

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `sae8620_cementacao_caixa.json` | SAE 8620 — Cementação em caixa | 150 °C/h até 925 °C | 480 min (8 h) | natural até 80 °C; retirar da caixa e seguir para têmpera em óleo |
| `sae8620_tempera_oleo.json` | SAE 8620 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 850 °C | 20 min + 40 min | retirar e resfriar em óleo |
| `sae8620_revenido_180.json` | SAE 8620 — Revenido 180 °C | 250 °C/h até 180 °C | 120 min (2 h) | natural até 80 °C |
| `sae8640_tempera_oleo.json` | SAE 8640 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 840 °C | 20 min + 40 min | retirar e resfriar em óleo aquecido/agitado |
| `sae8640_revenido_550.json` | SAE 8640 — Revenido 550 °C | 200 °C/h até 550 °C | 120 min (2 h) | natural até 80 °C |
| `sae4140_nitretacao_gas.json` | SAE 4140 — Nitretação gasosa (510 °C) | 150 °C/h até 510 °C | 1800 min (30 h) | natural até 80 °C (atmosfera gasosa; exaustão/queimador) |
| `sae1020_alivio_tensoes_solda.json` | SAE 1020 — Alívio de tensões pós-solda (PWHT P1) | 220 °C/h até 595 °C | 60 min (~1 h/25,4 mm; regra 2,362 min/mm) | controlado 275 °C/h até 150 °C |
| `din_16mncr5_cementacao_caixa.json` | 16MnCr5 — Cementação em caixa | 150 °C/h até 900 °C | 480 min (8 h) | natural até 80 °C; retirar da caixa e seguir para têmpera em óleo (780–820 °C) |
| `din_16mncr5_tempera_oleo.json` | 16MnCr5 — Têmpera (óleo) | 150 °C/h até 650 °C; 200 °C/h até 800 °C | 20 min + 30 min | retirar e resfriar em óleo |
| `din_16mncr5_revenido_180.json` | 16MnCr5 — Revenido 180 °C | 250 °C/h até 180 °C | 120 min (2 h) | natural até 80 °C |

> ⚠️ **Segurança — aços de cementação, nitretação e PWHT**:
> - **Aço de cementação**: SAE 1020, SAE 8620 e 16MnCr5 não são aços de têmpera
>   direta de núcleo. O ciclo típico é cementação em caixa + têmpera em óleo (água
>   apenas para seções muito finas/peças cementadas) + revenido 150–200 °C.
> - **Fragilidade ao revenido**: evite patamares em 250–350 °C em aços temperados;
>   o seletor alerta `revenido_fragilizacao` no processo de têmpera e revenimento.
>   Prefira ≤200 °C (dureza) ou ≥360–400 °C (tenacidade) conforme o objetivo.
> - **Nitretação gasosa**: a amônia é tóxica/irritante e forma atmosfera
>   combustível/explosiva; exija exaustão/queimador, ventilação, detecção e EPI.
> - **PWHT**: aqueça e resfrie dentro das taxas e monitore ΔT entre termopares;
>   valide espessura, material e norma aplicável (ASME VIII/AWS/BS) antes de operar.

## Alumínio geral e cobre-berílio

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `aa6063_envelhecimento_t6.json` | AA 6063 — Envelhecimento T6 | 150 °C/h até 175 °C | 480 min (8 h) | natural até 60 °C (após solubilização a ~525 °C e resfriamento em água) |
| `c17200_solubilizacao.json` | C17200 (Cu-Be) — Solubilização | 200 °C/h até 785 °C | 60 min | retirar e resfriar em água (forno aguarda 60 °C) |
| `c17200_envelhecimento.json` | C17200 (Cu-Be) — Envelhecimento | 150 °C/h até 315 °C | 180 min (3 h) | natural até 80 °C |

> ⚠️ **Segurança — cobre-berílio (C17200)**: poeira e fumos de berílio são
> **tóxicos** (risco respiratório/crônico). Use exaustão/filtro absoluto e EPI,
> limpe/desengraxe a peça antes do ciclo e confirme os limites de exposição
> aplicáveis. O berílio exige validação do procedimento com o fabricante/certificado.

## Ferros fundidos, maraging, aço rápido, magnésio e zinco

Perfis indicativos para as lacunas da lista mestra, embasados em ASM Handbook (Vol.
4A/4D/4E), Heat Treater's Guide: Irons and Steels / Nonferrous Alloys, ASM Specialty
Handbooks e normas ASTM/AMS (A48, A536, A600, B86, B90/B91, B93/B94, AMS 6514/6515).
Faixas e tempos dependem da seção, do grau e do produto: confirme sempre no
certificado e na norma aplicável.

| Arquivo | Perfil | Rampa | Patamar | Resfriamento |
|---|---|---|---|---|
| `fc250_alivio_tensoes.json` | FC 250 (ferro fundido cinza) — Alívio de tensões | 100 °C/h até 600 °C | 120 min | controlado 50 °C/h até 200 °C |
| `fc250_recozimento.json` | FC 250 (ferro fundido cinza) — Recozimento | 100 °C/h até 740 °C | 120 min | controlado 50 °C/h até 200 °C |
| `fcd450_alivio_tensoes.json` | FCD 450 (ferro fundido nodular) — Alívio de tensões | 80 °C/h até 540 °C | 120 min | controlado 50 °C/h até 200 °C |
| `fcd450_recozimento.json` | FCD 450 (ferro fundido nodular) — Recozimento ferritizante | 80 °C/h até 710 °C | 120 min | controlado 50 °C/h até 200 °C |
| `az31b_alivio_tensoes.json` | AZ31B (magnésio) — Alívio de tensões | 100 °C/h até 150 °C | 60 min | ao ar até 60 °C |
| `az31b_recozimento.json` | AZ31B (magnésio) — Recozimento pleno | 100 °C/h até 345 °C | 60 min | controlado 50 °C/h até 100 °C |
| `az91d_solubilizacao.json` | AZ91D (magnésio) — Solubilização T4 | 100 °C/h até 413 °C | 960 min (16 h) | ao ar até 60 °C |
| `az91d_envelhecimento_t6.json` | AZ91D (magnésio) — Envelhecimento T6 | 100 °C/h até 168 °C | 960 min (16 h) | ao ar até 60 °C |
| `zamak3_estabilizacao.json` | Zamak 3 (Zn-Al) — Estabilização dimensional | 50 °C/h até 100 °C | 240 min (4 h) | ao ar até 60 °C |
| `maraging300_solubilizacao.json` | Maraging 300 (18Ni) — Solubilização | 150 °C/h até 815 °C | 60 min | ao ar até 60 °C |
| `maraging300_envelhecimento.json` | Maraging 300 (18Ni) — Envelhecimento | 100 °C/h até 480 °C | 300 min (5 h) | ao ar até 60 °C |
| `m2_tempera.json` | AISI M2 (aço rápido) — Têmpera | 200 °C/h até 450 e 850 °C; 150 °C/h até 1050 °C; 100 °C/h até 1190 °C | 15 + 15 + 10 + 2 min | retirar e resfriar em óleo aquecido/ar forçado/banho de sal |
| `m2_revenido.json` | AISI M2 (aço rápido) — Revenido 550 °C | 150 °C/h até 550 °C | 120 min (repetir 2–3×) | ao ar até 60 °C |

> ⚠️ **Segurança — novos grupos**:
> - **Magnésio (AZ31B/AZ91D)**: magnésio e aparas finas são **inflamáveis**; use
>   atmosfera protetora/inerte validada, mantenha a carga seca e livre de óleo,
>   afaste fontes de ignição e **nunca aplique água** sobre magnésio em chamas. Não
>   ultrapasse ~400 °C sem procedimento específico. Fundidos sob pressão de AZ91D
>   podem empolar/trincar na solubilização; valide com o fabricante.
> - **AISI M2**: a austenitização fica muito próxima do início de fusão (1190–1220 °C);
>   no forno resistivo o perfil para em **1190 °C e teto de 1200 °C**. Faça os
>   pré-aquecimentos, retire e tempere imediatamente em óleo aquecido/ar/banho de sal e
>   revina 2–3× a 540–560 °C. Nunca use patamares de revenido em 250–350 °C.
> - **Ferros fundidos e zinco**: aqueça e resfrie lentamente peças fundidas (risco de
>   distorção/trinca). Ligas de zinco **não** recebem solubilização nem têmpera; o
>   Zamak 3 usa apenas estabilização (~100 °C) e não deve exceder ~120 °C.
> - **Maraging 300 e ADI**: maraging usa solubilização ~815–845 °C + envelhecimento
>   480–510 °C (não é têmpera/revenido de aço-carbono); ADI exige austêmpera em banho
>   de sal externo ao forno resistivo e **não** tem perfil neste catálogo.

Veja também: [Recursos](recursos.md) · [Uso](uso.md) · [Referências](referencias.md) · [Segurança](seguranca.md).

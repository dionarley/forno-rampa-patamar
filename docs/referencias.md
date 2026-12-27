# Referências, livros e normas

Voltar ao [README](../README.md).

Este projeto **não distribui nem certifica receitas de tratamento térmico**. Os
perfis de `profiles/` e o catálogo `data/alloys_open/catalog.json` são pontos de
partida indicativos (`is_indicative: true`, `requires_user_validation: true`), com
valores típicos de **livros, handbooks e normas**. A bibliografia do projeto é
restrita a obras de referência e normas técnicas. Antes de operar, confirme o material, a espessura, o meio de resfriamento e a receita na norma
vigente (ASTM/ISO/AMS/ASME/AWS), no certificado do material ou no fabricante.

A lista mestra de famílias de materiais e processos cobertos pelas obras de
referência está em [`catalogo-mestre.md`](catalogo-mestre.md).

## Fontes do catálogo

| `source_id` | Fonte declarada | Uso no dataset |
|---|---|---|
| `repo-profiles-indicative` | Perfis de tratamento térmico do próprio repositório | Classificação inicial de ligas, processos, finalidades e perfis já existentes; nomes SAE/AISI/AA/UNS e faixas típicas indicativas baseadas em ASM Handbook, Heat Treater's Guide e ASM Specialty Handbooks. |
| `livros-normas-metalurgia` | **ASM Handbook Vol. 4 (1991) e Vol. 4A–4F**; **Heat Treater's Guide: Practices and Procedures for Irons and Steels** (Chandler, 2. ed., 1995) e **for Nonferrous Alloys** (Chandler, 1996); **ASM Specialty Handbooks** (Aluminum, Copper, Nickel/Cobalt, Magnesium, Stainless Steels, Tool Materials, Cast Irons, Carbon and Alloy Steels, Heat-Resistant Materials); **Chiaverini, Aços e Ferros Fundidos**; normas ASTM, SAE AMS, ISO, EN, ABNT, ASME e AWS aplicáveis | Faixas típicas de cementação de aços (SAE 8620, 16MnCr5), têmpera e revenido (SAE 8640, aço rápido AISI M2), nitretação gasosa, alívio de tensões pós-solda (PWHT), solubilização/envelhecimento de Cu-Be (C17200) e maraging 300, ferros fundidos (FC 250, FCD 450), magnésio (AZ31B, AZ91D) e estabilização de Zamak 3. |
| `aluminio-normas-oficiais` | The Aluminum Association **Teal Sheets (dez/2025)**; **SAE AMS 2770R/2772H/2771F/2658E/2750H**; **ASTM B918/B917, B209/B211/B221/B247, B557, E18, E1004**; **ISO 209:2007** e **ISO 2107:2023**; **EN 573-3:2026** e **EN 515:2017**; **ABNT NBR 12315:2020**; **ASM Handbook Vol. 4E (2016)**; **Heat Treater's Guide: Nonferrous Alloys (Chandler, 1996)**; **ASM Specialty Handbook: Aluminum (Davis, 1993)**; **Handbook of Aluminum Vol. 7 (Totten/MacKenzie, 2003)**; **ASM Handbook Vol. 3 — Alloy Phase Diagrams (1992)**; **ANSI H35.1/H35.2** e **ASTM B917/B917M** para fundidos; contexto de condutores em **Aluminum Electrical Conductor Handbook** (The Aluminum Association), sem valores térmicos incorporados | Conferência de designação, densidade nominal, faixas típicas de solubilização/envelhecimento, limites de segurança e rastreabilidade das ligas de alumínio (AA 2024, 5083, 6061, 6063 e 7075) e cadastro nominal, sem valores térmicos, das demais ligas citadas em material técnico de contexto (65 ligas sem perfil). |
| `livros-normas-vidros-ceramicas` | **ASM Engineered Materials Handbook Vol. 4: Ceramics and Glasses (1991)**; **ASTM C336** e **ASTM C598** (annealing point e strain point de vidros); **ISO 7884-4** e **ISO 7884-7**; **ISO 3585** (vidro borossilicato 3.3) | Referência qualitativa e faixas típicas indicativas de densidade e região de annealing/strain para os vidros soda-lima e borossilicato 3.3, **sem criar perfis de forno**: os valores dependem da composição, geometria e fabricante e exigem validação. |

As referências foram usadas de forma **parafraseada**: o repositório guarda apenas
faixas e notas resumidas, sem transcrição integral de tabelas ou receitas
proprietárias. Consulte o livro ou a norma original e a edição vigente para
qualquer decisão de engenharia.

## Livros e handbooks de referência

| Obra | Edição / identificação | Escopo usado |
|---|---|---|
| **ASM Handbook, Vol. 4 — Heat Treating** | ASM International, 1991 | Obra-base histórica de tratamento térmico de aços, ferros fundidos, ligas não ferrosas e processos. |
| **ASM Handbook, Vol. 4A — Steel Heat Treating Fundamentals and Processes** | ASM International, 2013; ISBN 978-1-62708-011-8 | Fundamentos, têmpera, revenimento, austêmpera/martêmpera, cementação, carbonitretação, nitretação, boretação e endurecimento superficial de aços. [Sumário oficial](https://www.asminternational.org/wp-content/uploads/files/05344G/05344G-toc.pdf) |
| **ASM Handbook, Vol. 4B — Steel Heat Treating Technologies** | ASM International, 2014 | Fornos, atmosferas, controle de processo, vácuo, banhos de sal, leito fluidizado, indução, distorção e solução de problemas. |
| **ASM Handbook, Vol. 4C — Induction Heating and Heat Treatment** | ASM International, 2014 | Aquecimento e têmpera por indução, bobinas, fontes, controle, modelagem e aplicações industriais. |
| **ASM Handbook, Vol. 4D — Heat Treating of Irons and Steels** | ASM International, 2014; ISBN 978-1-62708-066-8 | Práticas por família de aços (carbono, baixa liga, ferramenta, inox, PH, alta resistência), ferros fundidos, PIM e PM. [Sumário oficial](https://www.asminternational.org/wp-content/uploads/files/19548433/19548433-toc.pdf) |
| **ASM Handbook, Vol. 4E — Heat Treating of Nonferrous Alloys** | ASM International, 2016; ISBN 978-1-62708-112-2 | Alumínio, cobre, níquel/cobalto, titânio, magnésio, ligas de baixo ponto de fusão, urânio e compósitos de matriz metálica. [Sumário oficial](https://toc.library.ethz.ch/objects/pdf03/e01_1-62708-112-7_01.pdf) |
| **ASM Handbook, Vol. 4F — Quenchants and Quenching Technology** | ASM International, 2024; ISBN 978-1-62708-448-2 (impresso), 978-1-62708-450-5 (eletrônico) | Meios de têmpera, curvas de resfriamento, óleos, polímeros, sais, água, gases, martêmpera, austêmpera, têmpera intensiva e distorção. [Sumário oficial](https://asminternational.org/wp-content/uploads/2024/01/asmhb_v04F_06054G_toc.pdf) |
| **Heat Treater's Guide: Practices and Procedures for Irons and Steels** | Harry Chandler (ed.), 2. ed., ASM International, 1995; ISBN 0-87170-520-6 | Práticas indicativas por tipo de aço (carbono, liga, ferramenta, inox, ultra-alta resistência), ferros fundidos e PIM. [Sumário oficial](https://www.asminternational.org/wp-content/uploads/files/06400G/06400G-toc.pdf) |
| **Heat Treater's Guide: Practices and Procedures for Nonferrous Alloys** | Harry Chandler (ed.), ASM International, 1996; ISBN 0-87170-565-6 | Práticas indicativas por liga de superligas, níquel, cobalto, ferro-níquel, alumínio, cobre, magnésio, titânio e zinco. [Sumário oficial](https://www.asminternational.org/wp-content/uploads/files/06325G/06325G-toc.pdf) |
| **ASM Handbook, Vol. 3 — Alloy Phase Diagrams** | ASM International, 1992 (512 p. impressas; Henry, ed.) | Diagramas de fases binários/ternários; embasamento **qualitativo** das relações de fases Al-Cu (eutético a 548,2 °C; solubilidade máxima de 5,65 % Cu), Al-Mg-Si e Al-Zn-Mg que explicam solubilização, fusão eutética inicial e precipitação. Os diagramas são imagens: nenhum valor além do texto introdutório foi extraído numericamente. |
| **Handbook of Aluminum, Vol. 7 — Physical Metallurgy and Processes** | Totten & MacKenzie (eds.), Marcel Dekker, 2003; ISBN 0-8247-0494-0 (1309 p.) | Cap. 19 (Heat Treating Processes and Equipment): recozimento (Tabela 7), solubilização por produto (Tabelas 8–10), tempos de patamar por espessura (Tabela 12) e envelhecimento de trabalhados (Tabela 22); cap. de têmpera (atraso máximo de 5–15 s, uniformidade de forno). Base principal da revisão `2026.12-open.9` dos perfis de alumínio, sempre de forma parafraseada. |
| **ASM Handbook, Vol. 5 — Surface Engineering** | ASM International, 1994 | Preparação de superfície, limpeza, decapagem, passivação e revestimentos, usados como cuidado de pré/pós-tratamento. |
| **ASM Specialty Handbook: Aluminum and Aluminum Alloys** | J. R. Davis (ed.), ASM International, 1993 | Metalurgia, designações, têmperas, tratamento térmico e propriedades de ligas de alumínio. |
| **ASM Specialty Handbook: Copper and Copper Alloys** | J. R. Davis (ed.), ASM International, 2001 | Metalurgia, tratamentos térmicos, recozimento e endurecimento de cobre e ligas de cobre. |
| **ASM Specialty Handbook: Tool Materials** | J. R. Davis (ed.), ASM International, 1995 | Aços-ferramenta, endurecimento, revenimento, revestimentos e seleção. |
| **ASM Specialty Handbook: Heat-Resistant Materials** | J. R. Davis (ed.), ASM International, 1997 | Aços e ligas resistentes a quente e superligas. |
| **ASM Specialty Handbook** — série (Stainless Steels; Cast Irons; Carbon and Alloy Steels; Nickel, Cobalt and Their Alloys; Magnesium and Magnesium Alloys) | J. R. Davis (ed.), ASM International | Obras de consulta por família de material; usadas como referência de conferência, sem transcrição de tabelas. |
| **ASM Engineered Materials Handbook, Vol. 4 — Ceramics and Glasses** | ASM International, 1991; ISBN 978-0-87170-282-1 | Vidros e cerâmicas: estrutura, propriedades, recozimento/alívio de tensões e pontos fixos de viscosidade; referência de conferência para os vidros do catálogo, sem transcrição de tabelas. |
| **ASM Handbook, Vol. 13A — Corrosion: Fundamentals, Testing, and Protection** | ASM International, 2003 (Cramer & Covino, eds.) | Consulta periférica de contexto de corrosão (sensibilização e corrosão sob tensão de Al-Mg/Al-Zn-Mg); **nenhum valor térmico incorporado** ao catálogo. |
| **ASM Metals Handbook, Vol. 15 — Casting** (9. ed.) | ASM International, 1988 (2. impressão, 1992) | Consulta periférica sobre fundição e ligas fundidas; os fundidos de alumínio continuam **sem perfil** no catálogo. |
| **ASM Handbook, Vol. 19 — Fatigue and Fracture** | ASM International, 1996 | Consulta periférica de contexto de fadiga/fratura; sem valores incorporados. |
| **Aluminum Electrical Conductor Handbook** | The Aluminum Association (exemplar digital sem página de direitos legível; OCR ruidoso) | Contexto de ligas condutoras (AA 1350, 6201, 6101, 6063/6061 etc.); usado apenas para a nota de AA 1350, **sem incorporar valores térmicos**. Não se afirma edição/ano não legível no exemplar. |
| **ASM Handbook, Vol. 7 — Powder Metallurgy** (9. ed.) | ASM International (exemplar digital só com imagens, sem camada de texto) | **Não utilizado**: sem extração confiável de texto. Registrado apenas para constar o exame feito nos downloads. Os catálogos comerciais ASM (2016; 2026-27) também foram examinados e não são obras técnicas de tratamento térmico. |
| **Chiaverini, Vicente — Aços e Ferros Fundidos: características gerais, tratamentos térmicos, principais tipos** | 7. ed., São Paulo: ABM, 2005 | Obra clássica brasileira de aços e ferros fundidos; referência bibliográfica de conferência. |
| **Chiaverini, Vicente — Tecnologia Mecânica: processos de fabricação e tratamento** | 2. ed., São Paulo: McGraw-Hill | Obra clássica de processos de fabricação e tratamento; referência bibliográfica de conferência. |
| **Chiaverini, Vicente — Tratamento Térmico das Ligas Metálicas** | São Paulo: ABM, 2003/2008, 272 p.; ISBN 85-86778-62-1 / 8586778621 | Referência bibliográfica geral. O exemplar completo não foi obtido; ver ressalva abaixo. |

### Chiaverini completo: tentativa de obtenção e limitação

O livro *Tratamento Térmico das Ligas Metálicas* (272 p., ABM) é catalogado em
bibliotecas brasileiras e citado em ementas de cursos, mas **não foi localizado
um exemplar completo em fonte legal aberta**. A cópia digital examinada tem 240
páginas e termina na p. 239 (capítulo XIII, aços inoxidáveis): **não contém o
capítulo XIV** (metais não ferrosos e alumínio, a partir de ~p. 241). O outro arquivo encontrado é apenas um resumo promocional de duas
páginas, sem tabelas ou parâmetros numéricos. Por isso, nenhum valor de alumínio
do catálogo foi atribuído a Chiaverini; para consultar o capítulo XIV é
necessário obter o exemplar completo junto à ABM ou a uma biblioteca. As faixas
indicativas de alumínio foram conferidas em **ASM Handbook Vol. 4E**, **Heat
Treater's Guide: Nonferrous Alloys**, **ASM Specialty Handbook: Aluminum**,
**Handbook of Aluminum Vol. 7** e **ASM Handbook Vol. 3** e nas
normas AMS/ASTM/ISO/EN listadas abaixo.

## Normas técnicas

### Alumínio e ligas de alumínio

| Norma/fonte | Escopo | Observação |
|---|---|---|
| **The Aluminum Association — Teal Sheets (dez/2025)** | Designações e limites de composição química de ligas trabalhadas; densidades nominais. | [PDF oficial](https://www.aluminum.org/sites/default/files/2026-01/Teal%20Sheets%20December%202025.pdf) · [página oficial](https://www.aluminum.org/teal-sheets) |
| **ISO 209:2007** | Composição química de produtos trabalhados de alumínio e suas ligas. | [ISO](https://www.iso.org/standard/40760.html) |
| **ISO 2107:2023** | Designações de têmpera para produtos trabalhados de alumínio. | [ISO](https://www.iso.org/standard/85023.html) |
| **EN 573-3:2026** | Composição química de produtos trabalhados (substitui 2019+A2:2023). | Confirmar edição vigente no CEN/BSI. |
| **EN 515:2017** | Designações de têmpera para produtos trabalhados. | [BSI](https://knowledge.bsigroup.com/products/aluminium-and-aluminium-alloys-wrought-products-temper-designations-1) |
| **ABNT NBR 6834:2000** | Classificação da composição química do alumínio e suas ligas. | [Normas.com.br](https://www.normas.com.br/visualizar/abnt-nbr-nm/61/abnt-nbr6834-aluminio-e-suas-ligas-classificacao-da-composicao-quimica) |
| **ABNT NBR 12315:2020** | Ligas de alumínio trabalháveis — tratamento térmico — requisitos (recozimento, solubilização e envelhecimento). | [Normas.com.br](https://normas.com.br/visualizar/abnt-nbr-nm/6317/abnt-nbr12315-ligas-de-aluminio-trabalhaveis-tratamento-termico-requisitos) · confirmar edição vigente; usada também para a classificação das séries tratáveis e não tratáveis. |
| **SAE AMS 2770R-2020** | Tratamento térmico de peças de ligas trabalhadas de alumínio. | [SAE](https://www.sae.org/standards/ams2770r-heat-treatment-wrought-aluminum-alloy-parts) · classe mínima de forno (TUS/AMS 2750H): Classe 2 (±6 °C) para solubilização e envelhecimento; Classe 1 (±3 °C, acima de 149 °C) para envelhecimento de 7049/7149/7249/7050; atraso de têmpera de 5–15 s conforme liga, produto e espessura. |
| **SAE AMS 2772H-2023** | Tratamento térmico de matéria-prima de alumínio trabalhado pelo produtor. | [SAE](https://www.sae.org/standards/ams2772h-heat-treatment-aluminum-alloy-raw-stock) |
| **SAE AMS 2771F-2017** | Tratamento térmico de fundidos de alumínio. | [SAE](https://www.sae.org/standards/ams2771f-heat-treatment-aluminum-alloy-castings) |
| **SAE AMS 2658E-2026** | Critérios de aceitação por dureza e condutividade elétrica em peças de alumínio trabalhado. | [SAE](https://www.sae.org/standards/ams2658e-hardness-conductivity-inspection-wrought-aluminum-alloy-parts) |
| **SAE AMS 2750H-2024** | Pirometria: sensores, instrumentação, classes de forno, SAT e TUS. | [SAE Mobilus](https://saemobilus.sae.org/standards/ams2750h-pyrometry) · aplicável ao alumínio via AMS 2770R/2771F/2772H; para solubilização/envelhecimento, precisão de 0,5% (~±2,7 °C em 540 °C) é insuficiente — use cadeia calibrada e rastreável e SAT/TUS. |
| **ASTM B918/B918M-20a** | Prática para tratamento térmico de ligas trabalhadas de alumínio. | [ASTM](https://store.astm.org/b0918_b0918m-20a.html) |
| **ASTM B917/B917M-12(2020)** | Prática para tratamento térmico de fundidos de alumínio. | [ASTM](https://www.astm.org/b0917-b0917m-12r20.html) |
| **ASTM B209/B211/B221/B247** | Produtos: chapas/placas, barras/hastes, extrudados e forjados. | Confirmar a especificação do produto. |
| **ASTM B557-15(2023)** | Ensaio de tração em alumínio e magnésio. | [ASTM](https://www.astm.org/b0557-15.html) |
| **ASTM E18-25 / ISO 6508-1:2023** | Dureza Rockwell. | Confirmar escala e edição vigente. |
| **ASTM E1004** | Condutividade elétrica por correntes parasitas. | Usada em conjunto com AMS 2658E. |
| **ASTM B597-92(1998)** | Prática antiga de tratamento térmico de alumínio. **Retirada em 2002** — não usar como norma vigente. | Confirmado no catálogo ASTM. |

**Escopo bibliográfico:** as faixas típicas de alumínio são conferidas
exclusivamente em livros, handbooks e normas: **ASM Handbook Vol. 4E**,
**Heat Treater's Guide: Nonferrous Alloys**, **ASM Specialty Handbook:
Aluminum**, **Handbook of Aluminum Vol. 7 (cap. 19)**,
**ASM Handbook Vol. 3 (fase Al-Cu, qualitativo)**, **ABNT NBR 12315:2020**,
**AMS 2770R/2772H/2771F** e **ASTM B918/B917**. A classificação adotada segue a família de designação: séries
**2XXX** (Al-Cu), **6XXX** (Al-Mg-Si) e **7XXX** (Al-Zn-Mg-Cu), além de parte
da **8XXX** (por exemplo, Al-Li), são tratáveis termicamente por solubilização
seguida de têmpera e envelhecimento (natural ou artificial); as séries **1XXX**,
**3XXX**, **4XXX** e **5XXX** são consideradas não tratáveis termicamente e
endurecem por encruamento. A classificação é geral para ligas trabalhadas; a
ABAL divulga esse resumo em material técnico, mas a referência normativa
registrada aqui é a **ABNT NBR 12315:2020**, complementada pelo **ASM Handbook
Vol. 4E** e pelo **Teal Sheets**. A observação sobre a insuficiência de 0,5%
(~±2,7 °C) e as práticas de convecção forçada (±5 °C, gradiente ≤±3 °C) e
transferência ≤7 s foram motivadas por material técnico da ABAL/Alumínio 100%,
usado apenas como contexto; não integra a bibliografia formal, restrita a livros,
handbooks e normas. A página técnica da Infomet foi usada somente para
identificar nomes de ligas candidatas: as 65 ligas acrescentadas ao catálogo
entraram sem perfil e sem valores térmicos, com aviso explícito de que os
números da página (como a faixa de solubilização atribuída ao 7050) não foram
conferidos nem incorporados.

### Vidros e não metais

| Norma/fonte | Escopo | Observação |
|---|---|---|
| **ASTM C336** | *Standard Test Method for Annealing Point and Strain Point of Glass by Fiber Elongation* — determinação dos pontos de recozimento (annealing) e de strain por alongamento de fibra. | Usada como referência de método/norma para a região típica dos vidros; confirmar edição vigente. |
| **ASTM C598** | *Standard Test Method for Annealing Point and Strain Point of Glass by Beam Bending* — determinação por flexão de viga. | Alternativa à C336; confirmar edição vigente e aplicabilidade ao vidro. |
| **ISO 7884-4:1987** | *Glass — Viscosity and viscometric fixed points — Part 4: Determination of viscosity by beam bending*. | Referência de viscosidade/pontos fixos; conferir edição e escopo. |
| **ISO 7884-7:1987** | *Glass — Viscosity and viscometric fixed points — Part 7: Determination of annealing point and strain point by beam bending*. | Referência para annealing/strain point; usada de forma indicativa. |
| **ISO 3585** | *Borosilicate glass 3.3 — Properties*. | Propriedades típicas do vidro borossilicato 3.3; confirmar edição vigente e ficha do fabricante. |

Os valores de densidade e as regiões típicas de annealing/strain dos dois vidros
do catálogo (`Vidro_SodaLime` e `Vidro_Borosilicato_3_3`) são **indicativos** e
não constituem receita de forno: não há perfil cadastrado, e qualquer ciclo exige
validação em ASM Engineered Materials Handbook Vol. 4, ASTM C336/C598, ISO
7884-7/ISO 3585, certificado/ficha do fabricante e teste em amostra devido ao
risco de choque térmico/trinca.

### Aços, ferros fundidos, ligas não ferrosas e processos

| Norma/fonte | Escopo | Observação |
|---|---|---|
| **ASTM A29 / ASTM A322** | Barras e forjados de aço-carbono e de baixa liga. | Usadas para confirmar especificação do produto; a receita térmica vem do livro/norma de tratamento. |
| **ASTM A681** | Aços-ferramenta (composição e requisitos de produto). | Confirmar classe (D, H, O etc.) e certificado. |
| **ASTM A600** | Aço rápido (composição e requisitos de produto), incluindo AISI M2. | Confirmar classe e certificado; a receita térmica vem do ASM/Heat Treater's Guide. |
| **ASTM A48/A48M e ASTM A536** | Ferros fundidos cinza (A48) e nodular (A536). | Confirmar grau/classe (FC 250 / ASTM A48 Classe 40; FCD 450 / ASTM A536 65-45-12) e certificado. |
| **ASTM B90/B91, B93/B94 e B86** | Magnésio trabalhado (B90/B91) e fundido (B93/B94); zinco para fundição sob pressão (B86). | Confirmar produto/liga (AZ31B, AZ91D, Zamak 3) e certificado. |
| **SAE AMS 6514 / AMS 6515** | Aço maraging 300 (18Ni) — produto e requisitos. | Usadas com ASM/Heat Treater's Guide para solubilização e envelhecimento; confirmar dureza-alvo e seção. |
| **ASTM A240 / ASTM A564** | Chapas/placas inoxidáveis (A240); barras e forjados de inox endurecível por precipitação (A564). | Confirmar produto e condição de fornecimento. |
| **SAE AMS 2750H-2024** | Pirometria e qualificação de fornos. | Aplicável a qualquer família; requisito de sistema de qualidade. |
| **SAE AMS 2759 e AMS 2759/1, /2, /3** | Requisitos gerais e específicos de tratamento térmico de peças de aço. | AMS 2759/1 (carbono e baixa liga), /2 (alta resistência) e /3 (PH, maraging e endurecimento secundário). |
| **SAE AMS 5643 / AMS 5659** | 17-4PH / 15-5PH (produto e práticas de solubilização e envelhecimento). | Confirmar condição H900/H1025 etc. e seção crítica. |
| **SAE AMS 5731 / 5732 / 5737** | Aço A286 (superliga ferro-níquel). | Usadas com ASM/HTG para solubilização e envelhecimento. |
| **SAE AMS 5662 / 5663** | Inconel 718 (níquel-ferro). | Usadas com ASM/HTG para solubilização e envelhecimento duplo. |
| **SAE AMS 6414 / 6415 / 6417 / 6419** | Aços de alta resistência 4340 e 300M. | Confirmar o FAM exato e a especificação do produto. |
| **SAE AMS 4676 / ASTM B865** | Monel K-500. | Confirmar produto (barra, forjado, arame). |
| **ASTM B164 / ASTM B564** | Monel 400 (barra/forjado). | Confirmar especificação do produto. |
| **ASTM B21 / B171 / B466 / B148** | Latão naval, cobre-níquel e bronzes fundidos. | C46400, C70600/C71500 e C95800. |
| **ASTM B194 / B196 / B197 / B953** | Cobre-berílio C17200 (produto e prática de tratamento térmico). | A prática B953 cobre solubilização e envelhecimento. |
| **SAE AMS 4533 / 4534 / 4535 / 4650 / 4651** | Cobre-berílio em diferentes formas e condições. | Confirmar o AMS conforme o produto forjado usinado. |
| **MIL-S-16216 / MIL-S-23008** | Aços navais HY-80/HY-100 (chapas e requisitos). | Confirmar edição e requisitos de soldagem/tratamento. |
| **EN 1.4404 / 1.4410 / 1.4462** (EN 10088, EN 10028) | Inox austenítico 316L, superduplex 2507 e duplex 2205. | Confirmar a norma de produto aplicável. |
| **DIN 1.7131 / EN 10084** | Aço de cementação Cr-Mn (16MnCr5). | Confirmar composição e faixa de cementação no certificado/norma. |
| **ASME BPVC Seção VIII, Divisão 1** | Requisitos de alívio de tensões pós-solda (PWHT) em vasos de pressão. | A edição vigente prevalece; valores do perfil são indicativos. |
| **AWS D10.10** | Práticas recomendadas para aquecimento local de soldas (PWHT). | Usada em conjunto com ASME VIII Div. 1 para taxas e ΔT. |
| **ASTM E18 / ISO 6508-1** | Dureza Rockwell. | Inspeção após têmpera e revenimento. |
| **ASTM E1004** | Condutividade elétrica por correntes parasitas. | Aplicada ao alumínio e ligas de cobre quando aplicável. |

## O que cada grupo de fontes embasou

- **Aços-carbono e de cementação** (SAE 1020, SAE 8620, 16MnCr5): **ASM Handbook
  Vol. 4A/4D**, **Heat Treater's Guide: Irons and Steels** e normas de produto
  EN 10084/ASTM A29/A322.
  - SAE 1020 é aço baixo carbono (~0,20 % C) de cementação; têmpera direta em água
    é indicada apenas para seções muito finas ou peças já cementadas.
  - SAE 8620: cementação em caixa na faixa de ~900–930 °C, reaquecimento e têmpera em
    óleo (~815–870 °C) e revenido em ~150–200 °C.
  - 16MnCr5 (DIN 1.7131): cementação em ~830–980 °C, têmpera em óleo (~780–820 °C) e
    revenido em ~150–200 °C.
  - A faixa de revenido **250–350 °C** é sinalizada no seletor como atenção
    (`revenido_fragilizacao`) por risco de fragilidade ao revenido.
- **Aços-liga** (SAE 8640): **ASM Handbook Vol. 4A/4D** e **Heat Treater's Guide:
  Irons and Steels** — têmpera em óleo por volta de 830–850 °C e revenido de
  ~450–600 °C, com pré-aquecimento em seções grossas.
- **Nitretação gasosa** (SAE 4140): **ASM Handbook Vol. 4A/4D** e **Heat Treater's
  Guide: Irons and Steels** — patamar indicativo de 510 °C/30 h em atmosfera
  gasosa, com avisos de toxicidade/explosividade da amônia.
- **Alívio de tensões pós-solda (PWHT)**: **ASME BPVC Seção VIII, Divisão 1** e
  **AWS D10.10** — temperatura de referência de 595 °C, regra de patamar
  ~1 h/25,4 mm (`soak_rule_min_per_mm` ≈ 2,362 min/mm), taxas de
  aquecimento/resfriamento controladas e atenção a ΔT entre termopares.
- **Alumínio** (AA 2024, 5083, 6061, 6063 e 7075): **ASM Handbook Vol. 4E**,
  **Heat Treater's Guide: Nonferrous Alloys**, **ASM Specialty Handbook:
  Aluminum** (Tabelas 1–4 de tratamentos típicos), **Handbook of Aluminum
  Vol. 7** (cap. 19, Tabelas 7–10/12/22) e **ASM Handbook Vol. 3**
  (embasamento qualitativo de fases), Teal Sheets 2025, AMS 2770R/2772H e
  ASTM B918/B917. Revisão `2026.12-open.9`: **nenhum alvo, patamar ou teto dos
  9 perfis de alumínio foi alterado** — os valores já estavam dentro das faixas
  das novas fontes; foram corrigidas as descrições/notas para explicitar a
  dependência por forma de produto. Pontos usados de forma indicativa:
  - **AA 2024**: alvo do perfil 493 °C; faixa por produto 488–499 °C (Vol. 7,
    Tabelas 9/10; nominal ~495 °C na Tabela 1 do Specialty) e fusão eutética
    inicial ~502 °C (Vol. 7, Tabela 8) — a faixa 488–507 °C da Tabela 8 do
    Vol. 7 **não** foi adotada como receita, por ficar acima da fusão inicial
    em seu extremo superior. Têmpera em água fria; envelhecimento T6
    ~190–191 °C por 9–10 h em chapa/placa/tubo e 12–13 h em forjados/fio
    (Vol. 7, Tabela 22; Specialty, Tabela 1) — o perfil adota 190 °C/12 h;
    ou T4 natural ≥96 h.
  - **AA 5083**: liga não endurecível por precipitação; recozimento pleno
    ~343–345 °C (Vol. 7, Tabela 7: 650 °F, patamar apenas até equalizar o
    centro da carga, resfriamento não crítico) produz o tempero O e não
    recupera H116/H321.
  - **AA 6061**: solubilização 516–545 °C (produto nu), 516–538 °C (clad),
    516–543 °C (forjado) como referência conservadora (Vol. 4E/HTG); nominal
    530 °C no Specialty (Tabela 2), alvo do perfil. A faixa ampla das
    Tabelas 9/10 do Vol. 7 para 6061 **não** substitui essa referência
    conservadora. Têmpera em água fria; envelhecimento T6 por produto:
    extrudados/forjados ~175 °C/8 h (alvo do perfil), chapa/placa/fio
    ~160 °C/18 h (Specialty, Tabela 2), ~177 °C por 8–10 h (Vol. 7, Tabela 22).
  - **AA 6063**: T6 = solubilização ~520–530 °C (nominal ~520 °C para
    extrudados/tubo trefilado no Specialty, Tabela 2; alvo do perfil 525 °C)
    + têmpera em água fria + envelhecimento ~175 °C/8 h (alternativa
    ~182 °C/6 h).
  - **AA 7075**: solubilização depende do produto — laminado 460–499 °C (chapa
    fina 488–499 °C), extrudado 460–471 °C, forjado 460–477 °C (Vol. 7,
    Tabelas 9/10; nominais no Specialty, Tabela 3: chapa/placa ~480 °C,
    extrudado ~465 °C, forjados ~470 °C); início de fusão ~477 °C para
    extrudados/forjados. O perfil foi corrigido de 485 °C para **470 °C**
    (conservador para extrudados/forjados) e o teto de sobretemperatura foi
    reduzido de 600 °C para 480 °C. Envelhecimento T6 ~120–121 °C por
    23–25 h (perfil: 120 °C/24 h).
  - Densidades nominais conferidas no Teal Sheets 2025: 2024 = 2,78; 5083 = 2,66;
    6061 = 2,70; 6063 = 2,70; 7075 = 2,81 g/cm³.
  - **Classificação térmica (NBR 12315 / ASM Vol. 4E)**: 2024 (2XXX), 6061 e
    6063 (6XXX) e 7075 (7XXX) são tratáveis por solubilização + têmpera +
    envelhecimento; 5083 (5XXX) é não tratável e tem perfil apenas de
    recozimento. Outras ligas 2XXX/6XXX/7XXX/8XXX exigem perfil próprio por
    forma de produto e composição.
  - **Patamares e atraso de têmpera**: o tempo de patamar de solubilização
    conta a partir da recuperação da carga a ~6 °C do alvo e cresce com a
    espessura (Vol. 7, Tabela 12; Specialty, Tabela 4 — p. ex., forno de ar,
    mínimo de 90 min para 0,5–1,0 in e 150 min para 1,5–2,0 in), e o atraso
    máximo até a têmpera é de 5–15 s conforme liga, produto e espessura
    (Specialty, Tabela 4; Vol. 7, cap. 19). Os 120 min dos perfis são ponto de
    partida genérico: confirmar por espessura e forma de produto.
  - **Termopares, forno e qualificação**: para solubilização/envelhecimento de
    alumínio, uma tolerância de **0,5% ISO (~±2,7 °C em 540 °C) é insuficiente**:
    use cadeia de medição calibrada e rastreável e forno de convecção forçada. Em
    aplicações cobertas pelo **AMS 2770R**, o forno deve atender à **AMS 2750H**
    com **SAT/TUS**: Classe 2 (±6 °C) para solubilização e envelhecimento e
    Classe 1 (±3 °C, acima de 149 °C) para envelhecimento de 7049/7149/7249/7050.
    Como prática recomendada, célula dedicada busca uniformidade ~±5 °C e
    gradiente ≤±3 °C; a transferência ao tanque de água deve ser rápida
    (prática ≤7 s; AMS 2770R: 5–15 s conforme liga, produto e espessura). A
    resolução de 0,25 °C do MAX31855 não é exatidão (datasheet: ±2 °C para tipo K
    entre -200 e +700 °C) e não qualifica o processo.
- **Cobre-berílio** (C17200, Cu-Be): **ASM Handbook Vol. 4E**, **Heat Treater's
  Guide: Nonferrous Alloys** e **ASTM B194/B196/B197/B953** — solubilização em
  ~775–1035 °C (perfil indicativo em 785 °C/1 h) com resfriamento em água e
  envelhecimento em ~300–510 °C por 2–5 h (perfil indicativo em 315 °C/3 h);
  avisos explícitos de toxicidade de poeira e fumos de berílio.
- **Ferros fundidos** (FC 250, FCD 450): **ASM Handbook Vol. 4D**,
  **Heat Treater's Guide: Irons and Steels**, **ASM Specialty Handbook: Cast
  Irons** e **ASTM A48/A536** — alívio de tensões típico de cinza 510–650 °C
  (perfil 600 °C) e de nodular não ligado 510–565 °C (perfil 540 °C); recozimento
  ferritizante ~700–760 °C (perfis 740/710 °C). ADI e ferros maleável/branco/ligado
  ficam sem perfil; a austêmpera ADI exige banho de sal externo ao forno resistivo.
- **Magnésio** (AZ31B, AZ91D): **ASM Handbook Vol. 4E**, **Heat Treater's Guide:
  Nonferrous Alloys**, **ASM Specialty Handbook: Magnesium** e **ASTM
  B90/B91/B93/B94** — AZ31B: alívio de tensões ~150 °C por 0,5–1 h e recozimento
  pleno ~345 °C; AZ91D: solubilização ~385–430 °C por 16–24 h (perfil 413 °C/16 h)
  e envelhecimento ~168 °C/16 h. Exigem atmosfera protetora/inerte validada e
  avisos de inflamabilidade/empolação de fundidos sob pressão.
- **Zinco** (Zamak 3): **ASM Handbook Vol. 4E**, **Heat Treater's Guide:
  Nonferrous Alloys**, **Metals Handbook Desk Edition** e **ASTM B86** —
  estabilização dimensional ~100 °C por 3–6 h (perfil 100 °C/4 h), sem
  solubilização nem têmpera; não exceder ~120 °C.
- **Maraging 300 e AISI M2**: **ASM Handbook Vol. 4A/4B/4D**, **Heat Treater's
  Guide: Irons and Steels**, **ASM Specialty Handbook: Tool Materials**, **AMS
  6514/6515** e **ASTM A600** — maraging: solubilização 815–845 °C por ~1 h
  (perfil 815 °C) e envelhecimento 480–510 °C por 3–6 h (perfil 480 °C/5 h);
  AISI M2: austenitização 1190–1220 °C com pré-aquecimentos (perfil 1190 °C, teto
  duro de 1200 °C), têmpera em óleo/ar/sal e revenido 540–560 °C por ~2 h repetido
  2–3× (perfil 550 °C/2 h).
- **Vidros e não metais** (`Vidro_SodaLime`, `Vidro_Borosilicato_3_3`): **ASM
  Engineered Materials Handbook Vol. 4: Ceramics and Glasses**, **ASTM C336/C598**,
  **ISO 7884-4/7884-7** e **ISO 3585** — densidades nominais indicativas de 2500 e
  2230 kg/m³ e regiões típicas de annealing/strain (~530–560/500–510 °C para
  soda-lima; ~560/510 °C e amolecimento ~820 °C para borossilicato 3.3), sem criar
  perfis nem taxas. Os avisos destacam fragilidade, risco de trinca por choque
  térmico e necessidade de validar composição/ficha do fabricante.

## Limitações

- As normas completas AMS/ASTM/ISO/EN/ABNT/ASME/AWS são pagas e não foram
  redistribuídas; o repositório registra apenas faixas resumidas e parafraseadas.
  A forma do produto (laminado, extrudado, forjado ou fundido) e a espessura
  alteram a receita aplicável, o tempo de patamar e o atraso máximo de têmpera.
- O exemplar digital de Chiaverini disponível para exame tinha 240 páginas e
  terminava no capítulo XIII (p. 239), sem o capítulo XIV de metais não ferrosos;
  o resumo promocional de duas páginas não contém dados numéricos. O livro
  completo (272 p.) precisa ser obtido em biblioteca ou junto à ABM.
- Entre os downloads examinados, o arquivo do **ASM Handbook Vol. 14A**
  (metalworking/formação volumétrica) está truncado/corrompido (sem dicionário
  de trailers recuperável) e o do **Vol. 7 — Powder Metallurgy** tem apenas
  imagens, sem camada de texto: **ambos não foram utilizados**. O
  *Aluminum Electrical Conductor Handbook* tem OCR ruidoso e sem página de
  direitos legível (edição não afirmada). Nada disso entra no dataset.
- Os diagramas do **ASM Handbook Vol. 3** são imagens: o uso foi qualitativo
  (sistema Al-Cu e famílias Al-Mg-Si/Al-Zn-Mg), sem extração numérica de
  curvas. Divergências entre fontes foram resolvidas de forma conservadora
  (p. ex., AA 2024: faixa 488–499 °C das Tabelas 9/10 em vez do extremo
  superior de 507 °C da Tabela 8 do Vol. 7; AA 6061: referência 516–545 °C do
  Vol. 4E/HTG em vez da faixa ampla das Tabelas 9/10 do Vol. 7).
- O catálogo não foi validado contra norma fechada nem contra base proprietária.
  Densidades, faixas térmicas, taxas e tempos são aproximações para pré-visualização
  e planejamento; a validação final exige metalografia/ensaio, certificado do
  material, norma aplicável e comissionamento em bancada com corte físico
  independente (ver [`seguranca.md`](seguranca.md)).
- O `catalog_version` atual é `2026.12-open.9` (109 materiais: 25 ferrosos, 82
  não ferrosos e 2 vidros/não metais; 107 ligas metálicas, das quais 65 apenas
  cadastradas sem perfil, 88 perfis, 15 processos e 10 finalidades). Os valores
  numéricos dos vidros são indicativos e não há perfis de forno para não metais.
  Alterações futuras devem atualizar o dataset e os testes em
  `tests/test_catalog_taxonomy.py`.

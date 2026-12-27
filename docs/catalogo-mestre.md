# Catálogo mestre — materiais e processos de tratamento térmico

Voltar ao [README](../README.md) · [Referências](referencias.md).

Este documento lista as **famílias de materiais e os processos de tratamento
térmico** cobertos pelas obras de referência adotadas no projeto — ASM Handbook
Vol. 3 (diagramas de fases), Vol. 4 e 4A–4F, Vol. 5, ASM Engineered Materials
Handbook Vol. 4 (cerâmicas e vidros), *Heat Treater's Guide* (Chandler,
1995/1996), ASM Specialty Handbooks, **Handbook of Aluminum Vol. 7**
(Totten/MacKenzie, 2003; metalurgia física e processos do alumínio),
Chiaverini e normas ASTM/SAE AMS/ISO/EN/ABNT/ASME/AWS — com ASM Handbook
Vol. 13A/15/19 e o *Aluminum Electrical Conductor Handbook* apenas como
consulta periférica de contexto (sem valores incorporados) — e mostra o que já existe no catálogo
aberto (`data/alloys_open/catalog.json`) e o que é apenas referência para trabalho
futuro. A lista é **qualitativa**: não cria temperaturas, tempos ou taxas novas sem
fonte conferida. Fontes completas em [`referencias.md`](referencias.md).

## 0. Famílias amplas de materiais

Além do grupo de aplicação usado para organizar o combo/atalhos, cada material do
catálogo traz a família ampla `material_family`, exibida em primeiro nível na UI
(combo, atalhos da peça, seletor guiado e cartão **Material**):

| Família ampla (`material_family`) | Definição | Exemplos no catálogo | Situação no catálogo |
|---|---|---|---|
| **Ferrosos** (`ferrous`) | Ligas com ferro como elemento-base: aços-carbono, liga, ferramenta, inoxidáveis, PH, maraging, ferros fundidos e superligas de base ferro (A286) | SAE 1020/4140/8640, AISI D2/H13/M2/O1, 316L, Duplex 2205, 17-4PH, Maraging 300, FC 250, FCD 450, HY-80/100, A286 | 25 materiais; a maioria com perfis indicativos |
| **Não ferrosos** (`nonferrous`) | Ligas de base não ferrosa: alumínio, cobre, níquel/cobalto (Monel, Inconel 718), titânio, magnésio e zinco | AA 2024/5083/6061/6063/7075 e demais AA, C17200, C46400, C70600/C71500, C95800, Monel 400/K-500, Inconel 718, Ti-6Al-4V, AZ31B/AZ91D, Zamak 3 | 82 materiais; parte com perfis indicativos e 65 ligas de alumínio citadas sem perfil |
| **Outros / não metais** (`nonmetal`) | Vidros, cerâmicas e materiais personalizados/desconhecidos | `Vidro_SodaLime` e `Vidro_Borosilicato_3_3` (aplicação `vidros`, alívio de tensões); ligas personalizadas (`custom`) | 2 vidros sem perfil; nenhum perfil de forno para não metais |

Os vidros são referência para **alívio de tensões/recozimento (annealing)**: o
catálogo registra apenas densidade e região típica de annealing/strain como
indicativos, com avisos de fragilidade/choque térmico, e **não** traz taxas,
patamares ou perfis. Fontes: ASM Engineered Materials Handbook Vol. 4 (1991),
ASTM C336/C598, ISO 7884-4/7884-7 e ISO 3585.

## 1. Materiais

| Família | Subgrupos / exemplos | Tratamentos térmicos típicos | Livros e normas de referência | Situação no catálogo |
|---|---|---|---|---|
| **Aços-carbono** | 1000–1500; SAE 1020, 1045; aços de cementação de baixo carbono | Recozimento, normalização, têmpera e revenido, cementação, carbonitretação, nitretação | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels (1995); ASTM A29/A322; SAE AMS 2759/1 | SAE 1020 e SAE 1045 com perfis |
| **Aços-liga de cementação** | SAE 8620, 16MnCr5 (DIN 1.7131) | Cementação em caixa/gás, reaquecimento, têmpera em óleo, revenido a baixa temperatura | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels; ASTM A29/A322; EN 10084 | SAE 8620 e 16MnCr5 com perfis |
| **Aços-liga para têmpera e revenido, molas, rolamentos e alta resistência** | SAE 4140, 4340, 5160, 52100, 300M, HY-80, HY-100, aços de engrenagem e de nitretação | Normalização, recozimento, austenitização, têmpera (óleo/água/ar), revenido, alívio de tensões, nitretação | ASM Handbook Vol. 4A/4D/4F; Heat Treater's Guide: Irons and Steels; ASTM A29/A322; AMS 2759/1, /2; AMS 6414/6415/6417/6419; MIL-S-16216/MIL-S-23008 | SAE 4140, 4340, 5160, 52100, 300M, HY-80 e HY-100 com perfis |
| **Aços-ferramenta** | Aços de têmpera em água (W), óleo (O), ar (A), alto cromo (D), resistentes a quente (H), alta velocidade (M/T), moldes (P) e choque (S) | Recozimento de esferoidização, austenitização, têmpera em óleo/ar/sal, revenido simples ou múltiplo, subzero/criogênico, nitretação e revestimentos | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels; ASM Specialty Handbook: Tool Materials (1995); ASTM A681/A600 | AISI D2, H13 e O1 com perfis; aço rápido AISI M2 com perfis de têmpera e revenido |
| **Aços inoxidáveis** | Austeníticos (316L), ferríticos, martensíticos, duplex/superduplex (2205, 2507) e endurecíveis por precipitação (17-4PH, 15-5PH) | Solubilização, recozimento, têmpera/revenido de martensíticos, envelhecimento de PH, alívio de tensões, evitar sensitização e fase sigma | ASM Handbook Vol. 4D/4E; Heat Treater's Guide: Irons and Steels; ASM Specialty Handbook: Stainless Steels; ASTM A240/A564; AMS 5643/5659; AMS 2759/3; EN 10088 | 316L, Duplex 2205, Superduplex 2507, 17-4PH e 15-5PH com perfis |
| **Aços especiais** | Aços ao boro, maraging, endurecimento por precipitação de cobre, aços para nitretação, aços de engrenagem e de rolamento | Têmpera e revenido, solubilização e envelhecimento, cementação, nitretação, alívio de tensões | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels; AMS 2759/2, /3; AMS 6514/6515 | Maraging 300 com perfis de solubilização e envelhecimento; aços ao boro e demais especiais sem perfis próprios (famílias 4140/4340/52100/300M e PH cobrem parte dos casos) |
| **Ferros fundidos** | Cinza, nodular, maleável, branco, ligado e nodular austemperado (ADI) | Alívio de tensões, recozimento, normalização, têmpera e revenido, austêmpera (ADI) | ASM Handbook Vol. 4D; Heat Treater's Guide: Irons and Steels; ASM Specialty Handbook: Cast Irons; ASTM A48/A536/A897 | FC 250 (cinza) e FCD 450 (nodular) com perfis de alívio de tensões e recozimento; maleável, branco, ligado e ADI sem perfis (austêmpera ADI exige banho de sal externo) |
| **Superligas e ligas de níquel/cobalto** | Níquel e ligas Ni-Cu (Monel 400/K500), Ni-Fe (A286, Inconel 718), Ni-Cr-Co (Waspaloy, Nimonic), cobalto (Stellite, Haynes) | Solubilização, envelhecimento simples/duplo, recozimento, alívio de tensões, tratamento de superfície/difusão | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys (1996); ASM Specialty Handbook: Nickel, Cobalt and Their Alloys; Heat-Resistant Materials; AMS 5662/5663; AMS 5731/5732/5737; ASTM B637; AMS 4676/ASTM B865 | Inconel 718, A286, Monel 400 e Monel K-500 com perfis |
| **Alumínio e ligas** | Ligas trabalhadas 1xxx–8xxx (AA 2024, 5083, 6061, 6063, 7075), fundidos 2xx–7xx, Al-Li e compósitos de matriz de alumínio. Tratáveis por precipitação: séries 2XXX, 6XXX, 7XXX e parte da 8XXX; não tratáveis: 1XXX, 3XXX, 4XXX e 5XXX (encruamento) | Homogeneização, recozimento, solubilização, têmpera, envelhecimento natural/artificial, alívio de tensões, nitretação | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASM Specialty Handbook: Aluminum (1993); Handbook of Aluminum Vol. 7 (2003, cap. 19); ASM Handbook Vol. 3 (1992, fases); Teal Sheets 2025; ABNT NBR 12315:2020; ISO 209/2107; EN 573-3/515; AMS 2770R/2772H/2771F; ASTM B918/B917 | AA 2024 (2XXX), 6061 e 6063 (6XXX) e 7075 (7XXX) com perfis de solubilização e envelhecimento; AA 5083 (5XXX, não tratável) apenas com recozimento; outras 65 ligas citadas em material técnico de contexto cadastradas sem perfil (1XXX, 2XXX, 3XXX, 5XXX, 6XXX, 7XXX, fundidos 2xx.x/3xx.x e Alclad 7475), sem valores térmicos |
| **Cobre e ligas** | Cobre puro, latões, bronzes (fosforoso, alumínio, silício), cobre-níquel (90/10, 70/30), bronze alumínio-níquel e cobre-berílio (C17200) | Homogeneização, recozimento, alívio de tensões, solubilização e envelhecimento (Cu-Be, Cu-Cr, Cu-Ni-Si), estabilização | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASM Specialty Handbook: Copper (2001); ASTM B21/B148/B171/B466; ASTM B194/B196/B197/B953; AMS 4533/4534/4535/4650/4651 | C17200, C46400, C70600, C71500 e C95800 com perfis |
| **Titânio e ligas** | Titânio comercialmente puro, alfa, quase-alfa, alfa-beta (Ti-6Al-4V), beta e aluminetos de titânio | Alívio de tensões, recozimento, solubilização e envelhecimento, têmpera, tratamento em vácuo/atmosfera inerte | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASTM B265/B348/B381/F136/F1472; AMS 4911/4928 | Ti-6Al-4V com perfis |
| **Magnésio e ligas** | Ligas de magnésio trabalhadas e fundidas (Mg-Al, Mg-Zn, Mg-RE) e compósitos de matriz de magnésio | Recozimento, alívio de tensões, solubilização, envelhecimento (T4/T5/T6), tratamentos em atmosfera protetora | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASM Specialty Handbook: Magnesium; ASTM B90/B91/B93/B94 | AZ31B (trabalhado) e AZ91D (fundido) com perfis; demais ligas e compósitos sem perfis — magnésio exige atmosfera protetora/inerte validada |
| **Zinco e ligas** | Zinco laminado, fundidos Zamak (Zn-Al-Cu) e ligas ZA-8/ZA-12/ZA-27 | Estabilização, alívio de tensões, recozimento, envelhecimento controlado | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASTM B69/B86 | Zamak 3 com perfil de estabilização dimensional; demais zinco/Zamak/ZA sem perfis |
| **Chumbo, estanho e ligas de baixo ponto de fusão** | Chumbo, estanho, soldas estanho-chumbo, ligas de babbitt, ligas fusíveis | Recozimento, alívio de tensões, recristalização, envelhecimento/estabilização quando aplicável | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASTM B23/B29/B32 | Sem perfis no catálogo |
| **Metais refratários e ligas** | Tungstênio, moládênio, tântalo, nióbio, cromo, zircônio e ligas | Recozimento de recristalização, alívio de tensões, tratamento em vácuo/atmosfera inerte | ASM Handbook Vol. 4E; Heat Treater's Guide: Nonferrous Alloys; ASTM aplicável ao produto (chapas, barras, forjados) e certificado do material | Sem perfis no catálogo |
| **Urânio e ligas** | Urânio e ligas de interesse nuclear | Tratamentos térmicos específicos descritos no Vol. 4E | ASM Handbook Vol. 4E | Fora do escopo operacional do forno resistivo |
| **Materiais sinterizados, PIM e compósitos de matriz metálica** | Aços e ferramentas sinterizados, PIM de aço/inox/ferramenta, carbonetos sinterizados (WC-Co) e MMC de matriz leve | Sinterização, homogeneização, têmpera e revenido, cementação, nitretação, solubilização e envelhecimento de MMC | ASM Handbook Vol. 4D/4E; Heat Treater's Guide: Irons and Steels / Nonferrous Alloys; ASM Specialty Handbook: Tool Materials | Sem perfis no catálogo |
| **Vidros e não metais** | Vidro soda-lima (float) e vidro borossilicato 3.3; cerâmicas técnicas e vitrocerâmicas como referência futura | Alívio de tensões/recozimento (annealing) e controle de choque térmico; não há têmpera nem revenido de aço | ASM Engineered Materials Handbook Vol. 4: Ceramics and Glasses (1991); ASTM C336/C598; ISO 7884-4/7884-7; ISO 3585 | 2 vidros cadastrados sem perfil, com densidade e região típica indicativas; cerâmicas e demais vidros sem perfis |

## 2. Processos

| Família | Processos e variantes | Materiais típicos | Livros e normas de referência | Situação no catálogo |
|---|---|---|---|---|
| **Recozimento e normalização** | Recozimento pleno, isotérmico, de esferoidização, de recristalização, de homogeneização e alívio de tensões; normalização | Aços, ferros fundidos, alumínio, cobre, titânio, níquel, magnésio | ASM Handbook Vol. 4A/4D/4E; Heat Treater's Guide; AMS 2759 (aços) | Recozimento, normalização e alívio de tensões com perfis (incluindo ferros fundidos e magnésio); homogeneização declarada como processo sem perfil |
| **Têmpera e revenido (endurecimento por têmpera)** | Austenitização; têmpera em água, salmoura, óleo, polímero, sal fundido, ar, gás, vácuo ou leito fluidizado; têmpera interrompida; martêmpera; austêmpera; têmpera intensiva; revenido | Aços-carbono, liga, ferramenta, martensíticos e PH; ferros fundidos | ASM Handbook Vol. 4A/4D/4F; Heat Treater's Guide: Irons and Steels; ASM Specialty Handbook: Tool Materials; AMS 2759; AMS 2750 | Têmpera e revenido com perfis (incluindo AISI M2 e aços especiais); austêmpera (ADI exige banho de sal externo) e martêmpera declaradas como processos sem perfil de forno |
| **Endurecimento superficial por indução ou chama** | Têmpera por indução, têmpera por chama, aquecimento seletivo por indução, revenido/recozimento localizado | Aços-carbono, liga, ferramenta e ferros fundidos | ASM Handbook Vol. 4C (Induction Heating and Heat Treatment); Vol. 4A/4D; Vol. 4F; Heat Treater's Guide: Irons and Steels | Processo declarado sem perfil; requer equipamento externo ao forno resistivo |
| **Cementação e carbonitretação** | Cementação em caixa (sólida), gasosa, líquida, a vácuo e por plasma/íons; carbonitretação gasosa ou em sal | Aços-carbono e liga de cementação (SAE 1020, 8620, 16MnCr5) | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels; AMS 2759/1 | Cementação em caixa com perfis; carbonitretação declarada sem perfil |
| **Nitretação, nitrocarburização e boretação** | Nitretação gasosa, em sal, por plasma/íons e em alumínio/titânio; nitrocarburização ferrítica; boretação em pó, sal ou gás | Aços com Al/Cr/Mo/Ti/Nb, inox martensíticos, titânio, alumínio e ferramentas | ASM Handbook Vol. 4A/4D/4E; Heat Treater's Guide: Irons and Steels / Nonferrous Alloys; AMS 2759 | Nitretação gasosa com perfil; boretação declarada sem perfil |
| **Tratamentos de difusão e revestimentos de difusão** | Aluminização, cromização, cementação em pacote, silicietização e outros processos de difusão | Aços, superligas, titânio, molibdênio e ligas refratárias | ASM Handbook Vol. 4A/4D/4E; Heat Treater's Guide | Sem perfis; referência para trabalho futuro |
| **Solubilização, têmpera e precipitação** | Solubilização seguida de têmpera; envelhecimento natural e artificial; envelhecimento duplo; estabilização; reaquecimento/retrogression and reaging (RRA); envelhecimento direto | Alumínio, cobre-berílio, aços PH, maraging, superligas Ni/Co/Fe, titânio e magnésio | ASM Handbook Vol. 4D/4E; Heat Treater's Guide: Irons and Steels / Nonferrous Alloys; AMS 2770R/2772H/2771F; AMS 5643/5659/5731/5732/5662/5663/6514/6515; ASTM B918/B917/B953 | Solubilização e envelhecimento com perfis para alumínio, PH, maraging 300, A286, Inconel 718, Monel K-500, C17200 e magnésio AZ91D; estabilização do Zamak 3 via alívio de tensões |
| **Alívio de tensões e PWHT** | Alívio de tensões após usinagem, conformação, fundição ou solda; tratamento térmico pós-solda de aços-carbono e baixa liga; alívio de tensões de não ferrosos | Aços-carbono e liga, ferros fundidos, alumínio, cobre, titânio, níquel, magnésio, zinco | ASM Handbook Vol. 4A/4D/4E; Heat Treater's Guide; ASME BPVC Seção VIII, Divisão 1; AWS D10.10 | Alívio de tensões com perfis em aços, ferros fundidos, magnésio, cobre, titânio, Monel e Zamak 3; PWHT P1 com perfil em SAE 1020 |
| **Homogeneização e difusão de fundidos** | Homogeneização de lingotes e fundidos, difusão de segregações, tratamento de solubilização de fundidos | Ligas de alumínio, cobre, níquel e aços fundidos | ASM Handbook Vol. 4A/4E; Heat Treater's Guide | Processo declarado sem perfil; referência qualitativa para trabalho futuro |
| **Tratamentos criogênicos / subzero** | Resfriamento subzero para transformação de austenita retida; tratamento criogênico de ferramentas e aços | Aços-ferramenta, aços martensíticos, PH e ferro fundido | ASM Handbook Vol. 4A/4D; Heat Treater's Guide: Irons and Steels | Processo declarado sem perfil; requer câmara criogênica externa |
| **Preparação e pós-tratamento da superfície** | Limpeza/desengraxamento, decapagem, passivação, remoção de carepa e limpeza após têmpera | Aços inoxidáveis, alumínio, cobre, titânio e ligas | ASM Handbook Vol. 5 (Surface Engineering); ASTM A380/A967; boas práticas do fabricante | Sem perfis; documentado como cuidado de processo em [`seguranca.md`](seguranca.md) e [`perfis.md`](perfis.md) |
| **Fornos, atmosferas, meios de têmpera e controle** | Fornos de ar, atmosfera, vácuo, banho de sal e leito fluidizado; atmosferas exotérmica/endotérmica, nitrogênio-metanol, amônia dissociada; sistemas de têmpera; pirometria e pesquisa de uniformidade | Todos os materiais | ASM Handbook Vol. 4B/4C/4F; Heat Treater's Guide; ASM Specialty Handbook; AMS 2750 | Perfis operam em forno resistivo; atmosferas/meios são apenas metadados indicativos; classificação de forno/SAT/TUS fora do escopo do software |
| **Inspeção e qualificação** | Dureza Rockwell/Brinell/Vickers, profundidade de camada, metalografia, condutividade elétrica, tração, temperabilidade (Jominy) | Todos os materiais tratados | ASTM E18/E10/E92/E384; ISO 6508-1/6506-1/6507-1; ASTM E1004; ASTM B557; ASTM A255; ASTM E3/E407; AMS 2750 | Sem perfis; a aplicação não automatiza ensaios nem emissão de certificados |

## 3. Cobertura atual e lacunas

O catálogo `2026.12-open.9` contém **109 materiais** (25 ferrosos, 82 não
ferrosos e 2 vidros/não metais; 107 ligas metálicas, das quais 65 sem perfil
próprio), **88 perfis, 15 processos e 10 finalidades**. Os processos com perfis no dataset são: recozimento,
normalização, têmpera e revenimento, envelhecimento/solubilização, alívio de
tensões, cementação em caixa, nitretação e alívio de tensões pós-solda. Os
processos declarados sem perfil são austêmpera, carbonitretação, boretação,
martêmpera, homogeneização, endurecimento por indução ou chama e tratamento
criogênico/subzero: aparecem no catálogo como referência qualitativa, mas não no
seletor guiado nem na árvore de perfis.

**Cobertura adicionada nesta etapa (indicativa, fonte `livros-normas-metalurgia`):**

- **Ferros fundidos:** FC 250 (cinza) e FCD 450 (nodular) com alívio de tensões e
  recozimento ferritizante; ADI e ferros maleável/branco/ligado continuam sem perfil
  (austêmpera ADI exige banho de sal externo ao forno resistivo).
- **Magnésio:** AZ31B (alívio de tensões e recozimento) e AZ91D (solubilização T4 e
  envelhecimento T6), com atmosfera protetora/inerte e avisos de inflamabilidade.
- **Zinco:** Zamak 3 com estabilização dimensional; ligas de zinco não recebem
  solubilização nem têmpera.
- **Aços especiais e ferramenta:** maraging 300 (solubilização e envelhecimento) e
  aço rápido AISI M2 (têmpera com pré-aquecimentos e revenido 2–3×), respeitando o
  teto duro de 1200 °C do forno resistivo.
- **Processos qualitativos:** `homogeneizacao`, `inducao_chama` e `criogenia`
  entraram sem perfis (`purpose_ids: []`), por dependerem de etapa de produção ou
  equipamento externo ao forno resistivo.
- **Alumínio (classificação e norma):** o catálogo passa a citar a **ABNT NBR
  12315:2020** (ligas trabalháveis — tratamento térmico — requisitos) e explicita
  a classificação: séries **2XXX**, **6XXX** e **7XXX** (e parte da **8XXX**) são
  tratáveis por solubilização + têmpera + envelhecimento; **1XXX**, **3XXX**,
  **4XXX** e **5XXX** são não tratáveis e endurecem por encruamento. Os perfis
  atuais cobrem representantes das séries 2XXX (2024), 6XXX (6061, 6063) e 7XXX
  (7075), além de recozimento da 5XXX (5083).
- **Alumínio — revisão bibliográfica `2026.12-open.9`:** os 9 perfis de
  alumínio (2024, 5083, 6061, 6063, 7075) foram conferidos no **Handbook of
  Aluminum Vol. 7** (cap. 19, Tabelas 7–10/12/22), no **ASM Specialty
  Handbook: Aluminum** (Tabelas 1–4) e, qualitativamente, no **ASM Handbook
  Vol. 3** (fases Al-Cu/Al-Mg-Si/Al-Zn-Mg). **Nenhum alvo, patamar ou teto foi
  alterado**: descrições/notas passam a explicitar nominais e faixas por
  forma de produto (p. ex., envelhecimento do 6061/2024) e a proveniência
  nova. As 65 ligas sem perfil continuam sem valores térmicos (AA 1350
  apenas ganhou nota de contexto de condutores).
- **Vidros e outros não metais (fonte `livros-normas-vidros-ceramicas`):**
  `Vidro_SodaLime` (soda-lima/float, densidade nominal indicativa 2500 kg/m³;
  região típica de annealing ~530–560 °C e strain ~500–510 °C) e
  `Vidro_Borosilicato_3_3` (densidade indicativa 2230 kg/m³; annealing ~560 °C,
  strain ~510 °C e amolecimento ~820 °C). Ambos são `nonmetal`, aplicação
  `vidros`, trazem avisos explícitos de fragilidade/choque térmico e **não têm
  perfil de forno** neste dataset; os valores são indicativos e exigem validação
  em ASM Engineered Materials Handbook Vol. 4, ASTM C336/C598, ISO 7884-7, ISO
  3585 e ficha do fabricante. Cerâmicas técnicas e outros vidros ficam como
  lacuna qualitativa.
- **Alumínio — 65 ligas citadas sem perfil:** cadastro nominal das ligas citadas
  em material técnico de contexto (página da Infomet), sem criar receitas:
  1XXX (1060, 1100, 1350), 2XXX (2014, 2017, 2117, 2124, 2219, 2036, 2011, 2025,
  2018, 2038, 2218, 2008, 2618, 2090, 2091), 3XXX (3003, 3004, 3105), 5XXX (5005,
  5050, 5052, 5056, 5086, 5154, 5182, 5254, 5454, 5456, 5457, 5652), 6XXX (6005,
  6009, 6010, 6053, 6066, 6013, 6070, 6111, 6151, 6262, 6463, 6951), 7XXX (7005,
  7001, 7049, 7050, 7079, 7178, 7475, 7175), fundidos 2xx.x (201.0, 204.0,
  206.0, 222.0, 295.0, 296.0), fundidos 3xx.x (328.0, 333.0, 336.0, 355.0,
  356.0) e o produto revestido Alclad 7475. Todas são indicativas, exigem
  validação, não têm perfil e trazem aviso de que os valores térmicos da página
  de contexto não foram conferidos nem incorporados.

**Lacunas de materiais (sem perfis):** ferros fundidos maleável, branco, ligado e
ADI; chumbo/estanho e ligas de baixo ponto de fusão; metais refratários; urânio;
aços especiais ao boro e aços de engrenagem/rolamento sem perfil próprio; aços-
ferramenta além de D2, H13, O1 e M2 (séries W, A, P, S e demais H/M/T); perfis de
alumínio para as 65 ligas cadastradas sem perfil (incluindo 2014/2219, 7050,
7475, fundidos e Al-Li) e compósitos de matriz de alumínio; compósitos de matriz
metálica e materiais sinterizados ou PIM; perfis de forno para vidros e cerâmicas
(os dois vidros cadastrados são apenas referência, sem receita de annealing
conferida). **Lacunas de processos:**
tratamentos de difusão e revestimentos de difusão, inspeção metalográfica
automatizada e execução automatizada de processos que exigem banho de sal ou
câmara criogênica.

Novos perfis só devem ser adicionados após conferir a faixa na obra/norma
correspondente, registrar `source_id`/`source_ref` e atualizar os testes de
cobertura e contagem em `tests/test_catalog_taxonomy.py`. A ausência de um perfil
não significa que o material ou processo seja inadequado: significa apenas que
o dataset ainda não traz uma faixa indicativa conferida.

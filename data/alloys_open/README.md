# Catálogo aberto indicativo (`data/alloys_open/`)

Dataset local em JSON, versionado, sem qualquer dependência de rede em tempo de
execução. É carregado por `forno_app.core.catalog` e consultado pela taxonomia em
`forno_app.core.taxonomy` e pela UI (seleção guiada, árvore de catálogo e badge de
origem na Visão geral).

Arquivos:

- `catalog.json` — dados versionados (`schema_version = 1`,
  `catalog_version = 2026.12-open.7`): fontes, processos (15), finalidades (10),
  ligas (107, das quais 65 são cadastradas apenas como referência e não têm perfil
  próprio) e o mapeamento para os 88 perfis JSON de `profiles/`.
- `schema.json` — JSON Schema (draft 2020-12) dos campos e tipos esperados.
- Validador: `validate_catalog_data()` / `validate_catalog_dataset()` em
  `forno_app/core/catalog.py`, exercitado por `tests/test_catalog_taxonomy.py`.

## Proveniência e honestidade do dado

Cada liga traz **proveniência explícita**: `source_id`, `source_name`,
`standard_ref`, `license`, `nominal_density_kg_m3`, `typical_temp_range_c`,
`notes`, `is_indicative`, `requires_user_validation` e `safety_warnings`. Cada
entrada de perfil (`entries`) traz `profile_id`, `profile_file`, `material_id`,
`process_id`, `purpose_id` e a marcação indicativa.

As 65 ligas sem perfil foram cadastradas nominalmente a partir de uma lista
técnica de contexto (não normativa): não possuem alvo, patamar, taxa nem meio de
resfriamento e trazem aviso explícito de que os valores de contexto não foram
conferidos. Nenhum valor deste dataset foi verificado contra uma norma fechada ou
tabela proprietária: por isso **todas** as entradas são marcadas como
`is_indicative: true` e `requires_user_validation: true`. O campo
`standard_ref` declara apenas a origem genérica usual dos nomes/faixas, sem
alegar transcrição certificada. Antes de usar em produção, confirme densidade,
faixa térmica, meio de têmpera e receita em norma aplicável (ASTM/ISO/AMS),
certificado do material ou fabricante, e faça comissionamento com corte físico
independente conforme `docs/seguranca.md`. A lista de fontes e o que cada uma
embasou está em [`docs/referencias.md`](../../docs/referencias.md); a lista mestra de
famílias de materiais e processos está em [`docs/catalogo-mestre.md`](../../docs/catalogo-mestre.md).

## Compatibilidade

Os `id` e `aliases` preservam os nomes atuais usados pelos perfis e pela UI
(`AA_2024`, `SAE_1020`, `SAE_4140`, `AISI_D2`, `AISI_H13`, `AISI_O1`, etc.).
`catalog.resolve_material()` compara nomes normalizados (maiúsculas,
pontuação/espaços ignorados), de modo que `AA 2024`, `AA_2024` e `AA2024`
resolvem para a mesma liga.

## Árvore de navegação

`core/taxonomy.py` monta a árvore de três níveis:

```
Processo/Tratamento  →  Finalidade/Aplicação  →  Liga / Material — Perfil
```

Os filtros cruzados (`PieceState(massa_kg, secao_critica_mm, t_max_c)`) apenas
sinalizam alertas/incompatibilidades na inspeção; nunca escondem ou bloqueiam a
árvore por padrão.

## Como atualizar

1. Edite `catalog.json` mantendo `schema_version` (incremente se quebrar o
   contrato) e atualize `catalog_version`.
2. Se criar um perfil novo em `profiles/`, adicione uma entrada em `entries`.
3. Rode `uv run pytest tests/test_catalog_taxonomy.py` — o teste garante que
   todo perfil de `profiles/` está mapeado, sem duplicatas, e que todos os campos
   de proveniência estão presentes.

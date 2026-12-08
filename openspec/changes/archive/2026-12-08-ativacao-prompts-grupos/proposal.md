# Proposal

## Why

A change `grupos-exames-surem` (arquivada em 2026-12-08) alterou o conteúdo de 16
prompts já existentes em produção (`llm1.system`, `llm2.system` e os 14
`proc.*.llm2.user`) e criou 2 novos (`proc.nao_catalogado.llm1.user` e
`proc.nao_catalogado.llm2.user`). O comando `seed_prompts` não faz nada para nomes
que já têm versão ativa, então, após `migrate` + `seed_prompts`, produção ficaria
com as instruções antigas: LLM1 sem a classificação por grupo,
`nao_catalogado` e arteriografia → `art_perif`; LLM2 sem `sem_recomendacao`.

Além disso, os casos que caem no catch-all (`nao_catalogado`) exigem
`proc.nao_catalogado.llm2.user` ativo. Sem ele, o LLM2 levanta
`ActivePromptNotFoundError` e o caso vai para `FAILED` — o deploy dependeria
exclusivamente de `seed_prompts` rodar.

Lacuna identificada na revisão pré-release da v0.1.33.

## What Changes

- Nova migration de dados `apps/llm/migrations/0003_activate_group_prompts.py`,
  seguindo o precedente da `0002_activate_exam_date_prompts` (v0.1.32):
  - (i) para cada nome de `PROMPT_SEED_CONTENTS` (exceto
    `ATTACHMENT_VERIFICATION`) com versão ativa cujo conteúdo difere do seed:
    desativa a ativa e cria `max(version) + 1` ativa com o conteúdo do seed;
  - (ii) em banco já populado (existe ao menos um `PromptTemplate`), cria a v1
    ativa dos nomes que ainda não existem (os 2 de `nao_catalogado`);
  - banco vazio: nada acontece (o `seed_prompts` cria tudo na v1);
  - idempotente; reverso é no-op (histórico preservado).
- Help e docstring do `seed_prompts` corrigidos (31 → 33 templates).
- Nota de deploy em `PROJECT_CONTEXT.md` corrigida: `migrate` passa a ser
  suficiente para os prompts (`cases.0018`, `cases.0019`, `llm.0003`), com
  `seed_prompts` como rede de segurança.

## Capabilities

### New Capabilities

(nenhuma)

### Modified Capabilities

(nenhuma — `skip_specs`: correção operacional de entrega; o comportamento
especificado em `llm-pipeline` já está nas specs promovidas por
`grupos-exames-surem`)

## Impact

- **Código:** `apps/llm/migrations/0003_activate_group_prompts.py` (novo),
  `apps/llm/management/commands/seed_prompts.py` (texto apenas).
- **Testes:** `apps/llm/tests/test_activate_group_prompts.py` (novo).
- **Docs:** `PROJECT_CONTEXT.md` (nota de deploy).
- **Operação:** `migrate` obrigatório na v0.1.33. Verificação pós-deploy: 33
  prompts ativos, 16 alterados em `max+1` (v3 em produção) e os 2 de
  `nao_catalogado` na v1.

# Slice 001: Migration de ativação dos prompts por grupo

## Identity

- **Slice:** 001
- **Change:** `ativacao-prompts-grupos`
- **Tasks:** `../tasks.md` → S1

## Objective

Garantir que `migrate` deixe produção com os 33 prompts no conteúdo atual do
seed: os 16 alterados por `grupos-exames-surem` promovidos para `max+1` e os 2 de
`nao_catalogado` criados na v1.

## Read first

- `apps/llm/migrations/0002_activate_exam_date_prompts.py`
- `apps/llm/management/commands/seed_prompts.py`
- `apps/llm/prompts_seed.py`
- `apps/llm/tests/test_prompts.py` (testes da 0002)

## Requirements

- **R1** Banco populado no estado da v0.1.32 (31 nomes ativos, sem os 2 de
  `nao_catalogado`): os nomes com conteúdo divergente do seed passam a `max+1`
  ativa com o conteúdo do seed, mantendo a versão anterior inativa e intacta; os
  nomes com conteúdo igual ao seed não mudam.
- **R2** No mesmo cenário, `proc.nao_catalogado.llm1.user` e
  `proc.nao_catalogado.llm2.user` são criados na v1 ativa com o conteúdo do seed;
  total de ativos = 33.
- **R3** `ATTACHMENT_VERIFICATION` nunca é alterado.
- **R4** Banco vazio: nenhum registro criado; `seed_prompts` em seguida cria os 33
  na v1.
- **R5** Idempotente: segunda execução não cria versões.
- **R6** Help e docstring do `seed_prompts` citam 33 templates
  (2 system + 30 user + 1 attachment).

## Expected blast radius

```yaml
expected_files:
  - apps/llm/migrations/0003_activate_group_prompts.py
  - apps/llm/tests/test_activate_group_prompts.py
  - apps/llm/management/commands/seed_prompts.py
  - PROJECT_CONTEXT.md
out_of_scope:
  - apps/llm/prompts_seed.py (conteúdo dos prompts não muda)
  - qualquer outro app
```

## Failing-before plan

Escrever `apps/llm/tests/test_activate_group_prompts.py` importando
`apps.llm.migrations.0003_activate_group_prompts`; a coleta falha com
`ModuleNotFoundError` antes da migration existir (RED).

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/llm/tests/`
- `uv run python manage.py makemigrations --check --dry-run`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`

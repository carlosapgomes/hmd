# Slice 005: Fixação de reapresentação/prior-case, gate completo e documentação

## Identity

- **Slice:** 005 — Pins de reapresentação/prior-case, validação final e `PROJECT_CONTEXT.md`
- **Change:** `sem-recomendacao-por-grupo`
- **Tasks:** `../tasks.md` → S5

## Objective

Fixar com testes de regressão que casos «Sem recomendação» em um grupo ficam fora de reapresentação e de caso anterior (`prior_case`), confirmar ausência de regressão em painel/agendador/encerramento, atualizar `PROJECT_CONTEXT.md` com o estado das duas changes e a nota de deploy («sem migrations, sem seeds») e validar o quality gate completo.

## Read first

- `openspec/changes/sem-recomendacao-por-grupo/design.md` (D8, D9, D10, D11)
- `openspec/changes/guarda-completude-sem-recomendacao/design.md` (D3, D4)
- `apps/cases/reappearance.py` (`effective_procedure_sets_equal`, `_candidate_queryset`)
- `apps/pipeline/prior_case.py` (`lookup_prior_case_context`, `record_prior_case_lookups`)
- `apps/cases/tests/test_reappearance.py`
- `apps/pipeline/tests/test_prior_case.py`
- `PROJECT_CONTEXT.md`

## Requirements

- **R1** **Pins de reapresentação (`apps/cases/tests/test_reappearance.py`):** adicionar teste comprovando que dois casos «Sem recomendação» do mesmo paciente e mesmo `declared_group` (ex.: `neurointervencao`) com `nao_catalogado` não casam em `effective_procedure_sets_equal` nem em `_candidate_queryset`.
- **R2** **Pins de prior-case (`apps/pipeline/tests/test_prior_case.py`):** adicionar teste comprovando que caso «Sem recomendação» em grupo (`neurointervencao`) não gera contexto de caso anterior (`lookup_prior_case_context` retorna `None`) e `record_prior_case_lookups` registra `PRIOR_CASE_LOOKUP` com origem `"none"`.
- **R3** **Documentação (`PROJECT_CONTEXT.md`):** atualizar a seção «Estado atual» registrando as implementações de `guarda-completude-sem-recomendacao` e `sem-recomendacao-por-grupo` (aguardando aceite/archive do dono), com nota operacional de deploy «sem migrations, sem seeds» e referência à recuperação operacional do caso `FAILED` de 2026-12-10.
- **R4** **Validação final:** quality gate completo (`ruff check`, `ruff format --check`, `mypy`, `pytest`), `makemigrations --check --dry-run` e `openspec validate --specs` + validação das duas changes verdes.

## Expected blast radius

```yaml
expected_files:
  - apps/cases/tests/test_reappearance.py
  - apps/pipeline/tests/test_prior_case.py
  - PROJECT_CONTEXT.md
out_of_scope:
  - código de produção (pins apenas em testes + documentação)
  - openspec/changes/ (não commitar; archive fica para aceite do dono)
```

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/cases/tests/test_reappearance.py apps/pipeline/tests/test_prior_case.py`
- `TEST_DB_PORT=55438 uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run`
- `openspec validate --specs && openspec validate guarda-completude-sem-recomendacao && openspec validate sem-recomendacao-por-grupo`

# Slice 005: Policy `sem_recomendacao`, LLM2, Decisão Médica e Negativa Final

## Identity

- **Slice:** 005 — Policy `sem_recomendacao`, LLM2, prompts e fluxo médico
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S5

## Objective

Introduzir o 3º estado explícito `sem_recomendacao` na policy clínica (preservando os requisitos gerais informativos), no schema/reconciliação do LLM2 e nos prompts; atualizar o detalhe médico para exibir grupo declarado, `custom_label` e badge `Sem recomendação`; e garantir que `closure.py` formate negativas de `nao_catalogado` sem erro.

## Read first

- `openspec/changes/grupos-exames-surem/design.md` (D7, D8, D9)
- `openspec/changes/grupos-exames-surem/specs/llm-pipeline/spec.md`
- `openspec/changes/grupos-exames-surem/specs/doctor-decision/spec.md`
- `apps/pipeline/policy.py`
- `apps/pipeline/schemas/llm2.py`
- `apps/pipeline/llm2_service.py`
- `apps/llm/prompts_seed.py`
- `apps/llm/services.py`
- `apps/doctor/presenters.py`
- `templates/doctor/_case_cards.html`
- `apps/cases/closure.py`

## Requirements

- **R1** `apps/pipeline/policy.py`: `PolicyResult.recommendation` aceita `"sem_recomendacao"`. Para `nao_catalogado` (ou `criteria_section is None`), `_evaluate_section_criteria` não roda, `_evaluate_general_requirements` roda normalmente (alertas informativos preservados) e o retorno é obrigatoriamente `"sem_recomendacao"` (nunca `"recomenda_aceitar"`).
- **R2** `apps/pipeline/schemas/llm2.py` e `apps/pipeline/llm2_service.py`: `Llm2ProcedureRecommendation` aceita `"sem_recomendacao"` (além de `"aceitar"` e `"recusar"`). Na reconciliação final, quando `policy["recommendation"] == "sem_recomendacao"`, a sugestão persistida do procedimento é `"sem_recomendacao"`.
- **R3** `apps/llm/prompts_seed.py` e `apps/llm/services.py`: suportam `nao_catalogado` e orientações de grupo (incluindo enquadramento de arteriografia diagnóstica não-cerebral em `art_perif` e instrução de `sem_recomendacao` no LLM2), mantendo `seed_prompts` idempotente.
- **R4** `apps/doctor/presenters.py` e `templates/doctor/_case_cards.html`: exibem o grupo informado pelo NIR (quando presente), o `custom_label` de `nao_catalogado` e o badge `Sem recomendação` com os alertas gerais informativos visíveis; decisão médica segue o fluxo normal (aprovar/negar com motivo).
- **R5** `apps/cases/closure.py` (`_denial_items`): usa `safe_procedure_label` (exibindo `custom_label` ou rótulo padrão para `nao_catalogado` e códigos históricos sem `KeyError`).

## Expected blast radius

```yaml
expected_files:
  - apps/pipeline/policy.py
  - apps/pipeline/schemas/llm2.py
  - apps/pipeline/llm2_service.py
  - apps/llm/prompts_seed.py
  - apps/llm/services.py
  - apps/doctor/presenters.py
  - templates/doctor/_case_cards.html
  - apps/cases/closure.py
  - apps/pipeline/tests/test_policy.py
  - apps/pipeline/tests/test_llm2_service.py
  - apps/llm/tests/test_prompts.py
  - apps/doctor/tests/test_presenters.py
  - apps/cases/tests/test_closure_denial.py
out_of_scope:
  - apps/pipeline/prior_case.py, apps/cases/reappearance.py, apps/scheduler/, apps/dashboard/ (slice 006)
```

## Failing-before plan

1. Escrever testes unitários para: `evaluate_preop_policy` com `nao_catalogado` retornando `sem_recomendacao` + alertas informativos; `llm2_service` preservando `sem_recomendacao`; presenter médico exibindo grupo + `custom_label` + `Sem recomendação`; `_denial_items` com `nao_catalogado`.
2. Rodar pytest focado e confirmar RED.

## Implementation constraints

- Nunca retornar `recomenda_aceitar` para `nao_catalogado` ou fallback catch-all.
- Preservar todos os tokens/anonimização no LLM2 (`_assert_tokens_only`).

## Validation

- `uv run pytest apps/pipeline/tests/test_policy.py apps/pipeline/tests/test_llm2_service.py apps/llm/tests/test_prompts.py apps/doctor/tests/test_presenters.py apps/cases/tests/test_closure_denial.py`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

# Slice 002: Pipeline: entrada e pós-confirmação sem fallback

## Identity

- **Slice:** 002 — Integração de `resolve_group_detection` no pipeline LLM1/LLM2 sem reatribuição de grupo
- **Change:** `sem-recomendacao-por-grupo`
- **Tasks:** `../tasks.md` → S2

## Objective

Substituir os ramos agrupados de `llm1_service.py` por `resolve_group_detection` (entrada e pós-confirmação), remover definitivamente o fallback catch-all e qualquer escrita de `Case.declared_group` no pipeline, gravar o novo evento `CASE_PROCEDURE_SEM_RECOMENDACAO` e `APPLIED` com desfecho, adaptar o contexto de grupo e a validação/agregação em `llm2_service.py`, mantendo o fluxo legado intacto.

## Read first

- `openspec/changes/sem-recomendacao-por-grupo/design.md` (D1, D2, D3, D7)
- `openspec/changes/sem-recomendacao-por-grupo/specs/llm-pipeline/spec.md`
- `apps/pipeline/procedure_reconciliation.py` (`resolve_group_detection`, `GroupResolution`)
- `apps/pipeline/llm1_service.py` (`run_llm1_extraction`, `_materialize_group_procedures`, `Llm1ExtractionResult`)
- `apps/pipeline/llm2_service.py` (`_review_context`, `_decode_and_validate`, `_aggregate`, `run_llm2_summarization`)
- `apps/pipeline/orchestrator.py` (`process_case_pipeline`)
- `apps/cases/procedure_review.py` (`validate_confirmation`, tolerância histórica `fallback_applied`)
- `apps/pipeline/tests/test_orchestrator.py` (`test_grouped_case_post_confirmation_fallback_catch_all` e testes agrupados)
- `apps/pipeline/tests/test_llm2.py`

## Requirements

- **R1** `apps/pipeline/llm1_service.py`:
  - Substituir o uso de `reconcile_group_with_detected` nos ramos agrupados por `resolve_group_detection(declared_group, detected_raw, confirmed=(human_confirmation and confirmation_event is not None), uncataloged_name=custom_label)` (e propagar `Llm1ExtractionResult.has_divergence` como `action == "retain"` quando agrupado).
  - Remover completamente o fallback catch-all e **qualquer escrita** em `Case.declared_group` no pipeline.
  - Em `action == "recommend"`: materializar `resolution.effective` (com `detected_types=detected_types` preservando detecções fora do grupo como `declared_by_nir=False, detection_status=detected`); no catch-all misto com `nao_catalogado`, usar `resolution.custom_label` (apenas `uncataloged_name`). Se pós-confirmação, gravar `CASE_PROCEDURE_REVIEW_APPLIED` com `outcome: "recommend"`, `confirmed_group: declared_group`, `effective_procedures`, `automatic_procedures` e `ignored_procedures: list(resolution.ignored)`.
  - Em `action == "sem_recomendacao"`: materializar a linha `nao_catalogado` (`declared_by_nir=True`, `custom_label=resolution.custom_label`, `detection_status=detected` se `nao_catalogado` foi detectado senão `not_detected`) e manter eventuais detecções fora do grupo como rows `declared_by_nir=False, detection_status=detected`. Gravar `CASE_PROCEDURE_SEM_RECOMENDACAO` com payload PHI-free `{declared_group, trigger: "confirmed" | "entry_catch_all", detected: list(detected_types)}` (incluindo `confirmation_event_id` quando pós-confirmação). Se pós-confirmação, gravar também `CASE_PROCEDURE_REVIEW_APPLIED` com `outcome: "sem_recomendacao"`, `confirmed_group: declared_group`, `effective_procedures: ["nao_catalogado"]`, `automatic_procedures` e `ignored_procedures: list(resolution.ignored)` (sem `fallback_catch_all`/`resolved_group`).
  - Em `action == "retain"`: manter retenção atual (`manual_review_required=True`, `CASE_GATE_PROCEDURE_DIVERGENCE`) e materializar detecções (`effective_types=()`, `detected_types=detected_types`).
  - Em `_materialize_group_procedures`, sobrescrever `custom_label` na row `nao_catalogado` incondicionalmente (inclusive quando `row_label == ""`) para não reter rótulo obsoleto de extração anterior.

- **R2** `apps/pipeline/llm2_service.py`:
  - `_review_context`: ler `latest_confirmation_validity` / evento de confirmação e verificar `"confirmed_group" in payload` **antes** da trava `len(effective) != 1` (que fica restrita ao fluxo legado). Para confirmação de grupo, nomear o grupo confirmado (e explicitar ausência de exame do grupo na nova extração quando `effective == ("nao_catalogado",)`), nunca `nao_catalogado` como procedimento confirmado, sem autor e sem justificativa.
  - `_decode_and_validate`: receber o conjunto de tipos cuja policy é `"sem_recomendacao"`; tratar sugestão `"sem_recomendacao"` do LLM para qualquer outro tipo como resposta inválida (`"schema"` → retry corretivo único → `llm2_schema`).
  - `_aggregate`: decidir `"recusar"` por `any_refused` (qualquer procedimento com `suggestion == "recusar"`) em vez de `if refused_reasons:`, garantindo paridade com `is_processing_complete`.

- **R3** `apps/cases/procedure_review.py`: preservar em `validate_confirmation` a tolerância de leitura histórica `fallback_applied` para casos antigos já movidos pelo fallback anterior, sem produzir novos.

## Expected blast radius

```yaml
expected_files:
  - apps/pipeline/llm1_service.py
  - apps/pipeline/llm2_service.py
  - apps/pipeline/procedure_reconciliation.py # apenas se Llm1ExtractionResult precisar de ajuste de tipo
  - apps/cases/procedure_review.py            # somente se necessário preservar/ajustar leitura histórica
  - apps/pipeline/tests/test_orchestrator.py
  - apps/pipeline/tests/test_llm1.py
  - apps/pipeline/tests/test_llm2.py
out_of_scope:
  - apps/doctor/, apps/intake/, apps/scheduler/, apps/accounts/
  - migrations, templates, prompts
```

## Failing-before plan

1. `apps/pipeline/tests/test_orchestrator.py`:
   - Substituir `test_grouped_case_post_confirmation_fallback_catch_all` pela jornada «confirmação mantida sem exame do grupo ⇒ linha Sem recomendação, `declared_group` preservado, `CASE_PROCEDURE_SEM_RECOMENDACAO`, `APPLIED` com `outcome="sem_recomendacao"`, `AWAITING_DOCTOR`».
   - Jornadas das entradas de `radiointervencao` (com exame do grupo, misto com `nao_catalogado`, só `nao_catalogado`, vazio, exame de fora ⇒ retido) e confirmação com detecção dentro+fora (`ignored_procedures`).
   - Teste afirmativo garantindo que `declared_group` nunca muda em nenhum desfecho do pipeline.
2. `apps/pipeline/tests/test_llm2.py`:
   - `_review_context` com confirmação de grupo (1 procedimento, múltiplos procedimentos, e desfecho «Sem recomendação»).
   - Rejeição de `sem_recomendacao` do LLM quando a policy é `recomenda_aceitar` (retry corretivo → `llm2_schema`).
   - `_aggregate` retornando `recusar` mesmo com `motivos=[]`.
3. Confirmar RED antes da implementação.

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/pipeline/tests/`
- `TEST_DB_PORT=55438 uv run pytest apps/cases/tests/test_procedure_review.py apps/pipeline/tests/test_human_confirmed_procedures.py apps/pipeline/tests/test_procedure_review_journey.py`
- `TEST_DB_PORT=55438 uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run`

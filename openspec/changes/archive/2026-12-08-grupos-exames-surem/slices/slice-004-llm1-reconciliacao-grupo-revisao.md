# Slice 004: LLM1, Reconciliação por Grupo, Revisão NIR e Fallback Catch-all

## Identity

- **Slice:** 004 — Extração por grupo, reconciliação e revisão NIR
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S4

## Objective

Adaptar o LLM1 (schema por grupo + `nao_catalogado` + `procedimento_nao_catalogado_nome`), a reconciliação por grupo (aceitando múltiplos procedimentos intra-grupo), a revisão de divergência pelo NIR em 7 grupos e o fallback catch-all para `radiointervencao` (`nao_catalogado`) pós-confirmação sem detecção compatível.

## Read first

- `openspec/changes/grupos-exames-surem/design.md` (D5, D6)
- `openspec/changes/grupos-exames-surem/specs/llm-pipeline/spec.md`
- `openspec/changes/grupos-exames-surem/specs/intake-nir/spec.md`
- `apps/pipeline/schemas/__init__.py`
- `apps/pipeline/schemas/base.py`
- `apps/pipeline/schemas/blocks.py`
- `apps/pipeline/procedure_reconciliation.py`
- `apps/pipeline/llm1_service.py`
- `apps/pipeline/orchestrator.py`
- `apps/cases/procedure_review.py`
- `apps/intake/forms.py` (`ProcedureReviewForm`)
- `apps/intake/services.py` (`confirm_case_procedure_review`)
- `apps/intake/views.py` (`procedure_review_confirm`)
- `templates/intake/case_detail.html`

## Requirements

- **R1** `apps/pipeline/schemas/base.py` e `__init__.py`: `ProcedimentoSolicitado` inclui os 14 catalogados + `"nao_catalogado"`. `Llm1Pedido` ganha `procedimento_nao_catalogado_nome: str | None = None` (obrigatório com `evidence_spans` quando `"nao_catalogado"` for detectado). `build_llm1_schema` aceita grupo (ou tipos do grupo): `angioplastia_membros` inclui `AngioFavBlock` como opcional/nullable; `filtro_veia_cava` inclui `FiltroCavaBlock`; `implante_permicath` inclui `PermicathBlock`.
- **R2** `apps/pipeline/procedure_reconciliation.py`: nova função `reconcile_group_with_detected(declared_group, detected)` — compatível se `len(detected) >= 1` e todos os tipos pertencem a `declared_group` (múltiplos intra-grupo passam sem divergência; `nao_catalogado` só é compatível com `radiointervencao`). Caso contrário (`0` detectados ou qualquer tipo fora do grupo) → `has_divergence = True`.
- **R3** `apps/pipeline/llm1_service.py`: para casos com `declared_group`, executa LLM1 usando o grupo, reconcilia via `reconcile_group_with_detected`:
  - Sem divergência: materializa os procedimentos detectados em `CaseProcedure` (`declared_by_nir=True`, `detection_status=DETECTED`, `custom_label` preenchido quando `nao_catalogado`) e avança.
  - Divergência sem confirmação vigente: retém em `LLM_EXTRACTING` (`manual_review_required=True`, `manual_review_reason="procedure_divergence"`, `CASE_GATE_PROCEDURE_DIVERGENCE` com digests `v1:`).
  - Pós-confirmação vigente de grupo: se houver ≥1 procedimento detectado compatível com o grupo confirmado, usa-os; se não houver detecção compatível, resolve via **fallback catch-all** (`declared_group="radiointervencao"`, `CaseProcedure(procedure_type="nao_catalogado", custom_label=...)`), emitindo `CASE_PROCEDURE_REVIEW_APPLIED` e avançando sem nova retenção.
- **R4** `ProcedureReviewForm`, `confirm_case_procedure_review`, `procedure_review_confirm` e `templates/intake/case_detail.html`: revisão NIR passa a operar sobre os **7 grupos SUREM** (escolha única obrigatória + leitura confirmada + justificativa 1–500 chars), preservando validação de digests `v1:` e reprocessamento completo.
- **R5** Casos históricos (`declared_group == ""`) preservam integralmente o fluxo legado de reconciliação e bypass.

## Expected blast radius

```yaml
expected_files:
  - apps/pipeline/schemas/base.py
  - apps/pipeline/schemas/__init__.py
  - apps/pipeline/procedure_reconciliation.py
  - apps/pipeline/llm1_service.py
  - apps/cases/procedure_review.py
  - apps/intake/forms.py
  - apps/intake/services.py
  - apps/intake/views.py
  - templates/intake/case_detail.html
  - apps/pipeline/tests/test_schemas.py
  - apps/pipeline/tests/test_procedure_reconciliation.py
  - apps/pipeline/tests/test_llm1_service.py
  - apps/intake/tests/test_procedure_review_ui.py
  - apps/intake/tests/test_procedure_review.py
out_of_scope:
  - apps/pipeline/policy.py e apps/pipeline/llm2_service.py (slice 005)
```

## Failing-before plan

1. Escrever testes cobrindo: schema LLM1 para `angioplastia_membros` (FAV opcional) e `nao_catalogado` + nome; reconciliação intra-grupo com 2 procedimentos sem divergência; divergência por 0 detectados ou tipo fora do grupo; revisão NIR em 7 grupos; fallback catch-all pós-confirmação sem detecção compatível.
2. Rodar pytest focado e confirmar RED.

## Implementation constraints

- Nunca alterar estados da FSM (17 estados fechados).
- Justificativa livre do NIR nunca é enviada aos prompts/payloads do LLM.

## Validation

- `uv run pytest apps/pipeline/tests/test_schemas.py apps/pipeline/tests/test_procedure_reconciliation.py apps/pipeline/tests/test_llm1_service.py apps/intake/tests/test_procedure_review_ui.py apps/intake/tests/test_procedure_review.py`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

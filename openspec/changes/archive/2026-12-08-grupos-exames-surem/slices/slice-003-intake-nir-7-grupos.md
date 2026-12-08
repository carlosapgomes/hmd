# Slice 003: Entrada NIR em 7 Grupos (Upload, Reenvio e Filtro de Lista)

## Identity

- **Slice:** 003 — Intake NIR com 7 grupos SUREM
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S3

## Objective

Substituir a seleção de 14 procedimentos na entrada do NIR (`IntakeUploadForm`, `CorrectedResubmissionForm`, `submit_report_batch`, `create_case_with_documents`, `create_corrected_resubmission`) e o filtro da lista «Casos em Processamento» pelos 7 grupos SUREM, mantendo exibição íntegra de casos históricos.

## Read first

- `openspec/changes/grupos-exames-surem/design.md` (D4)
- `openspec/changes/grupos-exames-surem/specs/intake-nir/spec.md`
- `apps/intake/forms.py`
- `apps/intake/services.py`
- `apps/intake/views.py`
- `templates/intake/home.html`
- `templates/intake/corrected_resubmission.html`
- `templates/intake/my_cases.html`
- `templates/intake/case_detail.html`
- `static/js/procedure_combobox.js`

## Requirements

- **R1** `IntakeUploadForm` e `CorrectedResubmissionForm` (`apps/intake/forms.py`): campo `declared_group` (ChoiceField obrigatório com os 7 grupos SUREM + placeholder `"Selecione o grupo de procedimento…"`), preservando `data-procedure-combobox=""` em `static/js/procedure_combobox.js`.
- **R2** `submit_report_batch`, `create_case_with_documents` e `create_corrected_resubmission` (`apps/intake/services.py`): validam `declared_group` único contra `PROCEDURE_GROUPS`, gravam `Case.declared_group`, registram `CASE_PROCEDURE_REVIEW_ENABLED` e evento de declaração de grupo na trilha (sem criar `CaseProcedure` artificial na criação — procedimentos são materializados pós-LLM1).
- **R3** `apps/intake/views.py` (`my_cases` + partial) e `templates/intake/my_cases.html`: filtro server-side pelos 7 grupos SUREM (`?group=`, aceitando também casos históricos via mapeamento inverso se aplicável ou filtro direto por `declared_group`), e cards exibindo o grupo declarado + procedimentos identificados quando já disponíveis (com `custom_label` em `nao_catalogado`).
- **R4** `templates/intake/home.html` e `templates/intake/corrected_resubmission.html`: labels e textos orientados a "Grupo de procedimento (SUREM)".

## Expected blast radius

```yaml
expected_files:
  - apps/intake/forms.py
  - apps/intake/services.py
  - apps/intake/views.py
  - templates/intake/home.html
  - templates/intake/corrected_resubmission.html
  - templates/intake/my_cases.html
  - apps/intake/tests/test_upload.py
  - apps/intake/tests/test_procedure_combobox.py
  - apps/intake/tests/test_my_cases.py
  - apps/intake/tests/test_corrected_resubmission.py
out_of_scope:
  - apps/intake/views.py::procedure_review_confirm e apps/intake/services.py::confirm_case_procedure_review (slice 004)
  - apps/pipeline/, apps/doctor/, apps/scheduler/, apps/dashboard/
```

## Failing-before plan

1. Atualizar/adicionar testes em `apps/intake/tests/` esperando exatamente 7 opções de grupo no upload, reenvio corrigido e filtro de «Casos em Processamento», rejeição de grupo inválido/múltiplo e persistência de `Case.declared_group`.
2. Rodar pytest focado e confirmar RED.

## Implementation constraints

- Regras de lote (1 PDF por caso, limites de tamanho/contagem, anexos apenas com 1 PDF) permanecem inalteradas.
- Casos históricos com `declared_group == ""` continuam renderizando seus `CaseProcedure` normalmente em `my_cases` e `case_detail`.

## Validation

- `uv run pytest apps/intake/tests/`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

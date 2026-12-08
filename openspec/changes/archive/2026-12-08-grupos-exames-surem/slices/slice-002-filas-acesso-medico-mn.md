# Slice 002: Roteamento Médico M:N nas Filas, Acesso e Contadores

## Identity

- **Slice:** 002 — Consumidores médicos de roteamento M:N
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S2

## Objective

Migrar `DoctorAccess`, `queue_counters`, `apps/doctor/views.py`, `apps/doctor/presenters.py` e `apps/cases/procedures.py` para consumir o roteamento M:N (`ProcedureSpecialtyRouting`) em vez do atributo estático `doctor_subtipo`, eliminando `KeyError` para `nao_catalogado` e casos históricos.

## Read first

- `openspec/changes/grupos-exames-surem/design.md` (D3, D8, D9)
- `openspec/changes/grupos-exames-surem/specs/doctor-decision/spec.md`
- `apps/cases/routing.py`
- `apps/cases/procedures.py`
- `apps/doctor/access.py`
- `apps/doctor/views.py`
- `apps/doctor/presenters.py`
- `apps/doctor/forms.py`
- `apps/accounts/context_processors.py`

## Requirements

- **R1** `apps/doctor/access.py`: `DoctorAccess` deriva `allowed_types` consultando `get_procedures_for_specialties(...)` (M:N vigente). Generalista (`specialties` vazio) e `admin` seguem vendo tudo.
- **R2** `apps/accounts/context_processors.py` (`queue_counters`): passa a contar usando `DoctorAccess` / `allowed_types` derivado do roteamento M:N (sem mapa estático 1:1).
- **R3** `apps/doctor/views.py`: filtro `?subtype=`, `_pending_counts_by_subtype`, `_accessible_cases`, `_decided_today_cases` e `_queue_item` usam roteamento M:N e `safe_procedure_label` (exibindo `custom_label` quando `nao_catalogado`, e nunca levantando `KeyError` em `procedure_type` histórico).
- **R4** `apps/cases/procedures.py` e `apps/doctor/presenters.py` / `apps/doctor/forms.py`: ordenação canônica trata `nao_catalogado` e tipos legados sem `KeyError`; badges de especialidade exibem as especialidades vinculadas no roteamento M:N vigente.
- **R5** Atualizar testes de roteamento em `apps/doctor/tests/` refletindo `angio_carotidas → neuro`, `flebografia → radio` e cenário M:N (mesmo procedimento visível a duas especialidades).

## Expected blast radius

```yaml
expected_files:
  - apps/cases/procedures.py
  - apps/doctor/access.py
  - apps/doctor/views.py
  - apps/doctor/presenters.py
  - apps/doctor/forms.py
  - apps/accounts/context_processors.py
  - apps/doctor/tests/test_access.py
  - apps/doctor/tests/test_queue.py
  - apps/accounts/tests/test_queue_counters.py
out_of_scope:
  - apps/intake/, apps/pipeline/, apps/scheduler/, apps/dashboard/
```

## Failing-before plan

1. Adicionar testes em `apps/doctor/tests/test_access.py` e `test_queue.py` para: (a) procedimento vinculado a 2 especialidades no M:N aparecendo para ambas; (b) `angio_carotidas` visível a `neuro` e `flebografia` visível a `radio`; (c) `nao_catalogado` com `custom_label` renderizado sem `KeyError` na fila e no detalhe.
2. Rodar pytest focado e confirmar RED.

## Implementation constraints

- Não quebrar o contrato do `case_work_lock` quando um caso M:N aparece para 2 especialidades simultaneamente.
- Evitar N+1 queries na montagem da fila (pré-carregar mapa de roteamento uma vez por request).

## Validation

- `uv run pytest apps/doctor/tests/ apps/accounts/tests/test_queue_counters.py`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

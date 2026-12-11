# Slice 003: Fila médica por grupo e rótulos de especialidade

## Identity

- **Slice:** 003 — Acesso médico, filtros SQL, contadores e rótulos de especialidade por grupo
- **Change:** `sem-recomendacao-por-grupo`
- **Tasks:** `../tasks.md` → S3

## Objective

Unificar o acesso médico em um predicado/construtor SQL único que roteia a linha «Sem recomendação» (`nao_catalogado`) de casos com grupo pelas especialidades do grupo (`get_specialties_for_group`), mantendo o fluxo histórico sem grupo pelo M:N do tipo, e atualizar os rótulos de especialidade exibidos na fila médica, formulário de decisão, presenter médico e agendador.

## Read first

- `openspec/changes/sem-recomendacao-por-grupo/design.md` (D4, D9)
- `openspec/changes/sem-recomendacao-por-grupo/specs/doctor-decision/spec.md`
- `openspec/changes/sem-recomendacao-por-grupo/specs/case-management/spec.md`
- `openspec/changes/sem-recomendacao-por-grupo/specs/scheduling/spec.md`
- `apps/cases/routing.py` (`get_specialties_for_group`, `get_groups_for_specialties`, `specialties_for_declared_row`)
- `apps/doctor/access.py` (`DoctorAccess`, `can_access_case`)
- `apps/doctor/views.py` (`_accessible_cases`, `_decided_today_cases`, `_pending_counts_by_subtype`, `_queue_item`, re-check por card, detalhe/decide)
- `apps/accounts/context_processors.py` (`queue_counters`)
- `apps/doctor/forms.py` (`DoctorDecisionForm._load_subtypes`)
- `apps/doctor/presenters.py` (`_specialties_label_map`)
- `apps/scheduler/views.py` e `apps/scheduler/presenters.py` (`_procedure_subtype`)

## Requirements

- **R1** `apps/doctor/access.py`:
  - Extrair `cases_for_specialties_q(specialties: Iterable[str]) -> Q` (usando `Exists(CaseProcedure.objects.filter(case=OuterRef("pk"), declared_by_nir=True, ...))` ou `Q` sobre a mesma row de `procedures`) com as três cláusulas:
    1. por tipo: `procedure_type ∈ allowed − {nao_catalogado}`;
    2. legado: `declared_group == ""` e `procedure_type == "nao_catalogado"` (somente quando `"nao_catalogado" ∈ allowed`);
    3. por grupo: `declared_group ∈ get_groups_for_specialties(specialties)` e `procedure_type == "nao_catalogado"`.
  - `DoctorAccess.access_q() -> Q | None`: retorna `None` para `admin` e médico generalista (sem subtipos); `Q(pk__in=[])` para papel fora da matriz; senão `cases_for_specialties_q(self.subtypes)` (armazenando `subtypes` em `DoctorAccess` para uso sem re-query).
  - `DoctorAccess.allows_case(declared_types: Iterable[str], declared_group: str = "") -> bool`: usa `specialties_for_declared_row(declared_group, pt)` por row declarada (com interseção não vazia com `self.subtypes`; `True` se `allowed_types is None`); `can_access_case` passa `case.declared_group`.

- **R2** `apps/doctor/views.py` e `apps/accounts/context_processors.py`:
  - Todos os filtros SQL de acesso (`_accessible_cases`, `_decided_today_cases`, `_pending_counts_by_subtype` e `queue_counters`) passam a consumir `access.access_q()`.
  - Os filtros secundários `if subtype:` (`_accessible_cases`, `_decided_today_cases`) e o loop `for subtype in subtype_options:` de `_pending_counts_by_subtype` passam a consumir `cases_for_specialties_q((subtype,))` (assim generalista/admin filtrando `?subtype=neuro` ou `?subtype=radio` e os badges de subtipo seguem a regra por grupo).
  - O re-check por card na fila usa `access.allows_case(_declared_types_of_case(case), case.declared_group)`.
  - `_queue_item` e filtro client-side usam `specialties_for_declared_row(case.declared_group, row.procedure_type)` para calcular o rótulo de especialidade de cada row declarada (sem N+1).

- **R3** `apps/doctor/forms.py`, `apps/doctor/presenters.py`, `apps/scheduler/views.py` e `apps/scheduler/presenters.py`:
  - `DoctorDecisionForm._load_subtypes`: usa `specialties_for_declared_row(case.declared_group, pt)`.
  - `apps/doctor/presenters.py` (`_specialties_label_map`): usa `specialties_for_declared_row(case.declared_group, pt)` apenas para rows declaradas (`declared_by_nir=True`), mantendo rows detectadas não declaradas com o roteamento do tipo.
  - `apps/scheduler/views.py` e `apps/scheduler/presenters.py`: exibem especialidades derivadas de `specialties_for_declared_row(case.declared_group, procedure_type)` para a row `nao_catalogado` em caso com grupo (casos históricos sem grupo mantêm o roteamento do tipo; demais procedimentos mantêm o comportamento atual).

## Expected blast radius

```yaml
expected_files:
  - apps/doctor/access.py
  - apps/doctor/views.py
  - apps/doctor/forms.py
  - apps/doctor/presenters.py
  - apps/accounts/context_processors.py
  - apps/scheduler/views.py
  - apps/scheduler/presenters.py
  - apps/doctor/tests/test_access.py
  - apps/doctor/tests/test_queue.py
  - apps/doctor/tests/test_decided_today.py
  - apps/doctor/tests/test_decision.py
  - apps/accounts/tests/test_queue_counters.py
  - apps/scheduler/tests/test_views.py
out_of_scope:
  - apps/pipeline/, apps/intake/, templates/intake/, templates/accounts/manual.html
  - migrations
```

## Failing-before plan

1. `apps/doctor/tests/test_access.py`, `test_queue.py`, `test_decided_today.py`, `apps/accounts/tests/test_queue_counters.py`:
   - Caso em `neurointervencao` com única linha `nao_catalogado`: visível a `neuro` (fila, contadores, «Decididos Hoje», detalhe, POST 200), invisível a `radio` (fila, contadores, «Decididos Hoje», detalhe/POST 403).
   - Caso em `radiointervencao` com `nao_catalogado`: visível a `radio`, invisível a `neuro`.
   - Generalista e `admin` sem filtro veem todos; filtrando `?subtype=neuro` veem o de `neurointervencao` e não veem ao filtrar `?subtype=radio`, com `_pending_counts_by_subtype` coerente.
   - Caso histórico com `declared_group=""` e `nao_catalogado` segue pelo M:N do tipo (`radio`).
2. `apps/scheduler/tests/test_views.py`: card/detalhe do agendador exibe especialidade `neuro` (não `radio`) para linha «Sem recomendação» em `neurointervencao` e mantém `radio` para histórico sem grupo.
3. Confirmar RED antes da implementação.

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/doctor/tests/ apps/accounts/tests/test_queue_counters.py apps/scheduler/tests/test_views.py`
- `TEST_DB_PORT=55438 uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run`

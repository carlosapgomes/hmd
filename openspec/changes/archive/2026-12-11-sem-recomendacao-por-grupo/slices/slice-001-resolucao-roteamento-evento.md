# Slice 001: Resolução por grupo, roteamento por grupo e evento de trilha

## Identity

- **Slice:** 001 — Fundação pura de resolução por grupo, roteamento por grupo e evento de trilha
- **Change:** `sem-recomendacao-por-grupo`
- **Tasks:** `../tasks.md` → S1

## Objective

Implementar e unit-testar os três blocos fundacionais da change antes de alterar o pipeline ou as filas:
1. A função pura `resolve_group_detection` (tabela de decisão D1 + composição do rótulo `custom_label` D2).
2. As funções de roteamento por grupo em `apps/cases/routing.py` (D4).
3. O novo tipo de evento `CASE_PROCEDURE_SEM_RECOMENDACAO` em `apps/cases/events.py` com rótulo e badge em `apps/cases/event_trail.py` (D3).

## Read first

- `openspec/changes/sem-recomendacao-por-grupo/proposal.md`
- `openspec/changes/sem-recomendacao-por-grupo/design.md` (D1, D2, D3, D4)
- `openspec/changes/sem-recomendacao-por-grupo/specs/llm-pipeline/spec.md`
- `openspec/changes/sem-recomendacao-por-grupo/specs/case-management/spec.md`
- `apps/pipeline/procedure_reconciliation.py`
- `apps/cases/routing.py`
- `apps/cases/events.py`
- `apps/cases/event_trail.py`
- `apps/cases/procedure_catalog.py`
- `apps/pipeline/tests/test_reconciliation.py`
- `apps/cases/tests/test_procedure_routing.py`
- `apps/cases/tests/test_event_trail.py`

## Requirements

- **R1** `apps/pipeline/procedure_reconciliation.py`: definir `GroupResolution` (frozen dataclass com `action`, `group`, `effective`, `in_group`, `out_of_group`, `uncataloged`, `ignored`, `label_names`, `custom_label`) e `resolve_group_detection(declared_group, detected, *, confirmed, uncataloged_name="") -> GroupResolution` seguindo exatamente a tabela de decisão D1:
  - Entrada (`confirmed=False`), grupo ≠ catch-all: `out_of_group == ()` e `not uncataloged` e `in_group != ()` ⇒ `action="recommend"`, `effective=in_group`; caso contrário ⇒ `action="retain"`, `effective=()`.
  - Entrada (`confirmed=False`), grupo = catch-all (`radiointervencao`):
    - `in_group != ()` ⇒ `action="recommend"`, `effective=in_group + (("nao_catalogado",) if uncataloged else ())`, `ignored=out_of_group`;
    - `in_group == ()` e `out_of_group != ()` ⇒ `action="retain"`, `effective=()`;
    - `in_group == ()` e `out_of_group == ()` ⇒ `action="sem_recomendacao"`, `effective=("nao_catalogado",)`.
  - Pós-confirmação (`confirmed=True`), qualquer grupo:
    - `in_group != ()` ⇒ `action="recommend"`, `effective=in_group + (("nao_catalogado",) if is_catch_all and uncataloged else ())`, `ignored` = detectados fora de `effective`;
    - caso contrário ⇒ `action="sem_recomendacao"`, `effective=("nao_catalogado",)`, `ignored=out_of_group`.
  - Composição de `custom_label` (D2):
    - Quando `action == "sem_recomendacao"`: nomes das detecções na ordem canônica (catalogados pelo rótulo do catálogo, `nao_catalogado` por `uncataloged_name.strip()` ou `UNCATALOGED_PROCEDURE_LABEL`), unidos por `" + "`; sem detecção, rótulo do grupo; se exceder 120 caracteres, truncar em `117` + `"…"`.
    - Quando `action == "recommend"` no catch-all com `in_group` ≠ ∅ e `uncataloged=True`: `custom_label` = `uncataloged_name.strip()` (nunca concatenado com `in_group`).
    - Nos demais casos: `custom_label = ""`.
  - Preservar `reconcile_group_with_detected` intacto até S2 removê-lo/substituí-lo, para não quebrar callers/testes existentes antes de S2.

- **R2** `apps/cases/routing.py`: adicionar:
  - `get_specialties_for_group(group_slug: str) -> frozenset[str]`: consulta única `ProcedureSpecialtyRouting.objects.filter(procedure_type__in=group.procedure_types).values_list("specialty__name", flat=True)` (onde `group.procedure_types` já inclui `nao_catalogado` no catch-all e apenas os catalogados nos demais); aplica fallback `frozenset({FALLBACK_SPECIALTY})` somente se a união for vazia.
  - `get_groups_for_specialties(specialties: Iterable[str]) -> frozenset[str]`: grupos cuja `get_specialties_for_group(g.slug)` tem interseção não vazia com `specialties`.
  - `specialties_for_declared_row(declared_group: str, procedure_type: str) -> frozenset[str]`: se `declared_group` não vazio e `procedure_type == UNCATALOGED_PROCEDURE_TYPE`, retorna `get_specialties_for_group(declared_group)`; senão `get_specialties_for_procedure(procedure_type)`.

- **R3** `apps/cases/events.py` e `apps/cases/event_trail.py`: adicionar `CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO = "procedure_sem_recomendacao"` (rótulo `"Sem recomendação aberta no grupo"`) e registrá-lo nos mapas de rótulo e badge de `event_trail.py` para manter o anti-drift 100% verde.

## Expected blast radius

```yaml
expected_files:
  - apps/pipeline/procedure_reconciliation.py
  - apps/cases/routing.py
  - apps/cases/events.py
  - apps/cases/event_trail.py
  - apps/pipeline/tests/test_reconciliation.py
  - apps/cases/tests/test_procedure_routing.py
  - apps/cases/tests/test_event_trail.py
out_of_scope:
  - apps/pipeline/llm1_service.py, apps/pipeline/llm2_service.py, apps/pipeline/orchestrator.py
  - apps/doctor/, apps/intake/, apps/scheduler/, apps/accounts/
  - migrations, templates
```

## Failing-before plan

1. `apps/pipeline/tests/test_reconciliation.py`: testes cobrindo todas as linhas da tabela D1 (entrada com/sem catch-all, pós-confirmação com/sem catch-all, detecção mista, vazia, só `nao_catalogado`, 2 de outro grupo) + composição de `custom_label` (ordem canônica, `" + "`, truncagem em 117 + `"…"` = 120 chars, catch-all misto usando só `uncataloged_name`).
2. `apps/cases/tests/test_procedure_routing.py`: testes para `get_specialties_for_group` (seed, M:N editado, grupo sem vínculo algum ⇒ `{radio}` sem vazar por um único tipo sem vínculo), `get_groups_for_specialties` e `specialties_for_declared_row` (com grupo vs histórico sem grupo).
3. `apps/cases/tests/test_event_trail.py`: assert do novo tipo `CASE_PROCEDURE_SEM_RECOMENDACAO` e anti-drift.
4. Rodar pytest focado e confirmar RED antes da implementação.

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/pipeline/tests/test_reconciliation.py apps/cases/tests/test_procedure_routing.py apps/cases/tests/test_event_trail.py`
- `TEST_DB_PORT=55438 uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run`

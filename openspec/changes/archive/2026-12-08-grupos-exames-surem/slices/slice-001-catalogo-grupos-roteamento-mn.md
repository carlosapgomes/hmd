# Slice 001: Catálogo de 7 Grupos, `nao_catalogado` e Roteamento M:N no Admin

## Identity

- **Slice:** 001 — Domínio base (catálogo + modelos + migrations + admin M:N)
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S1

## Objective

Definir os 7 grupos SUREM (`PROCEDURE_GROUPS`) e o tipo `nao_catalogado` em `apps/cases/procedure_catalog.py`, adicionar `Case.declared_group`, `CaseProcedure.custom_label` e o modelo `ProcedureSpecialtyRouting` (com data migration idempotente de seed inicial e edição protegida no Django Admin), mantendo 100% de retrocompatibilidade histórica.

## Read first

- `AGENTS.md` (§2 quality gate, §5 TDD)
- `openspec/changes/grupos-exames-surem/proposal.md`
- `openspec/changes/grupos-exames-surem/design.md` (D1, D2, D3)
- `openspec/changes/grupos-exames-surem/specs/case-management/spec.md`
- `apps/cases/procedure_catalog.py`
- `apps/cases/models.py`
- `apps/cases/admin.py` (se existir)
- `apps/accounts/models.py` (`DoctorSpecialty`)

## Requirements

- **R1** `apps/cases/procedure_catalog.py`: definir `UNCATALOGED_PROCEDURE_TYPE = "nao_catalogado"` (label `"Procedimento não catalogado"`, `criteria_section=None`, `anesthetic_support=True`) e `PROCEDURE_GROUPS` com exatamente os 7 grupos (`cardiologia`, `angioplastia_membros`, `arteriografia`, `filtro_veia_cava`, `implante_permicath`, `neurointervencao`, `radiointervencao` com `is_catch_all=True`). Manter os 14 procedimentos em `PROCEDURE_PROFILES` intactos (seções S1–S8 e flags anestésicas).
- **R2** Helpers puros em `procedure_catalog.py`: `get_procedure_group(slug)`, `group_contains_procedure(group_slug, procedure_type)`, `groups_for_procedure(procedure_type)`, `safe_procedure_label(procedure_type, custom_label="")` (nunca lança `KeyError` para histórico). `catalog_problems()` valida coerência bidirecional dos 7 grupos e cobertura dos 14 tipos + `nao_catalogado`.
- **R3** `apps/cases/models.py` + migration aditiva:
  - `Case.declared_group = CharField(max_length=30, blank=True, default="")` (validado contra `PROCEDURE_GROUPS` quando não vazio).
  - `CaseProcedure.custom_label = CharField(max_length=120, blank=True, default="")`.
  - `_validate_procedure_type_in_catalog` aceita os 14 catalogados e `nao_catalogado`.
  - `ProcedureSpecialtyRouting(procedure_type=CharField(max_length=20), specialty=ForeignKey("accounts.DoctorSpecialty", on_delete=models.PROTECT))` com `UniqueConstraint(fields=["procedure_type", "specialty"])`.
- **R4** Data migration idempotente em `apps/cases/migrations/`: popula `ProcedureSpecialtyRouting` com o seed inicial 1:1 (`angio_carotidas → neuro`, `flebografia → radio`, `nao_catalogado → radio`, demais 12 mantidos no subtipo original).
- **R5** Serviço/helper de consulta `get_specialties_for_procedure(procedure_type) -> frozenset[str]` e `get_procedures_for_specialties(specialties) -> frozenset[str]` em `apps/cases/routing.py` (com fallback defensivo para `{"radio"}` se algum tipo não tiver vínculo no banco). `apps/accounts` NÃO importa `apps/cases`.
- **R6** Django Admin em `apps/cases/admin.py`: expõe edição do roteamento M:N `ProcedureSpecialtyRouting` e bloqueia (via validação de formulário/admin) remover a última especialidade de qualquer procedimento (anti-órfão).

## Expected blast radius

```yaml
expected_files:
  - apps/cases/procedure_catalog.py
  - apps/cases/models.py
  - apps/cases/routing.py
  - apps/cases/admin.py
  - apps/cases/migrations/00xx_groups_and_routing.py
  - apps/cases/migrations/00xx_seed_procedure_routing.py
  - apps/cases/tests/test_procedure_catalog.py
  - apps/cases/tests/test_procedure_routing.py
out_of_scope:
  - apps/accounts/ (não importar apps/cases)
  - apps/doctor/, apps/intake/, apps/pipeline/, apps/scheduler/, apps/dashboard/
```

## Failing-before plan

1. Escrever testes unitários em `apps/cases/tests/test_procedure_catalog.py` cobrindo `PROCEDURE_GROUPS` (7 grupos), `nao_catalogado`, `group_contains_procedure`, `safe_procedure_label`.
2. Escrever testes em `apps/cases/tests/test_procedure_routing.py` cobrindo `Case.declared_group`, `CaseProcedure.custom_label`, seed M:N inicial (`angio_carotidas → neuro`, `flebografia → radio`, `nao_catalogado → radio`), consulta M:N, fallback `radio` e bloqueio de remoção da última especialidade no Admin.
3. Rodar pytest focado e confirmar RED antes de implementar.

## Implementation constraints

- Migrations estritamente aditivas; nenhum backfill destrutivo de `CaseProcedure` existentes.
- `CaseProcedure.procedure_type` mantém `max_length=20`.
- `seed_procedure_catalog` segue idempotente reportando 14 tipos catalogados + `nao_catalogado` e 7 grupos.

## Validation

- `uv run pytest apps/cases/tests/test_procedure_catalog.py apps/cases/tests/test_procedure_routing.py`
- `uv run python manage.py makemigrations --check --dry-run`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

# Slice 003: Recuperação de Casos Presos (`recover_stale_llm_cases`)

## Identity
- **Slice:** 003 — Rotina e comando `recover_stale_llm_cases`
- **Change:** `gemini-flex-resilience`
- **Task:** `../tasks.md` -> S3

## Objective
Disponibilizar a função `recover_stale_llm_cases()` e o comando operacional `manage.py recover_stale_llm_cases` para re-enfileirar com segurança apenas casos realmente presos no pipeline LLM após crashes de worker, sem tocar casos `CLEANED`, retidos em divergência ou já com retry agendado.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/gemini-flex-resilience/design.md` — seção D4
- `openspec/changes/gemini-flex-resilience/specs/llm-pipeline/spec.md`
- `apps/pipeline/tasks.py`
- `apps/cases/models.py`
- `apps/pipeline/management/commands/llm_check.py`

## Requirements
- **R1** `apps/pipeline/tasks.py::recover_stale_llm_cases() -> int` seleciona casos com `status__in=[CaseStatus.LLM_EXTRACTING, CaseStatus.LLM_SUMMARIZING]`, `manual_review_required=False`, `updated_at < now - timedelta(seconds=GEMINI_FLEX_TIMEOUT_SECONDS + 120)`, sem lock ativo (`locked_until__isnull=True` ou `locked_until__lte=now`) e sem `Schedule` pendente (`llm-flex-retry:{case_id}` ou `procedure-review-recovery:{case_id}:*`), enfileira cada caso elegível via `enqueue_case_pipeline(case.case_id)` e retorna a contagem re-enfileirada.
- **R2** Casos em `CLEANED`, casos com `manual_review_required=True` (divergência retida para revisão NIR), casos recentes (`updated_at` dentro da janela), casos com lock ativo (`locked_until > now`) ou com `Schedule` pendente nunca são re-enfileirados.
- **R3** O comando `apps/pipeline/management/commands/recover_stale_llm_cases.py` invoca `recover_stale_llm_cases()` e imprime a contagem re-enfileirada em `stdout` (sem expor PHI ou conteúdo clínico).

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | Teste pytest em `apps/pipeline/tests/test_recover_stale_llm_cases.py` confirmando que caso preso em `LLM_EXTRACTING` e caso preso em `LLM_SUMMARIZING` (elegíveis) são re-enfileirados via `enqueue_case_pipeline` e retornam contagem `2` | — |
| R2 | Testes pytest cobrindo cada exclusão: `CLEANED`, `manual_review_required=True`, caso recente, `locked_until > now`, `Schedule` `llm-flex-retry:{case_id}` e `Schedule` `procedure-review-recovery:{case_id}:1` (contagem `0`, zero chamadas a `enqueue_case_pipeline`) | — |
| R3 | Teste pytest executando `call_command("recover_stale_llm_cases", stdout=buf)` e verificando saída numérica/contagem sem PHI | Execução limpa sem erros de tipo (`mypy`) |

## Expected blast radius
```yaml
expected_files:
  - apps/pipeline/tasks.py
  - apps/pipeline/management/commands/recover_stale_llm_cases.py
  - apps/pipeline/tests/test_recover_stale_llm_cases.py
out_of_scope:
  - apps/pipeline/orchestrator.py
  - apps/pipeline/flex_retry.py
  - apps/cases/models.py
  - apps/cases/migrations/**
  - apps/attachments/**
  - config/settings/**
```
Preserved behavior: `enqueue_case_pipeline`, `schedule_procedure_review_recovery` e `schedule_flex_retry` permanecem intactos; nenhum caso fora dos critérios estritos é tocado.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run --no-sync pytest apps/pipeline/tests/test_recover_stale_llm_cases.py`
- **Expected failure:** `RED` antes da implementação com `ImportError` para `recover_stale_llm_cases` e `CommandError` ("Unknown command: 'recover_stale_llm_cases'").
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, mockando `enqueue_case_pipeline`).

## Implementation constraints
- Usar `django.utils.timezone.now()` (aware) para todo cálculo de janela temporal.
- Não criar `Schedule` recorrente automático neste slice — apenas a função e o comando operacional.
- Nenhuma migration nova.

## Validation
- **Focused:** `uv run --no-sync pytest apps/pipeline/tests/test_recover_stale_llm_cases.py`
- **Structural:** confirmar no teste que `manual_review_required=True` e `Schedule` pendente produzem `0` chamadas a `enqueue_case_pipeline` (aprova: 0; falha: >= 1).
- **Project gates:** conforme `AGENTS.md`.
- **Runtime / UI verification:** não aplicável neste slice.

## Acceptance criteria
- [ ] `R1` aprovado: `recover_stale_llm_cases()` re-enfileira casos elegíveis em `LLM_EXTRACTING` e `LLM_SUMMARIZING` e retorna a contagem exata.
- [ ] `R2` aprovado: todos os casos excluídos (`CLEANED`, `manual_review_required=True`, recente, lock ativo, `Schedule` pendente) são ignorados.
- [ ] `R3` aprovado: comando `manage.py recover_stale_llm_cases` funciona via `call_command` e não vaza PHI.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, decisão não aprovada ou expansão material de escopo. O worker conclui **somente** com `READY_FOR_REVIEW` ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

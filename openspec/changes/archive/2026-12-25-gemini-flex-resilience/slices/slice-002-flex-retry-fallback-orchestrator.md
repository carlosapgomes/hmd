# Slice 002: Retry Não-Bloqueante, Fallback Automático e Auditoria no Orquestrador

## Identity
- **Slice:** 002 — Eventos, `flex_retry.py`, `schedule_flex_retry` e integração resiliente no `orchestrator.py`
- **Change:** `gemini-flex-resilience`
- **Task:** `../tasks.md` -> S2

## Objective
Implementar o ciclo resiliente do tier `flex` sem bloquear workers (`Schedule.ONCE` com backoff, promoção automática para `standard` ao esgotar SLA, 1 retry curto `30s` pós-fallback, renovação de lease entre `LLM1` e `LLM2`, reaproveitamento do checkpoint `LLM_SUMMARIZING` e eventos na trilha), preservando comportamento legado fora do modo Flex.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/gemini-flex-resilience/design.md` — seções D3 e D4
- `openspec/changes/gemini-flex-resilience/specs/llm-pipeline/spec.md`
- `apps/cases/events.py`
- `apps/cases/event_trail.py`
- `apps/cases/tests/test_event_trail.py`
- `apps/pipeline/llm.py`
- `apps/pipeline/llm1_service.py`
- `apps/pipeline/llm2_service.py`
- `apps/pipeline/orchestrator.py`
- `apps/pipeline/tasks.py`
- `apps/pipeline/tests/test_orchestrator.py`
- `apps/pipeline/tests/test_llm1.py`
- `apps/pipeline/tests/test_llm2.py`

## Requirements
- **R1** `apps/cases/events.py` adiciona `CASE_LLM_RETRY_SCHEDULED` e `CASE_LLM_FALLBACK_STANDARD`, com rótulos pt-BR ("Nova tentativa de análise agendada (Flex)" e "Fallback automático para tier padrão") e badges correspondentes em `apps/cases/event_trail.py` (`EVENT_LABELS` e `EVENT_BADGE_CSS`), mantendo `test_event_trail.py` anti-drift verde.
- **R2** `apps/pipeline/flex_retry.py` encapsula a lógica pura de estado `Case.llm_execution_metadata["flex_retry"]` (`started_at`, `attempts`, `standard_attempts`, `fallback_active`, `completed`), reset seguro quando `completed=True`, orçamento dinâmico de timeout (`min(flex_timeout, max(30, int(remaining_sla)))`), tabela de backoff `(60, 120, 240, 300)` limitada a `max(5, int(remaining_sla - 30))` e decisão de retry vs. fallback vs. fail.
- **R3** `apps/pipeline/llm1_service.py` e `apps/pipeline/llm2_service.py` aceitam parâmetros opcionais `client: LlmClient | None = None` e `service_tier: str | None = None` (100% retrocompatíveis) e gravam o `service_tier` efetivo em `Case.llm_execution_metadata`.
- **R4** `apps/pipeline/tasks.py::schedule_flex_retry(case_id, delay_seconds)` agenda `Schedule.ONCE` no cluster `llm` com alvo `apps.pipeline.orchestrator.process_case_pipeline`, `args` serializados em `str(case_id)` e nome determinístico deduplicado `llm-flex-retry:{case_id}` (tratando `IntegrityError`/corrida).
- **R5** `apps/pipeline/orchestrator.py` integra o modo Flex (`LLM_PROVIDER == "gemini"` e `GEMINI_SERVICE_TIER == "flex"`) com: renovação de lease (`renew_case_lock`) entre `LLM1` e `LLM2`, reavaliação de `remaining_sla` antes de cada estágio, loop de no máximo 2 passagens, retry não-bloqueante via `schedule_flex_retry` (zero `time.sleep`), promoção imediata para `standard` ao esgotar SLA (`CASE_LLM_FALLBACK_STANDARD` + `flex_fallback_used=True`), exatamente 1 retry curto de `30s` em `standard` pós-fallback antes de `FAILED`, reaproveitamento do checkpoint `LLM_SUMMARIZING` (não rechama `LLM1` após falha em `LLM2`), e respeito a `CaseStatus.CLEANED`.
- **R6** Fora do modo Flex (`LLM_PROVIDER="openrouter"` ou `GEMINI_SERVICE_TIER` vazio/`"standard"`), falhas transitórias e permanentes mantêm o comportamento legado (`FAILED` imediato); erros permanentes (`transient=False`, ex.: `400`) falham imediatamente mesmo em modo Flex.

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | `apps/cases/tests/test_event_trail.py` verde com novos eventos `CASE_LLM_RETRY_SCHEDULED` e `CASE_LLM_FALLBACK_STANDARD` | Inspeção de `EVENT_LABELS` e `EVENT_BADGE_CSS` |
| R2 | Testes unitários puros para `apps/pipeline/flex_retry.py` cobrindo init/reset de `started_at`, orçamento dinâmico, backoff `(60, 120, 240, 300)`, limite de SLA e transição pós-fallback | Sem imports de rede ou I/O externo |
| R3 | Testes em `test_llm1.py`/`test_llm2.py` cobrindo `client`/`service_tier` opcionais e gravação do `service_tier` efetivo em `Case.llm_execution_metadata` | Chamadas existentes sem novos kwargs continuam verdes |
| R4 | Teste pytest validando `schedule_flex_retry` criando `Schedule.ONCE` no cluster `llm` com nome deduplicado `llm-flex-retry:{case_id}` | Tratamento de corrida (`IntegrityError`) |
| R5 | Testes offline em `apps/pipeline/tests/test_orchestrator.py` cobrindo: `503` em `LLM1` dentro do SLA agenda retry e libera lease; checkpoint `LLM_SUMMARIZING` não rechama `LLM1`; SLA excedido promove para `standard` na mesma passagem com `flex_fallback_used=True`; `503` em `standard` pós-fallback faz exatamente 1 retry `30s` e falha na segunda | Checagem estrutural `rg "time\.sleep" apps/pipeline/flex_retry.py apps/pipeline/orchestrator.py` (esperado: 0 ocorrências) |
| R6 | Testes em `test_orchestrator.py` cobrindo `400` permanente em Flex → `FAILED` imediato e `503` fora de Flex → `FAILED` imediato | Regressão completa de `test_orchestrator.py` |

## Expected blast radius
```yaml
expected_files:
  - apps/cases/events.py
  - apps/cases/event_trail.py
  - apps/pipeline/flex_retry.py
  - apps/pipeline/llm1_service.py
  - apps/pipeline/llm2_service.py
  - apps/pipeline/tasks.py
  - apps/pipeline/orchestrator.py
  - apps/cases/tests/test_event_trail.py
  - apps/pipeline/tests/test_flex_retry.py
  - apps/pipeline/tests/test_llm1.py
  - apps/pipeline/tests/test_llm2.py
  - apps/pipeline/tests/test_orchestrator.py
out_of_scope:
  - apps/pipeline/management/commands/recover_stale_llm_cases.py
  - apps/attachments/**
  - config/settings/**
  - apps/cases/models.py
  - apps/cases/migrations/**
```
Preserved behavior: todo o fluxo de divergência (`manual_review_required`), reapresentação, `HD-001`, `CLEANED` e falha imediata fora do modo Flex permanece intacto.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run --no-sync pytest apps/cases/tests/test_event_trail.py apps/pipeline/tests/test_flex_retry.py apps/pipeline/tests/test_orchestrator.py apps/pipeline/tests/test_llm1.py apps/pipeline/tests/test_llm2.py`
- **Expected failure:** `RED` antes da implementação com `ImportError` para `apps.pipeline.flex_retry`/`schedule_flex_retry`, `AttributeError` para `CASE_LLM_RETRY_SCHEDULED`/`CASE_LLM_FALLBACK_STANDARD`, e `503` em modo Flex derrubando o caso direto para `FAILED`.
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, sem rede).

## Implementation constraints
- Proibido usar `time.sleep` em `flex_retry.py` ou `orchestrator.py`.
- Ao liberar a execução para retry agendado, nunca deixar a lease `worker_llm` presa (o `finally` de `orchestrator.py` deve liberar).
- Manter payloads dos novos eventos estritamente técnicos (tentativa, delay, motivo/status HTTP — nunca texto clínico, tokens ou PHI).
- Nenhuma migration nova.

## Validation
- **Focused:** `uv run --no-sync pytest apps/cases/tests/test_event_trail.py apps/pipeline/tests/test_flex_retry.py apps/pipeline/tests/test_orchestrator.py apps/pipeline/tests/test_llm1.py apps/pipeline/tests/test_llm2.py`
- **Structural:** `rg "time\.sleep" apps/pipeline/flex_retry.py apps/pipeline/orchestrator.py` (esperado: 0 ocorrências — aprova: 0; falha: >= 1).
- **Project gates:** conforme `AGENTS.md`.
- **Runtime / UI verification:** não aplicável neste slice.

## Acceptance criteria
- [ ] `R1` aprovado: novos eventos em `events.py` e `event_trail.py` com `test_event_trail.py` verde.
- [ ] `R2` aprovado: `flex_retry.py` puro coberto por testes unitários.
- [ ] `R3` aprovado: `llm1_service` e `llm2_service` aceitam `client`/`service_tier` opcionais e gravam `service_tier` efetivo.
- [ ] `R4` aprovado: `schedule_flex_retry` cria `Schedule.ONCE` deduplicado no cluster `llm`.
- [ ] `R5` aprovado: `orchestrator.py` cumpre retry não-bloqueante, checkpoint `LLM_SUMMARIZING`, renovação de lease, fallback imediato ao SLA, 1 retry curto em `standard` e respeito a `CLEANED`, com 0 ocorrências de `time.sleep`.
- [ ] `R6` aprovado: erro permanente e modo não-Flex mantêm `FAILED` imediato.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, conflito com as guardas de reapresentação/`HD-001` no `orchestrator.py`, decisão não aprovada ou expansão material de escopo. O worker conclui **somente** com `READY_FOR_REVIEW` ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

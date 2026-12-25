# Proposal

## Why

A Fase 1 (`google-genai-provider`, v0.1.37) colocou o SDK oficial `google-genai` em produção operando no modo `standard`. Para reduzir o custo de inferência (~50%) no pipeline assíncrono `LLM1`/`LLM2` sem perder casos por `503`/`429`/timeout, sem bloquear workers com `time.sleep` e sem estourar SLA ou expirar leases de lock, esta Fase 2 habilita o modo `service_tier="flex"` resiliente com retry não-bloqueante, fallback automático para `standard` e recuperação de casos presos.

## What Changes

- Suporte a `GEMINI_SERVICE_TIER` (`""`, `"standard"`, `"flex"`), `GEMINI_FLEX_TIMEOUT_SECONDS` (default `420`), `GEMINI_FLEX_SLA_SECONDS` (default `900`) e `GEMINI_FLEX_FALLBACK_TO_STANDARD` (default `true`), com validação fail-closed no boot de produção (incluindo `retry > timeout` no `Q_CLUSTER` e `CASE_LOCK_LEASE_SECONDS_LLM > GEMINI_FLEX_TIMEOUT_SECONDS` quando Flex ativo).
- Lease dedicada `CASE_LOCK_LEASE_SECONDS_LLM` (default `600s`) para o contexto `worker_llm` em `apps/cases/locks.py`, com renovação entre `LLM1` e `LLM2`, evitando expiração de lease durante chamadas Flex longas.
- Ajuste de concorrência do cluster `llm` (`workers=4`, `timeout=1080`, `retry=1200`, configuráveis por env) em `config/settings/base.py` e passthrough em `docker-compose.prod.yml`.
- Retry não-bloqueante no tier `flex` via `Schedule.ONCE` no cluster `llm` (backoff `(60, 120, 240, 300)` s, liberando worker e lease), aproveitando o checkpoint nativo `LLM_EXTRACTING` → `LLM_SUMMARIZING` da FSM para nunca rechamar `LLM1` quando apenas `LLM2` falha.
- Promoção automática para `standard` na mesma passagem ao atingir o SLA (máx. 2 passagens), com 1 retry curto de `30s` em `standard` pós-fallback antes de `FAILED`.
- Estado técnico de ciclo em `Case.llm_execution_metadata["flex_retry"]` (`started_at`, `attempts`, `standard_attempts`, `fallback_active`, `completed`) e `flex_fallback_used`, além de novos eventos na trilha (`CASE_LLM_RETRY_SCHEDULED` e `CASE_LLM_FALLBACK_STANDARD`).
- Rotina `recover_stale_llm_cases` + comando `manage.py recover_stale_llm_cases` para re-enfileirar casos presos em `LLM_EXTRACTING`/`LLM_SUMMARIZING` sem lock ativo, sem agendamento pendente e com `manual_review_required=False` (nunca tocando casos `CLEANED` ou retidos em divergência).
- Extração de `resolve_llm_provider()` em `apps/pipeline/llm.py` (absorvendo o P2 deferido da Fase 1).
- Garantia explícita de que `apps/attachments/verification.py` executa sempre em tier `standard`, mesmo quando `GEMINI_SERVICE_TIER="flex"`.

### Non-goals

- Tier `flex` em `apps/attachments` (OCR e verificação ficam sempre em `standard`).
- Alteração do conjunto de 17 estados da FSM.
- Novos provedores além de `openrouter` e `gemini`.

## Capabilities

### New Capabilities

Nenhuma.

### Modified Capabilities

- `llm-pipeline`: tier `flex` com retry não-bloqueante, fallback automático para `standard`, orçamento dinâmico de timeout, lease dedicada, eventos na trilha, `flex_retry`/`flex_fallback_used` em `Case.llm_execution_metadata` e recuperação de casos presos.
- `attachments`: verificação de paciente sempre executada em tier `standard`, mesmo quando `GEMINI_SERVICE_TIER="flex"`.

## Impact

- **Código:** `apps/pipeline/{llm,llm1_service,llm2_service,orchestrator,tasks,flex_retry}.py`, `apps/pipeline/management/commands/{llm_check,recover_stale_llm_cases}.py`, `apps/cases/{locks,events,event_trail}.py`, `apps/attachments/{verification,vision}.py`.
- **Configuração e deploy:** `config/settings/{base,prod}.py`, `docker-compose.prod.yml`, `.env.example`.
- **Banco de dados:** nenhuma migration nova (reaproveita `Case.llm_execution_metadata` da v0.1.37).

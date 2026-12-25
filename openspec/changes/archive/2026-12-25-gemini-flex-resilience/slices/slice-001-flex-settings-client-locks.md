# Slice 001: Settings Flex, Lease Dedicada, `GoogleGenAIClient` Flex e `verification.py` Standard

## Identity
- **Slice:** 001 — Settings Flex, concorrência do cluster `llm`, lease dedicada `worker_llm`, `GoogleGenAIClient` com `service_tier` e `verification.py` em `standard`
- **Change:** `gemini-flex-resilience`
- **Task:** `../tasks.md` -> S1

## Objective
Habilitar a configuração fail-closed do tier `flex` (timeouts, SLA, concorrência `Q_CLUSTER` e lease dedicada `worker_llm`), extrair `resolve_llm_provider()`, permitir `service_tier="flex"`/`"standard"` com `with_overrides` no `GoogleGenAIClient` e garantir que `apps/attachments/verification.py` rode sempre em `standard`.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/gemini-flex-resilience/design.md` — seções D1 e D2
- `openspec/changes/gemini-flex-resilience/specs/llm-pipeline/spec.md`
- `openspec/changes/gemini-flex-resilience/specs/attachments/spec.md`
- `config/settings/base.py`
- `config/settings/prod.py`
- `apps/cases/locks.py`
- `apps/pipeline/llm.py`
- `apps/pipeline/llm1_service.py`
- `apps/pipeline/llm2_service.py`
- `apps/pipeline/management/commands/llm_check.py`
- `apps/attachments/vision.py`
- `apps/attachments/verification.py`
- `apps/accounts/tests/test_prod_secrets.py`
- `apps/cases/tests/test_locks.py`
- `apps/pipeline/tests/test_llm_client.py`
- `apps/attachments/tests/test_verification.py`
- `docker-compose.prod.yml`
- `.env.example`

## Requirements
- **R1** `config/settings/base.py` define `GEMINI_SERVICE_TIER` (default `""`, normalizado `strip().lower()`), `GEMINI_FLEX_TIMEOUT_SECONDS` (default `420`), `GEMINI_FLEX_SLA_SECONDS` (default `900`), `GEMINI_FLEX_FALLBACK_TO_STANDARD` (default `True`), `CASE_LOCK_LEASE_SECONDS_LLM` (default `600`), `Q_CLUSTER_LLM_WORKERS` (default `4`), `Q_CLUSTER_LLM_TIMEOUT` (default `1080`) e `Q_CLUSTER_LLM_RETRY` (default `1200`), aplicados em `Q_CLUSTER["ALT_CLUSTERS"]["llm"]`. `config/settings/prod.py` falha fechado com `ImproperlyConfigured` para `GEMINI_SERVICE_TIER` fora de `{"", "standard", "flex"}`, `GEMINI_FLEX_TIMEOUT_SECONDS <= 0`, `GEMINI_FLEX_SLA_SECONDS <= 0`, `retry <= timeout` no `Q_CLUSTER` base ou em qualquer cluster de `ALT_CLUSTERS`, ou (quando `GEMINI_SERVICE_TIER == "flex"`) `CASE_LOCK_LEASE_SECONDS_LLM <= GEMINI_FLEX_TIMEOUT_SECONDS`.
- **R2** `apps/cases/locks.py::_CONTEXT_LEASE_SETTINGS` mapeia `"worker_llm": "CASE_LOCK_LEASE_SECONDS_LLM"`, concedendo e renovando leases com a duração dedicada sem alterar os demais contextos (`doctor_decision`, `scheduler_confirm`, etc.).
- **R3** `apps/pipeline/llm.py` extrai `resolve_llm_provider() -> str` (reutilizado em `llm1_service.py`, `llm2_service.py`, `llm_check.py` e `apps/attachments/vision.py`) e atualiza `GoogleGenAIClient` para aceitar `service_tier` em `{"", "standard", "flex"}` (default `settings.GEMINI_SERVICE_TIER`), escolher timeout default (`GEMINI_FLEX_TIMEOUT_SECONDS` em `flex`, `GEMINI_STANDARD_TIMEOUT_SECONDS` nos demais), enviar `service_tier` em `GenerateContentConfig` apenas quando não vazio, e suportar `with_overrides(service_tier=..., timeout_seconds=...)` preservando credencial e `thinking_level`.
- **R4** `apps/attachments/verification.py` força `service_tier="standard"` e `timeout_seconds=settings.GEMINI_STANDARD_TIMEOUT_SECONDS` via `with_overrides` quando o cliente retornado por `get_llm_client()` estiver em `flex`, preservando fakes simples de teste sem `with_overrides`.
- **R5** `docker-compose.prod.yml` e `.env.example` adicionam passthrough das novas envs no `worker-llm` (`GEMINI_SERVICE_TIER`, `GEMINI_FLEX_TIMEOUT_SECONDS`, `GEMINI_FLEX_SLA_SECONDS`, `GEMINI_FLEX_FALLBACK_TO_STANDARD`, `CASE_LOCK_LEASE_SECONDS_LLM`, `Q_CLUSTER_LLM_WORKERS`, `Q_CLUSTER_LLM_TIMEOUT`, `Q_CLUSTER_LLM_RETRY`) e nota operacional sobre ajuste de `WORKER_LLM_MEM_LIMIT` ao subir `Q_CLUSTER_LLM_WORKERS` para `4`.

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | Testes pytest em `apps/accounts/tests/test_prod_secrets.py` cobrindo defaults em `base.py` e `ImproperlyConfigured` em `prod.py` para `GEMINI_SERVICE_TIER`, timeouts/SLA `<= 0`, `Q_CLUSTER` `retry <= timeout` e `CASE_LOCK_LEASE_SECONDS_LLM <= GEMINI_FLEX_TIMEOUT_SECONDS` com `flex` | Inspeção de `Q_CLUSTER["ALT_CLUSTERS"]["llm"]` |
| R2 | Teste pytest em `apps/cases/tests/test_locks.py` validando `claim_case_lock`/`renew_case_lock` com `context="worker_llm"` usando `CASE_LOCK_LEASE_SECONDS_LLM` | Regressão dos testes existentes em `test_locks.py` |
| R3 | Testes pytest offline em `apps/pipeline/tests/test_llm_client.py` cobrindo `resolve_llm_provider()`, `GoogleGenAIClient` com `service_tier=""`/`"standard"`/`"flex"`, timeout default `420_000` vs `120_000` ms e `with_overrides` preservando `api_key`/`thinking_level` | Checagem estrutural confirmando ausência da expressão inline duplicada em `llm1_service.py`, `llm2_service.py`, `llm_check.py` e `vision.py` |
| R4 | Teste pytest em `apps/attachments/tests/test_verification.py` com cliente em `flex` confirmando chamada a `with_overrides(service_tier="standard", timeout_seconds=...)` | Regressão dos testes existentes com fake sem `with_overrides` |
| R5 | Checagem estrutural `rg -n "GEMINI_SERVICE_TIER|GEMINI_FLEX_|CASE_LOCK_LEASE_SECONDS_LLM|Q_CLUSTER_LLM_" docker-compose.prod.yml .env.example` confirmando presença no `worker-llm` e `.env.example` | Nota de `WORKER_LLM_MEM_LIMIT` documentada |

## Expected blast radius
```yaml
expected_files:
  - config/settings/base.py
  - config/settings/prod.py
  - apps/cases/locks.py
  - apps/pipeline/llm.py
  - apps/pipeline/llm1_service.py
  - apps/pipeline/llm2_service.py
  - apps/pipeline/management/commands/llm_check.py
  - apps/attachments/vision.py
  - apps/attachments/verification.py
  - apps/accounts/tests/test_prod_secrets.py
  - apps/cases/tests/test_locks.py
  - apps/pipeline/tests/test_llm_client.py
  - apps/attachments/tests/test_verification.py
  - docker-compose.prod.yml
  - .env.example
out_of_scope:
  - apps/pipeline/flex_retry.py
  - apps/pipeline/orchestrator.py
  - apps/pipeline/tasks.py
  - apps/cases/events.py
  - apps/cases/event_trail.py
  - apps/cases/models.py
  - apps/cases/migrations/**
```
Preserved behavior: com `GEMINI_SERVICE_TIER` vazio ou `"standard"` (ou `LLM_PROVIDER="openrouter"`), nenhum comportamento clínico ou de retry muda; `apps/attachments/vision.py` continua sem enviar `thinking_config`.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run --no-sync pytest apps/accounts/tests/test_prod_secrets.py apps/cases/tests/test_locks.py apps/pipeline/tests/test_llm_client.py apps/attachments/tests/test_verification.py`
- **Expected failure:** `RED` antes da implementação com `ImportError`/`AttributeError` para `resolve_llm_provider`, `ValueError` ao instanciar `GoogleGenAIClient(service_tier="flex")`, lease `worker_llm` ainda em `300s`, ausência de validações fail-closed em `prod.py` e `verification.py` sem override para `standard`.
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, sem rede).

## Implementation constraints
- Manter compatibilidade com `with_overrides` quando `service_tier=""` (não enviar `service_tier` em `GenerateContentConfig`).
- Não alterar `apps/attachments/vision.py` para enviar `service_tier` ou `thinking_config` — apenas reutilizar `resolve_llm_provider()`.
- Nenhuma migration nova.

## Validation
- **Focused:** `uv run --no-sync pytest apps/accounts/tests/test_prod_secrets.py apps/cases/tests/test_locks.py apps/pipeline/tests/test_llm_client.py apps/attachments/tests/test_verification.py`
- **Structural:** `rg -n 'getattr\(settings, "LLM_PROVIDER"' apps/pipeline/llm1_service.py apps/pipeline/llm2_service.py apps/pipeline/management/commands/llm_check.py apps/attachments/vision.py` (esperado: 0 ocorrências — todas usam `resolve_llm_provider()`).
- **Project gates:** conforme `AGENTS.md`.
- **Runtime / UI verification:** não aplicável neste slice.

## Acceptance criteria
- [ ] `R1` aprovado: settings em `base.py` e validações fail-closed em `prod.py` provados por testes pytest.
- [ ] `R2` aprovado: `worker_llm` usa `CASE_LOCK_LEASE_SECONDS_LLM` em `claim_case_lock` e `renew_case_lock`.
- [ ] `R3` aprovado: `resolve_llm_provider()` extraído e reutilizado; `GoogleGenAIClient` suporta `""`/`"standard"`/`"flex"`, timeout default por tier e `with_overrides`.
- [ ] `R4` aprovado: `verification.py` força `standard` quando o cliente está em `flex` e preserva fakes sem `with_overrides`.
- [ ] `R5` aprovado: `docker-compose.prod.yml` e `.env.example` atualizados com passthrough das novas envs e nota de `WORKER_LLM_MEM_LIMIT`.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, incompatibilidade do SDK `google-genai` com `service_tier`, decisão de produto/arquitetura/segurança não aprovada ou expansão material de escopo. O worker conclui **somente** com `READY_FOR_REVIEW` ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

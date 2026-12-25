# Design

## Context

Veja `proposal.md` para motivação e escopo. Após a Fase 1 (`v0.1.37`), o HMD já conta com:
- `GoogleGenAIClient` em `apps/pipeline/llm.py` (modo `standard`, `LlmError` com `transient`/`status_code` e suporte a `httpx`/`httpx2`);
- `Case.llm_execution_metadata` (JSONField preservado em `CLEANED`);
- checkpoint nativo na FSM entre `LLM_EXTRACTING` (`structured_data`) e `LLM_SUMMARIZING` (`summary_text`/`suggested_action`);
- `ALT_CLUSTERS["llm"]` isolado de `pdf`/`anonymization`/`attachments` no `django-q2`, porém hoje com `workers=1`, `timeout=900`, `retry=960` e lease de `worker_llm` de apenas `300s`.

## Goals / Non-Goals

**Goals:**
- Operar `service_tier="flex"` de forma resiliente no pipeline assíncrono `LLM1`/`LLM2` sem bloquear workers nem perder casos por falhas transitórias.
- Garantir que `worker_llm` nunca perca a lease no meio de uma chamada Flex.
- Preservar retrocompatibilidade total quando `GEMINI_SERVICE_TIER` for `""`/`"standard"` ou `LLM_PROVIDER="openrouter"`.
- Manter `apps/attachments/verification.py` e `vision.py` sempre em `standard`.

**Non-Goals:**
- Tier `flex` para OCR ou verificação de anexos.
- Novos estados na FSM ou novas migrations no banco.

## Decisions

### D1 — Settings, concorrência do cluster `llm` e lease dedicada `worker_llm`

- `config/settings/base.py`:
  - `GEMINI_SERVICE_TIER = os.environ.get("GEMINI_SERVICE_TIER", "").strip().lower()`
  - `GEMINI_FLEX_TIMEOUT_SECONDS = int(os.environ.get("GEMINI_FLEX_TIMEOUT_SECONDS", "420"))`
  - `GEMINI_FLEX_SLA_SECONDS = int(os.environ.get("GEMINI_FLEX_SLA_SECONDS", "900"))`
  - `GEMINI_FLEX_FALLBACK_TO_STANDARD = _env_bool("GEMINI_FLEX_FALLBACK_TO_STANDARD", True)`
  - `CASE_LOCK_LEASE_SECONDS_LLM = int(os.environ.get("CASE_LOCK_LEASE_SECONDS_LLM", "600"))`
  - `Q_CLUSTER_LLM_WORKERS = int(os.environ.get("Q_CLUSTER_LLM_WORKERS", "4"))`
  - `Q_CLUSTER_LLM_TIMEOUT = int(os.environ.get("Q_CLUSTER_LLM_TIMEOUT", "1080"))`
  - `Q_CLUSTER_LLM_RETRY = int(os.environ.get("Q_CLUSTER_LLM_RETRY", "1200"))`
  - Usar esses valores em `Q_CLUSTER["ALT_CLUSTERS"]["llm"]`.
- `config/settings/prod.py` (fail-closed com `ImproperlyConfigured`):
  - `GEMINI_SERVICE_TIER` fora de `{"", "standard", "flex"}`;
  - `GEMINI_FLEX_TIMEOUT_SECONDS <= 0` ou `GEMINI_FLEX_SLA_SECONDS <= 0`;
  - `retry <= timeout` em `Q_CLUSTER` base ou em qualquer cluster de `ALT_CLUSTERS`;
  - quando `GEMINI_SERVICE_TIER == "flex"` e `CASE_LOCK_LEASE_SECONDS_LLM <= GEMINI_FLEX_TIMEOUT_SECONDS`.
- `apps/cases/locks.py`:
  - Registrar `"worker_llm": "CASE_LOCK_LEASE_SECONDS_LLM"` em `_CONTEXT_LEASE_SETTINGS`.
  - No `orchestrator.py`, chamar `renew_case_lock(case, lock.token)` entre `LLM1` e `LLM2` para garantir margem cheia na segunda chamada.
- `docker-compose.prod.yml` e `.env.example`:
  - Passthrough das novas envs no `worker-llm` (e nota para monitorar/ajustar `WORKER_LLM_MEM_LIMIT` com 4 workers).

### D2 — `GoogleGenAIClient` com `service_tier` + `resolve_llm_provider()`

- Extrair `resolve_llm_provider() -> str` em `apps/pipeline/llm.py` e reutilizar em `llm1_service.py`, `llm2_service.py`, `llm_check.py` e `apps/attachments/vision.py` (absorve o P2 deferido da Fase 1).
- `GoogleGenAIClient`:
  - Aceita `service_tier` em `{"", "standard", "flex"}` (default lido de `settings.GEMINI_SERVICE_TIER`).
  - Timeout default: `GEMINI_FLEX_TIMEOUT_SECONDS` quando `service_tier == "flex"`, `GEMINI_STANDARD_TIMEOUT_SECONDS` caso contrário.
  - Envia `service_tier=self.service_tier` em `GenerateContentConfig` **apenas** quando não vazio.
  - `with_overrides(*, service_tier=None, timeout_seconds=None)` retorna nova instância mantendo `api_key` e `thinking_level`.
- `apps/attachments/verification.py`:
  - Se `getattr(client, "service_tier", "") == "flex"` e `callable(getattr(client, "with_overrides", None))`, chama `client.with_overrides(service_tier="standard", timeout_seconds=settings.GEMINI_STANDARD_TIMEOUT_SECONDS)`.

### D3 — Módulo isolado `apps/pipeline/flex_retry.py` e integração no `orchestrator.py`

- Estado persistido em `Case.llm_execution_metadata["flex_retry"]`:
  ```json
  {
    "started_at": "2026-12-25T12:00:00+00:00",
    "attempts": 0,
    "standard_attempts": 0,
    "fallback_active": false,
    "completed": false
  }
  ```
- Quando `completed=True` em nova entrada no pipeline (ex.: reprocessamento pós-confirmação NIR), reinicia o ciclo com novo `started_at`.
- `run_llm1_extraction` e `run_llm2_summarization` aceitam parâmetros opcionais `client: LlmClient | None = None` e `service_tier: str | None = None` (default mantém 100% de retrocompatibilidade) e gravam o `service_tier` efetivo em `Case.llm_execution_metadata`.
- No `orchestrator.py`, quando em modo Flex (`LLM_PROVIDER == "gemini"` e `GEMINI_SERVICE_TIER == "flex"`):
  - Loop de no máximo **2 passagens** (`for _ in range(2)`).
  - Antes de `LLM1` (se `LLM_EXTRACTING`) e antes de `LLM2` (se `LLM_SUMMARIZING`):
    - Calcula `elapsed_seconds` desde `started_at` e `remaining_sla = max(0.0, sla - elapsed)`.
    - Se `fallback_active` ou (`fallback_enabled` e `remaining_sla < 30.0`), promove para `standard` (`timeout = GEMINI_STANDARD_TIMEOUT_SECONDS`) e grava `CASE_LLM_FALLBACK_STANDARD` (uma vez por ciclo).
    - Caso contrário, usa `flex` com `call_timeout = min(flex_timeout, max(30, int(remaining_sla)))`.
  - Ao capturar `LlmError` com `transient=True`:
    - Se em `flex`: incrementa `attempts`, calcula `delay` em `(60, 120, 240, 300)`.
      - Se `elapsed + delay >= sla` ou `remaining_sla < 30.0`:
        - com fallback habilitado: marca `fallback_active=True`, grava `CASE_LLM_FALLBACK_STANDARD` e faz `continue` (executa imediatamente em `standard` na segunda passagem);
        - sem fallback: propaga para `fail_processing` (`FAILED`).
      - Caso contrário: limita `delay = min(delay, max(5, int(remaining_sla - 30)))`, persiste `flex_retry`, grava `CASE_LLM_RETRY_SCHEDULED`, agenda `Schedule.ONCE` via `schedule_flex_retry` (cluster `llm`, `name=f"llm-flex-retry:{case.case_id}"`) e retorna (o `finally` libera a lease).
    - Se já em `standard` (`fallback_active=True`):
      - se `standard_attempts == 0`: incrementa `standard_attempts`, agenda 1 retry curto (`30s`), grava `CASE_LLM_RETRY_SCHEDULED` e retorna;
      - se `standard_attempts >= 1`: propaga para `fail_processing` (`FAILED`).
  - Ao concluir `finalize_summarization` com sucesso (e se usou fallback), marca `completed=True` e `flex_fallback_used=True` (quando aplicável) em `Case.llm_execution_metadata`.
- **Alternativa considerada:** `time.sleep(backoff)` no worker. Rejeitada por travar workers e arriscar `SIGKILL` por timeout do `django-q2`.

### D4 — Recuperação de crashes (`recover_stale_llm_cases`) e auditoria

- `apps/pipeline/tasks.py`:
  - `schedule_flex_retry(case_id, delay_seconds)`: `Schedule.ONCE` no cluster `llm`, alvo `apps.pipeline.orchestrator.process_case_pipeline`, nome determinístico `llm-flex-retry:{case_id}` (deduplicado).
  - `recover_stale_llm_cases() -> int`: busca `Case` com:
    - `status__in=[CaseStatus.LLM_EXTRACTING, CaseStatus.LLM_SUMMARIZING]`,
    - `manual_review_required=False` (nunca toca divergências retidas),
    - `updated_at < now - timedelta(seconds=GEMINI_FLEX_TIMEOUT_SECONDS + 120)`,
    - `Q(locked_until__isnull=True) | Q(locked_until__lte=now)`,
    - sem `Schedule` pendente (`name__startswith=f"llm-flex-retry:{case_id}"` ou `f"procedure-review-recovery:{case_id}:"`),
    e chama `enqueue_case_pipeline(case.case_id)`.
- Comando `apps/pipeline/management/commands/recover_stale_llm_cases.py` para execução manual/cron.
- `apps/cases/events.py` + `apps/cases/event_trail.py`: adicionar `CASE_LLM_RETRY_SCHEDULED` ("Nova tentativa de análise agendada (Flex)") e `CASE_LLM_FALLBACK_STANDARD` ("Fallback automático para tier padrão") em `CaseEventType`, `EVENT_LABELS` e `EVENT_BADGE_CSS`.

## Risks / Trade-offs

- **[Consumo de memória com 4 workers LLM]** → `worker-llm` hoje usa `512m` para 1 worker; com `4` workers I/O-bound, monitorar uso real e ajustar `WORKER_LLM_MEM_LIMIT` no `.env` de produção (ex.: `1024m`) antes de subir `Q_CLUSTER_LLM_WORKERS=4`.
- **[Corrida entre retry agendado e `CLEANED`]** → `process_case_pipeline` já ignora estados fora de `LLM_EXTRACTING`/`LLM_SUMMARIZING` e relê o caso sob lock; o agendamento não sobrescreve encerramento administrativo.
- **[Complexidade adicional no `orchestrator.py`]** → Mitigação: isolar toda a matemática de SLA, backoff e transições de `flex_retry` em `apps/pipeline/flex_retry.py` (funções puras e testáveis).

## Migration Plan

1. Deploy da Fase 2 com `GEMINI_SERVICE_TIER=standard` (ou vazio) — sem migrations, 100% retrocompatível.
2. Ajustar `WORKER_LLM_MEM_LIMIT` e `Q_CLUSTER_LLM_WORKERS=4` no `.env` de produção.
3. Ativar `GEMINI_SERVICE_TIER=flex` em `worker-llm` e acompanhar logs/trilha (`CASE_LLM_RETRY_SCHEDULED` e `CASE_LLM_FALLBACK_STANDARD`).
4. **Rollback:** definir `GEMINI_SERVICE_TIER=standard` e recriar `worker-llm`.

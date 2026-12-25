# Tasks

- [x] S1 — Settings Flex, concorrência `Q_CLUSTER`, validações fail-closed, lease dedicada `worker_llm`, `resolve_llm_provider()`, `GoogleGenAIClient` Flex e `verification.py` sempre em `standard`
  Contract: slices/slice-001-flex-settings-client-locks.md

- [ ] S2 — Eventos `CASE_LLM_RETRY_SCHEDULED`/`CASE_LLM_FALLBACK_STANDARD`, `flex_retry.py`, `schedule_flex_retry` e integração resiliente no `orchestrator.py` (checkpoint `LLM_SUMMARIZING`, fallback automático e retrocompatibilidade)
  Contract: slices/slice-002-flex-retry-fallback-orchestrator.md

- [ ] S3 — Rotina e comando operacional `recover_stale_llm_cases` com guardas contra `CLEANED`, `manual_review_required=True`, lock ativo e `Schedule` pendente
  Contract: slices/slice-003-recover-stale-llm-cases.md

## Workflow follow-up

- Após implementar e validar em produção, gerar o documento consolidado de referência para o projeto `ats-web`.
- Arquivar a change após revisão e aprovação humana (`openspec archive`).

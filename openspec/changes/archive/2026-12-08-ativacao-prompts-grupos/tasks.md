# Tasks

## 1. Migration de ativação dos prompts por grupo (TDD)

- [x] S1 — `llm.0003_activate_group_prompts` (promove os prompts com conteúdo divergente para `max+1` e cria a v1 dos ausentes em banco populado; no-op em banco vazio; idempotente; `ATTACHMENT_VERIFICATION` fora), texto do `seed_prompts` (31→33), nota de deploy no `PROJECT_CONTEXT.md` e quality gate completo
  Contract: `slices/slice-001-migration-ativacao-prompts.md`

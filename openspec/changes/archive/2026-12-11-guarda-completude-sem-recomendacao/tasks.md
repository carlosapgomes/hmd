# Tasks

Execução por slice vertical TDD (RED → GREEN → REFACTOR), com o quality gate
completo (`uv run ruff check . && uv run ruff format --check . && uv run mypy .
&& uv run pytest`) antes de o slice ser reportado como concluído.

## 1. Guarda de completude reconhece `sem_recomendacao`

- [x] S1 — `is_processing_complete` admite `sem_recomendacao` em recommendation/sugestão/agregado com coerência policy × sugestão e regra do agregado (design D2); testes RED→GREEN no predicado puro, na jornada do orquestrador até `AWAITING_DOCTOR`, na operação `complete_llm_summarization` e na decidibilidade médica (GET e POST); verificação: pytest focado e quality gate completo verdes, `makemigrations --check` sem drift; nenhuma mudança fora de `apps/cases/procedure_review.py` e testes
  Contract: `slices/slice-001-guarda-sem-recomendacao.md`

## Workflow follow-up

- Release `v0.1.34` («deploy direto»: sem migrations, sem seeds) e deploy pelo
  runbook (`docs/runbook-deploy-producao.md` §3, sem o passo 5); nota de deploy
  em `PROJECT_CONTEXT.md` no archive.
- **Decisão do dono (design D3):** recuperação do caso afetado em produção —
  (a) encerramento administrativo + reenvio corrigido pelo NIR após o deploy, ou
  (b) aguardar a change `sem-recomendacao-por-grupo`. Não é código desta change.
- Smoke em produção: o primeiro caso `nao_catalogado` real chega a
  `AWAITING_DOCTOR` com «Sem recomendação».
- Archive da change após o aceite do dono; `CHANGELOG.md` fica para o release.

# Tasks

Cada task referencia o contrato do seu slice em `slices/` — o slice é o
contrato executável (requisitos, blast radius, failing-before, critérios de
aceitação, escalada); este arquivo apenas indexa a sequência.

- [x] S1 — Schema `Llm1TrackedExam`, ordenação determinística e visão do LLM2
  Contract: slices/slice-001-schema-e-ordenacao-exames.md
  (módulo puro `apps/cases/exam_ordering.py` com filtro de ausência, formatação
  ISO → pt-BR e ordenação decrescente; `Llm1TrackedExam` + `exames_realizados`
  em `Llm1CaseBase`; `_count_payload` no LLM1; `_build_structured_view`
  ordenado e filtrado no LLM2)

- [x] S2 — Prompts versionados (LLM1 e LLM2) e migration de ativação
  Contract: slices/slice-002-prompts-e-versionamento.md
  (atualização de `apps/llm/prompts_seed.py` para extração de datas no LLM1 e
  listagem de exames com datas ordenados mais recentes primeiro no `summary_text`
  do LLM2; migration aditiva `0002_activate_exam_date_prompts` preservando
  histórico e constraint parcial de 1 ativo por nome)

- [x] S3 — Exibição ordenada com datas na Estrutura extraída (médico + painel)
  Contract: slices/slice-003-exibicao-exames-ordenados.md
  (`apps/cases/presentation.py` renderizando `exames_realizados` ordenado com
  `(data: DD/MM/AAAA)` / `(sem data no laudo)` e fallback retrocompatível para
  `exames`; paridade médico ↔ painel verificada em testes)

- [x] S4 — Gate final da change (após S1–S3 aceitos): rodar o gate completo
  (`uv run ruff check . && uv run ruff format --check . && uv run mypy . &&
  uv run pytest`) e `openspec validate show-exams-date --type change --strict`;
  conferir no diff que `apps/pipeline/policy.py`, `apps/anonymization/` e
  `apps/cases/closure.py` não foram alterados.

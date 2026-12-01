# Slice 002 — Prompts versionados (LLM1 e LLM2) e migration de ativação

## 1. Identity

- **Slice:** `slice-002-prompts-e-versionamento`
- **Change:** `show-exams-date`
- **Task:** S2 em `tasks.md`

## 2. Objective

Atualizar os prompts seedados do LLM1 e do LLM2 para exigir extração de exames
realizados com datas ISO (LLM1) e listagem dos exames com suas respectivas datas
em `DD/MM/AAAA`, ordenados com os mais recentes primeiro, no `summary_text`
(LLM2), ativando a nova versão em bancos já populados via migration de dados
aditiva e preservando o histórico de versões.

## 3. Read first

- `AGENTS.md`
- `openspec/changes/show-exams-date/proposal.md`
- `openspec/changes/show-exams-date/design.md` — D4 (prompts + migration), D6 (anonimização)
- `openspec/changes/show-exams-date/specs/llm-pipeline/spec.md`
- `apps/llm/prompts_seed.py`
- `apps/llm/models.py` — `PromptTemplate` e constraint `uniq_llm_prompt_active_per_name`
- `apps/llm/management/commands/seed_prompts.py`
- `apps/llm/migrations/0001_initial.py`
- `apps/llm/tests/test_prompts.py`

## 4. Requirements

- **R1** — Prompts LLM1 (`_LLM1_SYSTEM_PROMPT` e `_LLM1_USER_INSTRUCTIONS` em
  `apps/llm/prompts_seed.py`):
  - instruir explicitamente a extração de todos os exames efetivamente realizados
    em `exames_realizados`, preenchendo `exam_datetime_iso` (`AAAA-MM-DD` ou
    `AAAA-MM-DDTHH:MM:SS`) para **todo** exame com data/hora associada no laudo
    (não apenas o mais recente), com `evidence_spans`;
  - proibir incluir entradas indicando ausência de exame («Sem Exame», «não
    realizado», «não consta», «ausente», «sem laudo»);
  - reforçar que data ausente no laudo permanece `null` (nunca inventada).
  *Evidência:* testes em `apps/llm/tests/test_prompts.py` verificando as regras
  no conteúdo de `llm1.system` e `proc.<type>.llm1.user`.
- **R2** — Prompts LLM2 (`_LLM2_SYSTEM_PROMPT` e `_LLM2_USER_INSTRUCTIONS` em
  `apps/llm/prompts_seed.py`):
  - instruir explicitamente que o `summary_text` deve listar os exames realizados
    com suas respectivas datas no formato `DD/MM/AAAA` (ou `DD/MM/AAAA HH:MM`
    quando houver hora), **ordenados dos mais recentes para os mais antigos**,
    seguindo a ordem já fornecida em `exames_realizados`;
  - instruir a sinalizar explicitamente quando um exame não tiver data informada
    no laudo e proibir omitir a data quando disponível (nunca escrever apenas
    «exames mais recentes» sem a data).
  *Evidência:* testes em `apps/llm/tests/test_prompts.py` verificando as regras
  no conteúdo de `llm2.system` e `proc.<type>.llm2.user`.
- **R3** — Migration de dados aditiva `apps/llm/migrations/0002_activate_exam_date_prompts.py`:
  - para cada prompt de `llm1`/`llm2` (2 systems + 28 users; fora
    `ATTACHMENT_VERIFICATION`), se existir uma versão ativa no banco cujo
    `content` difira do novo conteúdo:
    1. desativa a versão ativa atual (`is_active=False`, salvando antes da criação
       para respeitar `uniq_llm_prompt_active_per_name`);
    2. cria a nova versão `max(version) + 1` com `is_active=True` e o novo conteúdo;
  - em banco vazio (nenhum ativo existente para o nome), não cria registros
    prematuramente (deixa `seed_prompts` criar v1 já atualizada);
  - reexecutar a função da migration sobre banco já atualizado é no-op;
  - `seed_prompts` permanece idempotente e inalterado em comportamento.
  *Evidência:* testes em `apps/llm/tests/test_prompts.py` cobrindo upgrade de
  banco populado (v1 inativada, v2 ativada, histórico preservado), banco vazio
  + `seed_prompts` (v1 já com conteúdo novo) e idempotência.

## 5. Expected blast radius

- **Prováveis:** `apps/llm/prompts_seed.py`,
  `apps/llm/migrations/0002_activate_exam_date_prompts.py` (novo),
  `apps/llm/tests/test_prompts.py`.
- **Sensíveis (não mudar sem escalada):** `apps/llm/models.py`,
  `apps/llm/services.py`, `apps/llm/management/commands/seed_prompts.py`,
  `ATTACHMENT_VERIFICATION` (31º prompt, fora do escopo), `apps/pipeline/`,
  `apps/cases/presentation.py`.
- **Comportamento anterior preservado:** contagem de 31 prompts seedados,
  nomes canônicos, placeholders e contrato idempotente de `seed_prompts`.

## 6. Failing-before plan

- **Targeted tests (RED):**
  - asserções em `apps/llm/tests/test_prompts.py` exigindo as instruções de
    `exames_realizados` / `exam_datetime_iso` / proibição de ausência no LLM1 e
    listagem com data `DD/MM/AAAA` + mais recentes primeiro no LLM2 (falham com
    o conteúdo atual de `prompts_seed.py`);
  - teste da função de migration de ativação (falha antes da criação de
    `0002_activate_exam_date_prompts.py`).

## 7. Implementation constraints

- A migration deve usar `apps.get_model("llm", "PromptTemplate")` para acesso ao
  model (padrão Django migrations), e não o model importado diretamente.
- Garantir `save()` de `is_active=False` ANTES do `create(..., is_active=True)`
  para nunca violar `uniq_llm_prompt_active_per_name` no PostgreSQL.
- Todos os textos dos prompts em português brasileiro (pt-BR), claros e concisos.

## 8. Validation

- **Focused:** `uv run pytest apps/llm/tests/test_prompts.py`
- **Check do Django:** `uv run python manage.py check --settings=config.settings.dev`
- **Project gates:**
  `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

## 9. Acceptance criteria

- [ ] R1: prompts LLM1 contêm instruções de `exames_realizados`, `exam_datetime_iso`
  para todos os exames e proibição de entradas de ausência.
- [ ] R2: prompts LLM2 contêm instruções de listar exames com data (`DD/MM/AAAA`),
  ordenados mais recentes primeiro, no `summary_text`.
- [ ] R3: migration `0002_activate_exam_date_prompts` atualiza bancos populados
  preservando v1 como inativa, é no-op em bancos vazios/já atualizados e não
  toca em `ATTACHMENT_VERIFICATION`.
- [ ] Quality gate verde.

## 10. Escalation conditions

Parar com `BLOCKED_NEEDS_DECISION` se: algum teste existente de pipeline/prompt
depender do texto literal exato de v1 dos prompts e exigir decisão sobre ajuste
de fixture.

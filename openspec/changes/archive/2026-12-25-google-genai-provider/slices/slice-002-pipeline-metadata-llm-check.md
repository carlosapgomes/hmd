# Slice 002: Metadados Técnicos no Pipeline e `llm_check`

## Identity
- **Slice:** 002 — `Case.llm_execution_metadata`, resolução de modelo no pipeline e `llm_check`
- **Change:** `google-genai-provider`
- **Task:** `../tasks.md` -> S2

## Objective
Persistir metadados técnicos não-identificantes de execução LLM (`provider`, modelo efetivo e `service_tier="standard"`) em `Case.llm_execution_metadata` (preservados no `CLEANED`), usar `resolve_stage_model` em `llm1_service` e `llm2_service`, e atualizar `manage.py llm_check` para reportar o provedor ativo.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/google-genai-provider/design.md` — seções D1, D5 e D6
- `openspec/changes/google-genai-provider/specs/llm-pipeline/spec.md`
- `apps/cases/models.py`
- `apps/cases/closure.py`
- `apps/pipeline/llm.py`
- `apps/pipeline/llm1_service.py`
- `apps/pipeline/llm2_service.py`
- `apps/pipeline/management/commands/llm_check.py`
- `apps/pipeline/tests/test_llm1.py`
- `apps/pipeline/tests/test_llm2.py`
- `apps/pipeline/tests/test_llm_client.py`
- `apps/cases/tests/test_closure_ack.py`
- `apps/cases/tests/test_purge_closed_case_data.py`

## Requirements
- **R1** `apps/cases/models.py` adiciona `llm_execution_metadata = models.JSONField(default=dict, blank=True)` em `Case` com migration única e sem drift; o campo permanece **fora** de `_CLEANED_EMPTY_VALUES` em `apps/cases/closure.py`, sendo preservado tanto no encerramento com `CASE_CLOSURE_MINIMIZATION_ENABLED=True` quanto em `purge_closed_case_data`.
- **R2** `apps/pipeline/llm1_service.py` resolve o modelo via `resolve_stage_model("llm1")` e persiste `provider`, `llm1.model` e `llm1.service_tier="standard"` em `Case.llm_execution_metadata` (preservando outras chaves existentes) no mesmo `transaction.atomic()` do salvamento de `structured_data`, sem PHI/tokens e respeitando o guard de `CLEANED`.
- **R3** `apps/pipeline/llm2_service.py` resolve o modelo via `resolve_stage_model("llm2")` e atualiza `Case.llm_execution_metadata` com `provider`, `llm2.model` e `llm2.service_tier="standard"` (preservando `llm1`) no mesmo `transaction.atomic()` do salvamento de `summary_text`/`suggested_action`, sem PHI/tokens e respeitando o guard de `CLEANED`.
- **R4** `apps/pipeline/management/commands/llm_check.py` resolve modelos via `resolve_stage_model` (incluindo fallback para `GEMINI_MODEL` quando `LLM_PROVIDER=gemini`) e exibe `provider=<LLM_PROVIDER>` em cada linha de resultado de estágio, preservando códigos de saída e erro tipado quando ausente/falho.

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | Migration criada + teste pytest em `apps/cases/tests/test_closure_ack.py` ou `test_purge_closed_case_data.py` provando que `llm_execution_metadata` sobrevive ao `CLEANED` com minimização ativa | Checagem estrutural `rg "llm_execution_metadata" apps/cases/closure.py` retornando vazio (aprova: 0 ocorrências; falha: >= 1) + `makemigrations --check --dry-run` |
| R2 | Teste pytest em `apps/pipeline/tests/test_llm1.py` validando `resolve_stage_model("llm1")`, gravação de `llm_execution_metadata["provider"]`/`["llm1"]` sem PHI e ausência de gravação em `CLEANED` | Regressão dos testes existentes em `test_llm1.py` |
| R3 | Teste pytest em `apps/pipeline/tests/test_llm2.py` validando `resolve_stage_model("llm2")`, preservação de `llm_execution_metadata["llm1"]` ao gravar `["llm2"]` sem PHI e ausência de gravação em `CLEANED` | Regressão dos testes existentes em `test_llm2.py` |
| R4 | Testes pytest offline em `apps/pipeline/tests/test_llm_client.py` (ou novo arquivo focado) cobrindo `llm_check` em `openrouter` e em `gemini` com fallback para `GEMINI_MODEL` e saída contendo `provider=<LLM_PROVIDER>` | Exit code não-zero quando modelo vazio ou cliente levanta `LlmError` |

## Expected blast radius
```yaml
expected_files:
  - apps/cases/models.py
  - apps/cases/migrations/<nova_migration>.py
  - apps/pipeline/llm1_service.py
  - apps/pipeline/llm2_service.py
  - apps/pipeline/management/commands/llm_check.py
  - apps/cases/tests/test_closure_ack.py
  - apps/cases/tests/test_purge_closed_case_data.py
  - apps/pipeline/tests/test_llm1.py
  - apps/pipeline/tests/test_llm2.py
  - apps/pipeline/tests/test_llm_client.py
out_of_scope:
  - apps/cases/closure.py
  - apps/cases/locks.py
  - apps/pipeline/orchestrator.py
  - apps/attachments/**
  - config/settings/**
```
Preserved behavior: em `LLM_PROVIDER=openrouter`, o pipeline e `llm_check` mantêm o mesmo fluxo, guardas (schema/idioma/token leak/autoridade/CLEANED) e exit codes; apenas `Case.llm_execution_metadata` é preenchido com metadados técnicos e `provider=...` passa a ser exibido no `llm_check`.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run pytest apps/pipeline/tests/test_llm1.py apps/pipeline/tests/test_llm2.py apps/pipeline/tests/test_llm_client.py apps/cases/tests/test_closure_ack.py apps/cases/tests/test_purge_closed_case_data.py`
- **Expected failure:** `RED` antes da implementação com `AttributeError`/`AssertionError` para `case.llm_execution_metadata`, falha ao resolver `GEMINI_MODEL` em `llm1_service`/`llm2_service`/`llm_check` e ausência de `provider=` na saída de `llm_check`.
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, sem rede).

## Implementation constraints
- `Case.llm_execution_metadata` armazena exclusivamente `provider`, `model` e `service_tier` — nunca texto clínico, tokens nem dados de paciente.
- Ao atualizar `llm_execution_metadata` em `llm1_service`/`llm2_service`, copiar/atualizar o dict sobre a linha travada (`select_for_update`) dentro do mesmo `transaction.atomic()` existente, preservando chaves de outros estágios.
- Não alterar `apps/cases/closure.py` nem `apps/pipeline/orchestrator.py`.
- Usar `resolve_stage_model` importado de `apps.pipeline.llm` (criado no Slice 001).

## Validation
- **Focused:** `uv run pytest apps/pipeline/tests/test_llm1.py apps/pipeline/tests/test_llm2.py apps/pipeline/tests/test_llm_client.py apps/cases/tests/test_closure_ack.py apps/cases/tests/test_purge_closed_case_data.py`
- **Structural:** `rg "llm_execution_metadata" apps/cases/closure.py` (esperado: 0 ocorrências — confirma preservação no `CLEANED`).
- **Project gates:** conforme `AGENTS.md` (incluindo checagem de migrations sem drift; após nova migration, rodar `pytest --create-db` uma vez se necessário).
- **Runtime / UI verification:** não aplicável neste slice.

## Acceptance criteria
- [ ] `R1` aprovado: campo `Case.llm_execution_metadata` criado com migration limpa, ausente de `_CLEANED_EMPTY_VALUES` e preservado em teste de encerramento/purga.
- [ ] `R2` aprovado: `llm1_service` usa `resolve_stage_model("llm1")` e grava `provider`/`llm1` no mesmo atomic sem PHI e sem escrita em `CLEANED`.
- [ ] `R3` aprovado: `llm2_service` usa `resolve_stage_model("llm2")`, preserva `llm1` ao gravar `llm2` no mesmo atomic sem PHI e sem escrita em `CLEANED`.
- [ ] `R4` aprovado: `llm_check` usa `resolve_stage_model` e imprime `provider=<LLM_PROVIDER>` em cada estágio, com testes para `openrouter` e `gemini`.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, conflito de migration, decisão de persistência/minimização não aprovada ou expansão material de escopo. O worker conclui **somente** com `READY_FOR_REVIEW` (todas as evidências coletadas) ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

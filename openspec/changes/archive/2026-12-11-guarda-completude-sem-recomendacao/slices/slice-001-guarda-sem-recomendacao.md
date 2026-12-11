# Slice 001: Guarda de completude reconhece `sem_recomendacao`

## Identity

- **Slice:** 001 — Predicado de completude coerente com o terceiro estado da policy/LLM2
- **Change:** `guarda-completude-sem-recomendacao`
- **Tasks:** `../tasks.md` → S1

## Objective

Fazer `is_processing_complete` admitir o estado `sem_recomendacao` que a
policy e o LLM2 já produzem para `nao_catalogado`, mantendo a guarda
fail-closed para artefatos realmente incompletos e para `sem_recomendacao`
sem correspondência na policy — sem tocar em nenhum dos quatro consumidores do
predicado.

## Read first

- `openspec/changes/guarda-completude-sem-recomendacao/proposal.md`
- `openspec/changes/guarda-completude-sem-recomendacao/design.md` (D1, D2)
- `openspec/changes/guarda-completude-sem-recomendacao/specs/llm-pipeline/spec.md`
- `openspec/changes/guarda-completude-sem-recomendacao/specs/doctor-decision/spec.md`
- `apps/cases/procedure_review.py` (`_POLICY_RECOMMENDATIONS`, `_LLM_SUGGESTIONS`, `is_processing_complete`)
- `apps/pipeline/llm2_service.py` (`_final_suggestions`, `_aggregate`, `Llm2Suggestion`)
- `apps/pipeline/policy.py` (`evaluate_preop_policy`, ramo `criteria_section is None`)
- `apps/pipeline/orchestrator.py` (`_assert_processing_complete`, `process_case_pipeline`)
- `apps/cases/reappearance.py` (`finalize_summarization`, revalidação de completude)
- `apps/cases/models.py` (`complete_llm_summarization`)
- `apps/doctor/views.py` (`case_decide`, guardas de completude no GET e no POST)
- `apps/cases/tests/test_procedure_review.py` (testes existentes de completude)
- `apps/pipeline/tests/test_orchestrator.py` e `apps/pipeline/tests/test_llm2.py::test_llm2_preserves_sem_recomendacao_for_uncataloged` (padrão de dublê do cliente LLM)

## Requirements

- **R1** `apps/cases/procedure_review.py::is_processing_complete` — domínio admitido: `recommendation ∈ {recomenda_aceitar, recomenda_recusar, sem_recomendacao}`; `suggestion` (por procedimento e agregado) ∈ `{aceitar, recusar, sem_recomendacao}`.
- **R2** Coerência policy × sugestão por procedimento: `suggestion == "sem_recomendacao"` **se e só se** `recommendation == "sem_recomendacao"`; procedimento com `recomenda_aceitar`/`recomenda_recusar` exige sugestão `aceitar` ou `recusar`.
- **R3** Agregado consistente: `recusar` se algum procedimento tiver sugestão `recusar`; senão `sem_recomendacao` se algum procedimento tiver sugestão `sem_recomendacao`; senão `aceitar`. Agregado divergente ⇒ predicado `False`.
- **R4** Todas as demais checagens permanecem idênticas: marcador, ausência de retenção, conjunto efetivo não vazio, `structured_data.pedido` presente, resumo não vazio, chaves de `policy_result` e de `suggested_action.procedures` iguais ao conjunto efetivo.
- **R5** Nenhum dos quatro consumidores do predicado é alterado (`orchestrator._assert_processing_complete`, `reappearance.finalize_summarization`, `Case.complete_llm_summarization`, `doctor.views.case_decide`); a correção se propaga só pelo predicado.

## Expected blast radius

```yaml
expected_files:
  - apps/cases/procedure_review.py
  - apps/cases/tests/test_procedure_review.py
  - apps/pipeline/tests/test_orchestrator.py   # ou arquivo novo dedicado à jornada sem_recomendacao
  - apps/doctor/tests/test_decision.py         # ou teste novo de decidibilidade sem recomendação
out_of_scope:
  - apps/pipeline/llm2_service.py, apps/pipeline/policy.py, apps/pipeline/llm1_service.py
  - apps/pipeline/orchestrator.py, apps/cases/reappearance.py, apps/cases/models.py, apps/doctor/ (exceto testes)
  - prompts, migrations, templates
```

## Failing-before plan

1. **Predicado puro** (`apps/cases/tests/test_procedure_review.py`), todos RED antes da correção:
   - policy/sugestão/agregado — todos em `sem_recomendacao` para um caso efetivo `nao_catalogado` com `pedido` e resumo ⇒ esperado `True` (hoje `False`);
   - misto: um procedimento `aceitar` + um `sem_recomendacao`, agregado `sem_recomendacao` ⇒ `True`; um `recusar` + um `sem_recomendacao`, agregado `recusar` ⇒ `True`;
   - policy `recomenda_aceitar` + sugestão `sem_recomendacao` ⇒ `False`; policy `sem_recomendacao` + sugestão `aceitar` ⇒ `False` (esses dois já são `False` hoje e devem continuar);
   - agregado `aceitar` com procedimento em `sem_recomendacao` ⇒ `False`; agregado `sem_recomendacao` sem procedimento em `sem_recomendacao` ⇒ `False`.
2. **Jornada do orquestrador** (`apps/pipeline/tests/`): caso marcado, `declared_group="radiointervencao"`, cliente LLM dublê devolvendo `procedimentos_solicitados=["nao_catalogado"]` e `procedimento_nao_catalogado_nome` não vazio (exigido pelo schema de `nao_catalogado`); `process_case_pipeline` ⇒ `AWAITING_DOCTOR`, eventos `CASE_POLICY_EVALUATED`, `CASE_LLM2_COMPLETED` e `CASE_STATUS_AWAITING_DOCTOR`, **sem** `CASE_STATUS_FAILED` (hoje: `FAILED` com `procedure_review_incomplete`).
3. **Operação pública**: `complete_llm_summarization` em caso marcado completo com `sem_recomendacao` não levanta `TransitionNotAllowed`.
4. **Médico**: `case_decide` GET responde 200 com formulário (hoje redirect com «processamento inconsistente»); POST com reserva válida registra a decisão.
5. Rodar o pytest focado e confirmar que os itens 1 (primeiro e segundo testes), 2, 3 e 4 falham pelos motivos esperados.

## Implementation constraints

- Mudança **somente** em `is_processing_complete` (constantes e corpo); nenhum ramo especial em consumidor.
- Não relaxar nenhuma checagem existente; não aceitar `sem_recomendacao` sem `sem_recomendacao` na policy do mesmo procedimento.
- Não alterar estados/transições da FSM (17 estados fechados).
- Sem migration, sem seed de prompts, sem mudança de template.

## Validation

- `uv run pytest apps/cases/tests/test_procedure_review.py apps/pipeline/tests/test_orchestrator.py apps/pipeline/tests/test_llm2.py apps/doctor/tests/test_decision.py apps/doctor/tests/test_procedure_review_notice.py`
- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run` (sem drift)

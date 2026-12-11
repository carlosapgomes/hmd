# Slice 004: NIR, médico, trilha legível e manual

## Identity

- **Slice:** 004 — Superfícies NIR/médico/agendador, aviso de confirmação, trilha legível e manual
- **Change:** `sem-recomendacao-por-grupo`
- **Tasks:** `../tasks.md` → S4

## Objective

Atualizar as superfícies de exibição (NIR, médico, agendador), o aviso consultivo ao médico, as linhas legíveis da trilha de eventos e o manual de usuário para refletir o modelo de resolução por grupo e o desfecho «Sem recomendação — <rótulo>».

## Read first

- `openspec/changes/sem-recomendacao-por-grupo/design.md` (D2, D3, D5, D6)
- `openspec/changes/sem-recomendacao-por-grupo/specs/intake-nir/spec.md`
- `openspec/changes/sem-recomendacao-por-grupo/specs/doctor-decision/spec.md`
- `apps/cases/procedure_catalog.py` (`safe_procedure_label`)
- `apps/cases/procedure_review.py` (`build_doctor_confirmation_notice`, `event_detail_lines`)
- `apps/cases/closure.py` (`_denial_items`)
- `apps/intake/views.py` e `templates/intake/case_detail.html`
- `apps/doctor/views.py`, `apps/doctor/presenters.py`, `apps/doctor/forms.py`, `templates/doctor/_case_cards.html`
- `apps/scheduler/views.py`, `apps/scheduler/presenters.py`
- `apps/pipeline/llm1_service.py` (ramo `action == "retain"`)
- `templates/accounts/manual.html`

## Requirements

- **R1** **Helper único de rótulo de exibição** em `apps/cases/procedure_catalog.py`: criar `display_procedure_label(procedure_type, custom_label="") -> str`, que para `UNCATALOGED_PROCEDURE_TYPE` retorna `f"Sem recomendação — {safe_procedure_label(procedure_type, custom_label)}"` e para os demais tipos retorna `safe_procedure_label(procedure_type, custom_label)`. Consumir `display_procedure_label` nas superfícies do NIR (`_my_cases_procedure_labels` e detalhe), médico (fila, detalhe, formulário de decisão) e agendador (fila e detalhe); `_denial_items` em `apps/cases/closure.py` mantém `safe_procedure_label` (nome puro, D2/D9).

- **R2** **NIR (`apps/intake/views.py`, `templates/intake/case_detail.html`, `apps/pipeline/llm1_service.py`):**
  - Card de revisão do NIR explica o desfecho: mantendo ou trocando o grupo, recomenda apenas os exames do grupo confirmado; sem nenhum exame do grupo na nova extração, segue «Sem recomendação» para a fila médica desse grupo; Radiointervenção é escolha do NIR, nunca do sistema (nenhum texto afirmando troca de grupo pelo sistema).
  - Retenção em `radiointervencao` (apenas quando há exame cadastrado de fora e nada dentro) lista as detecções extras e pré-seleciona `radiointervencao`.
  - Lista «Casos em Processamento» e detalhe mostram o grupo e a linha «Sem recomendação — <rótulo>».
  - No ramo `action == "retain"` de `apps/pipeline/llm1_service.py`, passar o `custom_label` extraído ao `_materialize_group_procedures` para preservar `procedimento_nao_catalogado_nome` na row detectada durante a retenção NIR.

- **R3** **Médico (`apps/cases/procedure_review.py`, `templates/doctor/_case_cards.html`):**
  - `build_doctor_confirmation_notice` lê `outcome` e `ignored_procedures` (rótulos) do `APPLIED` novo; no desfecho `sem_recomendacao`, inclui o texto fixo «nenhum exame do grupo confirmado foi detectado na nova extração — o caso segue sem recomendação em <grupo>». Preserva compatibilidade total de leitura com eventos `APPLIED` históricos (sem `outcome`/`ignored_procedures` ou com `fallback_catch_all: True`), sem retornar `None`.
  - `templates/doctor/_case_cards.html` exibe a linha de desfecho e a lista de ignorados quando presentes; aviso segue consultivo; caso automático em Radiointervenção não ganha aviso humano (detalhe mostra grupo, «Sem recomendação — <rótulo>» e requisitos gerais).

- **R4** **Trilha legível (`apps/cases/procedure_review.py::event_detail_lines`):**
  - Para `CASE_PROCEDURE_SEM_RECOMENDACAO`: «Sem recomendação aberta em <grupo> (<gatilho legível>). Detectados: …» (ou «Nenhum procedimento detectado.»).
  - Para `CASE_PROCEDURE_REVIEW_APPLIED`: quando `outcome == "sem_recomendacao"` ⇒ «Sem recomendação em <grupo>: nenhum exame do grupo detectado na nova extração. Ignorados: …» (se houver); quando `outcome == "recommend"` e houver `ignored_procedures` ⇒ «Conjunto em análise: …. Ignorados (fora do grupo): …»; mantém comportamento anterior para `APPLIED` históricos.

- **R5** **Manual (`templates/accounts/manual.html`):** atualizar as seções NIR e médico descrevendo Radiointervenção sem gate de detecção (retém apenas com exame cadastrado de fora e nada dentro), que o sistema nunca troca o grupo do caso e que a confirmação sem exame do grupo abre «Sem recomendação» na fila médica do grupo confirmado.

## Expected blast radius

```yaml
expected_files:
  - apps/cases/procedure_catalog.py
  - apps/cases/procedure_review.py
  - apps/pipeline/llm1_service.py
  - apps/intake/views.py
  - apps/doctor/views.py
  - apps/doctor/presenters.py
  - apps/doctor/forms.py
  - apps/scheduler/views.py
  - apps/scheduler/presenters.py
  - templates/intake/case_detail.html
  - templates/doctor/_case_cards.html
  - templates/accounts/manual.html
  - apps/cases/tests/test_procedure_catalog.py
  - apps/cases/tests/test_event_trail.py
  - apps/intake/tests/test_procedure_review_ui.py
  - apps/intake/tests/test_case_detail.py
  - apps/intake/tests/test_my_cases.py
  - apps/doctor/tests/test_procedure_review_notice.py
  - apps/doctor/tests/test_detail.py
  - apps/doctor/tests/test_queue.py
  - apps/doctor/tests/test_decision.py
  - apps/scheduler/tests/test_views.py
  - apps/accounts/tests/test_manual.py
out_of_scope:
  - apps/cases/closure.py (mantém safe_procedure_label em _denial_items)
  - migrations, prompts
```

## Failing-before plan

1. Testes em `apps/cases/tests/test_procedure_catalog.py` (`display_procedure_label`), `test_event_trail.py` (`event_detail_lines` para `CASE_PROCEDURE_SEM_RECOMENDACAO` e `APPLIED` com `outcome`/`ignored_procedures`), `apps/intake/tests/test_procedure_review_ui.py` (texto explicativo sem troca automática de grupo, retenção `radiointervencao`), `apps/doctor/tests/test_procedure_review_notice.py` (aviso `sem_recomendacao`, ignorados, histórico sem `outcome` intacto), `apps/accounts/tests/test_manual.py` e rótulo «Sem recomendação — …» nas superfícies NIR/médico/agendador.
2. Confirmar RED antes da implementação.

## Validation

- `TEST_DB_PORT=55438 uv run pytest apps/cases/tests/test_procedure_catalog.py apps/cases/tests/test_event_trail.py apps/intake/tests/ apps/doctor/tests/ apps/scheduler/tests/test_views.py apps/accounts/tests/test_manual.py`
- `TEST_DB_PORT=55438 uv run ruff check . && uv run ruff format --check . && uv run mypy . && TEST_DB_PORT=55438 uv run pytest`
- `uv run python manage.py makemigrations --check --dry-run`

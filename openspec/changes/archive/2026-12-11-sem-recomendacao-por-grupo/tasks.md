# Tasks

Execução por slices verticais TDD (RED → GREEN → REFACTOR). Um slice só inicia
após o anterior estar aceito e validado pelo quality gate completo (`uv run
ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`).
Os contratos formais em `slices/` (requisitos, `expected_files`, failing-before
plan e validação por slice) são gerados com `openspec-vertical-change-writer`
**após a aprovação deste plano**; a decomposição abaixo é a visão aprovada em
`design.md`.

## 1. Resolução por grupo, roteamento por grupo e evento de trilha

- [x] S1 — `resolve_group_detection` (função pura com a tabela de decisão de `design.md` D1) em `apps/pipeline/procedure_reconciliation.py`; `get_specialties_for_group`, `get_groups_for_specialties` e `specialties_for_declared_row` em `apps/cases/routing.py`; tipo `CASE_PROCEDURE_SEM_RECOMENDACAO` em `apps/cases/events.py` com rótulo/badge em `apps/cases/event_trail.py`. Verificação: matriz de testes cobrindo **cada linha** da tabela D1 (entrada catch-all e não catch-all, pós-confirmação, detecção mista, vazia, só `nao_catalogado`, 2 de outro grupo) + composição do rótulo (nomes na ordem canônica, `+`, truncagem a 120) em `apps/pipeline/tests/test_reconciliation.py`; testes de roteamento por grupo (seed, M:N editado, grupo sem vínculo ⇒ radio) em `apps/cases/tests/test_procedure_routing.py`; anti-drift de rótulo/badge de eventos verde em `apps/cases/tests/test_event_trail.py`; `ruff`/`mypy` limpos
  Contract: `slices/slice-001-resolucao-roteamento-evento.md`

## 2. Pipeline: entrada e pós-confirmação sem fallback

- [x] S2 — em `apps/pipeline/llm1_service.py`, substituir os ramos agrupados por `resolve_group_detection`: `retain` mantém a retenção atual; `recommend` materializa `effective` (em `radiointervencao` misto com `nao_catalogado`, `custom_label` usa apenas `uncataloged_name`) e grava `APPLIED` com `outcome`/`ignored_procedures`; `sem_recomendacao` materializa a linha `nao_catalogado` (rótulo de D2, `declared_by_nir=True`, status de detecção conforme a extração) e grava `CASE_PROCEDURE_SEM_RECOMENDACAO`; em `_materialize_group_procedures`, sobrescrever `custom_label` na row `nao_catalogado` incondicionalmente (inclusive quando vazio); **remover** o fallback catch-all e qualquer escrita de `declared_group` no pipeline (`validate_confirmation` mantém só a tolerância de leitura histórica); em `apps/pipeline/llm2_service.py`, `_review_context` por grupo (checando `"confirmed_group"` antes da trava `len(effective) != 1`), rejeição de `sem_recomendacao` do LLM sem policy correspondente (`_decode_and_validate` com o conjunto de tipos permitidos) e `_aggregate` decidindo `"recusar"` por `any_refused` (paridade com `is_processing_complete`). Verificação: substituir `test_grouped_case_post_confirmation_fallback_catch_all` por jornada «confirmação mantida sem exame do grupo ⇒ linha Sem recomendação, grupo preservado, `AWAITING_DOCTOR`»; jornadas do orquestrador em `apps/pipeline/tests/test_orchestrator.py` para as 4 entradas de `radiointervencao` (com exame do grupo, misto com `nao_catalogado`, só `nao_catalogado`, vazio, exame de fora ⇒ retido) e para a confirmação com detecção dentro+fora; teste afirmativo «`declared_group` não muda após qualquer desfecho»; testes do LLM2 (`apps/pipeline/tests/test_llm2.py`) para o contexto de grupo (inclusive múltiplos procedimentos) e a rejeição; suíte legada (`test_human_confirmed_procedures.py`, `test_procedure_review_journey.py`) intocada e verde
  Contract: `slices/slice-002-pipeline-sem-fallback.md`

## 3. Fila médica por grupo

- [x] S3 — construtor SQL parametrizado por especialidades (`cases_for_specialties_q`) e `DoctorAccess.access_q(types_by_subtype)` / `DoctorAccess.allows_case(declared_types, declared_group)` em `apps/doctor/access.py` (D4), consumidos tanto pelos filtros de acesso (`_accessible_cases`, `_decided_today_cases`, `_pending_counts_by_subtype`, re-check por card em `apps/doctor/views.py`; `queue_counters` em `apps/accounts/context_processors.py`) quanto pelos filtros secundários `if subtype:` (`_accessible_cases`, `_decided_today_cases`) e loop de `_pending_counts_by_subtype`, além de `can_access_case`; rótulos de especialidade da linha `nao_catalogado` em caso com grupo derivados do grupo no card da fila, no filtro client-side, no `DoctorDecisionForm`, em `apps/doctor/presenters.py` (`_specialties_label_map` apenas para rows `declared_by_nir=True`) e no card/detalhe do agendador (`apps/scheduler/views.py`, `presenters.py`). Verificação: `apps/doctor/tests/test_access.py`, `test_queue.py`, `test_decided_today.py` e `apps/accounts/tests/` (contadores) cobrem linha «Sem recomendação» em `neurointervencao` visível a `neuro` e invisível a `radio`, o inverso em `radiointervencao`, generalista/admin sem filtro (e filtrando `?subtype=neuro` e `?subtype=radio`, com contadores `_pending_counts_by_subtype` coerentes) e histórico sem grupo pelo M:N do tipo; paridade fila × detalhe × POST (403) provada; `apps/scheduler/tests/` para o rótulo do card; query count da fila sem regressão (teste existente de `select_related`/`prefetch`)
  Contract: `slices/slice-003-fila-medica-por-grupo.md`

## 4. NIR, médico, trilha legível e manual

- [x] S4 — card de revisão do NIR com o desfecho de cada escolha e a retenção de `radiointervencao` só por exame cadastrado de fora (`apps/intake/views.py`, `templates/intake/case_detail.html`, `_my_cases_procedure_labels`); aviso médico com `outcome`/ignorados («nenhum exame do grupo confirmado… segue sem recomendação em <grupo>») em `build_doctor_confirmation_notice` (preservando compatibilidade de leitura com eventos `APPLIED` históricos sem `outcome`/`ignored_procedures` ou com `fallback_catch_all: True`) + `templates/doctor/_case_cards.html`; detalhe automático mostrando «Sem recomendação — <rótulo>» com o grupo; `event_detail_lines` para o evento novo e o `APPLIED` com desfecho; rótulo de exibição composto por helper único; `templates/accounts/manual.html` (seções NIR e médico). Verificação: `apps/intake/tests/test_procedure_review_ui.py`, `test_case_detail*.py`, `apps/doctor/tests/test_procedure_review_notice.py`, `test_detail*.py`, `apps/cases/tests/test_event_trail.py`, `apps/accounts/tests/test_manual.py`; mapa `verify-hmd` das telas tocadas (detalhe NIR, detalhe/decisão médico) com evidência em `tmp/verification/`; sem texto afirmando troca de grupo pelo sistema
  Contract: `slices/slice-004-nir-medico-trilha-manual.md`

## 5. Fixação de reapresentação/prior-case, gate completo e documentação

- [x] S5 — pins: caso «Sem recomendação» em grupo não casa em reapresentação (`effective_procedure_sets_equal`, `_candidate_queryset`) nem gera prior-case (`lookup_prior_case_context` retorna `None`, evento `PRIOR_CASE_LOOKUP` com origem `none`); revisão final do painel/agendador/encerramento sem mudança de comportamento; anotação em `PROJECT_CONTEXT.md` (estado atual + nota de deploy «sem migrations, sem seeds»). Verificação: testes novos em `apps/cases/tests/test_reappearance.py` e `apps/pipeline/tests/test_prior_case.py`; quality gate completo + `makemigrations --check`; regressão `verify-hmd` das filas médicas, meus casos e detalhe (sem falhas); `openspec validate --specs` verde
  Contract: `slices/slice-005-pins-gate-documentacao.md`

## Workflow follow-up

- Gerar os contratos `slices/slice-00N-*.md` com `openspec-vertical-change-writer`
  e submeter ao reviewer independente antes de qualquer implementação.
- Deploy: release «deploy direto» após `guarda-completude-sem-recomendacao` em
  produção; smoke em homologação com o seed `verify-hmd`.
- **Decisão do dono (design D11):** recuperação do caso de produção — caminho
  operacional (encerramento administrativo + reenvio corrigido) após o deploy.
- Archive após aceite; `CHANGELOG.md` fica para o release.

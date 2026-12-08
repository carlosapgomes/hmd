# Slice 006: Reapresentação, Agendador, Dashboard, Manual e Gate Final

## Identity

- **Slice:** 006 — Consumidores finais, manual e validação completa
- **Change:** `grupos-exames-surem`
- **Tasks:** `../tasks.md` → S6

## Objective

Excluir casos `nao_catalogado` do casamento automático de reapresentação/prior-case, implementar filtros combinados (grupo + procedimento) e suporte a `nao_catalogado` no Agendador e Dashboard, atualizar o manual do usuário e fechar a change com o quality gate completo verde.

## Read first

- `openspec/changes/grupos-exames-surem/design.md` (D9, D10)
- `openspec/changes/grupos-exames-surem/specs/scheduling/spec.md`
- `openspec/changes/grupos-exames-surem/specs/dashboard/spec.md`
- `openspec/changes/grupos-exames-surem/specs/case-reappearance/spec.md`
- `apps/cases/reappearance.py`
- `apps/pipeline/prior_case.py`
- `apps/scheduler/views.py`
- `apps/scheduler/presenters.py`
- `templates/scheduler/queue.html`
- `templates/scheduler/case_detail.html`
- `apps/dashboard/metrics.py`
- `apps/dashboard/views.py`
- `apps/dashboard/case_labels.py`
- `templates/dashboard/home.html`
- `templates/accounts/manual.html`

## Requirements

- **R1** `apps/cases/reappearance.py` e `apps/pipeline/prior_case.py`: casos cujo conjunto efetivo contenha `nao_catalogado` são excluídos do casamento automático de reapresentação e prior-case (permanecem independentes).
- **R2** `apps/scheduler/` (`views.py`, `presenters.py`, `templates/scheduler/queue.html`, `case_detail.html`): fila pendente oferece filtros combináveis `?group=` (7 grupos) e `?procedure_type=` (14 catalogados + `nao_catalogado`), e cards/detalhe usam `safe_procedure_label` (exibindo `custom_label` em `nao_catalogado` e sem `KeyError` em históricos).
- **R3** `apps/dashboard/` (`metrics.py`, `views.py`, `case_labels.py`, `templates/dashboard/home.html`):
  - `compute_by_procedure_type` inclui linha agregada para `nao_catalogado` além dos 14 catalogados, e o painel exibe quebra pelos 7 grupos SUREM.
  - Listagem oferece filtros combináveis `group` + `procedure_type` e exibe grupo + `custom_label` sem omissão silenciosa de códigos históricos.
- **R4** `templates/accounts/manual.html`: atualizar instruções do NIR (seleção por 7 grupos SUREM no envio, reenvio e revisão) e do médico (exibição de `Sem recomendação` para procedimentos não catalogados).
- **R5** Executar quality gate completo e comandos operacionais (`seed_procedure_catalog`, `seed_prompts`, `makemigrations --check`).

## Expected blast radius

```yaml
expected_files:
  - apps/cases/reappearance.py
  - apps/pipeline/prior_case.py
  - apps/scheduler/views.py
  - apps/scheduler/presenters.py
  - templates/scheduler/queue.html
  - templates/scheduler/case_detail.html
  - apps/dashboard/metrics.py
  - apps/dashboard/views.py
  - apps/dashboard/case_labels.py
  - templates/dashboard/home.html
  - templates/accounts/manual.html
  - apps/cases/tests/test_reappearance.py
  - apps/pipeline/tests/test_prior_case.py
  - apps/scheduler/tests/test_queue.py
  - apps/dashboard/tests/test_metrics.py
  - apps/accounts/tests/test_manual.py
out_of_scope:
  - Alterações em specs/proposal/design da change (exceto marcar tasks.md se aplicável na execução)
```

## Failing-before plan

1. Escrever testes para: não-casamento de reapresentação/prior-case com `nao_catalogado`; filtros combinados `?group=` + `?procedure_type=` no Agendador e no Dashboard; linha `nao_catalogado` + quebra por 7 grupos nas métricas do Dashboard; texto atualizado do manual.
2. Rodar pytest focado e confirmar RED.

## Implementation constraints

- Preservar métricas imutáveis e exclusão de casos encerrados por reapresentação nas contagens do Dashboard.
- Preservar gate de PDF do agendador e política zero-PHI do Dashboard.

## Validation

- `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`
- `uv run python manage.py check --settings=config.settings.dev`

# Slice 003 — Exibição ordenada com datas na Estrutura extraída (médico + painel)

## 1. Identity

- **Slice:** `slice-003-exibicao-exames-ordenados`
- **Change:** `show-exams-date`
- **Task:** S3 em `tasks.md`

## 2. Objective

Atualizar a apresentação compartilhada (`apps/cases/presentation.py`) para que a
seção **Exames** do card **Estrutura extraída** exiba `exames_realizados`
ordenados deterministicamente dos mais recentes para os mais antigos com data
formatada (`DD/MM/AAAA` / `DD/MM/AAAA HH:MM`) ou `(sem data no laudo)`, com
filtro defensivo de ausências e fallback retrocompatível para casos históricos,
garantindo paridade automática entre o detalhe médico e o painel de auditoria.

## 3. Read first

- `AGENTS.md`
- `openspec/changes/show-exams-date/proposal.md`
- `openspec/changes/show-exams-date/design.md` — D2 (ordenação/formatação), D5 (apresentação + fallback)
- `openspec/changes/show-exams-date/specs/doctor-decision/spec.md`
- `apps/cases/exam_ordering.py` (criado no S1)
- `apps/cases/presentation.py` — `build_structure_sections`, `_exames_lines`
- `apps/doctor/presenters.py` — consumidor médico de `build_structure_sections`
- `apps/dashboard/presenters.py` — consumidor do painel de `build_structure_sections`
- `apps/doctor/tests/test_detail.py` e `apps/dashboard/tests/test_summary_card.py`

## 4. Requirements

- **R1** — Em `apps/cases/presentation.py`, a seção `"exames"` de
  `build_structure_sections(structured)`:
  - quando `structured.get("exames_realizados")` for uma lista que produza ao
    menos 1 item válido após `sort_tracked_exams_most_recent_first`:
    - formata cada item em ordem decrescente (mais recente primeiro):
      - com data válida (`format_exam_datetime` não vazio):
        `"{exam_name}: {result_value} (data: {formatted_date})"`
      - sem data válida:
        `"{exam_name}: {result_value} (sem data no laudo)"`
      - se `status` preenchido e diferente de `"confirmado"` (ex.: `"incerto"`):
        acrescenta `" ({status})"` ao final;
  - entradas com `status == "nao_informado"` ou `result_value` indicando ausência
    de exame são descartadas (via `sort_tracked_exams_most_recent_first`);
  - itens com `exam_name` ou `result_value` vazios são ignorados defensivamente.
  *Evidência:* testes unitários cobrindo ordenação decrescente, data só-dia
  (`DD/MM/AAAA`), data com hora (`DD/MM/AAAA HH:MM`), sem data (`(sem data no
  laudo)`), data inválida (sem explosão, ao final), filtro de ausência e status
  `"incerto"`.
- **R2** — Retrocompatibilidade (fallback):
  - quando `exames_realizados` estiver ausente, não for lista ou resultar vazio
    após filtragem, a seção `"exames"` faz fallback para o comportamento anterior
    sobre `structured.get("exames")` (`_EXAM_LABELS`).
  *Evidência:* teste com `structured_data` histórico (apenas `exames`, sem
  `exames_realizados`) produzindo exatamente as mesmas linhas de antes.
- **R3** — Paridade médico ↔ painel de auditoria:
  - `apps.doctor.presenters.build_case_detail_context(case)` e
    `apps.dashboard.presenters.build_case_summary_context(case)` produzem
    exatamente a mesma seção `"exames"` ordenada e formatada (já re-identificada
    quando houver tokens).
  *Evidência:* testes em `apps/doctor/tests/test_detail.py` e
  `apps/dashboard/tests/test_summary_card.py` (ou teste dedicado de paridade).

## 5. Expected blast radius

- **Prováveis:** `apps/cases/presentation.py`,
  `apps/cases/tests/test_presentation_exams.py` (novo, ou extensão de testes
  existentes), `apps/doctor/tests/test_detail.py`,
  `apps/dashboard/tests/test_summary_card.py`.
- **Sensíveis (não mudar sem escalada):** `templates/doctor/_case_cards.html`,
  `templates/dashboard/case_detail.html`, `apps/pipeline/`, `apps/llm/`,
  `apps/anonymization/`, `apps/cases/closure.py`.
- **Comportamento anterior preservado:** ordem e títulos das 8 seções da
  **Estrutura extraída**; renderização de casos históricos sem `exames_realizados`.

## 6. Failing-before plan

- **Targeted tests (RED):**
  - testes chamando `build_structure_sections` com `exames_realizados` datados
    fora de ordem (falham porque a seção `"exames"` hoje ignora
    `exames_realizados` e lê apenas `structured["exames"]`);
  - testes em `doctor` e `dashboard` verificando ordem mais-recente-primeiro e
    `(data: DD/MM/AAAA)` / `(sem data no laudo)` na seção Exames.

## 7. Implementation constraints

- `apps/cases/presentation.py` permanece puro (sem I/O, sem dependência de
  `apps.anonymization` nem de `apps.pipeline`).
- Reusar `sort_tracked_exams_most_recent_first` e `format_exam_datetime` de
  `apps/cases/exam_ordering.py` (fonte única, sem duplicar lógica).
- Não alterar templates HTML.

## 8. Validation

- **Focused:**
  `uv run pytest apps/cases/tests/ apps/doctor/tests/test_detail.py apps/dashboard/tests/test_summary_card.py`
- **Project gates:**
  `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

## 9. Acceptance criteria

- [ ] R1: seção Exames renderiza `exames_realizados` ordenados mais recentes
  primeiro com `(data: DD/MM/AAAA)` / `(data: DD/MM/AAAA HH:MM)` / `(sem data
  no laudo)` e descarta entradas de ausência.
- [ ] R2: casos históricos sem `exames_realizados` mantêm fallback idêntico ao
  comportamento anterior.
- [ ] R3: detalhe médico e painel de auditoria exibem linhas idênticas na seção
  Exames.
- [ ] Quality gate verde.

## 10. Escalation conditions

Parar com `BLOCKED_NEEDS_DECISION` se: algum template ou teste existente
exigir formato distinto de linha para a seção Exames que conflite com
`(data: DD/MM/AAAA)`.

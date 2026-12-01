# Slice 001 — Schema `Llm1TrackedExam`, ordenação determinística e visão do LLM2

## 1. Identity

- **Slice:** `slice-001-schema-e-ordenacao-exames`
- **Change:** `show-exams-date`
- **Task:** S1 em `tasks.md`

## 2. Objective

Introduzir o contrato estruturado `Llm1TrackedExam` / `exames_realizados` na base
comum do LLM1 (mantendo `exames` intacto para a policy), criar o módulo puro de
filtragem/ordenação/formatação de exames (`apps/cases/exam_ordering.py`) e
entregar `exames_realizados` já filtrado e ordenado (mais recentes primeiro) na
visão estruturada efêmera enviada ao LLM2.

## 3. Read first

- `AGENTS.md`
- `openspec/changes/show-exams-date/proposal.md`
- `openspec/changes/show-exams-date/design.md` — D1 (schema), D2 (módulo puro), D3 (visão LLM2)
- `openspec/changes/show-exams-date/specs/llm-pipeline/spec.md`
- `apps/pipeline/schemas/base.py` — `Llm1ClinicalClaim`, `Llm1Exames`, `Llm1CaseBase`
- `apps/pipeline/schemas/__init__.py` — exports públicos e `build_llm1_schema`
- `apps/pipeline/llm1_service.py` — `_count_payload` (~linhas 294–313)
- `apps/pipeline/llm2_service.py` — `_build_structured_view` (~linhas 193–215)
- `apps/pipeline/tests/test_schemas.py` e `apps/pipeline/tests/test_llm2.py`

## 4. Requirements

- **R1** — Módulo puro `apps/cases/exam_ordering.py` (sem I/O, sem dependência de
  `pipeline` ou `anonymization`):
  - `is_absent_exam_result(value: object) -> bool`: normaliza strip/lowercase/sem
    acentos/espaços colapsados e identifica `{"sem exame", "sem exames",
    "nao realizado", "nao realizada", "nao consta", "ausente", "sem laudo",
    "sem resultado"}`.
  - `format_exam_datetime(value: object) -> str`: parse ISO tolerante
    (`YYYY-MM-DD` → `DD/MM/YYYY`; com `T` → `DD/MM/YYYY HH:MM`; aceita `Z` e
    offsets); inválido/nulo/vazio → `""`, nunca levanta exceção.
  - `sort_tracked_exams_most_recent_first(entries: Sequence[object]) -> list[dict[str, Any]]`:
    descarta não-dict, `status == "nao_informado"` e `is_absent_exam_result(result_value)`;
    ordena datas válidas em ordem decrescente (mais recente primeiro); sem data ou
    data inválida ao final; preserva ordem relativa em empates; retorna cópias/itens
    sem mutar a lista de entrada.
  *Evidência:* testes unitários tipados em `apps/cases/tests/test_exam_ordering.py`.
- **R2** — Schema `Llm1TrackedExam(Llm1ClinicalClaim)` em `apps/pipeline/schemas/base.py`
  (exportado em `apps/pipeline/schemas/__init__.py`):
  - `exam_name: ShortNonBlankText`
  - `result_value: LongNonBlankText`
  - `exam_datetime_iso: str | None = Field(default=None, max_length=32)`
  - Herda `status` tri-state e validação de `evidence_spans` obrigatório quando
    `status != "nao_informado"`.
  - `Llm1CaseBase.exames_realizados: list[Llm1TrackedExam] = Field(default_factory=list)`.
  - `Llm1Exames` permanece 100% inalterado; `normalize_schema_for_response_format`
    gera JSON Schema strict válido incluindo `exames_realizados`.
  *Evidência:* testes em `apps/pipeline/tests/test_schemas.py` cobrindo exames
  seriados com datas, exame sem data (`None`), rejeição sem `evidence_spans`,
  retrocompatibilidade de payload sem a chave e `normalize_schema_for_response_format`.
- **R3** — `apps/pipeline/llm1_service.py`: `_count_payload` inclui a contagem
  de `"exames_realizados"` quando presente como lista.
  *Evidência:* teste unitário cobrindo o payload de contagem.
- **R4** — `apps/pipeline/llm2_service.py`: `_build_structured_view` aplica
  `sort_tracked_exams_most_recent_first` sobre `view["exames_realizados"]`
  quando presente como lista, sem mutar `case.structured_data` persistido.
  *Evidência:* testes em `apps/pipeline/tests/test_llm2.py` provando ordenação
  mais-recente-primeiro, descarte de entradas de ausência, estabilidade em
  empate, data inválida ao final e imutabilidade de `case.structured_data`.

## 5. Expected blast radius

- **Prováveis:** `apps/cases/exam_ordering.py` (novo),
  `apps/cases/tests/test_exam_ordering.py` (novo),
  `apps/pipeline/schemas/base.py`, `apps/pipeline/schemas/__init__.py`,
  `apps/pipeline/llm1_service.py`, `apps/pipeline/llm2_service.py`,
  `apps/pipeline/tests/test_schemas.py`, `apps/pipeline/tests/test_llm2.py`.
- **Sensíveis (não mudar sem escalada):** `apps/pipeline/policy.py`,
  `apps/anonymization/`, `apps/cases/closure.py`, `apps/llm/` (slice 002),
  `apps/cases/presentation.py` (slice 003), templates HTML.
- **Comportamento anterior preservado:** payloads existentes sem
  `exames_realizados` validam normalmente; policy determinística intocada.

## 6. Failing-before plan

- **Targeted tests (RED):**
  - `apps/cases/tests/test_exam_ordering.py` (`ImportError` — módulo ainda não existe);
  - novos testes em `apps/pipeline/tests/test_schemas.py` (`ImportError` para
    `Llm1TrackedExam` / `ValidationError` por campo extra em `StrictModel`);
  - novos testes em `apps/pipeline/tests/test_llm2.py` (falham porque
    `_build_structured_view` não ordena nem filtra `exames_realizados`).

## 7. Implementation constraints

- Funções puras e totalmente tipadas (`mypy --strict` sobre `apps/` e `tests/`).
- Respeitar direção unidirecional: `apps/cases/exam_ordering.py` não pode importar
  nada de `apps/pipeline/`, `apps/doctor/` ou `apps/anonymization/`.
- Não tocar em prompts (`apps/llm/`) nem em apresentação (`apps/cases/presentation.py`)
  neste slice.

## 8. Validation

- **Focused:**
  `uv run pytest apps/cases/tests/test_exam_ordering.py apps/pipeline/tests/test_schemas.py apps/pipeline/tests/test_llm1.py apps/pipeline/tests/test_llm2.py`
- **Project gates:**
  `uv run ruff check . && uv run ruff format --check . && uv run mypy . && uv run pytest`

## 9. Acceptance criteria

- [ ] R1: `exam_ordering.py` cobre filtro de ausência, formatação ISO → pt-BR e
  ordenação decrescente estável (datas válidas primeiro, sem data/inválida por último).
- [ ] R2: `Llm1TrackedExam` e `Llm1CaseBase.exames_realizados` validam em modo
  strict e geram JSON Schema compatível com `response_format`.
- [ ] R3: `_count_payload` registra `exames_realizados`.
- [ ] R4: `_build_structured_view` entrega `exames_realizados` filtrado e ordenado
  ao LLM2 sem mutar `structured_data`.
- [ ] Quality gate verde.

## 10. Escalation conditions

Parar com `BLOCKED_NEEDS_DECISION` se: `normalize_schema_for_response_format`
rejeitar `list[Llm1TrackedExam]` no contrato OpenRouter strict; ou se houver
conflito inesperado com `ptbr_language_guard` nos campos de `Llm1TrackedExam`.

# Design

## Context

No HMD, o pipeline clínico opera em dois estágios sobre `Case.anonymized_text`:
1. **LLM1** (`apps/pipeline/llm1_service.py`) extrai um artefato JSON estrito (`Llm1CaseBase` + blocos específicos) persistido em `Case.structured_data`.
2. **Policy determinística** (`apps/pipeline/policy.py`) avalia thresholds sobre `structured_data["exames"]` (7 chaves fixas: `platelets`, `inr`, `hemoglobin`, `creatinine`, `glucose`, `potassium`, `systolic_blood_pressure`).
3. **LLM2** (`apps/pipeline/llm2_service.py`) recebe a visão estruturada (`_build_structured_view`), a policy, o prior-case e o texto anonimizado, produzindo `Case.summary_text` e `Case.suggested_action`.
4. **Apresentação** (`apps/doctor/presenters.py` e `apps/dashboard/presenters.py`) re-identifica `summary_text` e `structured_data` na renderização e usa a API compartilhada `build_structure_sections` (`apps/cases/presentation.py`) para montar o card **Estrutura extraída**.

O projeto-fonte `/projects/dev/ats-web` resolve a exibição de exames datados combinando `tracked_exams[]` com `exam_datetime_iso`, instruções explícitas de prompt proibindo entradas de ausência e um presenter defensivo (filtro de ausência + formatação segura de data). No HMD, adaptamos esse padrão acrescentando **ordenação determinística em Python (mais recentes primeiro)** antes do envio ao LLM2 e na renderização da **Estrutura extraída**.

## Goals / Non-Goals

**Goals:**

- Capturar no LLM1 todos os exames efetivamente realizados com resultado e data ISO (`exam_datetime_iso`) quando presente no laudo, mantendo `evidence_spans` obrigatórios.
- Garantir ordenação determinística (mais recentes primeiro; sem data por último) em código Python, sem depender apenas da capacidade do LLM de ordenar datas em texto livre.
- Instruir o LLM2 (com a lista já ordenada na visão estruturada) a listar os exames com suas datas (`DD/MM/AAAA`) ordenados dos mais recentes para os mais antigos no `summary_text`.
- Exibir os exames ordenados com datas na seção **Exames** da **Estrutura extraída** (médico e painel de auditoria), com retrocompatibilidade total para casos históricos.
- Ativar automaticamente a nova versão dos prompts (`PromptTemplate`) em ambientes já populados sem sobrescrever histórico nem quebrar a constraint parcial de 1 ativo por nome.

**Non-Goals:**

- Alterar `Llm1Exames` ou as regras de threshold da policy determinística (`apps/pipeline/policy.py`).
- Fazer backfill ou reprocessamento de casos já persistidos no banco.
- Alterar a anonimização ou suportar reativação do módulo NER (ver D6).
- Criar uma nova seção separada no template HTML além da seção **Exames** já existente na **Estrutura extraída**.
- Alterar o schema de resposta do LLM2 (`Llm2Response` segue com `summary_text` + `procedures`).

## Decisions

### D1 — Separação no schema LLM1: `exames` (policy) vs. `exames_realizados` (histórico datado)

**Decisão:** manter `Llm1Exames` (7 chaves fixas) intacto em `Llm1CaseBase` e adicionar o campo aditivo `exames_realizados: list[Llm1TrackedExam] = Field(default_factory=list)` em `apps/pipeline/schemas/base.py`.

```python
class Llm1TrackedExam(Llm1ClinicalClaim):
    """Exame efetivamente realizado com resultado, data opcional e proveniência."""

    exam_name: ShortNonBlankText
    result_value: LongNonBlankText
    exam_datetime_iso: str | None = Field(default=None, max_length=32)
```

- `Llm1TrackedExam` herda de `Llm1ClinicalClaim`, exigindo `status` tri-state (`confirmado|nao_informado|incerto`) e `evidence_spans` não vazia sempre que `status != "nao_informado"`.
- `exam_datetime_iso` aceita data ISO (`YYYY-MM-DD`) ou data/hora ISO (`YYYY-MM-DDTHH:MM:SS`, com ou sem offset/Z) ou `None` quando o laudo não informa data. Não é rejeitado por validator rígido de formato para evitar falhas de schema (`llm1_schema`) por pequenas variações de string de data — o parser tolerante de D2 trata valores não-ISO de forma segura como "sem data válida".
- `exames_realizados` suporta múltiplos resultados do mesmo exame em datas distintas e exames fora das 7 chaves da policy (ex.: ureia, bilirrubinas, Doppler, angioTC, ecocardiograma).
- Em `apps/pipeline/llm1_service.py`, `_count_payload` passa a incluir `"exames_realizados"` nas contagens enxutas do evento `CASE_LLM1_COMPLETED`.
- Compatibilidade com `ptbr_language_guard`: `_narrative_texts` só inspeciona strings com espaço, portanto valores ISO sem espaço (`"2026-11-28"`, `"2026-11-28T08:30:00"`) nunca geram falso positivo.

**Alternativa considerada:** adicionar `date` dentro de `Llm1LabResult` apenas — rejeitada porque `Llm1Exames` só admite 1 valor por exame e só cobre 7 exames laboratoriais, impossibilitando listar séries históricas ou exames de imagem/outros exames solicitados pelo médico.

### D2 — Módulo puro de ordenação, filtragem de ausência e formatação (`apps/cases/exam_ordering.py`)

**Decisão:** criar `apps/cases/exam_ordering.py` (funções puras, zero I/O, zero dependência de `pipeline` ou `anonymization`) respeitando a arquitetura unidirecional (`pipeline → cases`, `doctor → cases`, `dashboard → cases`):

1. **`is_absent_exam_result(value: object) -> bool`**: normaliza (strip, lowercase, remoção de acentos, colapso de espaços) e retorna `True` para indicadores conservadores de ausência: `{"sem exame", "sem exames", "nao realizado", "nao realizada", "nao consta", "ausente", "sem laudo", "sem resultado"}`. Defesa em profundidade caso o LLM ignore a instrução do prompt.
2. **`format_exam_datetime(value: object) -> str`**: faz parse tolerante de ISO (`YYYY-MM-DD` → `DD/MM/YYYY`; com componente de hora `T` → `DD/MM/YYYY HH:MM`; aceita sufixo `Z` e offsets). Valor nulo, vazio ou inválido retorna `""` sem lançar exceção.
3. **`sort_tracked_exams_most_recent_first(entries: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]`**:
   - descarta itens não-dict, itens com `status == "nao_informado"` e itens cujo `result_value` caia em `is_absent_exam_result`;
   - extrai chave de ordenação temporal para cada item:
     - data/hora válida → grupo `0` (prioritário), timestamp ordenável decrescente (datas sem hora comparadas no início do dia `00:00:00` em ordem decrescente; datas com timezone convertidas para UTC para comparação coerente, e datas naive normalizadas para UTC apenas para chave de ordenação relativa);
     - sem data ou data inválida → grupo `1` (ao final);
   - preserva a ordem relativa original em empates (ordenação estável do Python).

**Por que em `apps/cases/`:** tanto `apps/pipeline/llm2_service.py` quanto `apps/cases/presentation.py` precisam da mesma regra de filtro e ordenação; colocar em `apps/cases/exam_ordering.py` evita duplicação e mantém a dependência unidirecional.

### D3 — Visão estruturada ordenada para o LLM2

**Decisão:** em `_build_structured_view` (`apps/pipeline/llm2_service.py`), quando `view.get("exames_realizados")` for uma lista, substituir a cópia efêmera pela saída de `sort_tracked_exams_most_recent_first(raw_exams)` (sem mutar `case.structured_data` persistido).

**Benefício:** o LLM2 recebe os exames já limpos de entradas de ausência e já ordenados dos mais recentes para os mais antigos. Reduz drasticamente o risco de erro de ordenação no `summary_text` e garante consistência direta entre o resumo narrativo e o card **Estrutura extraída**.

### D4 — Prompts versionados (LLM1 e LLM2) + migration de dados aditiva

**Decisão:**
- Atualizar `apps/llm/prompts_seed.py`:
  - **`_LLM1_SYSTEM_PROMPT` / `_LLM1_USER_INSTRUCTIONS`**: instruir explicitamente que todos os exames efetivamente realizados presentes no relatório devem ser extraídos em `exames_realizados` com `exam_name`, `result_value`, `exam_datetime_iso` (formato ISO `AAAA-MM-DD` ou `AAAA-MM-DDTHH:MM:SS` para **todo** exame que tenha data/hora no laudo, não apenas o mais recente) e `evidence_spans`; proibir incluir entradas indicando ausência (`"Sem Exame"`, `"não realizado"`, `"não consta"`, `"ausente"`, `"sem laudo"`).
  - **`_LLM2_SYSTEM_PROMPT` / `_LLM2_USER_INSTRUCTIONS`**: instruir explicitamente que o `summary_text` deve listar os exames realizados com suas respectivas datas no formato `DD/MM/AAAA` (ou `DD/MM/AAAA HH:MM` quando houver hora), **ordenados dos mais recentes para os mais antigos** (seguindo a ordem já fornecida em `exames_realizados`); quando um exame não tiver data informada no laudo, indicar explicitamente `"sem data informada"`; nunca omitir a data quando disponível nem escrever apenas `"exames mais recentes"` sem a data.
- **Ativação em bancos já populados (`apps/llm/migrations/0002_activate_exam_date_prompts.py`):**
  - `seed_prompts` continua idempotente/no-op para nomes que já possuem versão ativa (preservando o contrato existente de `apps/llm/tests/test_prompts.py`).
  - A migration de dados aditiva percorre os prompts de `PROMPT_SEED_CONTENTS` afetados (`llm1.system`, `llm2.system` e os 28 `proc.<type>.{llm1,llm2}.user`): para cada nome que já possua uma versão ativa no banco com conteúdo diferente do novo seed, desativa a versão ativa atual (`is_active=False`) e cria a próxima versão (`max(version) + 1`, `is_active=True`) com o novo conteúdo — tudo dentro da transação da migration, respeitando a `UniqueConstraint` parcial (`uniq_llm_prompt_active_per_name`). Em bancos vazios (antes de rodar `seed_prompts`), a migration não cria registros prematuramente (deixa `seed_prompts` criar v1 já com o conteúdo novo).

**Alternativa considerada:** flag `--upgrade` em `seed_prompts` — rejeitada por exigir passo operacional manual no deploy e arriscar drift entre código e banco em produção.

### D5 — Seção "Exames" em `apps/cases/presentation.py` com fallback retrocompatível

**Decisão:** em `build_structure_sections` (`apps/cases/presentation.py`), a seção `"exames"` passa a receber o artefato `structured` (ou um builder dedicado que lê `exames_realizados` e faz fallback para `exames`):
- Quando `structured.get("exames_realizados")` resultar em uma ou mais linhas válidas após `sort_tracked_exams_most_recent_first`:
  - renderiza cada exame em ordem decrescente de data:
    - com data válida: `f"{exam_name}: {result_value} (data: {formatted_date})"`
    - sem data válida: `f"{exam_name}: {result_value} (sem data no laudo)"`
    - se `status != "confirmado"` (ex.: `"incerto"`): acrescenta `f" [{status}]"` ou `f" ({status})"` preservando transparência do tri-state.
- Quando `exames_realizados` estiver ausente ou vazio após filtragem (ex.: casos históricos já persistidos antes desta change):
  - mantém o comportamento atual renderizando `structured.get("exames")` via `_EXAM_LABELS`.
- Nenhuma mudança de template HTML é necessária: tanto `templates/doctor/_case_cards.html` quanto o card do painel (`apps/dashboard/presenters.py`) já renderizam `sections` produzidas por `build_structure_sections`, garantindo paridade automática entre médico e auditor.

**Alternativa considerada:** adicionar uma nova seção separada "Exames realizados (por data)" — rejeitada para evitar duplicação visual dos mesmos exames no card "Estrutura extraída".

### D6 — Premissa confirmada de anonimização (`ANONYMIZATION_USE_NER = False`)

**Decisão:** o HMD opera com anonimização determinística (`ANONYMIZATION_USE_NER = False`, sem planos de reativação do módulo NER). Apenas a data de nascimento é substituída por `<DATA_1>` (`apps/anonymization/services.py`); datas clínicas de exames permanecem em texto claro no `anonymized_text` e são consumidas diretamente pelo LLM1 e LLM2 sem necessidade de mudança na camada de anonimização.

## Risks / Trade-offs

- [LLM1 emite data fora do padrão ISO, ex.: `"28/11/2026"` em vez de `"2026-11-28"`] → `format_exam_datetime` não explode; como mitigação adicional em D2, podemos manter o contrato estrito em ISO no prompt e, opcionalmente, aceitar `DD/MM/YYYY` no parser defensivo se desejado no slice 001 (documentado no contrato do slice para manter comportamento previsível).
- [LLM2 ignora parcialmente a ordenação no `summary_text` em relatórios muito extensos] → mitigado por dois fatores: (a) a visão estruturada já entrega `exames_realizados` pré-ordenado, e (b) o card **Estrutura extraída** ao lado do **Sumário clínico** exibe a mesma lista ordenada de forma 100% determinística.
- [Aumento moderado de tokens na saída do LLM1] → `exames_realizados` tem campos curtos (`exam_name`, `result_value`, `exam_datetime_iso`, `evidence_spans`), mantendo-se bem abaixo dos limites de contexto/saída dos modelos configurados.
- [Testes existentes que validam prompts ou `Llm1CaseBase`] → como `exames_realizados` tem `default_factory=list`, payloads existentes de teste continuam válidos sem quebra; `normalize_schema_for_response_format` inclui automaticamente o novo campo no JSON Schema strict.

## Migration Plan

1. Aplicar `0002_activate_exam_date_prompts` no deploy (`python manage.py migrate`) — operação aditiva e reversível (versões anteriores permanecem no banco com `is_active=False`).
2. Deploy do código (schema LLM1, ordenação determinística, visão LLM2, `prompts_seed.py`, `presentation.py`).
3. Novos casos passam a extrair `exames_realizados` com datas e gerar `summary_text` + **Estrutura extraída** ordenados (mais recentes primeiro); casos antigos continuam renderizando normalmente via fallback.
4. Rollback: reverter código e reativar `v1` em `PromptTemplate` (nenhuma coluna/tabela removida ou alterada de forma destrutiva).

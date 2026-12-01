# Proposal

## Why

O resumo clínico gerado pelo LLM2 (`Case.summary_text`) e a seção **Exames** do card **Estrutura extraída** exibidos ao médico hoje não listam os exames com suas respectivas datas nem os ordenam dos mais recentes para os mais antigos. Na triagem de Hemodinâmica, a atualidade dos resultados (laboratoriais seriados e exames de imagem/laudos) é crítica para a decisão médica: sem data visível e sem ordenação cronológica decrescente, o médico precisa abrir o texto bruto ou o PDF original para verificar qual exame é mais recente.

Verificação prévia no código e nos prompts (`apps/llm/prompts_seed.py`, `apps/pipeline/schemas/base.py`, `apps/pipeline/llm2_service.py`, `apps/cases/presentation.py`) confirmou que:
- Os prompts do LLM1 e do LLM2 não pedem data por exame nem ordenação dos mais recentes primeiro;
- `Llm1Exames` comporta apenas 7 chaves numéricas singulares voltadas aos thresholds da policy (`platelets`, `inr`, `hemoglobin`, `creatinine`, `glucose`, `potassium`, `systolic_blood_pressure`), sem campo de data e sem suporte a múltiplos resultados seriados ou outros exames;
- A seção **Exames** em `build_structure_sections` exibe apenas essas 7 chaves em ordem fixa de dicionário, sem data.

## What Changes

- **Schema LLM1 aditivo (`exames_realizados`):** adicionar `Llm1TrackedExam(Llm1ClinicalClaim)` e a lista `exames_realizados: list[Llm1TrackedExam]` em `Llm1CaseBase` (`exam_name`, `result_value`, `exam_datetime_iso`, `status`, `evidence_spans`), preservando `exames: Llm1Exames` intacto para a policy determinística.
- **Ordenação determinística e filtro defensivo (módulo puro):** criar helper puro em `apps/cases/exam_ordering.py` (reusado pelo pipeline e pela apresentação, sem ciclo de dependência) para:
  - filtrar entradas que indiquem ausência de exame (`"sem exame"`, `"não realizado"`, `"não consta"`, `"ausente"`, `"sem laudo"`, `"sem resultado"`);
  - ordenar exames de forma determinística **mais recentes primeiro** por `exam_datetime_iso` (datas válidas em ordem decrescente; exames sem data ou com data inválida ao final, preservando ordem relativa);
  - formatar datas ISO para pt-BR (`DD/MM/AAAA` ou `DD/MM/AAAA HH:MM`) de forma tolerante a falhas.
- **Visão estruturada ordenada para o LLM2:** `_build_structured_view` (`apps/pipeline/llm2_service.py`) passa a entregar `exames_realizados` já filtrado e ordenado (mais recentes primeiro) ao LLM2; `_count_payload` (`apps/pipeline/llm1_service.py`) registra a contagem enxuta de `exames_realizados`.
- **Prompts versionados (LLM1 e LLM2):** atualizar `apps/llm/prompts_seed.py` para instruir:
  - LLM1: extrair todos os exames efetivamente realizados em `exames_realizados` com `exam_datetime_iso` sempre que houver data no laudo, proibindo entradas de ausência;
  - LLM2: listar os exames realizados com suas respectivas datas (`DD/MM/AAAA` ou `DD/MM/AAAA HH:MM`) no `summary_text`, ordenados dos mais recentes para os mais antigos (preservando a ordem fornecida em `exames_realizados`), indicando quando não houver data no laudo e sem inventar datas.
  - Ativar a nova versão dos `PromptTemplate` em bancos já populados via migration de dados aditiva em `apps/llm/migrations/`.
- **Exibição ordenada ao médico e ao auditor:** atualizar `apps/cases/presentation.py` (`build_structure_sections`) para renderizar na seção **Exames** a lista `exames_realizados` filtrada e ordenada (mais recentes primeiro) com data formatada (`(data: DD/MM/AAAA)`) ou `(sem data no laudo)`, mantendo fallback retrocompatível para `structured["exames"]` em casos históricos. Por compartilhamento de `build_structure_sections`, detalhe médico e painel de auditoria mantêm paridade automática.

## Capabilities

### New Capabilities

(nenhuma — a mudança estende capacidades existentes)

### Modified Capabilities

- `llm-pipeline`: extração estruturada de `exames_realizados` com `exam_datetime_iso` e `evidence_spans` no LLM1; visão estruturada enviada ao LLM2 com `exames_realizados` filtrado e ordenado dos mais recentes para os mais antigos; prompts versionados (LLM1 e LLM2) exigindo listagem datada e ordenada (mais recentes primeiro) no `summary_text`.
- `doctor-decision`: seção **Exames** da **Estrutura extraída** exibe exames realizados ordenados dos mais recentes para os mais antigos com data formatada (`DD/MM/AAAA` / `DD/MM/AAAA HH:MM`) ou indicação de ausência de data, descartando entradas de ausência de exame e mantendo fallback retrocompatível para casos históricos (com paridade automática no painel de auditoria via `build_structure_sections`).

## Impact

- **Código:** `apps/cases/exam_ordering.py` (novo), `apps/pipeline/schemas/base.py`, `apps/pipeline/schemas/__init__.py`, `apps/pipeline/llm1_service.py`, `apps/pipeline/llm2_service.py`, `apps/llm/prompts_seed.py`, `apps/llm/migrations/0002_activate_exam_date_prompts.py` (novo), `apps/cases/presentation.py`, e respectivas suítes de testes em `apps/cases/tests/`, `apps/pipeline/tests/`, `apps/llm/tests/`, `apps/doctor/tests/` e `apps/dashboard/tests/`.
- **Premissa operacional:** o HMD opera com anonimização determinística (`ANONYMIZATION_USE_NER = False`, sem planos de reativação do módulo NER); apenas a data de nascimento é tokenizada (`<DATA_1>`), de modo que datas clínicas de exames permanecem legíveis no `anonymized_text`.
- **Sem impacto:** policy determinística (`apps/pipeline/policy.py`), FSM/estados, barreira de anonimização/re-identificação, minimização de `CLEANED` (`apps/cases/closure.py`), templates HTML (o card "Estrutura extraída" e o "Sumário clínico" já renderizam `sections` e `summary_lines` sem mudança estrutural), migrações destrutivas (nenhuma) e backfill (nenhum — casos históricos usam fallback).

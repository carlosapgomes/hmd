# Spec Delta

## ADDED Requirements

### Requirement: Extração estruturada de exames realizados com datas no LLM1

A LLM1 SHALL suportar em `Llm1CaseBase` a lista aditiva `exames_realizados` para exames efetivamente realizados (inclusive seriados ou fora das 7 chaves de `exames`, intactas para a policy). Cada item SHALL ter `exam_name`, `result_value`, `exam_datetime_iso` opcional, `status` tri-state e `evidence_spans` obrigatório quando informado. Os prompts LLM1 SHALL exigir `exam_datetime_iso` quando houver data no laudo e proibir entradas de ausência.

#### Scenario: Exames seriados com datas são extraídos em exames_realizados sem alterar exames da policy

- **GIVEN** um relatório anonimizado contendo dois resultados de creatinina em datas distintas e um resultado de ecocardiograma com data
- **WHEN** a LLM1 produz a resposta validada pelo schema
- **THEN** `exames_realizados` registra cada exame com `exam_name`, `result_value`, `exam_datetime_iso` e `evidence_spans`, mantendo `exames` compatível com a policy determinística

#### Scenario: Exame sem data no laudo é aceito com exam_datetime_iso nulo

- **GIVEN** um exame descrito no relatório sem data associada
- **WHEN** o artefato LLM1 é validado contra o schema
- **THEN** o item é aceito com `exam_datetime_iso=None` e `evidence_spans` preenchido, sem inventar data

#### Scenario: Exame informado sem evidence_spans é rejeitado pelo schema

- **GIVEN** um item de `exames_realizados` com `status="confirmado"` e `evidence_spans=[]`
- **WHEN** o artefato LLM1 é validado contra o schema
- **THEN** a validação falha no schema strict (acionando o regime padrão de retry corretivo / fail-closed)

#### Scenario: Artefato histórico sem exames_realizados permanece válido

- **GIVEN** um payload compatível com a versão anterior de `Llm1CaseBase` sem a chave `exames_realizados`
- **WHEN** o payload é validado
- **THEN** `exames_realizados` assume lista vazia por padrão, preservando retrocompatibilidade

### Requirement: Ordenação determinística e filtragem de exames na visão enviada ao LLM2

Antes de enviar a visão estruturada ao LLM2 (`_build_structured_view`), o pipeline SHALL descartar de `exames_realizados` itens com `status="nao_informado"` ou `result_value` indicando ausência de exame e SHALL ordenar os exames restantes deterministicamente **com os mais recentes primeiro** por `exam_datetime_iso` (datas válidas em ordem decrescente; sem data ou data inválida ao final, preservando ordem relativa), sem mutar `Case.structured_data` persistido.

#### Scenario: Exames são ordenados do mais recente para o mais antigo na visão do LLM2

- **GIVEN** `Case.structured_data` contendo `exames_realizados` com datas `2026-11-10`, `2026-11-28`, `2026-11-20` e um exame sem data
- **WHEN** a visão estruturada do LLM2 é montada
- **THEN** a visão entregue ao LLM2 contém `exames_realizados` na ordem `2026-11-28`, `2026-11-20`, `2026-11-10` e, por último, o exame sem data, mantendo o artefato persistido intacto

#### Scenario: Entradas de ausência de exame são descartadas defensivamente antes do LLM2

- **GIVEN** `exames_realizados` contendo um exame válido e outro com `result_value="Não realizado"`
- **WHEN** a visão estruturada do LLM2 é montada
- **THEN** apenas o exame válido permanece na lista enviada ao LLM2

#### Scenario: Empate de datas preserva a ordem relativa e data inválida vai para o fim

- **GIVEN** dois exames na mesma data `2026-11-28` e um terceiro com `exam_datetime_iso="data inválida"`
- **WHEN** a ordenação determinística executa
- **THEN** os dois exames de `2026-11-28` permanecem na ordem relativa original e o item com data inválida vai para o fim sem lançar exceção

### Requirement: Sumário do LLM2 lista exames com datas ordenados dos mais recentes primeiro

Os prompts versionados do LLM2 SHALL instruir o modelo a listar, no `summary_text`, os exames realizados com suas respectivas datas em padrão brasileiro (`DD/MM/AAAA`, ou `DD/MM/AAAA HH:MM` com hora), **ordenados dos mais recentes para os mais antigos** conforme `exames_realizados`, indicando ausência de data quando não informada e nunca inventando ou omitindo datas disponíveis. A ativação da nova versão em bancos populados SHALL preservar versões anteriores e a garantia de 1 ativo por nome.

#### Scenario: Prompts seed e ativação versionada refletem a regra de exames com datas ordenados

- **GIVEN** um banco já populado com versões v1 ativas dos prompts do pipeline
- **WHEN** a migration de ativação dos prompts é aplicada
- **THEN** as versões anteriores são preservadas com `is_active=False` e novas versões ativas passam a conter as instruções de extração de datas (LLM1) e de listagem ordenada dos mais recentes primeiro no `summary_text` (LLM2)

#### Scenario: Banco vazio antes do seed não sofre duplicação

- **GIVEN** um banco sem registros em `PromptTemplate`
- **WHEN** a migration é aplicada seguida de `seed_prompts`
- **THEN** cada prompt nasce diretamente na v1 ativa com o conteúdo atualizado, sem violar a constraint única de ativo por nome

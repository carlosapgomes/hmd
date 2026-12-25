# Spec Delta

## MODIFIED Requirements

### Requirement: Cliente OpenRouter com erros tipados

O sistema SHALL chamar LLMs pelo provedor configurado em `LLM_PROVIDER` (`openrouter` default ou `gemini`), mantendo total retrocompatibilidade quando `LLM_PROVIDER=openrouter`. Em `openrouter`, usa o endpoint OpenAI-compatible (SDK OpenAI) com `OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL`, `LLM1_MODEL`, `LLM2_MODEL` e timeout configurável. Em `gemini`, usa o SDK oficial `google-genai` com `GEMINI_API_KEY_FILE` (precedência sobre `GEMINI_API_KEY` e fallback `GOOGLE_API_KEY`, fail-closed), `LLM1_MODEL`/`LLM2_MODEL` com fallback opcional para `GEMINI_MODEL`, `GEMINI_SERVICE_TIER` (`""`, `"standard"` ou `"flex"`), `GEMINI_THINKING_LEVEL` opcional (validado fail-closed em produção; nunca hardcoded), `GEMINI_STANDARD_TIMEOUT_SECONDS` (default `120`), `GEMINI_FLEX_TIMEOUT_SECONDS` (default `420`), `GEMINI_FLEX_SLA_SECONDS` (default `900`) e `GEMINI_FLEX_FALLBACK_TO_STANDARD` (default `true`), com timeouts enviados em milissegundos. O cliente Gemini SHALL permitir troca dinâmica de `service_tier` e `timeout_seconds` preservando credencial e `thinking_level`. Em produção, o boot SHALL validar `retry > timeout` nos clusters da fila e `CASE_LOCK_LEASE_SECONDS_LLM > GEMINI_FLEX_TIMEOUT_SECONDS` quando `GEMINI_SERVICE_TIER="flex"`. Em ambos os provedores, structured output SHALL usar JSON Schema compatível (no Gemini via `response_mime_type="application/json"` e `response_json_schema`). Falhas de rede/autenticação/limite/timeout/servidor SHALL ser erros tipados internamente, distinguindo falhas transitórias (`429`, `5xx`, timeout, rede) de permanentes (`4xx` definitivos e configuração/resposta inválida) com código HTTP opcional quando disponível. Um comando de diagnóstico manual SHALL validar conectividade/autenticação com uma chamada mínima por modelo configurado, reportando o provedor ativo (fora do CI; sem custo relevante).

#### Scenario: Diagnóstico manual valida os modelos configurados

- **GIVEN** as variáveis de ambiente do OpenRouter configuradas
- **WHEN** o comando de diagnóstico é executado
- **THEN** ele reporta o provedor ativo (`openrouter`) e, por modelo (`LLM1_MODEL`, `LLM2_MODEL`), sucesso ou erro tipado (auth/rede/outro) sem depender do banco de casos

#### Scenario: Diagnóstico manual valida o provedor Gemini

- **GIVEN** `LLM_PROVIDER=gemini`, chave Gemini válida e `GEMINI_MODEL` configurado (sem `LLM1_MODEL`/`LLM2_MODEL` definidos)
- **WHEN** o comando de diagnóstico é executado
- **THEN** ele reporta `provider=gemini`, resolve ambos os estágios para `GEMINI_MODEL` e reporta sucesso ou erro tipado por estágio sem depender do banco de casos

#### Scenario: Erro de autenticação é tipado

- **GIVEN** uma credencial inválida configurada
- **WHEN** uma chamada é feita pelo cliente
- **THEN** o erro interno carrega o tipo `auth` (não transitório) e não um texto genérico, permitindo tratamento e log diferenciados

#### Scenario: Falha transitória é diferenciada de erro definitivo no Gemini

- **GIVEN** `LLM_PROVIDER=gemini`
- **WHEN** a API responde com status `429`, `503` ou ocorre timeout de rede
- **THEN** o erro interno é marcado como transitório com `status_code` quando disponível; para erro definitivo `400`, o erro interno NÃO é marcado como transitório

#### Scenario: Configuração inválida de provedor Gemini falha no boot de produção

- **GIVEN** ambiente de produção
- **WHEN** `LLM_PROVIDER` está fora de `{"openrouter", "gemini"}`, `GEMINI_SERVICE_TIER` está fora de `{"", "standard", "flex"}`, `GEMINI_THINKING_LEVEL` preenchido está fora de `{"minimal", "low", "medium", "high"}`, algum timeout/SLA Gemini é `<= 0`, `Q_CLUSTER` tem `retry <= timeout`, ou (com `GEMINI_SERVICE_TIER="flex"`) `CASE_LOCK_LEASE_SECONDS_LLM <= GEMINI_FLEX_TIMEOUT_SECONDS`
- **THEN** a inicialização falha fechado com `ImproperlyConfigured`

#### Scenario: Thinking level opcional não é enviado quando vazio

- **GIVEN** `LLM_PROVIDER=gemini` e `GEMINI_THINKING_LEVEL` vazio
- **WHEN** uma chamada é enviada ao provedor
- **THEN** nenhuma configuração de `thinking_config` é anexada à requisição

#### Scenario: Troca dinâmica de tier e timeout

- **GIVEN** um cliente Gemini configurado em `flex` com timeout `420s`
- **WHEN** o orquestrador solicita override para `standard` com timeout `120s`
- **THEN** o novo cliente usa `service_tier="standard"` e `http_options={"timeout": 120000}`, preservando credencial e `thinking_level`

### Requirement: Metadados técnicos de execução LLM

O sistema SHALL persistir no caso apenas metadados técnicos não-identificantes da execução LLM (`provider`, modelo efetivo e `service_tier` efetivo por estágio `llm1`/`llm2`, `flex_fallback_used` e estado técnico `flex_retry`), sem qualquer conteúdo clínico ou PHI. Esses metadados SHALL ser preservados quando o caso atinge `CLEANED`, mesmo com a minimização clínica habilitada (ADR-0010).

#### Scenario: Metadados técnicos gravados após LLM1 e LLM2

- **GIVEN** um caso processado com sucesso em `LLM_PROVIDER=gemini`
- **WHEN** LLM1 e LLM2 concluem
- **THEN** `Case.llm_execution_metadata` registra `provider="gemini"` e, para cada estágio concluído, o modelo efetivo e o `service_tier` efetivo, sem dados de paciente

#### Scenario: Metadados técnicos sobrevivem ao CLEANED

- **GIVEN** um caso com `llm_execution_metadata` preenchido e minimização de encerramento ativa
- **WHEN** o caso é encerrado em `CLEANED`
- **THEN** `llm_execution_metadata` permanece preservado no registro do caso

#### Scenario: Fallback registra indicador técnico

- **GIVEN** um caso iniciado em `flex` que promoveu para `standard` ao esgotar o SLA
- **WHEN** a análise conclui
- **THEN** `Case.llm_execution_metadata` registra `flex_fallback_used=true` e `service_tier="standard"` no estágio executado após a promoção

## ADDED Requirements

### Requirement: Retry não-bloqueante e fallback automático no tier Flex

Quando `LLM_PROVIDER=gemini` e `GEMINI_SERVICE_TIER="flex"`, o pipeline assíncrono SHALL gerenciar falhas transitórias sem bloquear o worker da fila com `sleep`: persistindo `flex_retry` (`started_at`, `attempts`, `standard_attempts`, `fallback_active`, `completed`) em `Case.llm_execution_metadata`, calculando orçamento dinâmico de timeout (`min(flex_timeout, max(30, remaining_sla))`) antes de `LLM1` e de `LLM2`, renovando a lease `worker_llm` entre etapas e reaproveitando o checkpoint FSM `LLM_SUMMARIZING` (não rechamar `LLM1` quando apenas `LLM2` falha). Dentro do SLA, falhas transitórias SHALL agendar retry único (`Schedule.ONCE`) no cluster `llm` com backoff `(60, 120, 240, 300)` segundos (limitado ao SLA restante), registrar `CASE_LLM_RETRY_SCHEDULED` e liberar worker e lease. Ao atingir ou exceder o SLA (ou `remaining_sla < 30s`), com fallback habilitado, o pipeline SHALL gravar `CASE_LLM_FALLBACK_STANDARD` e reexecutar imediatamente em `standard` na mesma passagem (máx. 2 passagens). Em `standard` pós-fallback, uma primeira falha transitória SHALL agendar 1 retry curto (`30s`) e a segunda SHALL transitar o caso para `FAILED`. Fora do modo `flex`, falhas transitórias SHALL manter o comportamento retrocompatível (`FAILED` imediato).

#### Scenario: Falha 503 em LLM1 dentro do SLA agenda retry sem bloquear

- **GIVEN** um caso em `LLM_EXTRACTING` no modo `flex` dentro do SLA
- **WHEN** `LLM1` falha com erro transitório (`503`)
- **THEN** o caso permanece em `LLM_EXTRACTING`, `flex_retry.attempts` é incrementado, o evento `CASE_LLM_RETRY_SCHEDULED` é gravado, um agendamento `Schedule.ONCE` é criado no cluster `llm` e o worker libera a lease sem `sleep`

#### Scenario: Falha 503 em LLM2 reaproveita checkpoint e não rechama LLM1

- **GIVEN** um caso que concluiu `LLM1` (já em `LLM_SUMMARIZING`) e falhou com `503` em `LLM2`
- **WHEN** o retry agendado executa
- **THEN** `LLM1` não é chamada novamente, `LLM2` executa sobre o artefato persistido e o caso conclui normalmente

#### Scenario: SLA excedido aciona fallback automático imediato para standard

- **GIVEN** um caso em modo `flex` cujo `started_at` já excedeu o SLA (ou cuja falha transitória ocorreria após o SLA) com `GEMINI_FLEX_FALLBACK_TO_STANDARD=true`
- **WHEN** o pipeline executa
- **THEN** o evento `CASE_LLM_FALLBACK_STANDARD` é gravado, o caso é executado em `standard` na mesma passagem, `flex_fallback_used=true` é persistido e o caso conclui sem agendar novo retry Flex

#### Scenario: Falha transitória após fallback permite exatamente 1 retry curto em standard

- **GIVEN** um caso já em `fallback_active=true` (`standard`)
- **WHEN** ocorre a primeira falha transitória em `standard`
- **THEN** é agendado 1 retry curto (`30s`) com `standard_attempts=1`; uma nova falha transitória após esse retry transita o caso para `FAILED`

#### Scenario: Erro permanente 400 falha imediatamente mesmo em modo Flex

- **GIVEN** um caso em modo `flex`
- **WHEN** a chamada retorna erro definitivo (`transient=false`, ex.: `400`)
- **THEN** nenhum retry ou fallback é agendado e o caso transita imediatamente para `FAILED`

#### Scenario: Modo standard/openrouter mantém comportamento legado

- **GIVEN** `LLM_PROVIDER=openrouter` ou `GEMINI_SERVICE_TIER=""`/`"standard"`
- **WHEN** ocorre uma falha transitória (`503`/timeout)
- **THEN** o caso transita imediatamente para `FAILED` sem agendamento de retry

### Requirement: Recuperação de casos presos no pipeline LLM

O sistema SHALL disponibilizar rotina e comando operacional (`recover_stale_llm_cases`) para re-enfileirar no cluster `llm` casos presos em `LLM_EXTRACTING` ou `LLM_SUMMARIZING` há mais tempo que `GEMINI_FLEX_TIMEOUT_SECONDS + 120s`, **somente** quando `manual_review_required=False`, sem lock ativo (`locked_until` nulo ou vencido) e sem agendamento pendente (`llm-flex-retry:*` ou `procedure-review-recovery:*`). Casos `CLEANED` ou retidos em divergência (`manual_review_required=True`) nunca SHALL ser re-enfileirados.

#### Scenario: Recovery re-enfileira apenas caso realmente preso sem retry pendente

- **GIVEN** um caso em `LLM_EXTRACTING` antigo com `manual_review_required=False`, sem lock ativo e sem `Schedule` pendente; outro caso igualmente antigo com `Schedule` pendente; e um terceiro retido com `manual_review_required=True`
- **WHEN** `recover_stale_llm_cases` executa
- **THEN** somente o primeiro caso é re-enfileirado no cluster `llm`

# Spec Delta

## MODIFIED Requirements

### Requirement: Cliente OpenRouter com erros tipados

O sistema SHALL chamar LLMs pelo provedor configurado em `LLM_PROVIDER` (`openrouter` default ou `gemini`), mantendo total retrocompatibilidade quando `LLM_PROVIDER=openrouter`. Em `openrouter`, usa o endpoint OpenAI-compatible (SDK OpenAI) com `OPENROUTER_API_KEY`, `OPENROUTER_BASE_URL`, `LLM1_MODEL`, `LLM2_MODEL` e timeout configurável. Em `gemini`, usa o SDK oficial `google-genai` em modo `standard` com `GEMINI_API_KEY_FILE` (precedência sobre `GEMINI_API_KEY` e fallback `GOOGLE_API_KEY`, fail-closed), `LLM1_MODEL`/`LLM2_MODEL` com fallback opcional para `GEMINI_MODEL`, `GEMINI_THINKING_LEVEL` opcional (validado fail-closed em produção; nunca hardcoded) e `GEMINI_STANDARD_TIMEOUT_SECONDS` (enviado em milissegundos). Em ambos os provedores, structured output SHALL usar JSON Schema compatível (no Gemini via `response_mime_type="application/json"` e `response_json_schema`). Falhas de rede/autenticação/limite/timeout/servidor SHALL ser erros tipados internamente, distinguindo falhas transitórias (`429`, `5xx`, timeout, rede) de permanentes (`4xx` definitivos e configuração/resposta inválida) com código HTTP opcional quando disponível. Um comando de diagnóstico manual SHALL validar conectividade/autenticação com uma chamada mínima por modelo configurado, reportando o provedor ativo (fora do CI; sem custo relevante).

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
- **WHEN** `LLM_PROVIDER` está fora de `{"openrouter", "gemini"}`, `GEMINI_THINKING_LEVEL` preenchido está fora de `{"minimal", "low", "medium", "high"}` ou `GEMINI_STANDARD_TIMEOUT_SECONDS <= 0`
- **THEN** a inicialização falha fechado com `ImproperlyConfigured`

#### Scenario: Thinking level opcional não é enviado quando vazio

- **GIVEN** `LLM_PROVIDER=gemini` e `GEMINI_THINKING_LEVEL` vazio
- **WHEN** uma chamada é enviada ao provedor
- **THEN** nenhuma configuração de `thinking_config` é anexada à requisição

## ADDED Requirements

### Requirement: Metadados técnicos de execução LLM

O sistema SHALL persistir no caso apenas metadados técnicos não-identificantes da execução LLM (`provider`, modelo efetivo e `service_tier` por estágio `llm1`/`llm2`), sem qualquer conteúdo clínico ou PHI. Esses metadados SHALL ser preservados quando o caso atinge `CLEANED`, mesmo com a minimização clínica habilitada (ADR-0010).

#### Scenario: Metadados técnicos gravados após LLM1 e LLM2

- **GIVEN** um caso processado com sucesso em `LLM_PROVIDER=gemini`
- **WHEN** LLM1 e LLM2 concluem
- **THEN** `Case.llm_execution_metadata` registra `provider="gemini"` e, para cada estágio concluído, o modelo efetivo e `service_tier="standard"`, sem dados de paciente

#### Scenario: Metadados técnicos sobrevivem ao CLEANED

- **GIVEN** um caso com `llm_execution_metadata` preenchido e minimização de encerramento ativa
- **WHEN** o caso é encerrado em `CLEANED`
- **THEN** `llm_execution_metadata` permanece preservado no registro do caso

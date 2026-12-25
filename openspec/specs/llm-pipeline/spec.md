# llm-pipeline Specification

## Purpose

Transformar o texto anonimizado do relatório em estrutura clínica por tipo de procedimento e recomendação consultiva determinística, via OpenRouter, com guardas anti-alucinação, reconciliação com revisão NIR e fail-closed — o estágio do caso entre a anonimização e a fila médica.

## Requirements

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

### Requirement: Extração estruturada por tipo com guardas anti-alucinação

A LLM1 SHALL extrair de `anonymized_text` um artefato estruturado validado por schema composto conforme o grupo declarado (anexando `AngioFavBlock` opcional em `angioplastia_membros`, `FiltroCavaBlock` em `filtro_veia_cava` e `PermicathBlock` em `implante_permicath`). O campo `procedimentos_solicitados` SHALL aceitar qualquer um dos 14 procedimentos catalogados (enquadrando arteriografias diagnósticas não-cerebrais em `art_perif`) ou `nao_catalogado` acompanhado de `procedimento_nao_catalogado_nome`. Guardas strict de JSON, `evidence_spans`, language guard pt-BR e máximo 1 retry corretivo fail-closed SHALL ser preservados.

#### Scenario: Extração feliz valida e persiste

- **GIVEN** um caso em processamento com texto anonimizado contendo o relatório padrão e um tipo declarado
- **WHEN** a LLM1 executa com resposta válida
- **THEN** o artefato validado é persistido no caso (apenas tokens — sem valores reais) e a trilha registra o evento com os nomes/versões dos prompts e os tipos declarados

#### Scenario: Resposta inválida esgota retry e falha fechado

- **GIVEN** uma resposta que viola o schema e um retry corretivo que também viola
- **WHEN** as guardas terminam
- **THEN** o caso transita para `FAILED` com motivo na trilha e nenhum artefato inválido é persistido

#### Scenario: Resposta em idioma errado é rejeitada

- **GIVEN** uma resposta válida em schema mas em inglês
- **WHEN** o language guard roda
- **THEN** a resposta é rejeitada e o fluxo de retry corretivo é acionado

#### Scenario: Extração identifica múltiplos procedimentos no mesmo grupo

- **GIVEN** um caso declarado no grupo `cardiologia` cujo texto solicita cateterismo cardíaco e angioplastia coronariana
- **WHEN** a LLM1 executa
- **THEN** ambos os procedimentos são extraídos em `procedimentos_solicitados` com `evidence_spans` válidos

#### Scenario: Extração identifica procedimento não catalogado com nome

- **GIVEN** um caso cujo texto solicita procedimento fora dos 14 catalogados (ex.: biópsia hepática)
- **WHEN** a LLM1 executa
- **THEN** retorna `nao_catalogado` e preenche `procedimento_nao_catalogado_nome` com `evidence_spans`

### Requirement: Recomendação consultiva determinística por procedimento

O sistema SHALL avaliar, para cada procedimento efetivo do caso, critérios clínicos determinísticos a partir do artefato extraído: thresholds da seção S1–S8 quando catalogado e requisitos gerais informativos sempre. O resultado global por procedimento SHALL ser `recomenda_aceitar`, `recomenda_recusar` ou `sem_recomendacao`. Procedimentos `nao_catalogado` e a linha «Sem recomendação» de um grupo SHALL produzir `sem_recomendacao`, mantendo a avaliação completa dos requisitos gerais informativos. A policy nunca bloqueia a decisão médica.

#### Scenario: Critério fora do threshold gera alerta

- **GIVEN** um procedimento `cat_cardiaco` com plaquetas extraídas abaixo de 100.000 (status confirmado)
- **WHEN** a policy avalia
- **THEN** o critério de plaquetas resulta em `alerta` com motivo e a recomendação global do procedimento lista esse motivo

#### Scenario: Informação ausente é sinalizada, não inventada

- **GIVEN** um procedimento sem INR extraído
- **WHEN** a policy avalia
- **THEN** o critério INR resulta em `nao_informado` (distinto de ok/alerta) e a recomendação registra a ausência

#### Scenario: Todos os critérios ok recomenda aceitar

- **GIVEN** um procedimento com todos os critérios dentro dos thresholds e requisitos gerais ok
- **WHEN** a policy avalia
- **THEN** a recomendação global é `recomenda_aceitar` sem motivos de recusa

#### Scenario: Procedimento não catalogado recebe sem_recomendacao com alertas gerais

- **GIVEN** um procedimento `nao_catalogado` com uso de anticoagulante identificado
- **WHEN** a policy avalia
- **THEN** a recomendação global é `sem_recomendacao` (nunca `recomenda_aceitar`) e o requisito geral de anticoagulante é emitido como alerta informativo

#### Scenario: Critério fora do threshold gera alerta em procedimento catalogado

- **GIVEN** um procedimento `cat_cardiaco` com plaquetas abaixo de 100.000
- **WHEN** a policy avalia
- **THEN** o critério de plaquetas gera `alerta` e a recomendação global é `recomenda_recusar`

#### Scenario: Linha Sem recomendação de grupo recebe sem_recomendacao

- **GIVEN** caso cujo desfecho em `neurointervencao` abriu a linha «Sem recomendação», com jejum não informado no artefato
- **WHEN** a policy avalia
- **THEN** a linha produz `sem_recomendacao` e mantém os requisitos gerais informativos do caso, sem critério de seção S1–S8

### Requirement: Prior-case com fallback por nome e nascimento

O sistema SHALL localizar contexto de decisões anteriores por procedimento usando a identidade de `case-reappearance`: nome normalizado e regulação ou CNS válido iguais, ou confirmação NIR vigente de candidato fraco/conflitante. O lookup SHALL excluir o próprio caso e decisões futuras, usar janela única configurável de 15 dias após a decisão e produzir data, desfecho, motivo anonimizado e contagem de negativas. Origens SHALL ser `occurrence_number`, `patient_cns`, `nir_confirmed` ou `none` no evento sem match. Nascimento deixa de ser necessário no modo novo. Feature desligada SHALL preservar lookup legado de regulação 7 dias e nome+nascimento 15 dias, com suas settings depreciadas; feature ligada usa só a janela nova.

#### Scenario: Match por número de ocorrência dentro da janela
- **GIVEN** caso prévio decidido há 3 dias com nome e número de ocorrência iguais
- **WHEN** lookup executa para o mesmo procedimento
- **THEN** resumo do prévio é retornado com origem `occurrence_number` e evento auditável

#### Scenario: Fallback por nome+nascimento dentro de 15 dias
- **GIVEN** caso prévio decidido há 10 dias com regulação diferente, nome e CNS válidos iguais, sem nascimento
- **WHEN** lookup executa
- **THEN** resumo é retornado com origem `patient_cns` e evento correspondente, sem depender de nascimento

#### Scenario: Sem prévio fora das janelas
- **GIVEN** decisões médicas registradas há mais de 15 dias em relação à criação do novo
- **WHEN** lookup executa
- **THEN** nenhum prévio fora da janela é retornado, mesmo por regulação

#### Scenario: Limites fechados e decisão futura
- **WHEN** decisões ocorreram exatamente na criação, exatamente 15 dias antes ou depois da criação do novo
- **THEN** os dois primeiros limites são elegíveis e a decisão futura é excluída

#### Scenario: Suspeita fraca não vira contexto factual
- **WHEN** só nome+origem coincide e o NIR ainda não respondeu ou marcou independente
- **THEN** caso suspeito não alimenta o contexto do LLM2 nem o card como prévio confirmado

#### Scenario: Negativa encerrada permanece consultiva
- **WHEN** caso CLEANED tem negativa dentro da janela e identidade válida para o novo pedido
- **THEN** decisão anterior e motivo informam o novo ciclo sem reaplicar negativa automaticamente, com motivo anonimizado antes de envio externo

#### Scenario: Confirmação usa código canônico
- **WHEN** candidato fraco ou conflitante é confirmado pelo NIR em revisão vigente
- **THEN** contexto tem origem `nir_confirmed`, com confirmação correlacionada e sem identificadores no evento

#### Scenario: Rollout desligado preserva lookup legado
- **WHEN** feature está desligada e há decisão por regulação há 10 dias sem nascimento
- **THEN** janela legada de 7 dias não retorna match; habilitando feature, mesmo nome e regulação podem casar na janela única de 15 dias

#### Scenario: Contexto anterior coexiste com fila ativa
- **WHEN** existe negativa histórica elegível e candidato ativo válido para o novo
- **THEN** negativa pode informar o contexto e resolução de fila ocorre independentemente, sem consumir exclusividade de vínculo operacional

#### Scenario: Confirmação posterior à sumarização
- **WHEN** NIR confirma vínculo com negativa depois da sumarização do novo
- **THEN** card médico mostra o contexto confirmado e distingue sua inclusão posterior, sem afirmar que o LLM2 já o considerou nem alterar decisão médica registrada

### Requirement: Sumarização com policy determinística prevalecendo

A LLM2 SHALL produzir o sumário clínico (incluindo resultados de exames encontrados) e a sugestão por procedimento (`aceitar`, `recusar` ou `sem_recomendacao`), recebendo apenas conteúdo anonimizado. Quando a policy retornar `recomenda_recusar`, prevalece `recusar`; quando a policy retornar `sem_recomendacao`, a sugestão persistida SHALL ser `sem_recomendacao`. Sugestão `sem_recomendacao` do LLM para procedimento cuja policy não a emitiu SHALL ser rejeitada. Justificativa livre de confirmação não é enviada ao LLM.

#### Scenario: Policy de recusa prevalece sobre sugestão do LLM
- **GIVEN** um procedimento cuja policy recomenda recusar e uma resposta LLM2 sugerindo aceitar
- **WHEN** a reconciliação final aplica a precedência
- **THEN** a sugestão persistida para o procedimento é recusa, com os motivos da policy

#### Scenario: Sumário alimentado apenas por tokens
- **GIVEN** a chamada LLM2 de um caso
- **WHEN** o payload é montado
- **THEN** ele contém exclusivamente conteúdo anonimizado (varredura recursiva contra os mapas de pseudônimos do caso e dos casos prévios — nenhum valor real de paciente)

#### Scenario: Confirmação sem detecção específica ainda recebe análise
- **GIVEN** A confirmado e nova extração sem A na lista detectada
- **WHEN** a sumarização é executada
- **THEN** produz resumo e sugestão exatamente para A, usando dados comuns e ausências explícitas, sem inserir A ou evidências inventadas no artefato automático

#### Scenario: Texto livre da justificativa não é enviado ao LLM
- **GIVEN** confirmação com justificativa contendo dados identificadores ou instruções livres
- **WHEN** as chamadas LLM1 e LLM2 são montadas
- **THEN** a justificativa e identidade do autor não integram o payload externo; o contexto de confirmação é técnico e não fornece nova evidência clínica

#### Scenario: Confirmação não suaviza recusa da policy
- **GIVEN** procedimento confirmado com policy recomendando recusar
- **WHEN** LLM2 sugere aceitar
- **THEN** a sugestão persistida é recusa com os motivos da policy, mantendo a decisão final do médico livre

#### Scenario: Policy sem_recomendacao prevalece no LLM2

- **GIVEN** um caso com procedimento `nao_catalogado` cuja policy retornou `sem_recomendacao`
- **WHEN** a LLM2 conclui a sumarização
- **THEN** o sumário apresenta os achados e exames do relatório e a sugestão persistida é `sem_recomendacao`

#### Scenario: Sem recomendação do LLM sem policy correspondente é rejeitada

- **GIVEN** procedimento catalogado cuja policy recomenda aceitar e resposta LLM2 sugerindo `sem_recomendacao`
- **WHEN** a resposta é validada
- **THEN** ela é tratada como resposta inválida (retry corretivo único e, esgotado, falha tipada), nunca persistida como sugestão do procedimento

#### Scenario: Contexto técnico de confirmação de grupo nomeia o grupo

- **GIVEN** caso cuja confirmação vigente é de grupo e cujo desfecho foi «Sem recomendação»
- **WHEN** a chamada LLM2 é montada
- **THEN** o contexto técnico cita o grupo confirmado e a ausência de exame do grupo na nova extração, sem nomear procedimento confirmado que o NIR não escolheu e sem justificativa ou autor

### Requirement: Processamento assíncrono no cluster llm

Ao entrar em `LLM_EXTRACTING`, o caso SHALL ter o pipeline enfileirado no cluster `llm`. Nos novos envios, pedido de reprocessamento após confirmação SHALL executar novamente extração, reconciliação, policy, prior-case e sumarização, sob exclusividade de mutação e após commit, sem reextrair PDF. A task SHALL registrar etapas e ser idempotente quanto aos efeitos concluídos; retomada histórica em `LLM_SUMMARIZING` continua sem refazer LLM1. O caso SHALL chegar a `AWAITING_DOCTOR` apenas com extração válida, resumo não vazio e análise completa do conjunto efetivo (recomendação e sugestão podendo ser `recomenda_aceitar`, `recomenda_recusar` ou `sem_recomendacao`), sem retenção pendente. Falha em etapa leva a `FAILED` com motivo auditável, nunca a encaminhamento do relatório puro.

#### Scenario: Pipeline completo leva à fila médica
- **GIVEN** um caso que entra em `LLM_EXTRACTING` com texto anonimizado e sem divergência
- **WHEN** a task executa
- **THEN** o caso atravessa `LLM_SUMMARIZING` e chega a `AWAITING_DOCTOR` com artefatos persistidos e eventos das etapas

#### Scenario: Retomada pós-bypass não refaz a extração
- **GIVEN** caso histórico em `LLM_SUMMARIZING` após liberação de divergência
- **WHEN** a task executa
- **THEN** apenas policy/prior-case/sumarização rodam, reaproveitando a extração persistida, e o caso chega a `AWAITING_DOCTOR`

#### Scenario: Reexecução é no-op
- **GIVEN** um caso já em `AWAITING_DOCTOR`
- **WHEN** a task executa novamente
- **THEN** nada muda e nenhum evento é gravado

#### Scenario: Confirmação refaz LLM1 mesmo mantendo o exame
- **GIVEN** caso novo cuja declaração A foi ratificada pelo NIR
- **WHEN** o pedido de reprocessamento é executado
- **THEN** há nova chamada LLM1 com perfil A, nova policy/prior-case e LLM2 para A, sem chamar extrator PDF ou reutilizar resultados derivados anteriores

#### Scenario: Troca usa perfil e seção clínica do confirmado
- **GIVEN** caso inicialmente declarado A e confirmado como C
- **WHEN** o pipeline reprocessa
- **THEN** extração, critérios da seção, prior-case e sugestão correspondem a C, sem conservar análise residual de A

#### Scenario: Ausência de artefatos impede encaminhamento
- **GIVEN** caso novo sem extração válida, resumo vazio ou só de espaços, policy incompleta ou sugestões que não cobrem exatamente o confirmado
- **WHEN** tenta concluir o processamento
- **THEN** não emite chegada à fila médica, não aceita resultados antigos como substitutos e registra a falha

#### Scenario: Sem recomendação é análise completa
- **GIVEN** caso novo cujo conjunto efetivo é `nao_catalogado`, com extração válida, resumo não vazio e policy, sugestão por procedimento e agregado todos em `sem_recomendacao`
- **WHEN** o pipeline tenta concluir a sumarização
- **THEN** o caso chega a `AWAITING_DOCTOR` sem evento de falha, e `sem_recomendacao` não é tratado como análise ausente nem convertido em `recomenda_aceitar`

#### Scenario: Sem recomendação só vale quando a policy o emite
- **GIVEN** caso novo cujo procedimento catalogado tem policy `recomenda_aceitar` e sugestão persistida `sem_recomendacao`, ou cujo procedimento tem policy `sem_recomendacao` e sugestão `aceitar`
- **WHEN** o pipeline tenta concluir a sumarização
- **THEN** a conclusão é recusada com motivo auditável e o caso não chega à fila médica

#### Scenario: Agregado divergente continua recusado
- **GIVEN** caso novo com um procedimento com sugestão `recusar` e agregado `aceitar`, ou com procedimento em `sem_recomendacao` e agregado `recusar` sem nenhum procedimento recusado, ou com todos os procedimentos decididos entre `aceitar` e um agregado `sem_recomendacao`
- **WHEN** o pipeline tenta concluir a sumarização
- **THEN** a conclusão é recusada com motivo auditável e o caso não chega à fila médica

#### Scenario: Erro de LLM nunca encaminha relatório puro
- **GIVEN** caso confirmado em reprocessamento
- **WHEN** uma chamada falha ou esgota suas guardas
- **THEN** o caso fica `FAILED`, visível como falha, sem fila médica nem fallback de aprovação/encaminhamento sem análise

#### Scenario: Encerramento durante processamento não ressuscita caso
- **GIVEN** chamada LLM em voo
- **WHEN** o caso é encerrado administrativamente antes da resposta, inclusive com dados minimizados
- **THEN** o estado encerrado é verificado antes de qualquer invalidação/falha: a resposta não restaura dados, não encaminha e não grava eventos de confirmação invalidada ou FAILED por causa dos campos removidos

### Requirement: Integridade de fonte e anonimização no reprocessamento

O worker SHALL verificar fonte, texto anonimizado e mapa contra o snapshot antes de envio ou persistência. Inconsistência ou ausência SHALL invalidar a confirmação e causar FAILED operacional sem novo dispatch ou encaminhamento. Revisão/declaração alterada só permite fallback com integridade preservada. Caso já encerrado SHALL abortar antes de invalidar ou falhar.

#### Scenario: Fonte alterada impede dispatch mesmo sem divergência clínica
- **GIVEN** confirmação persistida e fonte principal alterada ou indisponível
- **WHEN** o worker tenta reprocessar, mesmo que a detecção anterior coincida com o declarado
- **THEN** registra invalidação sem duplicação equivalente, permanece fora da fila médica e termina FAILED operacional sem nova chamada externa nem reextração/anonimização silenciosa

#### Scenario: Texto anonimizado ou mapa alterado falha fechado
- **GIVEN** fonte principal inalterada, mas texto anonimizado ausente ou divergente, ou mapa de pseudônimos divergente
- **WHEN** o worker valida a confirmação
- **THEN** a confirmação não autoriza processamento, a invalidação é auditada e o caso vai a FAILED sem novo envio externo

#### Scenario: Alteração durante chamada em voo não autoriza etapa seguinte
- **GIVEN** uma chamada LLM iniciada com snapshot válido
- **WHEN** a fonte, o texto anonimizado ou o mapa muda antes da persistência
- **THEN** seu resultado não é persistido nem inicia outra chamada, e o caso vai a FAILED operacional; caso já encerrado permanece encerrado sem ressurgir

#### Scenario: Payload de autoridade inválido não vira confirmação implícita
- **GIVEN** registro de confirmação com versão, ator ou seleção inválidos
- **WHEN** o worker avalia sua autoridade
- **THEN** registra a invalidação e falha operacionalmente sem dispatch, em vez de inferir consentimento ou usar confirmação antiga

### Requirement: Recuperação observável de falha de enqueue após confirmação

Falha ao enfileirar reprocessamento após confirmação commitada SHALL preservar a confirmação e programar tentativa automática. O usuário SHALL ser informado se a recuperação foi programada ou depende de suporte. Falha de recuperação também SHALL ser observável. Nenhuma dessas falhas SHALL encaminhar o caso ao médico nem criar botão NIR de retry ou repetição infinita de análise.

#### Scenario: Falha de enqueue preserva confirmação e agenda recuperação
- **GIVEN** confirmação persistida e dispatch indisponível
- **WHEN** falha o enqueue
- **THEN** a confirmação e declaração permanecem, a recuperação e sua auditoria são persistidas em transação posterior ao commit da confirmação e a resposta redireciona com HTTP 302 e aviso de confirmação registrada/recuperação programada, sem mensagem de processamento concluído

#### Scenario: Falha dupla orienta suporte sem sucesso falso
- **GIVEN** falha de enqueue
- **WHEN** também falha a programação da recuperação
- **THEN** o caso não é encaminhado, a confirmação continua durável e o detalhe de erro HTTP 503 informa processamento pendente de suporte sem formulário de repetição nem dados clínicos; a falha de programação é auditada antes da resposta, sem sucesso falso

#### Scenario: Falha da transação de recovery e auditoria não reverte confirmação
- **GIVEN** falha de dispatch após confirmação commitada
- **WHEN** também falha a transação que persistiria recuperação e auditoria
- **THEN** a confirmação permanece, nenhum Schedule dessa transação é anunciado como persistido, um log técnico sanitizado registra a falha e a resposta HTTP 503 orienta suporte sem alegar auditoria gravada

#### Scenario: Recuperação executa pipeline, não PDF
- **GIVEN** recuperação pendente de um caso confirmado e ainda elegível ao processamento
- **WHEN** a tentativa programada é consumida
- **THEN** executa no cluster LLM sem extração PDF, respeita exclusividade e confirmação vigente e não duplica efeitos concluídos

#### Scenario: Job atrasado não recria trabalho concluído
- **GIVEN** recuperação que chega após conclusão, encerramento ou mudança de revisão
- **WHEN** o job é executado
- **THEN** não restaura declaração antiga, não reaplica confirmação inválida nem duplica encaminhamento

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

### Requirement: Reconciliação por procedimento declarado (fluxo legado)

Casos sem `declared_group` SHALL preservar a reconciliação por procedimento declarado: coincidência entre declarado e detectado prossegue; divergência retém o caso em `LLM_EXTRACTING` com `procedure_divergence`; a liberação pelo contrato anterior avança com o conjunto declarado; confirmação humana vigente dirige a análise sem nova retenção; confirmação inválida é invalidada de forma auditada e, havendo divergência, volta a exigir revisão do NIR.

#### Scenario: Declaração e detecção coincidem
- **GIVEN** um caso com `art_perif` declarado e detectado na extração
- **WHEN** a reconciliação executa
- **THEN** a row do procedimento fica `detected` e o pipeline prossegue sem retenção

#### Scenario: Divergência retém o caso para o NIR
- **GIVEN** um caso com `art_perif` declarado e `nefrostomia` detectado (não declarado), sem confirmação válida
- **WHEN** a reconciliação executa
- **THEN** o caso permanece em `LLM_EXTRACTING` com flag de revisão e motivo de divergência na trilha, sem avançar

#### Scenario: Liberação da divergência avança com declarado
- **GIVEN** caso histórico sem o novo contrato e retido por divergência
- **WHEN** o NIR libera pelo contrato anterior
- **THEN** o caso avança para a sumarização com evento de bypass, mantendo o conjunto declarado, sem registrar confirmação humana nova

#### Scenario: Mesma detecção divergente não repete a revisão após confirmação
- **GIVEN** caso novo em que o NIR confirmou A e a fonte/revisão não mudaram
- **WHEN** a nova extração volta a detectar B ou nenhum procedimento
- **THEN** A dirige a análise, a diferença automática permanece auditada e nenhuma nova retenção é criada apenas por essa divergência

#### Scenario: Confirmação inválida não dispensa o gate
- **GIVEN** confirmação cuja revisão ou declaração não corresponde mais ao caso, mantendo fonte, texto anonimizado e mapa íntegros
- **WHEN** o pipeline reconcilia
- **THEN** a confirmação é invalidada de forma auditável e, havendo divergência, a revisão NIR volta a ser exigida em vez de aplicar autoridade antiga; sem divergência, a análise automática pode prosseguir

### Requirement: Resolução por grupo na entrada de grupos com gate

Casos com `declared_group` SHALL ter a detecção separada em exames catalogados dentro do grupo, catalogados fora e `nao_catalogado`. Em grupos que não sejam o catch-all, o pipeline SHALL recomendar quando toda a detecção está dentro do grupo e reter em `LLM_EXTRACTING` com `procedure_divergence` diante de detecção fora do grupo (incluído `nao_catalogado`), detecção mista ou nenhuma detecção.

#### Scenario: Múltiplos procedimentos dentro do grupo passam sem divergência

- **GIVEN** um caso declarado como `cardiologia` com `cat_cardiaco` e `angio_coronariana` detectados
- **WHEN** a reconciliação executa
- **THEN** ambos os procedimentos são gravados como efetivos e o pipeline avança sem retenção

#### Scenario: Procedimento fora do grupo ou detecção vazia retém o caso

- **GIVEN** um caso declarado como `cardiologia` em que o LLM1 detecta `nefrostomia` ou lista vazia
- **WHEN** a reconciliação executa sem confirmação humana vigente
- **THEN** o caso permanece retido em `LLM_EXTRACTING` com `procedure_divergence`

#### Scenario: Detecção mista na entrada de grupo não catch-all retém o caso
- **GIVEN** um caso declarado como `neurointervencao` em que o LLM1 detecta `art_cerebral` (do grupo) e `cat_cardiaco` (de outro grupo)
- **WHEN** a reconciliação executa sem confirmação humana vigente
- **THEN** o caso permanece retido em `LLM_EXTRACTING` com `procedure_divergence`, sem recomendar a parte dentro do grupo antes da revisão do NIR

#### Scenario: Não catalogado em grupo não catch-all retém o caso
- **GIVEN** um caso declarado como `neurointervencao` em que o LLM1 detecta apenas `nao_catalogado` com nome extraído
- **WHEN** a reconciliação executa sem confirmação humana vigente
- **THEN** o caso permanece retido em `LLM_EXTRACTING` com `procedure_divergence` para o NIR decidir o grupo

### Requirement: Resolução por grupo na entrada de Radiointervenção (catch-all)

Em `radiointervencao`, o pipeline SHALL recomendar os exames catalogados do grupo (incluindo `nao_catalogado` como linha «Sem recomendação» com o nome extraído quando detectado em conjunto) e ignorar exames catalogados de fora, abrir «Sem recomendação» quando só há `nao_catalogado` ou nenhuma detecção, e reter com `procedure_divergence` apenas quando não há exame do grupo e há exame cadastrado de fora.

#### Scenario: Radiointervenção com exame do grupo recomenda e ignora o resto
- **GIVEN** um caso declarado como `radiointervencao` em que o LLM1 detecta `dren_biliar` e `cat_cardiaco`
- **WHEN** a reconciliação executa sem confirmação humana
- **THEN** `dren_biliar` é gravado como efetivo e recomendado, `cat_cardiaco` fica apenas como row detectada e não declarada, e o caso avança sem retenção

#### Scenario: Radiointervenção com exame do grupo e não catalogado mantém ambos
- **GIVEN** um caso declarado como `radiointervencao` em que o LLM1 detecta `dren_biliar`, `nao_catalogado` (com nome extraído) e `cat_cardiaco`
- **WHEN** a reconciliação executa sem confirmação humana
- **THEN** `dren_biliar` é recomendado, `nao_catalogado` é materializado como linha «Sem recomendação» usando o nome extraído (sem concatenar com `dren_biliar`), `cat_cardiaco` fica apenas como row detectada e não declarada, e o caso avança sem retenção

#### Scenario: Radiointervenção com apenas não catalogado processa sem recomendação
- **GIVEN** um caso declarado como `radiointervencao` em que o LLM1 detecta apenas `nao_catalogado` com nome extraído
- **WHEN** a reconciliação executa
- **THEN** o caso avança sem retenção com uma linha «Sem recomendação» cujo rótulo é o nome extraído

#### Scenario: Radiointervenção sem detecção processa sem recomendação
- **GIVEN** um caso declarado como `radiointervencao` em que o LLM1 não detecta nenhum procedimento
- **WHEN** a reconciliação executa
- **THEN** o caso avança sem retenção com uma linha «Sem recomendação» cujo rótulo é o rótulo do grupo

#### Scenario: Radiointervenção com exame cadastrado de fora retém o caso
- **GIVEN** um caso declarado como `radiointervencao` sem exame catalogado do grupo detectado, em que o LLM1 detecta `cat_cardiaco`, sozinho ou acompanhado de `nao_catalogado`
- **WHEN** a reconciliação executa sem confirmação humana vigente
- **THEN** o caso permanece retido em `LLM_EXTRACTING` com `procedure_divergence` para o NIR decidir o grupo

### Requirement: Resolução por grupo após confirmação do NIR

Após confirmação humana de grupo, a decisão do NIR SHALL ser final: o pipeline SHALL recomendar apenas os exames dentro do grupo confirmado (incluindo `nao_catalogado` com o nome extraído no caso de `radiointervencao` quando houver exame catalogado do grupo) e ignorar o resto, ou abrir «Sem recomendação» nesse grupo quando nada dentro for detectado. Nenhuma nova retenção ou rodada SHALL surgir da divergência, e `declared_group` SHALL mudar apenas pela confirmação do NIR, nunca pelo pipeline.

#### Scenario: Confirmação mantida sem detecção no grupo abre Sem recomendação no grupo confirmado
- **GIVEN** caso reprocessado após confirmação NIR de `neurointervencao` em que o LLM1 detecta lista vazia, `nao_catalogado` ou procedimento de outro grupo
- **WHEN** a reconciliação pós-confirmação executa
- **THEN** o caso permanece em `neurointervencao`, abre uma linha «Sem recomendação» (rótulo = nomes detectados, senão o rótulo do grupo) e avança para sumarização sem nova retenção

#### Scenario: Confirmação com detecção dentro e fora recomenda só o que está dentro
- **GIVEN** caso reprocessado após confirmação NIR de `cardiologia` em que o LLM1 detecta `cat_cardiaco` e `art_perif`
- **WHEN** a reconciliação pós-confirmação executa
- **THEN** `cat_cardiaco` é o único procedimento efetivo recomendado e `art_perif` fica como row detectada e não declarada, sem retenção

#### Scenario: Detecção de outro grupo após a confirmação não gera nova rodada
- **GIVEN** NIR confirmou o grupo G e a nova extração detecta dois exames catalogados de um mesmo outro grupo
- **WHEN** a reconciliação pós-confirmação executa
- **THEN** o caso abre «Sem recomendação» em G e nenhuma nova revisão do NIR é exigida

#### Scenario: Troca para o grupo da detecção recomenda normalmente
- **GIVEN** caso declarado em `neurointervencao` com `cat_cardiaco` detectado, que o NIR troca para `cardiologia`
- **WHEN** a nova extração detecta `cat_cardiaco`
- **THEN** a recomendação de `cat_cardiaco` é produzida normalmente em `cardiologia`, sem «Sem recomendação»

#### Scenario: Confirmação de grupo inválida devolve ao gate
- **GIVEN** confirmação de grupo cuja revisão ou declaração não corresponde mais ao caso, com integridade preservada
- **WHEN** o pipeline reconcilia e encontra divergência
- **THEN** a confirmação é invalidada de forma auditada e a revisão do NIR volta a ser exigida, sem aplicar autoridade antiga

#### Scenario: O pipeline nunca reatribui o grupo do caso
- **GIVEN** qualquer desfecho automático ou pós-confirmação, inclusive «Sem recomendação»
- **WHEN** o processamento do caso é concluído
- **THEN** `declared_group` é o grupo informado ou confirmado pelo NIR, sem escrita do pipeline nesse campo

### Requirement: Desfecho Sem recomendação dentro do grupo

Quando o desfecho do caso for «Sem recomendação» em um grupo, o pipeline SHALL criar uma única linha efetiva não catalogada, com rótulo derivado da detecção (nomes dos exames detectados; sem detecção, o rótulo do grupo), registrar evento de trilha com o gatilho (entrada em Radiointervenção ou confirmação sem exame no grupo) e as detecções, e preservar as detecções fora do grupo como rows detectadas e não declaradas. A linha SHALL gerar `sem_recomendacao` na policy e no LLM2.

#### Scenario: Rótulo com detecção fora do grupo
- **GIVEN** confirmação NIR de `neurointervencao` e nova extração detectando apenas `cat_cardiaco`
- **WHEN** a linha «Sem recomendação» é materializada
- **THEN** seu rótulo é "Cateterismo cardíaco" e a row de `cat_cardiaco` permanece detectada e não declarada

#### Scenario: Rótulo com múltiplas detecções
- **GIVEN** confirmação NIR de `neurointervencao` e nova extração detectando `cat_cardiaco` e `angio_coronariana`
- **WHEN** a linha «Sem recomendação» é materializada
- **THEN** seu rótulo lista os dois nomes na ordem do catálogo, unidos por " + ", sem exceder o limite do campo

#### Scenario: Rótulo sem detecção
- **GIVEN** confirmação NIR de `neurointervencao` e nova extração sem nenhum procedimento detectado
- **WHEN** a linha «Sem recomendação» é materializada
- **THEN** seu rótulo é "Neurointervenção"

#### Scenario: Trilha registra o gatilho
- **GIVEN** caso cujo desfecho foi «Sem recomendação», por entrada em Radiointervenção ou por confirmação em outro grupo
- **WHEN** o supervisor consulta a trilha
- **THEN** encontra o evento dedicado com o grupo, o gatilho e os tipos detectados, sem conteúdo clínico bruto nem justificativa do NIR

#### Scenario: Rows fora do grupo não viram decisão
- **GIVEN** caso com linha «Sem recomendação» e rows detectadas fora do grupo
- **WHEN** o médico abre a página de decisão
- **THEN** só a linha «Sem recomendação» é decidível; as rows extras não geram campos de decisão

# Spec Delta

## MODIFIED Requirements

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

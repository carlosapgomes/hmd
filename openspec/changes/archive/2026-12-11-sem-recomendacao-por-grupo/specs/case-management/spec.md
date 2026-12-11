# Spec Delta

## MODIFIED Requirements

### Requirement: Grupos de entrada NIR/SUREM

O sistema SHALL definir em código 7 grupos de entrada para o NIR: `cardiologia`, `angioplastia_membros`, `arteriografia`, `filtro_veia_cava`, `implante_permicath`, `neurointervencao` e `radiointervencao` (catch-all, incluindo `nao_catalogado`). `Case` SHALL armazenar `declared_group`, preservando `""` em casos históricos. O catch-all SHALL ser uma escolha do NIR — grupo sem gate de detecção — e o grupo do caso SHALL mudar apenas pela confirmação de divergência feita pelo NIR, nunca pelo processamento automático.

#### Scenario: Mapeamento fechado dos 7 grupos

- **GIVEN** o registro `PROCEDURE_GROUPS` carregado
- **WHEN** os 7 grupos são consultados
- **THEN** cada grupo retorna slug, rótulo legível, conjunto exato de procedimentos compatíveis e indicação se é o grupo catch-all (`radiointervencao`)

#### Scenario: Casos históricos preservam grupo vazio

- **GIVEN** um caso criado antes da implantação dos 7 grupos
- **WHEN** o caso é consultado
- **THEN** `declared_group` permanece vazio e seus procedimentos declarados legados são preservados

#### Scenario: Radiointervenção é o único catch-all e não tem gate de detecção

- **GIVEN** `radiointervencao` como único grupo marcado como catch-all
- **WHEN** um caso entra nesse grupo sem exame catalogado do grupo detectado (nenhuma detecção ou apenas `nao_catalogado`)
- **THEN** o caso processa sem retenção e sem recomendação, sem exigir confirmação do NIR

#### Scenario: O grupo do caso não é alterado pelo pipeline

- **GIVEN** caso em qualquer grupo, com desfecho «Sem recomendação» ou com detecções fora do grupo ignoradas
- **WHEN** o processamento automático ou pós-confirmação é concluído
- **THEN** `declared_group` permanece o grupo informado no envio ou confirmado pelo NIR, sem escrita do pipeline nesse campo

#### Scenario: Só a confirmação do NIR muda o grupo

- **GIVEN** caso retido por divergência em `neurointervencao`
- **WHEN** o NIR troca o grupo para `cardiologia` na confirmação
- **THEN** `declared_group` passa a ser `cardiologia` com evento de declaração e confirmação correlacionados

### Requirement: Roteamento médico muitos-para-muitos editável no Admin

O sistema SHALL persistir uma associação M:N editável no Django Admin entre tipos de procedimento e especialidades médicas (`angio`, `neuro`, `cardio`, `radio`), com seed inicial 1:1 (`angio_carotidas` em `neuro`; `flebografia` e `nao_catalogado` em `radio`). O Admin SHALL impedir remover a última especialidade de um procedimento, com fallback para `radio` em runtime. As especialidades de um grupo SHALL derivar, em runtime, da união das especialidades dos seus procedimentos catalogados no roteamento vigente (no catch-all, também as de `nao_catalogado`); a linha «Sem recomendação» de um caso com grupo SHALL usar essa derivação.

#### Scenario: Seed inicial de roteamento M:N

- **GIVEN** a migration de seed executada
- **WHEN** o roteamento é consultado
- **THEN** `angio_carotidas` aponta para `neuro`, `flebografia` e `nao_catalogado` apontam para `radio`, e os demais procedimentos mantêm suas especialidades originais

#### Scenario: Admin permite vincular múltiplas especialidades

- **GIVEN** um administrador editando o roteamento de `angio_carotidas` no Django Admin
- **WHEN** associa `neuro` e `angio` ao procedimento
- **THEN** ambas as especialidades ficam persistidas e passam a enxergar o procedimento na fila médica

#### Scenario: Admin impede procedimento sem especialidade

- **GIVEN** um administrador tentando remover a última especialidade associada a um procedimento
- **WHEN** submete a alteração
- **THEN** a operação é bloqueada com erro de validação explícito

#### Scenario: Especialidades do grupo derivam do roteamento vigente

- **GIVEN** um administrador que vinculou `angio_carotidas` a `neuro` e `angio` no roteamento
- **WHEN** a linha «Sem recomendação» de um caso em `neurointervencao` é roteada
- **THEN** médicos de `neuro` e de `angio` enxergam o caso na fila médica

#### Scenario: Grupo sem vínculo algum cai em radio

- **GIVEN** cenário defensivo em que nenhum procedimento catalogado de um grupo tem vínculo no roteamento
- **WHEN** a linha «Sem recomendação» de um caso desse grupo é roteada
- **THEN** o caso é roteado para `radio`, coerente com o fallback do roteamento

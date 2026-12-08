# Spec Delta

## MODIFIED Requirements

### Requirement: Catálogo de tipos de procedimento do HMD

O sistema SHALL definir em código os 14 tipos de procedimento catalogados (com seção clínica S1–S8 e indicação de suporte anestésico) e o tipo `nao_catalogado` (sem seção clínica pré-op e com suporte anestésico padrão). Arteriografias diagnósticas não-cerebrais enquadram-se em `art_perif` (S1). Novos tipos são adicionados exclusivamente por mudança de código, e `CaseProcedure` suporta `custom_label` opcional para identificar procedimentos `nao_catalogado`.

#### Scenario: Catálogo completo e consultável

- **GIVEN** o catálogo de perfis carregado
- **WHEN** os 14 tipos catalogados e `nao_catalogado` são consultados
- **THEN** cada tipo catalogado retorna label, seção S1–S8 e suporte anestésico coerentes, e `nao_catalogado` retorna ausência de seção clínica

#### Scenario: Tipo desconhecido é rejeitado

- **GIVEN** um identificador de tipo que não consta no catálogo nem é `nao_catalogado`
- **WHEN** é usado para criar um procedimento de caso
- **THEN** a operação é rejeitada com erro explícito

#### Scenario: Seed de verificação idempotente

- **GIVEN** o banco do HMD
- **WHEN** o comando de seed do catálogo é executado duas vezes
- **THEN** a segunda execução não duplica nada e reporta sucesso

#### Scenario: Neurointervenção roteada ao subtipo neuro

- **GIVEN** um caso com o tipo `neurointerv`
- **WHEN** a fila médica é computada para um médico com especialidade `neuro` segundo o roteamento vigente
- **THEN** o caso é visível a esse médico; um médico restrito a `cardio` não o vê

## ADDED Requirements

### Requirement: Grupos de entrada NIR/SUREM

O sistema SHALL definir em código 7 grupos de entrada para o NIR: `cardiologia`, `angioplastia_membros`, `arteriografia`, `filtro_veia_cava`, `implante_permicath`, `neurointervencao` e `radiointervencao` (catch-all, incluindo `nao_catalogado`). `Case` SHALL armazenar `declared_group`, preservando `""` em casos históricos.

#### Scenario: Mapeamento fechado dos 7 grupos

- **GIVEN** o registro `PROCEDURE_GROUPS` carregado
- **WHEN** os 7 grupos são consultados
- **THEN** cada grupo retorna slug, rótulo legível, conjunto exato de procedimentos compatíveis e indicação se é o grupo catch-all (`radiointervencao`)

#### Scenario: Casos históricos preservam grupo vazio

- **GIVEN** um caso criado antes da implantação dos 7 grupos
- **WHEN** o caso é consultado
- **THEN** `declared_group` permanece vazio e seus procedimentos declarados legados são preservados

### Requirement: Roteamento médico muitos-para-muitos editável no Admin

O sistema SHALL persistir uma associação M:N editável no Django Admin entre tipos de procedimento e especialidades médicas (`angio`, `neuro`, `cardio`, `radio`), com seed inicial 1:1 (`angio_carotidas` em `neuro`; `flebografia` e `nao_catalogado` em `radio`). O Admin SHALL impedir remover a última especialidade de um procedimento, com fallback para `radio` em runtime.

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

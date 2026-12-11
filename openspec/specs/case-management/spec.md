# case-management Specification

## Purpose

Núcleo de domínio de casos do HMD: catálogo de 14 tipos de procedimento com perfis de exame, ciclo de vida de caso governado por máquina de estados de 17 estados com transições protegidas, procedimentos por caso neutros, trilha de auditoria append-only, locks de concorrência e comunicações operacionais — a mecânica consumida por todos os fluxos posteriores.

## Requirements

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

### Requirement: FSM de 17 estados com transições protegidas

O ciclo de vida de um caso SHALL ser governado por uma máquina de estados com exatamente os 17 estados `NEW, PDF_EXTRACTING, ANONYMIZING, LLM_EXTRACTING, LLM_SUMMARIZING, AWAITING_DOCTOR, DOCTOR_DENIED, DOCTOR_ACCEPTED, SCHEDULER_REQUESTED, AWAITING_SCHEDULING, SCHEDULING_CONFIRMED, SCHEDULING_DENIED, FAILED, FINAL_REPLY_POSTED, AWAITING_NIR_ACK, CLEANING, CLEANED`. Transições só ocorrem pelas operações definidas; uma tentativa de transição inválida a partir do estado atual SHALL ser rejeitada com erro explícito, sem alterar o caso. Estados de processamento (extração/anonimização/LLM) SHALL ter caminho para `FAILED`. O conjunto de estados é contrato: mudanças posteriores SHALL adicionar transições, não estados.

#### Scenario: Caminho feliz até a fila médica

- **GIVEN** um caso recém-criado em `NEW`
- **WHEN** as operações de processamento são executadas em sequência (extração de PDF, anonimização, extração LLM, sumarização LLM)
- **THEN** o caso atravessa `PDF_EXTRACTING → ANONYMIZING → LLM_EXTRACTING → LLM_SUMMARIZING` e chega a `AWAITING_DOCTOR`

#### Scenario: Negação médica vai direto à resposta final

- **GIVEN** um caso em `AWAITING_DOCTOR`
- **WHEN** a decisão médica registra negação de todos os procedimentos
- **THEN** o caso transita por `DOCTOR_DENIED` e chega a `FINAL_REPLY_POSTED` sem passar pela fila de agendamento

#### Scenario: Aceitação médica segue para agendamento

- **GIVEN** um caso em `AWAITING_DOCTOR` com ao menos um procedimento aceito
- **WHEN** a decisão médica é registrada
- **THEN** o caso transita por `DOCTOR_ACCEPTED` para `SCHEDULER_REQUESTED` e depois `AWAITING_SCHEDULING`

#### Scenario: Transição inválida é rejeitada

- **GIVEN** um caso em `AWAITING_DOCTOR`
- **WHEN** é executada uma operação de transição que não parte de `AWAITING_DOCTOR` (ex.: confirmação de agendamento)
- **THEN** a operação falha com erro explícito e o estado do caso permanece `AWAITING_DOCTOR`

#### Scenario: Falha de processamento leva a FAILED

- **GIVEN** um caso em um estado de processamento (ex.: `ANONYMIZING`)
- **WHEN** o passo correspondente falha
- **THEN** o caso transita para `FAILED` e o motivo fica registrado na trilha de auditoria

### Requirement: Trilha de auditoria append-only por caso

Cada transição de estado e cada operação de procedimento SHALL gravar um evento append-only no caso, com timestamp, ator (usuário ou sistema) e papel ativo do ator no momento, tipo de evento e payload enxuto. Eventos não podem ser alterados ou removidos pelas operações de negócio; a trilha é a fonte de verdade da história do caso.

#### Scenario: Transição grava evento com ator e papel

- **GIVEN** um caso em `NEW` e um usuário autenticado com papel ativo `nir`
- **WHEN** o caso avança de estado
- **THEN** existe exatamente um evento novo para a transição, com o usuário como ator, o papel ativo `nir`, e payload descrevendo a transição (origem, destino)

#### Scenario: Operação de procedimento grava evento

- **GIVEN** um caso em processamento
- **WHEN** a detecção de procedimentos é registrada
- **THEN** um evento é gravado com o resultado da detecção (tipos detectados/não detectados) no payload

### Requirement: Procedimentos por caso neutros e atômicos

A dimensão de procedimento SHALL viver exclusivamente em rows de `CaseProcedure` vinculadas ao caso (um caso pode ter 1–N procedimentos), com no máximo uma row por (caso, tipo). A declaração de tipos pelo NIR, a detecção pelo pipeline e a decisão médica por procedimento SHALL ser operações atômicas que substituem o estado anterior coerente e gravam evento; nenhuma dessas operações perde rows órfãs nem cria duplicatas.

#### Scenario: Declaração atômica substitui a anterior

- **GIVEN** um caso com declaração anterior de `art_perif`
- **WHEN** o NIR declara `art_perif` e `nefrostomia`
- **THEN** o caso passa a ter exatamente duas rows declaradas, sem duplicatas e sem rows de tipos não declarados

#### Scenario: Declaração com tipo inválido falha inteira

- **GIVEN** um caso sem declaração
- **WHEN** o NIR declara um conjunto contendo um tipo fora do catálogo
- **THEN** nenhuma row é criada e o erro identifica o tipo inválido

#### Scenario: Decisão por procedimento é registrada por row

- **GIVEN** um caso com dois procedimentos declarados
- **WHEN** o médico decide aceitar um e negar o outro com motivo
- **THEN** cada row carrega sua própria decisão e motivo, e um evento resume as decisões

### Requirement: Locks de concorrência por caso

O sistema SHALL suportar lock/lease por caso: um ator (com contexto e papel) pode reivindicar exclusividade de mutação; um segundo claim conflitante sobre caso travado e não expirado SHALL ser negado com erro explícito; **fluxos que operam sob lock SHALL exigir a posse do token para mutar o caso** (`assert`; os consumers ligam a checagem nas mutações dos seus fluxos em changes posteriores — o mecanismo é o contrato deste change); locks expiram por tempo (lease) e leases expiradas podem ser assumidas por novo claim; release devolve o caso. Workers e papéis usam o mesmo mecanismo.

#### Scenario: Claim concede exclusividade

- **GIVEN** um caso sem lock
- **WHEN** um doctor faz claim com lease
- **THEN** o claim é concedido com token válido até o fim da lease

#### Scenario: Claim conflitante é negado

- **GIVEN** um caso com lock ativo de um doctor (lease não expirada)
- **WHEN** outro ator tenta claim
- **THEN** o claim é negado com erro explícito e o lock original permanece

#### Scenario: Lease expirada pode ser assumida

- **GIVEN** um caso com lock cuja lease expirou
- **WHEN** outro ator faz claim
- **THEN** o claim é concedido com novo token e o evento de expiração fica na trilha

### Requirement: Comunicações operacionais por caso

Cada caso SHALL ter uma thread de comunicações append-only com dois tipos de mensagem: `user` (manual, com autor e papel ativo no momento do post) e `system` (automática, sem autor, projetada a partir de eventos relevantes da FSM). Mensagens `system` não geram notificação nem estado de leitura; notificações in-app (capability `notifications`) derivam diretamente de eventos da FSM, não de mensagens da thread — a thread permanece sem estado de leitura.

#### Scenario: Mensagem de usuário registra autor e papel

- **GIVEN** um usuário autenticado com papel ativo `scheduler`
- **WHEN** posta uma mensagem no caso
- **THEN** a mensagem é gravada com autor, papel ativo `scheduler` e timestamp, e aparece na thread em ordem

#### Scenario: Evento FSM projeta mensagem sistêmica

- **GIVEN** um caso cuja transição é de um tipo que exige comunicação sistêmica (ex.: chegada à fila médica)
- **WHEN** a transição ocorre
- **THEN** uma mensagem `system` é criada vinculada ao evento, sem autor e sem notificação

#### Scenario: Notificação deriva do evento sem tocar a thread

- **GIVEN** um evento-marco com notificação configurada (ex.: resposta final publicada)
- **WHEN** o evento é gravado
- **THEN** a notificação in-app é criada a partir do evento e nenhuma mensagem da thread carrega estado de leitura ou notificação

### Requirement: Confirmação humana de procedimento com proveniência

A confirmação do NIR SHALL ser auditável, versionada e vinculada ao ator, papel, revisão, fonte principal, texto anonimizado e mapa de pseudônimos vigentes. O registro SHALL distinguir seleção anterior, seleção confirmada, manutenção ou troca e justificativa. Aplicação e invalidação SHALL preservar a história automática e humana, sem converter declaração ou bypass antigo em confirmação. Uma confirmação invalidada não SHALL recuperar autoridade.

#### Scenario: Manutenção é registrada como confirmação real
- **GIVEN** caso novo retido com um procedimento declarado
- **WHEN** o NIR confirma o mesmo procedimento com os campos obrigatórios
- **THEN** a auditoria identifica autor, papel, instante, revisão, fonte, justificativa e seleção mantida, sem simular uma troca

#### Scenario: Troca preserva declaração anterior e detecção
- **GIVEN** um caso novo retido com procedimento A declarado e B detectado
- **WHEN** o NIR confirma C do catálogo
- **THEN** C é a declaração corrente única, a história mantém A e B e a confirmação não transforma C em detecção automática

#### Scenario: Confirmação perde validade por fonte ou revisão alterada
- **GIVEN** uma confirmação anteriormente válida
- **WHEN** a fonte principal, texto anonimizado, mapa de pseudônimos, declaração ou revisão de origem muda
- **THEN** a confirmação deixa de autorizar a análise, a invalidação fica auditada sem duplicação equivalente e nenhuma confirmação anterior é recuperada; no worker, inconsistência de fonte/anonimização resulta em FAILED operacional sem novo dispatch, enquanto revisão/declaração alterada com integridade preservada permite reconciliação automática

#### Scenario: Restauração dos valores não revive confirmação invalidada
- **GIVEN** confirmação invalidada após mudança de declaração ou revisão
- **WHEN** os valores e digests voltam a coincidir com os originais e o worker revalida
- **THEN** o evento continua sem autoridade, nenhuma confirmação antiga o substitui e não é criada invalidação duplicada apenas por essa revalidação; nova autoridade humana exige outra confirmação explícita da revisão vigente

#### Scenario: Auditoria legível da aplicação
- **GIVEN** confirmação aplicada ao processamento
- **WHEN** o supervisor consulta a trilha autorizada
- **THEN** encontra confirmação e aplicação correlacionadas, seleção mantida ou trocada, justificativa e diferença entre automático e efetivo, sem apagar eventos anteriores

### Requirement: Reprocessamento do mesmo caso após revisão de procedimento

O sistema SHALL oferecer operação protegida de reprocessamento da revisão de divergência, sem estado novo, mantendo o mesmo caso e suas fontes. Confirmação, declaração, invalidação dos derivados e pedido de reprocessamento SHALL ser atômicos. A operação SHALL exigir autorização e exclusividade de mutação; o processamento externo só inicia após commit.

#### Scenario: Reprocessamento mantém identidade e fontes
- **GIVEN** um caso novo retido em `LLM_EXTRACTING` sem decisão médica
- **WHEN** a confirmação válida solicita reprocessamento
- **THEN** mantém o identificador e retorna à extração LLM, preservando PDF, anexos, texto extraído, anonimização, metadados e histórico; resumo, estrutura, policy e sugestões anteriores não são reutilizados como resultado novo

#### Scenario: Erro desfaz a confirmação inteira
- **GIVEN** confirmação com troca de procedimento
- **WHEN** falha a persistência antes do commit
- **THEN** declaração, flags, derivados, confirmação e pedido de reprocessamento permanecem como antes e nenhum job é disparado

#### Scenario: Submissões concorrentes têm um vencedor
- **GIVEN** duas submissões da mesma revisão
- **WHEN** ambas tentam confirmar
- **THEN** somente uma registra confirmação e pedido de reprocessamento; a outra recebe erro de revisão não mais disponível sem efeitos parciais

#### Scenario: Caso sob processamento ou já decidido não é confirmado
- **GIVEN** caso com lease ativa de outro ator, decisão médica ou estado fora da revisão
- **WHEN** é solicitada confirmação
- **THEN** a solicitação é recusada sem alterar fonte, decisão, declaração ou resultados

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

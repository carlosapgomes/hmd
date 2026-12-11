# Spec Delta

## REMOVED Requirements

### Requirement: Reconciliação declarado×detectado com gate de divergência

**Reason**: o requisito misturava o fluxo legado com a resolução por grupo e prescrevia o fallback catch-all (o pipeline mudava o caso para `radiointervencao`) e a retenção de `radiointervencao` para toda divergência — comportamentos que não correspondem ao modelo do dono (Radiointervenção é escolha do NIR; após a confirmação, o caso segue no grupo confirmado).

**Migration**: o fluxo legado segue em «Reconciliação por procedimento declarado (fluxo legado)»; a resolução por grupo passa a viver em «Resolução por grupo na entrada de grupos com gate», «Resolução por grupo na entrada de Radiointervenção (catch-all)» e «Resolução por grupo após confirmação do NIR», todos neste delta. Cenários preservados pelos mesmos títulos; o cenário do fallback catch-all foi substituído por «Confirmação mantida sem detecção no grupo abre Sem recomendação no grupo confirmado».

## MODIFIED Requirements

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

## ADDED Requirements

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

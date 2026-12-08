# Spec Delta

## MODIFIED Requirements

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
### Requirement: Reconciliação declarado×detectado com gate de divergência

Para casos com `declared_group`, o pipeline SHALL verificar se existe ao menos 1 procedimento detectado e se todos pertencem ao grupo declarado (múltiplos procedimentos no mesmo grupo passam sem divergência; `nao_catalogado` é compatível apenas com `radiointervencao`). Havendo 0 detectados ou procedimento fora do grupo sem confirmação vigente, o caso SHALL permanecer retido em `LLM_EXTRACTING` com `procedure_divergence`. Após confirmação humana de grupo, se a re-extração não encontrar procedimento compatível com o grupo confirmado, o caso SHALL resolver em fallback catch-all como `nao_catalogado` sob `radiointervencao`. Casos históricos sem `declared_group` preservam o fluxo legado.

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
- **THEN** a confirmação é invalidada de forma auditável e, havendo divergência, a revisão NIR volta a ser exigida em vez de aplicar autorização antiga; sem divergência, a análise automática pode prosseguir

#### Scenario: Múltiplos procedimentos dentro do grupo passam sem divergência

- **GIVEN** um caso declarado como `cardiologia` com `cat_cardiaco` e `angio_coronariana` detectados
- **WHEN** a reconciliação executa
- **THEN** ambos os procedimentos são gravados como efetivos e o pipeline avança sem retenção

#### Scenario: Procedimento fora do grupo ou detecção vazia retém o caso

- **GIVEN** um caso declarado como `cardiologia` em que o LLM1 detecta `nefrostomia` ou lista vazia
- **WHEN** a reconciliação executa sem confirmação humana vigente
- **THEN** o caso permanece retido em `LLM_EXTRACTING` com `procedure_divergence`

#### Scenario: Confirmação sem detecção compatível cai no fallback catch-all

- **GIVEN** um caso reprocessado após confirmação NIR de `angioplastia_membros` em que o LLM1 detecta lista vazia ou procedimento de outro grupo
- **WHEN** a reconciliação pós-confirmação executa
- **THEN** o caso resolve como `nao_catalogado` sob `radiointervencao` e avança para sumarização sem nova retenção
### Requirement: Recomendação consultiva determinística por procedimento

O sistema SHALL avaliar, para cada procedimento efetivo do caso, critérios clínicos determinísticos a partir do artefato extraído: thresholds da seção S1–S8 quando catalogado e requisitos gerais informativos sempre. O resultado global por procedimento SHALL ser `recomenda_aceitar`, `recomenda_recusar` ou `sem_recomendacao`. Procedimentos `nao_catalogado` (ou resolvidos via fallback catch-all) SHALL produzir `sem_recomendacao`, mantendo a avaliação completa dos requisitos gerais informativos. A policy nunca bloqueia a decisão médica.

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
### Requirement: Sumarização com policy determinística prevalecendo

A LLM2 SHALL produzir o sumário clínico (incluindo resultados de exames encontrados) e a sugestão por procedimento (`aceitar`, `recusar` ou `sem_recomendacao`), recebendo apenas conteúdo anonimizado. Quando a policy retornar `recomenda_recusar`, prevalece `recusar`; quando a policy retornar `sem_recomendacao`, a sugestão persistida SHALL ser `sem_recomendacao`. Justificativa livre de confirmação não é enviada ao LLM.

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
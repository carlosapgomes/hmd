# Spec Delta

## MODIFIED Requirements

### Requirement: Avaliação médica corresponde ao procedimento confirmado e analisado

Nos novos casos revisados, acesso por subtipo, análise e decisão SHALL usar o procedimento confirmado como declaração corrente. Trabalho médico SHALL exigir processamento concluído com resumo não vazio e análise completa desse procedimento, também no POST direto. Falha de completude não SHALL ser tratada como aprovação clínica nem permitir decisão sobre relatório puro. Análise completa em `sem_recomendacao` SHALL ser tratada como trabalho médico ordinário: decidível pelo médico, sem recomendação inventada.

#### Scenario: Troca de subtipo atualiza alcance médico
- **GIVEN** troca de `cat_cardiaco` para `nefrostomia` confirmada e processada
- **WHEN** médicos exclusivos dos subtipos antigo e novo consultam fila, detalhe e ação de decisão
- **THEN** o alcance corresponde ao subtipo de `nefrostomia`, generalista/admin mantêm acesso e o subtipo antigo não obtém acesso por causa da declaração histórica

#### Scenario: Caso em revisão ou FAILED não entra na fila de decisão
- **GIVEN** caso novo ainda retido, reprocessando ou em falha
- **WHEN** o médico consulta pendentes ou tenta decidir diretamente
- **THEN** não é oferecido como pronto para decisão e o POST não grava decisão

#### Scenario: Inconsistência de artefatos barra trabalho médico
- **GIVEN** caso novo em estado de espera médica, mas com resumo ausente ou análise não correspondente ao confirmado
- **WHEN** é aberta a página de trabalho ou enviado POST direto
- **THEN** a decisão é recusada sem efeitos com informação clara de processamento inconsistente, em vez de exibir formulário decidível sobre relatório puro

#### Scenario: Caso sem recomendação completa é decidível
- **GIVEN** caso novo em `AWAITING_DOCTOR` cujo procedimento efetivo tem policy e sugestão `sem_recomendacao`, com resumo não vazio
- **WHEN** médico autorizado abre a página de trabalho e envia a decisão
- **THEN** o formulário é exibido com o selo «Sem recomendação» e a decisão do médico é registrada normalmente, sem mensagem de processamento inconsistente

#### Scenario: Aviso não bloqueia decisão clínica divergente
- **GIVEN** caso confirmado, integralmente processado, com aviso e recomendação de recusa
- **WHEN** médico autorizado decide aprovar com reserva válida
- **THEN** a decisão médica é aceita conforme as regras existentes, sem veto pela confirmação NIR ou recomendação consultiva

# Spec Delta

## MODIFIED Requirements

### Requirement: Access control por subtipo no conjunto declarado

O sistema SHALL restringir médico com especialidades atribuídas a acessar e decidir apenas casos cujo conjunto efetivo de procedimentos tenha ao menos um tipo roteado para suas especialidades no roteamento M:N vigente; a linha «Sem recomendação» de um caso com grupo SHALL ser roteada pelas especialidades dos exames catalogados do grupo (no catch-all, também as vinculadas a `nao_catalogado`). Generalista e `admin` acessam qualquer caso. A checagem SHALL ser aplicada na abertura do detalhe e no POST de decisão, pela mesma regra usada na fila, nos contadores e em «Decididos Hoje».

#### Scenario: Médico de subtipo abre caso fora do seu subtipo

- **GIVEN** médico com subtipo `cardio` e um caso declarado apenas com tipos de subtipo `angio`
- **WHEN** tenta abrir o detalhe de decisão
- **THEN** recebe HTTP 403 sem exposição de dados do paciente

#### Scenario: Tentativa de decisão fora do subtipo é rejeitada

- **GIVEN** o mesmo médico e caso
- **WHEN** envia diretamente o POST de decisão do caso
- **THEN** a submissão é rejeitada com HTTP 403 e nenhuma decisão é persistida

#### Scenario: Médico abre caso fora de suas especialidades no roteamento M:N

- **GIVEN** médico restrito a `cardio` e um caso cujo único procedimento está roteado apenas para `neuro`
- **WHEN** tenta abrir o detalhe ou enviar o POST de decisão
- **THEN** recebe HTTP 403 sem exposição de dados nem persistência

#### Scenario: Linha Sem recomendação segue o grupo do caso

- **GIVEN** caso em `neurointervencao` cuja única linha efetiva é «Sem recomendação», médico restrito a `neuro` e médico restrito a `radio`
- **WHEN** cada um consulta a fila e o detalhe do caso
- **THEN** o médico de `neuro` vê e decide o caso e o médico de `radio` não o vê nem o acessa

#### Scenario: Linha Sem recomendação de Radiointervenção vai para radio

- **GIVEN** caso em `radiointervencao` cuja única linha efetiva é «Sem recomendação»
- **WHEN** médicos restritos a `radio` e a `neuro` consultam a fila
- **THEN** o caso aparece para `radio` e não aparece para `neuro`

#### Scenario: Contadores e Decididos Hoje seguem a mesma regra

- **GIVEN** caso em `cardiologia` com única linha «Sem recomendação», pendente, e outro já decidido no dia
- **WHEN** médicos restritos a `cardio` e a `angio` abrem a fila
- **THEN** contadores das abas, lista de pendentes e «Decididos Hoje» incluem o caso para `cardio` e o excluem para `angio`

### Requirement: Aviso médico da confirmação NIR e da divergência automática

O detalhe e a página de decisão SHALL apresentar aviso consultivo da confirmação aplicada: procedimento ou grupo confirmado, seleção mantida ou trocada, declaração anterior, detecção automática original e nova se diferente, autor, data e justificativa. Em desfecho «Sem recomendação» ou com detecções ignoradas, o aviso SHALL dizer explicitamente o que ficou fora da análise. O aviso SHALL distinguir confirmação operacional de evidência/aprovação clínica e preservar a decisão médica. Sem confirmação aplicada e correlacionada, não SHALL inventar autoria ou consentimento.

#### Scenario: Médico vê a contradição mesmo com seleção mantida
- **GIVEN** A declarado, B detectado e A ratificado pelo NIR, com reprocessamento concluído
- **WHEN** médico autorizado abre detalhe ou decisão
- **THEN** vê resumo e análise de A e aviso de seleção mantida, detecção B, NIR/data/justificativa e que a confirmação não é aprovação clínica

#### Scenario: Troca informa origem e destino sem inventar consenso
- **GIVEN** A declarado inicialmente e C confirmado após detecção B
- **WHEN** o médico abre a avaliação processada
- **THEN** o aviso distingue A, B e C, e a sugestão e formulário de decisão dizem respeito apenas a C; rows automáticas extras não viram decisões adicionais

#### Scenario: Aviso distingue detecção original e nova detecção
- **GIVEN** A declarado originalmente, B detectado na revisão, C confirmado pelo NIR e D detectado na nova extração
- **WHEN** médico autorizado abre detalhe ou decisão
- **THEN** o aviso identifica B como detecção original e D como resultado da nova extração, mantendo C como objeto da análise, sem apresentar a união de conflitos como se fosse a nova detecção

#### Scenario: Nenhum exame detectado é informado explicitamente
- **GIVEN** confirmação válida de A e reextração sem procedimento detectado
- **WHEN** o aviso é renderizado
- **THEN** informa ausência de detecção automática e confirmação de A, sem afirmar concordância do LLM

#### Scenario: Caso automático ou histórico não ganha aviso humano fictício
- **GIVEN** caso sem aplicação de confirmação humana correlacionável
- **WHEN** seu detalhe é renderizado
- **THEN** não há aviso afirmando confirmação pelo NIR, mesmo que haja declaração ou bypass antigo

#### Scenario: Justificativa é escapada e não persistida re-identificada
- **GIVEN** justificativa com markup e artefatos clínicos com tokens
- **WHEN** a página autorizada é renderizada
- **THEN** o texto livre é escapado, a re-identificação clínica ocorre só na renderização e nenhum payload re-identificado é enviado ao LLM

#### Scenario: Aviso de grupo sem exame detectado declara Sem recomendação

- **GIVEN** NIR manteve `neurointervencao` e a nova extração detectou apenas `cat_cardiaco`, de outro grupo
- **WHEN** médico autorizado abre detalhe ou decisão
- **THEN** o aviso mostra grupo mantido, detecção original e nova, declara que nenhum exame do grupo confirmado foi detectado e que o caso segue «Sem recomendação» em Neurointervenção, com autor, data e justificativa

#### Scenario: Aviso de grupo com detecção dentro e fora lista o que foi ignorado

- **GIVEN** NIR confirmou `cardiologia` e a nova extração detectou `cat_cardiaco` e `art_perif`
- **WHEN** médico autorizado abre detalhe ou decisão
- **THEN** o aviso informa que apenas `cat_cardiaco` é objeto da análise e que `art_perif` foi ignorado por estar fora do grupo confirmado

#### Scenario: Detalhe de caso sem recomendação automático mostra o motivo sem aviso humano

- **GIVEN** caso declarado em `radiointervencao` cuja extração não detectou procedimento e que seguiu «Sem recomendação» sem confirmação do NIR
- **WHEN** médico autorizado abre o detalhe
- **THEN** vê o grupo informado pelo NIR, a linha «Sem recomendação» com o rótulo do grupo e os requisitos gerais informativos, sem card de confirmação

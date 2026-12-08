# Spec Delta

## MODIFIED Requirements

### Requirement: Fila médica operacional com filtro por estado e subtipo

O sistema SHALL exibir ao papel ativo `doctor`/`admin` as abas `Pendentes` (`AWAITING_DOCTOR`) e `Decididos Hoje` respeitando o roteamento M:N vigente entre procedimentos e especialidades (`ProcedureSpecialtyRouting`). Pendentes ordenam por `days_on_screen` desc nulls-last e FIFO com filtro server-side único por especialidade e busca client-side; Decididos Hoje ordena pela decisão mais recente com decisor visível. Lookups de exibição de procedimentos SHALL suportar `nao_catalogado` (`custom_label`) e códigos históricos sem falha.

#### Scenario: Médico de subtipo filtra a fila

- **GIVEN** um médico com subtipo `angio` e casos em `AWAITING_DOCTOR` de subtipos `angio` e `cardio`
- **WHEN** acessa a fila com o filtro `angio`
- **THEN** apenas casos com ao menos um tipo declarado de subtipo `angio` são listados

#### Scenario: Generalista vê qualquer subtipo

- **GIVEN** um médico sem subtipos atribuídos e casos em `AWAITING_DOCTOR` de subtipos distintos
- **WHEN** acessa a fila com o filtro `Todas`
- **THEN** casos de todos os subtipos são listados

#### Scenario: Papel não médico recebe 403

- **GIVEN** usuário com papel ativo `nir`
- **WHEN** acessa a fila médica
- **THEN** recebe HTTP 403 sem listagem

#### Scenario: Fila ordenada pelo tempo de tela

- **GIVEN** casos em `AWAITING_DOCTOR` com `days_on_screen` 10, 3 e um sem cabeçalho (upload mais antigo)
- **WHEN** o médico acessa a fila
- **THEN** a ordem é 10, 3 e o caso sem cabeçalho ao fim (desempate FIFO), independentemente do momento do upload

#### Scenario: Card pendente com identificação e tempo de espera únicos

- **GIVEN** um caso em `AWAITING_DOCTOR` com nome, idade 84, sexo, origem e `days_on_screen` 6
- **WHEN** o médico acessa a aba aguardando
- **THEN** o card exibe nome (`84 a`), ocorrência e demografia disponível, o badge «Dias em tela: 6» e exatamente um rótulo «Aguardando há …», sem repetir a data de recebimento

#### Scenario: Card decidido orientado ao resultado

- **GIVEN** um caso decidido hoje com dois procedimentos, disposições e horários persistidos
- **WHEN** o médico acessa a aba decididos
- **THEN** o card exibe nome/idade, ocorrência, o decisor da decisão, disposição e data/hora de cada procedimento e o botão «Ver detalhes», sem «Aguardando há», «Recebido há» ou `waiting-time`

#### Scenario: Decididos Hoje limita-se às decisões do dia corrente

- **GIVEN** um caso decidido hoje e outro decidido ontem ainda aguardando agendamento
- **WHEN** o médico acessa a aba decididos
- **THEN** apenas o caso decidido hoje aparece, ordenado pela data/hora da decisão (mais recente primeiro); o caso de ontem não aparece em nenhuma aba e segue visível ao agendador

#### Scenario: Decididos Hoje inclui apenas as próprias decisões

- **GIVEN** decisões médicas registradas hoje por outro médico, em casos de subtipo acessível ao visualizador
- **WHEN** o médico autenticado acessa a aba decididos
- **THEN** elas são listadas com o decisor visível no card — a aba é da especialidade, não do decisor

#### Scenario: Caso decidido hoje aparece mesmo já encerrado

- **GIVEN** um caso decidido hoje que já completou o ciclo no mesmo dia (resposta final publicada, ciência registrada)
- **WHEN** o médico acessa a aba decididos
- **THEN** o caso permanece listado — o critério é a decisão do dia, independentemente do status atual

#### Scenario: Decisões mistas não são agregadas visualmente

- **GIVEN** um caso decidido com um procedimento aprovado e outro negado
- **WHEN** o card da aba decididos é renderizado
- **THEN** cada procedimento mantém seu próprio badge de disposição, aprovado em verde e negado em vermelho, sem um resultado único para o caso

#### Scenario: Cards sem o identificador interno do caso

- **GIVEN** casos com uid interno e nº de ocorrência
- **WHEN** a fila é renderizada
- **THEN** nenhum card exibe o uid do caso — o nº de ocorrência (com `—` quando ausente) e a identificação do paciente são os identificadores visíveis

#### Scenario: Caso reservado por outro médico aparece bloqueado

- **GIVEN** um caso em `AWAITING_DOCTOR` com reserva ativa de outro médico
- **WHEN** o médico acessa a aba aguardando
- **THEN** o card exibe «Reservado» desabilitado com o nome do portador, sem ação primária ou link de abertura

#### Scenario: Reserva do próprio médico oferece continuar

- **GIVEN** um caso em `AWAITING_DOCTOR` com reserva ativa do próprio médico
- **WHEN** ele acessa a aba aguardando
- **THEN** o card exibe a ação «Continuar avaliação» que reabre a página de trabalho

#### Scenario: Reserva vencida não bloqueia o card

- **GIVEN** um caso em `AWAITING_DOCTOR` com reserva cuja lease venceu
- **WHEN** o médico acessa a fila
- **THEN** a reserva vencida é expirada antes da montagem e o card exibe a ação «Avaliar» normalmente

#### Scenario: Abas usam Pendentes e Decididos

- **GIVEN** casos aguardando e casos decididos hoje (por qualquer médico)
- **WHEN** o médico abre a fila
- **THEN** as abas exibem `Pendentes` e `Decididos Hoje`, e decididos lista as decisões do dia corrente de qualquer decisor dentro do acesso por subtipo do visualizador, independentemente do status atual do caso

#### Scenario: Título e container acompanham a aba

- **GIVEN** a fila médica aberta em qualquer aba
- **WHEN** a página é renderizada em desktop
- **THEN** o título é «Casos aguardando decisão» em pendentes ou «Casos decididos hoje» em decididos, e título, filtros, alertas e cards ocupam a mesma largura do container do header, sem margem superior extra

#### Scenario: Card operacional tem duas regiões no desktop

- **GIVEN** ao menos um card na fila em viewport desktop
- **WHEN** o card é renderizado
- **THEN** identificação e resumo ocupam a região principal de 8/12 e tempo/resultado/ação ocupam 4/12 à direita, dentro de uma única superfície de card, sem item de lista aninhado

#### Scenario: Filtro de subtipo tem um único controle

- **GIVEN** a fila com subtipos disponíveis e contagens de pendentes
- **WHEN** a aba aguardando é renderizada
- **THEN** existe apenas um seletor de subtipo, submetido ao server, com as contagens de pendentes em suas opções; nenhum segundo seletor client-side de exame/subtipo é exibido

#### Scenario: Decididos não exibe contadores de pendentes no filtro

- **GIVEN** a aba decididos aberta
- **WHEN** o filtro de subtipo é exibido
- **THEN** suas opções não anunciam contagens de pendentes e nenhuma linha «Pendentes por subtipo» aparece

#### Scenario: Partial atualiza a fila sem reload

- **GIVEN** a fila aberta e um novo caso chegando a `AWAITING_DOCTOR`, compatível com o subtipo ativo e posicionado na página exibida
- **WHEN** decorre o intervalo de atualização
- **THEN** o novo card aparece sem recarregar a página, preservando aba, filtro, busca e paginação

#### Scenario: Caso fora do filtro ou da página não aparece

- **GIVEN** a fila filtrada por um subtipo e um novo caso de outro subtipo, ou um caso posicionado em outra página
- **WHEN** decorre o intervalo de atualização
- **THEN** nenhum card novo aparece na página exibida

#### Scenario: Busca client-side filtra os cards

- **GIVEN** a fila com vários casos renderizados
- **WHEN** o médico digita o nome do paciente ou o nº de ocorrência na busca
- **THEN** apenas os cards correspondentes permanecem visíveis, sem nova requisição e sem alterar o escopo do filtro server-side

#### Scenario: Badges de contagem nas abas

- **GIVEN** 3 casos aguardando e 5 decisões do dia corrente (de qualquer médico acessível)
- **WHEN** a fila é renderizada
- **THEN** as abas exibem as contagens 3 e 5

#### Scenario: Estado vazio é informativo

- **GIVEN** uma aba sem casos no escopo atual
- **WHEN** ela é renderizada
- **THEN** um alerta informativo informa que não há casos aguardando avaliação ou que não há casos decididos hoje, sem um segundo card vazio redundante

#### Scenario: Layout permanece utilizável no mobile

- **GIVEN** um card com nome longo, múltiplos procedimentos e ação
- **WHEN** a fila é exibida em viewport de 390 px
- **THEN** as regiões empilham, badges quebram linha, a ação permanece acessível com alvo mínimo de 44 px e não há overflow horizontal

#### Scenario: Decididos Hoje respeita o acesso por subtipo do visualizador

- **GIVEN** decisão registrada hoje por outro médico em caso de subtipo fora do acesso do visualizador
- **WHEN** o médico acessa a aba decididos
- **THEN** o caso não é listado — o alargamento para a equipe não afasta o predicado de acesso por subtipo

#### Scenario: Médico vê caso conforme roteamento M:N vigente

- **GIVEN** `angio_carotidas` vinculado a `neuro` e `angio` no roteamento M:N
- **WHEN** médicos restritos a `neuro` e a `angio` acessam a fila pendente
- **THEN** ambos visualizam o caso na fila; um médico restrito a `cardio` não o vê

#### Scenario: Procedimento catch-all aparece na fila radio

- **GIVEN** um caso resolvido como `nao_catalogado` sob `radiointervencao`
- **WHEN** um médico com especialidade `radio` acessa a fila pendente
- **THEN** o caso aparece na fila exibindo o nome extraído (`custom_label`) ou rótulo padrão sem erro

#### Scenario: Generalista vê qualquer especialidade

- **GIVEN** um médico sem especialidades atribuídas e casos de especialidades distintas
- **WHEN** acessa a fila com o filtro `Todas`
- **THEN** todos os casos são listados
### Requirement: Access control por subtipo no conjunto declarado

O sistema SHALL restringir médico com especialidades atribuídas a acessar e decidir apenas casos cujo conjunto efetivo de procedimentos tenha ao menos um tipo roteado para suas especialidades no roteamento M:N vigente; generalista e `admin` acessam qualquer caso. A checagem SHALL ser aplicada na abertura do detalhe e no POST de decisão.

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
### Requirement: Presenter re-identificado sob papel autorizado

O detalhe do caso para `doctor`/`admin` SHALL exibir dados re-identificados do paciente, o **grupo informado pelo NIR** (quando presente), os procedimentos identificados (com `custom_label` quando `nao_catalogado`), sumário, estrutura extraída, alertas consultivos e trilha de eventos. Quando a recomendação for `sem_recomendacao`, o card SHALL exibir o badge neutro `Sem recomendação` e os requisitos gerais informativos normalmente, sem inventar recomendação de aceite. A decisão médica (aprovar ou negar com motivo) segue o fluxo normal sem ações extras de reencaminhamento.

#### Scenario: Médico vê o sumário re-identificado

- **GIVEN** um caso em `AWAITING_DOCTOR` cujo `summary_text` contém o token `<PESSOA_1>`
- **WHEN** o médico autorizado abre o detalhe
- **THEN** o sumário é renderizado com o nome real do paciente no lugar do token

#### Scenario: Requisitos gerais acionáveis exibidos conforme alertas

- **GIVEN** um caso cujo policy gerou alerta de anticoagulante com protocolo de suspensão por fármaco
- **WHEN** o médico abre o detalhe
- **THEN** o card do procedimento exibe o requisito geral com o protocolo acionável correspondente ao alerta

#### Scenario: Recomendação consultiva visível por procedimento

- **GIVEN** um caso com `policy_result` recomendando recusar um procedimento com motivos e a sugestão agregada de recusa
- **WHEN** o médico abre o detalhe
- **THEN** os motivos da recusa por procedimento e o agregado são exibidos como alerta consultivo, sem bloquear a decisão

#### Scenario: Demografia do paciente no card de identificação

- **GIVEN** um caso com `patient_age`=84, `patient_gender`=`F` e `patient_race`=`Parda` extraídos do cabeçalho SESAB
- **WHEN** o médico autorizado abre o detalhe
- **THEN** o card de identificação exibe idade (84 a), sexo (F) e raça/cor (Parda) ao lado de nome e nº de ocorrência

#### Scenario: Demografia ausente mostra o placeholder padrão

- **GIVEN** um caso sem cabeçalho SESAB (campos de demografia vazios)
- **WHEN** o médico autorizado abre o detalhe
- **THEN** as linhas de idade, sexo e raça/cor exibem «—» como os demais campos ausentes do card, sem erro

#### Scenario: Quadro clínico antes do consultivo

- **GIVEN** um caso em `AWAITING_DOCTOR` com procedimentos declarados, sumário clínico, estrutura extraída e alertas consultivos
- **WHEN** o médico abre o detalhe
- **THEN** os títulos aparecem na ordem: Procedimentos do caso → Sumário clínico → Estrutura extraída → Alertas consultivos (o quadro clínico precede o consultivo da automação)

#### Scenario: Detalhe em decisão sem trilha de eventos

- **GIVEN** um caso em `AWAITING_DOCTOR` com trilha de eventos
- **WHEN** o médico abre o detalhe
- **THEN** o card «Trilha de eventos» é renderizado ao final da página, fechado por padrão; ao abrir, cada evento exibe rótulo legível, ator com papel em português e data/hora

#### Scenario: Trilha do médico mostra criação e pós-decisão

- **GIVEN** um caso em `AWAITING_DOCTOR` criado por um NIR, com pipeline concluído
- **WHEN** o médico autorizado abre o detalhe e expande a trilha de eventos
- **THEN** os eventos exibem o NIR como ator da criação, os eventos do pipeline com ator «Sistema» e as datas/horas de cada etapa

#### Scenario: Detalhe médico exibe row detectada não-declarada

- **GIVEN** um caso em `AWAITING_DOCTOR` cuja divergência foi liberada por bypass (declarada `angio_art_perif` não-detectada + `art_perif` detectada não-declarada persistida)
- **WHEN** o médico com especialidade compatível abre o detalhe
- **THEN** o card «Procedimentos do caso» exibe ambas as rows com rótulos legíveis e os badges «Não detectado» e «Detectado na extração»

#### Scenario: Detalhe e decisão usam a referência humana

- **GIVEN** um caso em `AWAITING_DOCTOR` com nº de ocorrência
- **WHEN** o médico abre o detalhe e a página de decisão
- **THEN** `<title>`, breadcrumbs e o link do breadcrumb «Caso …» exibem o nº de ocorrência (`uid <8 chars>` quando o nº está ausente) e o uid completo não aparece em texto visível — apenas nos hrefs

#### Scenario: Detalhe exibe grupo declarado e Sem recomendação para não catalogado

- **GIVEN** um caso `nao_catalogado` no grupo `radiointervencao` com alerta informativo de anticoagulante e `sem_recomendacao`
- **WHEN** o médico autorizado abre o detalhe
- **THEN** vê o grupo `Radiointervenção`, o nome do exame extraído, o badge `Sem recomendação` e o alerta informativo de anticoagulante, podendo aprovar ou negar normalmente
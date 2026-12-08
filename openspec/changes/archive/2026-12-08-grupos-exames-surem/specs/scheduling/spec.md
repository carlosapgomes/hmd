# Spec Delta

## MODIFIED Requirements

### Requirement: Fila do agendador completa

O sistema SHALL exibir ao papel ativo `scheduler`/`admin` as abas `Pendentes` (`SCHEDULER_REQUESTED`/`AWAITING_SCHEDULING`) e `Processados Hoje` ordenadas e paginadas conforme regra vigente. Pendentes SHALL oferecer filtros server-side opcionais combináveis por AND para **grupo de entrada** (`group`, 7 grupos) e **tipo de procedimento** (`procedure_type`, 14 catalogados + `nao_catalogado`), ignorando valores inválidos sem erro. Cards e exibição de procedimentos SHALL suportar `nao_catalogado` (`custom_label`) e códigos históricos sem falha.

#### Scenario: Agendador vê a fila completa

- **GIVEN** casos em `SCHEDULER_REQUESTED` de subtipos distintos e um caso reaberto por intercorrência em `AWAITING_SCHEDULING`
- **WHEN** o agendador acessa a fila
- **THEN** todos são listados na aba de aguardando, ordenados por tempo de tela (desempate FIFO), sem filtro de unidade

#### Scenario: Papel não agendador recebe 403

- **GIVEN** usuário com papel ativo `doctor`
- **WHEN** acessa a fila do agendador
- **THEN** recebe HTTP 403

#### Scenario: Card do agendador com identificação e tempo

- **GIVEN** um caso em `AWAITING_SCHEDULING` com nome, idade 84, sexo, origem e `days_on_screen` 6
- **WHEN** o agendador acessa a aba aguardando
- **THEN** o card exibe nome (`84 a`), ocorrência e demografia disponível, o badge «Dias em tela: 6» e exatamente um rótulo «Aguardando há …», sem repetir a data de recebimento

#### Scenario: Fila do agendador ordenada pelo tempo de tela

- **GIVEN** casos aguardando com `days_on_screen` 10, 3 e um sem cabeçalho (upload mais antigo)
- **WHEN** o agendador acessa a fila
- **THEN** a ordem é 10, 3 e o caso sem cabeçalho ao fim (desempate FIFO), independentemente do momento do upload

#### Scenario: Processados Hoje limita-se às decisões do dia corrente

- **GIVEN** um caso com decisão de agendamento hoje e outro caso decidido ontem ainda não encerrado
- **WHEN** o agendador acessa a aba processados
- **THEN** apenas o caso decidido hoje aparece, ordenado pela data/hora da decisão (mais recente primeiro); o caso de ontem não aparece em nenhuma aba e permanece consultável pelo «Histórico do agendador»

#### Scenario: Processados Hoje inclui apenas as próprias decisões

- **GIVEN** decisões de agendamento registradas hoje por outro agendador
- **WHEN** o agendador autenticado acessa a aba processados
- **THEN** elas são listadas com o decisor visível no card — a aba é da equipe de agendamento, não do decisor

#### Scenario: Aba processada usa rótulo de recebimento

- **GIVEN** um caso já processado pelo agendamento com nome e idade
- **WHEN** o agendador acessa a aba processados
- **THEN** o card exibe o rótulo «Recebido há …», o decisor da decisão e NÃO exibe «Aguardando», com a idade junto do nome

#### Scenario: Cards sem o identificador interno do caso

- **GIVEN** casos com uid interno e nº de ocorrência
- **WHEN** a fila é renderizada
- **THEN** nenhum card exibe o uid do caso — o nº de ocorrência (com `—` quando ausente) e a identificação do paciente são os identificadores visíveis

#### Scenario: Card pendente mostra decisões por procedimento

- **GIVEN** um caso pronto para agendamento com um procedimento aprovado e outro negado
- **WHEN** o agendador acessa a aba aguardando
- **THEN** o resumo do card exibe cada procedimento, seu subtipo e sua disposição médica, sem agregar as decisões em um resultado único

#### Scenario: Caso reservado por outro agendador aparece bloqueado

- **GIVEN** um caso pronto para agendamento com reserva ativa de outro agendador (unidade distinta)
- **WHEN** o agendador acessa a aba aguardando
- **THEN** o card exibe «Reservado» desabilitado com o nome do portador, sem ação livre ou link de abertura

#### Scenario: Continuar a própria reserva do agendador

- **GIVEN** um caso pronto para agendamento com reserva ativa do próprio agendador
- **WHEN** ele acessa a aba aguardando
- **THEN** o card exibe a ação «Continuar» que reabre a página de trabalho do agendamento

#### Scenario: Caso livre oferece agendar

- **GIVEN** um caso pronto para agendamento sem reserva
- **WHEN** o agendador acessa a aba aguardando
- **THEN** o card exibe o botão primário «Agendar», alinhado à região de ação, que abre a página de trabalho

#### Scenario: Filtro por tipo de procedimento é server-side

- **GIVEN** casos pendentes com tipos declarados distintos
- **WHEN** o agendador seleciona um tipo de procedimento
- **THEN** somente casos com esse tipo declarado são listados, antes da paginação, sem restringir a fila por unidade

#### Scenario: Filtro de procedimento inválido é ignorado

- **GIVEN** a aba aguardando
- **WHEN** `procedure_type` contém valor fora do catálogo
- **THEN** o valor é ignorado e a fila completa é exibida, sem erro e sem ampliar o escopo para outras abas

#### Scenario: Partial atualiza a fila sem reload

- **GIVEN** a fila aberta e um novo caso chegando à fila de agendamento, compatível com o tipo ativo e posicionado na página exibida
- **WHEN** decorre o intervalo de atualização
- **THEN** o novo card aparece sem recarregar a página, preservando aba, tipo de procedimento, busca e paginação

#### Scenario: Caso de outra página não aparece

- **GIVEN** a fila com filtro de procedimento e um novo caso de outro tipo, ou um caso posicionado em outra página
- **WHEN** decorre o intervalo de atualização
- **THEN** nenhum card novo aparece na página exibida

#### Scenario: Busca client-side filtra os cards

- **GIVEN** a fila com vários casos renderizados
- **WHEN** o agendador digita o nome do paciente ou o nº de ocorrência na busca
- **THEN** apenas os cards correspondentes permanecem visíveis, sem nova requisição e sem alterar o escopo server-side

#### Scenario: Badges de contagem nas abas

- **GIVEN** 2 casos aguardando e 4 decisões de agendamento do dia corrente (de qualquer agendador)
- **WHEN** a fila é renderizada
- **THEN** as abas exibem as contagens 2 e 4

#### Scenario: Título, alerta e card seguem o modelo operacional

- **GIVEN** a aba aguardando com casos
- **WHEN** ela é renderizada em desktop
- **THEN** o título é «Solicitações de agendamento aguardando confirmação», a contagem usa alerta informativo, e cada card apresenta conteúdo em 8/12 e tempo/ação em 4/12 à direita, numa única superfície e na largura do container do header

#### Scenario: Estado vazio pendente é informativo

- **GIVEN** a aba aguardando sem casos no escopo atual
- **WHEN** ela é renderizada
- **THEN** um alerta informativo informa que nenhuma solicitação aguarda agendamento, sem alerta de warning nem um segundo card vazio

#### Scenario: Layout permanece utilizável no mobile

- **GIVEN** um card com múltiplos procedimentos, decisões e ação
- **WHEN** a fila é exibida em viewport de 390 px
- **THEN** as regiões empilham, badges quebram linha, a ação permanece acessível com alvo mínimo de 44 px e não há overflow horizontal

#### Scenario: Filtro combinado por grupo e procedimento na fila pendente

- **GIVEN** casos pendentes no grupo `cardiologia` (`cat_cardiaco` e `angio_coronariana`) e no grupo `radiointervencao` (`nao_catalogado`)
- **WHEN** o agendador filtra por `group=cardiologia` e depois refina com `procedure_type=cat_cardiaco`
- **THEN** apenas os casos compatíveis são listados em página cheia e partial

#### Scenario: Card exibe procedimento não catalogado com custom_label

- **GIVEN** um caso aprovado pelo médico com `nao_catalogado` e `custom_label="Biópsia hepática"`
- **WHEN** o agendador acessa a fila pendente
- **THEN** o card exibe o rótulo do procedimento sem erro de catálogo
### Requirement: Visão do agendador limitada ao necessário

O detalhe do caso para o agendador SHALL exibir identificação do paciente, sumário clínico completo re-identificado, grupo declarado (quando presente), procedimentos com decisões médicas e motivos (incluindo `custom_label` de `nao_catalogado`), dados de agendamento, thread e trilha compartilhada — sem estrutura extraída, alertas da policy ou sugestão. Regras de gate de PDF e exceção de reapresentação vinculada SHALL ser preservadas.

#### Scenario: Agendador vê o diagnóstico resumido re-identificado
- **GIVEN** sumário de múltiplas linhas com pseudônimos e mapa do caso
- **WHEN** agendador abre detalhe
- **THEN** vê sumário completo re-identificado, sem tokens, preservando linhas

#### Scenario: Agendador não vê artefatos clínicos além do permitido
- **WHEN** abre caso com estrutura, policy e sugestão persistidas
- **THEN** identificação, sumário e decisões aparecem e os demais artefatos não aparecem

#### Scenario: PDF disponível apenas de caso processado pelo próprio agendador
- **GIVEN** caso confirmado por qualquer agendador com dois documentos
- **WHEN** qualquer agendador pede cada PDF original
- **THEN** cada documento é servido como PDF

#### Scenario: PDF negado a outro agendador ou a caso reaberto
- **GIVEN** caso reaberto por intercorrência, fora do gate pós-decisão
- **WHEN** agendador pede PDF original
- **THEN** recebe 404; isso não impede acesso separado a reapresentações efetivamente vinculadas

#### Scenario: Detalhe do agendador usa a referência humana
- **WHEN** abre detalhe de caso com nº
- **THEN** título e breadcrumb mostram nº, com fallback uid curto quando ausente e uid completo apenas nos hrefs

#### Scenario: Texto extraído sob o mesmo gate do PDF
- **WHEN** abre detalhe com texto extraído
- **THEN** texto e PDF ORIGINAL aparecem somente sob gate pós-decisão, sem estender esse gate pela existência de reapresentação

#### Scenario: Trilha do agendador mostra quem decidiu e quem criou
- **GIVEN** caso criado por NIR e decidido por médico
- **WHEN** agendador expande trilha ao final
- **THEN** criação e decisão mostram ator, papel e data; card nasce fechado e sumário completo aparece acima

#### Scenario: PDF e texto de caso processado por outro agendador da equipe
- **GIVEN** caso confirmado por outro agendador em estado pós-decisão
- **WHEN** agendador diferente abre detalhe
- **THEN** cards de texto e PDF aparecem e o PDF original é servido normalmente

#### Scenario: Agendador vê procedimento não catalogado e decisão médica no detalhe

- **GIVEN** um caso aprovado com `nao_catalogado` (`custom_label="Drenagem de abscesso"`)
- **WHEN** o agendador abre o detalhe
- **THEN** vê o nome do procedimento, a decisão médica e o sumário re-identificado, sem ver alertas da policy ou sugestão
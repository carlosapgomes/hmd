# dashboard Specification

## Purpose

Painel gerencial com métricas agregadas do serviço de hemodinâmica por período, tipo de procedimento e unidade de agendamento — a seção de métricas não exibe dados de paciente; a listagem de casos identifica por número de ocorrência do caso (nome e nascimento do paciente não aparecem).

## Requirements

### Requirement: Métricas por período sem dados de paciente

O sistema SHALL exibir painel por período (hoje, 7 dias, 30 dias, tudo) com fontes imutáveis de resposta final/origem, decisões e unidade, preservando resultados de casos limpos e contagem de encerramentos administrativos. Métricas SHALL conter só contagens, tempos e labels, sem identificação de paciente; listagem mantém identificação completa. Encerramentos administrativos e por reapresentação SHALL sair de Em andamento. Total do resumo conta envios recebidos e Encerrados conta CLEANED, inclusive técnicos; reapresentação não cria desfecho clínico ou administrativo.

#### Scenario: Resumo do período
- **GIVEN** casos agendados, negados e em andamento no período
- **WHEN** painel é aberto
- **THEN** total, agendados, negados e em andamento refletem os casos sem desfecho fictício

#### Scenario: Casos limpos continuam contados
- **GIVEN** caso limpo pela ciência dentro do período
- **WHEN** painel é aberto
- **THEN** resultado real continua contado como agendado ou negado

#### Scenario: Página sem dados de paciente
- **GIVEN** casos com nomes e registros
- **WHEN** painel é renderizado
- **THEN** seção de métricas não contém identificação; listagem continua exibindo identificação completa

#### Scenario: Período selecionável
- **WHEN** período de 7 dias é selecionado
- **THEN** métricas usam a população desse período conforme os marcos existentes

#### Scenario: Encerramentos administrativos contados no período
- **WHEN** existem encerramentos administrativos no período
- **THEN** contam na métrica administrativa e de encerrados, sem entrar em Em andamento

#### Scenario: Encerramento técnico não permanece em andamento
- **GIVEN** original substituído ou incoming arquivado por reapresentação, sem decisão clínica
- **WHEN** resumo é calculado, inclusive com feature desligada
- **THEN** esse envio conta em Total e Encerrados, mas não em Em andamento, agendados, negados ou encerramentos administrativos

### Requirement: Quebra por tipo de procedimento e unidade

O sistema SHALL quebrar métricas por **tipo de procedimento** (os 14 catalogados na ordem canônica mais `nao_catalogado` como linha agregada) e por **grupo de entrada SUREM** (7 grupos), além de unidade (1 e 2) e tempo médio até decisão médica. Casos encerrados por reapresentação continuam excluídos de todas as contagens por procedimento/grupo.

#### Scenario: Tabela por tipo com decisões
- **GIVEN** pedidos não encerrados por reapresentação com procedimentos declarados/decididos
- **WHEN** painel é aberto
- **THEN** tabela mostra total, aprovados, negados e sem decisão por tipo

#### Scenario: Agendados por unidade
- **WHEN** há casos realmente agendados em ambas as unidades
- **THEN** quebra por unidade exibe as contagens reais de cada unidade

#### Scenario: Tempo médio até a decisão
- **WHEN** há decisões médicas registradas no período
- **THEN** tempo médio entre início do caso e decisão médica aparece legível, sem decisão inventada para encerramentos técnicos

#### Scenario: Reenvios não inflam demanda por procedimento
- **GIVEN** um pedido mantido e três envios encerrados por reapresentação
- **WHEN** tabela por procedimento é calculada
- **THEN** somente o mantido contribui às contagens; os três encerrados continuam encontráveis na listagem e auditoria

#### Scenario: Tabela por procedimento inclui não catalogado e quebra por grupo

- **GIVEN** casos não encerrados por reapresentação com procedimentos catalogados e `nao_catalogado`
- **WHEN** o painel é aberto
- **THEN** a tabela por procedimento inclui a linha de `nao_catalogado` e o painel exibe a agregação pelos 7 grupos SUREM

### Requirement: Acesso ao painel

O painel SHALL ser acessível apenas a usuários com papel ativo `manager` ou `admin`, por link na navbar visível somente para esses papéis, com o período preservado entre seleções. Outros papéis ativos autenticados recebem HTTP 403 na rota do painel; anônimo é redirecionado ao login.

#### Scenario: Usuário autenticado acessa o painel

- **GIVEN** um usuário autenticado com papel ativo `manager` ou `admin`
- **WHEN** abre o painel pelo link da navbar (visível apenas para esses papéis)
- **THEN** vê as métricas do período padrão

#### Scenario: Anônimo é redirecionado ao login

- **GIVEN** um usuário não autenticado
- **WHEN** abre a rota do painel
- **THEN** é redirecionado à tela de login

#### Scenario: Papel fora de manager/admin recebe 403

- **GIVEN** um usuário autenticado com papel ativo `nir` (ou `doctor`, ou `scheduler`)
- **WHEN** abre a rota do painel diretamente pela URL
- **THEN** recebe HTTP 403 e o link do painel não aparece na sua navbar

### Requirement: Lista de casos no painel

O painel SHALL exibir a lista de casos com identificação do paciente e filtros combináveis por AND: `scope`, `status`, `q`, `group` (7 grupos SUREM), `procedure_type` (14 catalogados + `nao_catalogado`) e `date_from`/`date_to`. O default sem filtros permanece hoje em todos os estados. Os cards exibem grupo declarado (quando presente), procedimentos (com `custom_label` em `nao_catalogado`) e códigos históricos sem omissão silenciosa.

#### Scenario: Lista padrão mostra casos ativos do período

- **GIVEN** casos em diversos estados recebidos hoje, incluindo `CLEANED`
- **WHEN** o painel é acessado sem filtros
- **THEN** os casos recebidos hoje aparecem em todos os estados (incluindo
  `CLEANED`), em ordem de criação decrescente, com nome e idade nos cards

#### Scenario: Escopo todos inclui encerrados

- **GIVEN** casos `CLEANED` no período
- **WHEN** o painel é acessado com `?scope=todos`
- **THEN** os casos encerrados aparecem na lista

#### Scenario: Filtro por status

- **GIVEN** casos em diversos estados no período
- **WHEN** o painel é acessado com `?status=<um status válido>`
- **THEN** apenas casos nesse status aparecem

#### Scenario: Busca server-side por ocorrência ou prefixo

- **GIVEN** casos com números de ocorrência distintos
- **WHEN** o painel é acessado com `?q=` de ao menos 3 caracteres
- **THEN** a lista retorna apenas os casos cujo número de ocorrência casa ou
  cujo uid tem o termo como prefixo

#### Scenario: Busca curta é ignorada

- **GIVEN** casos no período
- **WHEN** o painel é acessado com `?q=` de menos de 3 caracteres
- **THEN** a lista ignora o termo e mostra o resultado sem o filtro de busca

#### Scenario: Lista paginada

- **GIVEN** mais casos no período do que o tamanho de página
- **WHEN** a lista é renderizada
- **THEN** apenas a primeira página aparece com navegação de paginação
  preservando os filtros

#### Scenario: Ação de encerramento só em casos não concluídos

- **GIVEN** a lista renderizada
- **WHEN** um caso `CLEANED` e um caso ativo são inspecionados
- **THEN** apenas o caso ativo oferece o encerramento administrativo (a partir do detalhe)

#### Scenario: Papel fora de manager/admin não acessa a lista

- **GIVEN** um usuário com papel ativo `nir`, `doctor` ou `scheduler`
- **WHEN** tenta acessar o painel
- **THEN** recebe 403

#### Scenario: Busca por nome do paciente

- **GIVEN** casos com pacientes identificados pelo cabeçalho SESAB
- **WHEN** o painel é acessado com `?q=` contendo parte do nome de um paciente
- **THEN** a lista retorna apenas os casos daquele paciente

#### Scenario: Busca por data de inserção

- **GIVEN** casos recebidos em dias distintos
- **WHEN** o painel é acessado com `?date_from=<ISO>` e/ou `?date_to=<ISO>`
- **THEN** a lista retorna apenas os casos inseridos no intervalo (compondo por AND com os demais filtros)

#### Scenario: Filtro por tipo de exame

- **GIVEN** casos com tipos de procedimento declarados distintos
- **WHEN** o painel é acessado com `?procedure_type=<um tipo do catálogo>`
- **THEN** apenas casos com aquele tipo declarado pelo NIR aparecem

#### Scenario: Card com identificação completa e fase

- **GIVEN** um caso com nome, idade 84, unidade de origem e tipos declarados
- **WHEN** a lista é renderizada
- **THEN** o card exibe nome, `84 a`, unidade de origem, exames declarados, fase (status + próximo passo), data/hora de inserção e o botão [Detalhes]

#### Scenario: Lista filtra por grupo e procedimento no painel

- **GIVEN** casos de múltiplos grupos e procedimentos no período
- **WHEN** o gestor filtra por `group=radiointervencao` e `procedure_type=nao_catalogado`
- **THEN** apenas casos compatíveis são listados, exibindo o nome extraído de cada caso não catalogado

### Requirement: Detalhe do caso no painel com trilha legível

O painel SHALL exibir o detalhe de um caso (manager/admin) com a identificação completa do paciente (nome, idade, sexo, raça/cor, unidade de origem, nº de ocorrência, data/hora de inserção e fase/status) e os procedimentos declarados, hospedando a ação de encerramento administrativo para casos não concluídos. O detalhe SHALL incluir a **trilha de eventos com rótulos legíveis** — mapa dos tipos de evento do sistema para português claro (molde ats-web `EVENT_LABELS`; tipos fora do mapa exibem o valor bruto), com data/hora e ator — em card **collapsible fechado por padrão** (Bootstrap). O detalhe SHALL incluir ainda os cards `Texto Extraído do PDF` e `Visualizar PDF Original` (spec `pdf-original-viewer`), servidos por rotas próprias do painel sob o mesmo guard `manager`/`admin`. Caso inexistente → 404 sem vazar informação.

#### Scenario: Detalhe com identificação completa

- **GIVEN** um caso identificado pelo cabeçalho SESAB
- **WHEN** o manager abre o detalhe pelo botão [Detalhes]
- **THEN** nome, idade, sexo, raça/cor, unidade de origem, nº de ocorrência, data/hora de inserção e fase aparecem, com os procedimentos declarados

#### Scenario: Trilha com rótulos legíveis collapsible

- **GIVEN** um caso com trilha de eventos em diversos tipos
- **WHEN** o detalhe é renderizado
- **THEN** a trilha aparece em card fechado por padrão; ao abrir, cada evento tem rótulo legível do mapa (fallback = valor bruto), data/hora e ator

#### Scenario: Encerramento administrativo a partir do detalhe

- **GIVEN** um caso ativo detalhado por manager/admin
- **WHEN** o detalhe é inspecionado
- **THEN** a ação de encerramento administrativo está disponível (fluxo existente preservado); caso `CLEANED` não oferece

#### Scenario: Caso inexistente não vaza

- **GIVEN** um identificador inexistente
- **WHEN** o detalhe é acessado
- **THEN** retorna 404 sem informação de outros casos

#### Scenario: Detalhe do painel exibe documentos e texto

- **GIVEN** um caso com texto extraído e documentos
- **WHEN** o manager abre o detalhe
- **THEN** os cards `Texto Extraído do PDF` e `Visualizar PDF Original` aparecem fechados por padrão, com serve e viewer sob rotas próprias do painel

### Requirement: Sumário apresentado ao médico no detalhe do painel

O detalhe do caso no painel SHALL exibir, para `manager`/`admin`, o
conteúdo consultivo que foi apresentado ao médico na avaliação — o sumário
clínico e a estrutura extraída re-identificados (mesma fonte e mesma forma
de apresentação do detalhe médico, por seção, nunca JSON bruto) — em card
collapsible fechado por padrão. O card SHALL cobrir casos em qualquer
fase do fluxo, inclusive casos encerrados cujos dados foram retidos pela
política temporária; quando o caso não possui sumário/estrutura (ainda não
passou pelo pipeline, falhou antes da sumarização ou os dados foram
purgados/minimizados), o card SHALL exibir mensagem explícita de
indisponibilidade em vez de omitir-se — de forma independente por bloco
(um caso com estrutura mas sem sumário exibe a estrutura e placeholder
apenas no sumário). O acesso permanece sob o mesmo
guard do detalhe (`manager`/`admin`; outros papéis ativos → 403) e nenhum
token de pseudônimo SHALL vazar na renderização.

#### Scenario: Card collapsible com sumário e estrutura

- **GIVEN** um caso que passou pela sumarização, com artefatos do pipeline e mapa de pseudônimos
- **WHEN** o manager abre o detalhe do caso no painel
- **THEN** aparece card fechado por padrão com o sumário clínico e a estrutura extraída; ao abrir, as linhas do sumário e as seções da estrutura aparecem re-identificadas (nomes/valores reais, sem tokens de pseudônimo), na mesma forma de apresentação do detalhe médico

#### Scenario: Caso encerrado com dados retidos

- **GIVEN** um caso `CLEANED` encerrado em modo de retenção, com artefatos preservados
- **WHEN** o manager abre o detalhe no painel
- **THEN** o card exibe o mesmo sumário e a mesma estrutura apresentados ao médico na avaliação

#### Scenario: Sem artefatos exibe indisponibilidade

- **GIVEN** um caso que ainda não passou pelo pipeline, que falhou antes da sumarização, ou cujos dados foram purgados/minimizados
- **WHEN** o detalhe é aberto no painel
- **THEN** o card permanece presente exibindo mensagem explícita de indisponibilidade no bloco sem artefato — de forma independente por bloco (caso com estrutura mas sem sumário exibe a estrutura e o placeholder apenas no sumário)

#### Scenario: Papel fora de manager/admin não vê o sumário

- **GIVEN** um usuário com papel ativo `nir`, `doctor` ou `scheduler`
- **WHEN** acessa a rota do detalhe do caso no painel
- **THEN** recebe 403 e nenhum conteúdo do sumário é entregue

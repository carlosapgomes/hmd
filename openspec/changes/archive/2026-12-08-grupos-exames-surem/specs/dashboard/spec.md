# Spec Delta

## MODIFIED Requirements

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
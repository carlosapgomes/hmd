# Spec Delta

## MODIFIED Requirements

### Requirement: Envio em lote: um PDF por caso, tipo único

O NIR (papel ativo `nir`) SHALL enviar de 1 a N arquivos PDF num único envio, onde cada PDF vira um caso independente em criação atômica (caso em `NEW`, 1 documento, `declared_group` único do lote e eventos). O grupo de entrada SHALL ser único por lote (1 dentre os 7 grupos SUREM; múltiplos grupos não são permitidos). Limites de lote, falhas por arquivo e regras de anexos (permitidos apenas com exatamente 1 PDF; anexo inválido aborta envio único) SHALL ser preservados.

#### Scenario: Lote de dois PDFs cria dois casos independentes

- **GIVEN** um usuário com papel ativo `nir`
- **WHEN** envia 2 PDFs válidos declarando um único tipo do catálogo
- **THEN** dois casos independentes nascem em `NEW`, cada um com exatamente 1 documento e o tipo declarado, com evento de declaração por caso na trilha

#### Scenario: Arquivo inválido no lote rejeita apenas ele

- **GIVEN** um lote com 2 PDFs válidos e 1 imagem (não-PDF)
- **WHEN** o envio é submetido
- **THEN** os 2 casos dos PDFs válidos são criados e o resultado lista o erro nomeado do arquivo inválido, sem interromper os demais

#### Scenario: Tipo único inválido rejeita o lote inteiro

- **GIVEN** um envio com tipo fora do catálogo (ou mais de um tipo)
- **WHEN** o envio é submetido
- **THEN** nenhum caso é criado e o erro informa a restrição de tipo único

#### Scenario: Limites do lote excedidos rejeitam tudo

- **GIVEN** a configuração de limites de contagem/tamanho do lote
- **WHEN** o envio excede arquivos por lote ou tamanho total
- **THEN** nada é criado e o erro informa o limite violado antes de qualquer persistência

#### Scenario: Enviar um único PDF com anexo inválido aborta tudo

- **GIVEN** um envio com exatamente 1 PDF válido e 1 anexo fora dos limites
- **WHEN** o envio é submetido
- **THEN** nenhum caso é criado e o erro nomeado do anexo é retornado

#### Scenario: Lote multi-PDF com anexos cria casos sem anexos

- **GIVEN** um envio com 2 PDFs válidos e anexos
- **WHEN** o envio é submetido
- **THEN** os 2 casos são criados sem anexos e o resultado informa que anexos só são permitidos com exatamente 1 relatório

#### Scenario: Cada caso do lote é atomicamente criado

- **GIVEN** um lote em que o 2º arquivo falha na persistência após o 1º caso já criado
- **WHEN** o envio é processado
- **THEN** o 1º caso permanece criado e íntegro e o resultado lista o erro do 2º arquivo

#### Scenario: Lote de dois PDFs cria dois casos com grupo declarado

- **GIVEN** um usuário com papel ativo `nir`
- **WHEN** envia 2 PDFs válidos declarando o grupo `cardiologia`
- **THEN** dois casos independentes nascem em `NEW`, cada um com 1 documento e `declared_group="cardiologia"`

#### Scenario: Grupo inválido ou ausente rejeita o lote inteiro

- **GIVEN** um envio sem grupo ou com código fora dos 7 grupos SUREM
- **WHEN** o envio é submetido
- **THEN** nenhum caso é criado e o erro informa a restrição de grupo único válido
### Requirement: Meus casos e detalhe do NIR

O NIR SHALL ver em «Casos em Processamento» os casos ativos (exceto `CLEANED`) de qualquer criador da equipe, com status, grupo declarado, procedimentos identificados (incluindo nome extraído de `nao_catalogado`), indicador de retenção e identificação do paciente. O filtro server-side de tipo/grupo na lista SHALL operar pelos 7 grupos SUREM (com suporte a busca, status e partial). Detalhe, visualização de PDFs/anexos, referências humanas sem uid completo, desambiguação de nº duplicado e trilha de eventos compartilhada SHALL ser preservados.

#### Scenario: Lista mostra apenas casos do próprio NIR
- **GIVEN** casos ativos criados por dois usuários NIR diferentes
- **WHEN** qualquer um deles abre «Casos em Processamento»
- **THEN** vê todos os casos ativos (de qualquer criador), com status, flag de retenção e identificação do paciente visíveis

#### Scenario: Detalhe de caso alheio é negado
- **GIVEN** um caso criado por qualquer NIR
- **WHEN** um usuário com papel ativo não NIR tenta abrir o detalhe diretamente
- **THEN** o acesso é negado pelo guard de papel, sem vazar informação

#### Scenario: Detalhe exibe documentos e trilha
- **GIVEN** um caso em processamento criado por qualquer NIR
- **WHEN** abre o detalhe
- **THEN** vê os PDFs enviados (servidos de forma segura), as comunicações do caso e, ao final, o card «Trilha de eventos» fechado por padrão; ao abrir, cada evento exibe rótulo legível, ator com papel em português e data/hora

#### Scenario: Card de meus casos identifica o paciente
- **GIVEN** um caso com nome, idade, sexo e origem extraídos do cabeçalho
- **WHEN** o NIR abre «Casos em Processamento»
- **THEN** o card exibe nome, idade (`84 a`), ocorrência e demografia disponível; sem nome exibe `—` e omite idade

#### Scenario: Cards sem o identificador interno do caso
- **GIVEN** casos com uid interno e nº de ocorrência
- **WHEN** a lista é renderizada
- **THEN** nenhum card exibe o uid do caso — o nº de ocorrência (com `—` quando ausente) e a identificação do paciente são os identificadores visíveis

#### Scenario: Detalhe retido por divergência lista declarados e detectados
- **GIVEN** um caso novo retido em `LLM_EXTRACTING` por divergência (`angio_art_perif` declarada não-detectada e `art_perif` detectada não-declarada)
- **WHEN** o NIR abre o detalhe
- **THEN** a seção de procedimentos exibe ambas as rows com rótulos legíveis e badges de origem/detecção e o card resume declarados × detectados junto ao formulário de confirmação, sem bypass simples

#### Scenario: Detalhe do NIR identifica o paciente sem uid completo
- **GIVEN** um caso com nome, idade e nº de ocorrência extraídos
- **WHEN** o NIR abre o detalhe
- **THEN** o card «Identificação do paciente» exibe nome, idade e nº de ocorrência com badge de status no header; `<title>`, breadcrumb e cabeçalho citam a referência humana («Caso <nº>») e o uid completo não aparece em texto visível (apenas em hrefs)

#### Scenario: Detalhe sem nº de ocorrência usa o fallback uid curto
- **GIVEN** um caso sem nº de ocorrência (retido no gate)
- **WHEN** o NIR abre o detalhe
- **THEN** `<title>`, breadcrumb e cabeçalho exibem `uid <8 primeiros chars>` no lugar do nº, sem o uid completo

#### Scenario: Mensagens do fluxo citam a referência humana
- **GIVEN** um caso com nº de ocorrência
- **WHEN** o NIR conclui criação, confirmação de recebimento, liberação de gate, confirmação de procedimento ou reenvio de documentos
- **THEN** a mensagem flash cita a referência humana (nº de ocorrência; fallback `uid <8 chars>` quando ausente), nunca o uid completo

#### Scenario: Referência do reenvio corrigido é desambiguada
- **GIVEN** um caso encerrado com nº N e um reenvio corrigido criado (novo caso com o mesmo nº N)
- **WHEN** o NIR vê o flash de reenvio criado, a página «Reenviar corrigido» do original, e o link do novo caso na lista «Reenvios corrigidos» do detalhe
- **THEN** a referência exibida é `N · <8 primeiros chars do uid>` para distinguir original e novo caso

#### Scenario: Meus casos com nº duplicado exibe sufixo curto
- **GIVEN** dois casos ativos compartilhando o nº N (reenvios corrigidos, qualquer criador)
- **WHEN** o NIR abre «Casos em Processamento»
- **THEN** os cards dos casos com nº N exibem o nº acompanhado do sufixo curto (`N · <8 chars>`); cards com nº único permanecem apenas com o nº

#### Scenario: Filtros server-side compõem por AND
- **GIVEN** casos com nºs, status e tipos distintos
- **WHEN** filtra por nº (≥3 caracteres) + status + tipo de procedimento
- **THEN** apenas os casos que atendem a todos os critérios são listados, com os filtros preservados entre página cheia e partial

#### Scenario: Caso FAILED exibe badge de erro no detalhe do NIR
- **GIVEN** um caso em `FAILED`
- **WHEN** o NIR abre o detalhe
- **THEN** um badge de erro «Falha no processamento» é exibido; a trilha ao final exibe o evento de falha com rótulo legível e ator, e o motivo técnico permanece fora da exibição

#### Scenario: Trilha do NIR mostra quem fez o quê
- **GIVEN** um caso com decisão médica registrada por um médico e agendamento confirmado por um agendador
- **WHEN** o NIR abre o detalhe e expande a trilha de eventos
- **THEN** os eventos exibem o nome do ator com o papel em português e a data/hora de cada ação (decisão médica, agendamento), além dos eventos de sistema com ator «Sistema»

#### Scenario: Abas Ativos e Encerrados com contadores
- **GIVEN** 2 casos ativos e 1 encerrado (`CLEANED`) no universo da equipe
- **WHEN** abre «Casos em Processamento» (inclusive com `?tab=closed` legado)
- **THEN** o header exibe apenas «Casos em Processamento» com a contagem 2, apenas casos ativos são listados, nenhuma pill Ativos/Encerrados aparece na página e os filtros ativos são preservados

#### Scenario: Troca de aba pelo header preserva filtros
- **GIVEN** a lista com ocorrência, status e tipo filtrados
- **WHEN** a página é aberta com `?tab=closed` legado
- **THEN** o parâmetro é ignorado (fallback seguro para ativos) e os filtros ativos são preservados na URL e na listagem

#### Scenario: Partial atualiza meus casos sem reload
- **GIVEN** a lista aberta e um novo caso criado por qualquer NIR, compatível com os filtros ativos
- **WHEN** decorre o intervalo de atualização
- **THEN** o novo card aparece sem recarregar a página, preservando filtros

#### Scenario: Caso fora do filtro não aparece no refresh
- **GIVEN** a lista filtrada por um status e um novo caso criado em outro status
- **WHEN** decorre o intervalo de atualização
- **THEN** nenhum card novo aparece e os filtros seguem aplicados

#### Scenario: Página e lista têm hierarquia neutra
- **GIVEN** a lista com resultados
- **WHEN** a página é renderizada
- **THEN** o título é «Casos em processamento», a quantidade aparece em cabeçalho neutro da lista e não existe alerta amarelo de contagem nem CTA «Enviar relatório» duplicado no topo

#### Scenario: Card compacto tem quatro regiões no desktop
- **GIVEN** um caso com procedimento, recebimento, status e detalhe disponível
- **WHEN** o card é renderizado em desktop
- **THEN** identificação ocupa 4/12, recebimento/complementos 3/12, status/alertas 3/12 e «Ver detalhes» 2/12 à direita, numa única superfície, sem `summary-box`, `waiting-time` ou item de lista aninhado

#### Scenario: Status e exceções permanecem visíveis no card compacto
- **GIVEN** casos com andamento e falha
- **WHEN** os cards são renderizados
- **THEN** cada um mantém status e badges semânticos correspondentes

#### Scenario: Estado vazio orienta a próxima ação
- **GIVEN** uma listagem sem resultados
- **WHEN** há filtros ativos
- **THEN** o estado vazio centralizado oferece «Limpar filtros»; sem filtros, informa a ausência de casos em processamento e oferece «Novo Encaminhamento»

#### Scenario: Card compacto permanece utilizável no mobile
- **GIVEN** um card com nome longo, múltiplos procedimentos e ação
- **WHEN** a lista é exibida em viewport de 390 px
- **THEN** as regiões empilham, badges quebram linha, «Ver detalhes» ocupa a largura disponível com alvo mínimo de 44 px e não há overflow horizontal

#### Scenario: Lista mostra casos da equipe com grupo e identificação

- **GIVEN** casos ativos criados por dois usuários NIR diferentes
- **WHEN** qualquer um deles abre «Casos em Processamento»
- **THEN** vê todos os casos ativos da equipe com grupo declarado, status e identificação do paciente

#### Scenario: Filtro por grupo SUREM compõe por AND

- **GIVEN** casos ativos com grupos distintos
- **WHEN** o NIR filtra por nº (≥3 chars), status e grupo `neurointervencao`
- **THEN** apenas os casos que atendem a todos os critérios são listados em página cheia e partial

#### Scenario: Detalhe retido por divergência exibe grupo declarado e detectados

- **GIVEN** um caso retido em `LLM_EXTRACTING` por divergência entre grupo declarado e procedimentos detectados
- **WHEN** o NIR abre o detalhe
- **THEN** vê o grupo declarado, os procedimentos detectados com rótulos legíveis e o formulário de confirmação por grupo
### Requirement: Confirmação explícita do procedimento pelo NIR

Qualquer usuário com papel ativo `nir` SHALL poder manter ou trocar o grupo de entrada de um caso novo retido por divergência (de qualquer criador), escolhendo exatamente 1 dos 7 grupos SUREM. A ação SHALL exigir leitura confirmada e justificativa não vazia de até 500 caracteres, além de revisão e fonte vigentes, solicitando reprocessamento completo do mesmo caso sem novo upload.

#### Scenario: Manter procedimento original é permitido
- **GIVEN** caso novo com A declarado e B detectado
- **WHEN** o NIR mantém A, justifica e confirma leitura
- **THEN** a confirmação é aceita e solicita reprocessamento completo para A, sem exigir diferença de seleção

#### Scenario: Escolher procedimento não detectado é permitido
- **GIVEN** caso novo com A declarado e B detectado
- **WHEN** o NIR escolhe C válido, não detectado, justifica e confirma leitura
- **THEN** C torna-se o único procedimento declarado para análise no mesmo caso, sem modificar o relatório

#### Scenario: Seleção e consentimento são validados no servidor
- **GIVEN** revisão elegível
- **WHEN** o POST omite leitura, não informa seleção, envia tipo desconhecido, envia múltiplos tipos ou justificativa vazia, apenas espaços, com NUL ou acima de 500 caracteres
- **THEN** nada é confirmado, alterado ou enfileirado e a tela informa o erro

#### Scenario: Limite da justificativa é aceito
- **GIVEN** seleção única válida e leitura confirmada
- **WHEN** a justificativa após remoção de espaços nas extremidades tem exatamente 500 caracteres
- **THEN** a confirmação é aceita sem truncamento silencioso

#### Scenario: Revisão ou fonte obsoleta exige reabrir o caso
- **GIVEN** formulário aberto antes de mudança da revisão, dos bytes/texto da fonte principal, do texto anonimizado ou do mapa de pseudônimos
- **WHEN** o NIR submete a confirmação antiga
- **THEN** a ação é recusada com 400, sem confirmação, job ou mudança de estado; revisão obsoleta com fonte íntegra orienta reabrir, enquanto fonte/texto anonimizado/mapa inconsistente orienta suporte; nome de arquivo igual não autoriza conteúdo diferente

#### Scenario: Apenas criador com papel ativo NIR confirma
- **GIVEN** usuário com papel ativo não NIR
- **WHEN** tenta o POST direto
- **THEN** acesso é negado sem confirmação, mutação ou dispatch

#### Scenario: Formulário funciona sem JavaScript
- **GIVEN** revisão elegível com JavaScript indisponível
- **WHEN** o NIR escolhe no select canônico, justifica e confirma leitura
- **THEN** o servidor recebe o tipo selecionado e processa a mesma confirmação

#### Scenario: Erro de formulário preserva tentativa sem consentimento implícito
- **GIVEN** submissão inválida da revisão
- **WHEN** a página é reexibida
- **THEN** seleção e justificativa são preservadas e escapadas, os erros ficam visíveis e a leitura não é marcada automaticamente

#### Scenario: NIR não-criador confirma procedimento da equipe

- **GIVEN** um caso novo retido por divergência criado por outro usuário NIR
- **WHEN** um NIR diferente confirma leitura, seleção e justificativa
- **THEN** a confirmação é aceita e o reprocessamento é solicitado, com o NIR operador como ator do evento

#### Scenario: Manter grupo original é permitido

- **GIVEN** caso retido com grupo declarado `cardiologia` e procedimento detectado fora do grupo
- **WHEN** o NIR confirma `cardiologia`, justifica e confirma leitura
- **THEN** a confirmação é aceita e solicita reprocessamento completo para `cardiologia`

#### Scenario: Trocar para outro grupo SUREM é permitido

- **GIVEN** caso retido com grupo `cardiologia` e detecção compatível com `neurointervencao`
- **WHEN** o NIR seleciona `neurointervencao`, justifica e confirma leitura
- **THEN** `declared_group` é atualizado para `neurointervencao` e o caso é reprocessado no mesmo caso

#### Scenario: NIR não-criador confirma grupo da equipe

- **GIVEN** um caso retido criado por outro usuário NIR
- **WHEN** um NIR diferente confirma leitura, grupo e justificativa
- **THEN** a confirmação é aceita e o reprocessamento é solicitado com o NIR operador como ator
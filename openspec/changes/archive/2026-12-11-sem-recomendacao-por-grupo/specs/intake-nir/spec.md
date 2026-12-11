# Spec Delta

## MODIFIED Requirements

### Requirement: Confirmação explícita do procedimento pelo NIR

Qualquer usuário com papel ativo `nir` SHALL poder manter ou trocar o grupo de entrada de um caso novo retido por divergência (de qualquer criador), escolhendo exatamente 1 dos 7 grupos SUREM. A ação SHALL exigir leitura confirmada e justificativa não vazia de até 500 caracteres, além de revisão e fonte vigentes, solicitando reprocessamento completo do mesmo caso sem novo upload. A confirmação SHALL ser a decisão final sobre o grupo: o reprocessamento recomenda apenas exames do grupo confirmado ou abre «Sem recomendação» nele, sem nova retenção por divergência.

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

#### Scenario: Revisão explica o desfecho de cada escolha

- **GIVEN** caso retido por divergência em grupo que não seja Radiointervenção, com detecção fora do grupo
- **WHEN** o NIR abre o card de revisão
- **THEN** o card informa que, mantendo ou trocando o grupo, o caso recomendará apenas os exames do grupo confirmado e, sem nenhum exame do grupo na nova extração, seguirá «Sem recomendação» para a fila médica desse grupo — e que Radiointervenção é escolha do NIR, nunca do sistema

#### Scenario: Radiointervenção retém apenas com exame cadastrado de fora

- **GIVEN** caso declarado em `radiointervencao` cuja extração detectou exame catalogado de outro grupo e nenhum exame de Radiointervenção
- **WHEN** o NIR abre o detalhe
- **THEN** o caso aparece retido por divergência, o card lista os exames detectados de outro grupo e o select vem pré-selecionado em `radiointervencao`, permitindo manter ou trocar

#### Scenario: Confirmação mantida sem exame do grupo não volta a reter

- **GIVEN** NIR confirmou o grupo G e a nova extração não encontra exame de G
- **WHEN** o reprocessamento é concluído
- **THEN** o caso segue para a fila médica de G com uma linha «Sem recomendação», sem nova retenção, e o detalhe do NIR mostra o grupo mantido e o rótulo da linha

#### Scenario: Detalhe do NIR mostra a linha Sem recomendação do grupo

- **GIVEN** caso com desfecho «Sem recomendação» em um grupo
- **WHEN** o NIR abre o detalhe ou a lista «Casos em Processamento»
- **THEN** vê o grupo do caso (o informado ou confirmado) e a linha «Sem recomendação» com o rótulo derivado da detecção, sem indicação de troca de grupo pelo sistema

# Proposal

## Why

Em 2026-12-10 a produção derrubou para `FAILED` um caso que o NIR havia
recém-confirmado: o pipeline gerou normalmente o resumo **«Sem recomendação»**
(estado `sem_recomendacao`, criado para o procedimento `nao_catalogado` pela
change `grupos-exames-surem`) e, na última guarda antes da fila médica, o
predicado de completude `is_processing_complete` recusou o caso com o motivo
`procedure_review_incomplete`, porque **as duas listas fechadas de valores
admitidos nesse predicado nunca receberam o terceiro estado**. O defeito é
determinístico e atinge **todo caso novo cujo conjunto efetivo contenha
`nao_catalogado`** — tanto pela via automática (entrada em Radiointervenção com
detecção `nao_catalogado`, que hoje deveria seguir sem rodada do NIR) quanto
pela via pós-confirmação do NIR. Na base de produção no dia do incidente era o
único caso nessa situação (27 casos, 19 sob o contrato de revisão, 1 `FAILED`),
ou seja: o primeiro paciente que chegou a «Sem recomendação» parou em
«Pendente: suporte».

## What Changes

- **Correção de guarda (bug):** `is_processing_complete` passa a admitir
  `sem_recomendacao` como valor válido de `recommendation` (por procedimento),
  de `suggestion` (por procedimento) e de `suggestion` do agregado, mantendo
  todas as demais exigências (extração com `pedido`, resumo não vazio, chaves
  de policy/sugestões cobrindo **exatamente** o conjunto efetivo, agregado
  consistente com os procedimentos).
- **Coerência policy × sugestão por procedimento:** a sugestão
  `sem_recomendacao` só é admitida para procedimento cuja policy **também**
  emitiu `sem_recomendacao` (e vice-versa); para procedimento com recomendação
  determinística, a sugestão continua tendo de ser `aceitar` ou `recusar`. Um
  `sem_recomendacao` inventado pelo LLM2 para procedimento catalogado segue
  sendo recusado (fail-closed, como hoje).
- **Regra de consistência do agregado** alinhada à do LLM2: qualquer
  `recusar` ⇒ agregado `recusar`; senão, qualquer `sem_recomendacao` ⇒
  agregado `sem_recomendacao`; senão `aceitar`.
- Um único ponto de correção: os quatro consumidores do predicado
  (orquestrador, atomic final da reapresentação, operação pública
  `complete_llm_summarization` e página/POST do médico) herdam a correção —
  nenhum deles é alterado.
- **Testes:** RED→GREEN no predicado puro e numa jornada ponta a ponta (caso
  marcado com `nao_catalogado` chegando a `AWAITING_DOCTOR` e sendo decidível).
- **Operação:** nota de deploy (release sem migration e sem seed) e registro
  da decisão de recuperação do caso afetado (ver design, D3).
- **Fora de escopo:** qualquer mudança no modelo de grupos, no fallback
  catch-all, na policy, nos prompts ou na FSM — são objeto da change
  `sem-recomendacao-por-grupo`.

## Capabilities

### New Capabilities

(nenhuma)

### Modified Capabilities

- `llm-pipeline`: o requisito «Processamento assíncrono no cluster llm»
  passa a declarar explicitamente que `sem_recomendacao` **é** análise completa
  para a chegada a `AWAITING_DOCTOR` (não é ausência de análise nem aprovação).
- `doctor-decision`: o requisito «Avaliação médica corresponde ao procedimento
  confirmado e analisado» passa a declarar que caso novo com análise completa
  em `sem_recomendacao` é trabalhável (página de decisão e POST), mantendo a
  recusa de casos incompletos.

## Impact

- **Código:** `apps/cases/procedure_review.py` (constantes
  `_POLICY_RECOMMENDATIONS`/`_LLM_SUGGESTIONS` e regra do agregado em
  `is_processing_complete`). Nenhum outro módulo de produção muda.
- **Testes:** `apps/cases/tests/test_procedure_review.py` (predicado),
  `apps/pipeline/tests/` (jornada do orquestrador até `AWAITING_DOCTOR`),
  `apps/doctor/tests/` (decidibilidade).
- **Banco de dados:** sem migration, sem seed, sem mudança de prompt — deploy
  direto de imagem.
- **Dados de produção:** o caso já em `FAILED` **não** se recupera sozinho com
  o deploy (a FSM só sai de `FAILED` por encerramento administrativo); a
  recuperação é operacional e está decidida em `design.md` (D3).
- **Risco clínico/operacional:** baixo — a guarda continua exigindo artefatos
  completos e coerentes com o conjunto efetivo, e passa a cruzar o estado da
  policy com a sugestão por procedimento; apenas o estado que a policy e o LLM2
  **já produzem de forma determinística** (`sem_recomendacao`) deixa de ser
  tratado como análise ausente.

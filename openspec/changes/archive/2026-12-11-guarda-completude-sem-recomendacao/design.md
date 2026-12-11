# Design

## Context

Ver `proposal.md` — Why. Aqui só o estado atual necessário para entender a
correção.

**O terceiro estado.** A change `grupos-exames-surem` (slice 005, commit
`b5d7a70`) introduziu `sem_recomendacao` em dois pontos produtores:

- `apps/pipeline/policy.py::evaluate_preop_policy` — quando o perfil não tem
  seção de critérios (`criteria_section is None`, hoje só `nao_catalogado`),
  a recomendação é obrigatoriamente `sem_recomendacao`, mantendo os requisitos
  gerais informativos;
- `apps/pipeline/llm2_service.py::_final_suggestions` / `_aggregate` — quando a
  policy traz `sem_recomendacao`, a sugestão persistida do procedimento é
  `sem_recomendacao`; o agregado é `recusar` se houver alguma recusa, senão
  `sem_recomendacao` se houver alguma, senão `aceitar`.

**A guarda que ficou para trás.** `apps/cases/procedure_review.py::
is_processing_complete(case)` é o predicado estrutural de completude dos casos
marcados pelo contrato de revisão de procedimento (todo caso criado desde a
change `confirm-nir-procedure-review` é marcado). Entre outras checagens, ele
exige que os valores de `recommendation`, `suggestion` (por procedimento) e
`suggestion` do agregado pertençam a duas listas fechadas:

```python
_POLICY_RECOMMENDATIONS = frozenset({"recomenda_aceitar", "recomenda_recusar"})
_LLM_SUGGESTIONS = frozenset({"aceitar", "recusar"})
```

e que o agregado seja `"recusar"` se algum procedimento recusar, senão
`"aceitar"`. `sem_recomendacao` não consta de nenhuma das duas listas ⇒ o
predicado devolve `False` para **qualquer** caso cujo conjunto efetivo contenha
`nao_catalogado`.

**Onde o predicado é consumido (4 sites, nenhum alterado por esta change):**

| Site | Efeito quando o predicado é `False` |
|---|---|
| `apps/pipeline/orchestrator.py::_assert_processing_complete` (antes do atomic final) | `LlmPipelineError("procedure_review_incomplete")` → `fail_processing` → `FAILED` |
| `apps/cases/reappearance.py::finalize_summarization` (revalidação sob lock) | `FinalizationOutcome("failed")` → mesmo `FAILED` |
| `apps/cases/models.py::Case.complete_llm_summarization` | `TransitionNotAllowed` (defesa em profundidade) |
| `apps/doctor/views.py::case_decide` (GET e POST) | mensagem «processamento inconsistente», sem formulário |

**Evidência de produção (2026-12-10, trilha de eventos, sem identificadores):**

| UTC | Evento | Fato |
|---|---|---|
| 15:14:25 | `CASE_PROCEDURES_DECLARED` + `CASE_PROCEDURE_REVIEW_ENABLED` | caso criado no grupo `neurointervencao`, marcado |
| 15:15:52 | `CASE_LLM1_COMPLETED` → `CASE_GATE_PROCEDURE_DIVERGENCE` | LLM1 detectou `nao_catalogado` (fora do grupo) → retido para o NIR |
| 15:21:02 | `CASE_PROCEDURE_REVIEW_CONFIRMED` → `…REPROCESSING_REQUESTED` | NIR **manteve** o grupo `neurointervencao` |
| 15:22:18 | `CASE_LLM1_COMPLETED` → `…REVIEW_APPLIED` (`fallback_catch_all: true`) | nova extração idêntica → fallback para `radiointervencao` + `nao_catalogado` |
| 15:22:18 | `CASE_POLICY_EVALUATED` | `nao_catalogado: sem_recomendacao` (3 alertas informativos) |
| 15:22:26 | `CASE_LLM2_COMPLETED` | sugestão e agregado `sem_recomendacao`; resumo gravado (786 caracteres) |
| 15:22:26 | `CASE_STATUS_FAILED` (`reason: procedure_review_incomplete`) | guarda de completude recusou |

Log do worker: `orchestrator.py:448 → :190 _assert_processing_complete →
LlmPipelineError`. Reavaliação do predicado sobre a linha do caso, em
produção, confirmou que **todas** as demais condições passam (marcado, extração
com `pedido`, resumo preenchido, chaves de policy/sugestões = conjunto efetivo)
e falham exatamente os três valores `sem_recomendacao`.

**Alcance.** Como todo caso novo é marcado, o defeito atinge 100% dos casos
cujo conjunto efetivo contenha `nao_catalogado`: (i) via automática — entrada
em `radiointervencao` com detecção `nao_catalogado`, que não deveria sequer
passar pelo NIR; (ii) via fallback catch-all pós-confirmação em qualquer outro
grupo. Na data do incidente era o único caso nessa situação na base de
produção (27 casos; 19 marcados; 1 `FAILED`).

## Goals / Non-Goals

**Goals:**

- `sem_recomendacao` ser reconhecido como análise completa em toda a cadeia,
  com um único ponto de correção.
- Manter intacta a severidade da guarda para ausência real de artefatos
  (extração sem `pedido`, resumo vazio, chaves fora do conjunto efetivo,
  agregado incoerente).
- Prova de regressão em dois níveis: predicado puro e jornada ponta a ponta.

**Non-Goals:**

- Qualquer mudança no modelo de grupos / fallback catch-all / policy / prompts
  / FSM — change `sem-recomendacao-por-grupo`.
- Recuperação automática de casos já `FAILED` (ver D3).
- Página de decisão ou presenter: já exibem «Sem recomendação» corretamente
  para `nao_catalogado` (`_RECOMMENDATION_LABELS`/`_SUGGESTION_LABELS`); nada a
  mudar.

## Decisions

### D1. Corrigir no predicado, não nos consumidores

As duas listas fechadas e a regra do agregado moram em `is_processing_complete`;
os quatro consumidores só leem o resultado booleano. Corrigir ali conserta os
quatro caminhos de uma vez e impede drift entre eles.

*Alternativa rejeitada:* tratar `sem_recomendacao` como caso especial no
orquestrador (`if reason == ...: pass`) — deixaria o atomic final da
reapresentação, a operação pública do model e a página do médico divergindo do
orquestrador (o médico continuaria vendo «processamento inconsistente»).

### D2. Domínio admitido, coerência policy × sugestão e regra do agregado espelham o LLM2

- `recommendation ∈ {recomenda_aceitar, recomenda_recusar, sem_recomendacao}`;
- `suggestion` (procedimento e agregado) ∈ `{aceitar, recusar, sem_recomendacao}`;
- **coerência por procedimento:** `suggestion == sem_recomendacao` **se e só
  se** `recommendation == sem_recomendacao`; procedimento com recomendação
  determinística exige sugestão `aceitar` ou `recusar`. Motivo: o schema do
  LLM2 (`Llm2Suggestion`) admite `sem_recomendacao` para **qualquer** tipo e a
  reconciliação final (`_final_suggestions`) preserva a sugestão do LLM quando
  a policy recomenda aceitar — sem esse cruzamento, um `sem_recomendacao`
  escolhido pelo LLM para procedimento catalogado substituiria uma
  recomendação determinística existente. A guarda mantém o comportamento
  fail-closed atual para esse artefato;
- agregado consistente = **`recusar` se algum procedimento recusar; senão
  `sem_recomendacao` se algum procedimento estiver em `sem_recomendacao`; senão
  `aceitar`** — exatamente a função `_aggregate` do `llm2_service`.

Todas as outras checagens permanecem byte a byte (marcador, ausência de
retenção, conjunto efetivo não vazio, `pedido` presente, resumo não vazio,
chaves de policy/sugestões iguais ao conjunto efetivo).

*Alternativa rejeitada:* dispensar a checagem do agregado quando houver
`sem_recomendacao` — reduziria a guarda sem ganho; a regra acima é determinística
e já é a do produtor. *Alternativa rejeitada:* estender só as listas fechadas,
sem o cruzamento com a policy — admitiria sugestão `sem_recomendacao` do LLM
sobre recomendação determinística.

### D3. Caso afetado em produção: recuperação operacional, sem transição nova

`FAILED` só sai por encerramento administrativo (16 estados → `CLEANED`); não
há transição de retorno ao pipeline e esta change não cria uma (guardrail do
projeto: transições novas só com decisão de design explícita). Para o **caso
único** afetado, o caminho recomendado é o operacional já existente, **após o
deploy desta correção**:

1. supervisor encerra administrativamente o caso `FAILED` (motivo: falha de
   processamento por guarda de completude, corrigida);
2. o NIR faz o **reenvio corrigido** do relatório (mesmo PDF), que cria um caso
   novo e o processa pelo pipeline completo (~2–3 min; 1 nova chamada LLM1 e
   1 de LLM2). Pelo comportamento vigente (até a change
   `sem-recomendacao-por-grupo`), o caso novo seguirá: retenção por divergência
   → confirmação do NIR → fallback para `radiointervencao`/`nao_catalogado` →
   fila de radiologia com «Sem recomendação».

*Alternativas registradas:* (b) aguardar a change `sem-recomendacao-por-grupo`
e refazer o caso pelo mesmo caminho operacional, só que **após o deploy dela**
— o caso novo nasce no grupo informado e segue as regras novas (retenção →
confirmação do NIR → «Sem recomendação» na fila do grupo); (c) criar uma
transição `FAILED → LLM_SUMMARIZING` e um comando de recuperação que conclua o
processamento **sem novas chamadas de LLM** a partir dos artefatos já
persistidos — rejeitado aqui por ampliar o blast radius de uma correção urgente
(FSM + comando + testes de recuperação) por um único caso.

> **Decisão do dono pendente de confirmação:** (a) agora vs. (b) aguardar. As
> tasks desta change não dependem dela (o passo operacional não é código).

### D4. Release sem migration e sem seed

Nenhum modelo, prompt ou dado muda. Deploy = puxar a imagem e subir web +
workers (`docs/runbook-deploy-producao.md` §3, pulando o passo 5). Rollback =
repin da imagem anterior.

## Risks / Trade-offs

- [Aceitar `sem_recomendacao` enfraquecer a guarda contra casos realmente incompletos] → não enfraquece: o predicado continua exigindo chaves de policy/sugestões **exatamente** iguais ao conjunto efetivo, resumo não vazio, `pedido` presente e agregado coerente; o domínio de valores passa a ser o que policy/LLM2 produzem, com o cruzamento policy × sugestão (D2) fechando o caminho de um `sem_recomendacao` escolhido pelo LLM.
- [Algum outro consumidor ter lista fechada própria] → varredura: `_RECOMMENDATION_LABELS`/`_SUGGESTION_LABELS` (doctor) e `case_labels` já contemplam o estado; `closure._denial_items` lê `refusal_reasons`/`doctor_reason`, não a recomendação. Teste de jornada cobre médico e encerramento por negativa.
- [Reprocessamento do caso afetado pelo caminho operacional repetir a divergência] → esperado e auditado: o NIR verá a mesma retenção e confirmará de novo; o resultado será «Sem recomendação» em radiologia até a change do modelo de grupos.
- [LLM2 devolver `sem_recomendacao` para procedimento catalogado] → o schema do LLM2 admite o valor para qualquer tipo e a reconciliação final preserva a sugestão do LLM quando a policy recomenda aceitar; com D2 a guarda **não** aceita esse artefato (`FAILED` auditável, fail-closed como hoje). Endurecer o produtor (descartar `sem_recomendacao` do LLM para procedimento com policy determinística) fica para a change `sem-recomendacao-por-grupo`, que toca o mesmo módulo.

## Migration Plan

1. Merge da correção com o quality gate completo verde (ruff, format, mypy,
   pytest) e release (`v0.1.34`, sem migrations/seeds — changelog «deploy
   direto»).
2. Deploy pelo runbook (pull + `--profile workers up -d`); pós-checks padrão.
3. Smoke: caso `nao_catalogado` de teste em homologação chega a
   `AWAITING_DOCTOR` com «Sem recomendação» — em produção, o primeiro caso real
   dessa via valida o fix.
4. Proceder com a recuperação do caso afetado conforme D3 (decisão do dono).
5. Rollback: repin da imagem anterior (`v0.1.33`); sem schema envolvido.

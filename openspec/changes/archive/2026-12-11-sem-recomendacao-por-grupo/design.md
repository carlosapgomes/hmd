# Design

## Context

Ver `proposal.md` — Why e o modelo pretendido. Aqui, apenas o estado atual que
condiciona a solução e as decisões técnicas.

**Onde o comportamento atual vive.**

| Peça | Papel hoje |
|---|---|
| `apps/pipeline/procedure_reconciliation.py::reconcile_group_with_detected` | classifica a detecção em `in_group`/`out_of_group`; `has_divergence = not detected or out_of_group` (binário); `nao_catalogado` só é compatível com `radiointervencao` |
| `apps/pipeline/llm1_service.py::run_llm1_extraction` (ramo `is_grouped`) | **entrada:** sem divergência materializa os detectados; com divergência retém (`manual_review_*` + `CASE_GATE_PROCEDURE_DIVERGENCE`). **pós-confirmação vigente:** `compatible = reconciliation.in_group`; se houver, materializa e grava `CASE_PROCEDURE_REVIEW_APPLIED`; senão executa o **fallback catch-all**: reescreve `Case.declared_group = "radiointervencao"`, materializa `nao_catalogado` e grava `APPLIED` com `fallback_catch_all: true` |
| `apps/pipeline/orchestrator.py::process_case_pipeline` | decide por `Llm1ExtractionResult.has_divergence` (suprimido quando há confirmação vigente); retém ou avança para LLM2; guarda de completude antes do atomic final |
| `apps/cases/procedure_review.py` | validade da confirmação (tolerância `fallback_applied` para casos que o fallback já moveu de grupo); `build_doctor_confirmation_notice`; `event_detail_lines`; `is_processing_complete` |
| `apps/cases/routing.py`, `apps/doctor/access.py` | roteamento M:N **por tipo**; `nao_catalogado → radio` (seed). Predicado de acesso por caso (`can_access_case`) e **cinco filtros SQL** independentes que repetem `procedures__procedure_type__in=allowed_types`: `_accessible_cases`, `_decided_today_cases`, `_pending_counts_by_subtype` (doctor/views), `queue_counters` (accounts/context_processors), além do re-check por card |
| `apps/doctor/forms.py`, `apps/doctor/views.py`, `apps/scheduler/*` | rótulos de especialidade por linha: doctor usa o M:N do tipo; agendador usa `profile.doctor_subtipo` fixo (`nao_catalogado → radio`) |
| `apps/pipeline/llm2_service.py` | `_final_suggestions`/`_aggregate` (policy prevalece; `sem_recomendacao` só quando a policy emite — mas o **schema** `Llm2Suggestion` aceita `sem_recomendacao` para qualquer tipo e o ramo `else` preserva a sugestão do LLM); `_review_context` nomeia `effective[0]` (para grupo, sai `nao_catalogado`) |
| `templates/intake/case_detail.html`, `templates/doctor/_case_cards.html`, `templates/accounts/manual.html` | card de revisão do NIR, aviso médico, manual |

**Restrições herdadas.**

- Catálogo fechado em código: 14 tipos + `nao_catalogado` (`catalog_problems()`,
  `EXPECTED_PROCEDURE_COUNT`), grupos fechado em 7 (`EXPECTED_GROUP_COUNT`,
  catch-all único `radiointervencao`).
- FSM fechada em 17 estados; transições novas só com decisão de design
  explícita — esta change não adiciona nenhuma.
- Todo caso novo é marcado pelo contrato de revisão (`CASE_PROCEDURE_REVIEW_ENABLED`),
  logo a guarda `is_processing_complete` vale para todos eles.
- Eventos e payloads são PHI-free (códigos, contagens, classificação); a
  justificativa livre do NIR nunca vai ao LLM.
- `CaseProcedure.custom_label` tem 120 caracteres; `procedure_type` 20.
- O fluxo legado (`declared_group == ""`, reconciliação por procedimento
  declarado) e os casos históricos não mudam.
- **Dependência:** `guarda-completude-sem-recomendacao` (sem ela, todo caso
  «Sem recomendação» falha na guarda de completude).

**O caso de produção (2026-12-10).** Grupo `neurointervencao`, detecção
`nao_catalogado` nas duas extrações, NIR manteve o grupo; o fallback moveu o
caso para `radiointervencao`/`nao_catalogado` (e a guarda o derrubou). Sob o
modelo novo ele teria ficado em `neurointervencao`, com uma linha «Sem
recomendação — <nome extraído>», na fila neurológica.

## Goals / Non-Goals

**Goals:**

- Uma **função pura** de resolução por grupo que encode a tabela de decisão do
  dono (entrada e pós-confirmação), consumida pelo pipeline e testada como
  matriz exaustiva.
- O pipeline **nunca** reescreve `declared_group`.
- «Sem recomendação» como desfecho de caso de ponta a ponta: linha única
  decidível, rótulo derivado da detecção, trilha com o gatilho, policy/LLM2 em
  `sem_recomendacao`, fila médica **do grupo**.
- Predicado de acesso à fila médica com **fonte única** (fila, contadores,
  «Decididos Hoje», detalhe, POST), estendido à linha «Sem recomendação» por
  grupo.
- Zero mudança de schema, de prompts e de FSM.

**Non-Goals:**

- Tabela grupo→especialidade editável no Admin (a derivação pelo M:N de
  procedimentos basta; pode vir depois).
- Rótulo da linha agregada `nao_catalogado` no painel («Não catalogado /
  Outros») — continua agregando as linhas «Sem recomendação».
- Recuperação automática de casos `FAILED` ou conversão de casos já resolvidos
  pelo fallback antigo (ver D11).
- Mudanças no fluxo legado, em prompts, em seções clínicas ou no formulário de
  confirmação do NIR (que continua com os 7 grupos).

## Decisions

### D1. Regras de resolução em uma função pura

Nova função em `apps/pipeline/procedure_reconciliation.py`:

```python
resolve_group_detection(declared_group, detected, *, confirmed, uncataloged_name="") -> GroupResolution
# GroupResolution: action ∈ {"recommend", "retain", "sem_recomendacao"}
#                  group, effective (tipos efetivos), in_group, out_of_group,
#                  uncataloged (bool), ignored (tipos detectados fora da análise),
#                  label_names (nomes canônicos para o rótulo da linha)
```

Classificação: `in_group` = detectados catalogados ∈ grupo; `out_of_group` =
detectados catalogados ∉ grupo; `uncataloged` = `nao_catalogado` detectado.

| Rodada | Condição (avaliada em ordem) | `action` | `effective` |
|---|---|---|---|
| Entrada, G ≠ catch-all | `out_of_group` ∅ ∧ ¬`uncataloged` ∧ `in_group` ≠ ∅ | `recommend` | `in_group` |
| Entrada, G ≠ catch-all | qualquer outra | `retain` | — |
| Entrada, G = catch-all | `in_group` ≠ ∅ | `recommend` | `in_group` ∪ (`nao_catalogado` se `uncataloged`) |
| Entrada, G = catch-all | `in_group` = ∅ ∧ `out_of_group` ≠ ∅ | `retain` | — |
| Entrada, G = catch-all | `in_group` = ∅ ∧ `out_of_group` = ∅ | `sem_recomendacao` | `("nao_catalogado",)` |
| Pós-confirmação, G ≠ catch-all | `in_group` ≠ ∅ | `recommend` | `in_group` |
| Pós-confirmação, G = catch-all | `in_group` ≠ ∅ | `recommend` | `in_group` ∪ (`nao_catalogado` se `uncataloged`) |
| Pós-confirmação, qualquer G | caso contrário (inclui só `nao_catalogado` ou nada) | `sem_recomendacao` | `("nao_catalogado",)` |

Leitura: pós-confirmação = "recomenda o que está dentro, ignora o resto; sem
nada dentro, «Sem recomendação» no grupo confirmado". `nao_catalogado`
sozinho é sempre «Sem recomendação» (com o nome extraído como rótulo); só
acompanha um `recommend` quando há exame catalogado do grupo.

`ignored` = detectados que não entraram em `effective` (na entrada do
catch-all: `out_of_group`; em qualquer `recommend` pós-confirmação: o que
sobrar). `has_divergence` do resultado do LLM1 passa a ser `action == "retain"`.

*Racional:* uma única tabela, sem ramos espalhados entre `llm1_service` e
`orchestrator`; a matriz de testes cobre cada linha da tabela e as fronteiras
(detecção mista, vazio, só `nao_catalogado`, 2 de outro grupo).
*Alternativa rejeitada:* manter `reconcile_group_with_detected` e acrescentar
os casos especiais em `llm1_service` — reproduz o padrão que gerou o fallback
não desejado (decisão de produto escondida em ramo de serviço).

### D2. A linha «Sem recomendação» é uma row `nao_catalogado` com rótulo

Materialização (reuso de `_materialize_group_procedures`):

- `CaseProcedure(procedure_type="nao_catalogado", custom_label=<rótulo>,
  declared_by_nir=True)` — é a **única** row declarada do caso, logo é o
  conjunto efetivo para policy, LLM2, guarda de completude, formulário médico,
  prior-case e reapresentação.
- `detection_status` da row: `detected` se o LLM1 devolveu `nao_catalogado`;
  senão `not_detected` (o fato "detectado × declarado" continua por row).
- Detecções fora do grupo: rows `declared_by_nir=False`, `detection_status=detected`
  (auditoria; nunca decidíveis). Demais rows preexistentes: não declaradas e
  `not_detected`.
- `Case.declared_group` **não** é escrito pelo pipeline.

**Rótulo (`custom_label`):**
- Quando `action == "sem_recomendacao"`: nomes das detecções na ordem canônica
  — catalogados pelo rótulo do catálogo, `nao_catalogado` pelo
  `procedimento_nao_catalogado_nome` extraído (ou o rótulo padrão do tipo se
  vier vazio) — unidos por `" + "`; sem detecção, o rótulo do grupo. Limite de
  120 caracteres: truncagem em 117 + `"…"` (determinística, testada).
- Quando `action == "recommend"` no catch-all com `in_group` ≠ ∅ e `uncataloged`
  verdadeiro: a linha `nao_catalogado` usa apenas o `uncataloged_name` extraído
  (nunca concatenado com `in_group`).
- Em `_materialize_group_procedures`, `custom_label` na row `nao_catalogado` deve
  ser sempre sobrescrito (inclusive se vier vazio) para não reter rótulo
  obsoleto de extração anterior.

*Por que `nao_catalogado` e não um tipo novo:* todo o downstream (policy sem
seção, prompt `proc.nao_catalogado`, presenter «Sem recomendação», formulário,
`_denial_items`, painel, exclusão de reapresentação) já trata o tipo; o
catálogo fechado não cresce; `catalog_problems()` segue íntegro.
*Alternativas rejeitas:* (a) um tipo sintético por grupo — quebra o contrato
14+1 e obriga catálogo, prompts e seções; (b) uma row por procedimento do
grupo com flag de "sem recomendação" no caso — contradiz a decisão do dono
("uma única linha") e multiplicaria campos de decisão; (c) coluna nova em
`Case` — segunda autoridade além das rows (violaria o design D2 do
`case-core`).

**Exibição:** toda row `nao_catalogado` é «Sem recomendação» por construção
(perfil sem seção de critérios); nas superfícies do NIR, do médico e do
agendador a linha aparece como «Sem recomendação — <rótulo>» (helper único de
rótulo de exibição, ao lado de `safe_procedure_label`), para que "Cateterismo
cardíaco" não seja lido como procedimento catalogado em análise. A resposta
final de negativa ao NIR (`_denial_items`) mantém o nome puro — é informação
útil ao NIR sobre o que foi detectado (ver Open Questions).

**PHI:** o rótulo é o nome do exame extraído pelo LLM1 do texto **anonimizado**
(mesmo contrato do `custom_label` atual: rótulo clínico do pedido, sem
identificadores); o assert de tokens (`_assert_tokens_only`) e a varredura de
vazamento do artefato continuam valendo antes de qualquer persistência.

### D3. Trilha: evento dedicado e `APPLIED` com desfecho

- **Novo tipo** `CASE_PROCEDURE_SEM_RECOMENDACAO` ("Sem recomendação aberta no
  grupo"), gravado pelo pipeline quando `action == "sem_recomendacao"`:
  `payload = {declared_group, trigger: "entry_catch_all" | "confirmed",
  detected: [<códigos na ordem canônica>], confirmation_event_id?}` — sem
  rótulo, sem texto clínico, sem justificativa. O anti-drift de
  `event_trail.py` (rótulo + badge para todo tipo) força o registro.
- `CASE_PROCEDURE_REVIEW_APPLIED` pós-confirmação passa a carregar
  `outcome: "recommend" | "sem_recomendacao"`, `confirmed_group`,
  `effective_procedures`, `automatic_procedures` (exatamente a detecção do
  LLM1, como hoje) e `ignored_procedures`; **deixa de emitir**
  `fallback_catch_all`/`resolved_group`.
- `event_detail_lines` (painel): para `outcome = sem_recomendacao` ⇒
  «Sem recomendação em <grupo>: nenhum exame do grupo detectado na nova
  extração. Ignorados: …»; para `recommend` com ignorados ⇒ «Conjunto em
  análise: …. Ignorados (fora do grupo): …»; o evento novo ⇒ «Sem recomendação
  aberta em <grupo> (gatilho). Detectados: …».
- `validate_confirmation` mantém a tolerância de leitura ao `fallback_applied`
  **histórico** (casos já movidos pelo fallback antigo não são convertidos);
  nenhum caminho novo a produz.

### D4. Roteamento médico pelo grupo — predicado único

Em `apps/cases/routing.py`:

```python
get_specialties_for_group(group_slug) -> frozenset[str]
    # consulta única ProcedureSpecialtyRouting.objects.filter(procedure_type__in=group_types);
    # (+ nao_catalogado quando o grupo é catch-all); fallback {radio} só se a união for vazia
get_groups_for_specialties(specialties) -> frozenset[str]   # grupos com interseção não vazia
specialties_for_declared_row(declared_group, procedure_type) -> frozenset[str]
    # nao_catalogado em caso COM grupo ⇒ get_specialties_for_group(declared_group);
    # demais casos ⇒ get_specialties_for_procedure(procedure_type)
```

Em `apps/doctor/access.py`, o `DoctorAccess` passa a expor **duas formas do
mesmo predicado**, apoiadas por um construtor SQL único parametrizado por
especialidades (`cases_for_specialties_q(specialties)`):

- (i) `cases_for_specialties_q(specialties) -> Q` / `DoctorAccess.access_q(types_by_subtype) -> Q | None` —
  filtro SQL com três cláusulas em OU (em um único `.filter(q1 | q2 | q3)` o
  Django reutiliza o join em `procedures` para a mesma row, ou via
  `Exists(CaseProcedure.objects.filter(case=OuterRef("pk"), ...))`, evitando
  ambiguidade e `.distinct()`):
  - por tipo: `procedures__declared_by_nir=True ∧ procedure_type ∈ allowed −
    {nao_catalogado}` (a row `nao_catalogado` **não** entra por aqui — senão o
    seed `nao_catalogado → radio` vazaria «Sem recomendação» de qualquer grupo
    para a fila de radiologia);
  - legado: `declared_group = "" ∧ row nao_catalogado declarada`, só quando
    `nao_catalogado ∈ allowed` (casos históricos sem grupo seguem pelo M:N do
    tipo);
  - por grupo: `declared_group ∈ grupos_da_especialidade ∧ row nao_catalogado
    declarada`, com `grupos_da_especialidade = get_groups_for_specialties(specialties)`.
- (ii) `allows_case(declared_types, declared_group)` — predicado por caso
  (`specialties_for_declared_row` por row declarada), usado no re-check por
  card e em `can_access_case`.

Todos os filtros SQL da fila e contagens passam a consumir esse construtor:
`access_q` nos filtros de acesso (`_accessible_cases`, `_decided_today_cases`,
`_pending_counts_by_subtype` em `doctor/views` e `queue_counters` em
`accounts/context_processors`) e `cases_for_specialties_q((subtype,))` também
nos filtros secundários `if subtype:` (`_accessible_cases`,
`_decided_today_cases`) e no loop por subtipo de `_pending_counts_by_subtype`.
Generalista/admin continuam sem filtro de acesso (mas passam a respeitar a
regra por grupo quando filtram `?subtype=`). Com o seed atual: `neuro` enxerga
«Sem recomendação» de `neurointervencao` e não o de `radiointervencao`;
`radio` enxerga o de `radiointervencao` e não o de `neurointervencao`.

Rótulos de especialidade por linha (card da fila médica, filtro client-side,
texto de subtipo no `DoctorDecisionForm`, card/detalhe do agendador) passam a
usar `specialties_for_declared_row`; em `apps/doctor/presenters.py`
(`_specialties_label_map`), a derivação por grupo aplica-se apenas às rows
**declaradas** (`declared_by_nir=True`), mantendo rows detectadas não
declaradas com o roteamento do tipo. O agendador deixa de usar o `doctor_subtipo`
fixo do perfil **apenas** para a row `nao_catalogado` em caso com grupo (demais
linhas mantêm o comportamento atual, fora do escopo).

*Racional:* o M:N por procedimento continua sendo a fonte editável; a linha
«Sem recomendação» herda o destino dos exames do grupo — quem vê os exames do
grupo vê o caso — sem tabela nova. No catch-all a união já contém as
especialidades de `nao_catalogado`, preservando o seed `nao_catalogado → radio`.
*Alternativa rejeitada:* `ProcedureGroupSpecialtyRouting` editável no Admin —
nova tabela, seed, anti-órfão e admin para um caso de uso só; pode ser
adicionada depois sem mudar as specs (a derivação vira o default).

### D5. NIR: o que muda na superfície

- O **formulário** de confirmação não muda (7 grupos, justificativa, leitura
  confirmada, digests `v1:`); `confirm_case_procedure_review` segue intacto.
- O **card de revisão** passa a explicar o desfecho: "mantendo ou trocando o
  grupo, o caso recomenda só os exames do grupo confirmado; sem exame do grupo
  na nova extração, segue «Sem recomendação» para a fila médica desse grupo;
  Radiointervenção é escolha sua, o sistema nunca troca o grupo do caso".
- A retenção em `radiointervencao` passa a existir **apenas** com exame
  cadastrado de fora e nada dentro (o card já lista as detecções extras e pré-
  seleciona o grupo declarado).
- Lista «Casos em Processamento» e detalhe: a linha aparece como
  «Sem recomendação — <rótulo>» ao lado do grupo; nenhum texto afirma troca de
  grupo pelo sistema.

### D6. Médico: aviso e detalhe

- `build_doctor_confirmation_notice` lê o `APPLIED` novo: expõe `outcome`,
  `ignored` (rótulos) e, no desfecho `sem_recomendacao`, um texto fixo
  «nenhum exame do grupo confirmado foi detectado na nova extração — o caso
  segue sem recomendação em <grupo>». O template acrescenta a linha do
  desfecho e a lista de ignorados; aviso continua consultivo. Eventos `APPLIED`
  históricos (sem `outcome`/`ignored_procedures`, ou com `fallback_catch_all: True`)
  continuam sendo lidos normalmente sem retornar `None`.
- Caso automático em Radiointervenção (sem confirmação) **não** ganha aviso
  humano (preservado o requisito); o detalhe mostra o grupo informado, a
  linha «Sem recomendação — <rótulo>» e os requisitos gerais, como hoje.
- Manual (seções NIR e médico) atualizado com as regras novas.

### D7. LLM2: contexto de grupo e rejeição de `sem_recomendacao` sem policy

- `_review_context`: verifica `"confirmed_group" in event.payload` **antes**
  da trava `len(effective) != 1` (que permanece restrita ao fluxo legado, já que
  uma confirmação de grupo pode materializar múltiplos procedimentos); para
  confirmação de **grupo**, o texto passa a citar o grupo confirmado e a ausência
  de exame do grupo na nova extração (quando for o caso), nunca `nao_catalogado`
  como "procedimento confirmado". Sem autor, sem justificativa.
- `_decode_and_validate` recebe o conjunto de tipos cuja policy é
  `sem_recomendacao`; uma sugestão `sem_recomendacao` para qualquer outro tipo
  é tratada como resposta inválida (`"schema"` → retry corretivo único →
  `llm2_schema`). Fecha o único caminho por que um `sem_recomendacao` escolhido
  pelo LLM poderia substituir uma recomendação determinística (a guarda da
  change `guarda-completude-sem-recomendacao` já o recusaria; aqui o produtor
  deixa de emiti-lo).
- `_aggregate`: decidir `"recusar"` por `any_refused` (qualquer procedimento com
  `suggestion == "recusar"`) em vez de `if refused_reasons:`, garantindo paridade
  com `is_processing_complete`.

### D8. Reapresentação e caso anterior: sem mudança, com pin

A linha é `nao_catalogado` declarada ⇒ já excluído por
`effective_procedure_sets_equal` e por `lookup_prior_case_context`. Esta change
apenas **fixa** o comportamento com testes (caso «Sem recomendação» em
`neurointervencao` não casa com outro «Sem recomendação» do mesmo paciente no
mesmo grupo, nem gera contexto de caso anterior).

### D9. Painel, agendador e encerramento

- Painel: sem mudança — por grupo conta em `declared_group`; por procedimento
  agrega em «Não catalogado / Outros»; trilha legível ganha as linhas de D3.
- Agendador: filtro por grupo já usa `declared_group`; só o rótulo de
  especialidade da row muda (D4).
- Encerramento: `_denial_items` já usa `safe_procedure_label` com
  `custom_label`; sem mudança.

### D10. Compatibilidade e dados

- Sem migration, sem seed de prompts (prompts de grupo e de `nao_catalogado`
  já existem e não mudam).
- Casos já processados pelo fallback antigo (no máximo um em produção) não são
  convertidos: continuam em `radiointervencao` com sua trilha; `validate_confirmation`
  tolera o `APPLIED` histórico.
- Rollback seguro: um caso «Sem recomendação» em grupo não catch-all, lido
  pelo código antigo, apenas seria roteado para radio e exibido com o rótulo —
  nenhum dado inválido é produzido.

### D11. O caso de produção: caminho operacional, sem transição nova

`FAILED` só sai por encerramento administrativo. Recomendação: após o deploy
desta change, o supervisor encerra o caso afetado e o NIR faz o **reenvio
corrigido** do relatório; o caso novo segue as regras novas (Neurointervenção
→ retenção → confirmação do NIR → «Sem recomendação» na fila neurológica).
*Alternativa rejeitada:* transição `FAILED → LLM_SUMMARIZING` + comando de
recuperação — FSM, comando, testes e auditoria para um único caso; pode ser
proposta em change própria se a classe de falha voltar a ocorrer.
*Alternativa (a) da micro-change* (reenvio logo após o hotfix, antes desta
change) leva o caso a radiologia pelo fallback antigo — decisão do dono.

## Decomposição em slices (visão; contratos formais depois da aprovação)

| Slice | Entrega vertical | Blast radius principal |
|---|---|---|
| S1 | `resolve_group_detection` + helpers de grupo em `routing.py` + evento novo (enum, rótulo, badge) — tudo unit-testado | `procedure_reconciliation.py`, `routing.py`, `events.py`, `event_trail.py`, testes |
| S2 | Pipeline: ramos de entrada/pós-confirmação no `llm1_service`, linha «Sem recomendação», eventos, fim do fallback; `_review_context` e rejeição no LLM2; orquestrador só propaga | `llm1_service.py`, `llm2_service.py`, `procedure_review.py` (tolerância), testes de pipeline |
| S3 | Fila médica por grupo: `DoctorAccess.access_q`/`allows_case`, cinco filtros SQL, re-check por card, rótulos (fila, formulário, agendador) | `access.py`, `doctor/views.py`, `doctor/forms.py`, `doctor/presenters.py`, `accounts/context_processors.py`, `scheduler/*`, testes |
| S4 | NIR e médico: card de revisão, aviso médico, trilha legível, lista/detalhe do NIR, manual — prova no harness `verify-hmd` | `intake/views.py`, `procedure_review.py` (notice/`event_detail_lines`), templates, `manual.html`, testes + harness |
| S5 | Pins de reapresentação/prior-case, gate completo, regressão `verify-hmd`, `PROJECT_CONTEXT.md` | testes de `cases`/`pipeline`, docs |

Ordem: S1 → S2 → S3 → S4 → S5 (S2 depende de S1; S3/S4 podem ser paralelizáveis
em worktrees separados após S2, a critério do controlador).

## Risks / Trade-offs

- [A segunda extração (regra B) é não determinística: pode achar exame do grupo numa execução e não noutra] → é o modelo escolhido pelo dono (regra 1 volta a valer quando a detecção cai no grupo confirmado); a trilha registra a detecção de cada rodada (`CASE_LLM1_COMPLETED`, `APPLIED`), e a decisão do NIR é final — nenhuma nova rodada nasce da divergência.
- [Radiointervenção sem gate aumentar casos «Sem recomendação» em radiologia] → desejado: é o grupo que o NIR escolhe para o que não classifica; a retenção por exame cadastrado de fora cobre o erro de classificação mais provável.
- [Derivação de especialidades por união surpreender após edição do M:N] → coerente com "quem vê os exames do grupo vê o caso"; testes com M:N editado; a tabela explícita grupo→especialidade pode ser adicionada depois sem quebrar as specs.
- [Rótulo composto «Sem recomendação — …» confundir o fechamento ao NIR] → composição só nas superfícies médico/agendador; `_denial_items` mantém o nome (Open Question).
- [Filtro SQL com dois joins em `procedures`] → volumes hospitalares (dezenas de casos por fila); índice existente em `CaseProcedure(case, procedure_type)`; `distinct()` já é o padrão da fila.
- [Convivência com a micro-change] → esta change pressupõe a guarda corrigida; se forem implementadas na mesma janela, S2 inclui o teste de jornada que cobre as duas.
- [Reaparecimento do fallback por outro caminho] → o único ponto que escrevia `declared_group` no pipeline é removido; teste de jornada afirma que o campo não muda após qualquer desfecho.

## Migration Plan

1. Merge após `guarda-completude-sem-recomendacao` já em produção; release
   «deploy direto» (sem migrations, sem seeds).
2. Deploy pelo runbook; pós-checks padrão.
3. Smoke em homologação com o seed `verify-hmd` (caso em
   `neurointervencao` confirmado → fila neurológica com «Sem recomendação»;
   caso em `radiointervencao` sem detecção → radiologia sem rodada do NIR).
4. Recuperação do caso de produção conforme D11 (decisão do dono).
5. Rollback: repin da imagem anterior (ver D10 — dados produzidos pelas
   regras novas permanecem legíveis pelo código antigo).

## Open Questions

- Composição do rótulo na resposta final de negativa ao NIR: manter o nome
  puro (decisão atual) ou usar «Sem recomendação — <nome>» também no
  encerramento? Presentacional; não altera specs, abordagem ou tasks.
- Marcador textual na lista «Casos em Processamento» do NIR (badge vs. prefixo
  no rótulo) — presentacional.

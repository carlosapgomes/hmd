# Proposal

## Why

A change `grupos-exames-surem` (D6) implementou e especificou um comportamento
de resolução de divergência por grupo que **não é o que o dono do sistema
quer**. Dois pontos divergem do modelo pretendido:

1. **O sistema decide o catch-all.** Quando o NIR confirma um grupo e a nova
   extração não encontra nenhum procedimento catalogado desse grupo, o
   pipeline **muda o caso de grupo** para `radiointervencao` e o resolve como
   `nao_catalogado` (*fallback catch-all*), roteando o paciente para a fila de
   radiologia. No modelo do dono, **Radiointervenção é decisão exclusiva do
   NIR** (quem recebe um exame que não consegue classificar e decide enviar
   para Radiointervenção); o sistema nunca reatribui o grupo de um caso. Após a
   confirmação, o caso deve seguir **dentro do grupo confirmado**, sem
   recomendação, para a fila médica **desse grupo**.
2. **Radiointervenção retém para o NIR.** Hoje uma entrada em
   `radiointervencao` com detecção fora do grupo ou sem detecção é tratada
   como divergência e fica retida aguardando o NIR. No modelo do dono, esse
   grupo é "sem gate": nada detectado ou apenas `nao_catalogado` processa
   direto, sem recomendação; só a detecção de **exame cadastrado de outro
   grupo, sem nenhum exame dentro de Radiointervenção**, volta ao NIR.

Além disso, `sem_recomendacao` hoje é uma propriedade do **tipo**
`nao_catalogado` (perfil sem seção de critérios), não um desfecho de
**grupo**: falta a noção de «linha Sem recomendação dentro do grupo» — uma
única linha decidível pelo médico, roteada para a especialidade do grupo.

O incidente de produção de 2026-12-10 tornou a divergência visível: um caso
do grupo Neurointervenção, confirmado pelo NIR nesse grupo, foi movido pelo
pipeline para Radiointervenção/`nao_catalogado` (e, por um bug de guarda
tratado na change `guarda-completude-sem-recomendacao`, nem chegou à fila).

## Modelo pretendido (decisões do dono, fechadas em 2026-12-10)

Notação: **in** = exames catalogados detectados que pertencem ao grupo;
**out** = exames catalogados detectados fora do grupo; **nc** = `nao_catalogado`
detectado (com nome extraído).

| Entrada (1ª extração), grupo G | Comportamento |
|---|---|
| G ≠ Radiointervenção: só detecções dentro de G | Recomenda, por procedimento, dentro de G |
| G ≠ Radiointervenção: qualquer detecção fora (inclui `nc`) ou nada detectado, também em detecção mista | Retém para o NIR (divergência) |
| Radiointervenção: há exame catalogado do grupo detectado | Recomenda esses; ignora o resto; `nc` vira linha «Sem recomendação» com o nome extraído (como hoje) |
| Radiointervenção: nenhum exame do grupo e algum exame cadastrado de fora (sozinho ou acompanhado) | Retém para o NIR |
| Radiointervenção: só `nc` | «Sem recomendação» direto (rótulo = nome extraído) |
| Radiointervenção: nada detectado | «Sem recomendação» direto (rótulo = Radiointervenção) |

| Após a confirmação do NIR (decisão final; 2ª extração) | Comportamento |
|---|---|
| Há exame dentro do grupo confirmado | Recomenda **só** o que está dentro; ignora o resto (a confirmação do NIR é final — nenhuma nova rodada) |
| Nada dentro do grupo confirmado | Uma única linha «Sem recomendação» no grupo confirmado: rótulo = nome(s) detectado(s), senão o rótulo do grupo; fila médica do grupo |

Regras gerais: o sistema **nunca** altera `declared_group` por conta própria;
«Sem recomendação» é um desfecho de caso reconhecido de ponta a ponta; casos
«Sem recomendação» ficam de fora da reapresentação e do caso anterior (mesma
regra do `nao_catalogado` hoje); casos históricos sem grupo (`declared_group
== ""`) e o fluxo legado por procedimento declarado não mudam.

## What Changes

- **Reconciliação por grupo com regras explícitas de entrada e de
  pós-confirmação** (função pura), substituindo o binário
  compatível/divergente + fallback catch-all.
- **Remoção do fallback catch-all**: o pipeline não reescreve mais
  `declared_group`; `CASE_PROCEDURE_REVIEW_APPLIED` passa a registrar o
  desfecho (`recommend` / `sem_recomendacao`), o grupo confirmado e as
  detecções ignoradas; novo evento de trilha
  `CASE_PROCEDURE_SEM_RECOMENDACAO` com o gatilho (entrada em
  Radiointervenção / confirmação sem detecção no grupo).
- **Linha «Sem recomendação» do grupo**: materializada como
  `CaseProcedure(procedure_type=nao_catalogado, custom_label=<rótulo>,
  declared_by_nir=True)` — decisionável pelo médico como hoje para
  `nao_catalogado`; detecções fora do grupo ficam como rows detectadas e
  não declaradas (auditoria), nunca viram decisão.
- **Roteamento médico pelo grupo**: a linha «Sem recomendação» de um caso com
  grupo G vai para a fila das especialidades dos exames catalogados de G (no
  catch-all, também as especialidades vinculadas a `nao_catalogado` no
  Admin) — nunca "sempre radio". Predicado único de acesso consumido por
  fila, contadores, «Decididos Hoje», detalhe e POST de decisão.
- **Radiointervenção sem gate** na entrada (ver tabela), mantendo a retenção
  quando há exame cadastrado de fora e nada dentro.
- **Contexto técnico da confirmação de grupo no LLM2** nomeia o grupo (não um
  procedimento); endurecimento da reconciliação final do LLM2: sugestão
  `sem_recomendacao` do LLM para procedimento com recomendação determinística
  é rejeitada (retry corretivo → `llm2_schema`), preservando "a policy
  prevalece".
- **Superfícies**: card de revisão do NIR explica o desfecho de cada
  escolha; aviso médico e trilha legível mostram «Sem recomendação no grupo»;
  rótulos de especialidade (fila médica, formulário de decisão, card do
  agendador) derivados do grupo; manual atualizado.
- **Sem migration, sem seed de prompts** (os prompts de grupo e de
  `nao_catalogado` já existem).
- **Fora de escopo**: mudança na FSM (17 estados), recuperação automática de
  casos `FAILED` (caminho operacional definido em
  `guarda-completude-sem-recomendacao`/design D3), novos grupos/tipos, tabela
  de roteamento grupo→especialidade editável no Admin.

## Capabilities

### New Capabilities

(nenhuma — os comportamentos evoluem capacidades existentes)

### Modified Capabilities

- `llm-pipeline`: reconciliação por grupo com regras de entrada e de
  pós-confirmação, sem reatribuição de grupo; novo desfecho «Sem recomendação
  dentro do grupo» (linha, rótulo, evento de trilha, contexto enviado ao LLM2);
  `sem_recomendacao` também como desfecho de grupo; rejeição de
  `sem_recomendacao` do LLM sem correspondência na policy.
- `intake-nir`: a confirmação do NIR mantém/troca o grupo como hoje, mas o
  card de revisão passa a explicar o desfecho («recomenda só o que estiver no
  grupo» / «sem recomendação no grupo confirmado») e a retenção em
  Radiointervenção passa a ocorrer apenas para exame cadastrado de fora.
- `doctor-decision`: acesso por subtipo estendido — a linha «Sem
  recomendação» é roteada pelas especialidades do grupo; aviso médico da
  confirmação descreve o desfecho por grupo.
- `case-management`: grupos de entrada — `radiointervencao` continua sendo o
  catch-all, **definido pelo NIR**, e o sistema nunca reatribui grupo;
  roteamento M:N — regra de derivação das especialidades de um grupo.
- `scheduling`: rótulo de especialidade da linha «Sem recomendação» no card do
  agendador segue o grupo de entrada.

## Impact

- **Código (produção):** `apps/pipeline/procedure_reconciliation.py`,
  `apps/pipeline/llm1_service.py`, `apps/pipeline/llm2_service.py`,
  `apps/pipeline/orchestrator.py` (apenas propagação),
  `apps/cases/events.py`, `apps/cases/procedure_review.py`,
  `apps/cases/routing.py`, `apps/doctor/access.py`, `apps/doctor/views.py`,
  `apps/doctor/forms.py`, `apps/doctor/presenters.py`,
  `apps/accounts/context_processors.py`, `apps/intake/views.py`,
  `apps/scheduler/views.py` + `presenters.py`, templates `intake/case_detail.html`,
  `doctor/_case_cards.html`, `accounts/manual.html`.
- **Testes:** suíte de pipeline (reconciliação, LLM1, orquestrador, LLM2),
  doctor (acesso, fila, decididos, aviso, decisão), intake (card de revisão,
  confirmação), scheduler, reapresentação/prior-case (pins), trilha de eventos.
- **Banco de dados:** sem migration; eventos novos são linhas append-only.
- **Dependência:** pressupõe a change `guarda-completude-sem-recomendacao`
  (sem ela, todo caso «Sem recomendação» falha na guarda de completude).
- **Operação:** deploy de imagem sem `migrate`/`seed_prompts`; casos
  históricos já resolvidos pelo fallback antigo não são migrados.
- **Risco:** moderado — muda roteamento de fila médica e o desfecho de casos
  confirmados; mitigado por função pura de resolução com matriz de testes
  exaustiva, predicado único de acesso e jornada ponta a ponta no harness
  `verify-hmd`.

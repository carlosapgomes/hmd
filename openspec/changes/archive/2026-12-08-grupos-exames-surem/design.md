# Design

## Contexto e Motivação

O sistema atualmente acopla um único catálogo fechado de 14 procedimentos (`PROCEDURE_PROFILES` em `apps/cases/procedure_catalog.py`) a quatro responsabilidades distintas: (1) seleção pelo NIR na entrada, (2) detecção e reconciliação no LLM1, (3) critérios clínicos `S1`–`S8` na policy e (4) roteamento de fila médica (`doctor_subtipo`).

A reorganização em 7 grupos SUREM requer separar esses conceitos sem perder a granularidade clínica das seções `S1`–`S8` nem quebrar casos históricos já gravados no banco.

## Decisões Técnicas

### D1. Arquitetura em três eixos desacoplados
- **Eixo 1 — Grupo de entrada NIR/SUREM (`PROCEDURE_GROUPS`, 7 grupos fechados):**
  - `cardiologia` ("Cardiologia"): `cat_cardiaco`, `angio_coronariana`
  - `angioplastia_membros` ("Angioplastia de membros"): `angio_art_perif`, `angio_venosa_central`, `angio_fav`
  - `arteriografia` ("Arteriografia"): `art_perif`
  - `filtro_veia_cava` ("Filtro de veia cava"): `filtro_cava`
  - `implante_permicath` ("Implante de permicath"): `permicath`
  - `neurointervencao` ("Neurointervenção"): `art_cerebral`, `angio_carotidas`, `neurointerv`
  - `radiointervencao` ("Radiointervenção", `is_catch_all=True`): `flebografia`, `dren_biliar`, `nefrostomia`, `nao_catalogado`
- **Eixo 2 — Procedimento clínico (`PROCEDURE_PROFILES` + `UNCATALOGED_PROCEDURE_TYPE = "nao_catalogado"`):**
  - Os 14 procedimentos mantêm seus slugs, rótulos, seções `S1`–`S8` e `anesthetic_support`.
  - `nao_catalogado` tem `criteria_section=None` e `anesthetic_support=True` (informativo padrão quando sem pré-op específico).
- **Eixo 3 — Roteamento médico M:N (`ProcedureSpecialtyRouting`):**
  - Tabela associativa entre `procedure_type` (14 catalogados + `nao_catalogado`) e `DoctorSpecialty` (`angio`, `neuro`, `cardio`, `radio`), mantendo `apps/accounts` sem dependência de `apps/cases`.

### D2. Modelo de dados e migrations aditivas (zero quebra histórica)
- `Case.declared_group = CharField(max_length=30, blank=True, default="")`: preenchido em novos envios/reenvios/confirmações; casos históricos permanecem com `""` e seguem usando `CaseProcedure(declared_by_nir=True)`.
- `CaseProcedure.custom_label = CharField(max_length=120, blank=True, default="")`: preenchido quando `procedure_type == "nao_catalogado"` com o nome do exame extraído pelo LLM1 (apenas rótulo clínico do pedido, sem PII).
- `CaseProcedure.procedure_type` mantém `max_length=20` (todos os slugs, incluindo `"nao_catalogado"` com 14 chars, cabem com folga).
- `ProcedureSpecialtyRouting`: `procedure_type` (`CharField(max_length=20)`) + `specialty` (`ForeignKey("accounts.DoctorSpecialty", on_delete=PROTECT)`), com `UniqueConstraint(fields=["procedure_type", "specialty"])`.
- Data migration idempotente faz o seed inicial 1:1: `angio_carotidas → neuro`, `flebografia → radio`, `nao_catalogado → radio`, e os demais 12 procedimentos nos seus subtipos originais.

### D3. Gestão do roteamento M:N no Django Admin e proteção anti-órfão
- `ProcedureSpecialtyRouting` é editável no Django Admin (`apps/cases/admin.py`, via model admin com filtros por especialidade e procedimento, ou formulário agrupado por procedimento).
- Validação explícita impede remover/desvincular a última especialidade de qualquer `procedure_type` (garantindo pelo menos 1 especialidade ativa por tipo).
- Em runtime, `get_specialties_for_procedure(procedure_type)` consulta o banco (com fallback defensivo para `{"radio"}` caso algum tipo fique sem vínculo por alteração externa).
- `DoctorAccess` e `queue_counters` derivam `allowed_types` pela consulta à tabela de roteamento M:N em vez do mapa estático `_TYPES_BY_DOCTOR_SUBTYPE`. `ProcedureProfile.doctor_subtipo` permanece apenas como referência de seed inicial ou é substituído pelo lookup M:N com fallback estático em testes sem DB.

### D4. Entrada NIR: Upload, Reenvio Corrigido e Filtro por 7 Grupos
- `IntakeUploadForm` e `CorrectedResubmissionForm` substituem o select dos 14 tipos por `declared_group` (select com combobox pesquisável dos 7 grupos).
- `create_case_with_documents` grava `Case.declared_group = declared_group` (e não cria `CaseProcedure(declared_by_nir=True)` na criação — a declaração inicial passa a ser o grupo; as rows de `CaseProcedure` são materializadas na reconciliação do LLM1 ou na resolução do caso).
- O filtro de «Casos em Processamento» (`my_cases`) passa a filtrar por `declared_group` (7 grupos), exibindo tanto o grupo declarado quanto os procedimentos identificados quando já disponíveis.
- **Compatibilidade legada:** `create_case_with_documents` aceita `declared_group` como caminho principal; casos históricos sem `declared_group` continuam exibindo seus `CaseProcedure` declarados normalmente.

### D5. Schema LLM1 por Grupo e Suporte a `nao_catalogado`
- `ProcedimentoSolicitado` passa a aceitar os 14 códigos + `"nao_catalogado"`.
- Novo campo opcional em `Llm1Pedido`: `procedimento_nao_catalogado_nome: str | None` (com `evidence_spans` obrigatório quando `"nao_catalogado"` estiver em `procedimentos_solicitados`).
- `build_llm1_schema(declared_group)` (ou aceitando lista de tipos do grupo para compatibilidade):
  - `angioplastia_membros` anexa `AngioFavBlock` como opcional/nullable (pois nem todo caso do grupo é FAV);
  - `filtro_veia_cava` anexa `FiltroCavaBlock`;
  - `implante_permicath` anexa `PermicathBlock`;
  - demais grupos usam apenas `Llm1CaseBase`.
- O prompt do LLM1 instrui explicitamente:
  - enquadrar qualquer arteriografia diagnóstica não-cerebral (ex.: renal, mesentérica, aórtica, de membros) em `art_perif`;
  - listar todos os procedimentos solicitados no pedido quando houver mais de um;
  - usar `"nao_catalogado"` + `procedimento_nao_catalogado_nome` apenas quando o pedido não corresponder a nenhum dos 14 procedimentos catalogados.

### D6. Reconciliação por Grupo, Confirmação NIR e Fallback Catch-all
- **Casos novos (`case.declared_group` preenchido):**
  - `reconcile_group_with_detected(declared_group, detected_types)`:
    - Se `detected_types` for vazio → **divergência** (`has_divergence = True`).
    - Se algum tipo em `detected_types` **não** pertencer ao conjunto permitido de `declared_group` (lembrando que `"nao_catalogado"` pertence exclusivamente a `radiointervencao`) → **divergência** (`has_divergence = True`).
    - Se `len(detected_types) >= 1` e **todos** pertencerem a `declared_group` → **compatível** (`has_divergence = False`), mesmo com múltiplos procedimentos (ex.: `cat_cardiaco` + `angio_coronariana` em `cardiologia`). Todos os procedimentos detectados são gravados em `CaseProcedure` como efetivos (`declared_by_nir=True`, `detection_status=DETECTED`).
  - **Na revisão de divergência (`confirm_case_procedure_review`):**
    - `ProcedureReviewForm` oferece os **7 grupos** (escolha única obrigatória + leitura confirmada + justificativa 1–500 chars), mantendo o grupo declarado pré-selecionado.
    - A confirmação grava o novo `Case.declared_group`, registra `CASE_PROCEDURE_REVIEW_CONFIRMED` com `confirmed_group` e os 3 digests `v1:`, e dispara reprocessamento completo a partir do LLM1.
  - **No reprocessamento pós-confirmação:**
    - Se o LLM1 detectar ≥1 procedimento pertencente ao `declared_group` confirmado, esses procedimentos são gravados como efetivos e seguem para suas policies.
    - **Fallback catch-all:** se o LLM1 não detectar nenhum procedimento compatível com o grupo confirmado (0 detectados ou apenas procedimento fora do grupo), a divergência não volta a bloquear: o sistema resolve o caso como **`nao_catalogado`** sob o grupo catch-all `radiointervencao` (roteado para a fila médica `radio`, com `custom_label` preenchido se houver nome extraído ou rótulo padrão do grupo confirmado), seguindo **sem recomendação** e mantendo o aviso técnico de confirmação/justificativa do NIR ao médico.
- **Casos históricos (`case.declared_group == ""`):** preservam integralmente o fluxo legado por `declared_procedures`.

### D7. Policy Clínica (`sem_recomendacao`) e LLM2
- `PolicyResult.recommendation` ganha o 3º valor explícito `"sem_recomendacao"` (ao lado de `"recomenda_aceitar"` e `"recomenda_recusar"`).
- Quando `procedure_type == "nao_catalogado"` (ou `profile.criteria_section is None`):
  - `_evaluate_section_criteria` não é executada (não há critérios numéricos S1–S8);
  - `_evaluate_general_requirements` **continua sendo executada normalmente** (gerando alertas informativos: anticoagulantes, antiagregantes, metformina, alergia, peso > 180 kg, jejum, isolamento, nefroproteção, suporte anestésico);
  - `evaluate_preop_policy` retorna `recommendation="sem_recomendacao"` (nunca `"recomenda_aceitar"`).
- `Llm2ProcedureRecommendation.suggested_action` e `Case.suggested_action` passam a aceitar `"sem_recomendacao"` além de `"aceitar"` e `"recusar"`. Na reconciliação final do LLM2, quando `policy["recommendation"] == "sem_recomendacao"`, a sugestão persistida para o procedimento é obrigatoriamente `"sem_recomendacao"`.
- Os prompts em `apps/llm/prompts_seed.py` são atualizados para incluir instruções do fluxo por grupo, suporte a `nao_catalogado` e `sem_recomendacao` no LLM2 (mantendo `seed_prompts` idempotente).

### D8. Superfície Médica e Fluxo Normal de Decisão
- No detalhe médico (`apps/doctor/presenters.py`, `templates/doctor/_case_cards.html`):
  - Exibe o **Grupo informado pelo NIR** (quando presente) ao lado dos **Procedimentos identificados** (incluindo `custom_label` quando `nao_catalogado`).
  - Quando `recommendation == "sem_recomendacao"`, exibe o badge neutro `Sem recomendação` e os requisitos gerais informativos normalmente, sem bloco de seção S1–S8.
- Na decisão (`DoctorDecisionForm` / `record_doctor_procedure_decisions`):
  - O médico aprova ou nega normalmente (com motivo obrigatório na negativa) cada `CaseProcedure`, inclusive `nao_catalogado`, sem ação extra de reclassificar/reencaminhar.

### D9. Filtros Combinados (Agendador e Dashboard) e Retrocompatibilidade
- **Agendador (`apps/scheduler`):**
  - Fila pendente oferece filtro por **grupo** (`?group=`) e por **procedimento** (`?procedure_type=`, incluindo os 14 + `nao_catalogado`) combináveis por AND.
  - `_queue_item` e `presenters.py` usam lookup defensivo (exibindo `custom_label` para `nao_catalogado` e fallback seguro para códigos históricos) — zero `KeyError`.
- **Dashboard (`apps/dashboard`):**
  - Tabela de métricas por procedimento passa a incluir os 14 catalogados + linha agregada de `nao_catalogado` (`"Não catalogado / Outros"`), mais tabela/quebra pelos 7 grupos (para casos com `declared_group` preenchido ou derivado do procedimento).
  - Listagem de casos oferece filtros combinados `group` e `procedure_type`, além de exibir `custom_label` quando presente.
- **Closure (`apps/cases/closure.py`):**
  - `_denial_items` usa lookup defensivo com suporte a `nao_catalogado` (`custom_label` ou fallback `"Procedimento não catalogado"`).

### D10. Reapresentação e Prior-Case
- Em `apps/cases/reappearance.py` e `apps/pipeline/prior_case.py`:
  - Se `nao_catalogado` estiver presente no conjunto efetivo de procedimentos do caso entrante (ou do candidato), o caso é **excluído do casamento automático de reapresentação e prior-case** (dois pedidos distintos sem pré-op sob `nao_catalogado` nunca devem ser mesclados/substituídos automaticamente).
  - Casos com os 14 procedimentos catalogados preservam integralmente as regras atuais de identidade (`case-reappearance`).

## Riscos e Mitigações

| Risco | Mitigação |
|---|---|
| Classificação incorreta intra-grupo pelo LLM1 (ex.: `angio_art_perif` vs `angio_fav` no Grupo 2) | Exibir claramente no detalhe médico o grupo informado + procedimento detectado + seção aplicada; prompt LLM1 com critérios diferenciais claros. |
| Remoção acidental de todas as especialidades de um exame no Admin | Validação no Admin bloqueia salvar sem especialidade + fallback runtime para `radio`. |
| Quebra em casos históricos sem `declared_group` | `Case.declared_group == ""` ativa caminho legado preservado; lookups de catálogo usam helper defensivo sem `KeyError`. |
| Casos `nao_catalogado` tratados como `"recomenda_aceitar"` | Estado explícito `"sem_recomendacao"` imposto no código de `policy.py` e `llm2_service.py` com testes unitários dedicados. |
| Casos `nao_catalogado` colidindo em reapresentação | Exclusão explícita de `nao_catalogado` em `reappearance.py` e `prior_case.py`. |

# Proposal

## Why

A liderança da hemodinâmica apontou que a lista atual de 14 procedimentos na porta de entrada do NIR gera dúvidas e erros de seleção. Na rotina operacional, o funcionário do NIR baixa o relatório no sistema estadual SUREM já classificado em 7 grupos principais (com exceção de cateterismo cardíaco e angioplastia coronariana, que no SUREM aparecem próximos e na hemodinâmica pertencem ao mesmo bloco de cardiologia).

Além disso, o sistema hoje rejeita procedimentos fora da lista fechada de 14 tipos e acopla rigidamente o tipo de entrada ao subtipo médico (`1:1`), impedindo ajustar quais especialidades médicas enxergam quais exames sem alterar código ou criar novas seções clínicas.

## What Changes

Reorganizar o sistema em **três eixos desacoplados**, mantendo 100% de retrocompatibilidade para casos históricos:

1. **Entrada NIR em 7 grupos SUREM (`PROCEDURE_GROUPS`):**
   - `cardiologia` (Cardiologia) → `cat_cardiaco`, `angio_coronariana`
   - `angioplastia_membros` (Angioplastia de membros) → `angio_art_perif`, `angio_venosa_central`, `angio_fav`
   - `arteriografia` (Arteriografia) → `art_perif` (inclui qualquer arteriografia diagnóstica não-cerebral)
   - `filtro_veia_cava` (Filtro de veia cava) → `filtro_cava`
   - `implante_permicath` (Implante de permicath) → `permicath`
   - `neurointervencao` (Neurointervenção) → `art_cerebral`, `angio_carotidas`, `neurointerv`
   - `radiointervencao` (Radiointervenção — catch-all) → `flebografia`, `dren_biliar`, `nefrostomia`, `nao_catalogado` (procedimentos sem pré-op cadastrado)
   - Upload, reenvio corrigido e revisão de divergência pelo NIR passam a operar com **1 único grupo** (em vez dos 14 procedimentos).
2. **Classificação automática no LLM1 e reconciliação por grupo + catch-all:**
   - O LLM1 identifica os procedimentos específicos dentre os 14 catalogados (enquadrando arteriografias diagnósticas não-cerebrais em `art_perif`) ou `nao_catalogado` com `custom_label` extraído do texto.
   - Múltiplos procedimentos dentro do mesmo grupo declarado passam sem divergência. Procedimentos fora do grupo ou ausência de detecção retêm o caso em `LLM_EXTRACTING` (`procedure_divergence`).
   - Na confirmação de divergência, o NIR confirma ou troca o grupo único; se na re-extração nenhum procedimento compatível com o grupo confirmado for detectado, o caso cai no **fallback catch-all** (`nao_catalogado` sob `radiointervencao`), sem recomendação clínica.
3. **Terceiro estado explícito `sem_recomendacao`:**
   - Procedimentos `nao_catalogado` (ou fallback catch-all) não inventam `recomenda_aceitar`: recebem `sem_recomendacao` na policy e no LLM2, preservando resumo, resultados de exames e requisitos gerais informativos, com decisão médica normal (aprovar/negar).
   - Casos com `nao_catalogado` são excluídos do casamento automático de reapresentação/prior-case.
4. **Roteamento médico M:N editável no Django Admin:**
   - Associação `ProcedureSpecialtyRouting` (`procedure_type` ↔ `DoctorSpecialty`) editável no Admin, com seed inicial 1:1 (`angio_carotidas → neuro`, `flebografia → radio`, `nao_catalogado → radio`, demais preservados) e proteção contra procedimento órfão.
5. **Visões combinadas (NIR × Agendador × Dashboard):**
   - Fila NIR filtra pelos 7 grupos; Agendador e Dashboard combinam filtro/agregação pelos 7 grupos com o detalhamento por procedimento específico (`+ nao_catalogado`).

## Capabilities

### New Capabilities

(nenhuma — os conceitos novos evoluem os contratos existentes em `case-management` e demais capabilities)

### Modified Capabilities

- `case-management`: catálogo inclui `PROCEDURE_GROUPS` (7 grupos), tipo `nao_catalogado` sem seção pré-op, `Case.declared_group`, `CaseProcedure.custom_label` e roteamento M:N `ProcedureSpecialtyRouting` editável no Admin.
- `intake-nir`: upload em lote, reenvio corrigido, filtro de «Casos em Processamento» e confirmação de divergência operam sobre 1 único grupo dentre os 7.
- `llm-pipeline`: schema LLM1 por grupo, detecção de `nao_catalogado` + nome extraído, reconciliação por grupo (múltiplos intra-grupo aceitos), fallback catch-all pós-confirmação e 3º estado `sem_recomendacao` na policy/LLM2 preservando requisitos informativos gerais.
- `doctor-decision`: acesso e filtro por especialidade consumindo roteamento M:N; apresentação explícita de `Sem recomendação`, `custom_label` e grupo declarado/procedimento identificado no detalhe médico.
- `scheduling`: fila e detalhe suportam `nao_catalogado` (`custom_label`) e filtro combinado por grupo e procedimento sem quebra em casos históricos.
- `dashboard`: métricas agregam por procedimento (incluindo `nao_catalogado`) e por grupo de entrada; listagem oferece filtro combinado por grupo e procedimento.
- `case-reappearance`: casos cujo conjunto efetivo contenha `nao_catalogado` são excluídos do casamento automático de reapresentação e prior-case.

## Impact

- **Modelos e migrations (`apps/cases`):** campos aditivos `Case.declared_group`, `CaseProcedure.custom_label` e tabela `ProcedureSpecialtyRouting` com data migration idempotente de seed M:N (sem backfill destrutivo de casos históricos).
- **Catálogo, pipeline e LLM (`apps/cases`, `apps/pipeline`, `apps/llm`):** definição dos 7 grupos em `procedure_catalog.py`, ajuste de `schemas/`, `llm1_service.py`, `procedure_reconciliation.py`, `policy.py`, `llm2_service.py`, `prior_case.py` e prompts em `prompts_seed.py`.
- **Superfícies (`apps/intake`, `apps/doctor`, `apps/scheduler`, `apps/dashboard`, `apps/accounts/context_processors.py`, templates):** seleção por 7 grupos no NIR, roteamento M:N nas filas médicas, exibição de `nao_catalogado`/`custom_label` e filtros combinados, mantendo 100% de compatibilidade com casos históricos.
- **Operação:** exige rodar `migrate` (novos campos + seed `ProcedureSpecialtyRouting`) e `manage.py seed_prompts` no deploy.

# Tasks

Execução por slices verticais TDD — cada task aponta para o contrato completo em
`slices/`. Um slice só inicia após o anterior estar concluído e validado pelo
quality gate completo.

## 1. Domínio base: 7 grupos, `nao_catalogado` e roteamento M:N no Admin

- [x] S1 — `PROCEDURE_GROUPS` (7 grupos), `nao_catalogado` em `procedure_catalog.py`, campos aditivos `Case.declared_group` e `CaseProcedure.custom_label`, tabela e seed M:N `ProcedureSpecialtyRouting` com admin editável + proteção anti-órfão
  Contract: `slices/slice-001-catalogo-grupos-roteamento-mn.md`

## 2. Roteamento médico M:N nas filas, acesso e contadores

- [x] S2 — `DoctorAccess`, `queue_counters`, fila médica e presenters consumindo `ProcedureSpecialtyRouting` (M:N), com lookup defensivo para históricos e `nao_catalogado`
  Contract: `slices/slice-002-filas-acesso-medico-mn.md`

## 3. Entrada NIR em 7 grupos (upload, reenvio e filtro de lista)

- [x] S3 — `IntakeUploadForm`, `CorrectedResubmissionForm`, `create_case_with_documents`, `create_corrected_resubmission` e filtro de «Casos em Processamento» operando sobre os 7 grupos SUREM
  Contract: `slices/slice-003-intake-nir-7-grupos.md`

## 4. LLM1, reconciliação por grupo, revisão NIR e fallback catch-all

- [x] S4 — Schemas LLM1 por grupo + `nao_catalogado`/`procedimento_nao_catalogado_nome`, reconciliação por grupo (aceitando múltiplos intra-grupo), revisão NIR por 7 grupos e fallback catch-all para `radiointervencao` (`nao_catalogado`)
  Contract: `slices/slice-004-llm1-reconciliacao-grupo-revisao.md`

## 5. Policy `sem_recomendacao`, LLM2, decisão médica e negativa final

- [x] S5 — Terceiro estado `sem_recomendacao` na policy (mantendo alertas informativos gerais) e no LLM2, prompts atualizados, exibição de grupo + `custom_label` + `Sem recomendação` ao médico e `_denial_items` seguro para `nao_catalogado`
  Contract: `slices/slice-005-policy-sem-recomendacao-llm2-medico.md`

## 6. Reapresentação, Agendador, Dashboard, Manual e gate final

- [x] S6 — Exclusão de `nao_catalogado` em reapresentação/prior-case, filtros combinados (grupo + procedimento) no Agendador e Dashboard, quebra por grupo no Dashboard, manual atualizado e quality gate completo verde
  Contract: `slices/slice-006-reapresentacao-dashboard-manual-gate.md`

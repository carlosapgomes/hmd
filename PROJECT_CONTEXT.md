# PROJECT_CONTEXT.md

> **Snapshot vivo do estado atual do HMD.** Ao arquivar changes, edite este arquivo *no lugar* apenas quando arquitetura, invariantes ou pendências abertas mudarem. O histórico detalhado de changes vive em `openspec/changes/archive/`, `openspec/specs/`, `docs/adr/` e `CHANGELOG.md`.

## 1. Fontes autoritativas

| Artefato | Autoridade sobre |
| --- | --- |
| `AGENTS.md` | Stack, quality gates, política de testes, workflow e commits |
| `openspec/specs/` (18 specs) | Comportamento canônico vigente do produto |
| `openspec/changes/` | Changes ativas (contrato durante execução) e `archive/` (histórico) |
| `docs/adr/` (`ADR-0001` a `ADR-0011`, sem `0006`) | Decisões arquiteturais duradouras e rationale |
| `README.md` e `docs/runbook-deploy-producao.md` | Setup local, topologia de produção, secrets por arquivo e deploy |
| `temp/plano-implementacao-hmd.md` e `temp/parametrosHMD.md` | Parâmetros clínicos de referência e thresholds |
| `/projects/dev/ats-web` (somente-leitura) | Projeto-fonte de padrões visuais/estruturais |

Em caso de conflito, prevalece o artefato com autoridade sobre aquele domínio (ADR > texto de slice; spec canônica para comportamento vigente; código/Git para detalhe de implementação).

## 2. Objetivo e fluxo operacional

Sistema **SAR – HMD** de apoio à regulação de pacientes do serviço de hemodinâmica do HGRS (monolito Django SSR, sem DRF/SPA).

```text
[NIR] Upload PDF (1 PDF = 1 paciente = 1 caso; anexos só com 1 PDF) + grupo SUREM
  -> worker-pdf: PyMuPDF + strip de marca d'água + cabeçalho SESAB + transporte
  -> worker-anonymization: determinística-first (fail-closed antes de qualquer LLM)
  -> worker-attachments (em paralelo): PyMuPDF local ou VISION_MODEL (só tokens no LLM)
  -> worker-llm: LLM1 -> reconciliação por grupo -> policy consultiva -> LLM2
  -> [Médico] Fila por grupo/especialidade (M:N) -> Decide (aprovar/recusar por procedimento)
  -> [Agendador] Confirma unidade 1|2 / nega / intercorrência -> Resposta final ao NIR (c/ CRM)
  -> [NIR] Ciência -> CLEANED (retenção temporária até v1.0, ADR-0010)
```

## 3. Mapa de módulos e símbolos-chave

- `config/` — `settings/{base,dev,prod,test,verify}.py`; `llm_verify.py` (adaptador determinístico sem rede exclusivo de `verify-hmd`).
- `apps/accounts/` — `User` (`ad_upn`, `display_name`, `professional_council`/`professional_council_number`), `Role`, `KerberosBackend` + admin local permanente (`backends.py`, ADR-0004/0009), anti-lockout (`ratelimit.py`), `HmdAdminSite`/`UserAdmin` (sem troca de senha, ADR-0011), `UserNotification`, `queue_counters` (`context_processors.py`), comando `ad_check`.
- `apps/cases/` —
  - `models.py`: `Case` (FSM 17 estados via `django-fsm-2`, `declared_group`, `transport_type`, `days_on_screen`, `clinical_data_disposed_at`, `doctor_decided_at/by`, `scheduling_decided_at/by`), `CaseProcedure` (`custom_label`), `CaseEvent` (append-only), `CaseDocument`, `TRANSPORT_BADGE_CLASSES`.
  - `procedure_catalog.py`: **7 grupos SUREM** (`cardiologia`, `angioplastia_membros`, `arteriografia`, `filtro_veia_cava`, `implante_permicath`, `neurointervencao`, `radiointervencao` como catch-all), **14 procedimentos clínicos** (`S1`–`S8`, incl. `neurointerv` → `S2`) + `nao_catalogado`.
  - `routing.py`: roteamento médico **M:N** editável no Admin (`ProcedureSpecialtyRouting`), `get_specialties_for_group`, `get_groups_for_specialties`, `specialties_for_declared_row` (fallback defensivo `radio`).
  - `closure.py`: `post_doctor_denial_reply`, `acknowledge_case_receipt`, `open_post_closure_issue`, `purge_closed_case_data` (purga retroativa idempotente com trilha em 2 fases).
  - `doctor_credit.py::doctor_credit_line`, `event_trail.py` + `templates/cases/_event_trail.html` (trilha compartilhada em todos os perfis, com teste anti-drift), `presentation.py::build_structure_sections`, `exam_ordering.py`, `day_bounds.py`, `locks.py`, `communications.py`.
- `apps/intake/` — `submit_report_batch`, `pdf_utils.py` (`extract_document_text`, `strip_watermark`), `regulation_gate.py` (cabeçalho SESAB), `tasks.py` (cluster `pdf`), confirmação autoritativa de procedimento pelo NIR (`CASE_PROCEDURE_REVIEW_ENABLED`, recuperação de enqueue com `Schedule.ONCE`), `Casos em Processamento` (escopo de equipe NIR) e busca global de encerrados.
- `apps/anonymization/` — `deterministic.py` (rótulos SESAB, CPF/CNS com checksum, nome social, nascimento), engine Presidio/spaCy opt-in (`ANONYMIZATION_USE_NER`, default `False`), `PseudonymOperator(seed_map)`, `reidentify` / `reidentify_structure`, `tasks.py` (cluster `anonymization`, fail-closed), comando `anonymization_benchmark`.
- `apps/pipeline/` — `llm.py::OpenRouterClient` + `GoogleGenAIClient` (`LLM_PROVIDER=openrouter|gemini`, `resolve_llm_provider`, `resolve_stage_model`, `LlmError` com `transient`/`status_code`), `flex_retry.py` (`GEMINI_SERVICE_TIER="flex"` com retry `Schedule.ONCE`, fallback automático para `standard`, lease dedicada `worker_llm` e `recover_stale_llm_cases`), `Case.llm_execution_metadata` (preservado em `CLEANED`), `schemas/` (por grupo/tipo), `llm1_service.py`, `llm2_service.py`, `procedure_reconciliation.py::resolve_group_detection` (função pura que preserva `Case.declared_group` sem fallback catch-all), `policy.py` (inclui 3º estado `sem_recomendacao`), `prior_case.py`, `ptbr_language_guard.py`, `orchestrator.py` + `tasks.py` (cluster `llm`).
- `apps/llm/` — `PromptTemplate` versionado (constraint 1 ativo por nome; **33 templates** via `seed_prompts`), `services.py::build_case_prompts`.
- `apps/attachments/` — `CaseAttachment`, extração híbrida (PyMuPDF local / `VISION_MODEL` externo no provedor ativo `openrouter`/`gemini`, sem `thinking_config` no OCR Gemini, com evento durável `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED`), anonimização semeada pelo namespace do caso, verificação LLM só com tokens (`ATTACHMENT_VERIFICATION`, `resolve_stage_model("llm1")`, sempre em `standard`), cluster `attachments`.
- `apps/doctor/` — `access.py::DoctorAccess` (`access_q`, `allows_case` por grupo/M:N), filas por grupo/especialidade + `Decididos Hoje` (equipe da especialidade), `presenters.py`, `forms.py`, viewer de PDF original (embed lazy ≥768px / PDF.js vendored no mobile).
- `apps/scheduler/` — confirmação/negação/intercorrência multi-unidade (labels configuráveis por env), `Processados Hoje` + `Histórico` (por carimbos `scheduling_decided_at/by`), guarda anti-negativa-médica no viewer de PDF.
- `apps/dashboard/` — métricas puras em fontes imutáveis (hoje/7d/30d/tudo + quebra por 7 grupos), detalhe com sumário clínico e trilha para `manager`/`admin`, PWA (`sw.js`, `scripts/generate_pwa_icons.py`), manual por papel (`templates/accounts/manual.html`, anti-drift).

## 4. Invariantes e regras não-negociáveis

- **Identidade SAR – HMD:** nome exibido `SAR – HMD`, primária `#0d4a8a`, `short_name "HMD"` e sigla `HMD` no ícone não devem ser alterados em alinhamentos visuais com o `ats-web`.
- **Autenticação e acesso:**
  - Login é sempre `username` = CPF normalizado, nunca `ad_upn` (`ad_upn` alimenta apenas Kerberos; `User.display_name` é exibição).
  - Admin local sem `ad_upn` autentica localmente em qualquer ambiente (ADR-0009).
  - Nenhuma rota, link ou formulário de troca de senha no perfil nem no Django Admin (ADR-0011; 3 rotas herdadas filtradas por nome em `HmdAdminSite`/`UserAdmin`; override de `templates/admin/base.html` coberto por teste anti-drift).
  - Guard de intranet para conjuntos exclusivamente restritos (`nir`, ADR-0002); bloqueio encerra a sessão.
- **Privacidade / PHI:**
  - **Zero-PHI estrito no perímetro externo:** LLMs e OCR externo só recebem texto anonimizado/tokenizado (fail-closed). A UI interna hospitalar (todos os perfis autenticados, incluindo painel) exibe identificação completa.
  - **Retenção temporária em `CLEANED` (ADR-0010):** `CASE_CLOSURE_MINIMIZATION_ENABLED=false` (default) retém dados clínicos/anexos na estabilização até v1.0; reversão usa flag + `manage.py purge_closed_case_data [--dry-run]`.
- **Domínio clínico e equipe:**
  - Policy clínica é sempre consultiva — recomenda e explica, nunca bloqueia decisão médica.
  - `Case.declared_group` nunca é reescrito silenciosamente pelo pipeline; casos sem exame catalogado do grupo seguem como linha única `Sem recomendação — <rótulo>` na fila do próprio grupo (excluídos de reapresentação e `prior_case`).
  - Escopo de **equipe** nos três papéis operacionais (qualquer `nir` opera casos ativos do NIR; médico vê `Decididos Hoje` da especialidade; agendador vê `Processados Hoje` da equipe).
  - Respostas finais ao NIR (confirmação U1/U2 e negativa médica) incluem `Médico responsável: {nome} — {CRM N}` via `doctor_credit_line` (degradação graciosa se sem CRM/decisor).

## 5. Armadilhas operacionais e verificação

- **Banco de teste:** nesta estação a porta do PostgreSQL de teste varia por projeto (ex.: `TEST_DB_PORT=55438`). Após mudar migrations, rode `pytest --create-db` uma vez (`TransactionTestCase` + `--reuse-db` apaga seeds de migration).
- **Timezone:** nunca compare `<aware>.date()` (UTC) com `timezone.localdate()` — entre 21:00 e 00:00 (`-03`) quebra. Use `timezone.localdate(<aware>)` (`apps/cases/day_bounds.py`).
- **Harness visual (`verify-hmd`):** instância loopback isolada em `config.settings.verify`, banco `hmd_verify_*`, `seed_verify` e `backends_verify` (recusa carregar fora de verify), login real via form Playwright e evidências em `tmp/verification/`.
- **Seeds e diagnósticos:** `manage.py seed_admin`, `manage.py seed_prompts` (33 templates, idempotente), `manage.py ad_check`, `manage.py llm_check`, `manage.py anonymization_benchmark`.

## 6. Estado atual e pendências abertas

- **Produção:** piloto em **fase 2** (AD/Kerberos + intake + workers ativos; topologia em `docs/runbook-deploy-producao.md`).
- **Último baseline arquivado (`2026-12-25`):** `google-genai-provider` (migration aditiva `0020_case_llm_execution_metadata`) + `gemini-flex-resilience` (sem migrations/seeds na Fase 2; 18 specs válidas).
- **Pendências operacionais abertas:**
  - Ativação controlada de `CASE_REAPPEARANCE_ENABLED` em produção (segue `false` por default; exige smoke com workers reais).
  - Encerramento administrativo pelo supervisor + reenvio corrigido pelo NIR do caso `FAILED` de produção de `2026-12-10` após deploy de `sem-recomendacao-por-grupo` (D11).
  - Benchmark de anonimização com corpus real e calibração de modelos flash/NER caso se decida reativar `ANONYMIZATION_USE_NER` (atualmente `false`, sem planos imediatos).
  - Revisão humana dos prompts LLM e avaliação de ativação da minimização (`CASE_CLOSURE_MINIMIZATION_ENABLED=true`) na v1.0 (ADR-0010).

# Tasks

- [x] S1 — Cliente `google-genai`, erros tipados (`transient`/`status_code`), settings/validação fail-closed, `import-linter` e secret `gemini_api_key` no compose
  Contract: slices/slice-001-gemini-client-settings.md

- [x] S2 — `Case.llm_execution_metadata` (migration + preservação no `CLEANED`), integração de `resolve_stage_model` em `llm1_service`/`llm2_service` e `llm_check` ciente do provedor
  Contract: slices/slice-002-pipeline-metadata-llm-check.md

- [ ] S3 — Alinhamento de `apps/attachments/verification.py` e `apps/attachments/vision.py` ao provedor ativo (`openrouter`/`gemini`) com `ensure_vision_ready()` fail-closed
  Contract: slices/slice-003-attachments-gemini-vision.md

## Workflow follow-up

- Executar smoke manual (fora do CI) com `manage.py llm_check`, 1 schema `LLM1`/`LLM2` e 1 OCR de imagem em `LLM_PROVIDER=gemini` antes de virar a chave em produção.
- Abrir change separada da Fase 2 (`gemini-flex-resilience`) após validação da Fase 1 em modo `standard`.
- Arquivar a change após revisão e aprovação humana (`openspec archive`).

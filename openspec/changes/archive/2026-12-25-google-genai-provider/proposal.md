# Proposal

## Why

Hoje o SAR – HMD depende exclusivamente da OpenRouter (via SDK `openai`) para o pipeline clínico (`LLM1`/`LLM2`), verificação de anexos e OCR multimodal. Adicionar o SDK oficial `google-genai` como segundo provedor em modo `standard` reduz o risco de indisponibilidade de um único gateway, permite acesso direto aos modelos Gemini e prepara a base para a futura adoção do tier econômico `flex` (Fase 2) sem alterar ainda a orquestração assíncrona nem as leases de lock.

## What Changes

- Adicionar seleção de provedor via `LLM_PROVIDER` (`openrouter` default | `gemini`), preservando retrocompatibilidade total quando o provedor ativo é `openrouter`.
- Adicionar cliente `GoogleGenAIClient` (SDK oficial `google-genai`, modo `standard`) com `GEMINI_API_KEY_FILE` (precedência sobre env, fail-closed), `LLM1_MODEL`/`LLM2_MODEL` com fallback opcional para `GEMINI_MODEL`, `GEMINI_THINKING_LEVEL` opcional (validado fail-closed em produção) e `GEMINI_STANDARD_TIMEOUT_SECONDS`.
- Estender `LlmError` de forma retrocompatível com `transient: bool` e `status_code: int | None` para classificar erros transitórios (`429`, `5xx`, timeout, rede) vs. permanentes (`4xx` definitivos).
- Alinhar `apps/attachments` ao provedor ativo: `verification.py` usa o cliente/resolução de modelo do provedor ativo e `vision.py` suporta OCR multimodal via `google-genai` (`Part.from_bytes` + `VISION_MODEL`), mantendo auditoria e comportamento fail-closed antes do envio externo.
- Persistir metadados técnicos de execução (sem PHI) em `Case.llm_execution_metadata`, preservados no `CLEANED`.
- Atualizar `manage.py llm_check` para reportar o provedor ativo e usar a resolução de modelo por estágio.
- Isolar `google.genai` por contrato `import-linter` e montar `gemini_api_key` apenas em `worker-llm` e `worker-attachments` no compose de produção.

### Non-goals (diferidos para Fase 2)

- Tier `flex`, retry não-bloqueante via `Schedule.ONCE` e fallback automático `flex -> standard`.
- Rotina `recover_stale_llm_cases`.
- Alteração de `Q_CLUSTER["ALT_CLUSTERS"]["llm"]` (`workers`, `timeout`, `retry`) e lease dedicada `CASE_LOCK_LEASE_SECONDS_LLM`.
- Troca de provedor em tempo de execução por requisição ou provedores mistos por estágio.

## Capabilities

### New Capabilities

Nenhuma.

### Modified Capabilities

- `llm-pipeline`: suporte ao provedor `google-genai` em modo `standard` com configuração fail-closed, structured output compatível, classificação transitório vs. permanente em `LlmError`, `llm_check` ciente do provedor e metadados técnicos `Case.llm_execution_metadata` preservados no `CLEANED`.
- `attachments`: OCR multimodal de visão e verificação de paciente alinhados ao provedor ativo (`openrouter` ou `gemini`), mantendo `ensure_vision_ready()` fail-closed antes da auditoria de envio externo.

## Impact

- **Código:** `apps/pipeline/llm.py`, `apps/pipeline/llm1_service.py`, `apps/pipeline/llm2_service.py`, `apps/pipeline/management/commands/llm_check.py`, `apps/attachments/vision.py`, `apps/attachments/verification.py`, `apps/cases/models.py` (1 migration).
- **Configuração e deploy:** `config/settings/base.py`, `config/settings/prod.py`, `pyproject.toml`, `.env.example`, `docker-compose.prod.yml`.
- **Rede externa:** egress opcional para `generativelanguage.googleapis.com` na rede `hospital_egress_hmd` quando `LLM_PROVIDER=gemini`.

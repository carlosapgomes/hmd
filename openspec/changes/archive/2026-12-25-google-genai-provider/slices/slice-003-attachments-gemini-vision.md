# Slice 003: Alinhamento de `apps/attachments` ao Provedor Ativo

## Identity
- **Slice:** 003 — Verificação e OCR multimodal de anexos alinhados ao provedor ativo
- **Change:** `google-genai-provider`
- **Task:** `../tasks.md` -> S3

## Objective
Fazer `apps/attachments/verification.py` e `apps/attachments/vision.py` respeitarem `LLM_PROVIDER` (`openrouter` ou `gemini`), preservando falha fechada de configuração antes do evento `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED` e isolamento de falhas por anexo.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/google-genai-provider/design.md` — seções D3 e D4
- `openspec/changes/google-genai-provider/specs/attachments/spec.md`
- `apps/pipeline/llm.py`
- `apps/attachments/verification.py`
- `apps/attachments/vision.py`
- `apps/attachments/tasks.py`
- `apps/attachments/tests/test_verification.py`
- `apps/attachments/tests/test_extraction.py`

## Requirements
- **R1** `apps/attachments/verification.py` resolve o modelo via `resolve_stage_model("llm1")` e continua usando `get_llm_client()` exclusivamente com tokens anonimizados, funcionando com `LLM_PROVIDER=gemini` e `GEMINI_MODEL` definido mesmo sem `LLM1_MODEL`.
- **R2** `apps/attachments/vision.py::ensure_vision_ready()` valida `VISION_MODEL` e a chave do provedor ativo (`OPENROUTER_API_KEY` em `openrouter`; `GEMINI_API_KEY` em `gemini`), levantando `LlmError("config")` ou `LlmError("auth")` **antes** de gravar `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED`.
- **R3** `apps/attachments/vision.py::transcribe_image(image_bytes, content_type)` despacha por `LLM_PROVIDER`: em `openrouter` preserva o fluxo `openai.OpenAI`/data-URL; em `gemini` usa `google.genai` com `types.Part.from_bytes(data=image_bytes, mime_type=content_type)` + `_TRANSCRIPTION_INSTRUCTION`, timeout em milissegundos (`GEMINI_STANDARD_TIMEOUT_SECONDS`), sem enviar `thinking_config` (desacoplado de `GEMINI_THINKING_LEVEL` para suportar modelos de visão distintos como `flash-lite`), e reutiliza o helper de mapeamento de erros para `LlmError` de `apps/pipeline/llm.py` (incluindo `transient`/`status_code` e resposta vazia → `invalid_response`).
- **R4** Falha de OCR ou verificação em modo `gemini` marca apenas o anexo como `failed` com evento `CASE_ATTACHMENT_FAILED`, sem bloquear o processamento do caso.

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | Teste pytest em `apps/attachments/tests/test_verification.py` com `LLM_PROVIDER=gemini`, `GEMINI_MODEL` e `LLM1_MODEL=""` confirmando envio do modelo resolvido e conteúdo só com tokens | Regressão dos testes existentes em `test_verification.py` |
| R2 | Teste pytest em `apps/attachments/tests/test_vision.py` (ou `test_extraction.py`) cobrindo `GEMINI_API_KEY=""` com `LLM_PROVIDER=gemini` e confirmando `LlmError("auth")` + zero eventos `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED` gravados | Teste equivalente para `VISION_MODEL=""` (`LlmError("config")`) |
| R3 | Testes pytest offline em `apps/attachments/tests/test_vision.py` mockando `google.genai` cobrindo `Part.from_bytes(data=..., mime_type=...)`, timeout em ms, ausência de `thinking_config` mesmo com `GEMINI_THINKING_LEVEL` preenchido, resposta vazia → `invalid_response`, `APIError(503)` transitório, `APIError(400)` permanente e caminho `openrouter` preservado | `uv run lint-imports` verde confirmando `google.genai` permitido apenas em `apps.pipeline` e `apps.attachments` |
| R4 | Teste pytest de extração/verificação falhando em `LLM_PROVIDER=gemini` verificando `attachment.status == "failed"`, evento `CASE_ATTACHMENT_FAILED` e caso não afetado | Regressão de `apps/attachments/tests/test_extraction.py` e `test_tasks.py` |

## Expected blast radius
```yaml
expected_files:
  - apps/attachments/verification.py
  - apps/attachments/vision.py
  - apps/attachments/tests/test_verification.py
  - apps/attachments/tests/test_extraction.py
  - apps/attachments/tests/test_vision.py
out_of_scope:
  - apps/attachments/models.py
  - apps/attachments/services.py
  - apps/attachments/views.py
  - apps/pipeline/llm.py
  - apps/cases/**
  - apps/doctor/**
  - apps/intake/**
  - apps/dashboard/**
  - config/settings/**
```
Preserved behavior: em `LLM_PROVIDER=openrouter`, OCR de imagem/PDF-imagem e verificação de paciente seguem idênticos ao comportamento atual; extração local de PDFs com camada de texto não dispara evento externo nem chama provedores LLM.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run pytest apps/attachments/tests/test_verification.py apps/attachments/tests/test_extraction.py apps/attachments/tests/test_vision.py`
- **Expected failure:** `RED` antes da implementação com `verification.py` enviando modelo vazio quando só `GEMINI_MODEL` está configurado, `ensure_vision_ready()` exigindo `OPENROUTER_API_KEY` mesmo em `LLM_PROVIDER=gemini`, e `transcribe_image()` tentando usar `openai.OpenAI` em vez de `google.genai`.
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, sem rede).

## Implementation constraints
- Reutilizar o helper de mapeamento de erros `google.genai -> LlmError` de `apps/pipeline/llm.py` (sem duplicar lógica de classificação HTTP/timeout/rede).
- Não estender o protocolo `LlmClient` para visão (domínio multimodal separado).
- Garantir que `ensure_vision_ready()` permaneça sem instanciar SDK e sem efeitos colaterais de auditoria quando a configuração falhar.
- Não implementar tier `flex` em anexos (sempre `standard`).

## Validation
- **Focused:** `uv run pytest apps/attachments/tests/test_verification.py apps/attachments/tests/test_extraction.py apps/attachments/tests/test_vision.py apps/attachments/tests/test_tasks.py`
- **Structural:** confirmar no teste de `ensure_vision_ready()` + extração que `CaseEvent.objects.filter(event_type=CaseEventType.CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED).count() == 0` quando `GEMINI_API_KEY` está vazia (aprova: 0; falha: >= 1).
- **Project gates:** conforme `AGENTS.md`.
- **Runtime / UI verification:** não aplicável neste slice (smoke real com rede fica no follow-up manual da change).

## Acceptance criteria
- [ ] `R1` aprovado: `verification.py` usa `resolve_stage_model("llm1")` e funciona com `LLM_PROVIDER=gemini` + `GEMINI_MODEL` sem `LLM1_MODEL`.
- [ ] `R2` aprovado: `ensure_vision_ready()` valida a chave do provedor ativo e impede `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED` quando ausente.
- [ ] `R3` aprovado: `transcribe_image()` suporta `gemini` via `Part.from_bytes` com timeout em ms, sem enviar `thinking_config` (desacoplado de `GEMINI_THINKING_LEVEL`), mapeamento `LlmError` reutilizado e caminho `openrouter` intacto.
- [ ] `R4` aprovado: falha de OCR/verificação em `gemini` marca somente o anexo como `failed` com `CASE_ATTACHMENT_FAILED`, sem bloquear o caso.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, se o helper de mapeamento em `apps/pipeline/llm.py` não for suficiente sem alterar o contrato do Slice 001, ou se surgir decisão de produto/segurança/escopo não aprovada. O worker conclui **somente** com `READY_FOR_REVIEW` (todas as evidências coletadas) ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

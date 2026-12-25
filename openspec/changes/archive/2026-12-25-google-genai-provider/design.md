# Design

## Context

Veja `proposal.md` para motivação e escopo. Hoje o pipeline (`apps/pipeline/llm.py`) expõe o protocolo `LlmClient` e a factory injetável `LLM_CLIENT_FACTORY` (default `create_openrouter_client`), consumidos por `llm1_service.py`, `llm2_service.py`, `manage.py llm_check` e `apps/attachments/verification.py`. O OCR multimodal em `apps/attachments/vision.py` instancia `openai.OpenAI` diretamente com `OPENROUTER_API_KEY` e `VISION_MODEL`. A suíte de testes é 100% offline.

O `Case` (`apps/cases/models.py`) possui os campos `structured_data`, `summary_text`, `suggested_action` e `policy_result`, mas não registra metadados técnicos de execução LLM (`provider`, modelo efetivo e `service_tier`).

## Goals / Non-Goals

**Goals:**
- Suportar `LLM_PROVIDER=openrouter|gemini` (default `openrouter`) com retrocompatibilidade total para OpenRouter.
- Cobrir `LLM1`, `LLM2`, `attachments/verification.py` e `attachments/vision.py` pelo provedor ativo usando o SDK oficial `google-genai` em modo `standard`.
- Classificar falhas transitórias vs. permanentes em `LlmError` sem quebrar consumidores existentes.
- Persistir metadados técnicos sem PHI em `Case.llm_execution_metadata` (preservados em `CLEANED`).
- Manter fronteiras `import-linter`, `mypy --strict` e testes 100% offline.

**Non-Goals:**
- Modo `flex`, retry não-bloqueante (`Schedule.ONCE`), fallback automático `flex -> standard` e `recover_stale_llm_cases` (Fase 2).
- Alteração de `Q_CLUSTER["ALT_CLUSTERS"]["llm"]` (`workers`, `timeout`, `retry`) ou criação de lease dedicada `CASE_LOCK_LEASE_SECONDS_LLM` (Fase 2).

## Decisions

### D1 — Seleção de provedor e factory (`apps/pipeline/llm.py`)

- `LLM_PROVIDER` aceita `"openrouter"` (default) ou `"gemini"`.
- Introduzir `create_default_llm_client() -> LlmClient` como novo default de `settings.LLM_CLIENT_FACTORY`, despachando para `OpenRouterClient` ou `GoogleGenAIClient` conforme `settings.LLM_PROVIDER`.
- Preservar `create_openrouter_client()` e o suporte a `override_settings(LLM_CLIENT_FACTORY=...)` nos testes.
- Introduzir `resolve_stage_model(stage: Literal["llm1", "llm2"]) -> str`:
  - lê `LLM1_MODEL` ou `LLM2_MODEL`;
  - quando vazio e `LLM_PROVIDER == "gemini"`, faz fallback para `GEMINI_MODEL`;
  - fora disso, retorna `""` (comportamento fail-fast preservado).
- **Alternativa considerada:** provedores mistos por estágio (`LLM1_PROVIDER`/`LLM2_PROVIDER`). Rejeitada por aumentar complexidade de segredos e configuração sem necessidade imediata.

### D2 — `GoogleGenAIClient` e particularidades do SDK `google-genai`

- Dependência oficial `google-genai>=1.75.0`, pinada no `pyproject.toml`.
- Timeout em **milissegundos**: `genai.Client(api_key=..., http_options={"timeout": timeout_seconds * 1000})`. Só passar `http_options` quando `timeout_seconds` for definido.
- Mensagens: extrair mensagens `role == "system"` para `system_instruction` em `GenerateContentConfig`; enviar as demais em `contents`.
- Structured output: sempre usar:
  ```python
  types.GenerateContentConfig(
      response_mime_type="application/json",
      response_json_schema=json_schema["schema"],
  )
  ```
  Nunca usar `response_schema=PydanticModel` (evita rejeição de `additionalProperties` e constraints como `Field(ge=0)`). Durante a implementação, validar em teste unitário e smoke manual que o output de `normalize_schema_for_response_format` é aceito pelo endpoint Gemini.
- `thinking_config`: anexar `types.ThinkingConfig(thinking_level=types.ThinkingLevel(level.upper()))` **apenas** quando `GEMINI_THINKING_LEVEL` estiver preenchido (nunca hardcoded).
- Preparar `with_overrides(*, service_tier: str | None = None, timeout_seconds: int | None = None)` retornando nova instância mantendo credencial, modelo base e `thinking_level`, operando apenas em `standard` na Fase 1.
- **Alternativa considerada:** usar o endpoint OpenAI-compatible do Google. Rejeitada porque não expõe nativamente `service_tier="flex"`, `thinking_config` e `response_json_schema` da mesma forma que o SDK `google-genai`, dificultando a Fase 2.

### D3 — Extensão retrocompatível de `LlmError`

- Estender `LlmError` em `apps/pipeline/llm.py` com dois atributos opcionais:
  ```python
  transient: bool = False
  status_code: int | None = None
  ```
- Mapeamento no `GoogleGenAIClient`:
  - `google.genai.errors.APIError` com `code in {401, 403}` → `kind="auth"`, `transient=False`, `status_code=exc.code`;
  - `APIError` com `code == 429` → `kind="rate_limit"`, `transient=True`, `status_code=429`;
  - `APIError` com `code in {500, 502, 503, 504}` → `kind="other"`, `transient=True`, `status_code=exc.code`;
  - demais `APIError` `4xx` → `kind="other"`, `transient=False`, `status_code=exc.code`;
  - `(TimeoutError, httpx.TimeoutException)` → `kind="timeout"`, `transient=True`;
  - `httpx.TransportError` → `kind="network"`, `transient=True`;
  - resposta vazia/sem texto → `kind="invalid_response"`, `transient=False`.
- Alinhar `OpenRouterClient` marcando `transient=True` em `rate_limit`, `timeout` e `network`.
- **Alternativa considerada:** criar `TransientLlmError(LlmClientError)`. Rejeitada para preservar compatibilidade direta com `llm_check`, `apps/attachments` e testes existentes que capturam `LlmError`.

### D4 — `apps/attachments/vision.py` e `apps/attachments/verification.py`

- `ensure_vision_ready()` valida `VISION_MODEL` e a chave do provedor ativo (`OPENROUTER_API_KEY` ou `GEMINI_API_KEY`), mantendo falha fechada **antes** do registro de `CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED`.
- `transcribe_image(image_bytes, content_type)` despacha por `LLM_PROVIDER`:
  - `openrouter`: mantém o fluxo atual via `openai.OpenAI` com data-URL;
  - `gemini`: usa `genai.Client` (mesmo `http_options` de timeout, sem enviar `thinking_config` — desacoplado de `GEMINI_THINKING_LEVEL` para suportar modelos de visão distintos como `flash-lite`) enviando `types.Part.from_bytes(data=image_bytes, mime_type=content_type)` + `_TRANSCRIPTION_INSTRUCTION`, com o mesmo mapeamento para `LlmError` (reaproveitando helper de mapeamento compartilhado de `apps/pipeline/llm.py`).
- `verification.py` continua usando `get_llm_client()` e passa a chamar `resolve_stage_model("llm1")` em vez de ler `settings.LLM1_MODEL` diretamente.

### D5 — Persistência técnica (`Case.llm_execution_metadata`)

- Novo campo `llm_execution_metadata = models.JSONField(default=dict, blank=True)` em `apps/cases/models.py` (1 migration).
- Gravado por `llm1_service` e `llm2_service` no mesmo `transaction.atomic()` do salvamento do artefato:
  ```json
  {
    "provider": "gemini",
    "llm1": {"model": "...", "service_tier": "standard"},
    "llm2": {"model": "...", "service_tier": "standard"}
  }
  ```
- Não contém texto clínico, tokens nem qualquer PHI.
- Mantido **fora** de `_CLEANED_EMPTY_VALUES`, sobrevivendo à minimização em `CLEANED` (compatível com ADR-0010, que minimiza apenas dados clínicos e anexos).

### D6 — Settings, segredos, deploy e governança

- `config/settings/base.py`:
  - `LLM_PROVIDER = os.environ.get("LLM_PROVIDER", "openrouter").strip().lower()`
  - `GEMINI_API_KEY`: via `secret_from_env` com precedência `GEMINI_API_KEY_FILE` > `GEMINI_API_KEY` > `GOOGLE_API_KEY` (reaproveitando o padrão de `OPENROUTER_API_KEY_FILE`).
  - `GEMINI_MODEL = os.environ.get("GEMINI_MODEL", "")`
  - `GEMINI_THINKING_LEVEL = os.environ.get("GEMINI_THINKING_LEVEL", "").strip().lower()`
  - `GEMINI_STANDARD_TIMEOUT_SECONDS = int(os.environ.get("GEMINI_STANDARD_TIMEOUT_SECONDS", "120"))`
- `config/settings/prod.py` (fail-closed com `ImproperlyConfigured`):
  - `LLM_PROVIDER` fora de `{"openrouter", "gemini"}`;
  - `GEMINI_THINKING_LEVEL` preenchido e fora de `{"minimal", "low", "medium", "high"}`;
  - `GEMINI_STANDARD_TIMEOUT_SECONDS <= 0`.
- `docker-compose.prod.yml` e `.env.example`:
  - Adicionar secret `gemini_api_key` (default `./secrets/gemini_api_key.txt`) montado apenas em `worker-llm` e `worker-attachments`.
  - Documentar passthrough de `LLM_PROVIDER`, `GEMINI_MODEL`, `GEMINI_THINKING_LEVEL`, `GEMINI_STANDARD_TIMEOUT_SECONDS` e `GEMINI_API_KEY_FILE`.
  - Nota operacional: liberar egress HTTPS para `generativelanguage.googleapis.com` na rede `hospital_egress_hmd` antes de ativar `LLM_PROVIDER=gemini`.
- `pyproject.toml`:
  - Adicionar `google-genai` pinada.
  - Adicionar contrato `import-linter` proibindo `google.genai` fora de `apps.pipeline` e `apps.attachments` (e em `apps.anonymization`).
  - Adicionar override `mypy` apenas se `google-genai` não declarar `py.typed`.
- `apps/pipeline/management/commands/llm_check.py`:
  - Usar `resolve_stage_model` e incluir `provider=<LLM_PROVIDER>` na saída por estágio.

## Risks / Trade-offs

- **[Incompatibilidade de JSON Schema com Gemini]** → `normalize_schema_for_response_format` injeta `additionalProperties: false` e `required` em todos os objetos. Mitigação: testar os schemas reais contra o endpoint Gemini em smoke manual antes de ativar em produção (Fase 1).
- **[Qualidade clínica dos 33 prompts]** → Os prompts foram calibrados via OpenRouter. Mitigação: rodar bateria de smoke comparativa em modo `standard` (validando schema strict e `ptbr_language_guard`) antes da migração em produção e da Fase 2 (`flex`).
- **[Segredo ausente / egress bloqueado]** → Ativar `LLM_PROVIDER=gemini` sem secret ou liberação de firewall causaria falhas. Mitigação: `LLM_PROVIDER` continua `openrouter` por default; `llm_check` valida conectividade manualmente antes da virada.
- **[Dependência de rede em `attachments`]** → Como `vision.py` também usa o provedor ativo, um único secret `gemini_api_key` basta para `worker-attachments` em modo Gemini, mas o `VISION_MODEL` deve ser compatível com o provedor selecionado.

## Migration Plan

1. Deploy da Fase 1 com `LLM_PROVIDER=openrouter` (default) e migration aditiva `Case.llm_execution_metadata`.
2. Provisionar `./secrets/gemini_api_key.txt` (uid/gid `10001`), confirmar egress para `generativelanguage.googleapis.com` e validar `manage.py llm_check` com `LLM_PROVIDER=gemini`.
3. Virar `LLM_PROVIDER=gemini` (e `VISION_MODEL`/`GEMINI_MODEL` compatíveis) em `worker-llm` e `worker-attachments`.
4. **Rollback:** retornar `LLM_PROVIDER=openrouter` e reiniciar `worker-llm`/`worker-attachments` (zero perda de dados, migration aditiva compatível).

# Slice 001: Cliente `google-genai`, Erros Tipados e Configuração

## Identity
- **Slice:** 001 — Cliente `google-genai`, erros tipados e configuração fail-closed
- **Change:** `google-genai-provider`
- **Task:** `../tasks.md` -> S1

## Objective
Adicionar o SDK oficial `google-genai` em modo `standard` com isolamento `import-linter`, settings e validação fail-closed em produção, `resolve_stage_model`, extensão retrocompatível de `LlmError` e provisionamento de credencial no compose de produção, preservando o comportamento atual do provedor `openrouter`.

## Read first
- `AGENTS.md`
- `PROJECT_CONTEXT.md`
- `openspec/changes/google-genai-provider/design.md` — seções D1, D2, D3 e D6
- `openspec/changes/google-genai-provider/specs/llm-pipeline/spec.md`
- `pyproject.toml`
- `config/settings/base.py`
- `config/settings/prod.py`
- `apps/pipeline/llm.py`
- `apps/pipeline/tests/test_llm_client.py`
- `apps/accounts/tests/test_prod_secrets.py`
- `docker-compose.prod.yml`
- `.env.example`

## Requirements
- **R1** `pyproject.toml` declara e pina `google-genai>=1.75.0`, adiciona contrato `import-linter` proibindo `google.genai` fora de `apps.pipeline` e `apps.attachments` (incluindo `apps.anonymization` e apps de UI) e mantém checagem de tipos estrita sem erros (adicionando override `mypy` apenas se `google-genai` não declarar `py.typed`).
- **R2** `config/settings/base.py` define `LLM_PROVIDER` (default `"openrouter"`, normalizado `strip().lower()`), `GEMINI_API_KEY` via `secret_from_env` com precedência `GEMINI_API_KEY_FILE` > `GEMINI_API_KEY` > `GOOGLE_API_KEY`, `GEMINI_MODEL` (default `""`), `GEMINI_THINKING_LEVEL` (default `""`, normalizado `strip().lower()`) e `GEMINI_STANDARD_TIMEOUT_SECONDS` (default `120`). `config/settings/prod.py` falha fechado com `ImproperlyConfigured` se `LLM_PROVIDER` estiver fora de `{"openrouter", "gemini"}`, se `GEMINI_THINKING_LEVEL` preenchido estiver fora de `{"minimal", "low", "medium", "high"}`, ou se `GEMINI_STANDARD_TIMEOUT_SECONDS <= 0`.
- **R3** `apps/pipeline/llm.py` estende `LlmError` com `transient: bool = False` e `status_code: int | None = None` de forma retrocompatível (chamadas antigas `LlmError(kind, msg)` continuam válidas), marca `rate_limit`/`timeout`/`network` como `transient=True` no `OpenRouterClient`, expõe `resolve_stage_model(stage)` (`LLM1_MODEL`/`LLM2_MODEL` com fallback para `GEMINI_MODEL` apenas quando `LLM_PROVIDER == "gemini"`) e expõe `create_default_llm_client()` como default de `LLM_CLIENT_FACTORY` (preservando `create_openrouter_client()` e injeção via `override_settings`).
- **R4** `GoogleGenAIClient` em `apps/pipeline/llm.py` instancia o SDK com `http_options={"timeout": timeout_seconds * 1000}` quando houver timeout definido, separa mensagens `system` (`system_instruction`) das demais (`contents`), envia structured output via `response_mime_type="application/json"` + `response_json_schema=json_schema["schema"]` (nunca `response_schema`), envia `thinking_config` apenas quando `GEMINI_THINKING_LEVEL` estiver preenchido, expõe `with_overrides(*, service_tier=None, timeout_seconds=None)` (operando em `standard`) e reutiliza um helper de mapeamento de erros para `LlmError` (`401/403` → `auth` permanente; `429` → `rate_limit` transitório; `500/502/503/504` → `other` transitório; demais `4xx` → `other` permanente; `TimeoutError`/`httpx.TimeoutException` → `timeout` transitório; `httpx.TransportError` → `network` transitório; resposta vazia → `invalid_response` permanente).
- **R5** `.env.example` e `docker-compose.prod.yml` adicionam o secret `gemini_api_key` montado exclusivamente em `worker-llm` e `worker-attachments` (nunca em `web`/`worker-pdf`/`worker-anonymization`/`migrate`), com passthrough das variáveis Gemini e nota operacional de egress HTTPS para `generativelanguage.googleapis.com` na rede `hospital_egress_hmd`.

## Requirement -> Evidence Matrix

| Requirement | Primary evidence | Secondary evidence |
| --- | --- | --- |
| R1 | `uv run lint-imports` verde com novo contrato `google.genai` | Checagem `rg "google-genai" pyproject.toml` confirmando pinagem + `uv run mypy .` |
| R2 | Testes pytest de `base.py`/`prod.py` cobrindo defaults, precedência `GEMINI_API_KEY_FILE` > `GEMINI_API_KEY` > `GOOGLE_API_KEY` e `ImproperlyConfigured` para cada valor inválido | Inspeção de `config/settings/prod.py` |
| R3 | Testes pytest em `apps/pipeline/tests/test_llm_client.py` cobrindo `LlmError(kind, msg)` legado, `transient=True` no OpenRouter, `resolve_stage_model` e `create_default_llm_client` | Retrocompatibilidade da suíte existente em `apps/pipeline/tests/test_llm_client.py` |
| R4 | Testes pytest offline em `apps/pipeline/tests/test_llm_client.py` mockando `google.genai` cobrindo timeout em ms, `system_instruction`, `response_json_schema`, ausência/presença de `thinking_config`, `with_overrides` e matriz de erros `401/403/429/500/503/400/TimeoutError/TransportError/empty` | Checagem estrutural `rg "response_schema=" apps/pipeline/llm.py` retornando vazio (aprova: 0 ocorrências; falha: >= 1) |
| R5 | Checagem estrutural em `docker-compose.prod.yml` e `.env.example` confirmando `gemini_api_key` somente em `worker-llm` e `worker-attachments` | Validação sintática do compose (`docker compose -f docker-compose.prod.yml config --quiet` ou equivalente se envs obrigatórias ausentes) |

## Expected blast radius
```yaml
expected_files:
  - pyproject.toml
  - uv.lock
  - config/settings/base.py
  - config/settings/prod.py
  - apps/pipeline/llm.py
  - apps/pipeline/tests/test_llm_client.py
  - apps/accounts/tests/test_prod_secrets.py
  - docker-compose.prod.yml
  - .env.example
out_of_scope:
  - apps/cases/models.py
  - apps/cases/closure.py
  - apps/cases/locks.py
  - apps/pipeline/llm1_service.py
  - apps/pipeline/llm2_service.py
  - apps/pipeline/orchestrator.py
  - apps/pipeline/management/commands/llm_check.py
  - apps/attachments/**
```
Preserved behavior: com `LLM_PROVIDER` ausente ou `"openrouter"`, `create_default_llm_client()` continua retornando `OpenRouterClient`, `create_openrouter_client()` permanece intacto, `override_settings(LLM_CLIENT_FACTORY=...)` segue funcionando e nenhum teste toca a rede externa.

## Failing-before plan
- **Surface:** TDD (`pytest`)
- **Target:** `uv run pytest apps/pipeline/tests/test_llm_client.py apps/accounts/tests/test_prod_secrets.py`
- **Expected failure:** `RED` antes da implementação com `ImportError`/`AttributeError` para `GoogleGenAIClient`, `resolve_stage_model`, `create_default_llm_client`, `LlmError.transient`/`status_code` e falhas de validação em `config/settings/prod.py` para valores inválidos de `LLM_PROVIDER`, `GEMINI_THINKING_LEVEL` e `GEMINI_STANDARD_TIMEOUT_SECONDS`.
- **Cycle:** `RED -> GREEN -> REFACTOR` (testes 100% offline, sem rede).

## Implementation constraints
- Reutilizar `config.settings._secrets.secret_from_env` para leitura de `GEMINI_API_KEY_FILE` (respeitando precedência sobre `GEMINI_API_KEY` e fallback `GOOGLE_API_KEY`).
- Nunca enviar `response_schema=PydanticModel` nem fixar `thinking_level` hardcoded.
- Mensagens de erro nunca devem carregar payload, chave de API ou PHI.
- Manter helper público de mapeamento de erros de `google.genai` em `apps/pipeline/llm.py` para reuso direto pelo Slice 003 (`apps/attachments/vision.py`).
- Não implementar tier `flex`, retry `Schedule.ONCE`, fallback automático ou alterações de `Q_CLUSTER` (diferidos para a Fase 2).

## Validation
- **Focused:** `uv run pytest apps/pipeline/tests/test_llm_client.py apps/accounts/tests/test_prod_secrets.py`
- **Structural:** `rg "response_schema=" apps/pipeline/llm.py` (esperado: 0 ocorrências) e `rg -n "gemini_api_key" docker-compose.prod.yml` (esperado: presente em `secrets:` raiz e apenas nos serviços `worker-llm` e `worker-attachments`).
- **Project gates:** conforme `AGENTS.md`.
- **Runtime / UI verification:** não aplicável neste slice (sem UI; smoke real com rede fica no follow-up manual da change).

## Acceptance criteria
- [ ] `R1` aprovado: `google-genai>=1.75.0` pinado, contrato `import-linter` ativo e `lint-imports`/`mypy` sem erros.
- [ ] `R2` aprovado: defaults em `base.py` e validações fail-closed em `prod.py` provados por testes pytest.
- [ ] `R3` aprovado: `LlmError` retrocompatível com `transient`/`status_code`, `resolve_stage_model` e `create_default_llm_client` provados por testes pytest.
- [ ] `R4` aprovado: `GoogleGenAIClient` coberto por testes offline para timeout em ms, `system_instruction`, `response_json_schema`, `thinking_config` condicional, `with_overrides` e toda a matriz de erros (`401/403/429/5xx/400/timeout/network/empty`).
- [ ] `R5` aprovado: `gemini_api_key` em `docker-compose.prod.yml` restrito a `worker-llm` e `worker-attachments`, com `.env.example` documentando envs e egress.
- [ ] Nenhum arquivo em `out_of_scope` alterado e todos os gates aplicáveis de `AGENTS.md` verdes.

## Escalation conditions
Parar e retornar `BLOCKED_NEEDS_DECISION` se houver contradição no contrato, incompatibilidade real do pacote `google-genai` com Python 3.13 / dependências pinadas, decisão de produto/arquitetura/segurança não aprovada ou expansão material de escopo. O worker conclui **somente** com `READY_FOR_REVIEW` (todas as evidências coletadas) ou `BLOCKED_NEEDS_DECISION`, sem editar `tasks.md` nem criar commits.

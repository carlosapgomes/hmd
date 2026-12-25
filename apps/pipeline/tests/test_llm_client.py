"""Testes do cliente OpenRouter e do comando ``llm_check`` (slice 001, R1–R6).

Cobre o contrato do slice **sem rede**:

- R2/R3: ``LlmError(kind)`` com os kinds estáveis; mapeamento de cada kind pelos
  erros REAIS da SDK openai 3.8.0 (instâncias reais de ``AuthenticationError``/
  ``PermissionDeniedError``/``RateLimitError``/``APITimeoutError``/
  ``APIConnectionError``/``APIStatusError`` com objetos de transporte stub —
  a SDK apenas armazena/lê o status, nenhuma chamada de rede); ``complete``
  devolve o conteúdo e envolve ``json_schema`` no formato strict do endpoint;
  ausência de ``OPENROUTER_API_KEY`` falha fechado com kind ``auth``;
- R4/R6: factory injetável via ``settings.LLM_CLIENT_FACTORY`` (fakes via
  ``override_settings``, padrão ``KERBEROS_CLIENT_FACTORY`` do change 02);
- R5: ``llm_check`` com fake ok (exit 0, modelos/latências reportados), com
  fake auth-fail (exit ≠ 0 e kind reportado) e com modelo não configurado
  (ausência reportada e exit ≠ 0).
"""

from __future__ import annotations

import io
from collections.abc import Sequence
from types import SimpleNamespace
from typing import Any, ClassVar, cast

import httpx
import httpx2
import openai
import pytest
from django.core.management import CommandError, call_command
from django.test import override_settings
from google.genai import errors as genai_errors
from google.genai import types as genai_types

import apps.pipeline.llm as llm_module
from apps.pipeline.llm import LlmClient, LlmError

MINIMAL_MESSAGES: Sequence[dict[str, str]] = [
    {"role": "user", "content": "Responda: ok"},
]

# Resposta de chat fake (shape ``choices[0].message.content`` da SDK).
OK_RESPONSE = SimpleNamespace(
    choices=[SimpleNamespace(message=SimpleNamespace(content="resposta-ok"))]
)


def _chat_response(content: str | None) -> Any:
    """Resposta de chat fake com o conteúdo desejado (``None`` simula vazio)."""
    return SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content=content))])


class FakeOpenAI:
    """Substituto de ``openai.OpenAI`` sem rede (padrão FakeKerbrosClient).

    ``script`` é o roteiro de resultados de cada chamada de
    ``chat.completions.create`` (exceção a levantar ou resposta fake).
    Instâncias registram ``(api_key, base_url, timeout)`` e os kwargs de cada
    chamada — o cliente real é exercitado ponta a ponta sobre o transporte
    fake.
    """

    instances: ClassVar[list[FakeOpenAI]] = []
    script: ClassVar[list[Any]] = []

    def __init__(self, *, api_key: str, base_url: str, timeout: float) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.calls: list[dict[str, Any]] = []
        FakeOpenAI.instances.append(self)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = FakeOpenAI.script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class _StubRequest:
    """Objeto mínimo aceito como ``request`` pelos erros de transporte da SDK."""


class _StubResponse:
    """Objeto mínimo aceito como ``response`` pelos erros de status da SDK."""

    def __init__(self, status_code: int) -> None:
        self.status_code = status_code
        self.request = _StubRequest()
        self.headers: dict[str, str] = {}


@pytest.fixture(autouse=True)
def _clean_fake_state() -> None:
    """Estado das fakes de classe é isolado entre testes."""
    FakeOpenAI.instances = []
    FakeOpenAI.script = []


def _patch_openai(monkeypatch: pytest.MonkeyPatch) -> None:
    """Troca o ``OpenAI`` do módulo ``apps.pipeline.llm`` pelo fake."""
    monkeypatch.setattr(llm_module, "OpenAI", FakeOpenAI)


def _sdk_error(exc_type: Any, status_code: int) -> Exception:
    """Instância REAL de um erro da SDK openai (3.8.0) sem tocar a rede.

    Erros de status (``APIStatusError`` e subclasses: 401/403/429/5xx) recebem
    ``response``; os de transporte (conexão/timeout) recebem ``request``. Os
    objetos HTTP são stub mínimo — a SDK só armazena/lê status e headers; o que
    importa para o mapeamento é a CLASSE real da exceção levantada.
    """
    if exc_type is openai.APITimeoutError:
        return cast(Exception, exc_type(request=cast(Any, _StubRequest())))
    if issubclass(exc_type, openai.APIStatusError):
        return cast(
            Exception,
            exc_type(
                "erro fake da sdk", response=cast(Any, _StubResponse(status_code or 500)), body=None
            ),
        )
    return cast(Exception, exc_type(message="erro fake da sdk", request=cast(Any, _StubRequest())))


class TestLlmError:
    """R2: exceção tipada com ``kind``, ``transient`` e ``status_code``."""

    def test_exposes_kind_and_message(self) -> None:
        error = LlmError("timeout", "Tempo limite excedido.")

        assert error.kind == "timeout"
        assert error.transient is False
        assert error.status_code is None
        assert "Tempo limite" in str(error)

    def test_exposes_transient_and_status_code(self) -> None:
        error = LlmError("rate_limit", "429", transient=True, status_code=429)

        assert error.kind == "rate_limit"
        assert error.transient is True
        assert error.status_code == 429


class TestOpenRouterClientConfig:
    """R3/R4: cliente real usa as envs; ausência de chave falha fechado."""

    def test_default_factory_points_to_real_client(self) -> None:
        from django.conf import settings

        assert settings.LLM_CLIENT_FACTORY == "apps.pipeline.llm.create_default_llm_client"

    def test_construction_reads_settings(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_openai(monkeypatch)
        with override_settings(
            OPENROUTER_API_KEY="chave-fake",
            OPENROUTER_BASE_URL="https://openrouter.example/api/v1",
            LLM_TIMEOUT_SECONDS=7,
        ):
            client = llm_module.OpenRouterClient()

        assert FakeOpenAI.instances[0].api_key == "chave-fake"
        assert FakeOpenAI.instances[0].base_url == "https://openrouter.example/api/v1"
        assert FakeOpenAI.instances[0].timeout == 7
        assert client is not None

    def test_missing_api_key_fails_closed(self) -> None:
        with override_settings(OPENROUTER_API_KEY=""):
            with pytest.raises(LlmError) as excinfo:
                llm_module.OpenRouterClient()

        assert excinfo.value.kind == "auth"

    def test_base_url_default_is_openrouter(self) -> None:
        from django.conf import settings

        assert settings.OPENROUTER_BASE_URL == "https://openrouter.ai/api/v1"


class TestComplete:
    """R3: ``complete`` devolve conteúdo e monta o formato strict."""

    def _client(self, monkeypatch: pytest.MonkeyPatch) -> llm_module.OpenRouterClient:
        _patch_openai(monkeypatch)
        with override_settings(OPENROUTER_API_KEY="chave-fake"):
            return llm_module.OpenRouterClient()

    def test_complete_returns_content(self, monkeypatch: pytest.MonkeyPatch) -> None:
        FakeOpenAI.script = [OK_RESPONSE]
        client = self._client(monkeypatch)

        content = client.complete("modelo-teste", MINIMAL_MESSAGES)

        assert content == "resposta-ok"
        request = FakeOpenAI.instances[0].calls[0]
        assert request["model"] == "modelo-teste"
        assert request["messages"] == list(MINIMAL_MESSAGES)
        assert "response_format" not in request

    def test_complete_wraps_json_schema_in_strict_format(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        FakeOpenAI.script = [OK_RESPONSE]
        client = self._client(monkeypatch)
        schema: dict[str, Any] = {"type": "object", "properties": {}}

        client.complete(
            "modelo-teste",
            MINIMAL_MESSAGES,
            json_schema={"name": "llm1_response", "schema": schema},
        )

        request = FakeOpenAI.instances[0].calls[0]
        assert request["response_format"] == {
            "type": "json_schema",
            "json_schema": {
                "name": "llm1_response",
                "schema": schema,
                "strict": True,
            },
        }

    def test_malformed_json_schema_raises_value_error(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        FakeOpenAI.script = [OK_RESPONSE]
        client = self._client(monkeypatch)

        with pytest.raises(ValueError):
            client.complete("modelo-teste", MINIMAL_MESSAGES, json_schema={"name": ""})

    def test_empty_content_raises_invalid_response(self, monkeypatch: pytest.MonkeyPatch) -> None:
        FakeOpenAI.script = [_chat_response(None)]
        client = self._client(monkeypatch)

        with pytest.raises(LlmError) as excinfo:
            client.complete("modelo-teste", MINIMAL_MESSAGES)

        assert excinfo.value.kind == "invalid_response"


class TestErrorKindsMapping:
    """R2/R3: cada kind mapeado pelo erro REAL da SDK levantado pela SDK fake."""

    @pytest.mark.parametrize(
        ("exc_factory", "expected_kind", "expected_transient"),
        [
            pytest.param(
                lambda: _sdk_error(openai.AuthenticationError, 401),
                "auth",
                False,
                id="authentication_error_401",
            ),
            pytest.param(
                lambda: _sdk_error(openai.PermissionDeniedError, 403),
                "auth",
                False,
                id="permission_denied_403",
            ),
            pytest.param(
                lambda: _sdk_error(openai.RateLimitError, 429),
                "rate_limit",
                True,
                id="rate_limit_429",
            ),
            pytest.param(
                lambda: _sdk_error(openai.APITimeoutError, 0),
                "timeout",
                True,
                id="api_timeout_error",
            ),
            pytest.param(
                lambda: _sdk_error(openai.APIConnectionError, 0),
                "network",
                True,
                id="api_connection_error",
            ),
            pytest.param(
                lambda: _sdk_error(openai.APIStatusError, 500),
                "other",
                False,
                id="api_status_error_500",
            ),
        ],
    )
    def test_maps_each_sdk_error_kind(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exc_factory: Any,
        expected_kind: str,
        expected_transient: bool,
    ) -> None:
        FakeOpenAI.script = [exc_factory()]
        _patch_openai(monkeypatch)
        with override_settings(OPENROUTER_API_KEY="chave-fake"):
            client = llm_module.OpenRouterClient()

        with pytest.raises(LlmError) as excinfo:
            client.complete("modelo-teste", MINIMAL_MESSAGES)

        assert excinfo.value.kind == expected_kind
        assert excinfo.value.transient is expected_transient


class FakeLlmClient(LlmClient):
    """Cliente fake da factory (R4/R6): registra chamadas e devolve resposta."""

    def __init__(self) -> None:
        self.calls: list[tuple[str, Sequence[dict[str, str]]]] = []
        self.error: LlmError | None = None

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append((model, messages))
        if self.error is not None:
            raise self.error
        return "ok"


class TestFactoryInjection:
    """R4/R6: factory injetável via settings — zero rede na suíte."""

    def test_get_llm_client_returns_fake_from_settings(self) -> None:
        fake = FakeLlmClient()
        with override_settings(LLM_CLIENT_FACTORY=lambda: fake):
            client = llm_module.get_llm_client()

        assert client is fake
        assert client.complete("modelo-teste", MINIMAL_MESSAGES) == "ok"


class TestLlmCheck:
    """R5/R6: comando manual reporta modelo/latência/kind e exit ≠ 0 na falha."""

    MODELS_CONF: dict[str, str] = {
        "LLM1_MODEL": "modelo-1",
        "LLM2_MODEL": "modelo-2",
        "OPENROUTER_API_KEY": "chave-fake",
    }

    def _call(
        self,
        fake: FakeLlmClient,
        stdout: io.StringIO,
        *,
        models_arg: str = "l1,l2",
        model_settings: dict[str, str] | None = None,
    ) -> None:
        settings_override: dict[str, Any] = {"LLM_CLIENT_FACTORY": lambda: fake}
        settings_override.update(model_settings or self.MODELS_CONF)
        with override_settings(**settings_override):
            call_command("llm_check", models=models_arg, stdout=stdout)

    def test_llm_check_ok_reports_models_and_latency(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        self._call(fake, out)

        text = out.getvalue()
        assert "modelo-1" in text
        assert "modelo-2" in text
        assert "result=ok" in text
        assert "latency_ms=" in text
        assert [call[0] for call in fake.calls] == ["modelo-1", "modelo-2"]

    def test_llm_check_auth_fail_exits_nonzero_and_reports_kind(self) -> None:
        fake = FakeLlmClient()
        fake.error = LlmError("auth", "Falha de autenticação fake.")
        out = io.StringIO()

        with pytest.raises(CommandError):
            self._call(fake, out, models_arg="l1")

        text = out.getvalue()
        assert "modelo-1" in text
        assert "kind=auth" in text
        assert "latency_ms=" in text

    def test_llm_check_missing_model_reports_absence_and_exits_nonzero(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        with pytest.raises(CommandError):
            self._call(
                fake,
                out,
                models_arg="l1,l2",
                model_settings={
                    "LLM1_MODEL": "",
                    "LLM2_MODEL": "",
                    "OPENROUTER_API_KEY": "chave-fake",
                },
            )

        text = out.getvalue()
        assert "modelo_nao_configurado" in text
        assert "LLM1_MODEL" in text
        assert "LLM2_MODEL" in text
        assert fake.calls == []

    def test_llm_check_unknown_alias_raises_command_error(self) -> None:
        out = io.StringIO()

        with pytest.raises(CommandError):
            self._call(FakeLlmClient(), out, models_arg="l3")

    def test_llm_check_single_model_selection(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        self._call(fake, out, models_arg="l2")

        assert [call[0] for call in fake.calls] == ["modelo-2"]

    def test_llm_check_reports_openrouter_provider_on_each_stage_line(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        with override_settings(
            LLM_PROVIDER="openrouter",
            LLM1_MODEL="modelo-1",
            LLM2_MODEL="modelo-2",
            LLM_CLIENT_FACTORY=lambda: fake,
        ):
            call_command("llm_check", models="l1,l2", stdout=out)

        lines = [line for line in out.getvalue().splitlines() if line.strip()]
        assert len(lines) == 2
        assert all("provider=openrouter" in line and "result=ok" in line for line in lines)

    def test_llm_check_gemini_fallback_to_gemini_model_and_reports_provider(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        with override_settings(
            LLM_PROVIDER="gemini",
            LLM1_MODEL="",
            LLM2_MODEL="",
            GEMINI_MODEL="gemini-2.5-flash",
            LLM_CLIENT_FACTORY=lambda: fake,
        ):
            call_command("llm_check", models="l1,l2", stdout=out)

        lines = [line for line in out.getvalue().splitlines() if line.strip()]
        assert len(lines) == 2
        assert all(
            "provider=gemini" in line and "model=gemini-2.5-flash" in line and "result=ok" in line
            for line in lines
        )
        assert [call[0] for call in fake.calls] == ["gemini-2.5-flash", "gemini-2.5-flash"]

    def test_llm_check_gemini_missing_model_exits_nonzero_with_provider(self) -> None:
        fake = FakeLlmClient()
        out = io.StringIO()

        with override_settings(
            LLM_PROVIDER="gemini",
            LLM1_MODEL="",
            LLM2_MODEL="",
            GEMINI_MODEL="",
            LLM_CLIENT_FACTORY=lambda: fake,
        ):
            with pytest.raises(CommandError):
                call_command("llm_check", models="l1,l2", stdout=out)

        lines = [line for line in out.getvalue().splitlines() if line.strip()]
        assert len(lines) == 2
        assert all(
            "provider=gemini" in line and "result=modelo_nao_configurado" in line for line in lines
        )
        assert fake.calls == []

    def test_llm_check_client_error_reports_provider_and_exits_nonzero(self) -> None:
        fake = FakeLlmClient()
        fake.error = LlmError("rate_limit", "429", transient=True, status_code=429)
        out = io.StringIO()

        with override_settings(
            LLM_PROVIDER="gemini",
            LLM1_MODEL="",
            LLM2_MODEL="",
            GEMINI_MODEL="gemini-2.5-flash",
            LLM_CLIENT_FACTORY=lambda: fake,
        ):
            with pytest.raises(CommandError):
                call_command("llm_check", models="l1", stdout=out)

        text = out.getvalue()
        assert "provider=gemini" in text
        assert "result=erro" in text
        assert "kind=rate_limit" in text
        assert "model=gemini-2.5-flash" in text


class FakeGenAIClientSDK:
    """Substituto offline de ``google.genai.Client``."""

    instances: ClassVar[list[FakeGenAIClientSDK]] = []
    script: ClassVar[list[Any]] = []

    def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
        self.api_key = api_key
        self.http_options = http_options
        self.calls: list[dict[str, Any]] = []
        FakeGenAIClientSDK.instances.append(self)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = FakeGenAIClientSDK.script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture(autouse=True)
def _clean_fake_genai_state() -> None:
    FakeGenAIClientSDK.instances = []
    FakeGenAIClientSDK.script = []


def _patch_genai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(llm_module.genai, "Client", FakeGenAIClientSDK)


class TestResolveStageModelAndDefaultFactory:
    """R3: resolução de provedor, por estágio e dispatch da factory default."""

    def test_resolve_llm_provider_normalizes_and_defaults_to_openrouter(self) -> None:
        with override_settings(LLM_PROVIDER="  GeMiNi  "):
            assert llm_module.resolve_llm_provider() == "gemini"
        with override_settings(LLM_PROVIDER=""):
            assert llm_module.resolve_llm_provider() == ""
        with override_settings(LLM_PROVIDER=None):
            assert llm_module.resolve_llm_provider() == "openrouter"

    def test_resolve_stage_model_openrouter_does_not_fallback_to_gemini(self) -> None:
        with override_settings(
            LLM_PROVIDER="openrouter",
            LLM1_MODEL="modelo-1",
            LLM2_MODEL="",
            GEMINI_MODEL="gemini-2.5-flash",
        ):
            assert llm_module.resolve_stage_model("llm1") == "modelo-1"
            assert llm_module.resolve_stage_model("llm2") == ""

    def test_resolve_stage_model_gemini_prefers_stage_then_falls_back(self) -> None:
        with override_settings(
            LLM_PROVIDER="gemini",
            LLM1_MODEL="gemini-custom-1",
            LLM2_MODEL="",
            GEMINI_MODEL="gemini-2.5-flash",
        ):
            assert llm_module.resolve_stage_model("llm1") == "gemini-custom-1"
            assert llm_module.resolve_stage_model("llm2") == "gemini-2.5-flash"

    def test_resolve_stage_model_invalid_stage_raises(self) -> None:
        with pytest.raises(ValueError):
            llm_module.resolve_stage_model("llm3")  # type: ignore[arg-type]

    def test_create_default_llm_client_dispatches_by_provider(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_openai(monkeypatch)
        _patch_genai(monkeypatch)

        with override_settings(LLM_PROVIDER="openrouter", OPENROUTER_API_KEY="or-key"):
            openrouter_client = llm_module.create_default_llm_client()
        with override_settings(LLM_PROVIDER="gemini", GEMINI_API_KEY="gem-key"):
            gemini_client = llm_module.create_default_llm_client()

        assert isinstance(openrouter_client, llm_module.OpenRouterClient)
        assert isinstance(gemini_client, llm_module.GoogleGenAIClient)

        with override_settings(LLM_PROVIDER="gemini", OPENROUTER_API_KEY="or-key"):
            assert isinstance(llm_module.create_openrouter_client(), llm_module.OpenRouterClient)

    def test_create_default_llm_client_invalid_provider_fails_closed(self) -> None:
        with override_settings(LLM_PROVIDER="invalido"):
            with pytest.raises(LlmError) as excinfo:
                llm_module.create_default_llm_client()

        assert excinfo.value.kind == "config"


class TestGoogleGenAIClient:
    """R4: cliente google-genai em modo standard, config, structured output e erros."""

    def test_missing_api_key_fails_closed(self) -> None:
        with override_settings(GEMINI_API_KEY=""):
            with pytest.raises(LlmError) as excinfo:
                llm_module.GoogleGenAIClient()

        assert excinfo.value.kind == "auth"
        assert excinfo.value.transient is False
        assert FakeGenAIClientSDK.instances == []

    def test_instantiates_sdk_with_timeout_in_milliseconds(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_STANDARD_TIMEOUT_SECONDS=45):
            llm_module.GoogleGenAIClient()

        assert FakeGenAIClientSDK.instances[0].api_key == "gem-key"
        assert FakeGenAIClientSDK.instances[0].http_options == {"timeout": 45000}

    def test_instantiates_sdk_without_http_options_when_timeout_none(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_STANDARD_TIMEOUT_SECONDS=120):
            llm_module.GoogleGenAIClient(timeout_seconds=None)

        assert FakeGenAIClientSDK.instances[0].http_options is None

    def test_complete_separates_system_instruction_and_maps_contents(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [SimpleNamespace(text="resposta-gemini")]
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_THINKING_LEVEL=""):
            client = llm_module.GoogleGenAIClient()

        result = client.complete(
            "gemini-2.5-flash",
            [
                {"role": "system", "content": "Instrução de sistema"},
                {"role": "user", "content": "Texto clínico"},
                {"role": "assistant", "content": "Resposta prévia"},
            ],
        )

        assert result == "resposta-gemini"
        call = FakeGenAIClientSDK.instances[0].calls[0]
        assert call["model"] == "gemini-2.5-flash"
        assert [c.role for c in call["contents"]] == ["user", "model"]
        assert call["contents"][0].parts[0].text == "Texto clínico"
        assert call["contents"][1].parts[0].text == "Resposta prévia"
        config = call["config"]
        assert config.system_instruction == "Instrução de sistema"
        assert config.thinking_config is None

    def test_complete_sends_response_json_schema_without_response_schema(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [SimpleNamespace(text='{"ok": true}')]
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}}
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_THINKING_LEVEL=""):
            client = llm_module.GoogleGenAIClient()

        client.complete(
            "gemini-2.5-flash",
            MINIMAL_MESSAGES,
            json_schema={"name": "llm1_response", "schema": schema},
        )

        config = FakeGenAIClientSDK.instances[0].calls[0]["config"]
        assert config.response_mime_type == "application/json"
        assert config.response_json_schema == schema
        assert config.response_schema is None

    def test_complete_omits_thinking_config_when_empty_and_sets_when_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [
            SimpleNamespace(text="sem-thinking"),
            SimpleNamespace(text="com-thinking"),
        ]
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_THINKING_LEVEL=""):
            client_no_thinking = llm_module.GoogleGenAIClient()
        with override_settings(GEMINI_API_KEY="gem-key", GEMINI_THINKING_LEVEL="high"):
            client_with_thinking = llm_module.GoogleGenAIClient()

        client_no_thinking.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        client_with_thinking.complete("gemini-2.5-flash", MINIMAL_MESSAGES)

        call_without = FakeGenAIClientSDK.instances[0].calls[0]["config"]
        assert call_without is None or call_without.thinking_config is None

        call_with = FakeGenAIClientSDK.instances[1].calls[0]["config"]
        assert call_with.thinking_config == genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel.HIGH
        )

    def test_with_overrides_supports_standard_flex_and_empty_preserving_credential_and_thinking(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [
            SimpleNamespace(text="ok-std"),
            SimpleNamespace(text="ok-flex"),
            SimpleNamespace(text="ok-empty"),
        ]
        with override_settings(
            GEMINI_API_KEY="gem-key",
            GEMINI_THINKING_LEVEL="low",
            GEMINI_STANDARD_TIMEOUT_SECONDS=120,
            GEMINI_FLEX_TIMEOUT_SECONDS=420,
            GEMINI_SERVICE_TIER="flex",
        ):
            base_client = llm_module.GoogleGenAIClient()

        assert base_client.service_tier == "flex"
        assert FakeGenAIClientSDK.instances[0].http_options == {"timeout": 420000}

        overridden_std = base_client.with_overrides(service_tier="standard", timeout_seconds=30)
        assert overridden_std is not base_client
        assert overridden_std.service_tier == "standard"
        assert FakeGenAIClientSDK.instances[1].api_key == "gem-key"
        assert FakeGenAIClientSDK.instances[1].http_options == {"timeout": 30000}

        overridden_std.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        config_std = FakeGenAIClientSDK.instances[1].calls[0]["config"]
        assert config_std.thinking_config == genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel.LOW
        )
        assert config_std.service_tier == genai_types.ServiceTier.STANDARD

        overridden_flex = overridden_std.with_overrides(service_tier="flex", timeout_seconds=200)
        assert overridden_flex.service_tier == "flex"
        assert FakeGenAIClientSDK.instances[2].http_options == {"timeout": 200000}
        overridden_flex.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        config_flex = FakeGenAIClientSDK.instances[2].calls[0]["config"]
        assert config_flex.service_tier == genai_types.ServiceTier.FLEX
        assert config_flex.thinking_config == genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel.LOW
        )

        overridden_empty = overridden_flex.with_overrides(service_tier="", timeout_seconds=90)
        assert overridden_empty.service_tier == ""
        assert FakeGenAIClientSDK.instances[3].http_options == {"timeout": 90000}
        overridden_empty.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        config_empty = FakeGenAIClientSDK.instances[3].calls[0]["config"]
        assert config_empty.service_tier is None
        assert config_empty.thinking_config == genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel.LOW
        )

        with pytest.raises(ValueError):
            base_client.with_overrides(service_tier="priority")

    @pytest.mark.parametrize(
        ("configured_tier", "expected_tier", "expected_timeout_ms", "expected_cfg_tier"),
        [
            ("", "", 120000, None),
            ("standard", "standard", 120000, genai_types.ServiceTier.STANDARD),
            ("flex", "flex", 420000, genai_types.ServiceTier.FLEX),
        ],
    )
    def test_service_tier_defaults_timeout_and_config(
        self,
        monkeypatch: pytest.MonkeyPatch,
        configured_tier: str,
        expected_tier: str,
        expected_timeout_ms: int,
        expected_cfg_tier: genai_types.ServiceTier | None,
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [SimpleNamespace(text="ok")]
        with override_settings(
            GEMINI_API_KEY="gem-key",
            GEMINI_THINKING_LEVEL="",
            GEMINI_SERVICE_TIER=configured_tier,
            GEMINI_STANDARD_TIMEOUT_SECONDS=120,
            GEMINI_FLEX_TIMEOUT_SECONDS=420,
        ):
            client = llm_module.GoogleGenAIClient()

        assert client.service_tier == expected_tier
        assert FakeGenAIClientSDK.instances[0].http_options == {"timeout": expected_timeout_ms}

        client.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        config = FakeGenAIClientSDK.instances[0].calls[0]["config"]
        if expected_cfg_tier is None:
            assert config is None or config.service_tier is None
        else:
            assert config is not None
            assert config.service_tier == expected_cfg_tier

    def test_invalid_service_tier_raises_value_error(self, monkeypatch: pytest.MonkeyPatch) -> None:
        _patch_genai(monkeypatch)
        with override_settings(GEMINI_API_KEY="gem-key"):
            with pytest.raises(ValueError):
                llm_module.GoogleGenAIClient(service_tier="priority")

    @pytest.mark.parametrize("empty_text", [None, "", "   \n\t "])
    def test_empty_response_raises_invalid_response(
        self, monkeypatch: pytest.MonkeyPatch, empty_text: str | None
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [SimpleNamespace(text=empty_text)]
        with override_settings(GEMINI_API_KEY="gem-key"):
            client = llm_module.GoogleGenAIClient()

        with pytest.raises(LlmError) as excinfo:
            client.complete("gemini-2.5-flash", MINIMAL_MESSAGES)

        assert excinfo.value.kind == "invalid_response"
        assert excinfo.value.transient is False

    @pytest.mark.parametrize(
        ("exc_factory", "expected_kind", "expected_transient", "expected_status"),
        [
            pytest.param(
                lambda: genai_errors.APIError(401, {"error": {"message": "bad key"}}),
                "auth",
                False,
                401,
                id="api_401",
            ),
            pytest.param(
                lambda: genai_errors.APIError(403, {"error": {"message": "forbidden"}}),
                "auth",
                False,
                403,
                id="api_403",
            ),
            pytest.param(
                lambda: genai_errors.APIError(429, {"error": {"message": "quota"}}),
                "rate_limit",
                True,
                429,
                id="api_429",
            ),
            pytest.param(
                lambda: genai_errors.APIError(500, {"error": {"message": "internal"}}),
                "other",
                True,
                500,
                id="api_500",
            ),
            pytest.param(
                lambda: genai_errors.APIError(502, {"error": {"message": "bad gateway"}}),
                "other",
                True,
                502,
                id="api_502",
            ),
            pytest.param(
                lambda: genai_errors.APIError(503, {"error": {"message": "unavailable"}}),
                "other",
                True,
                503,
                id="api_503",
            ),
            pytest.param(
                lambda: genai_errors.APIError(504, {"error": {"message": "gateway timeout"}}),
                "other",
                True,
                504,
                id="api_504",
            ),
            pytest.param(
                lambda: genai_errors.APIError(400, {"error": {"message": "secret-payload"}}),
                "other",
                False,
                400,
                id="api_400",
            ),
            pytest.param(
                lambda: TimeoutError("socket timeout"),
                "timeout",
                True,
                None,
                id="builtin_timeout",
            ),
            pytest.param(
                lambda: httpx.ReadTimeout("read timeout"),
                "timeout",
                True,
                None,
                id="httpx_timeout",
            ),
            pytest.param(
                lambda: httpx2.ReadTimeout("read timeout"),
                "timeout",
                True,
                None,
                id="httpx2_timeout",
            ),
            pytest.param(
                lambda: httpx.ConnectError("connection failed"),
                "network",
                True,
                None,
                id="httpx_transport",
            ),
            pytest.param(
                lambda: httpx2.ConnectError("connection failed"),
                "network",
                True,
                None,
                id="httpx2_transport",
            ),
        ],
    )
    def test_maps_google_genai_errors(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exc_factory: Any,
        expected_kind: str,
        expected_transient: bool,
        expected_status: int | None,
    ) -> None:
        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [exc_factory()]
        with override_settings(GEMINI_API_KEY="gem-key-super-secreta"):
            client = llm_module.GoogleGenAIClient()

        with pytest.raises(LlmError) as excinfo:
            client.complete("gemini-2.5-flash", MINIMAL_MESSAGES)

        err = excinfo.value
        assert err.kind == expected_kind
        assert err.transient is expected_transient
        assert err.status_code == expected_status
        assert "gem-key-super-secreta" not in str(err)
        assert "secret-payload" not in str(err)

    def test_catches_and_maps_default_http_backend_timeout_and_transport_errors(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        import importlib

        from google.genai import _api_client as genai_api_client

        backend_name = genai_api_client._DEFAULT_HTTP_CLIENT_BACKEND
        backend_module = importlib.import_module(backend_name)
        read_timeout = backend_module.ReadTimeout("backend timeout")
        connect_error = backend_module.ConnectError("backend connect error")

        _patch_genai(monkeypatch)
        FakeGenAIClientSDK.script = [read_timeout, connect_error]
        with override_settings(GEMINI_API_KEY="gem-key"):
            client = llm_module.GoogleGenAIClient()

        with pytest.raises(LlmError) as timeout_exc:
            client.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        assert timeout_exc.value.kind == "timeout"
        assert timeout_exc.value.transient is True

        with pytest.raises(LlmError) as network_exc:
            client.complete("gemini-2.5-flash", MINIMAL_MESSAGES)
        assert network_exc.value.kind == "network"
        assert network_exc.value.transient is True

        mapped_timeout = llm_module.map_google_genai_error(read_timeout)
        mapped_network = llm_module.map_google_genai_error(connect_error)
        assert mapped_timeout.kind == "timeout"
        assert mapped_timeout.transient is True
        assert mapped_network.kind == "network"
        assert mapped_network.transient is True

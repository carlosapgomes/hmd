"""Clientes LLM (OpenRouter e Google GenAI) com erros tipados.

``OpenRouterClient`` é o cliente OpenAI-compatível (SDK ``openai``) apontando
para ``OPENROUTER_BASE_URL`` com ``OPENROUTER_API_KEY``. ``GoogleGenAIClient``
usa o SDK oficial ``google-genai`` em modo ``standard`` com ``GEMINI_API_KEY``,
``GEMINI_STANDARD_TIMEOUT_SECONDS`` (em ms) e ``GEMINI_THINKING_LEVEL``
opcional.

Ambos implementam o protocolo ``LlmClient`` (``complete(model, messages, *,
json_schema=None)``) e levantam ``LlmError`` tipado com ``kind``,
``transient`` e ``status_code`` opcional, sem expor payload, chave de API ou
PHI. A factory default ``LLM_CLIENT_FACTORY`` aponta para
``create_default_llm_client`` (despacha por ``LLM_PROVIDER``);
``create_openrouter_client`` e ``override_settings(LLM_CLIENT_FACTORY=...)``
seguem preservados.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any, Literal, Protocol, cast, runtime_checkable

import httpx
import httpx2
import openai
from django.conf import settings
from django.utils.module_loading import import_string
from google import genai as genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from openai import OpenAI

# Kinds estáveis de erro do cliente LLM (R2/D1) — semântica do slice; a
# mensagem nunca carrega payload/PII. ``config`` é aditiva do OCR de anexos
# (change attachment-processing-ocr, slice 002, D3): configuração ausente do
# domínio de visão (``VISION_MODEL``) — falha fechado ANTES de qualquer envio.
LlmErrorKind = Literal[
    "auth",
    "rate_limit",
    "network",
    "timeout",
    "invalid_response",
    "other",
    "config",
]

_GEMINI_TRANSIENT_SERVER_CODES = frozenset({500, 502, 503, 504})
_VALID_GEMINI_SERVICE_TIERS = frozenset({"", "standard", "flex"})


class _UnsetType:
    """Sentinela tipada para distinguir argumento omitido de ``None``."""


_UNSET = _UnsetType()


class LlmError(Exception):
    """Erro tipado do pipeline LLM com ``kind``, ``transient`` e ``status_code``.

    ``message`` é interna e genérica: descreve a classe do problema para
    diagnóstico/reporte — nunca conteúdo de resposta, payload ou PII.
    """

    kind: LlmErrorKind
    transient: bool
    status_code: int | None

    def __init__(
        self,
        kind: LlmErrorKind,
        message: str,
        transient: bool = False,
        status_code: int | None = None,
    ) -> None:
        super().__init__(message)
        self.kind = kind
        self.transient = transient
        self.status_code = status_code


class LlmPipelineError(Exception):
    """Falha de guarda/validação de uma etapa do pipeline (slice 004, D4).

    Distinta do ``LlmError`` (transporte/cliente): esta representa a resposta
    do modelo rejeitada pelas guardas (schema/idioma/vazamento de token) ou
    pré-condição de pipeline não atendida. ``reason`` é o código canônico
    ``<etapa>_<motivo>`` (ex.: ``llm1_schema``) que o orquestrador repassa ao
    ``fail_processing`` — serviços nunca transicionam (D4: o único dono do
    ``fail_processing`` é o orquestrador). A mensagem é interna e nunca
    carrega conteúdo de resposta/PII.
    """

    reason: str

    def __init__(self, reason: str, message: str | None = None) -> None:
        super().__init__(message or reason)
        self.reason = reason


@runtime_checkable
class LlmClient(Protocol):
    """Contrato do cliente LLM consumido pelo pipeline (D1).

    ``complete`` devolve o conteúdo da resposta e levanta ``LlmError`` com
    kind correto; ``json_schema`` (quando presente) é o envelope strict
    ``{"name": ..., "schema": ...}``.
    """

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        """Devolve o texto da resposta do modelo; levanta ``LlmError`` tipado."""
        ...


def _validate_json_schema_envelope(json_schema: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    """Valida envelope ``{"name": ..., "schema": ...}`` e devolve seus campos."""
    name = json_schema.get("name")
    schema = json_schema.get("schema")
    if not isinstance(name, str) or not name.strip() or not isinstance(schema, dict) or not schema:
        raise ValueError(
            "json_schema precisa de 'name' (str não vazio) e 'schema' (dict não vazio)."
        )
    return name, schema


def map_google_genai_error(exc: BaseException) -> LlmError:
    """Mapeia erros da SDK ``google-genai``/transporte para ``LlmError`` tipado.

    Compartilhado entre ``GoogleGenAIClient`` e ``apps/attachments/vision.py``.
    Mensagens são genéricas — nunca expõem payload, chave de API ou PHI.
    """
    if isinstance(exc, genai_errors.APIError):
        raw_code = getattr(exc, "code", None)
        status_code = raw_code if isinstance(raw_code, int) and raw_code > 0 else None
        if status_code in (401, 403):
            return LlmError(
                "auth",
                "Falha de autenticação no Gemini (401/403) — confira a GEMINI_API_KEY.",
                transient=False,
                status_code=status_code,
            )
        if status_code == 429:
            return LlmError(
                "rate_limit",
                "Limite de requisições do Gemini atingido (429).",
                transient=True,
                status_code=429,
            )
        if status_code in _GEMINI_TRANSIENT_SERVER_CODES or (
            status_code is not None and 500 <= status_code < 600
        ):
            return LlmError(
                "other",
                f"Erro temporário do servidor Gemini (status={status_code}).",
                transient=True,
                status_code=status_code,
            )
        return LlmError(
            "other",
            f"Erro da API Gemini (status={status_code}).",
            transient=False,
            status_code=status_code,
        )
    if isinstance(exc, (TimeoutError, httpx.TimeoutException, httpx2.TimeoutException)):
        return LlmError(
            "timeout",
            "Tempo limite da chamada ao Gemini excedido.",
            transient=True,
        )
    if isinstance(exc, (httpx.TransportError, httpx2.TransportError)):
        return LlmError(
            "network",
            "Falha de conexão com o Gemini.",
            transient=True,
        )
    return LlmError(
        "other",
        f"Erro inesperado da SDK google-genai ({type(exc).__name__}).",
        transient=False,
    )


class OpenRouterClient:
    """Cliente OpenAI-compatível da OpenRouter (R3).

    Uma instância da SDK por cliente; o reuso do mesmo ``OpenRouterClient``
    entre chamadas é seguro (o transporte HTTP da SDK é stateless). Sem
    ``OPENROUTER_API_KEY`` a construção falha fechado com ``LlmError("auth")``.
    """

    def __init__(self) -> None:
        api_key: str = settings.OPENROUTER_API_KEY
        if not api_key:
            raise LlmError(
                "auth",
                "OPENROUTER_API_KEY não configurada (ambiente) — configure a "
                "chave da OpenRouter antes de usar o cliente.",
            )
        base_url: str = settings.OPENROUTER_BASE_URL
        timeout: float = settings.LLM_TIMEOUT_SECONDS
        self._sdk = OpenAI(api_key=api_key, base_url=base_url, timeout=timeout)

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        request: dict[str, Any] = {
            "model": model,
            "messages": list(messages),
        }
        if json_schema is not None:
            request["response_format"] = self._build_response_format(json_schema)
        try:
            response: Any = self._sdk.chat.completions.create(**request)
        except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
            raise LlmError(
                "auth",
                "Falha de autenticação na OpenRouter (401/403) — confira a OPENROUTER_API_KEY.",
            ) from exc
        except openai.RateLimitError as exc:
            raise LlmError(
                "rate_limit",
                "Limite de requisições da OpenRouter atingido (429).",
                transient=True,
            ) from exc
        except openai.APITimeoutError as exc:
            raise LlmError(
                "timeout",
                "Tempo limite da chamada à OpenRouter excedido.",
                transient=True,
            ) from exc
        except openai.APIConnectionError as exc:
            raise LlmError(
                "network",
                "Falha de conexão com a OpenRouter.",
                transient=True,
            ) from exc
        except openai.APIError as exc:
            raise LlmError(
                "other",
                f"Erro inesperado da SDK openai ({type(exc).__name__}).",
            ) from exc

        content: Any
        try:
            content = response.choices[0].message.content
        except (AttributeError, IndexError, TypeError):
            content = None
        if not isinstance(content, str) or not content.strip():
            raise LlmError(
                "invalid_response",
                "Resposta do modelo vazia ou sem conteúdo (texto ausente).",
            )
        return content

    @staticmethod
    def _build_response_format(json_schema: dict[str, Any]) -> dict[str, Any]:
        """Envolve o envelope strict do endpoint (padrão ats-web, R3)."""
        name, schema = _validate_json_schema_envelope(json_schema)
        return {
            "type": "json_schema",
            "json_schema": {
                "name": name,
                "schema": schema,
                "strict": True,
            },
        }


class GoogleGenAIClient:
    """Cliente oficial ``google-genai`` com suporte a ``standard`` e ``flex``."""

    service_tier: Literal["", "standard", "flex"]

    def __init__(
        self,
        *,
        api_key: str | None = None,
        timeout_seconds: int | None | _UnsetType = _UNSET,
        thinking_level: str | None = None,
        service_tier: str | None = None,
    ) -> None:
        resolved_api_key = settings.GEMINI_API_KEY if api_key is None else api_key
        if not resolved_api_key:
            raise LlmError(
                "auth",
                "GEMINI_API_KEY não configurada (ambiente) — configure a "
                "chave do Gemini antes de usar o cliente.",
            )

        raw_tier = (
            getattr(settings, "GEMINI_SERVICE_TIER", "") if service_tier is None else service_tier
        )
        normalized_tier = str(raw_tier or "").strip().lower()
        if normalized_tier not in _VALID_GEMINI_SERVICE_TIERS:
            raise ValueError(
                f"service_tier={service_tier!r} inválido (valores aceitos: '', 'standard', 'flex')."
            )

        if isinstance(timeout_seconds, _UnsetType):
            if normalized_tier == "flex":
                resolved_timeout: int | None = getattr(settings, "GEMINI_FLEX_TIMEOUT_SECONDS", 420)
            else:
                resolved_timeout = getattr(settings, "GEMINI_STANDARD_TIMEOUT_SECONDS", None)
        else:
            resolved_timeout = timeout_seconds

        raw_thinking = (
            getattr(settings, "GEMINI_THINKING_LEVEL", "")
            if thinking_level is None
            else thinking_level
        )
        self._api_key = resolved_api_key
        self._timeout_seconds = resolved_timeout
        self._thinking_level = str(raw_thinking or "").strip().lower()
        self.service_tier = cast(Literal["", "standard", "flex"], normalized_tier)

        client_kwargs: dict[str, Any] = {"api_key": resolved_api_key}
        if resolved_timeout is not None:
            client_kwargs["http_options"] = {"timeout": resolved_timeout * 1000}
        self._sdk = genai.Client(**client_kwargs)

    def with_overrides(
        self,
        *,
        service_tier: str | None = None,
        timeout_seconds: int | None = None,
    ) -> GoogleGenAIClient:
        """Retorna nova instância preservando credencial e ``thinking_level``."""
        resolved_tier = self.service_tier if service_tier is None else service_tier
        resolved_timeout = self._timeout_seconds if timeout_seconds is None else timeout_seconds
        return GoogleGenAIClient(
            api_key=self._api_key,
            timeout_seconds=resolved_timeout,
            thinking_level=self._thinking_level,
            service_tier=resolved_tier,
        )

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        schema: dict[str, Any] | None = None
        if json_schema is not None:
            _, schema = _validate_json_schema_envelope(json_schema)

        system_parts: list[str] = []
        contents: list[genai_types.Content] = []
        for message in messages:
            role = message.get("role", "user")
            text = message.get("content", "")
            if role == "system":
                if text:
                    system_parts.append(text)
                continue
            gemini_role = "model" if role == "assistant" else role
            contents.append(
                genai_types.Content(
                    role=gemini_role,
                    parts=[genai_types.Part.from_text(text=text)],
                )
            )

        config_kwargs: dict[str, Any] = {}
        if system_parts:
            config_kwargs["system_instruction"] = "\n\n".join(system_parts)
        if schema is not None:
            config_kwargs["response_mime_type"] = "application/json"
            config_kwargs["response_json_schema"] = schema
        if self._thinking_level:
            config_kwargs["thinking_config"] = genai_types.ThinkingConfig(
                thinking_level=genai_types.ThinkingLevel(self._thinking_level.upper())
            )
        if self.service_tier:
            config_kwargs["service_tier"] = self.service_tier

        config = genai_types.GenerateContentConfig(**config_kwargs) if config_kwargs else None

        try:
            response: Any = self._sdk.models.generate_content(
                model=model,
                contents=cast(Any, contents),
                config=config,
            )
        except (
            genai_errors.APIError,
            TimeoutError,
            httpx.HTTPError,
            httpx2.HTTPError,
        ) as exc:
            raise map_google_genai_error(exc) from exc

        content: Any
        try:
            content = response.text
        except (AttributeError, ValueError, TypeError):
            content = None
        if not isinstance(content, str) or not content.strip():
            raise LlmError(
                "invalid_response",
                "Resposta do modelo vazia ou sem conteúdo (texto ausente).",
                transient=False,
            )
        return content


def resolve_llm_provider() -> str:
    """Retorna o provedor LLM ativo normalizado a partir de ``settings.LLM_PROVIDER``."""
    raw = getattr(settings, "LLM_PROVIDER", "openrouter")
    if raw is None:
        return "openrouter"
    return str(raw).strip().lower()


def resolve_stage_model(stage: Literal["llm1", "llm2"]) -> str:
    """Resolve ``LLM1_MODEL``/``LLM2_MODEL`` com fallback a ``GEMINI_MODEL``.

    O fallback ocorre exclusivamente quando ``LLM_PROVIDER == "gemini"``.
    """
    if stage == "llm1":
        setting_name = "LLM1_MODEL"
    elif stage == "llm2":
        setting_name = "LLM2_MODEL"
    else:
        raise ValueError(f"Estágio LLM desconhecido: {stage!r}.")

    model = str(getattr(settings, setting_name, "") or "").strip()
    if model:
        return model

    if resolve_llm_provider() == "gemini":
        return str(getattr(settings, "GEMINI_MODEL", "") or "").strip()
    return ""


# Factory injetável: recebe zero argumentos e devolve um cliente pronto.
ClientFactory = Callable[[], LlmClient]


def create_openrouter_client() -> LlmClient:
    """Cria um ``OpenRouterClient`` a partir das envs."""
    return OpenRouterClient()


def create_default_llm_client() -> LlmClient:
    """Cria o cliente padrão conforme ``settings.LLM_PROVIDER``."""
    provider = resolve_llm_provider()
    if provider == "openrouter":
        return create_openrouter_client()
    if provider == "gemini":
        return GoogleGenAIClient()
    raise LlmError(
        "config",
        f"LLM_PROVIDER inválido: {provider!r} (valores aceitos: 'openrouter', 'gemini').",
    )


def get_llm_client() -> LlmClient:
    """Resolve a factory de ``settings.LLM_CLIENT_FACTORY`` e devolve o cliente."""
    configured: Any = settings.LLM_CLIENT_FACTORY
    if isinstance(configured, str):
        factory = cast(ClientFactory, import_string(configured))
    else:
        factory = cast(ClientFactory, configured)
    return factory()

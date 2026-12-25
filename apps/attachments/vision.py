"""Cliente de visão (OCR externo) dos anexos — change attachment-processing-ocr
e google-genai-provider (slice 003).

``transcribe_image(image_bytes, content_type)`` despacha por ``LLM_PROVIDER``
(``openrouter`` ou ``gemini``) usando ``settings.VISION_MODEL`` e devolve a
transcrição (texto livre — SEM ``json_schema``). Reutiliza ``LlmError`` e
``map_google_genai_error`` do pipeline (``apps/pipeline/llm.py``) — NÃO estende
o protocolo ``LlmClient`` (domínio multimodal separado).

Fail-closed de configuração ANTES de qualquer envio: ``VISION_MODEL`` ausente/
vazio ou ``LLM_PROVIDER`` inválido → ``LlmError("config", …)``; chave do
provedor ativo ausente → ``LlmError("auth", …)``.
"""

from __future__ import annotations

import base64
from typing import Any, cast

import httpx
import httpx2
import openai
from django.conf import settings
from google import genai as genai
from google.genai import errors as genai_errors
from google.genai import types as genai_types
from openai import OpenAI

from apps.pipeline.llm import LlmError, map_google_genai_error

# Instrução da transcrição: fidelidade literal, sem resumo/interpretação.
_TRANSCRIPTION_INSTRUCTION = (
    "Transcreva fielmente todo o texto legível na imagem, preservando a "
    "estrutura em linhas e parágrafos. Não resuma, não interprete e não "
    "acrescente conteúdo que não esteja na imagem."
)


def _active_provider() -> str:
    return str(getattr(settings, "LLM_PROVIDER", "openrouter") or "").strip().lower()


def ensure_vision_ready() -> None:
    """Pré-checa a configuração do OCR externo SEM instanciar a SDK (P2 review).

    Fail-closed adiantado: usado pelo caminho de extração ANTES de gravar o
    evento de auditoria ``DISPATCHED`` — se nada pode ser enviado (modelo ou
    chave do provedor ativo ausentes), a trilha registra apenas ``FAILED``,
    sem evento fantasma de envio externo.

    Raises:
        LlmError: ``config`` sem ``VISION_MODEL`` ou ``LLM_PROVIDER`` inválido;
            ``auth`` sem chave do provedor ativo.
    """
    if not str(getattr(settings, "VISION_MODEL", "") or "").strip():
        raise LlmError(
            "config",
            "VISION_MODEL não configurada (ambiente) — defina o modelo de OCR "
            "antes de transcrever anexos.",
        )
    provider = _active_provider()
    if provider == "openrouter":
        if not settings.OPENROUTER_API_KEY:
            raise LlmError(
                "auth",
                "OPENROUTER_API_KEY não configurada (ambiente) — configure a chave "
                "da OpenRouter antes de usar o OCR externo.",
            )
        return
    if provider == "gemini":
        if not settings.GEMINI_API_KEY:
            raise LlmError(
                "auth",
                "GEMINI_API_KEY não configurada (ambiente) — configure a chave "
                "do Gemini antes de usar o OCR externo.",
            )
        return
    raise LlmError(
        "config",
        f"LLM_PROVIDER inválido: {provider!r} (valores aceitos: 'openrouter', 'gemini').",
    )


def transcribe_image(image_bytes: bytes, content_type: str) -> str:
    """Transcreve uma imagem via ``VISION_MODEL`` no provedor ativo.

    Fail-closed ANTES de qualquer envio: sem ``VISION_MODEL`` ou provedor
    inválido → ``LlmError("config", …)``; sem chave do provedor ativo →
    ``LlmError("auth", …)``. Despacha para ``openrouter`` ou ``gemini``.

    Raises:
        LlmError: configuração ausente (config/auth) ou falha da API
            (rate_limit/network/timeout/invalid_response/other).
    """
    ensure_vision_ready()
    if _active_provider() == "gemini":
        return _transcribe_image_gemini(image_bytes, content_type)
    return _transcribe_image_openrouter(image_bytes, content_type)


def _transcribe_image_openrouter(image_bytes: bytes, content_type: str) -> str:
    """Transcreve imagem via OpenRouter (SDK OpenAI + data-URL)."""
    api_key: str = settings.OPENROUTER_API_KEY
    sdk = OpenAI(
        api_key=api_key,
        base_url=settings.OPENROUTER_BASE_URL,
        timeout=settings.LLM_TIMEOUT_SECONDS,
    )

    encoded = base64.b64encode(image_bytes).decode("ascii")
    data_url = f"data:{content_type};base64,{encoded}"
    request: dict[str, Any] = {
        "model": settings.VISION_MODEL,
        "messages": [
            {
                "role": "user",
                "content": [
                    {"type": "text", "text": _TRANSCRIPTION_INSTRUCTION},
                    {"type": "image_url", "image_url": {"url": data_url}},
                ],
            }
        ],
    }
    try:
        response: Any = sdk.chat.completions.create(**request)
    except (openai.AuthenticationError, openai.PermissionDeniedError) as exc:
        raise LlmError(
            "auth",
            "Falha de autenticação na OpenRouter (401/403) — confira a OPENROUTER_API_KEY.",
        ) from exc
    except openai.RateLimitError as exc:
        raise LlmError(
            "rate_limit",
            "Limite de requisições da OpenRouter atingido (429).",
        ) from exc
    except openai.APITimeoutError as exc:
        raise LlmError(
            "timeout",
            "Tempo limite da chamada à OpenRouter excedido.",
        ) from exc
    except openai.APIConnectionError as exc:
        raise LlmError(
            "network",
            "Falha de conexão com a OpenRouter.",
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
            "Resposta do modelo vazia ou sem conteúdo (transcrição ausente).",
        )
    return content


def _transcribe_image_gemini(image_bytes: bytes, content_type: str) -> str:
    """Transcreve imagem via SDK oficial ``google-genai`` em modo standard."""
    client_kwargs: dict[str, Any] = {"api_key": settings.GEMINI_API_KEY}
    timeout_seconds: int | None = getattr(settings, "GEMINI_STANDARD_TIMEOUT_SECONDS", None)
    if timeout_seconds is not None:
        client_kwargs["http_options"] = {"timeout": timeout_seconds * 1000}
    sdk = genai.Client(**client_kwargs)

    thinking_level = str(getattr(settings, "GEMINI_THINKING_LEVEL", "") or "").strip().lower()
    config_kwargs: dict[str, Any] = {}
    if thinking_level:
        config_kwargs["thinking_config"] = genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel(thinking_level.upper())
        )
    config = genai_types.GenerateContentConfig(**config_kwargs) if config_kwargs else None

    contents = [
        genai_types.Part.from_bytes(data=image_bytes, mime_type=content_type),
        _TRANSCRIPTION_INSTRUCTION,
    ]
    try:
        response: Any = sdk.models.generate_content(
            model=settings.VISION_MODEL,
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
            "Resposta do modelo vazia ou sem conteúdo (transcrição ausente).",
            transient=False,
        )
    return content

"""Testes unitários e de isolamento para ``apps.attachments.vision`` (slice 003).

Cobre o despacho por ``LLM_PROVIDER`` (``openrouter`` vs. ``gemini``) sem rede:
- ``ensure_vision_ready``: fail-closed antes de instanciar SDK ou gravar
  ``CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED`` (``VISION_MODEL`` vazio ->
  ``config``; chave ausente do provedor ativo -> ``auth``; provedor inválido
  -> ``config``);
- ``transcribe_image`` em ``gemini``: ``types.Part.from_bytes(data=..., mime_type=...)``,
  ``_TRANSCRIPTION_INSTRUCTION``, timeout em ms (``GEMINI_STANDARD_TIMEOUT_SECONDS``),
  ``thinking_config`` condicional (``GEMINI_THINKING_LEVEL``), resposta vazia ->
  ``invalid_response``, e mapeamento de erros via helper compartilhado de
  ``apps.pipeline.llm`` (``APIError`` 401/403/429/503/400 e timeout/transporte);
- ``transcribe_image`` em ``openrouter``: fluxo ``openai.OpenAI`` preservado;
- Isolamento por anexo na task ``process_case_attachments`` quando OCR ou
  verificação falha em modo ``gemini`` (anexo ``failed`` + ``CASE_ATTACHMENT_FAILED``,
  demais anexos e caso não bloqueados).
"""

from __future__ import annotations

import base64
import json
from collections.abc import Callable
from io import StringIO
from types import SimpleNamespace
from typing import Any, ClassVar

import httpx
import httpx2
import pytest
from django.core.management import call_command
from django.test import override_settings
from google.genai import errors as genai_errors
from google.genai import types as genai_types

import apps.attachments.vision as vision_module
import apps.pipeline.llm as llm_module
from apps.accounts.models import User
from apps.attachments.models import (
    AttachmentStatus,
    CaseAttachment,
    ExtractionMethod,
    PatientMatch,
)
from apps.attachments.tasks import process_case_attachments
from apps.attachments.vision import ensure_vision_ready, transcribe_image
from apps.cases.events import CaseEventType
from apps.cases.models import Case, CaseEvent, CaseStatus
from apps.pipeline.llm import LlmError

_JPEG_BYTES = b"\xff\xd8\xff\xe0" + b"conteudo-fake-jpeg-" * 4
_PDF_TEXT_PAGES = [
    "RELATÓRIO DE EXAME COMPLEMENTAR",
    "Paciente: Maria da Silva — ECG de esforço supervisionado",
    "Conclusão: sem alterações isquêmicas induzidas pelo exercício.",
]


class FakeGenAIVisionClient:
    """Substituto offline de ``google.genai.Client`` para ``vision.py``."""

    instances: ClassVar[list[FakeGenAIVisionClient]] = []
    script: ClassVar[list[Any]] = []

    def __init__(self, *, api_key: str, http_options: dict[str, Any] | None = None) -> None:
        self.api_key = api_key
        self.http_options = http_options
        self.calls: list[dict[str, Any]] = []
        FakeGenAIVisionClient.instances.append(self)
        self.models = SimpleNamespace(generate_content=self._generate_content)

    def _generate_content(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = FakeGenAIVisionClient.script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


class FakeOpenAIVisionClient:
    """Substituto offline de ``openai.OpenAI`` para regressão do modo OpenRouter."""

    instances: ClassVar[list[FakeOpenAIVisionClient]] = []
    script: ClassVar[list[Any]] = []

    def __init__(self, *, api_key: str, base_url: str, timeout: float) -> None:
        self.api_key = api_key
        self.base_url = base_url
        self.timeout = timeout
        self.calls: list[dict[str, Any]] = []
        FakeOpenAIVisionClient.instances.append(self)
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self._create))

    def _create(self, **kwargs: Any) -> Any:
        self.calls.append(kwargs)
        outcome = FakeOpenAIVisionClient.script.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return outcome


@pytest.fixture(autouse=True)
def _clean_vision_fakes() -> None:
    FakeGenAIVisionClient.instances = []
    FakeGenAIVisionClient.script = []
    FakeOpenAIVisionClient.instances = []
    FakeOpenAIVisionClient.script = []


class TestEnsureVisionReady:
    """R2: pré-checagem fail-closed por provedor sem instanciar SDK."""

    def test_missing_vision_model_raises_config_for_gemini(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="",
            GEMINI_API_KEY="gem-key",
        ):
            with pytest.raises(LlmError) as excinfo:
                ensure_vision_ready()

        assert excinfo.value.kind == "config"
        assert FakeGenAIVisionClient.instances == []

    def test_missing_gemini_api_key_raises_auth_without_requiring_openrouter_key(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="gemini-2.5-flash",
            GEMINI_API_KEY="",
            OPENROUTER_API_KEY="or-key-nao-usada",
        ):
            with pytest.raises(LlmError) as excinfo:
                ensure_vision_ready()

        assert excinfo.value.kind == "auth"
        assert FakeGenAIVisionClient.instances == []

    def test_missing_openrouter_api_key_raises_auth_when_openrouter_active(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vision_module, "OpenAI", FakeOpenAIVisionClient)
        with override_settings(
            LLM_PROVIDER="openrouter",
            VISION_MODEL="openai/gpt-4o",
            OPENROUTER_API_KEY="",
            GEMINI_API_KEY="gem-key-nao-usada",
        ):
            with pytest.raises(LlmError) as excinfo:
                ensure_vision_ready()

        assert excinfo.value.kind == "auth"
        assert FakeOpenAIVisionClient.instances == []

    def test_invalid_provider_raises_config(self) -> None:
        with override_settings(LLM_PROVIDER="desconhecido", VISION_MODEL="modelo"):
            with pytest.raises(LlmError) as excinfo:
                ensure_vision_ready()

        assert excinfo.value.kind == "config"


class TestTranscribeImageGemini:
    """R3: fluxo Gemini em ``transcribe_image`` e preservação do OpenRouter."""

    def test_gemini_sends_part_from_bytes_instruction_and_timeout_ms(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        FakeGenAIVisionClient.script = [SimpleNamespace(text="Laudo transcrito")]

        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="gemini-2.5-flash",
            GEMINI_API_KEY="gem-key",
            GEMINI_STANDARD_TIMEOUT_SECONDS=45,
            GEMINI_THINKING_LEVEL="",
        ):
            result = transcribe_image(_JPEG_BYTES, "image/jpeg")

        assert result == "Laudo transcrito"
        assert len(FakeGenAIVisionClient.instances) == 1
        sdk_instance = FakeGenAIVisionClient.instances[0]
        assert sdk_instance.api_key == "gem-key"
        assert sdk_instance.http_options == {"timeout": 45000}

        call = sdk_instance.calls[0]
        assert call["model"] == "gemini-2.5-flash"
        expected_part = genai_types.Part.from_bytes(data=_JPEG_BYTES, mime_type="image/jpeg")
        assert call["contents"] == [expected_part, vision_module._TRANSCRIPTION_INSTRUCTION]
        assert call["config"] is None

    def test_gemini_sets_thinking_config_only_when_configured(
        self, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        FakeGenAIVisionClient.script = [SimpleNamespace(text="Laudo com thinking")]

        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="gemini-2.5-flash",
            GEMINI_API_KEY="gem-key",
            GEMINI_STANDARD_TIMEOUT_SECONDS=60,
            GEMINI_THINKING_LEVEL="low",
        ):
            result = transcribe_image(b"png-bytes", "image/png")

        assert result == "Laudo com thinking"
        config = FakeGenAIVisionClient.instances[0].calls[0]["config"]
        assert config is not None
        assert config.thinking_config == genai_types.ThinkingConfig(
            thinking_level=genai_types.ThinkingLevel.LOW
        )
        assert config.service_tier is None

    @pytest.mark.parametrize("empty_text", [None, "", "  \n\t "])
    def test_gemini_empty_response_raises_invalid_response(
        self, monkeypatch: pytest.MonkeyPatch, empty_text: str | None
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        FakeGenAIVisionClient.script = [SimpleNamespace(text=empty_text)]

        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="gemini-2.5-flash",
            GEMINI_API_KEY="gem-key",
        ):
            with pytest.raises(LlmError) as excinfo:
                transcribe_image(_JPEG_BYTES, "image/jpeg")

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
                lambda: genai_errors.APIError(503, {"error": {"message": "unavailable"}}),
                "other",
                True,
                503,
                id="api_503",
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
    def test_gemini_maps_errors_via_shared_helper(
        self,
        monkeypatch: pytest.MonkeyPatch,
        exc_factory: Callable[[], BaseException],
        expected_kind: str,
        expected_transient: bool,
        expected_status: int | None,
    ) -> None:
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        FakeGenAIVisionClient.script = [exc_factory()]

        with override_settings(
            LLM_PROVIDER="gemini",
            VISION_MODEL="gemini-2.5-flash",
            GEMINI_API_KEY="gem-key-super-secreta",
        ):
            with pytest.raises(LlmError) as excinfo:
                transcribe_image(_JPEG_BYTES, "image/jpeg")

        err = excinfo.value
        assert err.kind == expected_kind
        assert err.transient is expected_transient
        assert err.status_code == expected_status
        assert "gem-key-super-secreta" not in str(err)
        assert "secret-payload" not in str(err)

    def test_openrouter_path_preserved(self, monkeypatch: pytest.MonkeyPatch) -> None:
        monkeypatch.setattr(vision_module, "OpenAI", FakeOpenAIVisionClient)
        monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
        FakeOpenAIVisionClient.script = [
            SimpleNamespace(choices=[SimpleNamespace(message=SimpleNamespace(content="or-ok"))])
        ]
        payload = b"\x89PNG\r\n\x1a\nconteudo"

        with override_settings(
            LLM_PROVIDER="openrouter",
            VISION_MODEL="or-vision-model",
            OPENROUTER_API_KEY="or-key",
            OPENROUTER_BASE_URL="https://openrouter.example/api/v1",
            LLM_TIMEOUT_SECONDS=12,
        ):
            text = transcribe_image(payload, "image/png")

        assert text == "or-ok"
        assert FakeGenAIVisionClient.instances == []
        sdk_instance = FakeOpenAIVisionClient.instances[0]
        assert sdk_instance.api_key == "or-key"
        expected_url = f"data:image/png;base64,{base64.b64encode(payload).decode('ascii')}"
        messages = sdk_instance.calls[0]["messages"]
        assert messages[0]["content"][1]["image_url"]["url"] == expected_url


@pytest.mark.django_db
def test_task_gemini_ocr_failure_marks_only_attachment_failed(
    monkeypatch: pytest.MonkeyPatch,
    owner_user: User,
    case_factory: Callable[[User], Case],
    pdf_bytes_factory: Callable[[list[str]], bytes],
    attachment_record_factory: Callable[..., CaseAttachment],
) -> None:
    """R4: falha no OCR Gemini marca apenas o anexo como failed sem bloquear
    os demais anexos nem o caso."""
    call_command("seed_prompts", stdout=StringIO())
    monkeypatch.setattr(vision_module.genai, "Client", FakeGenAIVisionClient)
    monkeypatch.setattr(llm_module.genai, "Client", FakeGenAIVisionClient)
    FakeGenAIVisionClient.script = [
        genai_errors.APIError(503, {"error": {"message": "unavailable"}}),
        SimpleNamespace(
            text=json.dumps(
                {
                    "patient_match": PatientMatch.MATCH,
                    "summary": "Exame compatível.",
                    "evidence": "Token do paciente encontrado.",
                },
                ensure_ascii=False,
            )
        ),
    ]

    case = case_factory(owner_user)
    failing = attachment_record_factory(
        case,
        content=_JPEG_BYTES,
        content_type="image/jpeg",
        user=owner_user,
        name="foto-falha.jpg",
    )
    healthy = attachment_record_factory(
        case,
        content=pdf_bytes_factory(_PDF_TEXT_PAGES),
        content_type="application/pdf",
        user=owner_user,
        name="laudo-ok.pdf",
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        VISION_MODEL="gemini-2.5-flash",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM1_MODEL="",
        GEMINI_API_KEY="gem-key",
        ANONYMIZATION_USE_NER=False,
    ):
        process_case_attachments(case.case_id)

    failing.refresh_from_db()
    healthy.refresh_from_db()
    case.refresh_from_db()

    assert failing.status == AttachmentStatus.FAILED
    assert "503" in failing.failed_reason
    assert healthy.status == AttachmentStatus.PROCESSED
    assert healthy.extraction_method == ExtractionMethod.LOCAL_PDF
    assert case.status == CaseStatus.NEW
    assert (
        CaseEvent.objects.filter(
            case=case,
            event_type=CaseEventType.CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED,
        ).count()
        == 1
    )
    assert (
        CaseEvent.objects.filter(
            case=case,
            event_type=CaseEventType.CASE_ATTACHMENT_FAILED,
        ).count()
        == 1
    )
    assert (
        CaseEvent.objects.filter(
            case=case,
            event_type=CaseEventType.CASE_ATTACHMENT_PROCESSED,
        ).count()
        == 1
    )


@pytest.mark.django_db
def test_task_gemini_verification_failure_marks_only_attachment_failed(
    monkeypatch: pytest.MonkeyPatch,
    owner_user: User,
    case_factory: Callable[[User], Case],
    pdf_bytes_factory: Callable[[list[str]], bytes],
    attachment_record_factory: Callable[..., CaseAttachment],
) -> None:
    """R4: falha na verificação Gemini marca apenas o anexo como failed sem
    bloquear o caso."""
    call_command("seed_prompts", stdout=StringIO())
    monkeypatch.setattr(llm_module.genai, "Client", FakeGenAIVisionClient)
    FakeGenAIVisionClient.script = [
        genai_errors.APIError(503, {"error": {"message": "unavailable"}}),
    ]

    case = case_factory(owner_user)
    attachment = attachment_record_factory(
        case,
        content=pdf_bytes_factory(_PDF_TEXT_PAGES),
        content_type="application/pdf",
        user=owner_user,
        name="laudo-verif-falha.pdf",
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM1_MODEL="",
        GEMINI_API_KEY="gem-key",
        ANONYMIZATION_USE_NER=False,
    ):
        process_case_attachments(case.case_id)

    attachment.refresh_from_db()
    case.refresh_from_db()

    assert attachment.status == AttachmentStatus.FAILED
    assert "503" in attachment.failed_reason
    assert case.status == CaseStatus.NEW
    assert (
        CaseEvent.objects.filter(
            case=case,
            event_type=CaseEventType.CASE_ATTACHMENT_FAILED,
        ).count()
        == 1
    )
    assert (
        CaseEvent.objects.filter(
            case=case,
            event_type=CaseEventType.CASE_ATTACHMENT_PROCESSED,
        ).count()
        == 0
    )

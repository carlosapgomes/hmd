"""Testes do serviço LLM1 com guardas + reconciliação + gate de divergência.

Cobre R2 (extração com guardas: validação strict, language guard pt-BR com
retry corretivo único — a resposta inválida anterior nunca é reenviada — e
fail-closed via ``LlmPipelineError`` tipado; o orquestrador é o único dono do
``fail_processing``), R4 (upsert da detecção em ``record_detected_procedures``),
R5 (divergência retém em ``LLM_EXTRACTING`` com flag+motivo+evento, sem
transição; coincidência atualiza as rows e o caller pode avançar) e R6 (nova
transição ``bypass_pipeline_divergence`` com evento ``CASE_GATE_BYPASSED``).

O cliente é sempre um fake via ``LLM_CLIENT_FACTORY`` (override_settings) — a
suíte nunca toca rede. Os prompts do seed são criados pelo fixture autouse
(``seed_prompts``), como nos testes do slice 003.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.test import override_settings
from django_fsm import TransitionNotAllowed

from apps.accounts.models import User
from apps.cases.events import CaseEventType
from apps.cases.models import (
    ActorType,
    Case,
    CaseProcedure,
    CaseStatus,
    DetectionStatus,
)
from apps.cases.procedures import record_detected_procedures
from apps.pipeline.llm import LlmPipelineError
from apps.pipeline.llm1_service import (
    Llm1ExtractionResult,
    _count_payload,
    run_llm1_extraction,
)

FAKE_MODEL = "modelo-llm1-teste"
SYSTEM_ROLE = "system"

# Texto anonimizado do caso (só tokens; valores reais vivem no pseudonym_map).
_ANONYMIZED_TEXT = (
    "Relatorio de <PESSOA_1>, 58 anos, com claudicacao intermitente. "
    "Solicitada avaliacao hemodinamica."
)
_PSEUDONYMS: dict[str, dict[str, str]] = {
    "<PESSOA_1>": {"value": "JOSE MARIA DE SOUZA", "entity_type": "PERSON"},
    "<DATA_1>": {"value": "05/03/1972", "entity_type": "DATE_TIME"},
}

# Resposta em inglês (schema válido, idioma errado) para o language guard.
_ENGLISH_ARTIFACT_OVERRIDE = "Patient reports claudication; denied previous stroke. Summary: none."


class ScriptedLlmClient:
    """Cliente fake com roteiro de respostas (uma string por chamada).

    Registra ``(model, messages, json_schema)`` de cada chamada para os
    asserts de contrato (modelo configurado, correção de retry sem reenvio da
    resposta inválida anterior, schema normalizado).
    """

    def __init__(self, responses: list[str]) -> None:
        self.responses = list(responses)
        self.calls: list[tuple[str, list[dict[str, str]], dict[str, Any] | None]] = []

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.calls.append((model, list(messages), json_schema))
        if not self.responses:
            raise AssertionError("cliente fake sem respostas agendadas")
        return self.responses.pop(0)


def _artifact(procedure_types: list[str], *, english_context: bool = False) -> dict[str, object]:
    """Artefato LLM1 schema-válido para os tipos detectados dados."""
    contexto: str
    if english_context:
        contexto = _ENGLISH_ARTIFACT_OVERRIDE
    else:
        contexto = "Paciente <PESSOA_1> com claudicacao intermitente ha tres meses."
    return {
        "pedido": {
            "procedimentos_solicitados": procedure_types,
            "procedimento_nao_catalogado_nome": None,
            "evidence_spans": [
                {
                    "field_path": "pedido.procedimentos_solicitados",
                    "excerpt": "O relatorio solicita o procedimento listado acima.",
                }
            ],
        },
        "contexto_clinico": contexto,
        "linha_do_tempo": [],
        "exames": None,
        "exames_realizados": [],
        "medicacoes": [],
        "comorbidades": [],
        "contraindicacoes": [],
        "trechos_nao_classificados": [],
    }


@pytest.fixture(autouse=True)
def _seeded_prompts() -> None:
    """Seed idempotente dos 31 prompts (a montagem do caso exige os ativos)."""
    call_command("seed_prompts", stdout=StringIO())


@pytest.fixture
def owner_user() -> User:
    """Dono (criador) dos casos dos testes — sem papel (a FSM não exige)."""
    return User.objects.create_user(username="dono-pipeline", password="senha-teste")


def _make_llm_extracting_case(
    *,
    owner: User,
    declared: Sequence[str],
    anonymized_text: str = _ANONYMIZED_TEXT,
    pseudonyms: dict[str, dict[str, str]] | None = None,
) -> Case:
    """Caso em LLM_EXTRACTING com rows declaradas e artefatos de anonimização.

    O caminho FSM é o real (NEW → PDF_EXTRACTING → ANONYMIZING →
    LLM_EXTRACTING); a anonimização em si não roda — os artefatos são
    gravados direto (o serviço LLM1 não transiciona nem anonimiza).
    """
    case = Case.objects.create(created_by=owner)
    case.start_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_anonymization(user=None, role=SYSTEM_ROLE)
    for procedure_type in declared:
        CaseProcedure.objects.create(case=case, procedure_type=procedure_type, declared_by_nir=True)
    case.anonymized_text = anonymized_text
    case.pseudonym_map = dict(pseudonyms) if pseudonyms is not None else dict(_PSEUDONYMS)
    case.save()
    assert case.status == CaseStatus.LLM_EXTRACTING
    return case


def _run(case: Case, fake: ScriptedLlmClient) -> Llm1ExtractionResult:
    """Executa a extração com o fake injetado e o modelo do teste configurado."""
    with override_settings(LLM_CLIENT_FACTORY=lambda: fake, LLM1_MODEL=FAKE_MODEL):
        return run_llm1_extraction(case, user=None, role=SYSTEM_ROLE)


def _event_types(case: Case) -> list[str]:
    return list(case.events.order_by("id").values_list("event_type", flat=True))


# ── R2: extração feliz persiste artefato de tokens + evento ────────────────


@pytest.mark.django_db
def test_happy_persists_tokens_only(owner_user: User) -> None:
    """R2/R8: resposta válida (fake) → artefato persistido só com tokens +
    evento ``CASE_LLM1_COMPLETED`` enxuto; sem retenção; row detectada."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif", "cat_cardiaco"))
    expected = _artifact(["art_perif", "cat_cardiaco"])
    fake = ScriptedLlmClient([json.dumps(expected)])
    events_before = case.events.count()

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is False
    assert result.retry_used is False
    assert case.structured_data == expected
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.manual_review_required is False
    assert case.manual_review_reason == ""
    # Assert de tokens (R2/D4): nenhum valor do pseudonym_map aparece no
    # artefato serializado — o que aparece são os tokens (<PESSOA_1>, ...).
    serialized = json.dumps(case.structured_data, ensure_ascii=False, sort_keys=True)
    for entry in case.pseudonym_map.values():
        assert entry["value"] not in serialized
    # Rows de detecção atualizadas para as duas declarações.
    for procedure_type in ("art_perif", "cat_cardiaco"):
        row = case.procedures.get(procedure_type=procedure_type)
        assert row.declared_by_nir is True
        assert row.detection_status == DetectionStatus.DETECTED

    assert case.events.count() == events_before + 2
    completed = case.events.get(event_type=CaseEventType.CASE_LLM1_COMPLETED)
    assert completed.actor is None
    assert completed.actor_type == ActorType.SYSTEM
    assert completed.actor_role == SYSTEM_ROLE
    assert completed.payload["declared_types"] == ["art_perif", "cat_cardiaco"]
    assert completed.payload["retry_used"] is False
    assert completed.payload["prompts"]["llm1.system"] == 1
    assert completed.payload["prompts"]["proc.art_perif.llm1.user"] == 1
    assert completed.payload["prompts"]["proc.cat_cardiaco.llm1.user"] == 1
    assert CaseEventType.CASE_PROCEDURES_DETECTED.value in _event_types(case)

    # Contrato da chamada: modelo configurado + schema normalizado + texto
    # anonimizado substituído no user (str.replace, nunca str.format).
    model, messages, json_schema = fake.calls[0]
    assert model == FAKE_MODEL
    assert json_schema is not None
    assert json_schema["name"] == "Llm1CaseArtifact"
    root_schema = json_schema["schema"]
    assert isinstance(root_schema, dict)
    assert root_schema.get("additionalProperties") is False
    user_content = next(message["content"] for message in messages if message["role"] == "user")
    assert _ANONYMIZED_TEXT in user_content
    assert "{texto_anonimizado}" not in user_content


@pytest.mark.django_db
def test_token_leak_raises_and_persists_nothing(owner_user: User) -> None:
    """R2 (fail-closed): artefato com valor real do mapa → erro tipado e nada
    persistido (nem structured_data nem eventos)."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    leaked = _artifact(["art_perif"])
    leaked["contexto_clinico"] = f"Paciente {_PSEUDONYMS['<PESSOA_1>']['value']} internado."
    fake = ScriptedLlmClient([json.dumps(leaked)])
    events_before = case.events.count()

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm1_token_leak"
    case.refresh_from_db()
    assert case.structured_data == {}
    assert case.events.count() == events_before
    assert case.status == CaseStatus.LLM_EXTRACTING


# ── R2: guarda de schema — retry único e fail-closed ───────────────────────


@pytest.mark.django_db
def test_invalid_then_retry_then_failed(owner_user: User) -> None:
    """R2/R8: inválida → retry corretivo → inválida → ``LlmPipelineError``
    ``llm1_schema``; o orquestrador (006) é quem chama ``fail_processing``
    com o motivo — nada de artefato parcial é persistido."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    fake = ScriptedLlmClient(
        [
            "isto nao e um JSON valido {{",
            # Schema-válido? Não: pedido é obrigatório e está ausente.
            json.dumps({"contexto_clinico": "falta o pedido obrigatorio"}),
        ]
    )
    events_before = case.events.count()

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm1_schema"
    assert len(fake.calls) == 2
    case.refresh_from_db()
    assert case.structured_data == {}
    assert case.events.count() == events_before
    assert case.status == CaseStatus.LLM_EXTRACTING

    # fail-closed (papel do orquestrador, design D4): o motivo tipado da
    # guarda é o que entra no evento de falha.
    case.fail_processing(reason=excinfo.value.reason, user=None, role=SYSTEM_ROLE)
    case.refresh_from_db()
    assert case.status == CaseStatus.FAILED
    failed = case.events.get(event_type=CaseEventType.CASE_STATUS_FAILED)
    assert failed.payload["reason"] == "llm1_schema"


# ── R2: language guard pt-BR ───────────────────────────────────────────────


@pytest.mark.django_db
def test_language_guard_rejects_english(owner_user: User) -> None:
    """R2/R8: resposta schema-válida em inglês → retry corretivo de idioma →
    resposta ainda em inglês → ``LlmPipelineError`` ``llm1_language``; a
    resposta inválida anterior NÃO é reenviada no payload de retry."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    english = json.dumps(_artifact(["art_perif"], english_context=True))
    fake = ScriptedLlmClient([english, english])
    events_before = case.events.count()

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm1_language"
    assert len(fake.calls) == 2
    # A 2ª chamada traz apenas a instrução corretiva — sem o texto inglês.
    _model, retry_messages, _json_schema = fake.calls[1]
    retry_user = next(message["content"] for message in retry_messages if message["role"] == "user")
    assert _ENGLISH_ARTIFACT_OVERRIDE not in retry_user
    assert "inglês" in retry_user
    assert "português" in retry_user

    case.refresh_from_db()
    assert case.structured_data == {}
    assert case.events.count() == events_before
    assert case.status == CaseStatus.LLM_EXTRACTING

    case.fail_processing(reason=excinfo.value.reason, user=None, role=SYSTEM_ROLE)
    case.refresh_from_db()
    assert case.status == CaseStatus.FAILED
    failed = case.events.get(event_type=CaseEventType.CASE_STATUS_FAILED)
    assert failed.payload["reason"] == "llm1_language"


@pytest.mark.django_db
def test_retry_succeeds(owner_user: User) -> None:
    """R2/R8: 1ª resposta em inglês → retry corretivo → 2ª em pt-BR → sucesso
    (artefato persistido, evento único, ``retry_used=True`` e sem retenção)."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    fake = ScriptedLlmClient(
        [
            json.dumps(_artifact(["art_perif"], english_context=True)),
            json.dumps(_artifact(["art_perif"])),
        ]
    )

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.retry_used is True
    assert result.has_divergence is False
    assert case.structured_data == _artifact(["art_perif"])
    assert case.manual_review_required is False
    assert case.events.filter(event_type=CaseEventType.CASE_LLM1_COMPLETED).count() == 1
    completed = case.events.get(event_type=CaseEventType.CASE_LLM1_COMPLETED)
    assert completed.payload["retry_used"] is True
    # Só 2 chamadas: a original + o retry corretivo único.
    assert len(fake.calls) == 2


# ── R4: record_detected_procedures (upsert) ────────────────────────────────


@pytest.mark.django_db
def test_upsert_creates_undeclared_rows(owner_user: User) -> None:
    """R4/R8: detecção de tipo sem row cria a row (``declared_by_nir=False``)
    e atualiza o ``detection_status`` das existentes — atomicamente, com o
    evento ``CASE_PROCEDURES_DETECTED`` na ordem canônica."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif", "filtro_cava"))
    events_before = case.events.count()

    record_detected_procedures(
        case,
        {
            "art_perif": DetectionStatus.DETECTED.value,
            "filtro_cava": DetectionStatus.NOT_DETECTED.value,
            "nefrostomia": DetectionStatus.DETECTED.value,
        },
        user=None,
        role=SYSTEM_ROLE,
    )
    case.refresh_from_db()

    declared_row = case.procedures.get(procedure_type="art_perif")
    assert declared_row.detection_status == DetectionStatus.DETECTED
    missing_row = case.procedures.get(procedure_type="filtro_cava")
    assert missing_row.detection_status == DetectionStatus.NOT_DETECTED
    created_row = case.procedures.get(procedure_type="nefrostomia")
    assert created_row.declared_by_nir is False
    assert created_row.detection_status == DetectionStatus.DETECTED

    assert case.events.count() == events_before + 1
    event = case.events.get(event_type=CaseEventType.CASE_PROCEDURES_DETECTED)
    assert list(event.payload["detection"]) == ["art_perif", "filtro_cava", "nefrostomia"]


# ── R5: divergência retém; coincidência atualiza rows ──────────────────────


@pytest.mark.django_db
def test_divergence_retains(owner_user: User) -> None:
    """R5/R8: detectado não-declarado (nefrostomia) → caso permanece em
    LLM_EXTRACTING com flag ``procedure_divergence`` + evento
    ``CASE_GATE_PROCEDURE_DIVERGENCE`` (classificação por tipo) e SEM
    transição de saída."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    fake = ScriptedLlmClient([json.dumps(_artifact(["nefrostomia"]))])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is True
    assert result.detected_types == ("nefrostomia",)
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.manual_review_required is True
    assert case.manual_review_reason == "procedure_divergence"
    # Rows: declarado sem detecção → not_detected; detectado não-declarado → row nova.
    declared_row = case.procedures.get(procedure_type="art_perif")
    assert declared_row.declared_by_nir is True
    assert declared_row.detection_status == DetectionStatus.NOT_DETECTED
    detected_row = case.procedures.get(procedure_type="nefrostomia")
    assert detected_row.declared_by_nir is False
    assert detected_row.detection_status == DetectionStatus.DETECTED

    event_types = _event_types(case)
    assert event_types == [
        CaseEventType.CASE_STATUS_PDF_EXTRACTING.value,
        CaseEventType.CASE_STATUS_ANONYMIZING.value,
        CaseEventType.CASE_STATUS_LLM_EXTRACTING.value,
        CaseEventType.CASE_LLM1_COMPLETED.value,
        CaseEventType.CASE_PROCEDURES_DETECTED.value,
        CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE.value,
    ]
    divergence = case.events.get(event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE)
    assert divergence.payload["classification"] == {
        "art_perif": "not_detected",
        "nefrostomia": "missing_declaration",
    }
    # Sem transição de saída: nenhum evento de avanço para sumarização.
    assert CaseEventType.CASE_STATUS_LLM_SUMMARIZING.value not in event_types


@pytest.mark.django_db
def test_match_updates_rows(owner_user: User) -> None:
    """R5/R8: declaração e detecção coincidem → rows atualizadas sem retenção
    e o caller pode avançar com ``complete_llm_extraction``."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif", "cat_cardiaco"))
    fake = ScriptedLlmClient([json.dumps(_artifact(["cat_cardiaco", "art_perif"]))])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is False
    assert result.detected_types == ("art_perif", "cat_cardiaco")
    assert case.manual_review_required is False
    for procedure_type in ("art_perif", "cat_cardiaco"):
        row = case.procedures.get(procedure_type=procedure_type)
        assert row.detection_status == DetectionStatus.DETECTED
    assert CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE.value not in _event_types(case)

    # Sem divergência → o caller (orquestrador/worker) avança a sumarização.
    case.complete_llm_extraction(user=None, role=SYSTEM_ROLE)
    case.refresh_from_db()
    assert case.status == CaseStatus.LLM_SUMMARIZING


# ── R6: transição bypass_pipeline_divergence ───────────────────────────────


@pytest.mark.django_db
def test_bypass_transition(owner_user: User) -> None:
    """R6/R8: bypass de LLM_EXTRACTING → LLM_SUMMARIZING com os dois eventos
    no mesmo atomic (transição + ``CASE_GATE_BYPASSED`` com o motivo) e o
    conjunto declarado preservado."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    case.manual_review_required = True
    case.manual_review_reason = "procedure_divergence"
    case.save(update_fields=["manual_review_required", "manual_review_reason"])
    events_before = case.events.count()

    case.bypass_pipeline_divergence(user=owner_user, role="nir")
    case.refresh_from_db()

    assert case.status == CaseStatus.LLM_SUMMARIZING
    assert case.events.count() == events_before + 2
    event_types = _event_types(case)
    assert event_types[-2:] == [
        CaseEventType.CASE_STATUS_LLM_SUMMARIZING.value,
        CaseEventType.CASE_GATE_BYPASSED.value,
    ]
    transition = case.events.get(event_type=CaseEventType.CASE_STATUS_LLM_SUMMARIZING)
    assert transition.actor == owner_user
    assert transition.actor_role == "nir"
    assert transition.payload == {"source": "LLM_EXTRACTING", "target": "LLM_SUMMARIZING"}
    bypass = case.events.get(event_type=CaseEventType.CASE_GATE_BYPASSED)
    assert bypass.actor == owner_user
    assert bypass.actor_role == "nir"
    assert bypass.payload == {"reason": "procedure_divergence"}
    # Conjunto declarado preservado (o bypass não mexe nas rows).
    row = case.procedures.get(procedure_type="art_perif")
    assert row.declared_by_nir is True


@pytest.mark.django_db
def test_bypass_wrong_state_raises(owner_user: User) -> None:
    """R6/R8: bypass de estado fora de LLM_EXTRACTING → TransitionNotAllowed
    sem efeito (status e trilha intactos)."""
    case = Case.objects.create(created_by=owner_user)
    case.start_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_pdf_extraction(user=None, role=SYSTEM_ROLE)
    assert case.status == CaseStatus.ANONYMIZING
    events_before = case.events.count()

    with pytest.raises(TransitionNotAllowed):
        case.bypass_pipeline_divergence(user=None, role=SYSTEM_ROLE)

    case.refresh_from_db()
    assert case.status == CaseStatus.ANONYMIZING
    assert case.events.count() == events_before


@pytest.mark.django_db
def test_count_payload_includes_exames_realizados() -> None:
    """Slice 001 (R3): _count_payload registra contagem de exames_realizados."""
    artifact: dict[str, Any] = {
        "pedido": {"procedimentos_solicitados": ["art_perif"]},
        "linha_do_tempo": [],
        "exames_realizados": [
            {"exam_name": "Creatinina", "result_value": "1,4"},
            {"exam_name": "Ureia", "result_value": "40"},
        ],
        "medicacoes": [],
        "comorbidades": [],
        "contraindicacoes": [],
        "trechos_nao_classificados": [],
    }
    counts = _count_payload(artifact)
    assert counts["exames_realizados"] == 2


def _make_grouped_llm_extracting_case(
    *,
    owner: User,
    declared_group: str,
    with_review_marker: bool = True,
) -> Case:
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.cases.models import CaseDocument, CaseEvent
    from apps.cases.procedure_review import PROCEDURE_REVIEW_VERSION

    case = Case.objects.create(created_by=owner, declared_group=declared_group)
    doc = CaseDocument.objects.create(
        case=case,
        position=1,
        original_filename="pedido.pdf",
        content_type="application/pdf",
        size_bytes=10,
        uploaded_by=owner,
    )
    doc.file.save("pedido.pdf", SimpleUploadedFile("pedido.pdf", b"%PDF-1.4 test"), save=True)
    case.start_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_anonymization(user=None, role=SYSTEM_ROLE)
    case.extracted_text = "Relatorio medico."
    case.anonymized_text = _ANONYMIZED_TEXT
    case.pseudonym_map = dict(_PSEUDONYMS)
    case.save()
    if with_review_marker:
        CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_PROCEDURE_REVIEW_ENABLED,
            actor_type=ActorType.SYSTEM,
            actor=None,
            actor_role=SYSTEM_ROLE,
            payload={"version": PROCEDURE_REVIEW_VERSION},
        )
    return case


@pytest.mark.django_db
def test_grouped_case_multiple_intra_group_materializes_all_and_advances(owner_user: User) -> None:
    """Slice 004 (R3): múltiplos procedimentos intra-grupo materializam como efetivos."""
    case = _make_grouped_llm_extracting_case(owner=owner_user, declared_group="cardiologia")
    fake = ScriptedLlmClient([json.dumps(_artifact(["cat_cardiaco", "angio_coronariana"]))])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is False
    assert case.manual_review_required is False
    rows = {
        row.procedure_type: row
        for row in CaseProcedure.objects.filter(case=case).order_by("procedure_type")
    }
    assert set(rows) == {"angio_coronariana", "cat_cardiaco"}
    assert all(row.declared_by_nir for row in rows.values())
    assert all(row.detection_status == DetectionStatus.DETECTED for row in rows.values())


@pytest.mark.django_db
def test_grouped_case_nao_catalogado_saves_custom_label(owner_user: User) -> None:
    """Slice 004 (R3): nao_catalogado em radiointervencao grava custom_label."""
    case = _make_grouped_llm_extracting_case(owner=owner_user, declared_group="radiointervencao")
    artifact = _artifact(["nao_catalogado"])
    raw_pedido = artifact["pedido"]
    assert isinstance(raw_pedido, dict)
    pedido = dict(raw_pedido)
    pedido["procedimento_nao_catalogado_nome"] = "Biópsia hepática guiada"
    artifact["pedido"] = pedido
    fake = ScriptedLlmClient([json.dumps(artifact)])

    result = _run(case, fake)
    assert result.has_divergence is False
    row = CaseProcedure.objects.get(case=case, procedure_type="nao_catalogado")
    assert row.declared_by_nir is True
    assert row.detection_status == DetectionStatus.DETECTED
    assert row.custom_label == "Biópsia hepática guiada"


@pytest.mark.django_db
def test_grouped_case_divergence_retains_with_digests(owner_user: User) -> None:
    """Slice 004 (R3): tipo fora do grupo ou vazio retém com digests v1:."""
    case = _make_grouped_llm_extracting_case(owner=owner_user, declared_group="cardiologia")
    fake = ScriptedLlmClient([json.dumps(_artifact(["nefrostomia"]))])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is True
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.manual_review_required is True
    assert case.manual_review_reason == "procedure_divergence"
    review = case.events.filter(event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE).latest(
        "id"
    )
    assert str(review.payload.get("source_fingerprint", "")).startswith("v1:")
    assert str(review.payload.get("anonymized_text_digest", "")).startswith("v1:")
    assert str(review.payload.get("pseudonym_map_digest", "")).startswith("v1:")


@pytest.mark.django_db
def test_grouped_case_post_confirmation_sem_recomendacao_preserves_group(owner_user: User) -> None:
    """Slice 002 (R1): pós-confirmação sem exame do grupo abre Sem recomendação sem mudar grupo."""
    from apps.cases.models import CaseEvent
    from apps.cases.procedure_review import (
        PROCEDURE_REVIEW_VERSION,
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )

    nir_user = User.objects.create_user(username="nir-confirm", password="x")
    case = _make_grouped_llm_extracting_case(
        owner=owner_user, declared_group="angioplastia_membros"
    )
    review = CaseEvent.objects.create(
        case=case,
        event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
        actor_type=ActorType.SYSTEM,
        actor=None,
        actor_role=SYSTEM_ROLE,
        payload={
            "classification": {"nefrostomia": "missing_declaration"},
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        },
    )
    conf = CaseEvent.objects.create(
        case=case,
        event_type=CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED,
        actor_type=ActorType.USER,
        actor=nir_user,
        actor_role="nir",
        payload={
            "version": PROCEDURE_REVIEW_VERSION,
            "review_event_id": review.pk,
            "previous_declared_group": "cardiologia",
            "confirmed_group": "angioplastia_membros",
            "selection_changed": True,
            "justification": "Confirmado grupo correto pelo NIR.",
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        },
    )

    # LLM1 detecta apenas procedimento fora do grupo confirmado (ou vazio)
    artifact_no_match = {**_artifact(["cat_cardiaco"]), "angio_fav": None}
    fake = ScriptedLlmClient([json.dumps(artifact_no_match)])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.has_divergence is False
    assert case.manual_review_required is False
    assert case.declared_group == "angioplastia_membros"
    row = CaseProcedure.objects.get(
        case=case, procedure_type="nao_catalogado", declared_by_nir=True
    )
    assert row.custom_label == "Cateterismo cardíaco"
    assert row.detection_status == DetectionStatus.NOT_DETECTED
    extra = CaseProcedure.objects.get(
        case=case, procedure_type="cat_cardiaco", declared_by_nir=False
    )
    assert extra.detection_status == DetectionStatus.DETECTED

    applied = CaseEvent.objects.get(
        case=case, event_type=CaseEventType.CASE_PROCEDURE_REVIEW_APPLIED
    )
    assert applied.payload["outcome"] == "sem_recomendacao"
    assert applied.payload["confirmed_group"] == "angioplastia_membros"
    assert applied.payload["effective_procedures"] == ["nao_catalogado"]
    assert applied.payload["ignored_procedures"] == ["cat_cardiaco"]
    assert "fallback_catch_all" not in applied.payload
    assert "resolved_group" not in applied.payload

    sem_event = CaseEvent.objects.get(
        case=case, event_type=CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO
    )
    assert sem_event.payload == {
        "declared_group": "angioplastia_membros",
        "trigger": "confirmed",
        "detected": ["cat_cardiaco"],
        "confirmation_event_id": conf.pk,
    }


@pytest.mark.django_db
def test_materialize_group_procedures_overwrites_empty_custom_label(owner_user: User) -> None:
    """Slice 002 (R1): _materialize_group_procedures sobrescreve custom_label mesmo se vazio."""
    from apps.pipeline.llm1_service import _materialize_group_procedures

    case = _make_grouped_llm_extracting_case(owner=owner_user, declared_group="radiointervencao")
    CaseProcedure.objects.create(
        case=case,
        procedure_type="nao_catalogado",
        custom_label="Rótulo obsoleto",
        declared_by_nir=True,
    )

    _materialize_group_procedures(
        case,
        effective_types=("dren_biliar",),
        detected_types=("dren_biliar", "nao_catalogado"),
        custom_label="",
        user=None,
        role=SYSTEM_ROLE,
    )

    row = CaseProcedure.objects.get(case=case, procedure_type="nao_catalogado")
    assert row.custom_label == ""
    assert row.declared_by_nir is False
    assert row.detection_status == DetectionStatus.DETECTED


@pytest.mark.django_db
def test_llm1_resolves_gemini_model_and_records_execution_metadata(owner_user: User) -> None:
    """R2: resolve modelo via ``resolve_stage_model('llm1')`` (fallback ``GEMINI_MODEL``)
    e grava ``provider`` + ``llm1`` preservando chaves pré-existentes sem PHI."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    case.llm_execution_metadata = {"custom_stage": {"model": "keep-me"}}
    case.save(update_fields=["llm_execution_metadata"])
    fake = ScriptedLlmClient([json.dumps(_artifact(["art_perif"]))])

    with override_settings(
        LLM_PROVIDER="gemini",
        LLM1_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM_CLIENT_FACTORY=lambda: fake,
    ):
        run_llm1_extraction(case, user=None, role=SYSTEM_ROLE)

    case.refresh_from_db()
    assert fake.calls[0][0] == "gemini-2.5-flash"
    assert case.llm_execution_metadata == {
        "custom_stage": {"model": "keep-me"},
        "provider": "gemini",
        "llm1": {"model": "gemini-2.5-flash", "service_tier": "standard"},
    }
    serialized_meta = json.dumps(case.llm_execution_metadata, ensure_ascii=False)
    for entry in case.pseudonym_map.values():
        assert entry["value"] not in serialized_meta
    assert "<PESSOA_1>" not in serialized_meta


@pytest.mark.django_db
def test_llm1_does_not_write_execution_metadata_when_cleaned(owner_user: User) -> None:
    """R2: em ``CLEANED`` durante chamada LLM, nada é gravado em ``llm_execution_metadata``."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))

    class _ClosingClient(ScriptedLlmClient):
        def complete(
            self,
            model: str,
            messages: Sequence[dict[str, str]],
            *,
            json_schema: dict[str, Any] | None = None,
        ) -> str:
            case.administratively_close(
                user=owner_user,
                role="admin",
                reason_code="other",
                reason_text="encerrado em voo",
                lock_snapshot={"had_lock": False},
            )
            return super().complete(model, messages, json_schema=json_schema)

    fake = _ClosingClient([json.dumps(_artifact(["art_perif"]))])
    with override_settings(
        LLM_PROVIDER="gemini",
        LLM1_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM_CLIENT_FACTORY=lambda: fake,
    ):
        run_llm1_extraction(case, user=None, role=SYSTEM_ROLE)

    case.refresh_from_db()
    assert case.status == CaseStatus.CLEANED
    assert case.structured_data == {}
    assert case.llm_execution_metadata == {}


@pytest.mark.django_db
def test_llm1_accepts_optional_client_and_service_tier_and_records_effective_tier(
    owner_user: User,
) -> None:
    """Slice 002 (R3): client e service_tier opcionais gravam service_tier efetivo."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    fake = ScriptedLlmClient([json.dumps(_artifact(["art_perif"]))])

    with override_settings(
        LLM_PROVIDER="gemini",
        LLM1_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
    ):
        run_llm1_extraction(
            case,
            user=None,
            role=SYSTEM_ROLE,
            client=fake,
            service_tier="flex",
        )

    case.refresh_from_db()
    assert len(fake.calls) == 1
    assert case.llm_execution_metadata["provider"] == "gemini"
    assert case.llm_execution_metadata["llm1"] == {
        "model": "gemini-2.5-flash",
        "service_tier": "flex",
    }

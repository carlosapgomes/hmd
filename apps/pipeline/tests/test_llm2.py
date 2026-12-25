"""Testes do serviço LLM2 (slice 006, R1/R8, design D8).

Cobre R1: sumarização numa única chamada com visão filtrada (cópia efêmera do
artefato LLM1 pelos tipos declarados/reconciliados) + policy determinística
prevalecendo (policy recusa → sugestão final recusa com os motivos da policy,
o LLM não suaviza) + agregado do caso = qualquer procedimento recusado ⇒
agregado recusa com motivos somados (definição HMD; ``strictest_global_support``
do ats-web não se aplica); assert de tokens RECURSIVO do payload serializado
contra os mapas de pseudônimos do caso E dos casos prévios; validação strict
(schema Llm2) + language guard + retry único (regime do 004); falha → levanta
``LlmPipelineError("llm2_<motivo>")`` sem persistir (o orquestrador é o dono
do ``fail_processing``). Sucesso persiste ``summary_text`` +
``suggested_action`` + evento enxuto ``CASE_LLM2_COMPLETED``.

O cliente é sempre um fake via ``LLM_CLIENT_FACTORY`` (override_settings) — a
suíte nunca toca rede. Os prompts do seed são criados pelo fixture autouse
``seed_prompts`` (como nos testes do slice 003/004). Prior-case com motivo
com PII usa o stub de ``anonymize_text`` do módulo de prior_case (o núcleo do
change 05 é coberto pela própria suíte da anonimização).
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from dataclasses import dataclass
from io import StringIO
from typing import Any

import pytest
from django.core.management import call_command
from django.test import override_settings

from apps.accounts.models import User
from apps.cases.events import CaseEventType
from apps.cases.models import ActorType, Case, CaseProcedure, CaseStatus, DoctorDisposition
from apps.pipeline import prior_case as prior_case_module
from apps.pipeline.llm import LlmPipelineError
from apps.pipeline.llm2_service import (
    Llm2SummarizationResult,
    _build_structured_view,
    run_llm2_summarization,
)

FAKE_MODEL = "modelo-llm2-teste"
SYSTEM_ROLE = "system"

_ANONYMIZED_TEXT = (
    "Relatorio de <PESSOA_1>, 58 anos, com claudicacao intermitente. "
    "Solicitada avaliacao hemodinamica."
)
_PSEUDONYMS: dict[str, dict[str, str]] = {
    "<PESSOA_1>": {"value": "JOSE MARIA DE SOUZA", "entity_type": "PERSON"},
    "<DATA_1>": {"value": "05/03/1972", "entity_type": "DATE_TIME"},
}

# Artefato LLM1 (só tokens) para os tipos declarados dos testes.
_STRUCTURED_DATA: dict[str, object] = {
    "pedido": {
        "procedimentos_solicitados": ["art_perif", "filtro_cava"],
        "evidence_spans": [
            {
                "field_path": "pedido.procedimentos_solicitados",
                "excerpt": "O relatorio solicita os procedimentos listados acima.",
            }
        ],
    },
    "contexto_clinico": "Paciente <PESSOA_1> com claudicacao intermitente ha tres meses.",
    "linha_do_tempo": [],
    "exames": None,
    "medicacoes": [],
    "comorbidades": [],
    "contraindicacoes": [],
    "trechos_nao_classificados": [],
}

# policy_result serializado no formato do slice 005 (dict por procedimento).
_POLICY_ACCEPT_ALL: dict[str, dict[str, object]] = {
    "art_perif": {
        "procedure_type": "art_perif",
        "section_id": "S1",
        "recommendation": "recomenda_aceitar",
        "refusal_reasons": [],
        "criteria": [],
    },
    "filtro_cava": {
        "procedure_type": "filtro_cava",
        "section_id": "S6",
        "recommendation": "recomenda_aceitar",
        "refusal_reasons": [],
        "criteria": [],
    },
}

_POLICY_REFUSES_ART_PERIF: dict[str, dict[str, object]] = {
    "art_perif": {
        "procedure_type": "art_perif",
        "section_id": "S1",
        "recommendation": "recomenda_recusar",
        "refusal_reasons": [
            "plaquetas 80000 abaixo do mínimo 100000 da seção S1",
            "INR 2.1 igual ou acima do limite (< 1.5) da seção S1",
        ],
        "criteria": [],
    },
    "filtro_cava": {
        "procedure_type": "filtro_cava",
        "section_id": "S6",
        "recommendation": "recomenda_aceitar",
        "refusal_reasons": [],
        "criteria": [],
    },
}


class ScriptedLlmClient:
    """Cliente fake com roteiro de respostas (uma string por chamada)."""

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


def _llm2_response(*, summary: str = "Sumario clinico em portugues.") -> dict[str, object]:
    """Resposta LLM2 schema-válida: aceitar ambos os procedimentos."""
    return {
        "summary_text": summary,
        "procedures": [
            {
                "procedure_type": "art_perif",
                "suggestion": "aceitar",
                "motivos": ["sem contraindicoes identificadas"],
                "evidence_spans": [],
            },
            {
                "procedure_type": "filtro_cava",
                "suggestion": "aceitar",
                "motivos": ["sem contraindicoes identificadas"],
                "evidence_spans": [],
            },
        ],
    }


@pytest.fixture(autouse=True)
def _seeded_prompts() -> None:
    """Seed idempotente dos 31 prompts (a montagem do caso exige os ativos)."""
    call_command("seed_prompts", stdout=StringIO())


@pytest.fixture
def owner_user() -> User:
    """Dono (criador) dos casos dos testes."""
    return User.objects.create_user(username="dono-llm2", password="senha-teste")


def _make_llm_summarizing_case(
    *,
    owner: User,
    policy: dict[str, dict[str, object]] | None = None,
    structured: dict[str, object] | None = None,
    anonymized_text: str = _ANONYMIZED_TEXT,
    pseudonyms: dict[str, dict[str, str]] | None = None,
    agency_record_number: str = "",
) -> Case:
    """Caso em LLM_SUMMARIZING com artefatos de LLM1 + policy persistidos.

    O caminho FSM é o real (NEW → … → LLM_SUMMARIZING via
    ``complete_llm_extraction``); a extração em si não roda — os artefatos são
    gravados direto (o serviço LLM2 não extrai nem transiciona).
    """
    case = Case.objects.create(created_by=owner)
    case.start_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_anonymization(user=None, role=SYSTEM_ROLE)
    for procedure_type in ("art_perif", "filtro_cava"):
        CaseProcedure.objects.create(case=case, procedure_type=procedure_type, declared_by_nir=True)
    case.complete_llm_extraction(user=None, role=SYSTEM_ROLE)
    case.anonymized_text = anonymized_text
    case.pseudonym_map = dict(pseudonyms) if pseudonyms is not None else dict(_PSEUDONYMS)
    case.structured_data = structured if structured is not None else dict(_STRUCTURED_DATA)
    case.policy_result = policy if policy is not None else dict(_POLICY_ACCEPT_ALL)
    case.agency_record_number = agency_record_number
    case.save()
    assert case.status == CaseStatus.LLM_SUMMARIZING
    return case


def _run(
    case: Case,
    fake: ScriptedLlmClient,
    *,
    user: User | None = None,
    role: str = SYSTEM_ROLE,
) -> Llm2SummarizationResult:
    """Executa a sumarização com o fake injetado e o modelo do teste configurado."""
    with override_settings(LLM_CLIENT_FACTORY=lambda: fake, LLM2_MODEL=FAKE_MODEL):
        return run_llm2_summarization(case, user=user, role=role)


def _make_prior_decided_case(
    owner: User,
    *,
    agency_record_number: str,
    patient_name: str,
    reason: str,
) -> Case:
    """Caso prévio DECIDIDO (DENIED) do mesmo nº de ocorrência com mapa próprio.

    A decisão usa ``created_at`` padrão (agora) e cai dentro da janela de 7
    dias do lookup do caso atual.
    """
    from datetime import timedelta

    from django.utils import timezone

    prior = Case.objects.create(created_by=owner)
    prior.agency_record_number = agency_record_number
    prior.patient_name = patient_name
    prior.save(update_fields=["agency_record_number", "patient_name"])
    prior.pseudonym_map = {
        "<PESSOA_1>": {"value": "MARIA APARECIDA DA SILVA", "entity_type": "PERSON"}
    }
    prior.save(update_fields=["pseudonym_map"])
    row = CaseProcedure.objects.create(case=prior, procedure_type="art_perif")
    row.doctor_disposition = DoctorDisposition.DENIED
    row.doctor_reason = reason
    row.doctor_decided_at = timezone.now() - timedelta(days=1)
    row.save(update_fields=["doctor_disposition", "doctor_reason", "doctor_decided_at"])
    return prior


# ── R1/R8: sumarização feliz persiste artefatos + evento ───────────────────


@pytest.mark.django_db
def test_happy_persists_summary_and_action(owner_user: User) -> None:
    """R1/R8: resposta válida (fake) → ``summary_text`` + ``suggested_action``
    persistidos + evento ``CASE_LLM2_COMPLETED`` enxuto; sem retry; a visão
    enviada é a cópia filtrada pelos tipos declarados."""
    case = _make_llm_summarizing_case(owner=owner_user)
    expected = _llm2_response()
    fake = ScriptedLlmClient([json.dumps(expected)])
    events_before = case.events.count()

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.retry_used is False
    assert result.suggestions == {"art_perif": "aceitar", "filtro_cava": "aceitar"}
    assert result.aggregate == "aceitar"
    assert result.aggregate_reasons == []
    assert case.summary_text == expected["summary_text"]
    assert case.suggested_action["aggregate"]["suggestion"] == "aceitar"
    assert case.suggested_action["procedures"]["art_perif"]["suggestion"] == "aceitar"
    assert case.status == CaseStatus.LLM_SUMMARIZING

    assert case.events.count() == events_before + 1
    completed = case.events.get(event_type=CaseEventType.CASE_LLM2_COMPLETED)
    assert completed.actor is None
    assert completed.actor_type == ActorType.SYSTEM
    assert completed.actor_role == SYSTEM_ROLE
    assert completed.payload["suggestions"] == {
        "art_perif": "aceitar",
        "filtro_cava": "aceitar",
    }
    assert completed.payload["aggregate"] == "aceitar"
    assert completed.payload["retry_used"] is False
    assert completed.payload["prompts"]["llm2.system"] == 1
    assert completed.payload["prompts"]["proc.art_perif.llm2.user"] == 1

    # Contrato da chamada: modelo configurado, schema strict do Llm2 e os 4
    # placeholders substituídos por str.replace (nunca str.format).
    model, messages, json_schema = fake.calls[0]
    assert model == FAKE_MODEL
    assert json_schema is not None
    assert json_schema["name"] == "Llm2Response"
    root_schema = json_schema["schema"]
    assert isinstance(root_schema, dict)
    assert root_schema.get("additionalProperties") is False
    user_content = next(message["content"] for message in messages if message["role"] == "user")
    assert _ANONYMIZED_TEXT in user_content
    assert "{texto_anonimizado}" not in user_content
    assert "{visao_estruturada}" not in user_content
    assert "{policy}" not in user_content
    assert "{prior_case}" not in user_content
    # Visão filtrada: os procedimentos do pedido na visão são os declarados.
    assert '"filtro_cava"' in user_content and '"art_perif"' in user_content
    # O artefato persistido não foi mutado pela cópia efêmera.
    assert case.structured_data == _STRUCTURED_DATA


# ── R1: policy determinística prevalece (o LLM não suaviza) ────────────────


@pytest.mark.django_db
def test_policy_precedence_refuses_despite_llm_accept(owner_user: User) -> None:
    """R1/R8: policy recusa art_perif mas o LLM sugere aceitar → sugestão final
    recusa com os motivos da policy; o agregado do caso também recusa."""
    case = _make_llm_summarizing_case(owner=owner_user, policy=_POLICY_REFUSES_ART_PERIF)
    fake = ScriptedLlmClient([json.dumps(_llm2_response())])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.suggestions == {"art_perif": "recusar", "filtro_cava": "aceitar"}
    assert result.aggregate == "recusar"
    assert result.aggregate_reasons == _POLICY_REFUSES_ART_PERIF["art_perif"]["refusal_reasons"]
    suggestions = case.suggested_action["procedures"]
    assert suggestions["art_perif"]["suggestion"] == "recusar"
    assert (
        suggestions["art_perif"]["motivos"]
        == _POLICY_REFUSES_ART_PERIF["art_perif"]["refusal_reasons"]
    )
    assert suggestions["filtro_cava"]["suggestion"] == "aceitar"
    assert case.suggested_action["aggregate"] == {
        "suggestion": "recusar",
        "motivos": _POLICY_REFUSES_ART_PERIF["art_perif"]["refusal_reasons"],
    }


@pytest.mark.django_db
def test_llm_refusal_without_policy_is_preserved(owner_user: User) -> None:
    """R1/R8: LLM sugere recusar num procedimento que a policy aceita → a recusa
    do LLM é preservada (com seus motivos) e entra no agregado (strictest)."""
    case = _make_llm_summarizing_case(owner=owner_user)
    response = _llm2_response()
    response["procedures"] = [
        {
            "procedure_type": "art_perif",
            "suggestion": "aceitar",
            "motivos": ["sem contraindicoes"],
            "evidence_spans": [],
        },
        {
            "procedure_type": "filtro_cava",
            "suggestion": "recusar",
            "motivos": ["antecedente de reacao ao contraste"],
            "evidence_spans": [],
        },
    ]
    fake = ScriptedLlmClient([json.dumps(response)])

    result = _run(case, fake)
    case.refresh_from_db()

    assert result.suggestions == {"art_perif": "aceitar", "filtro_cava": "recusar"}
    assert result.aggregate == "recusar"
    assert result.aggregate_reasons == ["antecedente de reacao ao contraste"]
    assert case.suggested_action["procedures"]["filtro_cava"]["motivos"] == [
        "antecedente de reacao ao contraste"
    ]


# ── R1: fail-closed ────────────────────────────────────────────────────────


@pytest.mark.django_db
def test_invalid_then_retry_then_failed(owner_user: User) -> None:
    """R1/R8: inválida → retry corretivo → inválida → ``LlmPipelineError``
    ``llm2_schema``; nada é persistido (o orquestrador chama o fail_processing)."""
    case = _make_llm_summarizing_case(owner=owner_user)
    fake = ScriptedLlmClient(
        [
            "isto nao e um JSON valido {{",
            json.dumps({"summary_text": "sem procedures"}),
        ]
    )
    events_before = case.events.count()

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm2_schema"
    assert len(fake.calls) == 2
    case.refresh_from_db()
    assert case.summary_text == ""
    assert case.suggested_action == {}
    assert case.events.count() == events_before
    assert case.status == CaseStatus.LLM_SUMMARIZING


@pytest.mark.django_db
def test_response_set_mismatch_fails_closed(owner_user: User) -> None:
    """R1: resposta schema-válida que omite/adiciona procedimento do conjunto
    declarado → falha de schema (a resposta não cobre exatamente o conjunto)."""
    case = _make_llm_summarizing_case(owner=owner_user)
    response = {
        "summary_text": "Sumario em portugues.",
        "procedures": [
            {
                "procedure_type": "art_perif",
                "suggestion": "aceitar",
                "motivos": [],
                "evidence_spans": [],
            }
        ],
    }
    fake = ScriptedLlmClient([json.dumps(response), json.dumps(response)])

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm2_schema"
    case.refresh_from_db()
    assert case.summary_text == ""
    assert case.suggested_action == {}


@pytest.mark.django_db
def test_language_guard_rejects_english(owner_user: User) -> None:
    """R1/R8: resposta schema-válida com narrativa em inglês → retry de idioma →
    resposta ainda em inglês → ``LlmPipelineError`` ``llm2_language``."""
    case = _make_llm_summarizing_case(owner=owner_user)
    english = _llm2_response(summary="Patient reports claudication; summary: none.")
    fake = ScriptedLlmClient([json.dumps(english), json.dumps(english)])

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm2_language"
    assert len(fake.calls) == 2
    _model, retry_messages, _json_schema = fake.calls[1]
    retry_user = next(message["content"] for message in retry_messages if message["role"] == "user")
    assert "Patient" not in retry_user
    assert "português" in retry_user
    case.refresh_from_db()
    assert case.summary_text == ""
    assert case.suggested_action == {}


# ── R1/R8: assert de tokens recursivo do payload ───────────────────────────


@pytest.mark.django_db
def test_payload_rejects_real_values_from_case_map(owner_user: User) -> None:
    """R1/R8: valor real do pseudonym_map do caso no artefato → payload
    recusado com ``llm2_token_leak`` e nada persistido."""
    case = _make_llm_summarizing_case(owner=owner_user)
    leaked = dict(_STRUCTURED_DATA)
    leaked["contexto_clinico"] = f"Paciente {_PSEUDONYMS['<PESSOA_1>']['value']} internado."
    case.structured_data = leaked
    case.save(update_fields=["structured_data"])
    fake = ScriptedLlmClient([json.dumps(_llm2_response())])
    events_before = case.events.count()

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(case, fake)

    assert excinfo.value.reason == "llm2_token_leak"
    case.refresh_from_db()
    assert case.summary_text == ""
    assert case.suggested_action == {}
    assert case.events.count() == events_before


@pytest.mark.django_db
# Intenção legada: match por nº sem nome normalizado (o modo novo exige nome).
@override_settings(CASE_REAPPEARANCE_ENABLED=False)
def test_payload_rejects_real_values_from_prior_case_map(
    owner_user: User, monkeypatch: pytest.MonkeyPatch
) -> None:
    """R1/R8: o motivo do caso prévio entra pré-anonimizado (slice 005); se um
    valor real do mapa do caso prévio aparecer no payload (motivo anonimizado
    vazou), o assert recursivo recusa com ``llm2_token_leak``."""
    # Stub do núcleo no módulo de prior-case: devolve o texto SEM anonimizar
    # (pior caso — o motivo real vaza para o payload).
    real_value = "MARIA APARECIDA DA SILVA"

    @dataclass(frozen=True)
    class _IdentityResult:
        anonymized_text: str

    monkeypatch.setattr(
        prior_case_module,
        "anonymize_text",
        lambda text, seed_map=None: _IdentityResult(anonymized_text=text),
    )
    current = _make_llm_summarizing_case(
        owner=owner_user,
        agency_record_number="33345",
    )
    _make_prior_decided_case(
        owner_user,
        agency_record_number="33345",
        patient_name="Maria Aparecida da Silva",
        reason=f"Paciente {real_value} com contraindicação prévia.",
    )
    # A resposta do LLM2 cita o motivo do prévio (contém o valor real).
    response = _llm2_response()
    response["procedures"] = [
        {
            "procedure_type": "art_perif",
            "suggestion": "recusar",
            "motivos": [f"Paciente {real_value} recusado no caso anterior"],
            "evidence_spans": [],
        },
        {
            "procedure_type": "filtro_cava",
            "suggestion": "aceitar",
            "motivos": [],
            "evidence_spans": [],
        },
    ]
    fake = ScriptedLlmClient([json.dumps(response)])

    with pytest.raises(LlmPipelineError) as excinfo:
        _run(current, fake)

    assert excinfo.value.reason == "llm2_token_leak"
    current.refresh_from_db()
    assert current.summary_text == ""
    assert current.suggested_action == {}


@pytest.mark.django_db
def test_build_structured_view_sorts_and_filters_exames_realizados_without_mutation() -> None:
    """Slice 001 (R4): visão do LLM2 ordena mais recentes primeiro, descarta ausência e não muta."""
    structured_data: dict[str, Any] = {
        **_STRUCTURED_DATA,
        "exames_realizados": [
            {
                "exam_name": "Creatinina",
                "result_value": "1,4 mg/dL",
                "exam_datetime_iso": "2026-11-10",
                "status": "confirmado",
                "evidence_spans": [],
            },
            {
                "exam_name": "Doppler",
                "result_value": "Não realizado",
                "exam_datetime_iso": "2026-11-29",
                "status": "confirmado",
                "evidence_spans": [],
            },
            {
                "exam_name": "Ecocardiograma",
                "result_value": "FE 55%",
                "exam_datetime_iso": None,
                "status": "confirmado",
                "evidence_spans": [],
            },
            {
                "exam_name": "Creatinina",
                "result_value": "2,1 mg/dL",
                "exam_datetime_iso": "2026-11-28",
                "status": "confirmado",
                "evidence_spans": [],
            },
            {
                "exam_name": "Hemoglobina",
                "result_value": "11,0 g/dL",
                "exam_datetime_iso": "2026-11-28",
                "status": "confirmado",
                "evidence_spans": [],
            },
            {
                "exam_name": "Ureia",
                "result_value": "48 mg/dL",
                "exam_datetime_iso": "invalida",
                "status": "confirmado",
                "evidence_spans": [],
            },
        ],
    }

    view = _build_structured_view(structured_data, ["art_perif", "filtro_cava"])

    assert [item["exam_name"] for item in view["exames_realizados"]] == [
        "Creatinina",
        "Hemoglobina",
        "Creatinina",
        "Ecocardiograma",
        "Ureia",
    ]
    assert [item["exam_datetime_iso"] for item in view["exames_realizados"]] == [
        "2026-11-28",
        "2026-11-28",
        "2026-11-10",
        None,
        "invalida",
    ]
    # structured_data persistido permanece intacto na ordem original e com o item descartado.
    assert len(structured_data["exames_realizados"]) == 6
    assert structured_data["exames_realizados"][0]["exam_datetime_iso"] == "2026-11-10"
    assert structured_data["exames_realizados"][1]["result_value"] == "Não realizado"


@pytest.mark.django_db
def test_llm2_preserves_sem_recomendacao_for_uncataloged(
    owner_user: User,
) -> None:
    """R2 (slice 005): policy sem_recomendacao prevalece no LLM2 e no agregado."""
    case = Case.objects.create(
        created_by=owner_user,
        declared_group="radiointervencao",
        anonymized_text=_ANONYMIZED_TEXT,
        pseudonym_map=_PSEUDONYMS,
        structured_data={
            **_STRUCTURED_DATA,
            "pedido": {
                "procedimentos_solicitados": ["nao_catalogado"],
                "procedimento_nao_catalogado_nome": "Biópsia hepática",
                "evidence_spans": [
                    {
                        "field_path": "pedido.procedimentos_solicitados",
                        "excerpt": "Solicitada biópsia hepática.",
                    }
                ],
            },
        },
        policy_result={
            "nao_catalogado": {
                "procedure_type": "nao_catalogado",
                "section_id": "",
                "recommendation": "sem_recomendacao",
                "refusal_reasons": [],
                "criteria": [
                    {
                        "criterion": "anticoagulante",
                        "status": "alerta",
                        "severity": "informativo",
                        "reason": "Marevan em uso — suspender 7 dias antes.",
                    }
                ],
            }
        },
    )
    CaseProcedure.objects.create(
        case=case,
        procedure_type="nao_catalogado",
        custom_label="Biópsia hepática",
        declared_by_nir=True,
    )

    llm_payload = json.dumps(
        {
            "summary_text": "Paciente <PESSOA_1> encaminhado para biópsia hepática.",
            "procedures": [
                {
                    "procedure_type": "nao_catalogado",
                    "suggestion": "aceitar",
                    "motivos": ["Sem critérios específicos no catálogo."],
                    "evidence_spans": [],
                }
            ],
        },
        ensure_ascii=False,
    )

    class _FakeClient:
        def complete(
            self,
            model: str,
            messages: Sequence[dict[str, str]],
            *,
            json_schema: dict[str, Any] | None = None,
        ) -> str:
            return llm_payload

    with override_settings(LLM_CLIENT_FACTORY=lambda: _FakeClient()):
        result = run_llm2_summarization(case)

    case.refresh_from_db()
    assert isinstance(result, Llm2SummarizationResult)
    assert result.suggestions == {"nao_catalogado": "sem_recomendacao"}
    assert result.aggregate == "sem_recomendacao"
    assert case.suggested_action["procedures"]["nao_catalogado"]["suggestion"] == "sem_recomendacao"
    assert case.suggested_action["aggregate"]["suggestion"] == "sem_recomendacao"


@pytest.mark.django_db
def test_llm2_schema_accepts_sem_recomendacao() -> None:
    """R2 (slice 005): Llm2ProcedureRecommendation aceita suggestion='sem_recomendacao'."""
    from apps.pipeline.schemas.llm2 import Llm2ProcedureRecommendation

    item = Llm2ProcedureRecommendation(
        procedure_type="nao_catalogado",
        suggestion="sem_recomendacao",
        motivos=[],
        evidence_spans=[],
    )
    assert item.suggestion == "sem_recomendacao"


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("declared_group", "effective", "expect_absent_hint"),
    [
        ("cardiologia", ("cat_cardiaco",), False),
        ("cardiologia", ("cat_cardiaco", "angio_coronariana"), False),
        ("neurointervencao", ("nao_catalogado",), True),
    ],
)
def test_review_context_grouped_confirmation(
    owner_user: User,
    declared_group: str,
    effective: tuple[str, ...],
    expect_absent_hint: bool,
) -> None:
    """Slice 002 (R2): _review_context para confirmação de grupo (1, múltiplos e sem_recomendacao)."""
    from django.core.files.uploadedfile import SimpleUploadedFile

    from apps.cases.events import CaseEventType
    from apps.cases.models import ActorType, CaseDocument, CaseEvent
    from apps.cases.procedure_catalog import get_procedure_group
    from apps.cases.procedure_review import (
        PROCEDURE_REVIEW_VERSION,
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )
    from apps.pipeline.llm2_service import _review_context

    nir_user = User.objects.create_user(
        username=f"nir-ctx-{len(effective)}-{declared_group}", password="x"
    )
    case = Case.objects.create(
        created_by=owner_user,
        declared_group=declared_group,
        anonymized_text=_ANONYMIZED_TEXT,
        pseudonym_map=_PSEUDONYMS,
    )
    with override_settings(
        STORAGES={"default": {"BACKEND": "django.core.files.storage.InMemoryStorage"}}
    ):
        doc = CaseDocument(
            case=case,
            position=1,
            original_filename="pedido.pdf",
            content_type="application/pdf",
            size_bytes=10,
            uploaded_by=owner_user,
        )
        doc.file.save("pedido.pdf", SimpleUploadedFile("pedido.pdf", b"%PDF-1.4 test"), save=False)
        doc.save()
        for p in effective:
            CaseProcedure.objects.create(case=case, procedure_type=p, declared_by_nir=True)

        review = CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
            actor_type=ActorType.SYSTEM,
            actor=None,
            actor_role="system",
            payload={
                "declared_group": declared_group,
                "classification": {"cat_cardiaco": "missing_declaration"},
                "source_fingerprint": source_fingerprint_for_case(case),
                "anonymized_text_digest": anonymized_text_digest_for_case(case),
                "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
            },
        )
        CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED,
            actor_type=ActorType.USER,
            actor=nir_user,
            actor_role="nir",
            payload={
                "version": PROCEDURE_REVIEW_VERSION,
                "review_event_id": review.pk,
                "previous_declared_group": declared_group,
                "confirmed_group": declared_group,
                "selection_changed": False,
                "justification": "SEGREDO JUSTIFICATIVA NIR",
                "source_fingerprint": source_fingerprint_for_case(case),
                "anonymized_text_digest": anonymized_text_digest_for_case(case),
                "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
            },
        )

        ctx = _review_context(case)
    assert ctx is not None
    group_label = get_procedure_group(declared_group).label
    assert group_label in ctx
    assert declared_group in ctx
    assert "SEGREDO JUSTIFICATIVA NIR" not in ctx
    assert nir_user.username not in ctx
    assert "nao_catalogado" not in ctx
    if expect_absent_hint:
        assert "sem exame" in ctx.lower()


@pytest.mark.django_db
def test_llm2_rejects_sem_recomendacao_when_policy_is_not_sem_recomendacao(
    owner_user: User,
) -> None:
    """Slice 002 (R2): sugestão sem_recomendacao para tipo com policy != sem_recomendacao -> llm2_schema."""
    case = _make_llm_summarizing_case(owner=owner_user)
    bad_payload = json.dumps(
        {
            "summary_text": "Paciente <PESSOA_1> em avaliação.",
            "procedures": [
                {
                    "procedure_type": "art_perif",
                    "suggestion": "sem_recomendacao",
                    "motivos": [],
                    "evidence_spans": [],
                },
                {
                    "procedure_type": "filtro_cava",
                    "suggestion": "aceitar",
                    "motivos": ["Criterios ok."],
                    "evidence_spans": [],
                },
            ],
        },
        ensure_ascii=False,
    )

    class _FakeClient:
        def __init__(self) -> None:
            self.calls = 0

        def complete(
            self,
            model: str,
            messages: Sequence[dict[str, str]],
            *,
            json_schema: dict[str, Any] | None = None,
        ) -> str:
            self.calls += 1
            return bad_payload

    fake = _FakeClient()
    with override_settings(LLM_CLIENT_FACTORY=lambda: fake):
        with pytest.raises(LlmPipelineError) as exc_info:
            run_llm2_summarization(case)
    assert exc_info.value.reason == "llm2_schema"
    assert fake.calls == 2  # chamada inicial + 1 retry corretivo


@pytest.mark.django_db
def test_aggregate_refuses_even_with_empty_motivos() -> None:
    """Slice 002 (R2): _aggregate decide recusar por any_refused mesmo com motivos=[]."""
    from apps.pipeline.llm2_service import _aggregate

    agg = _aggregate(
        {
            "cat_cardiaco": {"suggestion": "recusar", "motivos": []},
            "angio_coronariana": {"suggestion": "aceitar", "motivos": ["Tudo ok"]},
        }
    )
    assert agg == {"suggestion": "recusar", "motivos": []}


@pytest.mark.django_db
def test_llm2_resolves_gemini_model_and_preserves_llm1_metadata(owner_user: User) -> None:
    """R3: resolve modelo via ``resolve_stage_model('llm2')`` (fallback ``GEMINI_MODEL``)
    e grava ``provider`` + ``llm2`` preservando ``llm1`` sem PHI."""
    case = _make_llm_summarizing_case(owner=owner_user)
    case.llm_execution_metadata = {
        "provider": "gemini",
        "llm1": {"model": "gemini-2.5-pro", "service_tier": "standard"},
    }
    case.save(update_fields=["llm_execution_metadata"])
    fake = ScriptedLlmClient([json.dumps(_llm2_response())])

    with override_settings(
        LLM_PROVIDER="gemini",
        LLM2_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM_CLIENT_FACTORY=lambda: fake,
    ):
        run_llm2_summarization(case, user=None, role=SYSTEM_ROLE)

    case.refresh_from_db()
    assert fake.calls[0][0] == "gemini-2.5-flash"
    assert case.llm_execution_metadata == {
        "provider": "gemini",
        "llm1": {"model": "gemini-2.5-pro", "service_tier": "standard"},
        "llm2": {"model": "gemini-2.5-flash", "service_tier": "standard"},
    }
    serialized_meta = json.dumps(case.llm_execution_metadata, ensure_ascii=False)
    for entry in case.pseudonym_map.values():
        assert entry["value"] not in serialized_meta
    assert "<PESSOA_1>" not in serialized_meta


@pytest.mark.django_db
def test_llm2_does_not_write_execution_metadata_when_cleaned(owner_user: User) -> None:
    """R3: em ``CLEANED`` durante chamada LLM2, ``llm_execution_metadata`` não é alterado."""
    case = _make_llm_summarizing_case(owner=owner_user)
    initial_meta = {
        "provider": "gemini",
        "llm1": {"model": "gemini-2.5-pro", "service_tier": "standard"},
    }
    case.llm_execution_metadata = dict(initial_meta)
    case.save(update_fields=["llm_execution_metadata"])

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

    fake = _ClosingClient([json.dumps(_llm2_response())])
    with override_settings(
        LLM_PROVIDER="gemini",
        LLM2_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
        LLM_CLIENT_FACTORY=lambda: fake,
    ):
        result = run_llm2_summarization(case, user=None, role=SYSTEM_ROLE)

    case.refresh_from_db()
    assert result.suggestions == {}
    assert case.status == CaseStatus.CLEANED
    assert case.summary_text == ""
    assert case.llm_execution_metadata == initial_meta


@pytest.mark.django_db
def test_llm2_accepts_optional_client_and_service_tier_and_records_effective_tier(
    owner_user: User,
) -> None:
    """Slice 002 (R3): client e service_tier opcionais gravam service_tier efetivo."""
    case = _make_llm_summarizing_case(owner=owner_user)
    fake = ScriptedLlmClient([json.dumps(_llm2_response())])

    with override_settings(
        LLM_PROVIDER="gemini",
        LLM2_MODEL="",
        GEMINI_MODEL="gemini-2.5-flash",
    ):
        run_llm2_summarization(
            case,
            user=None,
            role=SYSTEM_ROLE,
            client=fake,
            service_tier="flex",
        )

    case.refresh_from_db()
    assert len(fake.calls) == 1
    assert case.llm_execution_metadata["provider"] == "gemini"
    assert case.llm_execution_metadata["llm2"] == {
        "model": "gemini-2.5-flash",
        "service_tier": "flex",
    }

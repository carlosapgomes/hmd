"""Testes do orquestrador do pipeline LLM (slice 006, R3/R8, design D9).

Cobre R3/R8: ``process_case_pipeline`` idempotente por estado — ``LLM_EXTRACTING``
= pipeline completo (start → LLM1 → reconcile → divergência retém sem LLM2 |
ok → complete_llm_extraction → policy/prior/LLM2 → complete_llm_summarization
→ ``AWAITING_DOCTOR``); ``LLM_SUMMARIZING`` pós-bypass = retomada pulando
LLM1/reconcile (reaproveita o artefato persistido — assert de chamadas nos
fakes); demais estados → no-op; exceção → ``fail_processing`` (→ ``FAILED``,
único dono) com o motivo na trilha; lock ``worker_llm`` com release no finally
(e release no MESMO atomic da transição de saída consumida por signal —
coordenação do change 05); conflito de lock → inline propaga, async vira no-op.
Cobre também o R8 inline full-chain ``create → … → AWAITING_DOCTOR`` numa
transação de teste (cadeia pdf → anonimização → pipeline com fakes).

Cliente sempre fake via ``LLM_CLIENT_FACTORY`` (override_settings) — a suíte
nunca toca rede. Prompts do seed criados pelo fixture autouse ``seed_prompts``.
"""

from __future__ import annotations

import json
from collections.abc import Sequence
from io import StringIO
from types import SimpleNamespace
from typing import Any

import pymupdf
import pytest
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings

from apps.accounts.models import User
from apps.anonymization.engine import AnonymizationEngine
from apps.cases.events import CaseEventType
from apps.cases.locks import CaseLockConflictError, claim_case_lock
from apps.cases.models import Case, CaseProcedure, CaseStatus
from apps.cases.procedures import get_declared_procedure_types
from apps.pipeline.orchestrator import process_case_pipeline

FAKE_MODEL_LLM1 = "modelo-llm1-teste"
FAKE_MODEL_LLM2 = "modelo-llm2-teste"
SYSTEM_ROLE = "system"

_ANONYMIZED_TEXT = (
    "Relatorio de <PESSOA_1>, 58 anos, com claudicacao intermitente. "
    "Solicitada avaliacao hemodinamica."
)
_PSEUDONYMS: dict[str, dict[str, str]] = {
    "<PESSOA_1>": {"value": "JOSE MARIA DE SOUZA", "entity_type": "PERSON"},
    "<DATA_1>": {"value": "05/03/1972", "entity_type": "DATE_TIME"},
}


class ScriptedLlmClient:
    """Cliente fake com roteiro de respostas compartilhado pelas duas etapas.

    O mesmo fake atende LLM1 e LLM2 (a factory devolve a mesma instância); o
    ``model`` registrado em cada chamada identifica a etapa (LLM1_MODEL vs
    LLM2_MODEL).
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


def _artifact(
    procedure_types: list[str],
    *,
    platelets: float | None = None,
) -> dict[str, object]:
    """Artefato LLM1 schema-válido para os tipos detectados dados (pt-BR)."""
    exames: dict[str, object] | None = None
    if platelets is not None:
        exames = {
            "platelets": {
                "status": "confirmado",
                "value": platelets,
                "unit": "mm3",
                "evidence_spans": [
                    {
                        "field_path": "exames.platelets",
                        "excerpt": "ultimo hemograma com plaquetas reduzidas",
                    }
                ],
            }
        }
    return {
        "pedido": {
            "procedimentos_solicitados": procedure_types,
            "procedimento_nao_catalogado_nome": None,
            "evidence_spans": [
                {
                    "field_path": "pedido.procedimentos_solicitados",
                    "excerpt": "O relatorio solicita os procedimentos listados acima.",
                }
            ],
        },
        "contexto_clinico": ("Paciente <PESSOA_1> com claudicacao intermitente ha tres meses."),
        "linha_do_tempo": [],
        "exames": exames,
        "exames_realizados": [],
        "medicacoes": [],
        "comorbidades": [],
        "contraindicacoes": [],
        "trechos_nao_classificados": [],
    }


def _llm2_response(
    procedure_types: list[str],
    *,
    suggestion: str = "aceitar",
) -> dict[str, object]:
    """Resposta LLM2 schema-válida cobrindo exatamente os tipos dados."""
    return {
        "summary_text": "Sumario clinico em portugues, sem intercorrencias.",
        "procedures": [
            {
                "procedure_type": procedure_type,
                "suggestion": suggestion,
                "motivos": ["sem contraindicoes identificadas"],
                "evidence_spans": [],
            }
            for procedure_type in procedure_types
        ],
    }


@pytest.fixture(autouse=True)
def _seeded_prompts() -> None:
    """Seed idempotente dos 31 prompts (a montagem do caso exige os ativos)."""
    call_command("seed_prompts", stdout=StringIO())


@pytest.fixture
def owner_user() -> User:
    """Dono (criador) dos casos dos testes."""
    return User.objects.create_user(username="dono-orch", password="senha-teste")


def _make_llm_extracting_case(
    *,
    owner: User,
    declared: Sequence[str],
    anonymized_text: str = _ANONYMIZED_TEXT,
    pseudonyms: dict[str, dict[str, str]] | None = None,
) -> Case:
    """Caso em LLM_EXTRACTING com rows declaradas e artefatos de anonimização."""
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


def _make_llm_summarizing_case(
    *,
    owner: User,
    declared: Sequence[str],
    structured: dict[str, object],
    anonymized_text: str = _ANONYMIZED_TEXT,
    pseudonyms: dict[str, dict[str, str]] | None = None,
) -> Case:
    """Caso em LLM_SUMMARIZING (retomada pós-bypass) com artefato LLM1 persistido."""
    case = _make_llm_extracting_case(
        owner=owner,
        declared=declared,
        anonymized_text=anonymized_text,
        pseudonyms=pseudonyms,
    )
    case.structured_data = structured
    case.save(update_fields=["structured_data"])
    case.complete_llm_extraction(user=None, role=SYSTEM_ROLE)
    assert case.status == CaseStatus.LLM_SUMMARIZING
    return case


def _run(case: Case, fake: ScriptedLlmClient) -> None:
    """Executa o orquestrador com o fake injetado e os modelos do teste."""
    with override_settings(
        LLM_CLIENT_FACTORY=lambda: fake,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)


def _run_resume(case: Case, fake: ScriptedLlmClient) -> None:
    """Retomada (LLM_SUMMARIZING) com o fake injetado — sem LLM1."""
    with override_settings(
        LLM_CLIENT_FACTORY=lambda: fake,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)


def _event_types(case: Case) -> list[str]:
    return list(case.events.order_by("id").values_list("event_type", flat=True))


# ── R3/R8: pipeline completo feliz → AWAITING_DOCTOR ───────────────────────


@pytest.mark.django_db
def test_full_pipeline_to_awaiting_doctor(owner_user: User) -> None:
    """R3/R8: caso em LLM_EXTRACTING → pipeline completo → AWAITING_DOCTOR com
    artefatos (structured/policy/summary/suggested) e eventos das etapas."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif", "cat_cardiaco"))
    artifact = _artifact(["art_perif", "cat_cardiaco"])
    fake = ScriptedLlmClient(
        [json.dumps(artifact), json.dumps(_llm2_response(["art_perif", "cat_cardiaco"]))]
    )

    _run(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.manual_review_required is False
    assert case.structured_data == artifact
    assert case.policy_result  # por procedimento
    assert case.summary_text.startswith("Sumario clinico")
    assert case.suggested_action["aggregate"]["suggestion"] == "aceitar"
    assert case.suggested_action["procedures"]["art_perif"]["suggestion"] == "aceitar"
    # Duas chamadas: LLM1 + LLM2 (modelos distintos).
    assert [call_model for call_model, _messages, _schema in fake.calls] == [
        FAKE_MODEL_LLM1,
        FAKE_MODEL_LLM2,
    ]
    # Conjunto declarado preservado nas rows.
    assert get_declared_procedure_types(case) == ("art_perif", "cat_cardiaco")

    events = _event_types(case)
    assert events[-1] == CaseEventType.CASE_LOCK_RELEASED.value
    assert events[-2] == CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value
    # Ordem das etapas entre os eventos do pipeline.
    pipeline_events = [
        event_type
        for event_type in events
        if event_type
        in {
            CaseEventType.CASE_LLM1_COMPLETED.value,
            CaseEventType.CASE_PROCEDURES_DETECTED.value,
            CaseEventType.CASE_STATUS_LLM_SUMMARIZING.value,
            CaseEventType.CASE_POLICY_EVALUATED.value,
            CaseEventType.PRIOR_CASE_LOOKUP.value,
            CaseEventType.CASE_LLM2_COMPLETED.value,
            CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value,
        }
    ]
    assert pipeline_events == [
        CaseEventType.CASE_LLM1_COMPLETED.value,
        CaseEventType.CASE_PROCEDURES_DETECTED.value,
        CaseEventType.CASE_STATUS_LLM_SUMMARIZING.value,  # complete_llm_extraction
        CaseEventType.CASE_STATUS_LLM_SUMMARIZING.value,  # start_llm_summarization
        CaseEventType.CASE_POLICY_EVALUATED.value,
        CaseEventType.PRIOR_CASE_LOOKUP.value,
        CaseEventType.PRIOR_CASE_LOOKUP.value,
        CaseEventType.CASE_LLM2_COMPLETED.value,
        CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value,
    ]


@pytest.mark.django_db
def test_policy_refusal_marks_suggestion(owner_user: User) -> None:
    """R1/R8 via orquestrador: policy recusa (plaquetas baixas) → sugestão final
    recusa com os motivos da policy apesar de o LLM sugerir aceitar."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    artifact = _artifact(["art_perif"], platelets=80_000)
    fake = ScriptedLlmClient([json.dumps(artifact), json.dumps(_llm2_response(["art_perif"]))])

    _run(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.AWAITING_DOCTOR
    suggestion = case.suggested_action["procedures"]["art_perif"]
    assert suggestion["suggestion"] == "recusar"
    assert suggestion["motivos"] == case.policy_result["art_perif"]["refusal_reasons"]
    assert case.policy_result["art_perif"]["recommendation"] == "recomenda_recusar"
    assert case.suggested_action["aggregate"]["suggestion"] == "recusar"


# ── R3/R8: divergência retém sem chamar LLM2 ───────────────────────────────


@pytest.mark.django_db
def test_divergence_retains_no_llm2(owner_user: User) -> None:
    """R3/R8: detecção diverge (tipo não-declarado) → caso permanece em
    LLM_EXTRACTING retido; LLM2 NÃO é chamado (só a chamada LLM1)."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    fake = ScriptedLlmClient([json.dumps(_artifact(["nefrostomia"]))])

    _run(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.manual_review_required is True
    assert case.manual_review_reason == "procedure_divergence"
    assert len(fake.calls) == 1
    assert fake.calls[0][0] == FAKE_MODEL_LLM1
    assert CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value not in _event_types(case)
    # Lock de worker liberado (evento de release na trilha).
    assert CaseEventType.CASE_LOCK_RELEASED.value in _event_types(case)


# ── R3/R8: retomada pós-bypass pula LLM1 ───────────────────────────────────


@pytest.mark.django_db
def test_resume_after_bypass_skips_llm1(owner_user: User) -> None:
    """R3/R8: caso em LLM_SUMMARIZING (pós-bypass) → retomada roda SÓ
    policy/prior/LLM2/complete — LLM1 NÃO re-executada (assert de chamadas) e
    o artefato LLM1 persistido é reaproveitado."""
    declared = ("art_perif", "cat_cardiaco")
    artifact = _artifact(list(declared))
    case = _make_llm_summarizing_case(owner=owner_user, declared=declared, structured=artifact)
    fake = ScriptedLlmClient([json.dumps(_llm2_response(list(declared)))])

    _run_resume(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.AWAITING_DOCTOR
    # Nenhuma chamada com o modelo LLM1.
    assert fake.calls and all(model == FAKE_MODEL_LLM2 for model, _m, _s in fake.calls)
    assert case.structured_data == artifact
    assert case.summary_text
    assert case.suggested_action["procedures"]["art_perif"]["suggestion"] == "aceitar"
    # A retomada não registrou extração (nenhum evento CASE_LLM1_COMPLETED na trilha).
    assert _event_types(case).count(CaseEventType.CASE_LLM1_COMPLETED.value) == 0


# ── R3/R8: falha fecha o caso (fail-closed) ────────────────────────────────


@pytest.mark.django_db
def test_failure_fails_closed(owner_user: User) -> None:
    """R3/R8: LLM2 inválida após o retry → ``LlmPipelineError`` → orquestrador
    (único dono) chama ``fail_processing`` → ``FAILED`` com o motivo na trilha."""
    declared = ("art_perif",)
    case = _make_llm_summarizing_case(
        owner=owner_user, declared=declared, structured=_artifact(list(declared))
    )
    fake = ScriptedLlmClient(["resposta invalida {{", "resposta invalida {{"])

    _run_resume(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.FAILED
    failed = case.events.get(event_type=CaseEventType.CASE_STATUS_FAILED)
    assert failed.payload["reason"] == "llm2_schema"
    # Lock de worker liberado mesmo no caminho de falha.
    assert CaseEventType.CASE_LOCK_RELEASED.value in _event_types(case)


# ── R3/R8: no-op fora dos estados do pipeline ──────────────────────────────


@pytest.mark.django_db
def test_noop_when_awaiting(owner_user: User) -> None:
    """R3/R8: reexecução em AWAITING_DOCTOR → no-op (sem novos eventos, sem
    claim de lock)."""
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    case.structured_data = _artifact(["art_perif"])
    case.save(update_fields=["structured_data"])
    case.complete_llm_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_llm_summarization(user=None, role=SYSTEM_ROLE)
    assert case.status == CaseStatus.AWAITING_DOCTOR
    events_before = case.events.count()

    with override_settings(LLM_CLIENT_FACTORY=lambda: ScriptedLlmClient([])):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.events.count() == events_before


# ── R3/R8: contrato de lock ────────────────────────────────────────────────


@pytest.mark.django_db
def test_respects_lock(owner_user: User) -> None:
    """R3: caso sob lock ativo de outro ator → inline propaga
    ``CaseLockConflictError`` sem efeito (o caso permanece LLM_EXTRACTING)."""
    doctor = User.objects.create_user(username="outro-ator", password="senha-teste")
    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    claim_case_lock(case, user=doctor, context="doctor_decision", role="doctor")
    events_before = case.events.count()

    with override_settings(LLM_CLIENT_FACTORY=lambda: ScriptedLlmClient([])):
        with pytest.raises(CaseLockConflictError):
            process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.events.count() == events_before


# ── R8: full-chain inline (create → … → AWAITING_DOCTOR) ──────────────────
# Cadeia REAL com transações de verdade (transaction=True): create_case_with_documents
# → task pdf inline → on_commit → anonimização inline → entrada em LLM_EXTRACTING
# → on_commit → pipeline inline → AWAITING_DOCTOR. A coordenação transição+release
# no mesmo atomic (desvio autorizado na task de anonimização) garante o claim
# ``worker_llm`` sem conflito em dev single-process.

_MEMORY_STORAGES = {
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"},
}

_CHAIN_RECORD_NUMBER = "33345"
_CHAIN_REPORT_HEADER = "RELATÓRIO DE OCORRÊNCIAS"
_CHAIN_INSTITUTIONAL_SIGNALS = [
    "Central Estadual de Regulação",
    "Secretaria da Saúde do Estado",
    "Governo do Estado da Bahia",
]
_CHAIN_SECTIONS = [
    f"Código: {_CHAIN_RECORD_NUMBER}",
    "Abertura: 01/02/2025",
    "Unid. Origem: Hospital Geral do Estado",
    "Motivo da Solicitação: cateterismo cardíaco diagnóstico",
    "Paciente: MARIA DA SILVA SOUZA",
    "Data de Nascimento: 15/08/1955",
    "Complemento da Solicitação: paciente encaminhado para avaliação hemodinâmica",
    "Resumo Clínico: paciente com dor torácica em investigação, encaminhado para "
    "avaliação hemodinâmica.",
    "Dias em tela: 3",
    "Data Adm. Unid.: 01/02/2025",
]
_CHAIN_PADDING = "Linha de preenchimento para atingir o tamanho mínimo do relatório de regulação."


class _StubAnalyzer:
    """Analyzer fake: devolve zero resultados (só o caminho determinístico)."""

    def analyze(self, **kwargs: object) -> list[SimpleNamespace]:
        del kwargs
        return []


def _chain_report_pdf(name: str = "relatorio-cadeia.pdf") -> SimpleUploadedFile:
    """PDF real de 1 página no padrão SESAB com PII (gate ok e anonimizável)."""
    lines = [_CHAIN_REPORT_HEADER, *_CHAIN_INSTITUTIONAL_SIGNALS, *_CHAIN_SECTIONS]
    while len("\n".join(lines)) < 560:
        lines.append(_CHAIN_PADDING)
    document = pymupdf.open()  # type: ignore[no-untyped-call]
    try:
        document.new_page().insert_text((72, 72), "\n".join(lines))
        data = document.tobytes()  # type: ignore[no-untyped-call]
        return SimpleUploadedFile(name, bytes(data), content_type="application/pdf")
    finally:
        document.close()  # type: ignore[no-untyped-call]


@pytest.mark.django_db(transaction=True)
def test_inline_full_chain_to_awaiting_doctor(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R8: cadeia inline completa (create → pdf → anonimização → LLM1 → LLM2) →
    AWAITING_DOCTOR com artefatos, numa única transação de teste real."""
    from apps.intake.services import create_case_with_documents

    user = User.objects.create_user(username="chain-pipeline", password="senha-teste")
    fake_engine = AnonymizationEngine(analyzer=_StubAnalyzer(), anonymizer=None)
    monkeypatch.setattr("apps.anonymization.services.get_anonymization_engine", lambda: fake_engine)
    fake = ScriptedLlmClient(
        [
            json.dumps(_artifact(["art_perif"])),
            json.dumps(_llm2_response(["art_perif"])),
        ]
    )

    with override_settings(
        INTAKE_RUN_TASKS_INLINE=True,
        ANONYMIZATION_RUN_TASKS_INLINE=True,
        LLM_RUN_TASKS_INLINE=True,
        LLM_CLIENT_FACTORY=lambda: fake,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
        STORAGES=_MEMORY_STORAGES,
    ):
        case = create_case_with_documents(
            user=user,
            role=SYSTEM_ROLE,
            file=_chain_report_pdf(),
            procedure_type="art_perif",
        )

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.anonymized_text != ""
    assert case.structured_data
    assert case.policy_result
    assert case.summary_text
    assert case.suggested_action["procedures"]["art_perif"]["suggestion"] == "aceitar"
    event_types = _event_types(case)
    assert CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value in event_types
    assert CaseEventType.CASE_STATUS_FAILED.value not in event_types
    assert CaseEventType.CASE_LOCK_RELEASED.value in event_types
    # Sem enfileiramento duplicado: apenas um release do lock de cada worker.
    assert event_types.count(CaseEventType.CASE_LOCK_RELEASED.value) == 3
    assert event_types.count(CaseEventType.CASE_LLM2_COMPLETED.value) == 1


@pytest.mark.django_db(transaction=True)
def test_inline_full_chain_divergence_retains(monkeypatch: pytest.MonkeyPatch) -> None:
    """R8: full-chain inline com divergência → caso retido em LLM_EXTRACTING
    (sem LLM2) e sem conflito de lock na cadeia."""
    from apps.intake.services import create_case_with_documents

    user = User.objects.create_user(username="chain-divergence", password="senha-teste")
    fake_engine = AnonymizationEngine(analyzer=_StubAnalyzer(), anonymizer=None)
    monkeypatch.setattr("apps.anonymization.services.get_anonymization_engine", lambda: fake_engine)
    fake = ScriptedLlmClient([json.dumps(_artifact(["nefrostomia"]))])

    with override_settings(
        INTAKE_RUN_TASKS_INLINE=True,
        ANONYMIZATION_RUN_TASKS_INLINE=True,
        LLM_RUN_TASKS_INLINE=True,
        LLM_CLIENT_FACTORY=lambda: fake,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
        STORAGES=_MEMORY_STORAGES,
    ):
        case = create_case_with_documents(
            user=user,
            role=SYSTEM_ROLE,
            file=_chain_report_pdf(),
            procedure_type="art_perif",
        )

    case.refresh_from_db()
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.manual_review_required is True
    assert case.manual_review_reason == "procedure_divergence"
    assert len(fake.calls) == 1
    assert CaseEventType.CASE_STATUS_FAILED.value not in _event_types(case)
    assert CaseEventType.CASE_LLM2_COMPLETED.value not in _event_types(case)


@pytest.mark.django_db
def test_orchestrator_marked_case_nao_catalogado_reaches_awaiting_doctor(
    owner_user: User,
) -> None:
    """Slice 001 (guarda-completude-sem-recomendacao): caso marcado com nao_catalogado
    chega a AWAITING_DOCTOR sem falha procedure_review_incomplete."""
    from django.core.files.base import ContentFile

    from apps.cases.models import ActorType, CaseDocument, CaseEvent

    case = _make_llm_extracting_case(owner=owner_user, declared=("nao_catalogado",))
    case.declared_group = "radiointervencao"
    case.extracted_text = "Texto extraido do relatorio sintetico."
    case.save(update_fields=["declared_group", "extracted_text"])

    with override_settings(STORAGES=_MEMORY_STORAGES):
        document = CaseDocument(
            case=case,
            position=1,
            original_filename="relatorio.pdf",
            content_type="application/pdf",
            size_bytes=20,
            uploaded_by=owner_user,
        )
        document.file.save("relatorio.pdf", ContentFile(b"%PDF-1.4 relatorio"), save=False)
        document.save()

        CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_PROCEDURE_REVIEW_ENABLED,
            actor_type=ActorType.SYSTEM,
            actor=None,
            actor_role=SYSTEM_ROLE,
            payload={"version": 1},
        )

        artifact = _artifact(["nao_catalogado"])
        pedido = artifact["pedido"]
        assert isinstance(pedido, dict)
        pedido["procedimento_nao_catalogado_nome"] = "Biópsia hepática guiada"

        fake = ScriptedLlmClient(
            [
                json.dumps(artifact),
                json.dumps(_llm2_response(["nao_catalogado"], suggestion="sem_recomendacao")),
            ]
        )

        _run(case, fake)
    case.refresh_from_db()

    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.policy_result["nao_catalogado"]["recommendation"] == "sem_recomendacao"
    assert case.suggested_action["procedures"]["nao_catalogado"]["suggestion"] == "sem_recomendacao"
    assert case.suggested_action["aggregate"]["suggestion"] == "sem_recomendacao"
    events = _event_types(case)
    assert CaseEventType.CASE_POLICY_EVALUATED.value in events
    assert CaseEventType.CASE_LLM2_COMPLETED.value in events
    assert CaseEventType.CASE_STATUS_AWAITING_DOCTOR.value in events
    assert CaseEventType.CASE_STATUS_FAILED.value not in events


def _make_grouped_extracting_case(
    *,
    owner: User,
    declared_group: str,
) -> Case:
    from django.core.files.base import ContentFile

    from apps.cases.models import ActorType, CaseDocument, CaseEvent
    from apps.cases.procedure_review import PROCEDURE_REVIEW_VERSION

    case = Case.objects.create(
        created_by=owner,
        declared_group=declared_group,
        extracted_text="Texto extraido do relatorio sintetico.",
        anonymized_text=_ANONYMIZED_TEXT,
        pseudonym_map=dict(_PSEUDONYMS),
    )
    document = CaseDocument(
        case=case,
        position=1,
        original_filename="relatorio.pdf",
        content_type="application/pdf",
        size_bytes=20,
        uploaded_by=owner,
    )
    document.file.save("relatorio.pdf", ContentFile(b"%PDF-1.4 relatorio"), save=False)
    document.save()
    case.start_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_pdf_extraction(user=None, role=SYSTEM_ROLE)
    case.complete_anonymization(user=None, role=SYSTEM_ROLE)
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
def test_orchestrator_grouped_post_confirmation_sem_recomendacao(owner_user: User) -> None:
    """Slice 002 (R1/R2): confirmação mantida sem exame do grupo -> Sem recomendação em AWAITING_DOCTOR."""
    from apps.cases.models import ActorType, CaseEvent, CaseProcedure, DetectionStatus
    from apps.cases.procedure_review import (
        PROCEDURE_REVIEW_VERSION,
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )

    nir_user = User.objects.create_user(username="nir-orch-sem", password="x")
    with override_settings(STORAGES=_MEMORY_STORAGES):
        case = _make_grouped_extracting_case(owner=owner_user, declared_group="neurointervencao")
        review = CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
            actor_type=ActorType.SYSTEM,
            actor=None,
            actor_role=SYSTEM_ROLE,
            payload={
                "declared_group": "neurointervencao",
                "classification": {"nao_catalogado": "missing_declaration"},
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
                "previous_declared_group": "neurointervencao",
                "confirmed_group": "neurointervencao",
                "selection_changed": False,
                "justification": "Mantido grupo neurológico.",
                "source_fingerprint": source_fingerprint_for_case(case),
                "anonymized_text_digest": anonymized_text_digest_for_case(case),
                "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
            },
        )
        artifact = _artifact(["nao_catalogado"])
        pedido = artifact["pedido"]
        assert isinstance(pedido, dict)
        pedido["procedimento_nao_catalogado_nome"] = "Embolização de MAV"
        fake = ScriptedLlmClient(
            [
                json.dumps(artifact),
                json.dumps(_llm2_response(["nao_catalogado"], suggestion="sem_recomendacao")),
            ]
        )
        _run(case, fake)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.declared_group == "neurointervencao"
    row = CaseProcedure.objects.get(
        case=case, procedure_type="nao_catalogado", declared_by_nir=True
    )
    assert row.custom_label == "Embolização de MAV"
    assert row.detection_status == DetectionStatus.DETECTED
    assert case.suggested_action["aggregate"]["suggestion"] == "sem_recomendacao"

    sem_event = CaseEvent.objects.get(
        case=case, event_type=CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO
    )
    assert sem_event.payload == {
        "declared_group": "neurointervencao",
        "trigger": "confirmed",
        "detected": ["nao_catalogado"],
        "confirmation_event_id": conf.pk,
    }
    applied = CaseEvent.objects.get(
        case=case, event_type=CaseEventType.CASE_PROCEDURE_REVIEW_APPLIED
    )
    assert applied.payload["outcome"] == "sem_recomendacao"
    assert applied.payload["confirmed_group"] == "neurointervencao"
    assert applied.payload["effective_procedures"] == ["nao_catalogado"]


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("detected", "uncataloged_name", "expected_status", "expected_effective", "expected_label"),
    [
        (["dren_biliar", "cat_cardiaco"], "", CaseStatus.AWAITING_DOCTOR, ("dren_biliar",), ""),
        (
            ["dren_biliar", "nao_catalogado", "cat_cardiaco"],
            "Biópsia renal",
            CaseStatus.AWAITING_DOCTOR,
            ("dren_biliar", "nao_catalogado"),
            "Biópsia renal",
        ),
        (
            ["nao_catalogado"],
            "Biópsia hepática",
            CaseStatus.AWAITING_DOCTOR,
            ("nao_catalogado",),
            "Biópsia hepática",
        ),
        (
            [],
            "",
            CaseStatus.AWAITING_DOCTOR,
            ("nao_catalogado",),
            "Radiointervenção",
        ),
        (["cat_cardiaco"], "", CaseStatus.LLM_EXTRACTING, (), ""),
    ],
)
def test_orchestrator_radiointervencao_entry_journeys(
    owner_user: User,
    detected: list[str],
    uncataloged_name: str,
    expected_status: CaseStatus,
    expected_effective: tuple[str, ...],
    expected_label: str,
) -> None:
    """Slice 002 (R1): entradas de radiointervencao seguem a tabela D1 e nunca mudam declared_group."""
    from apps.cases.models import CaseEvent, CaseProcedure

    with override_settings(STORAGES=_MEMORY_STORAGES):
        case = _make_grouped_extracting_case(owner=owner_user, declared_group="radiointervencao")
        artifact = _artifact(detected)
        if uncataloged_name:
            pedido = artifact["pedido"]
            assert isinstance(pedido, dict)
            pedido["procedimento_nao_catalogado_nome"] = uncataloged_name
        responses = [json.dumps(artifact)]
        if expected_status == CaseStatus.AWAITING_DOCTOR:
            llm2_items = [
                {
                    "procedure_type": p,
                    "suggestion": "sem_recomendacao" if p == "nao_catalogado" else "aceitar",
                    "motivos": ["Criterio ok."] if p != "nao_catalogado" else [],
                    "evidence_spans": [],
                }
                for p in expected_effective
            ]
            responses.append(
                json.dumps(
                    {
                        "summary_text": "Sumario clinico para <PESSOA_1>.",
                        "procedures": llm2_items,
                    }
                )
            )
        fake = ScriptedLlmClient(responses)
        _run(case, fake)

    case.refresh_from_db()
    assert case.status == expected_status
    assert case.declared_group == "radiointervencao"
    if expected_status == CaseStatus.LLM_EXTRACTING:
        assert case.manual_review_required is True
        assert case.manual_review_reason == "procedure_divergence"
    else:
        assert case.manual_review_required is False
        declared_rows = tuple(
            CaseProcedure.objects.filter(case=case, declared_by_nir=True)
            .order_by("procedure_type")
            .values_list("procedure_type", flat=True)
        )
        assert set(declared_rows) == set(expected_effective)
        if expected_label:
            uncat = CaseProcedure.objects.get(case=case, procedure_type="nao_catalogado")
            assert uncat.custom_label == expected_label
        if expected_effective == ("nao_catalogado",):
            sem_event = CaseEvent.objects.get(
                case=case, event_type=CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO
            )
            assert sem_event.payload["trigger"] == "entry_catch_all"
            assert sem_event.payload["declared_group"] == "radiointervencao"


@pytest.mark.django_db
def test_orchestrator_grouped_post_confirmation_mixed_records_ignored_procedures(
    owner_user: User,
) -> None:
    """Slice 002 (R1): pós-confirmação com detecção dentro+fora grava ignored_procedures."""
    from apps.cases.models import ActorType, CaseEvent
    from apps.cases.procedure_review import (
        PROCEDURE_REVIEW_VERSION,
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )

    nir_user = User.objects.create_user(username="nir-orch-mix", password="x")
    with override_settings(STORAGES=_MEMORY_STORAGES):
        case = _make_grouped_extracting_case(owner=owner_user, declared_group="cardiologia")
        review = CaseEvent.objects.create(
            case=case,
            event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
            actor_type=ActorType.SYSTEM,
            actor=None,
            actor_role=SYSTEM_ROLE,
            payload={
                "declared_group": "cardiologia",
                "classification": {"art_perif": "missing_declaration"},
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
                "previous_declared_group": "cardiologia",
                "confirmed_group": "cardiologia",
                "selection_changed": False,
                "justification": "Mantido cardiologia.",
                "source_fingerprint": source_fingerprint_for_case(case),
                "anonymized_text_digest": anonymized_text_digest_for_case(case),
                "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
            },
        )
        fake = ScriptedLlmClient(
            [
                json.dumps(_artifact(["cat_cardiaco", "art_perif"])),
                json.dumps(_llm2_response(["cat_cardiaco"])),
            ]
        )
        _run(case, fake)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.declared_group == "cardiologia"
    applied = CaseEvent.objects.get(
        case=case, event_type=CaseEventType.CASE_PROCEDURE_REVIEW_APPLIED
    )
    assert applied.payload["outcome"] == "recommend"
    assert applied.payload["confirmed_group"] == "cardiologia"
    assert applied.payload["effective_procedures"] == ["cat_cardiaco"]
    assert applied.payload["ignored_procedures"] == ["art_perif"]


# ── Slice 002 (gemini-flex-resilience, R4–R6): Flex retry & fallback ────────


class _FlexSpyClient:
    """Cliente fake que suporta ``with_overrides`` e roteiro de respostas/exceções."""

    def __init__(
        self,
        outcomes: list[Any],
        *,
        service_tier: str = "flex",
        timeout_seconds: int = 420,
        log_sink: list[tuple[str, str, int]] | None = None,
        on_complete: Any = None,
    ) -> None:
        self.outcomes = outcomes
        self.service_tier = service_tier
        self.timeout_seconds = timeout_seconds
        self.log_sink = log_sink if log_sink is not None else []
        self.on_complete = on_complete

    def with_overrides(
        self,
        *,
        service_tier: str | None = None,
        timeout_seconds: int | None = None,
    ) -> _FlexSpyClient:
        return _FlexSpyClient(
            self.outcomes,
            service_tier=self.service_tier if service_tier is None else service_tier,
            timeout_seconds=self.timeout_seconds if timeout_seconds is None else timeout_seconds,
            log_sink=self.log_sink,
            on_complete=self.on_complete,
        )

    def complete(
        self,
        model: str,
        messages: Sequence[dict[str, str]],
        *,
        json_schema: dict[str, Any] | None = None,
    ) -> str:
        self.log_sink.append((model, self.service_tier, self.timeout_seconds))
        if self.on_complete is not None:
            self.on_complete()
        if not self.outcomes:
            raise AssertionError("cliente fake sem respostas agendadas")
        outcome = self.outcomes.pop(0)
        if isinstance(outcome, BaseException):
            raise outcome
        return str(outcome)


@pytest.mark.django_db
def test_schedule_flex_retry_creates_deduped_once_schedule_and_handles_race(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R4: ``schedule_flex_retry`` cria ``Schedule.ONCE`` no cluster ``llm``
    com nome deduplicado ``llm-flex-retry:{case_id}`` e trata ``IntegrityError``."""
    import ast

    from django.db import IntegrityError
    from django.utils import timezone
    from django_q.models import Schedule

    from apps.pipeline.tasks import schedule_flex_retry

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))

    assert schedule_flex_retry(case.case_id, 60) is True
    # Chamada duplicada deduplica sem erro e mantém 1 único Schedule.
    assert schedule_flex_retry(case.case_id, 120) is True

    schedules = list(Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}"))
    assert len(schedules) == 1
    sched = schedules[0]
    assert sched.schedule_type == Schedule.ONCE
    assert sched.cluster == "llm"
    assert sched.func == "apps.pipeline.orchestrator.process_case_pipeline"
    parsed_args = ast.literal_eval(sched.args or "")
    assert parsed_args == (str(case.case_id),)
    delta = (sched.next_run - timezone.now()).total_seconds()
    assert 30 <= delta <= 90

    # Corrida simulada (IntegrityError vindo de django_q.tasks.schedule).
    Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").delete()

    def _raise_integrity(*_args: Any, **_kwargs: Any) -> Any:
        raise IntegrityError("race simulada")

    monkeypatch.setattr("django_q.tasks.schedule", _raise_integrity)
    assert schedule_flex_retry(case.case_id, 60) is True


@pytest.mark.django_db
def test_flex_transient_503_in_llm1_schedules_retry_and_releases_lease(
    owner_user: User,
) -> None:
    """R5: ``503`` em ``LLM1`` dentro do SLA agenda ``Schedule.ONCE``, grava
    ``CASE_LLM_RETRY_SCHEDULED``, preserva ``LLM_EXTRACTING`` e libera lease."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    spy = _FlexSpyClient(
        [
            LlmError("other", "503 Service Unavailable", transient=True, status_code=503),
        ]
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        GEMINI_FLEX_TIMEOUT_SECONDS=420,
        GEMINI_FLEX_SLA_SECONDS=900,
        GEMINI_STANDARD_TIMEOUT_SECONDS=120,
        GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.LLM_EXTRACTING
    assert case.lock_token is None
    assert case.locked_until is None
    flex_meta = case.llm_execution_metadata["flex_retry"]
    assert flex_meta["attempts"] == 1
    assert flex_meta["standard_attempts"] == 0
    assert flex_meta["fallback_active"] is False
    assert flex_meta["completed"] is False
    assert Schedule.objects.filter(
        name=f"llm-flex-retry:{case.case_id}",
        cluster="llm",
        schedule_type=Schedule.ONCE,
    ).exists()
    events = _event_types(case)
    assert CaseEventType.CASE_LLM_RETRY_SCHEDULED.value in events
    assert CaseEventType.CASE_LOCK_RELEASED.value in events
    assert CaseEventType.CASE_STATUS_FAILED.value not in events


@pytest.mark.django_db
def test_flex_transient_503_in_llm2_reuses_checkpoint_without_recalling_llm1(
    owner_user: User,
) -> None:
    """R5: ``503`` em ``LLM2`` agenda retry em ``LLM_SUMMARIZING``; reexecução
    reaproveita checkpoint sem rechamar ``LLM1`` e renova lease entre etapas."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    spy = _FlexSpyClient(
        [
            json.dumps(_artifact(["art_perif"])),
            LlmError("other", "503 Service Unavailable", transient=True, status_code=503),
            json.dumps(_llm2_response(["art_perif"])),
        ]
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        GEMINI_FLEX_TIMEOUT_SECONDS=420,
        GEMINI_FLEX_SLA_SECONDS=900,
        GEMINI_STANDARD_TIMEOUT_SECONDS=120,
        GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        # 1ª passagem: LLM1 ok, lease renovada, LLM2 falha 503 → agenda retry
        process_case_pipeline(case.case_id)
        case.refresh_from_db()
        assert case.status == CaseStatus.LLM_SUMMARIZING
        assert case.lock_token is None
        assert CaseEventType.CASE_LOCK_RENEWED.value in _event_types(case)
        assert Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()

        # Simula scheduler consumindo ONCE e disparando retomada em LLM_SUMMARIZING
        Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").delete()
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert [model for model, _tier, _timeout in spy.log_sink] == [
        FAKE_MODEL_LLM1,
        FAKE_MODEL_LLM2,
        FAKE_MODEL_LLM2,
    ]
    assert case.llm_execution_metadata["llm1"]["service_tier"] == "flex"
    assert case.llm_execution_metadata["llm2"]["service_tier"] == "flex"
    assert case.llm_execution_metadata["flex_retry"]["completed"] is True


@pytest.mark.django_db
def test_flex_sla_exceeded_promotes_immediately_to_standard_on_same_pass(
    owner_user: User,
) -> None:
    """R5: SLA excedido ao falhar promove para ``standard`` na mesma passagem
    (sem retry Flex), grava ``CASE_LLM_FALLBACK_STANDARD`` e ``flex_fallback_used=True``."""
    from datetime import timedelta

    from django.utils import timezone
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    # started_at há 860s (SLA=900s) → elapsed + 60 >= 900 → promoção imediata
    case.llm_execution_metadata = {
        "flex_retry": {
            "started_at": (timezone.now() - timedelta(seconds=860)).isoformat(),
            "attempts": 0,
            "standard_attempts": 0,
            "fallback_active": False,
            "completed": False,
        }
    }
    case.save(update_fields=["llm_execution_metadata"])
    spy = _FlexSpyClient(
        [
            LlmError("other", "503 Service Unavailable", transient=True, status_code=503),
            json.dumps(_artifact(["art_perif"])),
            json.dumps(_llm2_response(["art_perif"])),
        ]
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        GEMINI_FLEX_TIMEOUT_SECONDS=420,
        GEMINI_FLEX_SLA_SECONDS=900,
        GEMINI_STANDARD_TIMEOUT_SECONDS=120,
        GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert not Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()
    assert spy.log_sink == [
        (FAKE_MODEL_LLM1, "flex", 39),
        (FAKE_MODEL_LLM1, "standard", 120),
        (FAKE_MODEL_LLM2, "standard", 120),
    ] or (
        spy.log_sink[0][1] == "flex"
        and spy.log_sink[1] == (FAKE_MODEL_LLM1, "standard", 120)
        and spy.log_sink[2] == (FAKE_MODEL_LLM2, "standard", 120)
    )
    assert case.llm_execution_metadata["flex_fallback_used"] is True
    assert case.llm_execution_metadata["llm1"]["service_tier"] == "standard"
    assert case.llm_execution_metadata["llm2"]["service_tier"] == "standard"
    assert case.llm_execution_metadata["flex_retry"]["completed"] is True
    assert _event_types(case).count(CaseEventType.CASE_LLM_FALLBACK_STANDARD.value) == 1


@pytest.mark.django_db
def test_flex_post_fallback_allows_exactly_one_short_standard_retry_then_fails(
    owner_user: User,
) -> None:
    """R5: após fallback para ``standard``, 1ª falha agenda 1 retry curto (30s)
    e 2ª falha transita imediatamente para ``FAILED``."""
    from datetime import timedelta

    from django.utils import timezone
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    case.llm_execution_metadata = {
        "flex_retry": {
            "started_at": (timezone.now() - timedelta(seconds=950)).isoformat(),
            "attempts": 2,
            "standard_attempts": 0,
            "fallback_active": True,
            "completed": False,
        }
    }
    case.save(update_fields=["llm_execution_metadata"])
    spy = _FlexSpyClient(
        [
            LlmError("timeout", "timeout em standard", transient=True),
            LlmError("other", "503 novamente", transient=True, status_code=503),
        ]
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        GEMINI_FLEX_TIMEOUT_SECONDS=420,
        GEMINI_FLEX_SLA_SECONDS=900,
        GEMINI_STANDARD_TIMEOUT_SECONDS=120,
        GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        # 1ª falha em standard → 1 retry curto de 30s
        process_case_pipeline(case.case_id)
        case.refresh_from_db()
        assert case.status == CaseStatus.LLM_EXTRACTING
        assert case.llm_execution_metadata["flex_retry"]["standard_attempts"] == 1
        sched = Schedule.objects.get(name=f"llm-flex-retry:{case.case_id}")
        delta = (sched.next_run - timezone.now()).total_seconds()
        assert 10 <= delta <= 45

        # 2ª falha em standard → FAILED imediato
        sched.delete()
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.FAILED
    assert case.lock_token is None


@pytest.mark.django_db
def test_flex_respects_cleaned_on_transient_error(owner_user: User) -> None:
    """R5: se o caso for encerrado em ``CLEANED`` durante chamada Flex que falha
    com 503, não agenda retry nem altera estado."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))

    def _close_in_flight() -> None:
        case.refresh_from_db()
        case.administratively_close(
            user=owner_user,
            role="admin",
            reason_code="other",
            reason_text="encerrado durante chamada flex",
            lock_snapshot={"had_lock": False},
        )

    spy = _FlexSpyClient(
        [LlmError("other", "503", transient=True, status_code=503)],
        on_complete=_close_in_flight,
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.CLEANED
    assert not Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()
    assert CaseEventType.CASE_LLM_RETRY_SCHEDULED.value not in _event_types(case)


@pytest.mark.django_db
def test_flex_permanent_400_fails_immediately_without_retry(owner_user: User) -> None:
    """R6: erro permanente (``transient=False``, ex. 400) em Flex falha imediato."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    spy = _FlexSpyClient(
        [LlmError("other", "Erro da API Gemini (status=400).", transient=False, status_code=400)]
    )

    with override_settings(
        LLM_PROVIDER="gemini",
        GEMINI_SERVICE_TIER="flex",
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.FAILED
    assert not Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()
    assert CaseEventType.CASE_LLM_RETRY_SCHEDULED.value not in _event_types(case)
    assert CaseEventType.CASE_LLM_FALLBACK_STANDARD.value not in _event_types(case)


@pytest.mark.django_db
@pytest.mark.parametrize(
    ("provider", "service_tier"),
    [
        ("openrouter", ""),
        ("gemini", ""),
        ("gemini", "standard"),
    ],
)
def test_non_flex_mode_503_fails_immediately_legacy_behavior(
    owner_user: User,
    provider: str,
    service_tier: str,
) -> None:
    """R6: fora do modo Flex, erro transitório 503 mantém falha imediata para ``FAILED``."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    case = _make_llm_extracting_case(owner=owner_user, declared=("art_perif",))
    spy = _FlexSpyClient(
        [LlmError("other", "503", transient=True, status_code=503)],
        service_tier=service_tier or "standard",
    )

    with override_settings(
        LLM_PROVIDER=provider,
        GEMINI_SERVICE_TIER=service_tier,
        LLM_CLIENT_FACTORY=lambda: spy,
        LLM1_MODEL=FAKE_MODEL_LLM1,
        LLM2_MODEL=FAKE_MODEL_LLM2,
    ):
        process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.FAILED
    assert not Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()
    assert CaseEventType.CASE_LLM_RETRY_SCHEDULED.value not in _event_types(case)


def _make_confirmed_grouped_case(
    *,
    owner: User,
    nir: User,
    declared_group: str = "cardiologia",
) -> Case:
    from apps.cases.models import ActorType, CaseEvent
    from apps.cases.procedure_review import (
        PROCEDURE_REVIEW_VERSION,
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )

    case = _make_grouped_extracting_case(owner=owner, declared_group=declared_group)
    review = CaseEvent.objects.create(
        case=case,
        event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
        actor_type=ActorType.SYSTEM,
        actor=None,
        actor_role=SYSTEM_ROLE,
        payload={
            "declared_group": declared_group,
            "classification": {"art_perif": "missing_declaration"},
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        },
    )
    CaseEvent.objects.create(
        case=case,
        event_type=CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED,
        actor_type=ActorType.USER,
        actor=nir,
        actor_role="nir",
        payload={
            "version": PROCEDURE_REVIEW_VERSION,
            "review_event_id": review.pk,
            "previous_declared_group": declared_group,
            "confirmed_group": declared_group,
            "selection_changed": False,
            "justification": "Mantido grupo confirmado.",
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        },
    )
    return case


def _supersede_confirmation(case: Case, *, declared_group: str = "cardiologia") -> None:
    from apps.cases.models import ActorType, CaseEvent
    from apps.cases.procedure_review import (
        anonymized_text_digest_for_case,
        pseudonym_map_digest_for_case,
        source_fingerprint_for_case,
    )

    CaseEvent.objects.create(
        case_id=case.case_id,
        event_type=CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE,
        actor_type=ActorType.SYSTEM,
        actor=None,
        actor_role=SYSTEM_ROLE,
        payload={
            "declared_group": declared_group,
            "classification": {"cat_cardiaco": "not_detected"},
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        },
    )


@pytest.mark.django_db
def test_flex_hd001_transient_503_schedules_retry_and_resumes_with_lease_renewal(
    owner_user: User,
) -> None:
    """HD-001 em Flex: ``503`` na re-extração agenda retry e libera lease;
    retomada conclui e renova lease entre etapas."""
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    nir = User.objects.create_user(username="nir-flex-hd001-retry", password="x")
    with override_settings(STORAGES=_MEMORY_STORAGES):
        case = _make_confirmed_grouped_case(owner=owner_user, nir=nir)
        log_sink: list[tuple[str, str, int]] = []

        def _on_call() -> None:
            if len(log_sink) == 2:
                # Durante a LLM2 inicial, a revisão confirmada é superada (HD-001).
                _supersede_confirmation(case)

        spy = _FlexSpyClient(
            [
                json.dumps(_artifact(["cat_cardiaco", "art_perif"])),  # LLM1 confirmada
                json.dumps(_llm2_response(["cat_cardiaco"])),  # LLM2 descartada (HD-001)
                LlmError("other", "503 Service Unavailable", transient=True, status_code=503),
                json.dumps(_artifact(["cat_cardiaco"])),  # retomada em LLM_EXTRACTING
                json.dumps(_llm2_response(["cat_cardiaco"])),  # LLM2 final
            ],
            log_sink=log_sink,
            on_complete=_on_call,
        )

        with override_settings(
            LLM_PROVIDER="gemini",
            GEMINI_SERVICE_TIER="flex",
            GEMINI_FLEX_TIMEOUT_SECONDS=420,
            GEMINI_FLEX_SLA_SECONDS=900,
            GEMINI_STANDARD_TIMEOUT_SECONDS=120,
            GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
            LLM_CLIENT_FACTORY=lambda: spy,
            LLM1_MODEL=FAKE_MODEL_LLM1,
            LLM2_MODEL=FAKE_MODEL_LLM2,
        ):
            process_case_pipeline(case.case_id)
            case.refresh_from_db()
            assert case.status == CaseStatus.LLM_EXTRACTING
            assert case.lock_token is None
            assert case.llm_execution_metadata["flex_retry"]["attempts"] == 1
            assert case.llm_execution_metadata["flex_retry"]["completed"] is False
            assert Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()

            Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").delete()
            process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert case.llm_execution_metadata["flex_retry"]["completed"] is True
    assert [model for model, _tier, _timeout in log_sink] == [
        FAKE_MODEL_LLM1,
        FAKE_MODEL_LLM2,
        FAKE_MODEL_LLM1,
        FAKE_MODEL_LLM1,
        FAKE_MODEL_LLM2,
    ]
    assert _event_types(case).count(CaseEventType.CASE_LOCK_RENEWED.value) == 2


@pytest.mark.django_db
def test_flex_hd001_reevaluates_sla_before_llm1_falls_back_to_standard_and_renews_lease(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """HD-001 em Flex reavalia SLA antes de ``LLM1``, promove a ``standard`` no ``503``
    para rodar imediatamente na Passagem 1 e renova lease após ``complete_llm_extraction``."""
    from datetime import timedelta

    from django.utils import timezone
    from django_q.models import Schedule

    from apps.pipeline.llm import LlmError

    nir = User.objects.create_user(username="nir-flex-hd001-fb", password="x")
    base_now = timezone.now()
    clock = {"now": base_now}
    monkeypatch.setattr("apps.pipeline.orchestrator.timezone.now", lambda: clock["now"])

    with override_settings(STORAGES=_MEMORY_STORAGES):
        case = _make_confirmed_grouped_case(owner=owner_user, nir=nir)
        case.llm_execution_metadata = {
            "flex_retry": {
                "started_at": (base_now - timedelta(seconds=800)).isoformat(),
                "attempts": 0,
                "standard_attempts": 0,
                "fallback_active": False,
                "completed": False,
            }
        }
        case.save(update_fields=["llm_execution_metadata"])
        log_sink: list[tuple[str, str, int]] = []

        def _on_call() -> None:
            if len(log_sink) == 2:
                _supersede_confirmation(case)
                # Simula 60s gastos em LLM2: remaining_sla cai de 100s para 40s.
                clock["now"] = base_now + timedelta(seconds=60)

        spy = _FlexSpyClient(
            [
                json.dumps(_artifact(["cat_cardiaco", "art_perif"])),  # LLM1 inicial (flex 100s)
                json.dumps(_llm2_response(["cat_cardiaco"])),  # LLM2 descartada (HD-001)
                LlmError("other", "503 Service Unavailable", transient=True, status_code=503),
                json.dumps(_artifact(["cat_cardiaco"])),  # Passagem 1 LLM1 em standard
                json.dumps(_llm2_response(["cat_cardiaco"])),  # Passagem 1 LLM2 em standard
            ],
            log_sink=log_sink,
            on_complete=_on_call,
        )

        with override_settings(
            LLM_PROVIDER="gemini",
            GEMINI_SERVICE_TIER="flex",
            GEMINI_FLEX_TIMEOUT_SECONDS=420,
            GEMINI_FLEX_SLA_SECONDS=900,
            GEMINI_STANDARD_TIMEOUT_SECONDS=120,
            GEMINI_FLEX_FALLBACK_TO_STANDARD=True,
            LLM_CLIENT_FACTORY=lambda: spy,
            LLM1_MODEL=FAKE_MODEL_LLM1,
            LLM2_MODEL=FAKE_MODEL_LLM2,
        ):
            process_case_pipeline(case.case_id)

    case.refresh_from_db()
    assert case.status == CaseStatus.AWAITING_DOCTOR
    assert not Schedule.objects.filter(name=f"llm-flex-retry:{case.case_id}").exists()
    # A 3ª chamada (HD-001 LLM1) reavaliou o SLA para 40s, diferente de LLM2 (100s).
    assert log_sink[1] == (FAKE_MODEL_LLM2, "flex", 100)
    assert log_sink[2] == (FAKE_MODEL_LLM1, "flex", 40)
    assert log_sink[3] == (FAKE_MODEL_LLM1, "standard", 120)
    assert log_sink[4] == (FAKE_MODEL_LLM2, "standard", 120)
    assert case.llm_execution_metadata["flex_fallback_used"] is True
    assert case.llm_execution_metadata["flex_retry"]["completed"] is True
    assert _event_types(case).count(CaseEventType.CASE_LOCK_RENEWED.value) == 2
    assert _event_types(case).count(CaseEventType.CASE_LLM_FALLBACK_STANDARD.value) == 1


@pytest.mark.django_db
def test_flex_hd001_success_in_same_pass_renews_lease_and_retain_marks_completed(
    owner_user: User,
) -> None:
    """HD-001 em Flex: sucesso renova lease após ``complete_llm_extraction``, e
    ``outcome='retain'`` marca ``flex_retry.completed=True``."""
    nir = User.objects.create_user(username="nir-flex-hd001-ret", password="x")
    with override_settings(STORAGES=_MEMORY_STORAGES):
        # Parte A: sucesso direto na reconciliação HD-001 (renova lease para o 2º LLM2)
        case_ok = _make_confirmed_grouped_case(owner=owner_user, nir=nir)
        log_ok: list[tuple[str, str, int]] = []
        spy_ok = _FlexSpyClient(
            [
                json.dumps(_artifact(["cat_cardiaco", "art_perif"])),
                json.dumps(_llm2_response(["cat_cardiaco"])),
                json.dumps(_artifact(["cat_cardiaco"])),
                json.dumps(_llm2_response(["cat_cardiaco"])),
            ],
            log_sink=log_ok,
            on_complete=lambda: _supersede_confirmation(case_ok) if len(log_ok) == 2 else None,
        )
        with override_settings(
            LLM_PROVIDER="gemini",
            GEMINI_SERVICE_TIER="flex",
            LLM_CLIENT_FACTORY=lambda: spy_ok,
            LLM1_MODEL=FAKE_MODEL_LLM1,
            LLM2_MODEL=FAKE_MODEL_LLM2,
        ):
            process_case_pipeline(case_ok.case_id)
        case_ok.refresh_from_db()
        assert case_ok.status == CaseStatus.AWAITING_DOCTOR
        assert _event_types(case_ok).count(CaseEventType.CASE_LOCK_RENEWED.value) == 2

        # Parte B: HD-001 resulta em divergência (outcome='retain') → completed=True
        case_ret = _make_confirmed_grouped_case(owner=owner_user, nir=nir)
        log_ret: list[tuple[str, str, int]] = []
        spy_ret = _FlexSpyClient(
            [
                json.dumps(_artifact(["cat_cardiaco", "art_perif"])),
                json.dumps(_llm2_response(["cat_cardiaco"])),
                json.dumps(_artifact(["nefrostomia"])),
            ],
            log_sink=log_ret,
            on_complete=lambda: _supersede_confirmation(case_ret) if len(log_ret) == 2 else None,
        )
        with override_settings(
            LLM_PROVIDER="gemini",
            GEMINI_SERVICE_TIER="flex",
            LLM_CLIENT_FACTORY=lambda: spy_ret,
            LLM1_MODEL=FAKE_MODEL_LLM1,
            LLM2_MODEL=FAKE_MODEL_LLM2,
        ):
            process_case_pipeline(case_ret.case_id)
        case_ret.refresh_from_db()
        assert case_ret.status == CaseStatus.LLM_EXTRACTING
        assert case_ret.manual_review_required is True
        assert case_ret.llm_execution_metadata["flex_retry"]["completed"] is True

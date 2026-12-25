"""Testes para ``recover_stale_llm_cases`` e comando operacional (slice 003, R1–R3)."""

from __future__ import annotations

import uuid
from datetime import datetime, timedelta
from io import StringIO
from unittest.mock import MagicMock

import pytest
from django.core.management import call_command
from django.test import override_settings
from django.utils import timezone

from apps.accounts.models import User
from apps.cases.models import Case, CaseStatus
from apps.pipeline.tasks import (
    schedule_flex_retry,
    schedule_procedure_review_recovery,
)


@pytest.fixture
def owner_user() -> User:
    """Usuário criador dos casos de teste."""
    return User.objects.create_user(username="dono-recovery", password="senha-teste")


def _create_case(
    *,
    owner: User,
    status: str,
    updated_at: datetime,
    manual_review_required: bool = False,
    locked_until: datetime | None = None,
    patient_name: str = "",
    agency_record_number: str = "",
    extracted_text: str = "",
) -> Case:
    case = Case.objects.create(
        created_by=owner,
        manual_review_required=manual_review_required,
        locked_until=locked_until,
        patient_name=patient_name,
        agency_record_number=agency_record_number,
        extracted_text=extracted_text,
    )
    Case.objects.filter(pk=case.pk).update(status=status, updated_at=updated_at)
    case.refresh_from_db()
    return case


@pytest.mark.django_db
def test_recover_stale_llm_cases_requeues_eligible_extracting_and_summarizing(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1: re-enfileira apenas casos presos em LLM_EXTRACTING e LLM_SUMMARIZING."""
    from apps.pipeline import tasks as pipeline_tasks
    from apps.pipeline.tasks import recover_stale_llm_cases

    now = timezone.now()
    stale_time = now - timedelta(seconds=420 + 121)

    case_extracting = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=stale_time,
    )
    case_summarizing = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_SUMMARIZING,
        updated_at=stale_time - timedelta(minutes=5),
        locked_until=now - timedelta(seconds=5),
    )

    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(pipeline_tasks, "enqueue_case_pipeline", enqueued.append)

    with override_settings(GEMINI_FLEX_TIMEOUT_SECONDS=420):
        count = recover_stale_llm_cases()

    assert count == 2
    assert set(enqueued) == {case_extracting.case_id, case_summarizing.case_id}
    assert len(enqueued) == 2


@pytest.mark.django_db
def test_recover_stale_llm_cases_excludes_non_eligible_cases(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R2: exclui CLEANED, manual_review_required, recentes, lock ativo e Schedule pendente."""
    from apps.pipeline import tasks as pipeline_tasks
    from apps.pipeline.tasks import recover_stale_llm_cases

    now = timezone.now()
    stale_time = now - timedelta(seconds=420 + 200)
    recent_time = now - timedelta(seconds=420 + 60)

    # 1. Caso encerrado (CLEANED)
    _create_case(
        owner=owner_user,
        status=CaseStatus.CLEANED,
        updated_at=stale_time,
    )
    # 2. Divergência retida para revisão NIR
    _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=stale_time,
        manual_review_required=True,
    )
    # 3. Caso recente dentro da janela (GEMINI_FLEX_TIMEOUT_SECONDS + 120)
    _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=recent_time,
    )
    # 4. Caso com lock ativo (locked_until > now)
    _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_SUMMARIZING,
        updated_at=stale_time,
        locked_until=now + timedelta(seconds=120),
    )
    # 5. Caso com Schedule pendente de retry Flex
    case_flex_sched = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=stale_time,
    )
    schedule_flex_retry(case_flex_sched.case_id, 60)
    # 6. Caso com Schedule pendente de recovery de confirmação NIR
    case_review_sched = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_SUMMARIZING,
        updated_at=stale_time,
    )
    schedule_procedure_review_recovery(case_id=case_review_sched.case_id, confirmation_event_id=1)

    spy = MagicMock()
    monkeypatch.setattr(pipeline_tasks, "enqueue_case_pipeline", spy)

    with override_settings(GEMINI_FLEX_TIMEOUT_SECONDS=420):
        count = recover_stale_llm_cases()

    assert count == 0
    spy.assert_not_called()


@pytest.mark.django_db
def test_recover_stale_llm_cases_command_prints_count_without_phi(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R3: comando ``recover_stale_llm_cases`` imprime contagem sem expor PHI."""
    from apps.pipeline import tasks as pipeline_tasks

    stale_time = timezone.now() - timedelta(seconds=420 + 180)
    synthetic_phi_name = "PACIENTE TESTE SIGILOSO"
    synthetic_record = "OCORR-9988"
    synthetic_clinical = "TEXTO CLINICO PRIVADO DO TESTE"

    case = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=stale_time,
        patient_name=synthetic_phi_name,
        agency_record_number=synthetic_record,
        extracted_text=synthetic_clinical,
    )

    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(pipeline_tasks, "enqueue_case_pipeline", enqueued.append)

    buf = StringIO()
    with override_settings(GEMINI_FLEX_TIMEOUT_SECONDS=420):
        call_command("recover_stale_llm_cases", stdout=buf)

    output = buf.getvalue()
    assert "1" in output
    assert synthetic_phi_name not in output
    assert synthetic_record not in output
    assert synthetic_clinical not in output
    assert str(case.case_id) not in output
    assert enqueued == [case.case_id]


@pytest.mark.django_db
def test_recover_stale_llm_cases_command_zero_when_none_eligible(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R3: comando retorna saída limpa com contagem 0 quando não há casos presos."""
    from apps.pipeline import tasks as pipeline_tasks

    spy = MagicMock()
    monkeypatch.setattr(pipeline_tasks, "enqueue_case_pipeline", spy)

    buf = StringIO()
    with override_settings(GEMINI_FLEX_TIMEOUT_SECONDS=420):
        call_command("recover_stale_llm_cases", stdout=buf)

    assert "0" in buf.getvalue()
    spy.assert_not_called()


@pytest.mark.django_db
def test_recover_stale_llm_cases_respects_custom_flex_timeout_and_other_case_schedule(
    owner_user: User,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """R1/R2: usa GEMINI_FLEX_TIMEOUT_SECONDS vigente e Schedule de outro caso não bloqueia."""
    from apps.pipeline import tasks as pipeline_tasks
    from apps.pipeline.tasks import recover_stale_llm_cases

    now = timezone.now()
    # Com GEMINI_FLEX_TIMEOUT_SECONDS=60, cutoff é 180s.
    eligible = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=now - timedelta(seconds=190),
    )
    not_yet_stale = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_EXTRACTING,
        updated_at=now - timedelta(seconds=170),
    )
    other_with_schedule = _create_case(
        owner=owner_user,
        status=CaseStatus.LLM_SUMMARIZING,
        updated_at=now - timedelta(seconds=300),
    )
    schedule_flex_retry(other_with_schedule.case_id, 60)

    enqueued: list[uuid.UUID] = []
    monkeypatch.setattr(pipeline_tasks, "enqueue_case_pipeline", enqueued.append)

    with override_settings(GEMINI_FLEX_TIMEOUT_SECONDS=60):
        count = recover_stale_llm_cases()

    assert count == 1
    assert enqueued == [eligible.case_id]
    assert not_yet_stale.case_id not in enqueued
    assert other_with_schedule.case_id not in enqueued

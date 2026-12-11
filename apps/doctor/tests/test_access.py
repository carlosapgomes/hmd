"""Testes do controle de acesso médico M:N (slice 002, R1/R5)."""

from __future__ import annotations

from collections.abc import Callable, Sequence

import pytest

from apps.accounts.models import DoctorSpecialty, User
from apps.cases.models import Case, CaseProcedure, CaseStatus, ProcedureSpecialtyRouting
from apps.doctor.access import DoctorAccess, can_access_case


def _make_case(created_by: User, procedure_types: Sequence[str]) -> Case:
    case = Case.objects.create(created_by=created_by, status=CaseStatus.AWAITING_DOCTOR)
    for procedure_type in procedure_types:
        CaseProcedure.objects.create(
            case=case,
            procedure_type=procedure_type,
            declared_by_nir=True,
        )
    return case


@pytest.mark.django_db
def test_doctor_access_seed_routing_angio_carotidas_neuro_and_flebografia_radio(
    nir_user: User,
    user_factory: Callable[..., User],
    assign_specialties: Callable[[User, Sequence[str]], None],
) -> None:
    """R5: no seed inicial, angio_carotidas -> neuro e flebografia/nao_catalogado -> radio."""
    carotid_case = _make_case(nir_user, ("angio_carotidas",))
    flebo_case = _make_case(nir_user, ("flebografia",))
    uncataloged_case = _make_case(nir_user, ("nao_catalogado",))

    doc_neuro = user_factory("acc-neuro", ("doctor",))
    assign_specialties(doc_neuro, ("neuro",))
    doc_radio = user_factory("acc-radio", ("doctor",))
    assign_specialties(doc_radio, ("radio",))
    doc_angio = user_factory("acc-angio", ("doctor",))
    assign_specialties(doc_angio, ("angio",))

    assert can_access_case(doc_neuro, carotid_case, active_role="doctor") is True
    assert can_access_case(doc_neuro, flebo_case, active_role="doctor") is False
    assert can_access_case(doc_neuro, uncataloged_case, active_role="doctor") is False

    assert can_access_case(doc_radio, flebo_case, active_role="doctor") is True
    assert can_access_case(doc_radio, uncataloged_case, active_role="doctor") is True
    assert can_access_case(doc_radio, carotid_case, active_role="doctor") is False

    assert can_access_case(doc_angio, carotid_case, active_role="doctor") is False
    assert can_access_case(doc_angio, flebo_case, active_role="doctor") is False


@pytest.mark.django_db
def test_doctor_access_many_to_many_routing(
    nir_user: User,
    user_factory: Callable[..., User],
    assign_specialties: Callable[[User, Sequence[str]], None],
) -> None:
    """R1/R5: procedimento vinculado a 2 especialidades é acessível a ambas e bloqueado às demais."""
    angio_spec, _ = DoctorSpecialty.objects.get_or_create(name="angio")
    ProcedureSpecialtyRouting.objects.get_or_create(
        procedure_type="angio_carotidas",
        specialty=angio_spec,
    )
    carotid_case = _make_case(nir_user, ("angio_carotidas",))

    doc_neuro = user_factory("acc-mn-neuro", ("doctor",))
    assign_specialties(doc_neuro, ("neuro",))
    doc_angio = user_factory("acc-mn-angio", ("doctor",))
    assign_specialties(doc_angio, ("angio",))
    doc_cardio = user_factory("acc-mn-cardio", ("doctor",))
    assign_specialties(doc_cardio, ("cardio",))

    assert can_access_case(doc_neuro, carotid_case, active_role="doctor") is True
    assert can_access_case(doc_angio, carotid_case, active_role="doctor") is True
    assert can_access_case(doc_cardio, carotid_case, active_role="doctor") is False


@pytest.mark.django_db
def test_doctor_access_generalist_admin_and_fail_closed(
    nir_user: User,
    user_factory: Callable[..., User],
) -> None:
    """R1: generalista e admin veem tudo; papel fora da matriz falha fechado."""
    uncataloged_case = _make_case(nir_user, ("nao_catalogado",))

    generalist = user_factory("acc-geral", ("doctor",))
    admin = user_factory("acc-admin", ("admin",))
    nir = user_factory("acc-nir", ("nir",))

    assert DoctorAccess(generalist, active_role="doctor").allowed_types is None
    assert DoctorAccess(admin, active_role="admin").allowed_types is None
    assert can_access_case(generalist, uncataloged_case, active_role="doctor") is True
    assert can_access_case(admin, uncataloged_case, active_role="admin") is True

    nir_access = DoctorAccess(nir, active_role="nir")
    assert nir_access.allowed_types == frozenset()
    assert nir_access.filterable == ()
    assert can_access_case(nir, uncataloged_case, active_role="nir") is False


@pytest.mark.django_db
def test_doctor_access_routes_uncataloged_by_declared_group_and_keeps_legacy(
    nir_user: User,
    user_factory: Callable[..., User],
    assign_specialties: Callable[[User, Sequence[str]], None],
) -> None:
    """Slice 003 R1: nao_catalogado em caso com grupo segue especialidades do grupo; legado segue M:N."""
    from apps.doctor.access import cases_for_specialties_q

    neuro_uncat = Case.objects.create(
        created_by=nir_user,
        status=CaseStatus.AWAITING_DOCTOR,
        declared_group="neurointervencao",
    )
    CaseProcedure.objects.create(
        case=neuro_uncat, procedure_type="nao_catalogado", declared_by_nir=True
    )

    radio_uncat = Case.objects.create(
        created_by=nir_user,
        status=CaseStatus.AWAITING_DOCTOR,
        declared_group="radiointervencao",
    )
    CaseProcedure.objects.create(
        case=radio_uncat, procedure_type="nao_catalogado", declared_by_nir=True
    )

    legacy_uncat = Case.objects.create(
        created_by=nir_user,
        status=CaseStatus.AWAITING_DOCTOR,
        declared_group="",
    )
    CaseProcedure.objects.create(
        case=legacy_uncat, procedure_type="nao_catalogado", declared_by_nir=True
    )

    doc_neuro = user_factory("acc-grp-neuro", ("doctor",))
    assign_specialties(doc_neuro, ("neuro",))
    doc_radio = user_factory("acc-grp-radio", ("doctor",))
    assign_specialties(doc_radio, ("radio",))
    generalist = user_factory("acc-grp-geral", ("doctor",))
    admin = user_factory("acc-grp-admin", ("admin",))
    nir = user_factory("acc-grp-nir", ("nir",))

    assert can_access_case(doc_neuro, neuro_uncat, active_role="doctor") is True
    assert can_access_case(doc_neuro, radio_uncat, active_role="doctor") is False
    assert can_access_case(doc_neuro, legacy_uncat, active_role="doctor") is False

    assert can_access_case(doc_radio, neuro_uncat, active_role="doctor") is False
    assert can_access_case(doc_radio, radio_uncat, active_role="doctor") is True
    assert can_access_case(doc_radio, legacy_uncat, active_role="doctor") is True

    neuro_access = DoctorAccess(doc_neuro, active_role="doctor")
    radio_access = DoctorAccess(doc_radio, active_role="doctor")
    assert neuro_access.allows_case(("nao_catalogado",), "neurointervencao") is True
    assert neuro_access.allows_case(("nao_catalogado",), "radiointervencao") is False
    assert radio_access.allows_case(("nao_catalogado",), "neurointervencao") is False
    assert radio_access.allows_case(("nao_catalogado",), "") is True

    assert DoctorAccess(generalist, active_role="doctor").access_q() is None
    assert DoctorAccess(admin, active_role="admin").access_q() is None
    assert Case.objects.filter(DoctorAccess(nir, active_role="nir").access_q()).count() == 0

    neuro_ids = set(
        Case.objects.filter(cases_for_specialties_q(("neuro",))).values_list("pk", flat=True)
    )
    radio_ids = set(
        Case.objects.filter(cases_for_specialties_q(("radio",))).values_list("pk", flat=True)
    )
    assert neuro_ids == {neuro_uncat.pk}
    assert radio_ids == {radio_uncat.pk, legacy_uncat.pk}

"""Consultas de roteamento médico M:N entre procedimento e especialidade (slice 001, R5)."""

from __future__ import annotations

from collections.abc import Iterable

from apps.cases.models import ProcedureSpecialtyRouting
from apps.cases.procedure_catalog import (
    PROCEDURE_GROUPS,
    PROCEDURE_PROFILES,
    UNCATALOGED_PROCEDURE_TYPE,
    get_procedure_group,
)

FALLBACK_SPECIALTY = "radio"


def _all_routable_procedure_types() -> tuple[str, ...]:
    return (*(profile.procedure_type for profile in PROCEDURE_PROFILES), UNCATALOGED_PROCEDURE_TYPE)


def get_specialties_for_procedure(procedure_type: str) -> frozenset[str]:
    """Retorna as especialidades ativas para ``procedure_type`` (fallback para ``radio``)."""
    specialties = frozenset(
        ProcedureSpecialtyRouting.objects.filter(procedure_type=procedure_type).values_list(
            "specialty__name", flat=True
        )
    )
    if specialties:
        return specialties
    return frozenset({FALLBACK_SPECIALTY})


def get_procedures_for_specialties(specialties: Iterable[str]) -> frozenset[str]:
    """Retorna os tipos de procedimento visíveis para o conjunto de especialidades."""
    specialty_set = frozenset(specialties)
    if not specialty_set:
        return frozenset()

    routed = frozenset(
        ProcedureSpecialtyRouting.objects.filter(specialty__name__in=specialty_set).values_list(
            "procedure_type", flat=True
        )
    )
    if FALLBACK_SPECIALTY not in specialty_set:
        return routed

    # Coerência com o fallback defensivo: qualquer tipo sem vínculo cai em ``radio``.
    linked_types = frozenset(
        ProcedureSpecialtyRouting.objects.values_list("procedure_type", flat=True).distinct()
    )
    unlinked_types = frozenset(_all_routable_procedure_types()) - linked_types
    return routed | unlinked_types


def get_specialties_for_group(group_slug: str) -> frozenset[str]:
    """Retorna as especialidades ativas do grupo (fallback para ``radio`` só se união vazia)."""
    group = get_procedure_group(group_slug)
    specialties = frozenset(
        ProcedureSpecialtyRouting.objects.filter(
            procedure_type__in=group.procedure_types
        ).values_list("specialty__name", flat=True)
    )
    if specialties:
        return specialties
    return frozenset({FALLBACK_SPECIALTY})


def get_groups_for_specialties(specialties: Iterable[str]) -> frozenset[str]:
    """Retorna os grupos cuja união de especialidades intercepta ``specialties``."""
    specialty_set = frozenset(specialties)
    if not specialty_set:
        return frozenset()

    rows = ProcedureSpecialtyRouting.objects.values_list("procedure_type", "specialty__name")
    by_type: dict[str, set[str]] = {}
    for procedure_type, specialty_name in rows:
        by_type.setdefault(procedure_type, set()).add(specialty_name)

    matching: set[str] = set()
    for group in PROCEDURE_GROUPS:
        group_specialties: set[str] = set()
        for procedure_type in group.procedure_types:
            group_specialties.update(by_type.get(procedure_type, ()))
        if not group_specialties:
            group_specialties.add(FALLBACK_SPECIALTY)
        if group_specialties & specialty_set:
            matching.add(group.slug)
    return frozenset(matching)


def specialties_for_declared_row(declared_group: str, procedure_type: str) -> frozenset[str]:
    """Especialidades de uma row declarada: por grupo quando ``nao_catalogado`` em caso com grupo."""
    if declared_group and procedure_type == UNCATALOGED_PROCEDURE_TYPE:
        return get_specialties_for_group(declared_group)
    return get_specialties_for_procedure(procedure_type)

"""Consultas de roteamento médico M:N entre procedimento e especialidade (slice 001, R5)."""

from __future__ import annotations

from collections.abc import Iterable

from apps.cases.models import ProcedureSpecialtyRouting
from apps.cases.procedure_catalog import PROCEDURE_PROFILES, UNCATALOGED_PROCEDURE_TYPE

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

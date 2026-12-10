"""Reconciliação declarado × detectado (slice 004, R3/D5).

Função pura ``reconcile_procedures``: classifica cada tipo da união
(declarado ∪ detectado) como ``match`` (em ambos), ``missing_declaration``
(detectado sem declaração) ou ``not_detected`` (declarado sem detecção) —
na ordem canônica do catálogo, independente da ordem de entrada. Tipos fora
do catálogo são rejeitados nomeando o tipo (fail-fast, mesmo contrato do
catálogo do change 03).
"""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from typing import Literal

from apps.cases.procedure_catalog import (
    PROCEDURE_PROFILES,
    UNCATALOGED_PROCEDURE_LABEL,
    UNCATALOGED_PROCEDURE_TYPE,
    get_procedure_group,
    get_procedure_profile,
)

_CATALOG_ORDER: dict[str, int] = {
    profile.procedure_type: index for index, profile in enumerate(PROCEDURE_PROFILES)
}
_DETECTABLE_ORDER: dict[str, int] = {
    **_CATALOG_ORDER,
    UNCATALOGED_PROCEDURE_TYPE: len(PROCEDURE_PROFILES),
}

_CLASS_MATCH = "match"
_CLASS_MISSING_DECLARATION = "missing_declaration"
_CLASS_NOT_DETECTED = "not_detected"


def _ordered(procedure_types: Iterable[str]) -> tuple[str, ...]:
    """Valida contra o catálogo e ordena na ordem canônica (sem duplicatas)."""
    seen: set[str] = set()
    for procedure_type in procedure_types:
        if procedure_type not in _CATALOG_ORDER:
            raise ValueError(f"procedimento fora do catálogo: {procedure_type!r}")
        seen.add(procedure_type)
    return tuple(sorted(seen, key=_CATALOG_ORDER.__getitem__))


@dataclass(frozen=True)
class ReconciliationResult:
    """Classificação da matriz declarado × detectado (R3).

    - ``match``: declarado E detectado;
    - ``missing_declaration``: detectado sem declaração (tipo novo no caso);
    - ``not_detected``: declarado sem detecção (ausente do artefato).

    Conjuntos sempre na ordem canônica do catálogo.
    """

    match: tuple[str, ...]
    missing_declaration: tuple[str, ...]
    not_detected: tuple[str, ...]

    @property
    def has_divergence(self) -> bool:
        """Qualquer ``missing_declaration``/``not_detected`` = divergência."""
        return bool(self.missing_declaration or self.not_detected)

    def classification(self) -> dict[str, str]:
        """Mapa ``tipo → classe`` sobre declarado ∪ detectado, ordem canônica.

        Usado no payload enxuto do evento ``CASE_GATE_PROCEDURE_DIVERGENCE``
        (classificação por tipo — nunca conteúdo clínico bruto).
        """
        match_set = set(self.match)
        missing_set = set(self.missing_declaration)
        union = sorted(
            match_set | missing_set | set(self.not_detected), key=_CATALOG_ORDER.__getitem__
        )
        classified: dict[str, str] = {}
        for procedure_type in union:
            if procedure_type in match_set:
                classified[procedure_type] = _CLASS_MATCH
            elif procedure_type in missing_set:
                classified[procedure_type] = _CLASS_MISSING_DECLARATION
            else:
                classified[procedure_type] = _CLASS_NOT_DETECTED
        return classified


def reconcile_procedures(
    declared: Iterable[str],
    detected: Iterable[str],
) -> ReconciliationResult:
    """Reconcilia os conjuntos declarado e detectado (pura, R3).

    Ordena cada conjunto na ordem canônica do catálogo e classifica a união
    por tipo. Tipo fora do catálogo (em qualquer conjunto) levanta
    ``ValueError`` nomeando o tipo.
    """
    declared_ordered = _ordered(declared)
    detected_ordered = _ordered(detected)
    declared_set = set(declared_ordered)
    detected_set = set(detected_ordered)

    matched = tuple(
        procedure_type for procedure_type in declared_ordered if procedure_type in detected_set
    )
    missing = tuple(
        procedure_type for procedure_type in detected_ordered if procedure_type not in declared_set
    )
    not_detected = tuple(
        procedure_type for procedure_type in declared_ordered if procedure_type not in detected_set
    )
    return ReconciliationResult(
        match=matched,
        missing_declaration=missing,
        not_detected=not_detected,
    )


def _ordered_detectable(procedure_types: Iterable[str]) -> tuple[str, ...]:
    """Valida contra os 14 catalogados + ``nao_catalogado`` e ordena canonicamente."""
    seen: set[str] = set()
    for procedure_type in procedure_types:
        if procedure_type not in _DETECTABLE_ORDER:
            raise ValueError(f"procedimento fora do catálogo: {procedure_type!r}")
        seen.add(procedure_type)
    return tuple(sorted(seen, key=_DETECTABLE_ORDER.__getitem__))


@dataclass(frozen=True)
class GroupReconciliationResult:
    """Resultado da reconciliação por grupo SUREM (Slice 004, R2/D6)."""

    declared_group: str
    detected: tuple[str, ...]
    in_group: tuple[str, ...]
    out_of_group: tuple[str, ...]

    @property
    def has_divergence(self) -> bool:
        """0 detectados ou qualquer tipo fora do grupo → divergência."""
        return not self.detected or bool(self.out_of_group)

    def classification(self) -> dict[str, str]:
        """Mapa ``tipo → classe`` sobre os detectados, ordem canônica."""
        in_group_set = set(self.in_group)
        return {
            procedure_type: (
                _CLASS_MATCH if procedure_type in in_group_set else _CLASS_MISSING_DECLARATION
            )
            for procedure_type in self.detected
        }


def reconcile_group_with_detected(
    declared_group: str,
    detected: Iterable[str],
) -> GroupReconciliationResult:
    """Reconcilia grupo SUREM declarado com os tipos detectados (R2).

    Compatível (``has_divergence = False``) se ``len(detected) >= 1`` e todos
    os tipos pertencem a ``declared_group`` (múltiplos intra-grupo passam sem
    divergência; ``nao_catalogado`` só é compatível com ``radiointervencao``).
    """
    try:
        group = get_procedure_group(declared_group)
    except KeyError as exc:
        raise ValueError(str(exc)) from None
    detected_ordered = _ordered_detectable(detected)
    allowed = frozenset(group.procedure_types)
    in_group = tuple(p for p in detected_ordered if p in allowed)
    out_of_group = tuple(p for p in detected_ordered if p not in allowed)
    return GroupReconciliationResult(
        declared_group=declared_group,
        detected=detected_ordered,
        in_group=in_group,
        out_of_group=out_of_group,
    )


_CUSTOM_LABEL_MAX_LEN = 120
_CUSTOM_LABEL_TRUNCATE_LEN = 117


def _truncate_custom_label(label: str) -> str:
    """Trunca ``custom_label`` acima de 120 caracteres em 117 + '…' (D2)."""
    if len(label) > _CUSTOM_LABEL_MAX_LEN:
        return label[:_CUSTOM_LABEL_TRUNCATE_LEN] + "…"
    return label


@dataclass(frozen=True)
class GroupResolution:
    """Resultado da resolução por grupo SUREM (D1/D2, slice 001)."""

    action: Literal["recommend", "retain", "sem_recomendacao"]
    group: str
    effective: tuple[str, ...]
    in_group: tuple[str, ...]
    out_of_group: tuple[str, ...]
    uncataloged: bool
    ignored: tuple[str, ...]
    label_names: tuple[str, ...]
    custom_label: str


def _resolve_action_and_effective(
    *,
    is_catch_all: bool,
    confirmed: bool,
    in_group: tuple[str, ...],
    out_of_group: tuple[str, ...],
    uncataloged: bool,
) -> tuple[Literal["recommend", "retain", "sem_recomendacao"], tuple[str, ...]]:
    """Aplica a tabela de decisão D1 para entrada e pós-confirmação."""
    if not confirmed:
        if not is_catch_all:
            if not out_of_group and not uncataloged and in_group:
                return "recommend", in_group
            return "retain", ()
        if in_group:
            eff = in_group + ((UNCATALOGED_PROCEDURE_TYPE,) if uncataloged else ())
            return "recommend", eff
        if out_of_group:
            return "retain", ()
        return "sem_recomendacao", (UNCATALOGED_PROCEDURE_TYPE,)

    if in_group:
        eff = in_group + ((UNCATALOGED_PROCEDURE_TYPE,) if is_catch_all and uncataloged else ())
        return "recommend", eff
    return "sem_recomendacao", (UNCATALOGED_PROCEDURE_TYPE,)


def resolve_group_detection(
    declared_group: str,
    detected: Iterable[str],
    *,
    confirmed: bool,
    uncataloged_name: str = "",
) -> GroupResolution:
    """Resolve o desfecho do grupo SUREM a partir das detecções do LLM1 (D1/D2)."""
    try:
        group = get_procedure_group(declared_group)
    except KeyError as exc:
        raise ValueError(str(exc)) from None

    detected_ordered = _ordered_detectable(detected)
    uncataloged = UNCATALOGED_PROCEDURE_TYPE in detected_ordered
    allowed_cataloged = frozenset(group.procedure_types) - {UNCATALOGED_PROCEDURE_TYPE}
    in_group = tuple(p for p in detected_ordered if p in allowed_cataloged)
    out_of_group = tuple(
        p
        for p in detected_ordered
        if p != UNCATALOGED_PROCEDURE_TYPE and p not in allowed_cataloged
    )

    action, effective = _resolve_action_and_effective(
        is_catch_all=group.is_catch_all,
        confirmed=confirmed,
        in_group=in_group,
        out_of_group=out_of_group,
        uncataloged=uncataloged,
    )

    if action == "retain":
        ignored: tuple[str, ...] = ()
    elif action == "recommend":
        effective_set = set(effective)
        ignored = tuple(p for p in detected_ordered if p not in effective_set)
    else:
        ignored = out_of_group

    cleaned_uncataloged = uncataloged_name.strip()
    if action == "sem_recomendacao":
        if detected_ordered:
            label_names = tuple(
                (cleaned_uncataloged or UNCATALOGED_PROCEDURE_LABEL)
                if proc == UNCATALOGED_PROCEDURE_TYPE
                else get_procedure_profile(proc).label
                for proc in detected_ordered
            )
        else:
            label_names = (group.label,)
        custom_label = _truncate_custom_label(" + ".join(label_names))
    elif action == "recommend" and group.is_catch_all and uncataloged:
        label_names = (cleaned_uncataloged,) if cleaned_uncataloged else ()
        custom_label = _truncate_custom_label(cleaned_uncataloged)
    else:
        label_names = ()
        custom_label = ""

    return GroupResolution(
        action=action,
        group=declared_group,
        effective=effective,
        in_group=in_group,
        out_of_group=out_of_group,
        uncataloged=uncataloged,
        ignored=ignored,
        label_names=label_names,
        custom_label=custom_label,
    )

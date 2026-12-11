"""Access control da fila/detalhe/decisão médica (doctor-queue-decision, D2).

Matriz fechada do D2 resolvida pelo **papel ativo** da sessão (decisão do dono
2026-09-08): o acesso é composicional via multi-role — a linha da matriz é a
do papel ativo, nunca o conjunto de papéis do usuário nem atributos globais
como ``is_superuser``. O guard de view
(``apps.accounts.decorators.role_required("doctor", "admin")``) restringe o
papel ativo; este módulo resolve a fatia por subtipo sobre o papel ativo:

- papel ativo ``admin`` → todos os casos (``is_superuser`` NÃO é critério
  próprio: superuser com papel ativo ``doctor`` é médico como qualquer outro);
- papel ativo ``doctor`` generalista (sem subtipos) → todos os casos;
- papel ativo ``doctor`` com subtipos S → casos com ≥1 tipo declarado cujo
  ``doctor_subtipo`` esteja em S;
- demais papéis ativos não chegam a este predicado (guard) — resposta
  fail-closed por segurança.

``can_access_case`` é o **predicado único** compartilhado pela fila (slice 002)
e reutilizado pelo detalhe e pela decisão (slices 003/004).
``DoctorAccess`` computa os fatos do usuário **1× por request** (P2 — sem
re-consultar roles/specialties por card): as views da fila constroem um
snapshot e o reutilizam nos filtros SQL, nas contagens e no re-check por card.
"""

from __future__ import annotations

import operator
from collections.abc import Iterable
from functools import reduce

from django.db.models import Exists, OuterRef, Q

from apps.accounts.models import User
from apps.accounts.subtypes import user_doctor_subtypes
from apps.cases.models import Case, CaseProcedure
from apps.cases.procedure_catalog import UNCATALOGED_PROCEDURE_TYPE, VALID_DOCTOR_SUBTYPES
from apps.cases.procedures import get_declared_procedure_types
from apps.cases.routing import get_groups_for_specialties, get_procedures_for_specialties

# Papéis ativos da matriz D2 que chegam a este módulo (guard
# ``role_required("doctor", "admin")``).
DOCTOR_ROLE_NAME = "doctor"
ADMIN_ROLE_NAME = "admin"

_VALID_SUBTYPES_INDEX = {subtype: index for index, subtype in enumerate(VALID_DOCTOR_SUBTYPES)}


def cases_for_specialties_q(
    specialties: Iterable[str],
    *,
    allowed_types: frozenset[str] | None = None,
    allowed_groups: frozenset[str] | None = None,
) -> Q:
    """Construtor SQL único de casos acessíveis por especialidades (D4, slice 003).

    Três cláusulas em OU sobre rows declaradas (``Exists`` evita joins
    duplicados e ``.distinct()``):
    1. por tipo: ``procedure_type in allowed - {nao_catalogado}``;
    2. legado: ``declared_group == ""`` e ``procedure_type == "nao_catalogado"``
       (somente quando ``nao_catalogado`` está em ``allowed``);
    3. por grupo: ``declared_group in allowed_groups`` e ``procedure_type == "nao_catalogado"``.
    """
    specialty_set = frozenset(specialties)
    if not specialty_set:
        return Q(pk__in=[])

    types_set = (
        get_procedures_for_specialties(specialty_set) if allowed_types is None else allowed_types
    )
    groups_set = (
        get_groups_for_specialties(specialty_set) if allowed_groups is None else allowed_groups
    )

    clauses: list[Q] = []
    routed_types = types_set - {UNCATALOGED_PROCEDURE_TYPE}
    if routed_types:
        clauses.append(
            Q(
                Exists(
                    CaseProcedure.objects.filter(
                        case=OuterRef("pk"),
                        declared_by_nir=True,
                        procedure_type__in=routed_types,
                    )
                )
            )
        )

    uncataloged_exists = Q(
        Exists(
            CaseProcedure.objects.filter(
                case=OuterRef("pk"),
                declared_by_nir=True,
                procedure_type=UNCATALOGED_PROCEDURE_TYPE,
            )
        )
    )
    if UNCATALOGED_PROCEDURE_TYPE in types_set and groups_set:
        clauses.append(
            (Q(declared_group="") | Q(declared_group__in=groups_set)) & uncataloged_exists
        )
    elif UNCATALOGED_PROCEDURE_TYPE in types_set:
        clauses.append(Q(declared_group="") & uncataloged_exists)
    elif groups_set:
        clauses.append(Q(declared_group__in=groups_set) & uncataloged_exists)

    if not clauses:
        return Q(pk__in=[])
    return reduce(operator.or_, clauses)


class DoctorAccess:
    """Fatos de acesso do usuário por papel ativo (D2) — 1× por request (P2).

    Derivado apenas do papel ativo da sessão e das ``specialties`` do usuário
    (papel ativo ``doctor``) — nenhuma consulta por conjunto de papéis nem por
    superusuário: a matriz chaveia no papel ativo.

    Atributos estáveis por request:
    - ``subtypes``: especialidades do usuário (vazio para admin/generalista/fora);
    - ``allowed_types``: tipos declarados que autorizam um caso; ``None`` =
      todos (linha admin/generalista); conjunto vazio = ninguém (papel ativo
      fora da matriz, fail-closed);
    - ``allowed_groups``: grupos cujas especialidades interceptam ``subtypes``;
    - ``filterable``: subtipos do dropdown/filtro (R4/D5);
    - ``access_q``: filtro SQL único (``None`` para admin/generalista);
    - ``allows_case``: predicado por conjunto declarado + grupo do caso.
    """

    def __init__(self, user: User, *, active_role: str) -> None:
        if active_role == ADMIN_ROLE_NAME:
            self.subtypes: frozenset[str] = frozenset()
            self.allowed_types: frozenset[str] | None = None
            self.allowed_groups: frozenset[str] | None = None
            self.filterable: tuple[str, ...] = VALID_DOCTOR_SUBTYPES
        elif active_role == DOCTOR_ROLE_NAME:
            subtypes = frozenset(user_doctor_subtypes(user))
            if not subtypes:
                self.subtypes = frozenset()
                self.allowed_types = None
                self.allowed_groups = None
                self.filterable = VALID_DOCTOR_SUBTYPES
            else:
                self.subtypes = subtypes
                self.allowed_types = get_procedures_for_specialties(subtypes)
                self.allowed_groups = get_groups_for_specialties(subtypes)
                self.filterable = tuple(
                    sorted(
                        subtypes,
                        key=lambda s: _VALID_SUBTYPES_INDEX.get(s, len(_VALID_SUBTYPES_INDEX)),
                    )
                )
        else:
            # Fora da matriz (o guard bloqueia antes): nada fica acessível.
            self.subtypes = frozenset()
            self.allowed_types = frozenset()
            self.allowed_groups = frozenset()
            self.filterable = ()

    def access_q(self) -> Q | None:
        """Filtro SQL único da fila/contadores; ``None`` = sem restrição."""
        if self.allowed_types is None:
            return None
        if not self.subtypes:
            return Q(pk__in=[])
        return cases_for_specialties_q(
            self.subtypes,
            allowed_types=self.allowed_types,
            allowed_groups=self.allowed_groups,
        )

    def allows_case(self, declared_types: Iterable[str], declared_group: str = "") -> bool:
        """Predicado D2/D4 sobre o conjunto declarado e grupo do caso.

        ``allowed_types is None`` (linha admin/médico generalista) → True;
        senão True apenas quando ≥1 row declarada é acessível (``nao_catalogado``
        em caso com grupo usa as especialidades do grupo; demais usam M:N do
        tipo). Usado no re-check por card sem query adicional (P2).
        """
        if self.allowed_types is None:
            return True
        if not self.subtypes:
            return False
        for procedure_type in declared_types:
            if declared_group and procedure_type == UNCATALOGED_PROCEDURE_TYPE:
                if self.allowed_groups is not None and declared_group in self.allowed_groups:
                    return True
            elif procedure_type in self.allowed_types:
                return True
        return False


def filterable_subtypes(user: User, *, active_role: str) -> tuple[str, ...]:
    """Subtipos do filtro/dropdown do usuário (R4/D5) por papel ativo.

    Linha admin e médico generalista (doctor sem subtipos) → qualquer subtipo
    do catálogo; doctor com subtipos S → S. Ordem canônica de
    ``VALID_DOCTOR_SUBTYPES``.
    """
    return DoctorAccess(user, active_role=active_role).filterable


def declared_types_allowed(user: User, *, active_role: str) -> frozenset[str] | None:
    """Tipos declarados que autorizam um caso ao papel ativo; ``None`` = todos.

    Base única da regra, compartilhada pelo predicado ``can_access_case`` e
    pelo filtro SQL da fila (D5 — consistência fila×detalhe): ``None`` para a
    linha admin e o médico generalista; senão, os tipos de procedimento cujo
    ``doctor_subtipo`` está entre os subtipos do médico (papel ativo doctor) —
    um caso é acessível quando a interseção entre os seus tipos declarados e
    este conjunto é não vazia.
    """
    return DoctorAccess(user, active_role=active_role).allowed_types


def can_access_case(user: User, case: Case, *, active_role: str) -> bool:
    """Predicado único de acesso ao caso (matriz D2, linha por papel ativo).

    True para o papel ativo ``admin`` e o médico generalista; médico com
    subtipos S → True apenas quando o caso tem ≥1 tipo declarado cujo
    ``doctor_subtipo`` está em S. O guard ``role_required("doctor", "admin")``
    já validou o papel ativo na view; ``is_superuser`` não é critério próprio —
    superuser com papel ativo ``doctor`` segue a regra médica como qualquer
    médico.
    """
    access = DoctorAccess(user, active_role=active_role)
    return access.allows_case(get_declared_procedure_types(case), case.declared_group)

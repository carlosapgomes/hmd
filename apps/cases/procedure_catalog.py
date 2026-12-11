"""Catálogo dos 14 tipos de procedimento do HMD — code-first (change 03, slice 001).

Fonte clínica autoritativa: ``temp/parametrosHMD.md`` e
``temp/plano-implementacao-hmd.md`` §2 (tabela dos 14 tipos, seções S1–S8 e
lista de suporte anestésico). O catálogo é o registro consultável consumido
pelo núcleo de casos; os thresholds vivem aqui como **dados** — a
interpretação como policy é do change 06. O lookup é fail-fast: tipo fora do
catálogo levanta ``KeyError`` nomeando o tipo (divergência deliberada vs.
``ats-web``, que tem fallback para EDA). Novos tipos = mudança de código em
change explícito, sem migração de dados.

Nota de fonte compartilhada (INR): em pacientes em hemodiálise, TP/TTPa (e o
INR) devem ser colhidos **após a última sessão** — regra de coleta do
``parametrosHMD.md`` que acompanha toda exigência de ``INR < 1,5``.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import cast

# Identificadores canônicos das seções de critérios (ordem da fonte).
SECTION_IDS: tuple[str, ...] = (
    "S1",
    "S2",
    "S3",
    "S4",
    "S5",
    "S6",
    "S7",
    "S8",
)

# Subtipos de doctor usados no roteamento de fila (plano §2 / spec).
VALID_DOCTOR_SUBTYPES: tuple[str, ...] = ("angio", "neuro", "cardio", "radio")

# Número fechado de procedimentos do HMD (contrato do change 01/P2).
EXPECTED_PROCEDURE_COUNT = 14

# Tipo não catalogado (grupos-exames-surem, D1): sem seção clínica S1–S8.
UNCATALOGED_PROCEDURE_TYPE = "nao_catalogado"
UNCATALOGED_PROCEDURE_LABEL = "Procedimento não catalogado"

# Número fechado de grupos de entrada NIR/SUREM (D1).
EXPECTED_GROUP_COUNT = 7


@dataclass(frozen=True)
class ProcedureProfile:
    """Perfil consultável de um tipo de procedimento do catálogo."""

    procedure_type: str
    label: str
    criteria_section: str
    doctor_subtipo: str
    anesthetic_support: bool


@dataclass(frozen=True)
class CriteriaSection:
    """Critérios clínicos de uma seção S1–S8 (thresholds como dados).

    Campos numéricos opcionais só preenchidos quando a seção os exige;
    ``conditions`` carrega os requisitos clínicos qualitativos da fonte
    (ex.: "PA estável", "sem sinais de choque", "sem infecção sistêmica
    ativa").
    """

    section_id: str
    procedure_types: tuple[str, ...]
    # Plaquetas mínimas (mm³).
    platelets_min: int | None = None
    # INR máximo aceito (INR < valor).
    inr_max: float | None = None
    # Hemoglobina mínima (g/dL).
    hemoglobin_min: float | None = None
    # Creatinina sérica máxima (mg/dL) — Cr < valor.
    creatinine_max: float | None = None
    # Faixa de pressão arterial sistólica (mmHg) quando a seção é numérica.
    systolic_bp_min: int | None = None
    systolic_bp_max: int | None = None
    # Glicemia máxima (mg/dL) — glicemia < valor.
    glucose_max: int | None = None
    # Eletrólitos: K normal exigido pela seção.
    potassium_required: bool = False
    # Requisitos clínicos qualitativos adicionais da fonte.
    conditions: tuple[str, ...] = ()


# Registro ordenado exatamente como na tabela da fonte clínica (§2 do plano).
PROCEDURE_PROFILES: tuple[ProcedureProfile, ...] = (
    ProcedureProfile("art_perif", "Arteriografia periférica", "S1", "angio", False),
    ProcedureProfile("flebografia", "Flebografia", "S1", "angio", False),
    ProcedureProfile(
        "angio_art_perif",
        "Angioplastia arterial periférica (membros)",
        "S2",
        "angio",
        True,
    ),
    ProcedureProfile("angio_venosa_central", "Angioplastia venosa central", "S3", "angio", True),
    ProcedureProfile("angio_fav", "Angioplastia de fístula arteriovenosa", "S4", "angio", True),
    ProcedureProfile(
        "permicath",
        "Implante de cateter de longa permanência (permicath)",
        "S5",
        "angio",
        True,
    ),
    ProcedureProfile("filtro_cava", "Implante de filtro de veia cava", "S6", "angio", True),
    ProcedureProfile("angio_carotidas", "Angioplastia de carótidas", "S2", "angio", True),
    ProcedureProfile("art_cerebral", "Arteriografia cerebral", "S1", "neuro", True),
    ProcedureProfile(
        "neurointerv",
        "Neurointervenção (embolização de aneurisma ou malformação vascular intracraniana)",
        "S2",
        "neuro",
        True,
    ),
    ProcedureProfile("cat_cardiaco", "Cateterismo cardíaco", "S1", "cardio", True),
    ProcedureProfile("angio_coronariana", "Angioplastia coronariana", "S2", "cardio", True),
    ProcedureProfile("dren_biliar", "Drenagem biliar percutânea", "S7", "radio", True),
    ProcedureProfile("nefrostomia", "Nefrostomia percutânea", "S8", "radio", True),
)

_PROFILES_BY_TYPE: dict[str, ProcedureProfile] = {
    profile.procedure_type: profile for profile in PROCEDURE_PROFILES
}

# Perfil do tipo não catalogado (D1/D7): ``criteria_section=None`` em runtime;
# o cast preserva ``ProcedureProfile.criteria_section: str`` até o slice de
# policy ampliar o tipo para ``str | None`` sem quebrar ``apps/pipeline/policy.py``.
UNCATALOGED_PROFILE = ProcedureProfile(
    procedure_type=UNCATALOGED_PROCEDURE_TYPE,
    label=UNCATALOGED_PROCEDURE_LABEL,
    criteria_section=cast(str, None),
    doctor_subtipo="radio",
    anesthetic_support=True,
)


@dataclass(frozen=True)
class ProcedureGroup:
    """Grupo de entrada NIR/SUREM (7 grupos fechados, D1)."""

    slug: str
    label: str
    procedure_types: tuple[str, ...]
    is_catch_all: bool = False


PROCEDURE_GROUPS: tuple[ProcedureGroup, ...] = (
    ProcedureGroup(
        slug="cardiologia",
        label="Cardiologia",
        procedure_types=("cat_cardiaco", "angio_coronariana"),
    ),
    ProcedureGroup(
        slug="angioplastia_membros",
        label="Angioplastia de membros",
        procedure_types=("angio_art_perif", "angio_venosa_central", "angio_fav"),
    ),
    ProcedureGroup(
        slug="arteriografia",
        label="Arteriografia",
        procedure_types=("art_perif",),
    ),
    ProcedureGroup(
        slug="filtro_veia_cava",
        label="Filtro de veia cava",
        procedure_types=("filtro_cava",),
    ),
    ProcedureGroup(
        slug="implante_permicath",
        label="Implante de permicath",
        procedure_types=("permicath",),
    ),
    ProcedureGroup(
        slug="neurointervencao",
        label="Neurointervenção",
        procedure_types=("art_cerebral", "angio_carotidas", "neurointerv"),
    ),
    ProcedureGroup(
        slug="radiointervencao",
        label="Radiointervenção",
        procedure_types=("flebografia", "dren_biliar", "nefrostomia", UNCATALOGED_PROCEDURE_TYPE),
        is_catch_all=True,
    ),
)

_GROUPS_BY_SLUG: dict[str, ProcedureGroup] = {group.slug: group for group in PROCEDURE_GROUPS}

# Thresholds por seção + tipos que usam cada seção (consultável por seção e,
# via ``get_criteria_section``/perfis, por tipo).
CRITERIA_SECTIONS: dict[str, CriteriaSection] = {
    "S1": CriteriaSection(
        section_id="S1",
        procedure_types=("art_perif", "flebografia", "art_cerebral", "cat_cardiaco"),
        platelets_min=100_000,
        inr_max=1.5,
        hemoglobin_min=9.0,
        creatinine_max=1.5,
        systolic_bp_min=90,
        systolic_bp_max=190,
        potassium_required=True,
        conditions=("sem sinais de choque",),
    ),
    "S2": CriteriaSection(
        section_id="S2",
        procedure_types=(
            "angio_art_perif",
            "angio_carotidas",
            "angio_coronariana",
            "neurointerv",
        ),
        platelets_min=100_000,
        inr_max=1.5,
        hemoglobin_min=9.0,
        creatinine_max=1.5,
        systolic_bp_max=180,
        glucose_max=180,
        potassium_required=True,
        conditions=("pressão arterial controlada",),
    ),
    "S3": CriteriaSection(
        section_id="S3",
        procedure_types=("angio_venosa_central",),
        platelets_min=100_000,
        inr_max=1.5,
        hemoglobin_min=9.0,
        potassium_required=True,
    ),
    "S4": CriteriaSection(
        section_id="S4",
        procedure_types=("angio_fav",),
        platelets_min=100_000,
        inr_max=1.5,
        systolic_bp_min=100,
        systolic_bp_max=160,
        conditions=("condição do acesso vascular (fístula) avaliada previamente",),
    ),
    "S5": CriteriaSection(
        section_id="S5",
        procedure_types=("permicath",),
        platelets_min=100_000,
        inr_max=1.5,
        hemoglobin_min=8.0,
        systolic_bp_min=100,
        systolic_bp_max=160,
        potassium_required=True,
        conditions=(
            "sem infecção sistêmica ativa",
            "acesso vascular avaliado previamente por ultrassom",
        ),
    ),
    "S6": CriteriaSection(
        section_id="S6",
        procedure_types=("filtro_cava",),
        platelets_min=50_000,
        inr_max=1.5,
        conditions=("PA estável",),
    ),
    "S7": CriteriaSection(
        section_id="S7",
        procedure_types=("dren_biliar",),
        platelets_min=50_000,
        inr_max=1.5,
        hemoglobin_min=8.0,
        conditions=("PA estável",),
    ),
    "S8": CriteriaSection(
        section_id="S8",
        procedure_types=("nefrostomia",),
        platelets_min=50_000,
        inr_max=1.5,
        hemoglobin_min=8.0,
        conditions=("PA estável",),
    ),
}


def get_procedure_profile(procedure_type: str) -> ProcedureProfile:
    """Resolve o perfil de um tipo do catálogo (ou ``nao_catalogado``).

    Fail-fast (divergência HMD vs. ats-web): tipo desconhecido levanta
    ``KeyError`` nomeando o tipo — nunca há fallback silencioso.
    """
    if procedure_type == UNCATALOGED_PROCEDURE_TYPE:
        return UNCATALOGED_PROFILE
    try:
        return _PROFILES_BY_TYPE[procedure_type]
    except KeyError:
        raise KeyError(f"procedimento fora do catálogo: {procedure_type!r}") from None


def get_criteria_section(procedure_type: str) -> CriteriaSection | None:
    """Retorna a seção de critérios (com thresholds) usada por um tipo, ou ``None``."""
    profile = get_procedure_profile(procedure_type)
    if profile.criteria_section is None:
        return None
    return CRITERIA_SECTIONS[profile.criteria_section]


def get_procedure_group(slug: str) -> ProcedureGroup:
    """Resolve um grupo de entrada NIR/SUREM pelo slug (fail-fast)."""
    try:
        return _GROUPS_BY_SLUG[slug]
    except KeyError:
        raise KeyError(f"grupo fora do catálogo: {slug!r}") from None


def group_contains_procedure(group_slug: str, procedure_type: str) -> bool:
    """Retorna ``True`` se ``procedure_type`` pertence ao grupo ``group_slug``."""
    return procedure_type in get_procedure_group(group_slug).procedure_types


def groups_for_procedure(procedure_type: str) -> tuple[ProcedureGroup, ...]:
    """Retorna os grupos que contêm ``procedure_type`` na ordem canônica."""
    return tuple(group for group in PROCEDURE_GROUPS if procedure_type in group.procedure_types)


def safe_procedure_label(procedure_type: str, custom_label: str = "") -> str:
    """Retorna o rótulo legível sem nunca lançar ``KeyError`` para histórico."""
    cleaned_custom = custom_label.strip()
    if procedure_type == UNCATALOGED_PROCEDURE_TYPE:
        return cleaned_custom or UNCATALOGED_PROCEDURE_LABEL
    try:
        return get_procedure_profile(procedure_type).label
    except KeyError:
        return cleaned_custom or procedure_type


def display_procedure_label(procedure_type: str, custom_label: str = "") -> str:
    """Rótulo de exibição nas superfícies UI (prefixa ``Sem recomendação — `` para nao_catalogado)."""
    label = safe_procedure_label(procedure_type, custom_label)
    if procedure_type == UNCATALOGED_PROCEDURE_TYPE:
        return f"Sem recomendação — {label}"
    return label


def catalog_problems() -> tuple[str, ...]:
    """Problemas de coerência do registro (vazio = catálogo íntegro).

    Valida: 14 tipos, sem duplicatas, subtipos válidos, seções S1–S8
    existentes e seção↔tipos coerente com ``CRITERIA_SECTIONS``. Usado pelo
    comando ``seed_procedure_catalog`` e pelos testes (R6).
    """
    problems: list[str] = []

    registered = tuple(p.procedure_type for p in PROCEDURE_PROFILES)
    if len(registered) != EXPECTED_PROCEDURE_COUNT:
        problems.append(
            f"esperados {EXPECTED_PROCEDURE_COUNT} perfis, encontrados {len(registered)}"
        )
    duplicates = sorted({t for t in registered if registered.count(t) > 1})
    if duplicates:
        problems.append(f"tipos duplicados: {', '.join(duplicates)}")

    invalid_subtypes = sorted(
        {p.doctor_subtipo for p in PROCEDURE_PROFILES} - set(VALID_DOCTOR_SUBTYPES)
    )
    if invalid_subtypes:
        problems.append(f"subtipos inválidos: {', '.join(invalid_subtypes)}")

    missing_sections = sorted(set(SECTION_IDS) - set(CRITERIA_SECTIONS))
    if missing_sections:
        problems.append(f"seções ausentes em CRITERIA_SECTIONS: {', '.join(missing_sections)}")
    referenced = {p.criteria_section for p in PROCEDURE_PROFILES}
    unknown_sections = sorted(referenced - set(CRITERIA_SECTIONS))
    if unknown_sections:
        problems.append(
            f"seções referenciadas pelos perfis e inexistentes: {', '.join(unknown_sections)}"
        )

    for section_id, section in CRITERIA_SECTIONS.items():
        if section.section_id != section_id:
            problems.append(f"seção {section_id}: id interno divergente ({section.section_id!r})")
        expected_types = {
            p.procedure_type for p in PROCEDURE_PROFILES if p.criteria_section == section_id
        }
        if set(section.procedure_types) != expected_types:
            problems.append(
                f"seção {section_id}: tipos divergentes dos perfis "
                f"({', '.join(section.procedure_types)})"
            )
    if set(CRITERIA_SECTIONS) != set(SECTION_IDS):
        problems.append("CRITERIA_SECTIONS deve conter exatamente S1–S8")

    group_slugs = tuple(g.slug for g in PROCEDURE_GROUPS)
    if len(group_slugs) != EXPECTED_GROUP_COUNT:
        problems.append(f"esperados {EXPECTED_GROUP_COUNT} grupos, encontrados {len(group_slugs)}")
    duplicate_groups = sorted({s for s in group_slugs if group_slugs.count(s) > 1})
    if duplicate_groups:
        problems.append(f"grupos duplicados: {', '.join(duplicate_groups)}")

    catch_all_groups = [g.slug for g in PROCEDURE_GROUPS if g.is_catch_all]
    if catch_all_groups != ["radiointervencao"]:
        problems.append(
            f"esperado apenas radiointervencao como catch-all, encontrado: {catch_all_groups}"
        )

    expected_all_types = set(registered) | {UNCATALOGED_PROCEDURE_TYPE}
    grouped_types: list[str] = []
    for group in PROCEDURE_GROUPS:
        grouped_types.extend(group.procedure_types)
    duplicate_grouped = sorted({t for t in grouped_types if grouped_types.count(t) > 1})
    if duplicate_grouped:
        problems.append(f"procedimentos em múltiplos grupos: {', '.join(duplicate_grouped)}")
    if set(grouped_types) != expected_all_types:
        missing = sorted(expected_all_types - set(grouped_types))
        extra = sorted(set(grouped_types) - expected_all_types)
        problems.append(
            f"grupos não cobrem exatamente os 14 tipos + nao_catalogado "
            f"(faltam={missing}, extras={extra})"
        )
    if (
        UNCATALOGED_PROCEDURE_TYPE
        not in _GROUPS_BY_SLUG.get("radiointervencao", ProcedureGroup("", "", ())).procedure_types
    ):
        problems.append("nao_catalogado deve pertencer ao grupo catch-all radiointervencao")

    return tuple(problems)

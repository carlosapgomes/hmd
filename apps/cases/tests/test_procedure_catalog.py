"""Testes do catálogo de procedimentos (change 03, slice 001, R1–R7).

Guarda a nota de arquivamento do change 01/P2 e a tabela da fonte clínica
(``temp/parametrosHMD.md`` / ``temp/plano-implementacao-hmd.md`` §2):
presença dos 14 tipos (ordem canônica da tabela), campos de cada perfil,
lookup fail-fast **sem fallback**, seções S1–S8 com thresholds coerentes com a
fonte, flags de suporte anestésico e comando ``seed_procedure_catalog``
idempotente (2 execuções sem efeito colateral).
"""

from __future__ import annotations

import re
from io import StringIO

import pytest
from django.core.management import call_command

from apps.cases.procedure_catalog import (
    CRITERIA_SECTIONS,
    PROCEDURE_GROUPS,
    PROCEDURE_PROFILES,
    UNCATALOGED_PROCEDURE_TYPE,
    CriteriaSection,
    catalog_problems,
    get_criteria_section,
    get_procedure_group,
    get_procedure_profile,
    group_contains_procedure,
    groups_for_procedure,
    safe_procedure_label,
)

# Ordem canônica da tabela da fonte clínica (§2 do plano) + neurointervenção
# (change add-neurointervencao-procedure, S1): o registro é ordenado
# exatamente como na tabela, com o tipo novo adjacente ao outro tipo neuro;
# a nota de arquivamento do change 01/P2 exigia provar a presença dos 13
# (hoje 14 com a neurointervenção).
EXPECTED_ORDER = (
    "art_perif",
    "flebografia",
    "angio_art_perif",
    "angio_venosa_central",
    "angio_fav",
    "permicath",
    "filtro_cava",
    "angio_carotidas",
    "art_cerebral",
    "neurointerv",
    "cat_cardiaco",
    "angio_coronariana",
    "dren_biliar",
    "nefrostomia",
)

# Suporte anestésico (R5, leitura ampla validada pelo dono em 2026-09-07 +
# neurointervenção por decisão do dono em 2026-11-22): os 12 tipos
# intervencionais (5 angioplastias + permicath + filtro_cava + dren_biliar +
# nefrostomia + cat_cardiaco + art_cerebral + neurointerv); False apenas para
# os diagnósticos art_perif (arteriografia) e flebografia.
EXPECTED_ANESTHETIC_SUPPORT = frozenset(
    {
        "angio_art_perif",
        "angio_venosa_central",
        "angio_carotidas",
        "angio_coronariana",
        "angio_fav",
        "permicath",
        "filtro_cava",
        "dren_biliar",
        "nefrostomia",
        "cat_cardiaco",
        "art_cerebral",
        "neurointerv",
    }
)

# Thresholds e tipos por seção, transcritos da fonte clínica (§2 do plano /
# parametrosHMD): S1–S8. Flebografia usa a seção 1; angio_carotidas usa a
# seção 2. S7 e S8 compartilham os mesmos critérios (nefrostomia "idem S7").
EXPECTED_SECTIONS: dict[str, CriteriaSection] = {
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

PROFILE_ROWS: tuple[tuple[str, str, str, str, bool], ...] = (
    ("art_perif", "Arteriografia periférica", "S1", "angio", False),
    ("flebografia", "Flebografia", "S1", "angio", False),
    ("angio_art_perif", "Angioplastia arterial periférica (membros)", "S2", "angio", True),
    ("angio_venosa_central", "Angioplastia venosa central", "S3", "angio", True),
    ("angio_fav", "Angioplastia de fístula arteriovenosa", "S4", "angio", True),
    ("permicath", "Implante de cateter de longa permanência (permicath)", "S5", "angio", True),
    ("filtro_cava", "Implante de filtro de veia cava", "S6", "angio", True),
    ("angio_carotidas", "Angioplastia de carótidas", "S2", "angio", True),
    ("art_cerebral", "Arteriografia cerebral", "S1", "neuro", True),
    (
        "neurointerv",
        "Neurointervenção (embolização de aneurisma ou malformação vascular intracraniana)",
        "S2",
        "neuro",
        True,
    ),
    ("cat_cardiaco", "Cateterismo cardíaco", "S1", "cardio", True),
    ("angio_coronariana", "Angioplastia coronariana", "S2", "cardio", True),
    ("dren_biliar", "Drenagem biliar percutânea", "S7", "radio", True),
    ("nefrostomia", "Nefrostomia percutânea", "S8", "radio", True),
)


def test_all_14_present() -> None:
    """R2/R7: os 14 tipos existem, sem duplicatas, na ordem da fonte."""
    registered = tuple(p.procedure_type for p in PROCEDURE_PROFILES)
    assert registered == EXPECTED_ORDER
    assert len(registered) == 14
    assert len(set(registered)) == 14


@pytest.mark.parametrize(
    ("procedure_type", "label", "criteria_section", "doctor_subtipo", "anesthetic_support"),
    PROFILE_ROWS,
)
def test_profile_fields_parameterized(
    procedure_type: str,
    label: str,
    criteria_section: str,
    doctor_subtipo: str,
    anesthetic_support: bool,
) -> None:
    """R1/R3/R5: cada tipo do catálogo tem label, seção, subtipo e anestésico
    coerentes com a tabela da fonte clínica."""
    profile = get_procedure_profile(procedure_type)
    assert profile.procedure_type == procedure_type
    assert profile.label == label
    assert profile.criteria_section == criteria_section
    assert profile.doctor_subtipo == doctor_subtipo
    assert profile.anesthetic_support is anesthetic_support


@pytest.mark.parametrize("unknown", ["procedimento_inexistente", "eda", "art_perif "])
def test_unknown_type_fails_fast(unknown: str) -> None:
    """R3: tipo desconhecido levanta KeyError nomeando o tipo — sem fallback."""
    with pytest.raises(KeyError, match=re.escape(unknown)):
        get_procedure_profile(unknown)


def test_unknown_empty_type_fails_fast() -> None:
    """R3: string vazia também é rejeitada com KeyError (sem fallback)."""
    with pytest.raises(KeyError) as excinfo:
        get_procedure_profile("")
    assert "" in str(excinfo.value)
    assert "procedimento fora do catálogo" in str(excinfo.value)


def test_anesthetic_support_flags() -> None:
    """R5: 12 intervencionais com suporte anestésico; só os diagnósticos False."""
    by_type = {p.procedure_type: p.anesthetic_support for p in PROCEDURE_PROFILES}
    supported = {t for t, flag in by_type.items() if flag}
    assert supported == EXPECTED_ANESTHETIC_SUPPORT
    assert set(by_type) - supported == {"art_perif", "flebografia"}


@pytest.mark.parametrize("section_id", list(EXPECTED_SECTIONS))
def test_section_thresholds_match_source(section_id: str) -> None:
    """R4: thresholds (plat/INR/Hb/Cr/PAS/glicemia/K/condições) e tipos de cada
    seção batem com a fonte clínica."""
    assert CRITERIA_SECTIONS[section_id] == EXPECTED_SECTIONS[section_id]


def test_criteria_sections_cover_all_types() -> None:
    """R4: S1–S8 existentes, sem sobreposição e cobrindo exatamente os 14;
    cada perfil referencia a seção que o lista."""
    assert set(CRITERIA_SECTIONS) == set(EXPECTED_SECTIONS) == {f"S{i}" for i in range(1, 9)}

    all_types: list[str] = []
    for section in CRITERIA_SECTIONS.values():
        assert section.section_id in EXPECTED_SECTIONS
        all_types.extend(section.procedure_types)
    # Cada tipo aparece em exatamente uma seção; a união é exatamente os 14.
    assert len(all_types) == len(set(all_types)) == 14
    assert set(all_types) == set(EXPECTED_ORDER)

    for profile in PROCEDURE_PROFILES:
        section = CRITERIA_SECTIONS[profile.criteria_section]
        assert profile.procedure_type in section.procedure_types


def test_registry_is_coherent() -> None:
    """R6: registro íntegro (14 tipos, sem duplicatas, seções S1–S8,
    subtipos válidos, seção↔tipos coerente)."""
    assert catalog_problems() == ()


@pytest.mark.django_db
def test_verify_command_idempotent() -> None:
    """R6: o comando de verificação roda 2× sem efeito colateral e reporta."""
    first = StringIO()
    second = StringIO()
    call_command("seed_procedure_catalog", stdout=first)
    call_command("seed_procedure_catalog", stdout=second)
    assert first.getvalue() == second.getvalue()
    assert "14" in first.getvalue()
    assert "S1" in first.getvalue()


def test_uncataloged_procedure_profile() -> None:
    """Slice 001 R1: nao_catalogado tem label próprio, sem seção S1-S8 e com suporte anestésico."""
    assert UNCATALOGED_PROCEDURE_TYPE == "nao_catalogado"
    profile = get_procedure_profile(UNCATALOGED_PROCEDURE_TYPE)
    assert profile.procedure_type == "nao_catalogado"
    assert profile.label == "Procedimento não catalogado"
    assert profile.criteria_section is None
    assert profile.anesthetic_support is True
    assert get_criteria_section(UNCATALOGED_PROCEDURE_TYPE) is None


def test_procedure_groups_closed_7_groups() -> None:
    """Slice 001 R1: exatamente 7 grupos fechados cobrindo 14 catalogados + nao_catalogado."""
    expected_groups = {
        "cardiologia": ("Cardiologia", ("cat_cardiaco", "angio_coronariana"), False),
        "angioplastia_membros": (
            "Angioplastia de membros",
            ("angio_art_perif", "angio_venosa_central", "angio_fav"),
            False,
        ),
        "arteriografia": ("Arteriografia", ("art_perif",), False),
        "filtro_veia_cava": ("Filtro de veia cava", ("filtro_cava",), False),
        "implante_permicath": ("Implante de permicath", ("permicath",), False),
        "neurointervencao": (
            "Neurointervenção",
            ("art_cerebral", "angio_carotidas", "neurointerv"),
            False,
        ),
        "radiointervencao": (
            "Radiointervenção",
            ("flebografia", "dren_biliar", "nefrostomia", "nao_catalogado"),
            True,
        ),
    }
    assert len(PROCEDURE_GROUPS) == 7
    by_slug = {g.slug: g for g in PROCEDURE_GROUPS}
    assert set(by_slug) == set(expected_groups)
    for slug, (label, types, is_catch_all) in expected_groups.items():
        group = by_slug[slug]
        assert group.label == label
        assert group.procedure_types == types
        assert group.is_catch_all is is_catch_all


def test_group_helpers() -> None:
    """Slice 001 R2: get_procedure_group, group_contains_procedure e groups_for_procedure."""
    cardio = get_procedure_group("cardiologia")
    assert cardio.label == "Cardiologia"

    with pytest.raises(KeyError, match="inexistente"):
        get_procedure_group("inexistente")

    assert group_contains_procedure("cardiologia", "cat_cardiaco") is True
    assert group_contains_procedure("cardiologia", "art_perif") is False
    assert group_contains_procedure("radiointervencao", "nao_catalogado") is True
    assert group_contains_procedure("cardiologia", "nao_catalogado") is False

    groups = groups_for_procedure("angio_carotidas")
    assert [g.slug for g in groups] == ["neurointervencao"]
    assert groups_for_procedure("desconhecido") == ()


def test_safe_procedure_label() -> None:
    """Slice 001 R2: safe_procedure_label nunca lança KeyError e respeita custom_label."""
    assert safe_procedure_label("cat_cardiaco") == "Cateterismo cardíaco"
    assert safe_procedure_label("nao_catalogado") == "Procedimento não catalogado"
    assert (
        safe_procedure_label("nao_catalogado", custom_label="Embolização esplênica")
        == "Embolização esplênica"
    )
    assert safe_procedure_label("nao_catalogado", custom_label="   ") == (
        "Procedimento não catalogado"
    )
    assert safe_procedure_label("codigo_legado_removido") == "codigo_legado_removido"
    assert safe_procedure_label("codigo_legado_removido", custom_label="Legado") == "Legado"


def test_display_procedure_label() -> None:
    """Slice 004 R1: display_procedure_label prefixa 'Sem recomendação — ' apenas para nao_catalogado."""
    from apps.cases.procedure_catalog import display_procedure_label

    assert display_procedure_label("cat_cardiaco") == "Cateterismo cardíaco"
    assert (
        display_procedure_label("nao_catalogado", custom_label="Embolização esplênica")
        == "Sem recomendação — Embolização esplênica"
    )
    assert (
        display_procedure_label("nao_catalogado")
        == "Sem recomendação — Procedimento não catalogado"
    )
    assert (
        display_procedure_label("nao_catalogado", custom_label="   ")
        == "Sem recomendação — Procedimento não catalogado"
    )
    assert display_procedure_label("codigo_legado_removido") == "codigo_legado_removido"
    assert display_procedure_label("codigo_legado_removido", custom_label="Legado") == "Legado"

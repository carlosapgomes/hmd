"""Testes do slice 003 (change llm-pipeline-per-type): PromptTemplate + seeds + montagem.

Cobre R1–R5:

- R1: ``PromptTemplate`` versionado (unique ``(name, version)``; no máximo 1
  ativo por nome via constraint **parcial no banco** — melhoria HMD registrada,
  divergência deliberada do clean/save do ats-web); ``get_active_prompt`` com
  falha explícita;
- R2: ``seed_prompts`` idempotente — 31 templates (2 system neutros + 28 user
  por tipo + o 31º ``ATTACHMENT_VERIFICATION`` da verificação de anexos do
  change attachment-processing-ocr), reexecutar não duplica nem sobrescreve
  conteúdo editado;
- R3: ``build_case_prompts`` — system neutro único do estágio, users na ordem
  canônica do catálogo, placeholders por estágio, montagem nunca vê conteúdo
  do caso; tipo sem prompt ativo → erro nomeando o tipo;
- R4: ``prompt_usage`` enxuto (names+versions) para payloads de evento;
- R5: todos os acima comprovados por teste.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from io import StringIO
from typing import Any, cast

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command
from django.db import IntegrityError

from apps.cases.procedure_catalog import PROCEDURE_PROFILES, UNCATALOGED_PROCEDURE_TYPE
from apps.llm.models import ActivePromptNotFoundError, PromptTemplate
from apps.llm.prompts_seed import (
    ATTACHMENT_VERIFICATION,
    PROMPT_SEED_CONTENTS,
    system_prompt_name,
    user_prompt_name,
)
from apps.llm.services import build_case_prompts, prompt_usage

# 14 tipos do catálogo + nao_catalogado (ordem canônica já é a do registro).
CATALOG_TYPES: tuple[str, ...] = (
    *(p.procedure_type for p in PROCEDURE_PROFILES),
    UNCATALOGED_PROCEDURE_TYPE,
)

# 33 nomes canônicos do seed: 2 systems neutros + 30 users (15 tipos × 2
# estágios) + o ``ATTACHMENT_VERIFICATION`` (33º — verificação de anexos, fora
# do mecanismo por-perfil; change attachment-processing-ocr, R3).
EXPECTED_SEED_NAMES: set[str] = (
    {system_prompt_name(stage) for stage in ("llm1", "llm2")}
    | {
        user_prompt_name(procedure_type, stage)
        for procedure_type in CATALOG_TYPES
        for stage in ("llm1", "llm2")
    }
    | {ATTACHMENT_VERIFICATION}
)

ALL_PLACEHOLDERS = (
    "{texto_anonimizado}",
    "{visao_estruturada}",
    "{policy}",
    "{prior_case}",
)


def _run_seed() -> None:
    """Executa ``seed_prompts`` descartando a saída (helper dos testes)."""
    call_command("seed_prompts", stdout=StringIO())


# ── R1: model + constraint parcial + get_active_prompt ──────────────────────


@pytest.mark.django_db
def test_single_active_per_name() -> None:
    """R1/R5: a constraint parcial rejeita o segundo ativo do mesmo nome."""
    PromptTemplate.objects.create(name="llm1.system", version=1, content="v1")
    with pytest.raises(IntegrityError):
        PromptTemplate.objects.create(name="llm1.system", version=2, content="v2")


@pytest.mark.django_db
def test_unique_name_version() -> None:
    """R1: (name, version) é único mesmo entre versões inativas."""
    PromptTemplate.objects.create(
        name="proc.art_perif.llm1.user", version=1, content="v1", is_active=False
    )
    with pytest.raises(IntegrityError):
        PromptTemplate.objects.create(
            name="proc.art_perif.llm1.user", version=1, content="v1 duplicado", is_active=False
        )


@pytest.mark.django_db
def test_different_names_can_both_be_active() -> None:
    """R1: a constraint é por nome — nomes diferentes têm ativos independentes."""
    PromptTemplate.objects.create(name="llm1.system", version=1, content="s1")
    PromptTemplate.objects.create(name="llm2.system", version=1, content="s2")
    assert PromptTemplate.objects.filter(is_active=True).count() == 2


@pytest.mark.django_db
def test_get_active_prompt_returns_active() -> None:
    """R1: retorna a versão ativa; versões inativas do mesmo nome não contam."""
    PromptTemplate.objects.create(name="llm1.system", version=1, content="v1", is_active=False)
    PromptTemplate.objects.create(name="llm1.system", version=2, content="v2", is_active=True)
    active = PromptTemplate.get_active_prompt("llm1.system")
    assert active is not None
    assert active.version == 2
    assert active.content == "v2"


@pytest.mark.django_db
def test_get_active_prompt_no_active_error() -> None:
    """R1: sem versão ativa (nem mesmo row existente), erro nomeando o prompt."""
    PromptTemplate.objects.create(name="llm1.system", version=1, content="v1", is_active=False)
    with pytest.raises(ActivePromptNotFoundError) as excinfo:
        PromptTemplate.get_active_prompt("llm1.system")
    assert "llm1.system" in str(excinfo.value)


# ── R2: seeds idempotentes ──────────────────────────────────────────────────


@pytest.mark.django_db
def test_seed_count_29() -> None:
    """R2: o seed cria os 31 templates (2 system + 28 user + 1 verificação),
    todos ativos."""
    _run_seed()
    assert PromptTemplate.objects.count() == len(EXPECTED_SEED_NAMES) == 33
    registered = set(PromptTemplate.objects.values_list("name", flat=True))
    assert registered == EXPECTED_SEED_NAMES
    assert PromptTemplate.objects.filter(is_active=True).count() == 33
    # Conteúdo versionado presente para todos os 33 nomes (nunca vazio).
    assert len(PROMPT_SEED_CONTENTS) == 33
    for name in EXPECTED_SEED_NAMES:
        assert PROMPT_SEED_CONTENTS[name].strip()


@pytest.mark.django_db
def test_seed_idempotent() -> None:
    """R2: reexecutar não duplica nem cria versões extras."""
    _run_seed()
    _run_seed()
    assert PromptTemplate.objects.count() == 33
    for name in EXPECTED_SEED_NAMES:
        rows = list(PromptTemplate.objects.filter(name=name).order_by("version"))
        assert len(rows) == 1, name
        assert rows[0].version == 1
        assert rows[0].is_active is True


@pytest.mark.django_db
def test_seed_preserves_edits() -> None:
    """R2: conteúdo editado da versão ativa não é sobrescrito ao re-seedar."""
    _run_seed()
    edited = PromptTemplate.get_active_prompt("llm1.system")
    edited.content = "conteúdo personalizado (edição manual)"
    edited.save()
    _run_seed()
    assert PromptTemplate.objects.count() == 33
    after = PromptTemplate.get_active_prompt("llm1.system")
    assert after.pk == edited.pk
    assert after.version == 1
    assert after.content == "conteúdo personalizado (edição manual)"
    assert after.is_active is True


@pytest.mark.django_db
def test_seed_prompts_idempotent_with_verification() -> None:
    """R2/R3 (slice attachment-processing-ocr): o 31º prompt
    ``ATTACHMENT_VERIFICATION`` entra no seed — conteúdo não-vazio com os
    placeholders do texto anonimizado e do token, idempotente como os 30
    existentes (reexecutar não duplica nem sobrescreve edições)."""
    _run_seed()
    verification = PromptTemplate.get_active_prompt(ATTACHMENT_VERIFICATION)
    assert verification.version == 1
    content = verification.content
    assert "{{attachment_text}}" in content
    assert "{{patient_token}}" in content
    for state in ("match", "mismatch", "unknown"):
        assert state in content
    _run_seed()
    assert PromptTemplate.objects.count() == 33
    assert PromptTemplate.objects.filter(name=ATTACHMENT_VERIFICATION).count() == 1
    after = PromptTemplate.get_active_prompt(ATTACHMENT_VERIFICATION)
    assert after.pk == verification.pk
    assert after.content == content
    assert after.is_active is True


@pytest.mark.django_db
@pytest.mark.parametrize("stage", ["llm1", "llm2"])
def test_seed_includes_neurointerv_users(stage: str) -> None:
    """S1/R5: o seed gera ``proc.neurointerv.<stage>.user`` com a frase de
    contexto clínica da neurointervenção no conteúdo."""
    _run_seed()
    name = user_prompt_name("neurointerv", stage)
    assert name in EXPECTED_SEED_NAMES
    active = PromptTemplate.get_active_prompt(name)
    assert active.version == 1
    assert (
        "Tratamento endovascular de aneurisma ou malformação vascular "
        "intracraniana por embolização." in active.content
    )
    assert "Neurointervenção" in active.content


# ── R3: build_case_prompts ─────────────────────────────────────────────────


@pytest.mark.django_db
def test_build_single_type() -> None:
    """R3: 1 tipo → system neutro único + user com o bloco do tipo e o
    placeholder do estágio llm1 ({texto_anonimizado}) — sem conteúdo do caso."""
    _run_seed()
    messages = build_case_prompts("llm1", ("art_perif",))
    assert [m["role"] for m in messages] == ["system", "user"]

    system = messages[0]
    assert system["role"] == "system"
    assert system["content"] == PromptTemplate.get_active_prompt("llm1.system").content

    user_content = messages[1]["content"]
    assert "Arteriografia periférica" in user_content
    assert "{texto_anonimizado}" in user_content
    # Estágio llm1 não carrega os placeholders do estágio llm2.
    for placeholder in ("{visao_estruturada}", "{policy}", "{prior_case}"):
        assert placeholder not in user_content


@pytest.mark.django_db
def test_build_multi_type_canonical_order() -> None:
    """R3: 3 tipos fora de ordem → users na ordem canônica do catálogo;
    system neutro único e idêntico ao de 1 tipo."""
    _run_seed()
    single = build_case_prompts("llm1", ("art_perif",))
    messages = build_case_prompts("llm1", ("nefrostomia", "art_perif", "filtro_cava"))
    assert [m["role"] for m in messages] == ["system", "user"]
    assert messages[0]["content"] == single[0]["content"]

    user_content = messages[1]["content"]
    positions = (
        user_content.index("Arteriografia periférica"),
        user_content.index("Implante de filtro de veia cava"),
        user_content.index("Nefrostomia percutânea"),
    )
    assert positions == tuple(sorted(positions))


@pytest.mark.django_db
def test_build_llm2_placeholders() -> None:
    """R3: estágio llm2 monta os 4 placeholders (payload completo do estágio)."""
    _run_seed()
    messages = build_case_prompts("llm2", ("art_perif",))
    user_content = messages[1]["content"]
    for placeholder in ALL_PLACEHOLDERS:
        assert placeholder in user_content
    assert messages[0]["content"] == PromptTemplate.get_active_prompt("llm2.system").content


@pytest.mark.django_db
def test_build_extra_context_appended() -> None:
    """R3: extra_context (ex.: instrução corretiva de retry) entra no fim do user."""
    _run_seed()
    messages = build_case_prompts(
        "llm1", ("art_perif",), extra_context="Instrução corretiva: resposta anterior inválida."
    )
    assert messages[1]["content"].endswith("Instrução corretiva: resposta anterior inválida.")


@pytest.mark.django_db
def test_missing_active_named_error() -> None:
    """R3: tipo sem prompt ativo → erro nomeando o tipo."""
    _run_seed()
    name = user_prompt_name("art_perif", "llm1")
    PromptTemplate.objects.filter(name=name).update(is_active=False)
    with pytest.raises(ActivePromptNotFoundError) as excinfo:
        build_case_prompts("llm1", ("art_perif",))
    assert "art_perif" in str(excinfo.value)
    assert "llm1" in str(excinfo.value)


@pytest.mark.django_db
def test_missing_active_system_named_error() -> None:
    """R3: system do estágio sem versão ativa também falha de forma explícita."""
    _run_seed()
    PromptTemplate.objects.filter(name="llm1.system").update(is_active=False)
    with pytest.raises(ActivePromptNotFoundError) as excinfo:
        build_case_prompts("llm1", ("art_perif",))
    assert "llm1.system" in str(excinfo.value)


# ── R4: prompt_usage (payload enxuto de evento) ─────────────────────────────


@pytest.mark.django_db
def test_prompt_usage_payload() -> None:
    """R4: names+versions dos prompts ativos usados — enxuto, ordem canônica."""
    _run_seed()
    usage = prompt_usage("llm1", ("filtro_cava", "art_perif"))
    assert usage == {
        "llm1.system": 1,
        user_prompt_name("art_perif", "llm1"): 1,
        user_prompt_name("filtro_cava", "llm1"): 1,
    }


# ── Change show-exams-date (slice 002): R1, R2 e R3 ─────────────────────────


def _get_migration_fn() -> Callable[[Any, Any], None]:
    """Importa a função ``activate_exam_date_prompts`` da migration 0002."""
    module = importlib.import_module("apps.llm.migrations.0002_activate_exam_date_prompts")
    return cast(Callable[[Any, Any], None], module.activate_exam_date_prompts)


@pytest.mark.django_db
def test_llm1_prompts_require_exames_realizados_with_dates_and_forbid_absence() -> None:
    """R1: prompts LLM1 instruem extração de exames_realizados com datas ISO e proíbem ausência."""
    _run_seed()
    system_content = PromptTemplate.get_active_prompt("llm1.system").content
    user_content = PromptTemplate.get_active_prompt(user_prompt_name("art_perif", "llm1")).content
    combined = f"{system_content}\n{user_content}".lower()

    assert "exames_realizados" in system_content
    assert "exam_datetime_iso" in system_content
    assert "aaaa-mm-dd" in combined
    assert "aaaa-mm-ddthh:mm:ss" in combined
    assert "evidence_spans" in combined
    assert "null" in combined
    for forbidden in ("sem exame", "não realizado", "não consta", "ausente", "sem laudo"):
        assert forbidden in combined

    # User prompt também reforça a regra para exames_realizados.
    assert "exames_realizados" in user_content
    assert "exam_datetime_iso" in user_content


@pytest.mark.django_db
def test_llm2_prompts_require_dated_exams_most_recent_first_in_summary() -> None:
    """R2: prompts LLM2 instruem listar exames com datas DD/MM/AAAA mais recentes primeiro."""
    _run_seed()
    system_content = PromptTemplate.get_active_prompt("llm2.system").content
    user_content = PromptTemplate.get_active_prompt(user_prompt_name("art_perif", "llm2")).content
    combined = f"{system_content}\n{user_content}".lower()

    assert "summary_text" in system_content
    assert "exames_realizados" in system_content
    assert "dd/mm/aaaa" in combined
    assert "dd/mm/aaaa hh:mm" in combined
    assert "mais recentes para os mais antigos" in combined
    assert "sem data informada" in combined
    assert "exames mais recentes" in combined

    # User prompt também reforça a regra para summary_text/exames_realizados.
    assert "exames_realizados" in user_content
    assert "dd/mm/aaaa" in user_content.lower()


@pytest.mark.django_db
def test_migration_0002_upgrades_populated_db_preserving_history_and_attachment() -> None:
    """R3: migration 0002 desativa v1, ativa v2 para llm1/llm2 e não toca ATTACHMENT_VERIFICATION."""
    activate_fn = _get_migration_fn()

    llm_pipeline_names = [name for name in PROMPT_SEED_CONTENTS if name != ATTACHMENT_VERIFICATION]
    assert len(llm_pipeline_names) == 32

    for name in llm_pipeline_names:
        PromptTemplate.objects.create(
            name=name,
            version=1,
            content=f"conteudo antigo v1 de {name}",
            is_active=True,
        )
    sentinel_attachment = "conteudo customizado de ATTACHMENT_VERIFICATION"
    PromptTemplate.objects.create(
        name=ATTACHMENT_VERIFICATION,
        version=1,
        content=sentinel_attachment,
        is_active=True,
    )

    activate_fn(django_apps, None)

    assert PromptTemplate.objects.filter(is_active=True).count() == 33
    for name in llm_pipeline_names:
        versions = list(PromptTemplate.objects.filter(name=name).order_by("version"))
        assert [v.version for v in versions] == [1, 2], name
        assert versions[0].is_active is False
        assert versions[0].content == f"conteudo antigo v1 de {name}"
        assert versions[1].is_active is True
        assert versions[1].content == PROMPT_SEED_CONTENTS[name]

    attachment_versions = list(
        PromptTemplate.objects.filter(name=ATTACHMENT_VERIFICATION).order_by("version")
    )
    assert len(attachment_versions) == 1
    assert attachment_versions[0].version == 1
    assert attachment_versions[0].is_active is True
    assert attachment_versions[0].content == sentinel_attachment


@pytest.mark.django_db
def test_migration_0002_noop_on_empty_db_then_seed_creates_v1() -> None:
    """R3: em banco vazio, migration é no-op e seed_prompts cria v1 já atualizada."""
    activate_fn = _get_migration_fn()

    activate_fn(django_apps, None)
    assert PromptTemplate.objects.count() == 0

    _run_seed()
    assert PromptTemplate.objects.count() == 33
    assert PromptTemplate.objects.filter(is_active=True).count() == 33
    for name in PROMPT_SEED_CONTENTS:
        active = PromptTemplate.get_active_prompt(name)
        assert active.version == 1
        assert active.content == PROMPT_SEED_CONTENTS[name]


@pytest.mark.django_db
def test_migration_0002_is_idempotent() -> None:
    """R3: reexecutar migration 0002 em banco já atualizado é no-op."""
    activate_fn = _get_migration_fn()

    _run_seed()
    before_count = PromptTemplate.objects.count()

    activate_fn(django_apps, None)
    assert PromptTemplate.objects.count() == before_count
    for name in PROMPT_SEED_CONTENTS:
        active = PromptTemplate.get_active_prompt(name)
        assert active.version == 1

    # Também é idempotente após upgrade v1 -> v2.
    PromptTemplate.objects.filter(name="llm1.system").update(content="conteudo antigo")
    activate_fn(django_apps, None)
    assert PromptTemplate.objects.filter(name="llm1.system").count() == 2
    assert PromptTemplate.get_active_prompt("llm1.system").version == 2

    activate_fn(django_apps, None)
    assert PromptTemplate.objects.filter(name="llm1.system").count() == 2
    assert PromptTemplate.get_active_prompt("llm1.system").version == 2


@pytest.mark.django_db
def test_prompts_support_nao_catalogado_and_group_instructions() -> None:
    """R3 (slice 005): prompts suportam nao_catalogado, art_perif e sem_recomendacao."""
    _run_seed()

    llm1_messages = build_case_prompts("llm1", ["nao_catalogado"])
    assert len(llm1_messages) == 2
    assert "nao_catalogado" in llm1_messages[1]["content"]
    assert "procedimento_nao_catalogado_nome" in llm1_messages[0]["content"]
    assert "art_perif" in llm1_messages[0]["content"]

    llm2_messages = build_case_prompts("llm2", ["nao_catalogado"])
    assert len(llm2_messages) == 2
    assert "sem_recomendacao" in llm2_messages[0]["content"]
    assert "nao_catalogado" in llm2_messages[1]["content"]

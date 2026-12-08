"""Testes da migration ``llm.0003_activate_group_prompts`` (change ativacao-prompts-grupos).

Simula o banco de produção da v0.1.32 (31 prompts ativos na v2, sem os 2 de
``nao_catalogado``) e comprova R1–R5 do slice 001.
"""

from __future__ import annotations

import importlib
from collections.abc import Callable
from io import StringIO
from typing import Any, cast

import pytest
from django.apps import apps as django_apps
from django.core.management import call_command

from apps.cases.procedure_catalog import PROCEDURE_PROFILES, UNCATALOGED_PROCEDURE_TYPE
from apps.llm.models import PromptTemplate
from apps.llm.prompts_seed import (
    ATTACHMENT_VERIFICATION,
    PROMPT_SEED_CONTENTS,
    system_prompt_name,
    user_prompt_name,
)

NEW_NAMES: frozenset[str] = frozenset(
    {
        user_prompt_name(UNCATALOGED_PROCEDURE_TYPE, "llm1"),
        user_prompt_name(UNCATALOGED_PROCEDURE_TYPE, "llm2"),
    }
)

# Os 16 prompts cujo conteúdo mudou em grupos-exames-surem.
CHANGED_NAMES: frozenset[str] = frozenset(
    {
        system_prompt_name("llm1"),
        system_prompt_name("llm2"),
        *(user_prompt_name(p.procedure_type, "llm2") for p in PROCEDURE_PROFILES),
    }
)

ATTACHMENT_SENTINEL = "conteudo customizado de ATTACHMENT_VERIFICATION"


def _activate_fn() -> Callable[[Any, Any], None]:
    module = importlib.import_module("apps.llm.migrations.0003_activate_group_prompts")
    return cast(Callable[[Any, Any], None], module.activate_group_prompts)


def _populate_v0132_state() -> None:
    """31 nomes ativos na v2 (v1 inativa); os 16 alterados com conteúdo antigo."""
    for name, content in PROMPT_SEED_CONTENTS.items():
        if name in NEW_NAMES:
            continue
        if name == ATTACHMENT_VERIFICATION:
            PromptTemplate.objects.create(
                name=name, version=1, content=ATTACHMENT_SENTINEL, is_active=True
            )
            continue
        PromptTemplate.objects.create(
            name=name, version=1, content=f"v1 antiga de {name}", is_active=False
        )
        v2_content = f"v2 antiga de {name}" if name in CHANGED_NAMES else content
        PromptTemplate.objects.create(name=name, version=2, content=v2_content, is_active=True)


@pytest.mark.django_db
def test_promotes_changed_prompts_to_next_version() -> None:
    """R1: os 16 alterados vão para v3 ativa; v2 fica inativa e intacta."""
    _populate_v0132_state()

    _activate_fn()(django_apps, None)

    assert len(CHANGED_NAMES) == 16
    for name in CHANGED_NAMES:
        versions = list(PromptTemplate.objects.filter(name=name).order_by("version"))
        assert [v.version for v in versions] == [1, 2, 3], name
        assert [v.is_active for v in versions] == [False, False, True], name
        assert versions[1].content == f"v2 antiga de {name}"
        assert versions[2].content == PROMPT_SEED_CONTENTS[name]


@pytest.mark.django_db
def test_keeps_unchanged_prompts_untouched() -> None:
    """R1: os 14 ``proc.*.llm1.user`` (conteúdo igual ao seed) seguem na v2."""
    _populate_v0132_state()

    _activate_fn()(django_apps, None)

    for profile in PROCEDURE_PROFILES:
        name = user_prompt_name(profile.procedure_type, "llm1")
        assert PromptTemplate.objects.filter(name=name).count() == 2
        assert PromptTemplate.get_active_prompt(name).version == 2


@pytest.mark.django_db
def test_creates_missing_prompts_on_populated_db() -> None:
    """R2: os 2 de ``nao_catalogado`` nascem na v1 ativa; total ativo = 33."""
    _populate_v0132_state()

    _activate_fn()(django_apps, None)

    for name in NEW_NAMES:
        versions = list(PromptTemplate.objects.filter(name=name))
        assert len(versions) == 1, name
        assert versions[0].version == 1
        assert versions[0].is_active is True
        assert versions[0].content == PROMPT_SEED_CONTENTS[name]
    assert PromptTemplate.objects.filter(is_active=True).count() == len(PROMPT_SEED_CONTENTS) == 33


@pytest.mark.django_db
def test_attachment_verification_is_never_touched() -> None:
    """R3: ``ATTACHMENT_VERIFICATION`` customizado permanece igual."""
    _populate_v0132_state()

    _activate_fn()(django_apps, None)

    versions = list(PromptTemplate.objects.filter(name=ATTACHMENT_VERIFICATION))
    assert len(versions) == 1
    assert versions[0].is_active is True
    assert versions[0].content == ATTACHMENT_SENTINEL


@pytest.mark.django_db
def test_noop_on_empty_db_then_seed_creates_v1() -> None:
    """R4: banco vazio não recebe registros; ``seed_prompts`` cria os 33 na v1."""
    _activate_fn()(django_apps, None)
    assert PromptTemplate.objects.count() == 0

    call_command("seed_prompts", stdout=StringIO())
    assert PromptTemplate.objects.filter(is_active=True).count() == 33
    assert set(PromptTemplate.objects.values_list("version", flat=True)) == {1}


@pytest.mark.django_db
def test_is_idempotent() -> None:
    """R5: segunda execução não cria versões."""
    _populate_v0132_state()
    activate = _activate_fn()

    activate(django_apps, None)
    count_after_first = PromptTemplate.objects.count()
    activate(django_apps, None)

    assert PromptTemplate.objects.count() == count_after_first
    assert PromptTemplate.objects.filter(is_active=True).count() == 33


@pytest.mark.django_db
def test_seed_prompts_after_migration_is_noop() -> None:
    """Rede de segurança: ``seed_prompts`` depois da migration não cria nada."""
    _populate_v0132_state()
    _activate_fn()(django_apps, None)
    count_before = PromptTemplate.objects.count()

    out = StringIO()
    call_command("seed_prompts", stdout=out)

    assert PromptTemplate.objects.count() == count_before
    assert "0 criados" in out.getvalue()


def test_seed_prompts_help_mentions_33_templates() -> None:
    """R6: help do comando cita a contagem correta."""
    module = importlib.import_module("apps.llm.management.commands.seed_prompts")
    help_text = module.Command.help
    assert "33 templates" in help_text
    assert "30 user" in help_text
    assert "33" in (module.__doc__ or "")

"""Testes de modelos de grupo, nao_catalogado, roteamento M:N e Admin (slice 001, R3-R6)."""

from __future__ import annotations

import pytest
from django.contrib.admin.sites import AdminSite
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.test import RequestFactory

from apps.accounts.models import DoctorSpecialty, User
from apps.cases.admin import ProcedureSpecialtyRoutingAdmin, ProcedureSpecialtyRoutingAdminForm
from apps.cases.models import Case, CaseProcedure, ProcedureSpecialtyRouting
from apps.cases.routing import (
    FALLBACK_SPECIALTY,
    get_procedures_for_specialties,
    get_specialties_for_procedure,
)


@pytest.mark.django_db
def test_case_declared_group_default_and_validation(nir_user: User) -> None:
    """R3: Case.declared_group aceita vazio (histórico) ou slug válido e rejeita inválido."""
    legacy_case = Case.objects.create(created_by=nir_user)
    assert legacy_case.declared_group == ""
    legacy_case.full_clean(exclude=["status"])

    grouped_case = Case.objects.create(created_by=nir_user, declared_group="cardiologia")
    assert grouped_case.declared_group == "cardiologia"
    grouped_case.full_clean(exclude=["status"])

    with pytest.raises(ValidationError):
        Case.objects.create(created_by=nir_user, declared_group="grupo_inexistente")


@pytest.mark.django_db
def test_case_procedure_uncataloged_and_custom_label(nir_user: User) -> None:
    """R3: CaseProcedure aceita nao_catalogado + custom_label e rejeita desconhecido."""
    case = Case.objects.create(created_by=nir_user, declared_group="radiointervencao")
    proc = CaseProcedure.objects.create(
        case=case,
        procedure_type="nao_catalogado",
        custom_label="Embolização de mioma uterino",
    )
    proc.full_clean()
    assert proc.procedure_type == "nao_catalogado"
    assert proc.custom_label == "Embolização de mioma uterino"

    with pytest.raises(ValidationError):
        CaseProcedure.objects.create(case=case, procedure_type="tipo_invalido")


@pytest.mark.django_db
def test_seed_procedure_routing_initial_mapping() -> None:
    """R4: data migration semeia mapeamento 1:1 com angio_carotidas->neuro, flebografia->radio, nao_catalogado->radio."""
    assert get_specialties_for_procedure("angio_carotidas") == frozenset({"neuro"})
    assert get_specialties_for_procedure("flebografia") == frozenset({"radio"})
    assert get_specialties_for_procedure("nao_catalogado") == frozenset({"radio"})
    assert get_specialties_for_procedure("art_perif") == frozenset({"angio"})
    assert get_specialties_for_procedure("cat_cardiaco") == frozenset({"cardio"})
    assert get_specialties_for_procedure("neurointerv") == frozenset({"neuro"})
    assert get_specialties_for_procedure("dren_biliar") == frozenset({"radio"})


@pytest.mark.django_db
def test_routing_many_to_many_and_queries() -> None:
    """R5: múltiplas especialidades podem ser vinculadas e consultadas nos dois sentidos."""
    angio = DoctorSpecialty.objects.get(name="angio")
    ProcedureSpecialtyRouting.objects.create(procedure_type="angio_carotidas", specialty=angio)

    assert get_specialties_for_procedure("angio_carotidas") == frozenset({"neuro", "angio"})
    assert "angio_carotidas" in get_procedures_for_specialties(["angio"])
    assert "angio_carotidas" in get_procedures_for_specialties(["neuro"])
    assert get_procedures_for_specialties([]) == frozenset()


@pytest.mark.django_db
def test_routing_unique_constraint_and_invalid_procedure() -> None:
    """R3: ProcedureSpecialtyRouting impede duplicata (procedure_type, specialty) e tipo inválido."""
    neuro = DoctorSpecialty.objects.get(name="neuro")
    with pytest.raises(IntegrityError):
        ProcedureSpecialtyRouting.objects.create(procedure_type="angio_carotidas", specialty=neuro)

    with pytest.raises(ValidationError):
        ProcedureSpecialtyRouting.objects.create(procedure_type="inexistente", specialty=neuro)


@pytest.mark.django_db
def test_routing_fallback_to_radio_when_unlinked() -> None:
    """R5: fallback defensivo para radio quando procedimento fica sem vínculo no banco."""
    ProcedureSpecialtyRouting.objects.filter(procedure_type="cat_cardiaco").delete()
    assert get_specialties_for_procedure("cat_cardiaco") == frozenset({FALLBACK_SPECIALTY})
    assert "cat_cardiaco" in get_procedures_for_specialties(["radio"])


@pytest.mark.django_db
def test_admin_blocks_removing_last_specialty() -> None:
    """R6: Admin impede remover ou desvincular a última especialidade de um procedimento."""
    admin_site = AdminSite()
    model_admin = ProcedureSpecialtyRoutingAdmin(ProcedureSpecialtyRouting, admin_site)
    rf = RequestFactory()
    staff_user = User.objects.create_superuser(username="admin-routing", password="senha")
    request = rf.post("/admin/cases/procedurespecialtyrouting/")
    request.user = staff_user

    only_routing = ProcedureSpecialtyRouting.objects.get(procedure_type="cat_cardiaco")

    # 1. delete_model bloqueia remoção da última especialidade
    with pytest.raises(ValidationError):
        model_admin.delete_model(request, only_routing)
    assert ProcedureSpecialtyRouting.objects.filter(procedure_type="cat_cardiaco").exists()

    # 2. form de edição bloqueia mover a última especialidade para outro procedimento
    form = ProcedureSpecialtyRoutingAdminForm(
        data={"procedure_type": "angio_coronariana", "specialty": only_routing.specialty_id},
        instance=only_routing,
    )
    assert not form.is_valid()

    # 3. Se houver 2 especialidades, remover uma delas é permitido
    angio = DoctorSpecialty.objects.get(name="angio")
    extra_routing = ProcedureSpecialtyRouting.objects.create(
        procedure_type="cat_cardiaco", specialty=angio
    )
    model_admin.delete_model(request, extra_routing)
    assert ProcedureSpecialtyRouting.objects.filter(procedure_type="cat_cardiaco").count() == 1


# ── Slice 001 (sem-recomendacao-por-grupo): roteamento por grupo ───────────


@pytest.mark.django_db
def test_get_specialties_for_group_seed_and_edited_mn() -> None:
    """R2: get_specialties_for_group retorna união das especialidades do grupo (seed e M:N editado)."""
    from apps.cases.routing import get_specialties_for_group

    assert get_specialties_for_group("cardiologia") == frozenset({"cardio"})
    assert get_specialties_for_group("neurointervencao") == frozenset({"neuro"})
    assert get_specialties_for_group("radiointervencao") == frozenset({"radio"})
    assert get_specialties_for_group("angioplastia_membros") == frozenset({"angio"})

    # Edição M:N: adicionar angio a angio_carotidas amplia neurointervencao
    angio = DoctorSpecialty.objects.get(name="angio")
    ProcedureSpecialtyRouting.objects.create(procedure_type="angio_carotidas", specialty=angio)
    assert get_specialties_for_group("neurointervencao") == frozenset({"neuro", "angio"})


@pytest.mark.django_db
def test_get_specialties_for_group_fallback_only_when_entire_group_unlinked() -> None:
    """R2: fallback {radio} só ocorre quando nenhum tipo do grupo tem vínculo (não vaza por 1 tipo)."""
    from apps.cases.routing import get_specialties_for_group

    # Desvincular apenas 1 dos 2 tipos de cardiologia → ainda retorna {"cardio"}, sem vazar para radio
    ProcedureSpecialtyRouting.objects.filter(procedure_type="cat_cardiaco").delete()
    assert get_specialties_for_group("cardiologia") == frozenset({"cardio"})

    # Desvincular todos os tipos de cardiologia → fallback {radio}
    ProcedureSpecialtyRouting.objects.filter(procedure_type="angio_coronariana").delete()
    assert get_specialties_for_group("cardiologia") == frozenset({FALLBACK_SPECIALTY})


@pytest.mark.django_db
def test_get_groups_for_specialties() -> None:
    """R2: get_groups_for_specialties retorna grupos com interseção não vazia."""
    from apps.cases.routing import get_groups_for_specialties

    assert get_groups_for_specialties([]) == frozenset()
    assert get_groups_for_specialties(["neuro"]) == frozenset({"neurointervencao"})
    assert get_groups_for_specialties(["cardio"]) == frozenset({"cardiologia"})
    assert get_groups_for_specialties(["radio"]) == frozenset({"radiointervencao"})
    assert get_groups_for_specialties(["angio"]) == frozenset(
        {"angioplastia_membros", "arteriografia", "filtro_veia_cava", "implante_permicath"}
    )


@pytest.mark.django_db
def test_specialties_for_declared_row_grouped_vs_legacy() -> None:
    """R2: nao_catalogado em caso com grupo usa o grupo; histórico sem grupo usa o M:N do tipo."""
    from apps.cases.routing import specialties_for_declared_row

    assert specialties_for_declared_row("neurointervencao", "nao_catalogado") == frozenset(
        {"neuro"}
    )
    assert specialties_for_declared_row("cardiologia", "nao_catalogado") == frozenset({"cardio"})
    assert specialties_for_declared_row("", "nao_catalogado") == frozenset({"radio"})
    assert specialties_for_declared_row("cardiologia", "cat_cardiaco") == frozenset({"cardio"})

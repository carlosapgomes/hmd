# Generated manually for slice 001 (grupos-exames-surem, R4).

from typing import Any

from django.db import migrations

_INITIAL_ROUTING: tuple[tuple[str, str], ...] = (
    ("art_perif", "angio"),
    ("flebografia", "radio"),
    ("angio_art_perif", "angio"),
    ("angio_venosa_central", "angio"),
    ("angio_fav", "angio"),
    ("permicath", "angio"),
    ("filtro_cava", "angio"),
    ("angio_carotidas", "neuro"),
    ("art_cerebral", "neuro"),
    ("neurointerv", "neuro"),
    ("cat_cardiaco", "cardio"),
    ("angio_coronariana", "cardio"),
    ("dren_biliar", "radio"),
    ("nefrostomia", "radio"),
    ("nao_catalogado", "radio"),
)


def seed_procedure_routing(apps: Any, schema_editor: Any) -> None:
    """Popula o roteamento inicial M:N (1:1 congelado, idempotente)."""
    DoctorSpecialty = apps.get_model("accounts", "DoctorSpecialty")
    ProcedureSpecialtyRouting = apps.get_model("cases", "ProcedureSpecialtyRouting")

    specialties_by_name = {
        name: DoctorSpecialty.objects.get_or_create(name=name)[0]
        for name in ("angio", "neuro", "cardio", "radio")
    }
    for procedure_type, specialty_name in _INITIAL_ROUTING:
        ProcedureSpecialtyRouting.objects.get_or_create(
            procedure_type=procedure_type,
            specialty=specialties_by_name[specialty_name],
        )


class Migration(migrations.Migration):
    dependencies = [
        ("accounts", "0003_doctor_specialty"),
        ("cases", "0018_groups_and_routing"),
    ]

    operations = [
        migrations.RunPython(seed_procedure_routing, migrations.RunPython.noop),
    ]

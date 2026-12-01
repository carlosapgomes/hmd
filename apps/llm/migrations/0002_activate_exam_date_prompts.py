"""Migration de dados aditiva para ativar os prompts com datas de exames (slice 002)."""

from __future__ import annotations

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.models import Max

from apps.llm.prompts_seed import ATTACHMENT_VERIFICATION, PROMPT_SEED_CONTENTS


def activate_exam_date_prompts(
    apps: Apps,
    schema_editor: BaseDatabaseSchemaEditor | None,
) -> None:
    """Ativa nova versão dos prompts llm1/llm2 em bancos já populados.

    Para cada nome de prompt de ``llm1``/``llm2`` em ``PROMPT_SEED_CONTENTS``
    (excluindo ``ATTACHMENT_VERIFICATION``), se já houver versão ativa cujo
    conteúdo difira do novo seed, desativa a versão ativa atual (salvando antes
    de criar a nova para respeitar ``uniq_llm_prompt_active_per_name``) e cria
    ``max(version) + 1`` ativa com o conteúdo atualizado.

    Em bancos vazios (sem versão ativa para o nome), não cria registros
    prematuramente, deixando ``seed_prompts`` criar a v1 já atualizada.
    """
    del schema_editor
    prompt_template_model = apps.get_model("llm", "PromptTemplate")

    for name, new_content in PROMPT_SEED_CONTENTS.items():
        if name == ATTACHMENT_VERIFICATION:
            continue

        active = prompt_template_model.objects.filter(name=name, is_active=True).first()
        if active is None or active.content == new_content:
            continue

        active.is_active = False
        active.save(update_fields=["is_active", "updated_at"])

        max_version = (
            prompt_template_model.objects.filter(name=name).aggregate(max_v=Max("version"))[
                "max_v"
            ]
            or 0
        )
        prompt_template_model.objects.create(
            name=name,
            version=max_version + 1,
            content=new_content,
            is_active=True,
        )


class Migration(migrations.Migration):
    """Ativa prompts versionados com instrução de datas e ordenação de exames."""

    dependencies = [
        ("llm", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(
            activate_exam_date_prompts,
            reverse_code=migrations.RunPython.noop,
        ),
    ]

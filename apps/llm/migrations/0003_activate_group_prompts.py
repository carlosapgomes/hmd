"""Migration de dados: ativa os prompts da change grupos-exames-surem.

Change ``ativacao-prompts-grupos`` (slice 001). Segue o precedente da
``0002_activate_exam_date_prompts`` e acrescenta a criação dos nomes ausentes
em banco já populado (os 2 prompts de ``nao_catalogado``), para que ``migrate``
sozinho deixe produção com os 33 prompts no conteúdo atual do seed.
"""

from __future__ import annotations

from django.apps.registry import Apps
from django.db import migrations
from django.db.backends.base.schema import BaseDatabaseSchemaEditor
from django.db.models import Max

from apps.llm.prompts_seed import ATTACHMENT_VERIFICATION, PROMPT_SEED_CONTENTS


def activate_group_prompts(
    apps: Apps,
    schema_editor: BaseDatabaseSchemaEditor | None,
) -> None:
    """Promove os prompts divergentes e cria os ausentes em banco populado.

    Para cada nome de ``PROMPT_SEED_CONTENTS`` (exceto ``ATTACHMENT_VERIFICATION``):

    - versão ativa com conteúdo diferente do seed → desativa (salvando antes, por
      causa de ``uniq_llm_prompt_active_per_name``) e cria ``max(version) + 1``
      ativa com o conteúdo do seed;
    - nenhuma versão ativa, em banco já populado → cria ``max(version) + 1``
      (v1 quando não há histórico) ativa com o conteúdo do seed.

    Banco vazio (nenhum ``PromptTemplate``): no-op — ``seed_prompts`` cria a v1.
    Idempotente; histórico nunca é apagado.
    """
    del schema_editor
    prompt_template_model = apps.get_model("llm", "PromptTemplate")

    if not prompt_template_model.objects.exists():
        return

    for name, new_content in PROMPT_SEED_CONTENTS.items():
        if name == ATTACHMENT_VERIFICATION:
            continue

        active = prompt_template_model.objects.filter(name=name, is_active=True).first()
        if active is not None:
            if active.content == new_content:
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
    """Ativa os prompts de classificação por grupo, nao_catalogado e sem_recomendacao."""

    dependencies = [
        ("llm", "0002_activate_exam_date_prompts"),
    ]

    operations = [
        migrations.RunPython(
            activate_group_prompts,
            reverse_code=migrations.RunPython.noop,
        ),
    ]

"""Django admin de ``apps.cases``: roteamento M:N procedimento ↔ especialidade (slice 001, R6)."""

from __future__ import annotations

from typing import Any

from django import forms
from django.contrib import admin, messages
from django.core.exceptions import ValidationError
from django.db.models import QuerySet
from django.http import HttpRequest, HttpResponse, HttpResponseRedirect
from django.urls import reverse

from apps.cases.models import ProcedureSpecialtyRouting
from apps.cases.procedure_catalog import (
    PROCEDURE_PROFILES,
    UNCATALOGED_PROCEDURE_LABEL,
    UNCATALOGED_PROCEDURE_TYPE,
)


def _procedure_type_choices() -> list[tuple[str, str]]:
    choices = [(profile.procedure_type, profile.label) for profile in PROCEDURE_PROFILES]
    choices.append((UNCATALOGED_PROCEDURE_TYPE, UNCATALOGED_PROCEDURE_LABEL))
    return choices


class ProcedureSpecialtyRoutingAdminForm(forms.ModelForm):  # type: ignore[type-arg]
    """Formulário do Admin com validação anti-órfão ao alterar o procedimento."""

    procedure_type = forms.ChoiceField(choices=_procedure_type_choices, label="Procedimento")

    class Meta:
        model = ProcedureSpecialtyRouting
        fields = ("procedure_type", "specialty")

    def clean(self) -> dict[str, Any]:
        cleaned_data = super().clean() or {}
        new_procedure_type = cleaned_data.get("procedure_type")
        if (
            self.instance.pk
            and new_procedure_type
            and new_procedure_type != self.instance.procedure_type
        ):
            remaining = ProcedureSpecialtyRouting.objects.filter(
                procedure_type=self.instance.procedure_type
            ).exclude(pk=self.instance.pk)
            if not remaining.exists():
                raise ValidationError(
                    f"Não é possível desvincular a última especialidade de "
                    f"{self.instance.procedure_type!r}."
                )
        return cleaned_data


@admin.register(ProcedureSpecialtyRouting)
class ProcedureSpecialtyRoutingAdmin(admin.ModelAdmin):  # type: ignore[type-arg]
    """Admin do roteamento M:N com bloqueio de remoção da última especialidade (R6)."""

    form = ProcedureSpecialtyRoutingAdminForm
    list_display = ("procedure_type", "specialty")
    list_filter = ("specialty", "procedure_type")
    search_fields = ("procedure_type", "specialty__name")
    ordering = ("procedure_type", "specialty__name")

    def delete_model(self, request: HttpRequest, obj: ProcedureSpecialtyRouting) -> None:
        remaining = ProcedureSpecialtyRouting.objects.filter(
            procedure_type=obj.procedure_type
        ).exclude(pk=obj.pk)
        if not remaining.exists():
            raise ValidationError(
                f"Não é possível remover a última especialidade de {obj.procedure_type!r}."
            )
        super().delete_model(request, obj)

    def delete_queryset(
        self, request: HttpRequest, queryset: QuerySet[ProcedureSpecialtyRouting]
    ) -> None:
        affected_types = set(queryset.values_list("procedure_type", flat=True))
        selected_pks = set(queryset.values_list("pk", flat=True))
        for procedure_type in sorted(affected_types):
            remaining = ProcedureSpecialtyRouting.objects.filter(
                procedure_type=procedure_type
            ).exclude(pk__in=selected_pks)
            if not remaining.exists():
                raise ValidationError(
                    f"Não é possível remover todas as especialidades de {procedure_type!r}."
                )
        super().delete_queryset(request, queryset)

    def delete_view(
        self,
        request: HttpRequest,
        object_id: str,
        extra_context: dict[str, Any] | None = None,
    ) -> HttpResponse:
        try:
            return super().delete_view(request, object_id, extra_context=extra_context)
        except ValidationError as exc:
            self.message_user(request, "; ".join(exc.messages), level=messages.ERROR)
            change_url = reverse("admin:cases_procedurespecialtyrouting_change", args=[object_id])
            return HttpResponseRedirect(change_url)

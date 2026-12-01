"""Testes unitários da seção ``exames`` em ``apps/cases/presentation.py`` (slice 003, R1–R2)."""

from __future__ import annotations

import pytest

from apps.cases.presentation import build_structure_sections


def _exames_section_lines(structured: object) -> list[str]:
    """Extrai as linhas da seção ``exames`` de ``build_structure_sections``."""
    sections = build_structure_sections(structured)
    exames_section = next(section for section in sections if section["key"] == "exames")
    raw_lines = exames_section["lines"]
    assert isinstance(raw_lines, list)
    return [str(line) for line in raw_lines]


class TestBuildStructureSectionsTrackedExams:
    """R1: ordenação decrescente, formatação pt-BR, filtro de ausência e status."""

    def test_orders_most_recent_first_with_day_and_datetime(self) -> None:
        structured: dict[str, object] = {
            "exames_realizados": [
                {
                    "exam_name": "Creatinina",
                    "result_value": "1,4 mg/dL",
                    "exam_datetime_iso": "2026-11-10",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Plaquetas",
                    "result_value": "95.000/mm³",
                    "exam_datetime_iso": "2026-11-28T08:30:00",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Hemoglobina",
                    "result_value": "10,2 g/dL",
                    "exam_datetime_iso": "2026-11-20",
                    "status": "confirmado",
                },
            ],
            "exames": {
                "platelets": {"status": "confirmado", "value": 80000, "unit": "/mm³"},
            },
        }

        lines = _exames_section_lines(structured)

        assert lines == [
            "Plaquetas: 95.000/mm³ (data: 28/11/2026 08:30)",
            "Hemoglobina: 10,2 g/dL (data: 20/11/2026)",
            "Creatinina: 1,4 mg/dL (data: 10/11/2026)",
        ]

    def test_undated_and_invalid_dates_appear_last_without_raising(self) -> None:
        structured: dict[str, object] = {
            "exames_realizados": [
                {
                    "exam_name": "Ecocardiograma",
                    "result_value": "FE 55%",
                    "exam_datetime_iso": None,
                    "status": "confirmado",
                },
                {
                    "exam_name": "Creatinina",
                    "result_value": "1,8 mg/dL",
                    "exam_datetime_iso": "2026-11-25",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Ureia",
                    "result_value": "48 mg/dL",
                    "exam_datetime_iso": "25/11/2026",
                    "status": "confirmado",
                },
            ]
        }

        lines = _exames_section_lines(structured)

        assert lines == [
            "Creatinina: 1,8 mg/dL (data: 25/11/2026)",
            "Ecocardiograma: FE 55% (sem data no laudo)",
            "Ureia: 48 mg/dL (sem data no laudo)",
        ]

    def test_filters_absent_and_nao_informado_and_blank_fields(self) -> None:
        structured: dict[str, object] = {
            "exames_realizados": [
                {
                    "exam_name": "INR",
                    "result_value": "Sem exame",
                    "exam_datetime_iso": "2026-11-28",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Potássio",
                    "result_value": "4,2 mEq/L",
                    "exam_datetime_iso": "2026-11-28",
                    "status": "nao_informado",
                },
                {
                    "exam_name": "   ",
                    "result_value": "100",
                    "exam_datetime_iso": "2026-11-28",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Glicemia",
                    "result_value": "",
                    "exam_datetime_iso": "2026-11-28",
                    "status": "confirmado",
                },
                {
                    "exam_name": "Creatinina",
                    "result_value": "1,2 mg/dL",
                    "exam_datetime_iso": "2026-11-26",
                    "status": "confirmado",
                },
            ]
        }

        lines = _exames_section_lines(structured)

        assert lines == ["Creatinina: 1,2 mg/dL (data: 26/11/2026)"]

    def test_appends_non_confirmed_status_suffix(self) -> None:
        structured: dict[str, object] = {
            "exames_realizados": [
                {
                    "exam_name": "AngioTC",
                    "result_value": "Estenose provável",
                    "exam_datetime_iso": "2026-11-24",
                    "status": "incerto",
                },
                {
                    "exam_name": "Doppler",
                    "result_value": "Oclusão femoral",
                    "exam_datetime_iso": None,
                    "status": "incerto",
                },
            ]
        }

        lines = _exames_section_lines(structured)

        assert lines == [
            "AngioTC: Estenose provável (data: 24/11/2026) (incerto)",
            "Doppler: Oclusão femoral (sem data no laudo) (incerto)",
        ]


class TestBuildStructureSectionsExamsFallback:
    """R2: retrocompatibilidade com ``structured['exames']`` em casos históricos."""

    def test_historical_case_without_exames_realizados_uses_exames_dict(self) -> None:
        structured: dict[str, object] = {
            "exames": {
                "platelets": {"status": "confirmado", "value": 80000, "unit": "/mm³"},
                "inr": {"status": "nao_informado", "value": None, "unit": None},
                "creatinine": {"status": "incerto", "value": 1.6, "unit": "mg/dL"},
            }
        }

        lines = _exames_section_lines(structured)

        assert lines == [
            "Plaquetas: 80000 /mm³",
            "Creatinina: 1.6 mg/dL (incerto)",
        ]

    @pytest.mark.parametrize(
        "raw_tracked",
        [
            None,
            "invalido",
            {},
            [],
            [{"exam_name": "INR", "result_value": "Não realizado", "status": "confirmado"}],
            [{"exam_name": "INR", "result_value": "1,1", "status": "nao_informado"}],
            [{"exam_name": "", "result_value": "1,1", "status": "confirmado"}],
        ],
    )
    def test_non_list_or_empty_after_filtering_falls_back_to_exames(
        self, raw_tracked: object
    ) -> None:
        structured: dict[str, object] = {
            "exames_realizados": raw_tracked,
            "exames": {
                "hemoglobin": {"status": "confirmado", "value": 11.5, "unit": "g/dL"},
            },
        }

        lines = _exames_section_lines(structured)

        assert lines == ["Hemoglobina: 11.5 g/dL"]

"""Testes unitários do módulo puro ``apps/cases/exam_ordering.py`` (slice 001, R1)."""

from __future__ import annotations

import copy

import pytest

from apps.cases.exam_ordering import (
    format_exam_datetime,
    is_absent_exam_result,
    sort_tracked_exams_most_recent_first,
)


class TestIsAbsentExamResult:
    """Normalização e detecção conservadora de ausência de exame."""

    @pytest.mark.parametrize(
        "raw",
        [
            "sem exame",
            "Sem Exames",
            "  NÃO REALIZADO  ",
            "Não   realizada",
            "não consta",
            "AUSENTE",
            "sem laudo",
            "Sem   resultado",
        ],
    )
    def test_detects_absent_indicators(self, raw: str) -> None:
        assert is_absent_exam_result(raw) is True

    @pytest.mark.parametrize(
        "raw",
        [
            "1,8 mg/dL",
            "Normal",
            "Sem alterações agudas",
            "Sem sinais de trombose venosa profunda",
            "",
            "   ",
            None,
            123,
        ],
    )
    def test_does_not_flag_real_results_or_non_strings(self, raw: object) -> None:
        assert is_absent_exam_result(raw) is False


class TestFormatExamDatetime:
    """Formatação ISO tolerante → pt-BR."""

    @pytest.mark.parametrize(
        ("raw", "expected"),
        [
            ("2026-11-28", "28/11/2026"),
            ("2026-11-28T08:30:00", "28/11/2026 08:30"),
            ("2026-11-28T08:30:00Z", "28/11/2026 08:30"),
            ("2026-11-28T08:30:00-03:00", "28/11/2026 08:30"),
            ("2026-11-28T08:30", "28/11/2026 08:30"),
            ("  2026-11-28  ", "28/11/2026"),
        ],
    )
    def test_formats_valid_iso_datetimes(self, raw: str, expected: str) -> None:
        assert format_exam_datetime(raw) == expected

    @pytest.mark.parametrize("raw", [None, "", "   ", "data inválida", "28/11/2026", 20261128])
    def test_invalid_or_empty_returns_empty_string_without_raising(self, raw: object) -> None:
        assert format_exam_datetime(raw) == ""


class TestSortTrackedExamsMostRecentFirst:
    """Filtragem de ausência, ordenação decrescente, estabilidade e imutabilidade."""

    def test_orders_most_recent_first_with_undated_and_invalid_last(self) -> None:
        entries: list[object] = [
            {"exam_name": "Creatinina", "result_value": "1,4", "exam_datetime_iso": "2026-11-10"},
            {"exam_name": "Ecocardiograma", "result_value": "FE 55%", "exam_datetime_iso": None},
            {
                "exam_name": "Creatinina",
                "result_value": "2,1",
                "exam_datetime_iso": "2026-11-28T09:15:00-03:00",
            },
            {
                "exam_name": "Hemoglobina",
                "result_value": "10,2",
                "exam_datetime_iso": "2026-11-20",
            },
            {
                "exam_name": "Ureia",
                "result_value": "45",
                "exam_datetime_iso": "data-invalida",
            },
        ]
        snapshot = copy.deepcopy(entries)

        result = sort_tracked_exams_most_recent_first(entries)

        assert [item["exam_name"] for item in result] == [
            "Creatinina",
            "Hemoglobina",
            "Creatinina",
            "Ecocardiograma",
            "Ureia",
        ]
        assert [item["exam_datetime_iso"] for item in result[:3]] == [
            "2026-11-28T09:15:00-03:00",
            "2026-11-20",
            "2026-11-10",
        ]
        assert entries == snapshot

    def test_discards_non_dicts_nao_informado_and_absent_results(self) -> None:
        entries: list[object] = [
            "not-a-dict",
            None,
            {
                "exam_name": "INR",
                "result_value": "1,2",
                "status": "nao_informado",
                "exam_datetime_iso": "2026-11-29",
            },
            {
                "exam_name": "Doppler",
                "result_value": "Não realizado",
                "status": "confirmado",
                "exam_datetime_iso": "2026-11-29",
            },
            {
                "exam_name": "Potássio",
                "result_value": "Sem laudo",
                "status": "confirmado",
                "exam_datetime_iso": "2026-11-28",
            },
            {
                "exam_name": "Plaquetas",
                "result_value": "180.000/mm3",
                "status": "confirmado",
                "exam_datetime_iso": "2026-11-25",
            },
        ]

        result = sort_tracked_exams_most_recent_first(entries)

        assert len(result) == 1
        assert result[0]["exam_name"] == "Plaquetas"

    def test_preserves_relative_order_on_date_ties_and_mixes_aware_and_naive(self) -> None:
        entries: list[object] = [
            {"exam_name": "Exame A", "result_value": "1", "exam_datetime_iso": "2026-11-28"},
            {"exam_name": "Exame B", "result_value": "2", "exam_datetime_iso": "2026-11-28"},
            {
                "exam_name": "Exame C",
                "result_value": "3",
                "exam_datetime_iso": "2026-11-28T14:00:00Z",
            },
            {
                "exam_name": "Exame D",
                "result_value": "4",
                "exam_datetime_iso": "2026-11-28T10:00:00",
            },
        ]

        result = sort_tracked_exams_most_recent_first(entries)

        assert [item["exam_name"] for item in result] == [
            "Exame C",
            "Exame D",
            "Exame A",
            "Exame B",
        ]

    def test_returned_dicts_are_shallow_copies_not_mutating_input(self) -> None:
        original = {"exam_name": "K", "result_value": "4,2", "exam_datetime_iso": "2026-11-20"}
        result = sort_tracked_exams_most_recent_first([original])
        result[0]["result_value"] = "mutated"
        assert original["result_value"] == "4,2"

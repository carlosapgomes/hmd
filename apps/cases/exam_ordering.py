"""Helpers puros para filtragem, formatação e ordenação de exames realizados.

Módulo sem I/O e sem dependências de ``apps/pipeline/``, ``apps/doctor/``,
``apps/dashboard/`` ou ``apps/anonymization/`` (design D2, slice 001).
"""

from __future__ import annotations

import unicodedata
from collections.abc import Sequence
from datetime import UTC, date, datetime
from typing import Any

_ABSENT_EXAM_INDICATORS: frozenset[str] = frozenset(
    {
        "sem exame",
        "sem exames",
        "nao realizado",
        "nao realizada",
        "nao consta",
        "ausente",
        "sem laudo",
        "sem resultado",
    }
)


def _normalize_text(value: str) -> str:
    """Remove acentos, normaliza caixa e colapsa espaços."""
    stripped = value.strip().lower()
    decomposed = unicodedata.normalize("NFKD", stripped)
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return " ".join(without_accents.split())


def is_absent_exam_result(value: object) -> bool:
    """Retorna True se o texto indicar ausência de exame de forma conservadora."""
    if not isinstance(value, str):
        return False
    normalized = _normalize_text(value)
    return normalized in _ABSENT_EXAM_INDICATORS


def _parse_iso_exam_datetime(value: object) -> tuple[datetime, bool] | None:
    """Faz parse tolerante de ISO 8601; retorna ``(dt_utc, has_time)`` ou ``None``."""
    if not isinstance(value, str):
        return None
    text = value.strip()
    if not text:
        return None

    has_time = "T" in text or "t" in text
    try:
        if has_time:
            parsed = datetime.fromisoformat(text)
            dt_utc = (
                parsed.astimezone(UTC) if parsed.tzinfo is not None else parsed.replace(tzinfo=UTC)
            )
            return dt_utc, True
        parsed_date = date.fromisoformat(text)
    except ValueError:
        return None

    return datetime(parsed_date.year, parsed_date.month, parsed_date.day, tzinfo=UTC), False


def format_exam_datetime(value: object) -> str:
    """Formata data/hora ISO para pt-BR (``DD/MM/AAAA`` ou ``DD/MM/AAAA HH:MM``)."""
    parsed = _parse_iso_exam_datetime(value)
    if parsed is None:
        return ""
    dt_utc, has_time = parsed
    if has_time:
        # Preserva a hora local informada no ISO quando houver offset, sem converter para UTC.
        raw_dt = datetime.fromisoformat(str(value).strip())
        return raw_dt.strftime("%d/%m/%Y %H:%M")
    return dt_utc.strftime("%d/%m/%Y")


def _sort_key(entry: dict[str, Any]) -> tuple[int, int, int, int, int, int, int, int]:
    """Chave estável: datas válidas em ordem decrescente; sem data/inválida ao final."""
    parsed = _parse_iso_exam_datetime(entry.get("exam_datetime_iso"))
    if parsed is None:
        return (1, 0, 0, 0, 0, 0, 0, 0)
    dt_utc, _ = parsed
    return (
        0,
        -dt_utc.year,
        -dt_utc.month,
        -dt_utc.day,
        -dt_utc.hour,
        -dt_utc.minute,
        -dt_utc.second,
        -dt_utc.microsecond,
    )


def sort_tracked_exams_most_recent_first(entries: Sequence[object]) -> list[dict[str, Any]]:
    """Filtra ausência/não-informado e ordena exames dos mais recentes para os mais antigos.

    Não muta a sequência nem os dicionários de entrada.
    """
    filtered: list[dict[str, Any]] = []
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        if entry.get("status") == "nao_informado":
            continue
        if is_absent_exam_result(entry.get("result_value")):
            continue
        filtered.append(dict(entry))

    return sorted(filtered, key=_sort_key)

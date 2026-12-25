"""Testes unitários puros para ``apps/pipeline/flex_retry.py`` (slice 002, R2).

Sem banco, sem rede e sem I/O externo: valida inicialização/reset do estado
``flex_retry``, orçamento dinâmico de timeout, tabela de backoff
``(60, 120, 240, 300)``, limite de SLA, promoção automática para ``standard``
e comportamento pós-fallback (1 retry curto de 30 s antes da falha).
"""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

import pytest

from apps.pipeline.flex_retry import (
    FLEX_RETRY_BACKOFF_SECONDS,
    FlexRetryState,
    compute_flex_backoff_delay,
    compute_flex_call_timeout,
    decide_on_transient_failure,
    evaluate_stage_budget,
    load_or_init_flex_retry_state,
    with_flex_retry_state,
)

T0 = datetime(2026, 12, 25, 12, 0, 0, tzinfo=UTC)


def test_load_or_init_initializes_when_missing_or_completed() -> None:
    state, changed = load_or_init_flex_retry_state(None, now=T0)
    assert changed is True
    assert state == FlexRetryState(
        started_at=T0,
        attempts=0,
        standard_attempts=0,
        fallback_active=False,
        completed=False,
    )

    later = T0 + timedelta(minutes=20)
    completed_meta = {
        "flex_retry": {
            "started_at": T0.isoformat(),
            "attempts": 3,
            "standard_attempts": 1,
            "fallback_active": True,
            "completed": True,
        }
    }
    reset_state, reset_changed = load_or_init_flex_retry_state(completed_meta, now=later)
    assert reset_changed is True
    assert reset_state == FlexRetryState(
        started_at=later,
        attempts=0,
        standard_attempts=0,
        fallback_active=False,
        completed=False,
    )


def test_load_or_init_preserves_active_cycle() -> None:
    later = T0 + timedelta(minutes=3)
    active_meta = {
        "flex_retry": {
            "started_at": T0.isoformat(),
            "attempts": 2,
            "standard_attempts": 0,
            "fallback_active": False,
            "completed": False,
        }
    }
    state, changed = load_or_init_flex_retry_state(active_meta, now=later)
    assert changed is False
    assert state.started_at == T0
    assert state.attempts == 2
    assert state.standard_attempts == 0
    assert state.fallback_active is False
    assert state.completed is False


@pytest.mark.parametrize(
    ("remaining_sla", "flex_timeout", "expected"),
    [
        (900.0, 420, 420),
        (420.0, 420, 420),
        (250.9, 420, 250),
        (45.0, 420, 45),
        (10.0, 420, 30),
        (0.0, 420, 30),
    ],
)
def test_compute_flex_call_timeout_respects_floor_and_cap(
    remaining_sla: float, flex_timeout: int, expected: int
) -> None:
    assert compute_flex_call_timeout(remaining_sla, flex_timeout_seconds=flex_timeout) == expected


@pytest.mark.parametrize(
    ("attempt", "remaining_sla", "expected"),
    [
        (1, 800.0, 60),
        (2, 800.0, 120),
        (3, 800.0, 240),
        (4, 800.0, 300),
        (5, 800.0, 300),
        (2, 95.0, 65),
        (1, 32.0, 5),
    ],
)
def test_compute_flex_backoff_delay_uses_table_and_clamps_to_remaining_sla(
    attempt: int, remaining_sla: float, expected: int
) -> None:
    assert FLEX_RETRY_BACKOFF_SECONDS == (60, 120, 240, 300)
    assert compute_flex_backoff_delay(attempt, remaining_sla=remaining_sla) == expected


def test_evaluate_stage_budget_promotes_to_standard_when_remaining_sla_below_30s() -> None:
    state = FlexRetryState(started_at=T0)
    budget = evaluate_stage_budget(
        state,
        now=T0 + timedelta(seconds=875),
        sla_seconds=900,
        flex_timeout_seconds=420,
        standard_timeout_seconds=120,
        fallback_enabled=True,
    )
    assert budget.service_tier == "standard"
    assert budget.timeout_seconds == 120
    assert budget.activated_fallback is True
    assert budget.state.fallback_active is True

    # Segunda avaliação já com fallback_active=True não reativa fallback.
    second = evaluate_stage_budget(
        budget.state,
        now=T0 + timedelta(seconds=880),
        sla_seconds=900,
        flex_timeout_seconds=420,
        standard_timeout_seconds=120,
        fallback_enabled=True,
    )
    assert second.service_tier == "standard"
    assert second.activated_fallback is False


def test_evaluate_stage_budget_keeps_flex_when_fallback_disabled() -> None:
    state = FlexRetryState(started_at=T0)
    budget = evaluate_stage_budget(
        state,
        now=T0 + timedelta(seconds=880),
        sla_seconds=900,
        flex_timeout_seconds=420,
        standard_timeout_seconds=120,
        fallback_enabled=False,
    )
    assert budget.service_tier == "flex"
    assert budget.timeout_seconds == 30
    assert budget.activated_fallback is False
    assert budget.state.fallback_active is False


def test_decide_on_transient_failure_schedules_backoff_then_fallback_then_short_retry() -> None:
    state = FlexRetryState(started_at=T0)

    # Tentativa 1 dentro do SLA → 60s
    d1 = decide_on_transient_failure(
        state,
        now=T0 + timedelta(seconds=100),
        sla_seconds=900,
        fallback_enabled=True,
    )
    assert d1.action == "retry"
    assert d1.service_tier == "flex"
    assert d1.delay_seconds == 60
    assert d1.attempt == 1
    assert d1.state.attempts == 1

    # Tentativa 2 perto do limite de SLA → 800 + 120 >= 900 → fallback imediato
    d2 = decide_on_transient_failure(
        d1.state,
        now=T0 + timedelta(seconds=800),
        sla_seconds=900,
        fallback_enabled=True,
    )
    assert d2.action == "fallback"
    assert d2.service_tier == "standard"
    assert d2.activated_fallback is True
    assert d2.state.fallback_active is True
    assert d2.state.attempts == 2

    # Primeira falha em standard pós-fallback → 1 retry curto (30s)
    d3 = decide_on_transient_failure(
        d2.state,
        now=T0 + timedelta(seconds=810),
        sla_seconds=900,
        fallback_enabled=True,
    )
    assert d3.action == "retry"
    assert d3.service_tier == "standard"
    assert d3.delay_seconds == 30
    assert d3.attempt == 1
    assert d3.state.standard_attempts == 1

    # Segunda falha em standard pós-fallback → falha definitiva
    d4 = decide_on_transient_failure(
        d3.state,
        now=T0 + timedelta(seconds=845),
        sla_seconds=900,
        fallback_enabled=True,
    )
    assert d4.action == "fail"
    assert d4.service_tier == "standard"


def test_decide_on_transient_failure_fails_when_sla_exceeded_and_fallback_disabled() -> None:
    state = FlexRetryState(started_at=T0)
    decision = decide_on_transient_failure(
        state,
        now=T0 + timedelta(seconds=860),
        sla_seconds=900,
        fallback_enabled=False,
    )
    assert decision.action == "fail"
    assert decision.state.fallback_active is False


def test_with_flex_retry_state_preserves_other_keys_and_marks_fallback_used() -> None:
    state = FlexRetryState(
        started_at=T0,
        attempts=2,
        standard_attempts=0,
        fallback_active=True,
        completed=True,
    )
    merged = with_flex_retry_state(
        {"provider": "gemini", "llm1": {"model": "m", "service_tier": "standard"}},
        state,
        flex_fallback_used=True,
    )
    assert merged["provider"] == "gemini"
    assert merged["llm1"] == {"model": "m", "service_tier": "standard"}
    assert merged["flex_fallback_used"] is True
    assert merged["flex_retry"] == {
        "started_at": T0.isoformat(),
        "attempts": 2,
        "standard_attempts": 0,
        "fallback_active": True,
        "completed": True,
    }

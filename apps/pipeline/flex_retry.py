"""Lógica pura de estado, SLA, backoff e fallback do tier Flex (slice 002, R2).

Sem acesso a banco, rede ou fila: calcula orçamento dinâmico de timeout,
backoff ``(60, 120, 240, 300)`` limitado ao SLA restante, promoção imediata
para ``standard`` ao esgotar o SLA e o retry curto único pós-fallback.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from typing import Literal

FLEX_RETRY_METADATA_KEY = "flex_retry"
FLEX_FALLBACK_USED_METADATA_KEY = "flex_fallback_used"

FLEX_RETRY_BACKOFF_SECONDS: tuple[int, ...] = (60, 120, 240, 300)
MIN_FLEX_CALL_TIMEOUT_SECONDS = 30
MIN_REMAINING_SLA_FOR_FLEX_SECONDS = 30.0
MIN_RETRY_DELAY_SECONDS = 5
STANDARD_FALLBACK_RETRY_DELAY_SECONDS = 30


@dataclass(frozen=True)
class FlexRetryState:
    """Estado serializado em ``Case.llm_execution_metadata['flex_retry']``."""

    started_at: datetime
    attempts: int = 0
    standard_attempts: int = 0
    fallback_active: bool = False
    completed: bool = False

    def to_dict(self) -> dict[str, object]:
        """Serializa o estado técnico para persistência no JSONField do caso."""
        return {
            "started_at": self.started_at.isoformat(),
            "attempts": self.attempts,
            "standard_attempts": self.standard_attempts,
            "fallback_active": self.fallback_active,
            "completed": self.completed,
        }


@dataclass(frozen=True)
class StageBudget:
    """Orçamento resolvido antes de cada chamada LLM no modo Flex."""

    service_tier: Literal["flex", "standard"]
    timeout_seconds: int
    elapsed_seconds: float
    remaining_sla_seconds: float
    activated_fallback: bool
    state: FlexRetryState


@dataclass(frozen=True)
class RetryDecision:
    """Decisão pura após ``LlmError(transient=True)`` no modo Flex."""

    action: Literal["retry", "fallback", "fail"]
    service_tier: Literal["flex", "standard"]
    delay_seconds: int
    attempt: int
    activated_fallback: bool
    elapsed_seconds: float
    remaining_sla_seconds: float
    state: FlexRetryState


def _non_negative_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        return 0
    return max(0, value)


def load_or_init_flex_retry_state(
    metadata: Mapping[str, object] | None,
    *,
    now: datetime,
) -> tuple[FlexRetryState, bool]:
    """Carrega ``flex_retry`` ativo ou inicia/reseta um ciclo com ``started_at=now``.

    Retorna ``(state, initialized_or_reset)``.
    """
    fresh = FlexRetryState(started_at=now)
    if not isinstance(metadata, Mapping):
        return fresh, True
    raw = metadata.get(FLEX_RETRY_METADATA_KEY)
    if not isinstance(raw, Mapping):
        return fresh, True
    if raw.get("completed") is True:
        return fresh, True

    raw_started_at = raw.get("started_at")
    if not isinstance(raw_started_at, str) or not raw_started_at.strip():
        return fresh, True
    try:
        parsed_started_at = datetime.fromisoformat(raw_started_at)
    except ValueError:
        return fresh, True
    if parsed_started_at.tzinfo is None:
        parsed_started_at = parsed_started_at.replace(tzinfo=now.tzinfo or UTC)

    return (
        FlexRetryState(
            started_at=parsed_started_at,
            attempts=_non_negative_int(raw.get("attempts")),
            standard_attempts=_non_negative_int(raw.get("standard_attempts")),
            fallback_active=bool(raw.get("fallback_active", False)),
            completed=False,
        ),
        False,
    )


def mark_flex_completed(state: FlexRetryState) -> FlexRetryState:
    """Retorna cópia do estado marcada como concluída para o ciclo atual."""
    return replace(state, completed=True)


def compute_remaining_sla(
    state: FlexRetryState,
    *,
    now: datetime,
    sla_seconds: int,
) -> tuple[float, float]:
    """Retorna ``(elapsed_seconds, remaining_sla_seconds)`` não negativos."""
    elapsed = max(0.0, (now - state.started_at).total_seconds())
    remaining = max(0.0, float(sla_seconds) - elapsed)
    return elapsed, remaining


def compute_flex_call_timeout(
    remaining_sla: float,
    *,
    flex_timeout_seconds: int,
) -> int:
    """Calcula orçamento dinâmico de timeout da chamada Flex dentro do SLA."""
    return min(flex_timeout_seconds, max(MIN_FLEX_CALL_TIMEOUT_SECONDS, int(remaining_sla)))


def compute_flex_backoff_delay(
    attempt_number: int,
    *,
    remaining_sla: float,
) -> int:
    """Calcula backoff progressivo limitado para preservar janela mínima de 30s."""
    index = min(max(1, attempt_number) - 1, len(FLEX_RETRY_BACKOFF_SECONDS) - 1)
    raw_delay = FLEX_RETRY_BACKOFF_SECONDS[index]
    sla_cap = max(MIN_RETRY_DELAY_SECONDS, int(remaining_sla - MIN_REMAINING_SLA_FOR_FLEX_SECONDS))
    return min(raw_delay, sla_cap)


def evaluate_stage_budget(
    state: FlexRetryState,
    *,
    now: datetime,
    sla_seconds: int,
    flex_timeout_seconds: int,
    standard_timeout_seconds: int,
    fallback_enabled: bool,
) -> StageBudget:
    """Avalia tier e timeout antes de iniciar ``LLM1`` ou ``LLM2``."""
    elapsed, remaining_sla = compute_remaining_sla(state, now=now, sla_seconds=sla_seconds)
    if state.fallback_active:
        return StageBudget(
            service_tier="standard",
            timeout_seconds=standard_timeout_seconds,
            elapsed_seconds=elapsed,
            remaining_sla_seconds=remaining_sla,
            activated_fallback=False,
            state=state,
        )
    if fallback_enabled and remaining_sla < MIN_REMAINING_SLA_FOR_FLEX_SECONDS:
        promoted = replace(state, fallback_active=True)
        return StageBudget(
            service_tier="standard",
            timeout_seconds=standard_timeout_seconds,
            elapsed_seconds=elapsed,
            remaining_sla_seconds=remaining_sla,
            activated_fallback=True,
            state=promoted,
        )
    return StageBudget(
        service_tier="flex",
        timeout_seconds=compute_flex_call_timeout(
            remaining_sla, flex_timeout_seconds=flex_timeout_seconds
        ),
        elapsed_seconds=elapsed,
        remaining_sla_seconds=remaining_sla,
        activated_fallback=False,
        state=state,
    )


def decide_on_transient_failure(
    state: FlexRetryState,
    *,
    now: datetime,
    sla_seconds: int,
    fallback_enabled: bool,
) -> RetryDecision:
    """Decide entre retry agendado, fallback imediato para standard ou falha."""
    elapsed, remaining_sla = compute_remaining_sla(state, now=now, sla_seconds=sla_seconds)
    if state.fallback_active:
        if state.standard_attempts == 0:
            next_state = replace(state, standard_attempts=1)
            return RetryDecision(
                action="retry",
                service_tier="standard",
                delay_seconds=STANDARD_FALLBACK_RETRY_DELAY_SECONDS,
                attempt=1,
                activated_fallback=False,
                elapsed_seconds=elapsed,
                remaining_sla_seconds=remaining_sla,
                state=next_state,
            )
        return RetryDecision(
            action="fail",
            service_tier="standard",
            delay_seconds=0,
            attempt=state.standard_attempts,
            activated_fallback=False,
            elapsed_seconds=elapsed,
            remaining_sla_seconds=remaining_sla,
            state=state,
        )

    next_attempt = state.attempts + 1
    index = min(next_attempt - 1, len(FLEX_RETRY_BACKOFF_SECONDS) - 1)
    raw_delay = FLEX_RETRY_BACKOFF_SECONDS[index]
    if elapsed + raw_delay >= sla_seconds or remaining_sla < MIN_REMAINING_SLA_FOR_FLEX_SECONDS:
        if fallback_enabled:
            promoted = replace(state, attempts=next_attempt, fallback_active=True)
            return RetryDecision(
                action="fallback",
                service_tier="standard",
                delay_seconds=0,
                attempt=next_attempt,
                activated_fallback=True,
                elapsed_seconds=elapsed,
                remaining_sla_seconds=remaining_sla,
                state=promoted,
            )
        failed = replace(state, attempts=next_attempt)
        return RetryDecision(
            action="fail",
            service_tier="flex",
            delay_seconds=0,
            attempt=next_attempt,
            activated_fallback=False,
            elapsed_seconds=elapsed,
            remaining_sla_seconds=remaining_sla,
            state=failed,
        )

    delay = compute_flex_backoff_delay(next_attempt, remaining_sla=remaining_sla)
    retried = replace(state, attempts=next_attempt)
    return RetryDecision(
        action="retry",
        service_tier="flex",
        delay_seconds=delay,
        attempt=next_attempt,
        activated_fallback=False,
        elapsed_seconds=elapsed,
        remaining_sla_seconds=remaining_sla,
        state=retried,
    )


def with_flex_retry_state(
    metadata: Mapping[str, object] | None,
    state: FlexRetryState,
    *,
    flex_fallback_used: bool | None = None,
    clear_fallback_used: bool = False,
) -> dict[str, object]:
    """Retorna cópia de ``llm_execution_metadata`` com ``flex_retry`` atualizado."""
    updated: dict[str, object] = dict(metadata) if isinstance(metadata, Mapping) else {}
    updated[FLEX_RETRY_METADATA_KEY] = state.to_dict()
    if clear_fallback_used:
        updated.pop(FLEX_FALLBACK_USED_METADATA_KEY, None)
    if flex_fallback_used is not None:
        updated[FLEX_FALLBACK_USED_METADATA_KEY] = flex_fallback_used
    return updated


def resolve_effective_service_tier(
    client: object,
    *,
    provider: str,
    configured_gemini_tier: str = "",
    service_tier: str | None = None,
) -> str:
    """Resolve o ``service_tier`` efetivo para registro técnico sem alterar legado."""
    if service_tier is not None:
        return service_tier.strip().lower() or "standard"
    client_tier = getattr(client, "service_tier", None)
    if isinstance(client_tier, str) and client_tier.strip():
        return client_tier.strip().lower()
    if provider == "gemini":
        configured = configured_gemini_tier.strip().lower()
        if configured:
            return configured
    return "standard"

"""LLM2: sumarização com policy determinística prevalecendo (slice 006, R1, D8).

Serviço ``run_llm2_summarization`` (R1): tipos = **declarados** (reconciliados —
bypass preserva declarado, D5); monta a **visão estruturada** = cópia efêmera
do ``structured_data`` filtrada pelos tipos (padrão ``_build_llm2_structured_data_view``
do ats-web) + o ``policy_result`` persistido (slice 005) + os resumos de
prior-case (motivo pré-anonimizado pelo slice 005); aplica o **assert de tokens
RECURSIVO** sobre o payload serializado (nenhum valor real do ``pseudonym_map``
do caso E dos mapas dos casos prévios); monta os prompts ``llm2`` (slice 003,
placeholders via ``str.replace`` — nunca ``.format``); faz **uma chamada** com
``response_format`` strict (schema Llm2, slice 002), language guard pt-BR e
**retry corretivo único** (regime do 004); falha esgotada → levanta
``LlmPipelineError("llm2_<motivo>")`` — **o serviço nunca transiciona**: o
orquestrador é o único dono do ``fail_processing`` (D4/D8).

Sucesso → **reconciliação final**: por procedimento, ``policy.recomendacao ==
recusar`` ⇒ sugestão final ``recusar`` com os motivos da policy (o LLM não
suaviza); agregado do caso (consultivo) = **qualquer procedimento com sugestão
final recusar ⇒ agregado recusa com os motivos somados** (definição HMD; o
``strictest_global_support`` do ats-web referia-se apenas ao suporte anestésico
e não se aplica — correção do review). Persiste ``Case.summary_text`` +
``Case.suggested_action`` + evento enxuto ``CASE_LLM2_COMPLETED``.
"""

from __future__ import annotations

import copy
import json
import logging
from collections.abc import Sequence
from collections.abc import Set as AbstractSet
from dataclasses import dataclass
from typing import TYPE_CHECKING, Any, Literal

from django.conf import settings
from django.db import transaction
from pydantic import ValidationError as PydanticValidationError

from apps.cases.events import CaseEventType
from apps.cases.exam_ordering import sort_tracked_exams_most_recent_first
from apps.cases.models import ActorType, Case, CaseEvent, CaseStatus
from apps.cases.procedure_catalog import UNCATALOGED_PROCEDURE_TYPE, get_procedure_group
from apps.cases.procedure_review import (
    REASON_ANONYMIZATION_MISSING,
    REASON_ANONYMIZED_MISMATCH,
    REASON_MAP_MISMATCH,
    REASON_SOURCE_CHANGED,
    REASON_SOURCE_UNAVAILABLE,
    anonymized_text_digest_for_case,
    get_valid_confirmation,
    has_procedure_review_marker,
    latest_confirmation_validity,
    pseudonym_map_digest_for_case,
    record_review_invalidated,
    source_fingerprint_for_case,
)
from apps.cases.procedures import get_declared_procedure_types
from apps.llm.services import build_case_prompts, prompt_usage
from apps.pipeline.flex_retry import resolve_effective_service_tier
from apps.pipeline.json_parser import LlmJsonParseError, decode_llm_json_object
from apps.pipeline.llm import (
    LlmClient,
    LlmPipelineError,
    get_llm_client,
    resolve_llm_provider,
    resolve_stage_model,
)
from apps.pipeline.prior_case import PriorCaseSummary, lookup_prior_case_context
from apps.pipeline.ptbr_language_guard import collect_forbidden_terms
from apps.pipeline.schemas import normalize_schema_for_response_format
from apps.pipeline.schemas.blocks import PROCEDURE_SPECIFIC_BLOCKS
from apps.pipeline.schemas.llm2 import Llm2Response

if TYPE_CHECKING:
    from apps.accounts.models import User

logger = logging.getLogger(__name__)

# Motivo de falha das guardas (código da instrução corretiva do retry).
GuardReason = Literal["schema", "language"]

# Instruções corretivas do retry único (tipadas por falha). A resposta
# inválida anterior nunca é reenviada — só a instrução entra no user (D4/D8).
_RETRY_INSTRUCTION_BY_REASON: dict[GuardReason, str] = {
    "schema": (
        "Instrução de correção: a resposta anterior não seguiu o JSON schema "
        "fornecido. Retorne APENAS um objeto JSON válido que satisfaça "
        "exatamente o schema (sem campos extras, com todos os campos "
        "obrigatórios e os tipos corretos), produzindo exatamente um item por "
        "procedimento da lista fornecida — sem omitir, duplicar ou adicionar. "
        "Sem markdown."
    ),
    "language": (
        "Instrução de correção: a resposta anterior continha palavras em "
        "inglês nos campos narrativos. Reescreva TODO o texto narrativo em "
        "português brasileiro (pt-BR); não use palavras em inglês."
    ),
}

_FAILURE_MESSAGE_BY_REASON: dict[GuardReason, str] = {
    "schema": "resposta do LLM2 inválida após o retry corretivo (schema/conjunto).",
    "language": "resposta do LLM2 em outro idioma após o retry corretivo (pt-BR).",
}

_NO_PRIOR_CASE_TEXT = "Nenhum caso anterior localizado."


@dataclass(frozen=True)
class Llm2SummarizationResult:
    """Desfecho enxuto da sumarização para o caller (orquestrador 006)."""

    suggestions: dict[str, str]
    aggregate: str
    aggregate_reasons: list[str]
    retry_used: bool = False


# ── Guardas ────────────────────────────────────────────────────────────────


def _narrative_texts(artifact: dict[str, Any]) -> list[str]:
    """Campos textuais narrativos da resposta (strings com espaço)."""
    texts: list[str] = []

    def _collect(value: object) -> None:
        if isinstance(value, dict):
            for child in value.values():
                _collect(child)
        elif isinstance(value, list):
            for child in value:
                _collect(child)
        elif isinstance(value, str) and any(character.isspace() for character in value):
            texts.append(value)

    _collect(artifact)
    return texts


def _response_covers_declared(validated: Llm2Response, declared: Sequence[str]) -> bool:
    """Igualdade exata de conjuntos: um item por tipo declarado (D8)."""
    return sorted(item.procedure_type for item in validated.procedures) == sorted(declared)


def _decode_and_validate(
    raw_response: str,
    declared: Sequence[str],
    *,
    sem_recomendacao_types: AbstractSet[str] = frozenset(),
) -> tuple[Llm2Response | None, GuardReason | None]:
    """Parse tolerante + validação strict + igualdade de conjunto + language guard."""
    try:
        decoded = decode_llm_json_object(raw_response)
    except LlmJsonParseError:
        return None, "schema"
    try:
        validated = Llm2Response.model_validate(decoded)
    except PydanticValidationError:
        return None, "schema"
    if not _response_covers_declared(validated, declared):
        return None, "schema"
    if any(
        item.suggestion == "sem_recomendacao" and item.procedure_type not in sem_recomendacao_types
        for item in validated.procedures
    ):
        return None, "schema"
    artifact = validated.model_dump(mode="json")
    if collect_forbidden_terms(texts=_narrative_texts(artifact)):
        return None, "language"
    return validated, None


def _call_with_corrective_retry(
    client: LlmClient,
    model: str,
    messages: Sequence[dict[str, str]],
    json_schema: dict[str, Any],
    declared: Sequence[str],
    *,
    sem_recomendacao_types: AbstractSet[str] = frozenset(),
) -> tuple[Llm2Response, bool]:
    """Uma chamada + no máximo 1 retry corretivo tipado (regime do 004)."""
    raw_response = client.complete(model, list(messages), json_schema=json_schema)
    validated, failure = _decode_and_validate(
        raw_response, declared, sem_recomendacao_types=sem_recomendacao_types
    )
    if validated is not None:
        return validated, False
    assert failure is not None
    corrected = _append_instruction(messages, _RETRY_INSTRUCTION_BY_REASON[failure])
    retry_response = client.complete(model, corrected, json_schema=json_schema)
    validated, failure = _decode_and_validate(
        retry_response, declared, sem_recomendacao_types=sem_recomendacao_types
    )
    if validated is not None:
        return validated, True
    assert failure is not None
    raise LlmPipelineError(f"llm2_{failure}", _FAILURE_MESSAGE_BY_REASON[failure])


def _append_instruction(
    messages: Sequence[dict[str, str]],
    instruction: str,
) -> list[dict[str, str]]:
    """Anexa a instrução corretiva ao fim do user (nada da resposta anterior)."""
    appended: list[dict[str, str]] = []
    for message in messages:
        if message["role"] == "user":
            appended.append({"role": "user", "content": f"{message['content']}\n\n{instruction}"})
        else:
            appended.append({"role": "system", "content": message["content"]})
    return appended


# ── Montagem do payload (só tokens) ────────────────────────────────────────


def _build_structured_view(
    structured_data: dict[str, Any],
    declared: Sequence[str],
) -> dict[str, Any]:
    """Cópia efêmera do artefato LLM1 filtrada pelos tipos reconciliados.

    Reaproveita os itens originais (cópia profunda — nunca muta o artefato
    persistido): mantém a base comum e restringe a lista de procedimentos e os
    blocos específicos ao conjunto declarado (padrão ats-web).
    """
    types = set(declared)
    view = copy.deepcopy(structured_data)
    for block_key in PROCEDURE_SPECIFIC_BLOCKS:
        if block_key not in types and block_key in view:
            del view[block_key]
    pedido = view.get("pedido")
    if isinstance(pedido, dict):
        raw = pedido.get("procedimentos_solicitados")
        if isinstance(raw, list):
            pedido["procedimentos_solicitados"] = [
                procedure_type for procedure_type in raw if procedure_type in types
            ]
    raw_exams = view.get("exames_realizados")
    if isinstance(raw_exams, list):
        view["exames_realizados"] = sort_tracked_exams_most_recent_first(raw_exams)
    return view


def _prior_item(summary: PriorCaseSummary) -> dict[str, object]:
    """Item de prior-case para o prompt (resumo enxuto, motivo já anonimizado)."""
    return {
        "procedure_type": summary.procedure_type,
        "decided_at": summary.decided_at,
        "decision": summary.decision,
        "reason_anonymized": summary.reason_anonymized,
        "prior_denial_count": summary.prior_denial_count,
        "origin": summary.origin,
    }


def _lookup_prior_context(case: Case, declared: Sequence[str]) -> list[PriorCaseSummary]:
    """Resumos de prior-case por tipo declarado (ordem canônica da declaração)."""
    summaries: list[PriorCaseSummary] = []
    for procedure_type in declared:
        summary = lookup_prior_case_context(case, procedure_type)
        if summary is not None:
            summaries.append(summary)
    return summaries


def _review_context(case: Case) -> str | None:
    """Contexto técnico da confirmação para a LLM2 (D5/D7, sem PHI, sem justificativa).

    Só quando há confirmação vigente: para confirmação de grupo, nomeia o grupo
    confirmado (e explicita ausência de exame do grupo quando em
    ``sem_recomendacao``); para confirmação legada, nomeia o singleton.
    ``None`` = caminho automático (prompt histórico intacto).
    """
    effective, event = get_valid_confirmation(case)
    if effective is None or event is None:
        return None
    payload = event.payload
    if isinstance(payload, dict) and "confirmed_group" in payload:
        confirmed_group = str(payload["confirmed_group"])
        group_label = get_procedure_group(confirmed_group).label
        if effective == (UNCATALOGED_PROCEDURE_TYPE,):
            return (
                f"Contexto técnico: grupo confirmado após revisão humana: {group_label} "
                f"({confirmed_group}), sem exame catalogado do grupo detectado na nova "
                "extração (desfecho: sem recomendação). "
                "A confirmação não é indicação nem aprovação clínica; "
                "use os dados comuns disponíveis e explicite ausências; "
                "não invente itens ou evidências."
            )
        return (
            f"Contexto técnico: grupo confirmado após revisão humana: {group_label} "
            f"({confirmed_group}). "
            "A confirmação não é indicação nem aprovação clínica; "
            "use os dados comuns disponíveis e explicite ausências; "
            "não invente itens ou evidências."
        )
    if len(effective) != 1:
        return None
    return (
        f"Contexto técnico: procedimento confirmado após revisão humana: {effective[0]}. "
        "A confirmação não é indicação nem aprovação clínica; "
        "use os dados comuns disponíveis e explicite ausências; "
        "não invente itens ou evidências."
    )


def _render_messages(
    case: Case,
    declared: Sequence[str],
    view: dict[str, Any],
    prior_summaries: Sequence[PriorCaseSummary],
    review_context: str | None = None,
) -> list[dict[str, str]]:
    """Monta system+user do caso e substitui os placeholders via str.replace."""
    rendered: list[dict[str, str]] = []
    visao_json = json.dumps(view, ensure_ascii=False, sort_keys=True)
    policy_json = json.dumps(case.policy_result, ensure_ascii=False, sort_keys=True)
    if prior_summaries:
        prior_json = json.dumps(
            [_prior_item(summary) for summary in prior_summaries],
            ensure_ascii=False,
            sort_keys=True,
        )
    else:
        prior_json = _NO_PRIOR_CASE_TEXT
    for message in build_case_prompts("llm2", declared):
        if message["role"] == "user":
            content = message["content"]
            content = content.replace("{texto_anonimizado}", case.anonymized_text)
            content = content.replace("{visao_estruturada}", visao_json)
            content = content.replace("{policy}", policy_json)
            content = content.replace("{prior_case}", prior_json)
            if review_context is not None:
                content = f"{content}\n\n{review_context}"
            rendered.append({"role": "user", "content": content})
        else:
            rendered.append({"role": "system", "content": message["content"]})
    return rendered


def _prior_cases_for_assert(
    prior_summaries: Sequence[PriorCaseSummary],
) -> list[Case]:
    """Casos prévios casados (para a varredura de valores reais dos mapas)."""
    if not prior_summaries:
        return []
    prior_ids = [summary.prior_case_id for summary in prior_summaries]
    return list(Case.objects.filter(case_id__in=prior_ids))


def _assert_tokens_only(
    case: Case,
    serialized: str,
    prior_cases: Sequence[Case],
) -> None:
    """Assert de sanidade recursivo (R1/D8): nenhum valor real do mapa no payload.

    Varre o payload serializado contra os valores reais do ``pseudonym_map`` do
    caso E dos casos prévios (o motivo do prior-case entra pré-anonimizado pelo
    slice 005 — o assert é o backstop). Vazamento →
    ``LlmPipelineError("llm2_token_leak")`` sem persistir (fail-closed); a
    mensagem nunca carrega o valor vazado.
    """
    leaked_count = 0
    sources = [case, *prior_cases]
    for source in sources:
        for entry in source.pseudonym_map.values():
            if isinstance(entry, dict) and isinstance(entry.get("value"), str):
                real_value = entry["value"]
                if real_value and real_value in serialized:
                    leaked_count += 1
    if leaked_count:
        raise LlmPipelineError(
            "llm2_token_leak",
            "payload da sumarização contém valor(es) real(is) de pseudonym_map "
            "(PII) — resposta recusada e nada persistido.",
        )


# ── Reconciliação final (policy prevalece; agregado estrito) ───────────────


def _final_suggestions(
    validated: Llm2Response,
    policy_result: dict[str, dict[str, Any]],
    declared: Sequence[str],
) -> dict[str, dict[str, object]]:
    """Sugestão final por procedimento: policy recusa ⇒ recusa (o LLM não suaviza)."""
    llm_by_type = {item.procedure_type: item for item in validated.procedures}
    final: dict[str, dict[str, object]] = {}
    for procedure_type in declared:
        item = llm_by_type[procedure_type]
        policy = policy_result.get(procedure_type, {})
        if policy.get("recommendation") == "recomenda_recusar":
            motivos = policy.get("refusal_reasons")
            final[procedure_type] = {
                "suggestion": "recusar",
                "motivos": list(motivos) if isinstance(motivos, list) else [],
            }
        elif policy.get("recommendation") == "sem_recomendacao":
            final[procedure_type] = {
                "suggestion": "sem_recomendacao",
                "motivos": [],
            }
        else:
            final[procedure_type] = {
                "suggestion": item.suggestion,
                "motivos": list(item.motivos),
            }
    return final


def _aggregate(final_suggestions: dict[str, dict[str, object]]) -> dict[str, object]:
    """Agregado do caso (consultivo): qualquer recusa ⇒ recusa; senão sem_recomendacao se houver."""
    refused_reasons: list[str] = []
    any_refused = False
    has_sem_recomendacao = False
    for entry in final_suggestions.values():
        if entry["suggestion"] == "recusar":
            any_refused = True
            motivos = entry["motivos"]
            if isinstance(motivos, list):
                refused_reasons.extend(str(reason) for reason in motivos)
        elif entry["suggestion"] == "sem_recomendacao":
            has_sem_recomendacao = True
    if any_refused:
        return {"suggestion": "recusar", "motivos": refused_reasons}
    if has_sem_recomendacao:
        return {"suggestion": "sem_recomendacao", "motivos": []}
    return {"suggestion": "aceitar", "motivos": []}


def _record_event(
    case: Case,
    *,
    event_type: str,
    payload: dict[str, object],
    user: User | None,
    role: str | None,
) -> None:
    """Grava evento não-transicional da etapa com ator/papel (D5)."""
    CaseEvent.objects.create(
        case=case,
        event_type=event_type,
        actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
        actor=user,
        actor_role=role or "",
        payload=payload,
    )


# ── Serviço ────────────────────────────────────────────────────────────────


def run_llm2_summarization(
    case: Case,
    *,
    user: User | None = None,
    role: str = "system",
    client: LlmClient | None = None,
    service_tier: str | None = None,
) -> Llm2SummarizationResult:
    """Executa a sumarização LLM2 ponta a ponta para o caso (R1 — sem transições).

    Raises:
        LlmPipelineError: guardas esgotadas (``llm2_schema``/``llm2_language``),
            vazamento de token (``llm2_token_leak``), ausência de declarações
            (``llm2_no_declared_types``) ou de resultado de policy
            (``llm2_no_policy_result``); LlmError de transporte propaga. Quem
            decide o ``fail_processing`` é o orquestrador (006), nunca aqui.
    """
    declared_types = get_declared_procedure_types(case)
    if not declared_types:
        raise LlmPipelineError(
            "llm2_no_declared_types",
            "caso sem procedimentos declarados — a sumarização exige a declaração.",
        )
    stored = case.structured_data
    artifact = stored if isinstance(stored, dict) else {}
    if not case.policy_result:
        raise LlmPipelineError(
            "llm2_no_policy_result",
            "caso sem resultado de policy persistido — a sumarização exige a avaliação.",
        )
    policy_result: dict[str, dict[str, Any]] = {}
    for procedure_type, raw in case.policy_result.items():
        if isinstance(raw, dict):
            policy_result[str(procedure_type)] = {str(k): v for k, v in raw.items()}

    view = _build_structured_view(artifact, declared_types)
    prior_summaries = _lookup_prior_context(case, declared_types)
    prior_cases = _prior_cases_for_assert(prior_summaries)
    prompt_versions = prompt_usage("llm2", declared_types)
    messages = _render_messages(case, declared_types, view, prior_summaries, _review_context(case))
    json_schema = {
        "name": Llm2Response.__name__,
        "schema": normalize_schema_for_response_format(Llm2Response),
    }

    # Assert de sanidade pré-call: o payload serializado (tudo que o LLM2 vê)
    # não contém valor real dos mapas do caso/dos casos prévios.
    serialized_payload = json.dumps(
        [message["content"] for message in messages],
        ensure_ascii=False,
        sort_keys=True,
    )
    _assert_tokens_only(case, serialized_payload, prior_cases)

    # Contexto da execução capturado ANTES do dispatch (fix-1 P1-2/P1-6):
    # digests + autoridade vigente. A revalidação sob o lock de persistência
    # compara a linha fresca contra este snapshot.
    marked = has_procedure_review_marker(case)
    pre_digests: dict[str, str | None] | None = None
    pre_authority: tuple[int | None, bool | None, str | None] = (None, None, None)
    if marked:
        pre_digests = {
            "source_fingerprint": source_fingerprint_for_case(case),
            "anonymized_text_digest": anonymized_text_digest_for_case(case),
            "pseudonym_map_digest": pseudonym_map_digest_for_case(case),
        }
        _pre_event, _pre_validity = latest_confirmation_validity(case)
        pre_authority = (
            _pre_event.pk if _pre_event is not None else None,
            _pre_validity.valid if _pre_validity is not None else None,
            _pre_validity.reason if _pre_validity is not None else None,
        )

    sem_recomendacao_types = frozenset(
        procedure_type
        for procedure_type, entry in policy_result.items()
        if entry.get("recommendation") == "sem_recomendacao"
    )
    active_client = client if client is not None else get_llm_client()
    if client is None and service_tier is not None:
        with_overrides = getattr(active_client, "with_overrides", None)
        if callable(with_overrides):
            active_client = with_overrides(service_tier=service_tier)
    model = resolve_stage_model("llm2")
    provider = resolve_llm_provider()
    effective_service_tier = resolve_effective_service_tier(
        active_client,
        provider=provider,
        configured_gemini_tier=str(getattr(settings, "GEMINI_SERVICE_TIER", "") or ""),
        service_tier=service_tier,
    )
    validated, retry_used = _call_with_corrective_retry(
        active_client,
        model,
        messages,
        json_schema,
        declared_types,
        sem_recomendacao_types=sem_recomendacao_types,
    )

    # Assert pós-call: a resposta validada também não vaza valor real.
    response_json = json.dumps(
        validated.model_dump(mode="json"),
        ensure_ascii=False,
        sort_keys=True,
    )
    _assert_tokens_only(case, response_json, prior_cases)

    final_suggestions = _final_suggestions(validated, policy_result, declared_types)
    aggregate = _aggregate(final_suggestions)
    suggested_action: dict[str, object] = {
        "procedures": final_suggestions,
        "aggregate": aggregate,
    }

    suggestions_payload: dict[str, str] = {}
    pending_failure: str | None = None
    with transaction.atomic():
        locked = Case.objects.select_for_update().get(pk=case.pk)
        # Gate do slice 002 (painel-lista-encerramento): o passo pode retornar
        # DEPOIS do encerramento administrativo (worker com lease expirada) —
        # devolve o sentinel tipado sem persistir ``summary_text``/
        # ``suggested_action`` nem o evento no caso minimizado.
        if locked.status == CaseStatus.CLEANED:
            logger.info(
                "run_llm2_summarization: caso %s encerrado administrativamente — sem persistir",
                case.pk,
            )
            return Llm2SummarizationResult(
                suggestions={},
                aggregate="",
                aggregate_reasons=[],
                retry_used=False,
            )
        # Revalidação ANTES de qualquer escrita (fix-1 P1-2): CLEANED primeiro,
        # depois digests vs snapshot pré-dispatch e autoridade vigente vs
        # snapshot. Integridade → FAILED; autoridade de gate *nova* → sinal
        # distinto (o orquestrador aplica HD-001, nunca FAILED). O INVALIDATED
        # é commitado neste atomic; a falha levanta após ele.
        if marked and pre_digests is not None:
            current_source = source_fingerprint_for_case(locked)
            if pre_digests["source_fingerprint"] is not None and current_source is None:
                pending_failure = REASON_SOURCE_UNAVAILABLE
            elif current_source != pre_digests["source_fingerprint"]:
                pending_failure = REASON_SOURCE_CHANGED
            elif anonymized_text_digest_for_case(locked) != pre_digests["anonymized_text_digest"]:
                pending_failure = (
                    REASON_ANONYMIZATION_MISSING
                    if not (locked.anonymized_text or "")
                    else REASON_ANONYMIZED_MISMATCH
                )
            elif pseudonym_map_digest_for_case(locked) != pre_digests["pseudonym_map_digest"]:
                pending_failure = REASON_MAP_MISMATCH
            _event, _validity = latest_confirmation_validity(locked)
            if _event is not None and _validity is not None and not _validity.valid:
                record_review_invalidated(locked, _event, _validity.reason)
                post_authority = (
                    _event.pk,
                    _validity.valid,
                    _validity.reason,
                )
                if pending_failure is None and post_authority != pre_authority:
                    pending_failure = _validity.reason
            elif pending_failure is not None and _event is not None:
                record_review_invalidated(locked, _event, pending_failure)
        if pending_failure is None:
            metadata = (
                dict(locked.llm_execution_metadata)
                if isinstance(locked.llm_execution_metadata, dict)
                else {}
            )
            metadata["provider"] = provider
            metadata["llm2"] = {"model": model, "service_tier": effective_service_tier}
            locked.summary_text = validated.summary_text
            locked.suggested_action = suggested_action
            locked.llm_execution_metadata = metadata
            locked.save(
                update_fields=["summary_text", "suggested_action", "llm_execution_metadata"]
            )
            suggestions_payload = {
                procedure_type: str(entry["suggestion"])
                for procedure_type, entry in final_suggestions.items()
            }
            _record_event(
                locked,
                event_type=CaseEventType.CASE_LLM2_COMPLETED,
                payload={
                    "prompts": prompt_versions,
                    "suggestions": suggestions_payload,
                    "aggregate": aggregate["suggestion"],
                    "retry_used": retry_used,
                },
                user=user,
                role=role,
            )

    if pending_failure is not None:
        raise LlmPipelineError(
            pending_failure,
            "resultado LLM2 estagnado (integridade/autoridade) — sem persistir.",
        )

    raw_motivos = aggregate.get("motivos")
    aggregate_reasons = (
        [str(reason) for reason in raw_motivos] if isinstance(raw_motivos, list) else []
    )
    return Llm2SummarizationResult(
        suggestions=suggestions_payload,
        aggregate=str(aggregate["suggestion"]),
        aggregate_reasons=aggregate_reasons,
        retry_used=retry_used,
    )

"""Trilha de eventos compartilhada (change trilha-eventos-todos-perfis, slice 001, R1).

Casa neutra do domínio da trilha (``CaseEvent`` vive em ``apps.cases``):
rótulos legíveis, badges por categoria e o builder do contexto renderizado
pelo partial ``templates/cases/_event_trail.html`` em todas as superfícies
de detalhe. MIGRADO do módulo de rótulos do dashboard (removido neste slice)
— o painel passa a importar daqui (dependência unidirecional preservada).

Fonte canônica dos textos da trilha (R1/D3), no molde do dashboard do ats-web
(``EVENT_LABELS.get(t, t)``): o supervisor lê «Caso criado» em vez de
``CASE_CREATED``. O mapa cobre **todos** os valores de ``CaseEventType`` —
tipo novo sem rótulo quebra o teste anti-drift (``test_event_trail.py``) em
vez de aparecer cru no painel; tipos desconhecidos caem no fallback (valor
bruto). As categorias de badge (``EVENT_BADGE_CSS``) separam etapa do sistema,
ação de usuário e falha; ``payload`` com ``status=FAILED`` força o vermelho
(evento de erro é a exceção, não a regra).
"""

from __future__ import annotations

from collections.abc import Mapping

from django.utils import timezone

from apps.cases.events import CaseEventType
from apps.cases.models import Case
from apps.cases.procedure_review import event_detail_lines

# Classes Bootstrap 5.3 do badge por categoria (R1): sistema (etapas
# automáticas), NIR (ações do operador), médico, agendador, atenção (retenção),
# conclusão e falha.
BADGE_SYSTEM = "text-bg-secondary"
BADGE_NIR = "text-bg-info"
BADGE_DOCTOR = "text-bg-primary"
BADGE_SCHEDULER = "text-bg-warning"
BADGE_ATTENTION = "text-bg-warning"
BADGE_CONCLUSION = "text-bg-success"
BADGE_FAILURE = "text-bg-danger"

# Valor de ``payload["status"]`` que marca o evento como falha (R1).
_FAILED_PAYLOAD_STATUS = "FAILED"

# Rótulos pt-BR por tipo de evento (R1/D3) — cobertura COMPLETA do enum.
EVENT_LABELS: dict[str, str] = {
    # Transições da FSM de 17 estados.
    CaseEventType.CASE_STATUS_PDF_EXTRACTING: "Extração de texto iniciada",
    CaseEventType.CASE_STATUS_ANONYMIZING: "Anonimização iniciada",
    CaseEventType.CASE_STATUS_LLM_EXTRACTING: "Análise automática (estrutura) iniciada",
    CaseEventType.CASE_STATUS_LLM_SUMMARIZING: "Análise automática (sugestão) iniciada",
    CaseEventType.CASE_STATUS_AWAITING_DOCTOR: "Caso encaminhado para avaliação médica",
    CaseEventType.CASE_STATUS_FAILED: "Falha no processamento",
    CaseEventType.CASE_STATUS_DOCTOR_DENIED: "Decisão médica registrada: negado",
    CaseEventType.CASE_STATUS_DOCTOR_ACCEPTED: "Decisão médica registrada: aceito",
    CaseEventType.CASE_STATUS_SCHEDULER_REQUESTED: "Caso encaminhado ao agendamento",
    CaseEventType.CASE_STATUS_AWAITING_SCHEDULING: "Aguardando confirmação do agendamento",
    CaseEventType.CASE_STATUS_SCHEDULING_CONFIRMED: "Agendamento confirmado",
    CaseEventType.CASE_STATUS_SCHEDULING_DENIED: "Agendamento negado",
    CaseEventType.CASE_STATUS_FINAL_REPLY_POSTED: "Resposta final publicada ao NIR",
    CaseEventType.CASE_STATUS_AWAITING_NIR_ACK: "Aguardando ciência do NIR",
    CaseEventType.CASE_STATUS_CLEANING: "Disposição dos dados em andamento",
    CaseEventType.CASE_STATUS_CLEANED: "Caso concluído",
    # Procedimentos por caso.
    CaseEventType.CASE_PROCEDURES_DECLARED: "Procedimentos declarados pelo NIR",
    CaseEventType.CASE_PROCEDURES_DETECTED: "Procedimentos detectados na análise automática",
    CaseEventType.CASE_DOCTOR_DECISIONS_RECORDED: ("Decisões médicas por procedimento registradas"),
    # Locks/lease de mutação por caso.
    CaseEventType.CASE_LOCK_CLAIMED: "Caso reservado para processamento",
    CaseEventType.CASE_LOCK_RELEASED: "Reserva de processamento liberada",
    CaseEventType.CASE_LOCK_RENEWED: "Reserva de processamento renovada",
    CaseEventType.CASE_LOCK_EXPIRED: "Reserva de processamento expirada",
    # Extração e gate do intake.
    CaseEventType.CASE_EXTRACTION_COMPLETED: "Extração de texto do relatório concluída",
    CaseEventType.CASE_GATE_MANUAL_REVIEW: "Documento retido para revisão do NIR",
    CaseEventType.CASE_GATE_BYPASSED: "Revisão do NIR liberou o documento",
    CaseEventType.CASE_GATE_DOCUMENTS_RESUBMITTED: "Documentos reenviados na revisão do NIR",
    # Anonimização e pipeline de análise.
    CaseEventType.CASE_ANONYMIZATION_COMPLETED: "Anonimização concluída",
    CaseEventType.CASE_LLM1_COMPLETED: "Análise automática (estrutura) concluída",
    CaseEventType.CASE_LLM2_COMPLETED: "Análise automática (sugestão) concluída",
    CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE: (
        "Divergência entre declarado e detectado retida para revisão"
    ),
    CaseEventType.CASE_POLICY_EVALUATED: "Política pré-operatória avaliada",
    CaseEventType.PRIOR_CASE_LOOKUP: "Consulta a casos anteriores registrada",
    # Reenvio corrigido.
    CaseEventType.CASE_MARKED_SUPERSEDED: "Caso substituído por reenvio corrigido",
    CaseEventType.CASE_CORRECTION_CREATED: "Reenvio corrigido criado",
    # Substituição médica por reapresentação (slice 002, D2/D6).
    CaseEventType.CASE_REAPPEARANCE_APPLIED: "Reapresentação aplicada",
    CaseEventType.CASE_REAPPEARANCE_SUPERSEDED: ("Caso substituído por reapresentação"),
    CaseEventType.CASE_REAPPEARANCE_RETRY_EXHAUSTED: ("Recuperação de reapresentação esgotada"),
    CaseEventType.CASE_REAPPEARANCE_SCHEDULE_FAILED: (
        "Falha ao agendar recuperação de reapresentação"
    ),
    CaseEventType.CASE_REAPPEARANCE_REENQUEUED: ("Recuperação de reapresentação reenfileirada"),
    CaseEventType.CASE_REAPPEARANCE_CONFIRMED: "Reapresentação confirmada pelo NIR",
    CaseEventType.CASE_REAPPEARANCE_INDEPENDENT: "Pedido marcado como independente pelo NIR",
    # Anexos clínicos.
    CaseEventType.CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED: "Anexo enviado a OCR externo",
    CaseEventType.CASE_ATTACHMENT_PROCESSED: "Anexo processado e verificado",
    CaseEventType.CASE_ATTACHMENT_FAILED: "Falha no processamento do anexo",
    # Encerramento administrativo do supervisor.
    CaseEventType.CASE_ADMINISTRATIVELY_CLOSED: "Caso encerrado administrativamente",
    # Intercorrência pós-encerramento (slice 002, D3/D4) — auditoria da issue.
    CaseEventType.CASE_POST_CLOSURE_ISSUE_OPENED: "Intercorrência pós-encerramento aberta",
    CaseEventType.CASE_POST_CLOSURE_ISSUE_CLOSED: ("Intercorrência pós-encerramento encerrada"),
    # Purga retroativa dos dados retidos (slice 003, R1) — ator Sistema.
    CaseEventType.CASE_RETAINED_DATA_PURGED: "Dados retidos purgados",
    CaseEventType.CASE_RETAINED_DATA_PURGE_OUTCOME: "Remoção dos arquivos da purga",
    # Revisão de procedimento do NIR (confirm-nir, slice 001).
    CaseEventType.CASE_PROCEDURE_REVIEW_ENABLED: "Revisão de procedimento do NIR ativa",
    CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED: "Procedimento confirmado pelo NIR",
    CaseEventType.CASE_PROCEDURE_REPROCESSING_REQUESTED: (
        "Reprocessamento solicitado após confirmação"
    ),
    CaseEventType.CASE_PROCEDURE_REVIEW_APPLIED: "Confirmação aplicada ao processamento",
    CaseEventType.CASE_PROCEDURE_REVIEW_INVALIDATED: "Confirmação desconsiderada",
    CaseEventType.CASE_PROCEDURE_REPROCESS_ENQUEUE_FAILED: ("Falha ao enfileirar reprocessamento"),
    CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO: "Sem recomendação aberta no grupo",
    # Resiliência Flex do pipeline LLM (gemini-flex-resilience, slice 002).
    CaseEventType.CASE_LLM_RETRY_SCHEDULED: "Nova tentativa de análise agendada (Flex)",
    CaseEventType.CASE_LLM_FALLBACK_STANDARD: "Fallback automático para tier padrão",
}

# Categoria do badge por tipo (R1) — cobertura COMPLETA do enum.
EVENT_BADGE_CSS: dict[str, str] = {
    CaseEventType.CASE_STATUS_PDF_EXTRACTING: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_ANONYMIZING: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_LLM_EXTRACTING: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_LLM_SUMMARIZING: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_AWAITING_DOCTOR: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_FAILED: BADGE_FAILURE,
    CaseEventType.CASE_STATUS_DOCTOR_DENIED: BADGE_DOCTOR,
    CaseEventType.CASE_STATUS_DOCTOR_ACCEPTED: BADGE_DOCTOR,
    CaseEventType.CASE_STATUS_SCHEDULER_REQUESTED: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_AWAITING_SCHEDULING: BADGE_SCHEDULER,
    CaseEventType.CASE_STATUS_SCHEDULING_CONFIRMED: BADGE_CONCLUSION,
    CaseEventType.CASE_STATUS_SCHEDULING_DENIED: BADGE_SCHEDULER,
    CaseEventType.CASE_STATUS_FINAL_REPLY_POSTED: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_AWAITING_NIR_ACK: BADGE_NIR,
    CaseEventType.CASE_STATUS_CLEANING: BADGE_SYSTEM,
    CaseEventType.CASE_STATUS_CLEANED: BADGE_CONCLUSION,
    CaseEventType.CASE_PROCEDURES_DECLARED: BADGE_NIR,
    CaseEventType.CASE_PROCEDURES_DETECTED: BADGE_SYSTEM,
    CaseEventType.CASE_DOCTOR_DECISIONS_RECORDED: BADGE_DOCTOR,
    CaseEventType.CASE_LOCK_CLAIMED: BADGE_SYSTEM,
    CaseEventType.CASE_LOCK_RELEASED: BADGE_SYSTEM,
    CaseEventType.CASE_LOCK_RENEWED: BADGE_SYSTEM,
    CaseEventType.CASE_LOCK_EXPIRED: BADGE_SYSTEM,
    CaseEventType.CASE_EXTRACTION_COMPLETED: BADGE_SYSTEM,
    CaseEventType.CASE_GATE_MANUAL_REVIEW: BADGE_ATTENTION,
    CaseEventType.CASE_GATE_BYPASSED: BADGE_NIR,
    CaseEventType.CASE_GATE_DOCUMENTS_RESUBMITTED: BADGE_NIR,
    CaseEventType.CASE_ANONYMIZATION_COMPLETED: BADGE_SYSTEM,
    CaseEventType.CASE_LLM1_COMPLETED: BADGE_SYSTEM,
    CaseEventType.CASE_LLM2_COMPLETED: BADGE_SYSTEM,
    CaseEventType.CASE_GATE_PROCEDURE_DIVERGENCE: BADGE_ATTENTION,
    CaseEventType.CASE_POLICY_EVALUATED: BADGE_SYSTEM,
    CaseEventType.PRIOR_CASE_LOOKUP: BADGE_SYSTEM,
    CaseEventType.CASE_MARKED_SUPERSEDED: BADGE_NIR,
    CaseEventType.CASE_CORRECTION_CREATED: BADGE_NIR,
    # Substituição médica por reapresentação (slice 002, D2/D6): vínculo
    # aplicado/superado são operações de sistema; o esgotamento é falha.
    CaseEventType.CASE_REAPPEARANCE_APPLIED: BADGE_SYSTEM,
    CaseEventType.CASE_REAPPEARANCE_SUPERSEDED: BADGE_SYSTEM,
    CaseEventType.CASE_REAPPEARANCE_RETRY_EXHAUSTED: BADGE_FAILURE,
    CaseEventType.CASE_REAPPEARANCE_SCHEDULE_FAILED: BADGE_FAILURE,
    CaseEventType.CASE_REAPPEARANCE_REENQUEUED: BADGE_SYSTEM,
    CaseEventType.CASE_REAPPEARANCE_CONFIRMED: BADGE_NIR,
    CaseEventType.CASE_REAPPEARANCE_INDEPENDENT: BADGE_NIR,
    CaseEventType.CASE_ATTACHMENT_EXTERNAL_OCR_DISPATCHED: BADGE_SYSTEM,
    CaseEventType.CASE_ATTACHMENT_PROCESSED: BADGE_SYSTEM,
    CaseEventType.CASE_ATTACHMENT_FAILED: BADGE_FAILURE,
    CaseEventType.CASE_ADMINISTRATIVELY_CLOSED: BADGE_ATTENTION,
    CaseEventType.CASE_POST_CLOSURE_ISSUE_OPENED: BADGE_NIR,
    CaseEventType.CASE_POST_CLOSURE_ISSUE_CLOSED: BADGE_CONCLUSION,
    CaseEventType.CASE_RETAINED_DATA_PURGED: BADGE_SYSTEM,
    # Desfecho físico da purga: neutro por padrão; ``files_failed > 0`` sobe
    # para perigo em ``event_badge_css`` (badge consciente do payload).
    CaseEventType.CASE_RETAINED_DATA_PURGE_OUTCOME: BADGE_SYSTEM,
    # Revisão de procedimento do NIR (confirm-nir, slice 001).
    CaseEventType.CASE_PROCEDURE_REVIEW_ENABLED: BADGE_SYSTEM,
    CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED: BADGE_NIR,
    CaseEventType.CASE_PROCEDURE_REPROCESSING_REQUESTED: BADGE_NIR,
    CaseEventType.CASE_PROCEDURE_REVIEW_APPLIED: BADGE_SYSTEM,
    CaseEventType.CASE_PROCEDURE_REVIEW_INVALIDATED: BADGE_ATTENTION,
    # Falha de enqueue pós-confirmação (confirm-nir, slice 003): erro
    # operacional observável — vermelho pelo payload/sufixo, como os demais.
    CaseEventType.CASE_PROCEDURE_REPROCESS_ENQUEUE_FAILED: BADGE_FAILURE,
    CaseEventType.CASE_PROCEDURE_SEM_RECOMENDACAO: BADGE_ATTENTION,
    CaseEventType.CASE_LLM_RETRY_SCHEDULED: BADGE_SYSTEM,
    CaseEventType.CASE_LLM_FALLBACK_STANDARD: BADGE_ATTENTION,
}


def event_label(event_type: str) -> str:
    """Rótulo legível do tipo; tipo fora do mapa devolve o valor bruto (R1)."""
    return EVENT_LABELS.get(event_type, event_type)


def event_badge_css(event_type: str, payload: Mapping[str, object] | None = None) -> str:
    """Classe do badge do evento (R1): falha (tipo ``*_FAILED`` ou payload com
    ``status=FAILED``) → danger; desfecho da purga com ``files_failed > 0``
    (P2) → danger; demais no mapa por categoria; desconhecido → badge de
    sistema (default seguro)."""
    if event_type.endswith("_FAILED") or _payload_failed(payload):
        return BADGE_FAILURE
    if event_type == CaseEventType.CASE_RETAINED_DATA_PURGE_OUTCOME and _payload_files_failed(
        payload
    ):
        return BADGE_FAILURE
    return EVENT_BADGE_CSS.get(event_type, BADGE_SYSTEM)


def _payload_failed(payload: Mapping[str, object] | None) -> bool:
    """Payload marca falha quando ``status`` normaliza para ``FAILED``."""
    if not payload:
        return False
    return str(payload.get("status", "")).upper() == _FAILED_PAYLOAD_STATUS


def _payload_files_failed(payload: Mapping[str, object] | None) -> bool:
    """Desfecho da purga marca falha quando ``files_failed`` > 0 (P2)."""
    if not payload:
        return False
    value = payload.get("files_failed", 0)
    return isinstance(value, int) and value > 0


def build_event_trail_context(case: Case) -> list[dict[str, object]]:
    """Contexto da trilha de eventos do caso (R1) — fonte única do partial
    ``templates/cases/_event_trail.html``.

    UMA query ``case.events.select_related("actor")`` NA ORDEM do queryset
    (``CaseEvent.Meta.ordering`` = timestamp, id — cronológica ascendente,
    paridade com o painel); por evento — ``label`` (``event_label``),
    ``badge_css`` (``event_badge_css`` com o payload), ``actor_display``
    (``actor.display_name`` ou «Sistema»), ``actor_role``, ``timestamp``
    (``timezone.localtime``) e ``details`` (``event_detail_lines``). Puro, sem
    request.
    """
    return [
        {
            "event_type": event.event_type,
            "label": event_label(event.event_type),
            "badge_css": event_badge_css(event.event_type, event.payload),
            "actor_display": event.actor.display_name if event.actor else "Sistema",
            "actor_role": event.actor_role,
            "timestamp": timezone.localtime(event.timestamp),
            "details": event_detail_lines(event),
        }
        for event in case.events.select_related("actor")
    ]

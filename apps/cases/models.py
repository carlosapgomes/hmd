"""Models de casos (change 03, slices 002–004, design D2/D4/D5/D6/D7).

``Case`` é o núcleo enxuto: identificador UUID, FSM de 17 estados com
transições protegidas (``django-fsm-2``) e os campos de identidade/origem
(D7). ``CaseDocument`` é o documento PDF do relatório (multi-PDF ordenado,
intake D1). ``CaseProcedure`` é a dimensão de procedimento por caso (D2) — 1–N
rows por caso, neutras, com unicidade (case, procedure_type). ``CaseEvent`` é a
trilha de auditoria append-only. Divergências deliberadas vs ats-web:
``actor_role`` (acréscimo HMD) e ``actor_type ∈ {user, system}``; gravação
direta — cada transição faz ``save()`` e cria o ``CaseEvent`` no mesmo
``transaction.atomic()``, sem o padrão pending-event + signal
``Case.post_save`` do ats-web (design D5).
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterable
from datetime import datetime
from typing import TYPE_CHECKING

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models, transaction
from django_fsm import RETURN_VALUE, FSMField, FSMModelMixin, TransitionNotAllowed, transition

from apps.cases.events import CaseEventType, case_status_event_type
from apps.cases.procedure_catalog import get_procedure_group, get_procedure_profile

if TYPE_CHECKING:
    from django.db.models.base import ModelBase

    from apps.accounts.models import User


class CaseStatus(models.TextChoices):
    """Os 17 estados do caso (contrato do design D4).

    O conjunto é contrato: mudanças futuras adicionam transições, nunca
    estados. Renomeados vs ats-web conforme D4 (o estado R2_POST_WIDGET do
    ats-web é deliberadamente extinto).
    """

    NEW = "NEW", "Novo"
    PDF_EXTRACTING = "PDF_EXTRACTING", "Extraindo PDF"
    ANONYMIZING = "ANONYMIZING", "Anonimizando"
    LLM_EXTRACTING = "LLM_EXTRACTING", "Extraindo via LLM"
    LLM_SUMMARIZING = "LLM_SUMMARIZING", "Sumarizando via LLM"
    AWAITING_DOCTOR = "AWAITING_DOCTOR", "Aguardando decisão médica"
    DOCTOR_DENIED = "DOCTOR_DENIED", "Negado pelo médico"
    DOCTOR_ACCEPTED = "DOCTOR_ACCEPTED", "Aceito pelo médico"
    SCHEDULER_REQUESTED = "SCHEDULER_REQUESTED", "Agendamento solicitado"
    AWAITING_SCHEDULING = "AWAITING_SCHEDULING", "Aguardando confirmação de agendamento"
    SCHEDULING_CONFIRMED = "SCHEDULING_CONFIRMED", "Agendamento confirmado"
    SCHEDULING_DENIED = "SCHEDULING_DENIED", "Agendamento negado"
    FAILED = "FAILED", "Falha de processamento"
    FINAL_REPLY_POSTED = "FINAL_REPLY_POSTED", "Resposta final publicada"
    AWAITING_NIR_ACK = "AWAITING_NIR_ACK", "Aguardando ciência do NIR"
    CLEANING = "CLEANING", "Limpando dados"
    CLEANED = "CLEANED", "Caso concluído"


class ActorType(models.TextChoices):
    """Autor do evento da trilha (design D5): usuário autenticado ou sistema."""

    USER = "user", "Usuário"
    SYSTEM = "system", "Sistema"


class DetectionStatus(models.TextChoices):
    """Projeção operacional da detecção da análise por procedimento (D2)."""

    PENDING = "pending", "Pendente"
    DETECTED = "detected", "Detectado"
    NOT_DETECTED = "not_detected", "Não detectado"


class DoctorDisposition(models.TextChoices):
    """Projeção operacional da decisão médica por procedimento (D2)."""

    PENDING = "pending", "Pendente"
    APPROVED = "approved", "Aprovado"
    DENIED = "denied", "Negado"


class ReappearanceState(models.TextChoices):
    """Estado do vínculo de reapresentação (change reapresentacao-casos-filas,
    slice 002, D2).

    ``pending`` representa resolução automática ou confirmada adiada por lease
    (criada pela entrada de serviço/worker, nunca pelo GET); ``confirmed``
    guarda decisão do NIR; ``independent`` suprime par/revisão; ``applied``
    indica efeito/contexto efetivamente vinculado. Sem estados novos além
    destes — S3/S5 reusam o mesmo conjunto.
    """

    PENDING = "pending", "Pendente"
    CONFIRMED = "confirmed", "Confirmada"
    INDEPENDENT = "independent", "Independente"
    APPLIED = "applied", "Aplicada"


class ResolutionKind(models.TextChoices):
    """Natureza operacional do vínculo aplicado (slice 002, D2).

    ``medical_replacement`` (S2: original substituído na fila médica) e
    ``scheduling_repeat`` (S3: incoming arquivado no agendamento) são as duas
    resoluções de FILA — UMA aplicada por incoming (unicidade parcial); o
    ``prior_context`` histórico coexiste com qualquer uma, sem fechar caso.
    """

    MEDICAL_REPLACEMENT = "medical_replacement", "Substituição médica"
    SCHEDULING_REPEAT = "scheduling_repeat", "Repetição no agendamento"
    PRIOR_CONTEXT = "prior_context", "Contexto de caso anterior"


class TransportType(models.TextChoices):
    """Tipo de transporte solicitado (change transport-badge, slice 001, D3/D4).

    Domínio FECHADO do label estrutural ``TRANSPORTE:`` do relatório — os
    rótulos canônicos vivem aqui (fonte única, via
    ``get_transport_type_display()``); o mapeamento de classe CSS do badge é
    o slice 002. Valor desconhecido nunca persiste (rejeição silenciosa →
    campo vazio, sem badge).
    """

    BASIC = "basic", "Ambulância Básica"
    MOBILE_ICU = "mobile_icu", "UTI Móvel"


# Mapeamento ÚNICO de classe CSS do badge de transporte (slice 002, R1/D4):
# ``UTI Móvel`` com ênfase (``text-bg-warning``), ``Ambulância Básica``
# neutra (``text-bg-info``). Fonte única anti-drift consumida pelas três
# filas (views passam ``transport_badge_class`` ao template; zero classe
# literal espalhada em template). Chaves = valores de ``TransportType``.
TRANSPORT_BADGE_CLASSES: dict[str, str] = {
    TransportType.BASIC.value: "text-bg-info",
    TransportType.MOBILE_ICU.value: "text-bg-warning",
}


class SchedulingUnit(models.IntegerChoices):
    """Unidade de destino do agendamento (change scheduler-multi-unit, D1).

    Unidade 1 (local) e unidade 2 (internet) — a resposta final ao NIR e as
    regras de intercorrência (slice 002) diferenciam por unidade.
    """

    UNIT_1 = 1, "Unidade 1"
    UNIT_2 = 2, "Unidade 2"


# Razão canônica de retenção por divergência declarado × detectado (design
# D5, slice 004): gravada em ``Case.manual_review_reason`` pelo llm1_service
# ao reter o caso, verificada pelo despacho do release do intake e usada no
# payload do ``CASE_GATE_BYPASSED`` da transição ``bypass_pipeline_divergence``.
PROCEDURE_DIVERGENCE_REASON = "procedure_divergence"


class Case(FSMModelMixin, models.Model):
    """Caso de regulação — entidade central (núcleo enxuto, design D7)."""

    case_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)

    # FSM de 17 estados (design D4): atribuição direta é rejeitada
    # (``protected=True``); mudanças só pelas transições declaradas.
    status = FSMField(
        max_length=30,
        choices=CaseStatus.choices,
        default=CaseStatus.NEW,
        protected=True,
    )

    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="cases_created",
    )

    # Identidade/origem (gate 04 e prior-case 06). Índices da busca histórica
    # (slice 002 da change paridade-ats — ``icontains`` não usa btree, mas o
    # cap 50 + volume hospitalar torna aceitável; pg_trgm em change própria).
    agency_record_number = models.CharField(max_length=20, blank=True, db_index=True)
    agency_record_extracted_at = models.DateTimeField(null=True, blank=True)

    # Resultado da extração/retenção do gate (change intake-nir-upload,
    # design D9 — campos chegam no slice 001, consumidos nos slices 002/003):
    # ``extracted_text`` é a fonte única do texto extraído dos documentos na
    # ordem; ``manual_review_*`` marcam caso retido pelo gate para revisão NIR.
    extracted_text = models.TextField(blank=True)
    manual_review_required = models.BooleanField(default=False)
    manual_review_reason = models.CharField(max_length=200, blank=True)

    # Artefatos de anonimização (change presidio-anonymization, slice 003,
    # design D6/R4): texto anonimizado, mapa de pseudônimos (token → valor —
    # nunca sai do perímetro, D6 invariante b) e relatório (contagens + modelo +
    # versões); ``patient_name``/``patient_birth_date`` são o linkage persistido
    # fora do texto (D2 — consumidos pelos prior-case 06/presenter 07).
    anonymized_text = models.TextField(blank=True)
    pseudonym_map = models.JSONField(default=dict, blank=True)
    anonymization_report = models.JSONField(default=dict, blank=True)
    patient_name = models.CharField(max_length=255, blank=True, db_index=True)
    patient_birth_date = models.DateField(null=True, blank=True)

    # Metadados do cabeçalho padrão SESAB (change sesab-header-extraction,
    # slice 001, D3/D6): idade/sexo/raça/dias-em-tela extraídos do cabeçalho
    # (repetido por página) pelo worker pdf. PHI demográfico estrutural que
    # SOBREVIVE ao CLEANED por paridade com ``agency_record_number`` — não
    # entram na minimização (``_CLEANED_EMPTY_VALUES``); zerados apenas no
    # reenvio de documentos (``_RESUBMIT_CLEARED_FIELDS``). O relatório SESAB
    # não traz data de nascimento (``patient_birth_date`` segue não-populado
    # por extração).
    patient_age = models.PositiveSmallIntegerField(null=True, blank=True)
    patient_gender = models.CharField(max_length=16, blank=True)
    patient_race = models.CharField(max_length=32, blank=True)
    days_on_screen = models.PositiveSmallIntegerField(null=True, blank=True)

    # CNS estrutural do paciente (change reapresentacao-casos-filas, slice
    # 001, R1/D1): 15 dígitos validados do rótulo ``CNS:`` do cabeçalho SESAB
    # (extração em ``deterministic.extract_patient_cns`` + persistência no
    # wrapper de anonimização). Vazio (``""``) = identidade CNS ausente/
    # inválida/ambígua; preservado pelo CLEANED (identificação, como
    # ``agency_record_number``) e zerado no reenvio de documentos.
    patient_cns = models.CharField(max_length=15, blank=True, default="", db_index=True)

    # Unidade de origem do cabeçalho SESAB (change painel-ats-parity, slice
    # 001, R2/D1): dado ADMINISTRATIVO/institucional (não é PHI demográfico),
    # mesmo ciclo dos metadados acima — persistido pelo worker pdf no write
    # único do ``extracted_text``; zerado no reenvio de documentos; preservado
    # pela minimização do CLEANED (paridade ``agency_record_number``).
    origin_unit = models.CharField(max_length=128, blank=True, default="")

    # Tipo de transporte solicitado (change transport-badge, slice 001,
    # R2/D1): label estrutural ``TRANSPORTE:`` extraído pelo worker pdf no
    # write único do ``extracted_text``; zerado no reenvio de documentos;
    # preservado pela minimização do CLEANED (metadado administrativo, não
    # identificante — paridade com ``origin_unit``). Nulável: casos sem label
    # (ou com valor fora do domínio) nascem com o campo vazio.
    transport_type = models.CharField(
        max_length=16, choices=TransportType.choices, null=True, blank=True
    )

    # Grupo de entrada NIR/SUREM (grupos-exames-surem, slice 001, D2): vazio
    # ("") em casos históricos; validado contra PROCEDURE_GROUPS quando preenchido.
    declared_group = models.CharField(max_length=30, blank=True, default="")

    # Artefatos do pipeline LLM (change llm-pipeline-per-type, D10): os 4
    # campos nascem na migration ÚNICA do slice 004 (dono definido; os slices
    # 005/006 apenas usam). ``structured_data`` é o artefato LLM1 persistido
    # pelo llm1_service (só tokens); ``summary_text``/``suggested_action`` são
    # a saída do LLM2 (slice 006); ``policy_result`` é o resultado
    # determinístico da policy por procedimento (slice 005). Todos com default
    # — casos antigos seguem válidos sem migração de dados.
    structured_data = models.JSONField(default=dict, blank=True)
    summary_text = models.TextField(blank=True)
    suggested_action = models.JSONField(default=dict, blank=True)
    policy_result = models.JSONField(default=dict, blank=True)
    llm_execution_metadata = models.JSONField(default=dict, blank=True)

    # Lock/lease de exclusividade de mutação (design D6, slice 004): espelho
    # do ats-web — dono (FK SET_NULL), concessão/vencimento (indexado), token
    # de posse, contexto operacional (ex.: doctor_queue, worker_pipeline) e
    # papel ativo na concessão. Escritos apenas por apps/cases/locks.py;
    # ``locked_until`` futuro = lock ativo; vencido = assumível por novo claim.
    locked_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_locked",
    )
    locked_at = models.DateTimeField(null=True, blank=True)
    locked_until = models.DateTimeField(null=True, blank=True, db_index=True)
    lock_token = models.UUIDField(null=True, blank=True)
    lock_context = models.CharField(max_length=40, blank=True)
    lock_role = models.CharField(max_length=30, blank=True)

    # Agendamento (change scheduler-multi-unit, design D1): dados da decisão
    # do agendador (confirmação ou negação) persistidos pelos serviços de
    # apps/scheduler/services.py no MESMO atomic das transições FSM — nunca
    # escritos direto por views. Todos opcionais (rows existentes não quebram);
    # ``scheduling_reopen_reason`` nasce aqui e só é consumido pela
    # intercorrência (slice 002); o histórico completo vive nos eventos.
    scheduled_unit = models.PositiveSmallIntegerField(
        choices=SchedulingUnit.choices, null=True, blank=True
    )
    # Data/hora aware da confirmação (armazenada em UTC; exibida no fuso local).
    scheduled_datetime = models.DateTimeField(null=True, blank=True)
    scheduled_location = models.CharField(max_length=200, blank=True)
    scheduled_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_scheduled",
    )
    scheduled_decided_at = models.DateTimeField(null=True, blank=True)
    scheduling_denial_reason = models.TextField(blank=True)
    scheduling_reopen_reason = models.TextField(blank=True)
    # Carimbos históricos de decisão de agendamento (slice 004 da change
    # paridade-ats, D5): gravados no MESMO atomic por ``confirm_case_scheduling``
    # E ``deny_case_scheduling``, atualizados em re-decisões e NUNCA zerados pela
    # reabertura (a reabertura limpa só os 5 campos do agendamento corrente; o
    # carimbo é o fato histórico «passou por decisão de agendamento» e alimenta
    # o universo da busca histórica + as abas «Processados Hoje» do slice 005).
    scheduling_decided_at = models.DateTimeField(null=True, blank=True)
    scheduling_decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_scheduling_decided",
    )

    # Carimbos históricos de decisão médica (slice 005 da change
    # paridade-ats, D5): gravados no MESMO atomic pela decisão médica
    # (``record_doctor_procedure_decisions`` — a row ``CaseProcedure``
    # continua sendo o fato por procedimento; teste anti-drift compara
    # ``Case.doctor_decided_at`` com ``Max(rows)``). Alimentam a aba
    # «Decididos Hoje» do slice 005; backfill por eventos na migration 0014
    # (fail-closed: sem evento com ator ⇒ nulos). O médico não tem
    # superfície de histórico própria (perda aprovada por paridade, D7).
    doctor_decided_at = models.DateTimeField(null=True, blank=True)
    doctor_decided_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_doctor_decided",
    )

    # Intercorrência pós-encerramento (slice 002 da change paridade-ats, D3):
    # issue ativa como campo compacto (status + motivo + autor + instante) —
    # sem espelhar os ~12 campos nem ``cycle_id`` do ats-web; ciclos múltiplos
    # são reconstruíveis pela trilha (evento dedicado por abertura). A coluna
    # de status vazia = sem issue ativa; viabiliza o guard de elegibilidade e
    # o queryset da busca sem varredura de eventos.
    post_schedule_issue_status = models.CharField(max_length=20, blank=True, default="")
    post_schedule_issue_reason = models.TextField(blank=True, default="")
    post_schedule_issue_opened_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_post_closure_issue_opened",
    )
    post_schedule_issue_opened_at = models.DateTimeField(null=True, blank=True)

    # Marcador persistente de disposição de dados clínicos (slice 002, D2):
    # timestamp gravado no MESMO atomic pelos dois caminhos que dispõem dados
    # — encerramento com minimização ativa e purga retroativa. A elegibilidade
    # de reabertura lê APENAS esta coluna (nunca proxy de campos).
    clinical_data_disposed_at = models.DateTimeField(null=True, blank=True)

    # Marco de espera herdada (change reapresentacao-casos-filas, slice 002,
    # D2/D4): menor marco da cadeia de substituições médicas herdado pelo
    # representante vigente. Nulo nos legados e nos casos sem substituição —
    # o fallback é o ``created_at`` (propriedade ``effective_wait_started_at``).
    # Nunca reescreve ``created_at`` nem ``days_on_screen``.
    reappearance_wait_started_at = models.DateTimeField(null=True, blank=True, db_index=True)

    # Reenvio corrigido (change nir-result-closure, design D4): um caso
    # encerrado (``CLEANED``) reenviado com correção gera um NOVO caso
    # (pipeline completo desde NEW) vinculado ao original por
    # ``corrects_case``, com o motivo obrigatório e o autor do reenvio.
    # Escrita exclusiva do serviço ``apps/intake/services.py``
    # (``create_corrected_resubmission``); o original não muda de status nem
    # de dados — o reverso ``corrected_by`` lista as correções.
    corrects_case = models.ForeignKey(
        "self",
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="corrected_by",
    )
    correction_reason = models.TextField(blank=True)
    correction_created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="cases_corrections_created",
    )

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self) -> str:
        return f"Case {self.case_id} [{self.status}]"

    # ── Referência humana ──────────────────────────────────────────────────
    # Fonte única da regra de fallback das superfícies visíveis (change
    # case-detail-human-reference, D1): nº de ocorrência quando há, senão
    # ``uid <8 chars>`` — o padrão já vigente no painel. Properties puras
    # (sem query/mutação), visíveis nos templates sem mudança de view.

    @property
    def short_id(self) -> str:
        return str(self.case_id)[:8]

    @property
    def display_reference(self) -> str:
        """Nº de ocorrência; fallback ``uid <8 chars>`` (padrão do painel)."""
        return self.agency_record_number.strip() or f"uid {self.short_id}"

    @property
    def disambiguated_reference(self) -> str:
        """``nº · <8 chars>`` quando há nº (distingue reenvio corrigido do original)."""
        record = self.agency_record_number.strip()
        return f"{record} · {self.short_id}" if record else f"uid {self.short_id}"

    @property
    def effective_wait_started_at(self) -> datetime:
        """Marco efetivo da espera na fila (slice 002, R3/D4).

        Menor marco herdado da cadeia de substituições médicas ou o
        ``created_at`` quando não há substituição (legados e casos comuns).
        Fonte única da espera exibida nos cards e do desempate FIFO.
        """
        return self.reappearance_wait_started_at or self.created_at

    # ── Hooks FSM privados ─────────────────────────────────────────────────
    # Cada operação pública (tabela D4) tem um hook decorado com
    # ``@transition``: a lib valida o source e troca o estado. A operação
    # pública orquestra hook + save + evento no mesmo ``atomic`` (gravação
    # direta, R5) — o django-fsm troca o estado na memória após o corpo do
    # hook, então o save acontece no chamador da operação.

    @transition(field="status", source=CaseStatus.NEW, target=CaseStatus.PDF_EXTRACTING)
    def _fsm_start_pdf_extraction(self) -> None:
        """Hook FSM NEW → PDF_EXTRACTING."""

    @transition(field="status", source=CaseStatus.PDF_EXTRACTING, target=CaseStatus.ANONYMIZING)
    def _fsm_complete_pdf_extraction(self) -> None:
        """Hook FSM PDF_EXTRACTING → ANONYMIZING."""

    @transition(field="status", source=CaseStatus.ANONYMIZING, target=CaseStatus.ANONYMIZING)
    def _fsm_start_anonymization(self) -> None:
        """Hook FSM self ANONYMIZING (início do worker de anonimização)."""

    @transition(field="status", source=CaseStatus.ANONYMIZING, target=CaseStatus.LLM_EXTRACTING)
    def _fsm_complete_anonymization(self) -> None:
        """Hook FSM ANONYMIZING → LLM_EXTRACTING."""

    @transition(field="status", source=CaseStatus.LLM_EXTRACTING, target=CaseStatus.LLM_EXTRACTING)
    def _fsm_start_llm_extraction(self) -> None:
        """Hook FSM self LLM_EXTRACTING (início do worker de extração LLM)."""

    @transition(field="status", source=CaseStatus.LLM_EXTRACTING, target=CaseStatus.LLM_SUMMARIZING)
    def _fsm_bypass_pipeline_divergence(self) -> None:
        """Hook FSM LLM_EXTRACTING → LLM_SUMMARIZING (bypass do NIR).

        Primeira transição adicionada pós-change-03 (guardrail: transições
        sim, estados não) — a liberação de uma retenção por divergência
        avança o caso mantendo o conjunto declarado.
        """

    @transition(field="status", source=CaseStatus.LLM_EXTRACTING, target=CaseStatus.LLM_SUMMARIZING)
    def _fsm_complete_llm_extraction(self) -> None:
        """Hook FSM LLM_EXTRACTING → LLM_SUMMARIZING."""

    @transition(field="status", source=CaseStatus.LLM_EXTRACTING, target=CaseStatus.LLM_EXTRACTING)
    def _fsm_reprocess_after_procedure_review(self) -> None:
        """Hook FSM self LLM_EXTRACTING (reprocessamento pós-confirmação NIR)."""

    @transition(
        field="status", source=CaseStatus.LLM_SUMMARIZING, target=CaseStatus.LLM_SUMMARIZING
    )
    def _fsm_start_llm_summarization(self) -> None:
        """Hook FSM self LLM_SUMMARIZING (início do worker de sumarização LLM)."""

    @transition(
        field="status", source=CaseStatus.LLM_SUMMARIZING, target=CaseStatus.AWAITING_DOCTOR
    )
    def _fsm_complete_llm_summarization(self) -> None:
        """Hook FSM LLM_SUMMARIZING → AWAITING_DOCTOR."""

    @transition(field="status", source=CaseStatus.LLM_SUMMARIZING, target=CaseStatus.LLM_EXTRACTING)
    def _fsm_return_to_llm_extracting(self) -> None:
        """Hook FSM LLM_SUMMARIZING → LLM_EXTRACTING (HD-001).

        Retorno nomeado e protegido para reconciliação automática quando a
        autoridade fica estagnada durante a LLM2 com integridade intacta:
        descarta a resposta estagnada e refaz a extração sob a declaração
        vigente. Nenhum estado novo.
        """

    @transition(
        field="status",
        source=[
            CaseStatus.PDF_EXTRACTING,
            CaseStatus.ANONYMIZING,
            CaseStatus.LLM_EXTRACTING,
            CaseStatus.LLM_SUMMARIZING,
        ],
        target=CaseStatus.FAILED,
    )
    def _fsm_fail_processing(self) -> None:
        """Hook FSM {processamento} → FAILED."""

    @transition(
        field="status",
        source=CaseStatus.AWAITING_DOCTOR,
        target=RETURN_VALUE(CaseStatus.DOCTOR_DENIED, CaseStatus.DOCTOR_ACCEPTED),
    )
    def _fsm_record_doctor_decision(self, accepted: bool) -> CaseStatus:
        """Hook FSM AWAITING_DOCTOR → DOCTOR_DENIED | DOCTOR_ACCEPTED."""
        return CaseStatus.DOCTOR_ACCEPTED if accepted else CaseStatus.DOCTOR_DENIED

    @transition(
        field="status", source=CaseStatus.DOCTOR_ACCEPTED, target=CaseStatus.SCHEDULER_REQUESTED
    )
    def _fsm_request_scheduling(self) -> None:
        """Hook FSM DOCTOR_ACCEPTED → SCHEDULER_REQUESTED."""

    @transition(
        field="status", source=CaseStatus.SCHEDULER_REQUESTED, target=CaseStatus.AWAITING_SCHEDULING
    )
    def _fsm_await_scheduling_confirmation(self) -> None:
        """Hook FSM SCHEDULER_REQUESTED → AWAITING_SCHEDULING."""

    @transition(
        field="status",
        source=CaseStatus.AWAITING_SCHEDULING,
        target=CaseStatus.SCHEDULING_CONFIRMED,
    )
    def _fsm_confirm_scheduling(self) -> None:
        """Hook FSM AWAITING_SCHEDULING → SCHEDULING_CONFIRMED."""

    @transition(
        field="status", source=CaseStatus.AWAITING_SCHEDULING, target=CaseStatus.SCHEDULING_DENIED
    )
    def _fsm_deny_scheduling(self) -> None:
        """Hook FSM AWAITING_SCHEDULING → SCHEDULING_DENIED."""

    @transition(
        field="status",
        source=[
            CaseStatus.DOCTOR_DENIED,
            CaseStatus.SCHEDULING_CONFIRMED,
            CaseStatus.SCHEDULING_DENIED,
        ],
        target=CaseStatus.FINAL_REPLY_POSTED,
    )
    def _fsm_post_final_reply(self) -> None:
        """Hook FSM {DOCTOR_DENIED, SCHEDULING_CONFIRMED, SCHEDULING_DENIED} → FINAL_REPLY_POSTED."""

    @transition(
        field="status",
        source=CaseStatus.CLEANED,
        target=CaseStatus.AWAITING_SCHEDULING,
    )
    def _fsm_reopen_post_closure(self) -> None:
        """Hook FSM CLEANED → AWAITING_SCHEDULING (intercorrência pós-encerramento).

        Quarta transição adicionada pós-change-03 (guardrail: transições sim,
        estados não) — a abertura de intercorrência devolve à fila de
        agendamento um caso ENCERRADO com agendamento anterior confirmado na
        unidade 1 e dados retidos. Quem valida elegibilidade, limpa os campos
        de agendamento e registra a issue é o serviço
        ``open_post_closure_issue`` (apps/cases/closure.py) no mesmo atomic.
        """

    @transition(
        field="status",
        source=CaseStatus.FINAL_REPLY_POSTED,
        target=CaseStatus.AWAITING_SCHEDULING,
    )
    def _fsm_reopen_scheduling(self) -> None:
        """Hook FSM FINAL_REPLY_POSTED → AWAITING_SCHEDULING (intercorrência).

        Segunda transição adicionada pós-change-03 (guardrail: transições
        sim, estados não) — a reabertura por intercorrência devolve à fila de
        agendamento um caso cuja resposta final (unidade 1) ainda não teve
        ciência do NIR.
        """

    @transition(
        field="status", source=CaseStatus.FINAL_REPLY_POSTED, target=CaseStatus.AWAITING_NIR_ACK
    )
    def _fsm_nir_acknowledge(self) -> None:
        """Hook FSM FINAL_REPLY_POSTED → AWAITING_NIR_ACK."""

    @transition(field="status", source=CaseStatus.AWAITING_NIR_ACK, target=CaseStatus.CLEANING)
    def _fsm_start_cleaning(self) -> None:
        """Hook FSM AWAITING_NIR_ACK → CLEANING."""

    @transition(field="status", source=CaseStatus.CLEANING, target=CaseStatus.CLEANED)
    def _fsm_complete_cleaning(self) -> None:
        """Hook FSM CLEANING → CLEANED."""

    @transition(
        field="status",
        source=[
            CaseStatus.AWAITING_DOCTOR,
            CaseStatus.LLM_EXTRACTING,
            CaseStatus.LLM_SUMMARIZING,
        ],
        target=CaseStatus.CLEANED,
    )
    def _fsm_close_as_reappearance(self) -> None:
        """Hook FSM {AWAITING_DOCTOR, LLM_EXTRACTING, LLM_SUMMARIZING} → CLEANED."""

    @transition(
        field="status",
        source=[
            CaseStatus.NEW,
            CaseStatus.PDF_EXTRACTING,
            CaseStatus.ANONYMIZING,
            CaseStatus.LLM_EXTRACTING,
            CaseStatus.LLM_SUMMARIZING,
            CaseStatus.AWAITING_DOCTOR,
            CaseStatus.DOCTOR_DENIED,
            CaseStatus.DOCTOR_ACCEPTED,
            CaseStatus.SCHEDULER_REQUESTED,
            CaseStatus.AWAITING_SCHEDULING,
            CaseStatus.SCHEDULING_CONFIRMED,
            CaseStatus.SCHEDULING_DENIED,
            CaseStatus.FAILED,
            CaseStatus.FINAL_REPLY_POSTED,
            CaseStatus.AWAITING_NIR_ACK,
            CaseStatus.CLEANING,
        ],
        target=CaseStatus.CLEANED,
    )
    def _fsm_administratively_close(self) -> None:
        """Hook FSM {todos exceto CLEANED} → CLEANED (encerramento administrativo).

        Terceira transição adicionada pós-change-03 (guardrail: transições sim,
        estados não): o supervisor do painel encerra um caso travado. A lista de
        ``source`` é explícita (16 estados) — ``CLEANED`` fica de fora, então
        reencerrar um caso concluído é ``TransitionNotAllowed`` sem efeito.
        """

    # ── Operações públicas (tabela D4) ─────────────────────────────────────
    # Cada transição recebe ``*, user=None, role=None`` (R5): ``role`` é o
    # papel ativo (views extraem da sessão; workers passam ``role="system"``).
    # A operação roda o hook FSM (TransitionNotAllowed em source inválido) e,
    # no mesmo ``transaction.atomic()``, persiste o caso e grava o evento
    # ``CASE_STATUS_<target>`` com payload ``{"source", "target", ...}``.

    def _run_transition(
        self,
        hook: Callable[[], None],
        *,
        user: User | None,
        role: str | None,
        extra_payload: dict[str, object] | None = None,
    ) -> None:
        source = str(self.status)
        with transaction.atomic():
            hook()
            self.save()
            payload: dict[str, object] = {"source": source, "target": str(self.status)}
            if extra_payload:
                payload.update(extra_payload)
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=case_status_event_type(str(self.status)),
                actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                actor=user,
                actor_role=role or "",
                payload=payload,
            )

    def start_pdf_extraction(self, *, user: User | None = None, role: str | None = None) -> None:
        """NEW → PDF_EXTRACTING (início do worker de extração de PDF)."""
        self._run_transition(self._fsm_start_pdf_extraction, user=user, role=role)

    def complete_pdf_extraction(self, *, user: User | None = None, role: str | None = None) -> None:
        """PDF_EXTRACTING → ANONYMIZING (fim do worker de PDF)."""
        self._run_transition(self._fsm_complete_pdf_extraction, user=user, role=role)

    def start_anonymization(self, *, user: User | None = None, role: str | None = None) -> None:
        """Self em ANONYMIZING: registra o início do worker de anonimização."""
        self._run_transition(self._fsm_start_anonymization, user=user, role=role)

    def complete_anonymization(self, *, user: User | None = None, role: str | None = None) -> None:
        """ANONYMIZING → LLM_EXTRACTING (fim do worker de anonimização)."""
        self._run_transition(self._fsm_complete_anonymization, user=user, role=role)

    def start_llm_extraction(self, *, user: User | None = None, role: str | None = None) -> None:
        """Self em LLM_EXTRACTING: registra o início do worker de extração LLM."""
        self._run_transition(self._fsm_start_llm_extraction, user=user, role=role)

    def complete_llm_extraction(self, *, user: User | None = None, role: str | None = None) -> None:
        """LLM_EXTRACTING → LLM_SUMMARIZING (fim da extração LLM)."""
        self._run_transition(self._fsm_complete_llm_extraction, user=user, role=role)

    def reprocess_after_procedure_review(
        self,
        *,
        user: User | None = None,
        role: str | None = None,
        confirmation_event_id: int,
    ) -> None:
        """Self LLM_EXTRACTING (reprocessamento após confirmação NIR, D4).

        Operação FSM nomeada usada SÓ pelo serviço de confirmação (D2): grava
        no MESMO atomic a transição (``CASE_STATUS_LLM_EXTRACTING`` com
        ``source=target=LLM_EXTRACTING`` — o signal de entrada, que filtra
        ``source=ANONYMIZING``, NÃO re-dispara) e o pedido auditado
        ``CASE_PROCEDURE_REPROCESSING_REQUESTED`` referenciando a confirmação
        (gatilho pós-commit do pipeline). O serviço usa a self-transition do
        worker (``start_llm_extraction``) como distinta: nenhum job novo nasce
        dela. Source inválido → ``TransitionNotAllowed`` sem efeito.
        """
        source = str(self.status)
        with transaction.atomic():
            self._fsm_reprocess_after_procedure_review()
            self.save()
            target = str(self.status)
            actor_type = ActorType.USER if user is not None else ActorType.SYSTEM
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=case_status_event_type(target),
                actor_type=actor_type,
                actor=user,
                actor_role=role or "",
                payload={"source": source, "target": target},
            )
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=CaseEventType.CASE_PROCEDURE_REPROCESSING_REQUESTED,
                actor_type=actor_type,
                actor=user,
                actor_role=role or "",
                payload={"confirmation_event_id": confirmation_event_id},
            )

    def bypass_pipeline_divergence(
        self, *, user: User | None = None, role: str | None = None
    ) -> None:
        """LLM_EXTRACTING → LLM_SUMMARIZING (liberação de divergência pelo NIR).

        Mesma gravação direta de ``_run_transition``, com DOIS eventos no mesmo
        ``atomic``: a transição (``CASE_STATUS_LLM_SUMMARIZING``, payload
        ``{source, target}``) e o bypass auditado (``CASE_GATE_BYPASSED`` com
        ``reason=procedure_divergence``). Não altera rows — o conjunto
        declarado é preservado (design D5). As flags de retenção são zeradas
        pelo serviço que a invoca (release do intake, R7) no mesmo atomic.
        Source inválido → ``TransitionNotAllowed`` sem efeito (django-fsm).
        """
        source = str(self.status)
        with transaction.atomic():
            self._fsm_bypass_pipeline_divergence()
            self.save()
            target = str(self.status)
            actor_type = ActorType.USER if user is not None else ActorType.SYSTEM
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=case_status_event_type(target),
                actor_type=actor_type,
                actor=user,
                actor_role=role or "",
                payload={"source": source, "target": target},
            )
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=CaseEventType.CASE_GATE_BYPASSED,
                actor_type=actor_type,
                actor=user,
                actor_role=role or "",
                payload={"reason": PROCEDURE_DIVERGENCE_REASON},
            )

    def start_llm_summarization(self, *, user: User | None = None, role: str | None = None) -> None:
        """Self em LLM_SUMMARIZING: registra o início do worker de sumarização LLM."""
        self._run_transition(self._fsm_start_llm_summarization, user=user, role=role)

    def complete_llm_summarization(
        self, *, user: User | None = None, role: str | None = None
    ) -> None:
        """LLM_SUMMARIZING → AWAITING_DOCTOR (fim do pipeline de processamento).

        D6 (fix-1 P1-1): nos casos marcados, a operação pública rejeita a
        transição sem extração válida, resumo útil e análise completa do
        conjunto efetivo — o guard não vive só no orquestrador. Sem
        marcador, o contrato histórico segue intacto.
        """
        # Import tardio: procedure_review importa Case (ciclo).
        from apps.cases.procedure_review import (
            has_procedure_review_marker,
            is_processing_complete,
        )

        if has_procedure_review_marker(self) and not is_processing_complete(self):
            raise TransitionNotAllowed(
                "caso marcado sem extração válida, resumo útil ou análise "
                "completa do conjunto efetivo — sem encaminhamento."
            )
        self._run_transition(self._fsm_complete_llm_summarization, user=user, role=role)

    def return_to_llm_extracting(
        self, *, user: User | None = None, role: str | None = None
    ) -> None:
        """LLM_SUMMARIZING → LLM_EXTRACTING (HD-001, reconciliação automática).

        Operação nomeada usada só pelo orquestrador quando a autoridade fica
        estagnada durante a LLM2 com integridade intacta: a resposta
        estagnada é descartada (nunca persistida) e a extração/reconciliação
        automática é refeita sob a declaração vigente.
        """
        self._run_transition(self._fsm_return_to_llm_extracting, user=user, role=role)

    def fail_processing(
        self,
        reason: str,
        *,
        user: User | None = None,
        role: str | None = None,
    ) -> None:
        """{PDF_EXTRACTING, ANONYMIZING, LLM_EXTRACTING, LLM_SUMMARIZING} → FAILED.

        O motivo da falha entra no payload do evento (R5).
        """
        self._run_transition(
            self._fsm_fail_processing,
            user=user,
            role=role,
            extra_payload={"reason": reason},
        )

    def record_doctor_decision(
        self,
        accepted: bool,
        *,
        user: User | None = None,
        role: str | None = None,
    ) -> None:
        """AWAITING_DOCTOR → DOCTOR_DENIED | DOCTOR_ACCEPTED (target pela decisão).

        Aceitação segue depois por ``request_scheduling`` — o encadeamento
        atômico é responsabilidade do serviço que registra a decisão
        (slice 003, R4), com os dois eventos no mesmo atomic.
        """
        self._run_transition(
            lambda: self._fsm_record_doctor_decision(accepted),
            user=user,
            role=role,
        )

    def request_scheduling(self, *, user: User | None = None, role: str | None = None) -> None:
        """DOCTOR_ACCEPTED → SCHEDULER_REQUESTED (caso aceito entra na fila de agendamento)."""
        self._run_transition(self._fsm_request_scheduling, user=user, role=role)

    def await_scheduling_confirmation(
        self, *, user: User | None = None, role: str | None = None
    ) -> None:
        """SCHEDULER_REQUESTED → AWAITING_SCHEDULING (pedido confirmado na fila)."""
        self._run_transition(self._fsm_await_scheduling_confirmation, user=user, role=role)

    def confirm_scheduling(self, *, user: User | None = None, role: str | None = None) -> None:
        """AWAITING_SCHEDULING → SCHEDULING_CONFIRMED (scheduler confirma)."""
        self._run_transition(self._fsm_confirm_scheduling, user=user, role=role)

    def deny_scheduling(self, *, user: User | None = None, role: str | None = None) -> None:
        """AWAITING_SCHEDULING → SCHEDULING_DENIED (scheduler nega)."""
        self._run_transition(self._fsm_deny_scheduling, user=user, role=role)

    def post_final_reply(self, *, user: User | None = None, role: str | None = None) -> None:
        """{DOCTOR_DENIED, SCHEDULING_CONFIRMED, SCHEDULING_DENIED} → FINAL_REPLY_POSTED."""
        self._run_transition(self._fsm_post_final_reply, user=user, role=role)

    def reopen_scheduling(
        self,
        *,
        reason: str,
        user: User | None = None,
        role: str | None = None,
    ) -> None:
        """FINAL_REPLY_POSTED → AWAITING_SCHEDULING (intercorrência pós-agendamento).

        Transição NOVA pós-change-03 (guardrail: transições sim, estados não):
        reabre na fila um caso já respondido ao NIR na unidade 1. O ``reason``
        obrigatório entra no payload do evento ``CASE_STATUS_AWAITING_SCHEDULING``
        via ``_run_transition`` (que já carrega o ``source`` real
        ``FINAL_REPLY_POSTED``). Quem valida estado/unidade, limpa os campos de
        agendamento e posta a comunicação ao NIR é o serviço
        ``reopen_scheduling_after_incident`` (apps/scheduler) no mesmo atomic.
        Source inválido → ``TransitionNotAllowed`` sem efeito (django-fsm).
        """
        self._run_transition(
            self._fsm_reopen_scheduling,
            user=user,
            role=role,
            extra_payload={"reason": reason},
        )

    def reopen_post_closure(
        self,
        *,
        reason: str,
        user: User | None = None,
        role: str | None = None,
    ) -> None:
        """CLEANED → AWAITING_SCHEDULING (intercorrência pós-encerramento).

        Transição NOVA da change paridade-ats (slice 002): reabre na fila um
        caso encerrado com agendamento anterior confirmado na unidade 1. O
        ``reason`` obrigatório entra no payload do evento
        ``CASE_STATUS_AWAITING_SCHEDULING`` via ``_run_transition`` (que já
        carrega o ``source`` real ``CLEANED``). Quem valida elegibilidade sob
        lock, limpa os campos de agendamento, registra a issue e posta a
        comunicação ao NIR é o serviço ``open_post_closure_issue``
        (apps/cases/closure.py) no mesmo atomic. Source inválido →
        ``TransitionNotAllowed`` sem efeito (django-fsm).
        """
        self._run_transition(
            self._fsm_reopen_post_closure,
            user=user,
            role=role,
            extra_payload={"reason": reason},
        )

    def nir_acknowledge(self, *, user: User | None = None, role: str | None = None) -> None:
        """FINAL_REPLY_POSTED → AWAITING_NIR_ACK (ciência do NIR)."""
        self._run_transition(self._fsm_nir_acknowledge, user=user, role=role)

    def start_cleaning(self, *, user: User | None = None, role: str | None = None) -> None:
        """AWAITING_NIR_ACK → CLEANING (início da limpeza de dados)."""
        self._run_transition(self._fsm_start_cleaning, user=user, role=role)

    def complete_cleaning(self, *, user: User | None = None, role: str | None = None) -> None:
        """CLEANING → CLEANED (fim da limpeza de dados)."""
        self._run_transition(self._fsm_complete_cleaning, user=user, role=role)

    def administratively_close(
        self,
        *,
        user: User | None = None,
        role: str | None = None,
        reason_code: str,
        reason_text: str,
        lock_snapshot: dict[str, object],
    ) -> None:
        """{todos exceto CLEANED} → CLEANED (encerramento administrativo).

        Transição excepcional do supervisor do painel (manager/admin). O serviço
        ``administratively_close_case`` (apps/cases/closure.py) valida catálogo/
        texto/papel/lease viva, força a liberação do lock operacional e roda a
        minimização dos dados clínicos ANTES desta op — tudo no MESMO atomic.

        Aqui rodam DOIS eventos: a transição (``CASE_STATUS_CLEANED``, payload
        canônico com o ``source`` real) e a auditoria do encerramento
        (``CASE_ADMINISTRATIVELY_CLOSED``). O ``lock_snapshot`` chega pronto do
        serviço (colhido ANTES do force-release, que já zerou os campos de lock
        na instância): ``{had_lock, previous_lock_context, previous_lock_until}``,
        somado a motivo, autor e papel. Source inválido →
        ``TransitionNotAllowed`` sem efeito (django-fsm).
        """
        with transaction.atomic():
            self._run_transition(self._fsm_administratively_close, user=user, role=role)
            CaseEvent.objects.create(
                case_id=self.case_id,
                event_type=CaseEventType.CASE_ADMINISTRATIVELY_CLOSED,
                actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                actor=user,
                actor_role=role or "",
                payload={
                    "reason_code": reason_code,
                    "reason_text": reason_text,
                    "by": user.username if user is not None else "",
                    "role": role or "",
                    **lock_snapshot,
                },
            )

    def close_as_reappearance(self, *, user: User | None = None, role: str | None = None) -> None:
        """AWAITING_DOCTOR → CLEANED (substituição médica por reapresentação).

        Operação FSM nomeada do slice 002 (D4): SÓ o original ainda aguardando
        decisão médica é encerrado, e somente quando o representante já está
        pronto. O serviço ``resolve_medical_replacement``
        (``apps/cases/reappearance.py``) valida identidade/lease/autoridade,
        cria o vínculo e roda a disposição ordinária no MESMO atomic — esta op
        grava só a transição (``CASE_STATUS_CLEANED`` com o ``source`` real).
        Source inválido → ``TransitionNotAllowed`` sem efeito (django-fsm).
        """
        self._run_transition(self._fsm_close_as_reappearance, user=user, role=role)

    def clean(self) -> None:
        super().clean()
        if self.declared_group:
            _validate_declared_group(self.declared_group)

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        if self.declared_group:
            _validate_declared_group(self.declared_group)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )


def case_document_upload_path(instance: CaseDocument, filename: str) -> str:
    """Path de storage seguro do documento do relatório (R1/D1).

    Pasta por caso (``case_documents/<case_id>/``) com nome gerado UUID + ext
    ``.pdf`` — o nome original do upload (controlado pelo usuário) nunca entra
    no path, evitando colisão/sobrescrita e path traversal no filesystem local
    (``MEDIA_ROOT``; sem dependência extra de storage).
    """
    del filename
    return f"case_documents/{instance.case_id}/{uuid.uuid4().hex}.pdf"


class CaseDocument(models.Model):
    """Documento PDF do relatório de regulação, por caso (multi-PDF ordenado, D1).

    O relatório SESAB chega em 1–N PDFs (scanner); ``position`` preserva a
    ordem declarada e o texto é extraído nessa ordem e concatenado em
    ``Case.extracted_text`` (fonte única). Anexos de evidência com OCR (change
    10) NÃO são ``CaseDocument``. Apenas ``application/pdf`` entra aqui — a
    validação é do serviço de criação (apps/intake/services.py), não do model.
    """

    case = models.ForeignKey(Case, on_delete=models.PROTECT, related_name="documents")
    file = models.FileField(upload_to=case_document_upload_path, max_length=255)
    position = models.PositiveSmallIntegerField()
    original_filename = models.CharField(max_length=255)
    content_type = models.CharField(max_length=100)
    size_bytes = models.PositiveBigIntegerField()
    uploaded_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.PROTECT,
        related_name="case_documents_uploaded",
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["position"]
        constraints = [
            models.UniqueConstraint(
                fields=["case", "position"], name="uniq_case_document_position"
            ),
        ]

    def __str__(self) -> str:
        return f"CaseDocument {self.case_id} [{self.position}] {self.original_filename}"


def _validate_declared_group(declared_group: str) -> None:
    """Valida ``Case.declared_group`` contra ``PROCEDURE_GROUPS`` quando preenchido."""
    try:
        get_procedure_group(declared_group)
    except KeyError:
        raise ValidationError(
            {"declared_group": f"grupo fora do catálogo: {declared_group!r}"}
        ) from None


def _validate_procedure_type_in_catalog(procedure_type: str) -> None:
    """Fail-fast (R1): tipo fora do catálogo é rejeitado nomeando o tipo.

    Validação única do campo ``procedure_type`` usada pela ``clean()`` e pelo
    ``save()``. ``bulk_create``/SQL cru seguem sendo o buraco documentado
    padrão do Django (métodos do model não rodam nesses caminhos) — fora de
    cobertura.
    """
    try:
        get_procedure_profile(procedure_type)
    except KeyError:
        raise ValidationError(
            {"procedure_type": f"procedimento fora do catálogo: {procedure_type!r}"}
        ) from None


class CaseProcedure(models.Model):
    """Dimensão de procedimento por caso, neutra (design D2 / padrão ats-web ADR-0004).

        O conjunto de procedimentos de um caso vive exclusivamente nestas rows
        (1–N por caso; no máximo uma row por (case, procedure_type)); declaração
        do NIR (``declared_by_nir``), detecção do pipeline (``detection_status``)
        e disposição médica (``doctor_disposition`` + ``doctor_reason`` +
        ``doctor_decided_at``) são fatos distintos por row. Rows não declaradas
        permanecem (a transformação é auditável); o contrato do conjunto é
    derivado exclusivamente das rows por ``apps/cases/procedures.py`` — as views
    nunca escrevem rows direto. ``procedure_type`` é validado contra o catálogo
    code-first (R1) na ``clean()`` e revalidado no ``save()`` (que também roda
    quando o ``objects.create()`` pula a ``full_clean()``) — tipo fora do
    catálogo é rejeitado nos dois caminhos.
    """

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="procedures")
    procedure_type = models.CharField(max_length=20)
    custom_label = models.CharField(max_length=120, blank=True, default="")
    declared_by_nir = models.BooleanField(default=False)
    detection_status = models.CharField(
        max_length=20,
        choices=DetectionStatus.choices,
        default=DetectionStatus.PENDING,
    )
    doctor_disposition = models.CharField(
        max_length=20,
        choices=DoctorDisposition.choices,
        default=DoctorDisposition.PENDING,
    )
    doctor_reason = models.TextField(blank=True)
    # Instante da decisão médica desta row (acréscimo HMD — o ats-web não tem).
    doctor_decided_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["case", "procedure_type"], name="uniq_case_procedure_type"
            ),
        ]

    def clean(self) -> None:
        super().clean()
        _validate_procedure_type_in_catalog(self.procedure_type)

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        """Persiste a row revalidando o tipo contra o catálogo (R1).

        ``objects.create()``/``get_or_create()`` não rodam a ``full_clean()``;
        o ``save()`` repete a validação do campo como defesa — tipo fora do
        catálogo nunca persiste por esse caminho. ``bulk_create``/SQL cru
        seguem sendo o buraco documentado padrão do Django (fora de cobertura).
        """
        _validate_procedure_type_in_catalog(self.procedure_type)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self) -> str:
        return f"CaseProcedure {self.case_id} [{self.procedure_type}]"


class ProcedureSpecialtyRouting(models.Model):
    """Associação M:N editável entre tipo de procedimento e especialidade médica (R3)."""

    procedure_type = models.CharField(max_length=20)
    specialty = models.ForeignKey(
        "accounts.DoctorSpecialty",
        on_delete=models.PROTECT,
        related_name="procedure_routings",
    )

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["procedure_type", "specialty"],
                name="uniq_procedure_specialty_routing",
            ),
        ]
        verbose_name = "Roteamento de procedimento por especialidade"
        verbose_name_plural = "Roteamentos de procedimento por especialidade"

    def clean(self) -> None:
        super().clean()
        _validate_procedure_type_in_catalog(self.procedure_type)

    def save(
        self,
        *,
        force_insert: bool | tuple[ModelBase, ...] = False,
        force_update: bool = False,
        using: str | None = None,
        update_fields: Iterable[str] | None = None,
    ) -> None:
        _validate_procedure_type_in_catalog(self.procedure_type)
        super().save(
            force_insert=force_insert,
            force_update=force_update,
            using=using,
            update_fields=update_fields,
        )

    def __str__(self) -> str:
        return f"{self.procedure_type} -> {self.specialty}"


class CaseEvent(models.Model):
    """Trilha de auditoria append-only do caso (design D5).

    Fonte de verdade da história do caso: cada transição grava um evento com
    timestamp, ator (usuário ou sistema), papel ativo e payload enxuto. Sem
    métodos de alteração/remoção — as operações de negócio nunca editam a
    trilha.
    """

    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="events")
    timestamp = models.DateTimeField(auto_now_add=True, db_index=True)
    actor_type = models.CharField(max_length=10, choices=ActorType.choices)
    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="case_events",
    )
    # Papel ativo do ator no momento (acréscimo HMD — o ats-web não tem).
    actor_role = models.CharField(max_length=30, blank=True)
    event_type = models.CharField(max_length=80, db_index=True)
    payload = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["timestamp", "id"]

    def __str__(self) -> str:
        return f"CaseEvent {self.event_type} @ {self.timestamp}"


class MessageType(models.TextChoices):
    """Tipo da mensagem da thread de comunicações do caso (design D8)."""

    USER = "user", "Usuário"
    SYSTEM = "system", "Sistema"


class CaseCommunicationMessage(models.Model):
    """Mensagem de comunicação operacional do caso (design D8, slice 005).

    Thread append-only por caso com dois tipos: ``user`` (manual, com autor e
    papel ativo no momento do post) e ``system`` (automática, projetada de
    eventos relevantes da FSM via signal ``CaseEvent.post_save`` — sem autor,
    sem notificação). Espelho do ats-web ``CaseCommunicationMessage``;
    divergência HMD (D8): o post manual é feito por
    ``apps/cases/communications.py::post_user_communication`` com papel
    explícito (o ats-web cria notificações de menção — change 11, fora de
    escopo). ``source_event`` O2O garante no máximo uma mensagem system por
    evento (projeção idempotente, R4).
    """

    message_type = models.CharField(
        max_length=20, choices=MessageType.choices, default=MessageType.USER
    )
    message_id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    case = models.ForeignKey(Case, on_delete=models.CASCADE, related_name="communication_messages")
    author = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="case_communication_messages",
    )
    # Papel ativo do autor no momento do post (design D8).
    author_role = models.CharField(max_length=30, blank=True)
    body = models.TextField()
    source_event = models.OneToOneField(
        CaseEvent,
        null=True,
        blank=True,
        on_delete=models.CASCADE,
        related_name="communication_notice",
    )
    # Tipo canônico do evento projetado (espelho do ``event_type`` da trilha).
    system_event_type = models.CharField(max_length=80, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["created_at"]
        indexes = [
            models.Index(fields=["case", "created_at"]),
        ]

    def __str__(self) -> str:
        if self.message_type == MessageType.SYSTEM:
            return f"CaseCommunicationMessage {self.message_id} [system: {self.system_event_type}]"
        return f"CaseCommunicationMessage {self.message_id} [{self.author_role}]"


# Resoluções de fila com unicidade parcial de UMA aplicada por incoming
# (slice 002, D2): medical_replacement (S2) e scheduling_repeat (S3).
_QUEUE_RESOLUTION_KINDS: list[str] = [
    ResolutionKind.MEDICAL_REPLACEMENT.value,
    ResolutionKind.SCHEDULING_REPEAT.value,
]


class CaseReappearance(models.Model):
    """Vínculo de reapresentação do mesmo pedido (slice 002, D2).

    Liga o caso ``incoming`` (novo envio) ao ``prior`` (caso anterior na fila)
    sob um ``revision_digest`` versionado das fontes/documentos, declaração
    efetiva e identidade dos dois casos. Confirmação/independência pertencem ao
    par+revisão e valem para todos os seus kinds; a unicidade parcial garante
    UMA resolução de FILA aplicada por incoming, enquanto o ``prior_context``
    histórico coexiste sem fechar caso. ``incoming`` nunca é o próprio
    ``prior`` (check) e ciclos são impedidos sob mutex + locks de grupo no
    serviço. ``canonical_case`` aponta quem continua operacional (o novo na
    substituição médica). Os campos de recuperação (``attempt_count``,
    ``first_attempt_at``, ``next_attempt_at``, ``last_reason_code``)
    sustentam o retry limitado do D6 — não são decisões NIR novas.
    """

    id = models.UUIDField(primary_key=True, default=uuid.uuid4, editable=False)
    incoming_case = models.ForeignKey(
        Case, on_delete=models.PROTECT, related_name="reappearance_incoming_links"
    )
    prior_case = models.ForeignKey(
        Case, on_delete=models.PROTECT, related_name="reappearance_prior_links"
    )
    canonical_case = models.ForeignKey(
        Case,
        null=True,
        blank=True,
        on_delete=models.PROTECT,
        related_name="reappearance_canonical_links",
    )
    revision_digest = models.CharField(max_length=80)
    evidence_code = models.CharField(max_length=24)
    state = models.CharField(
        max_length=16,
        choices=ReappearanceState.choices,
        default=ReappearanceState.PENDING,
        db_index=True,
    )
    resolution_kind = models.CharField(max_length=24, choices=ResolutionKind.choices)
    applied_at = models.DateTimeField(null=True, blank=True)
    confirmed_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        null=True,
        blank=True,
        on_delete=models.SET_NULL,
        related_name="reappearance_confirmations",
    )
    confirmed_at = models.DateTimeField(null=True, blank=True)
    attempt_count = models.PositiveIntegerField(default=0)
    first_attempt_at = models.DateTimeField(null=True, blank=True)
    next_attempt_at = models.DateTimeField(null=True, blank=True)
    last_reason_code = models.CharField(max_length=40, blank=True, default="")
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=["incoming_case", "prior_case", "revision_digest", "resolution_kind"],
                name="uniq_reappearance_pair_revision_kind",
            ),
            models.UniqueConstraint(
                fields=["incoming_case"],
                condition=models.Q(
                    state=ReappearanceState.APPLIED,
                    resolution_kind__in=_QUEUE_RESOLUTION_KINDS,
                ),
                name="uniq_reappearance_applied_queue_per_incoming",
            ),
            models.CheckConstraint(
                condition=~models.Q(incoming_case=models.F("prior_case")),
                name="reappearance_incoming_ne_prior",
            ),
        ]

    def __str__(self) -> str:
        return (
            f"CaseReappearance {self.incoming_case_id}→{self.prior_case_id} "
            f"[{self.resolution_kind}/{self.state}]"
        )

"""Serviços do intake do NIR — lote, caso único e reenvios (R1–R4).

Semântica do change intake-batch-semantics (rev. 2, molde ats-web): cada PDF é
o relatório de um paciente e vira **um** ``Case`` (nunca N documentos por
caso) e o tipo de procedimento é único por envio/lote. As TRÊS entradas de
criação compartilham a primitiva de caso único (``create_case_with_documents``):
o envio em lote (``submit_report_batch``) cria N casos independentes com falhas
parciais (cada arquivo é uma transação; erro por arquivo preserva os casos já
criados), o reenvio de documentos do gate (``resubmit_case_documents``) exige
exatamente 1 PDF e o reenvio corrigido (``create_corrected_resubmission``) cria
1 caso novo vinculado com 1 PDF + 1 tipo + anexos.

Referência de padrão: ats-web ``apps/intake/services.py``
(``validate_single_file``/``validate_batch`` + ``process_uploaded_files``).
Divergências deliberadas do HMD: a validação é **PDF-only** própria
(content-type ``application/pdf`` + extensão + tamanho — o
``validate_attachment_file`` do ats-web aceita JPEG/PNG para anexos) e a
criação dispara o processamento FORA da transação (slice 003, D7: inline em
dev/teste ou enqueue no cluster pdf do django-q2).

Contrato de falha (D1): a validação de arquivo/tipo roda ANTES de persistir na
primitiva de caso único e, no lote, cada arquivo vira erro nomeado preservando
os casos já criados — inclusive exceção inesperada de persistência (storage/
DB), sem 500 silencioso. Na primitiva, uma transação única cria ``Case(NEW)`` +
1 ``CaseDocument`` + anexos opcionais + declaração do tipo
(``set_declared_procedures`` + evento). Como o rollback do banco não reverte o
filesystem, exceção após gravação de arquivos dispara limpeza compensatória
best-effort (unlink) — design D7.
"""

from __future__ import annotations

import logging
from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Any

from django.conf import settings
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import UploadedFile
from django.db import transaction
from django.http import Http404
from django.utils import timezone

from apps.attachments.models import CaseAttachment
from apps.attachments.services import AttachmentValidationError, validate_attachments
from apps.cases.events import CaseEventType
from apps.cases.locks import CaseLockConflictError, claim_case_lock, release_case_lock
from apps.cases.models import (
    PROCEDURE_DIVERGENCE_REASON,
    ActorType,
    Case,
    CaseDocument,
    CaseEvent,
    CaseProcedure,
    CaseStatus,
    DetectionStatus,
)
from apps.cases.procedure_catalog import get_procedure_group, get_procedure_profile
from apps.cases.procedure_review import (
    PROCEDURE_REVIEW_VERSION,
    REVIEW_LOCK_CONTEXT,
    REVIEW_ROLE,
    anonymized_text_digest_for_case,
    has_procedure_review_marker,
    latest_review_event,
    pseudonym_map_digest_for_case,
    source_fingerprint_for_case,
)
from apps.cases.procedures import get_declared_procedure_types, set_declared_procedures
from apps.intake.tasks import enqueue_case_processing

if TYPE_CHECKING:
    from apps.accounts.models import User

logger = logging.getLogger(__name__)

# Único content-type aceito para documentos do relatório (R3/D1).
PDF_CONTENT_TYPE = "application/pdf"

# Mensagem única do bloqueio fail-closed do intake (D7): usada pelo guard de
# serviço (ValueError nomeado) e pelo flash das views de POST.
INTAKE_DISABLED_MESSAGE = "O envio de relatórios está desabilitado neste ambiente."


class IntakeValidationError(ValueError):
    """Upload rejeitado SEM efeito: lote inválido ou intake desabilitado —
    nada foi persistido (R3; guard do slice 002 do pilot-deployment)."""


def _assert_intake_enabled() -> None:
    """Fail-closed: bloqueia o intake quando ``INTAKE_ENABLED`` é falso (D7).

    Guard no TOPO das três funções de criação (nova, reenvio corrigido e
    reprocessamento do gate), ANTES de qualquer validação, escrita de banco ou
    gravação de arquivo — cobre qualquer caller, não só as rotas HTTP
    (``ValueError`` nomeado: ``INTAKE_DISABLED_MESSAGE``). O default é true em
    dev/teste e false em produção (fase 1 do piloto).
    """
    if not settings.INTAKE_ENABLED:
        raise IntakeValidationError(INTAKE_DISABLED_MESSAGE)


class CaseNotRetainedError(Exception):
    """Ação de revisão do gate sobre caso fora da retenção — sem efeito (R3/D6).

    Pré-condição das ações do gate (liberar/reenviar): caso do criador (escopo
    da view) em ``PDF_EXTRACTING`` com ``manual_review_required=True``. Entre o
    GET do detalhe e o POST o caso pode ter saído da retenção (concorrência
    com outra ação do gate ou com o worker) — a divergência vira esta exceção e
    a view responde 400 sem efeito colateral.
    """


def _validate_document_file(uploaded_file: UploadedFile[Any]) -> None:
    """Valida um único arquivo do lote (PDF-only), nomeando o arquivo no erro."""
    file_name = uploaded_file.name or ""
    file_size = uploaded_file.size or 0
    content_type = (uploaded_file.content_type or "").lower()

    if content_type != PDF_CONTENT_TYPE:
        raise IntakeValidationError(
            f'"{file_name}" não é um PDF (tipo de conteúdo: {content_type or "não informado"}).'
        )
    if not file_name.lower().endswith(".pdf"):
        raise IntakeValidationError(f'"{file_name}" não tem extensão .pdf.')

    max_bytes = settings.INTAKE_MAX_UPLOAD_BYTES_PER_FILE
    if file_size > max_bytes:
        raise IntakeValidationError(
            f'"{file_name}" excede o limite de {max_bytes // (1024 * 1024)} MB '
            f"por arquivo ({file_size / (1024 * 1024):.1f} MB)."
        )


def _validate_batch(uploaded_files: list[UploadedFile[Any]]) -> None:
    """Valida os limites do LOTE (não-vazio, contagem e tamanho total).

    Validação de nível de lote (design D1, passo 3): roda uma vez por envio,
    ANTES do loop por arquivo. O tamanho/tipo de cada arquivo é validado no
    loop (``_validate_document_file``), para virar erro por arquivo.
    """
    if not uploaded_files:
        raise IntakeValidationError("Envie ao menos um arquivo PDF do relatório.")
    max_files = settings.INTAKE_MAX_FILES_PER_BATCH
    if len(uploaded_files) > max_files:
        raise IntakeValidationError(
            f"Máximo de {max_files} arquivos PDF por lote. Recebidos: {len(uploaded_files)}."
        )
    total_bytes = sum(uploaded_file.size or 0 for uploaded_file in uploaded_files)
    max_batch_bytes = settings.INTAKE_MAX_UPLOAD_BYTES_PER_BATCH
    if total_bytes > max_batch_bytes:
        raise IntakeValidationError(
            f"Tamanho total do lote ({total_bytes / (1024 * 1024):.1f} MB) "
            f"excede o limite de {max_batch_bytes // (1024 * 1024)} MB."
        )


def _validate_single_document(uploaded_files: list[UploadedFile[Any]]) -> None:
    """Exige EXATAMENTE 1 PDF (reenvio de documentos do gate — R3/D2).

    0 ou >1 arquivo → erro nomeado, nada alterado; com 1 arquivo valida o
    PDF/tamanho pela mesma checagem do lote (``_validate_document_file``).
    """
    if len(uploaded_files) != 1:
        raise IntakeValidationError(
            f"O reenvio aceita exatamente 1 PDF do relatório. Recebidos: {len(uploaded_files)}."
        )
    _validate_document_file(uploaded_files[0])


def _validate_declared_type(procedure_type: str) -> None:
    """Valida o tipo ÚNICO declarado do envio: presente e no catálogo (legado)."""
    if not procedure_type:
        raise IntakeValidationError("Informe um único tipo de procedimento do relatório.")
    try:
        get_procedure_profile(procedure_type)
    except KeyError as exc:
        raise IntakeValidationError(str(exc)) from None


def _validate_declared_group(declared_group: str) -> None:
    """Valida o grupo SUREM ÚNICO declarado do envio contra ``PROCEDURE_GROUPS`` (R2)."""
    if not declared_group:
        raise IntakeValidationError("Informe um único grupo de procedimento do relatório.")
    try:
        get_procedure_group(declared_group)
    except KeyError as exc:
        raise IntakeValidationError(str(exc)) from None


def _delete_saved_files_best_effort(saved_names: Iterable[str]) -> None:
    """Limpeza compensatória dos arquivos físicos já gravados (best-effort, D7)."""
    for name in saved_names:
        try:
            default_storage.delete(name)
        except OSError:
            logger.warning("falha ao remover arquivo compensatório: %s", name, exc_info=True)


def submit_report_batch(
    *,
    user: User,
    role: str | None,
    files: Iterable[UploadedFile[Any]],
    declared_group: str = "",
    procedure_type: str = "",
    attachments: Sequence[UploadedFile[Any]] = (),
) -> tuple[list[Case], list[str]]:
    """Envia 1–N PDFs (um relatório por PDF) declarando um grupo SUREM único (R2).

    Aceita ``declared_group`` como caminho principal e ``procedure_type`` apenas
    como fallback legado para callers de outros apps antes do slice 004.
    """
    _assert_intake_enabled()
    uploaded_files = list(files)
    attachment_files = list(attachments)

    # 2. Grupo único do lote — sem grupo/tipo válido, nenhum caso é criado.
    try:
        if declared_group:
            _validate_declared_group(declared_group)
        elif procedure_type:
            _validate_declared_type(procedure_type)
        else:
            _validate_declared_group("")
    except IntakeValidationError as exc:
        return [], [str(exc)]

    # 3. Limites de lote (vazio/contagem/tamanho total).
    try:
        _validate_batch(uploaded_files)
    except IntakeValidationError as exc:
        return [], [str(exc)]

    # 4. Anexos: só com exatamente 1 PDF; multi-PDF registra erro não-bloqueante.
    attachment_error: str | None = None
    if attachment_files:
        try:
            validate_attachments(attachment_files, pdf_count=len(uploaded_files))
        except AttachmentValidationError as exc:
            attachment_error = str(exc)
            if len(uploaded_files) == 1:
                return [], [str(exc)]

    carries_attachments = bool(attachment_files) and attachment_error is None

    # 5. Loop por arquivo: cada caso é uma transação independente (parcial).
    cases: list[Case] = []
    errors: list[str] = []
    for uploaded_file in uploaded_files:
        try:
            case = create_case_with_documents(
                user=user,
                role=role,
                file=uploaded_file,
                declared_group=declared_group,
                procedure_type=procedure_type,
                attachments=attachment_files if carries_attachments else (),
            )
        except IntakeValidationError as exc:
            errors.append(str(exc))
        except Exception:  # noqa: BLE001 — erro por arquivo (storage/DB), sem 500
            logger.exception("intake_batch_case_failed file=%s", uploaded_file.name or "")
            errors.append(f'"{uploaded_file.name or ""}" não pôde ser processado (erro interno).')
        else:
            cases.append(case)

    # 6. Erro multi-PDF de anexos entra ao fim, após os casos criados.
    if attachment_error is not None:
        errors.append(attachment_error)

    return cases, errors


def create_case_with_documents(
    *,
    user: User,
    role: str | None,
    file: UploadedFile[Any],
    declared_group: str = "",
    procedure_type: str = "",
    attachments: Sequence[UploadedFile[Any]] = (),
    corrects_case: Case | None = None,
    correction_reason: str = "",
    correction_created_by: User | None = None,
) -> Case:
    """Cria atomicamente um caso em NEW com 1 documento e grupo SUREM declarado (R2).

    Quando ``declared_group`` é informado (caminho principal, D4), grava
    ``Case.declared_group`` e registra ``CASE_PROCEDURES_DECLARED`` na trilha
    sem criar ``CaseProcedure`` artificial (materialização ocorre pós-LLM1).
    Mantém ``procedure_type`` opcional apenas para compatibilidade legada de
    testes de outros apps durante a transição antes do slice 004.
    """
    _assert_intake_enabled()
    attachment_files = list(attachments)
    _validate_document_file(file)
    if declared_group:
        _validate_declared_group(declared_group)
    elif procedure_type:
        _validate_declared_type(procedure_type)
    else:
        _validate_declared_group("")
    # Anexo inválido rejeita TUDO antes de qualquer gravação (nem caso, nem
    # documentos) — validação pura, sem efeito (R2/D2).
    validate_attachments(attachment_files, pdf_count=1)

    saved_file_names: list[str] = []
    try:
        with transaction.atomic():
            case = Case.objects.create(
                created_by=user,
                declared_group=declared_group,
                corrects_case=corrects_case,
                correction_reason=correction_reason,
                correction_created_by=correction_created_by,
            )
            document = CaseDocument(
                case=case,
                position=1,
                original_filename=file.name or "",
                content_type=(file.content_type or "").lower(),
                size_bytes=file.size or 0,
                uploaded_by=user,
            )
            # Grava o arquivo antes do INSERT para conhecer o nome no storage e
            # poder compensar (unlink) se algo falhar depois.
            document.file.save(document.original_filename, file, save=False)
            stored_name = document.file.name
            if stored_name:
                saved_file_names.append(stored_name)
            document.save()
            for uploaded_attachment in attachment_files:
                attachment = CaseAttachment(
                    case=case,
                    original_filename=uploaded_attachment.name or "",
                    content_type=(uploaded_attachment.content_type or "").lower(),
                    size_bytes=uploaded_attachment.size or 0,
                    uploaded_by=user,
                )
                # Arquivo gravado antes do INSERT (mesmo padrão dos docs): o
                # upload_to gera o UUID no callable e a limpeza compensatória
                # abaixo cobre os arquivos já escritos se algo falhar depois.
                attachment.file.save(
                    uploaded_attachment.name or "", uploaded_attachment, save=False
                )
                stored_name = attachment.file.name
                if stored_name:
                    saved_file_names.append(stored_name)
                attachment.save()
            if declared_group:
                CaseEvent.objects.create(
                    case=case,
                    event_type=CaseEventType.CASE_PROCEDURES_DECLARED,
                    actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                    actor=user,
                    actor_role=role or "",
                    payload={"declared_group": declared_group},
                )
            else:
                set_declared_procedures(case, (procedure_type,), user=user, role=role)
            # Marca prospectiva do contrato de revisão (slice 002, D1): só os
            # casos criados a partir daqui a recebem, no mesmo atomic da
            # criação — lote e reenvio corrigido herdam pela primitiva; o
            # original encerrado e os casos anteriores nunca são remarcados.
            CaseEvent.objects.create(
                case=case,
                event_type=CaseEventType.CASE_PROCEDURE_REVIEW_ENABLED,
                actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                actor=user,
                actor_role=role or "",
                payload={"version": PROCEDURE_REVIEW_VERSION},
            )
    except BaseException:
        _delete_saved_files_best_effort(saved_file_names)
        raise
    # Fora da transação (D7): enfileira no cluster pdf ou executa inline.
    enqueue_case_processing(case)
    return case


# ── Ações de revisão do gate NIR (slice 005, design D6/D7) ─────────────────
# ``release_retained_case``/``resubmit_case_documents`` implementam as duas
# ações de revisão do gate (liberar/reenviar), operáveis por qualquer ``nir``
# (equipe — caso de qualquer criador, com o operador como ator do evento).
# A liberação (R7, change llm-pipeline-per-type slice 004)
# DESPACHA pela retenção: formato (``PDF_EXTRACTING``) → ``complete_pdf_``
# ``extraction`` (comportamento atual) e divergência de procedimentos
# (``LLM_EXTRACTING`` + ``procedure_divergence``) →
# ``bypass_pipeline_divergence``. O reenvio continua exclusivo da retenção de
# formato. Ambas rodam em transação com ``select_for_update`` no ``Case`` e
# re-check DENTRO da transação das pré-condições: 1) papel ``nir``
# (``PermissionError`` sem vínculo — defesa em profundidade, D1);
# 2) retenção (``CaseNotRetainedError`` → 400); 3) lock ativo não-expirado
# (``CaseLockConflictError`` — D6). Retenção precede o lock ativo:
# caso não-retido responde 400 mesmo sob lease ativa (R3).
# Divergências marcadas vs ats-web ``scope_gate_bypass``: aqui o bypass usa
# transições existentes (nenhum estado novo) e o reenvio substitui os
# ``CaseDocument`` zerando flag/texto/nº antes de reenfileirar (D6/D7).


# Campos zerados pelo reenvio (R2): texto/nº extraídos, metadados do
# cabeçalho SESAB (changes sesab-header-extraction e painel-ats-parity, slices
# 001 — derivados do documento corrente, unidade de origem inclusa) e
# flag/motivo do gate.
_RESUBMIT_CLEARED_FIELDS = (
    "extracted_text",
    "agency_record_number",
    "agency_record_extracted_at",
    "patient_age",
    "patient_gender",
    "patient_race",
    "days_on_screen",
    "patient_cns",
    "origin_unit",
    "transport_type",
    "manual_review_required",
    "manual_review_reason",
)


def _assert_nir_role(user: User | None, role: str | None, *, action: str = "Ação de gate") -> None:
    """Re-check DENTRO da transação: papel ativo ``nir`` com vínculo real (equipe).

    Defesa em profundidade (visibilidade-por-equipe, D1): o guard de papel da
    view pode estar stalado (``active_role == "nir"`` sem vínculo no banco
    após revogação) — o serviço consulta o vínculo real
    (``user.roles.filter(...)``), não a sessão. Papel alegado fora de ``nir``
    ou ator sem o papel → ``PermissionError`` (a view traduz em 403). Roda
    ANTES das checagens de retenção e de lock ativo. ``action`` nomeia a
    ação na mensagem (paridade semântica por fluxo — ex.: ``"Confirmação de
    procedimento"``), mantendo o texto idêntico ao inline histórico.
    """
    if role != REVIEW_ROLE:
        raise PermissionError(f"{action} restrita ao papel nir.")
    if user is None or not user.roles.filter(name=REVIEW_ROLE).exists():
        raise PermissionError(f"{action} restrita ao papel nir.")


def _assert_no_active_lock(case: Case) -> None:
    """Conflita com lock ativo não-expirado (D6) — sem efeito.

    A semântica espelha ``apps/cases/locks.py``: ``locked_until`` no futuro =
    lock ativo de outro ator (ex.: worker reprocessando o caso) →
    ``CaseLockConflictError``; lease expirada/vazia → a ação prossegue
    (assumível, como no claim).
    """
    if case.locked_until is not None and case.locked_until > timezone.now():
        owner = case.locked_by.display_name if case.locked_by is not None else "sistema"
        context = case.lock_context or "(sem contexto)"
        raise CaseLockConflictError(
            f"caso {case.case_id} está sob lock ativo de {owner} "
            f"(contexto {context!r}) — aguarde o processamento terminar e tente novamente."
        )


def _assert_format_retained(case: Case) -> None:
    """Re-check DENTRO da transação: caso retido por FORMATO (R7).

    ``PDF_EXTRACTING`` + flag — a retenção do gate de regulação (slice 003).
    O reenvio de documentos é exclusivo desta retenção. Estado divergente do
    GET do detalhe (concorrência) → ``CaseNotRetainedError`` sem efeito.
    """
    if case.status != CaseStatus.PDF_EXTRACTING or not case.manual_review_required:
        raise CaseNotRetainedError(
            "Este caso não está retido para revisão do gate — recarregue a página."
        )


def _assert_releasable(case: Case) -> None:
    """Re-check DENTRO da transação: caso liberável pelo gate (R7).

    Liberação despacha pelas duas retenções suportadas: formato
    (``PDF_EXTRACTING`` + flag) ou divergência de procedimentos
    (``LLM_EXTRACTING`` + flag + ``manual_review_reason=procedure_divergence``).
    Qualquer outro estado/motivo → ``CaseNotRetainedError`` (400 sem efeito).
    """
    if case.status == CaseStatus.PDF_EXTRACTING and case.manual_review_required:
        return
    if (
        case.status == CaseStatus.LLM_EXTRACTING
        and case.manual_review_required
        and case.manual_review_reason == PROCEDURE_DIVERGENCE_REASON
    ):
        return
    raise CaseNotRetainedError(
        "Este caso não está retido para revisão do gate — recarregue a página."
    )


def release_retained_case(
    *,
    case: Case,
    user: User,
    role: str | None,
) -> CaseStatus:
    """Libera caso retido: despacho pela (estado, razão) da retenção (R7).

    ``select_for_update`` no ``Case`` + re-check DENTRO da transação das
    pré-condições: papel ``nir`` (equipe — qualquer criador; papel revogado →
    ``PermissionError``), liberável e sem lock ativo. Efeito na mesma transação:

    - ``PDF_EXTRACTING`` (retenção de FORMATO) → ``complete_pdf_extraction``
      (→ ANONYMIZING), flags zeradas e ``CASE_GATE_BYPASSED`` com o motivo
      original — comportamento atual, intacto;
    - ``LLM_EXTRACTING`` + ``procedure_divergence`` →
      ``bypass_pipeline_divergence`` (→ LLM_SUMMARIZING, eventos de transição
      + ``CASE_GATE_BYPASSED`` com ``reason=procedure_divergence``), flags
      zeradas — o conjunto declarado é preservado (design D5).

    Devolve o estado-alvo alcançado (a view diferencia a mensagem de sucesso).

    Raises:
        PermissionError: papel ativo não-``nir`` ou ator sem o papel ``nir``.
        CaseNotRetainedError: caso fora das duas retenções (sem efeito).
        CaseLockConflictError: lock ativo não-expirado de outro ator (sem efeito).
    """
    with transaction.atomic():
        locked = Case.objects.select_for_update().get(pk=case.pk)
        _assert_nir_role(user, role)
        _assert_releasable(locked)
        # Contrato novo (slice 002, D1): divergência de caso marcado só se
        # resolve pela confirmação explícita — o bypass simples é recusado
        # sem efeito, sem job e sem confirmação (precede o lock ativo: 400).
        if (
            locked.status == CaseStatus.LLM_EXTRACTING
            and locked.manual_review_reason == PROCEDURE_DIVERGENCE_REASON
            and has_procedure_review_marker(locked)
        ):
            raise CaseNotRetainedError(
                "Este caso está sob o novo contrato de revisão — a divergência "
                "só pode ser resolvida pela confirmação explícita do procedimento."
            )
        _assert_no_active_lock(locked)
        if locked.status == CaseStatus.PDF_EXTRACTING:
            retention_reason = locked.manual_review_reason
            locked.complete_pdf_extraction(user=user, role=role)
            locked.manual_review_required = False
            locked.manual_review_reason = ""
            locked.save(update_fields=["manual_review_required", "manual_review_reason"])
            CaseEvent.objects.create(
                case_id=locked.case_id,
                event_type=CaseEventType.CASE_GATE_BYPASSED,
                actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                actor=user,
                actor_role=role or "",
                payload={"reason": retention_reason},
            )
            return CaseStatus.ANONYMIZING

        # LLM_EXTRACTING + procedure_divergence: bypass auditado (R6/R7). A
        # transição grava os dois eventos; aqui só zeramos as flags (mesmo
        # atomic — a transição não conhece a retenção).
        locked.bypass_pipeline_divergence(user=user, role=role)
        locked.manual_review_required = False
        locked.manual_review_reason = ""
        locked.save(update_fields=["manual_review_required", "manual_review_reason"])
        return CaseStatus.LLM_SUMMARIZING


def _validate_review_acknowledgment(review_acknowledged: object) -> None:
    """Consentimento explícito de leitura (D2): só ``True`` ou ``"on"``.

    Qualquer outro valor — inclusive strings não-vazias como ``"false"``,
    ``"off"`` ou números — é recusado sem efeitos (sem consentimento por
    truthiness, sem default verdadeiro).
    """
    if review_acknowledged is True or review_acknowledged == "on":
        return
    raise ValueError("Confirme que leu o relatório principal para validar o procedimento.")


def _validate_review_justification(review_justification: object) -> str:
    """Justificativa livre da confirmação (D1): trim, 1–500 úteis, sem NUL.

    Devolve o texto com trim para a auditoria; vazia, longa demais ou com
    U+0000 é recusada ANTES de qualquer efeito (sem truncamento silencioso).
    """
    if not isinstance(review_justification, str):
        raise ValueError("Informe a justificativa da confirmação (1-500 caracteres).")
    text = review_justification.strip()
    if not text:
        raise ValueError("Informe a justificativa da confirmação (1-500 caracteres).")
    if len(text) > 500:
        raise ValueError("Justificativa excede 500 caracteres.")
    if "\x00" in text:
        raise ValueError("Justificativa contém caractere inválido.")
    return text


def confirm_case_procedure_review(
    *,
    case: Case,
    user: User,
    role: str | None,
    declared_group: str = "",
    procedure_type: str = "",
    review_acknowledged: object,
    review_justification: object,
    review_event_id: object,
    source_fingerprint: object,
) -> Case:
    """Confirma um procedimento após revisão e reprocessa o mesmo caso (D2).

    Serviço vertical R1–R2: valida ator NIR (papel ativo + vínculo do ator ao
    papel — equipe, qualquer criador, com o operador como ator do evento),
    marcador
    D1, retenção por divergência em ``LLM_EXTRACTING``, ausência de decisão
    médica, seleção única do catálogo, consentimento, justificativa, revisão
    mais recente e fingerprint da fonte — tudo sob ``select_for_update`` + lease
    curta do contexto ``nir_procedure_review`` no atomic durável real
    (``atomic(durable=True)`` — nenhum atomic externo de produção atrasa o
    callback). No mesmo atomic: limpa os quatro derivados, reseta a detecção
    (sem apagar rows), troca a declaração via serviço existente, zera flags,
    grava a confirmação com snapshot do servidor (digests) e executa a FSM
    ``reprocess_after_procedure_review`` (self-transition com pedido
    referenciando a confirmação); lease liberada antes do commit que dispara
    o worker via signal. Falha em qualquer etapa desfaz tudo (rollback total).

    Raises:
        Http404: caso inexistente (sem vazar informação).
        PermissionError: papel ativo não-NIR ou ator sem o papel ``nir``.
        CaseLockConflictError: lease ativa de outro ator (409 na view futura).
        ValueError: marcador/estado/flag, decisão médica, seleção,
            consentimento, justificativa, revisão ou fonte obsoletos/ausentes
            (400 na view futura) — nunca muta o caso.
    """
    _validate_review_acknowledgment(review_acknowledged)
    justification = _validate_review_justification(review_justification)
    use_group_flow = bool(declared_group) or not procedure_type
    if use_group_flow:
        if not isinstance(declared_group, str) or not declared_group:
            raise ValueError("Selecione um grupo válido do catálogo.")
        try:
            get_procedure_group(declared_group)
        except KeyError as exc:
            raise ValueError(str(exc)) from None
    else:
        if not isinstance(procedure_type, str) or not procedure_type:
            raise ValueError("Informe um único tipo de procedimento do relatório.")
        try:
            get_procedure_profile(procedure_type)
        except KeyError as exc:
            raise ValueError(str(exc)) from None
    if isinstance(review_event_id, int) and not isinstance(review_event_id, bool):
        review_pk = review_event_id
    elif isinstance(review_event_id, str):
        try:
            review_pk = int(review_event_id)
        except ValueError:
            raise ValueError(
                "Revisão de origem inválida; reabra o caso e confirme novamente."
            ) from None
    else:
        raise ValueError("Revisão de origem inválida; reabra o caso e confirme novamente.")
    if not isinstance(source_fingerprint, str) or not source_fingerprint:
        raise ValueError("Identificação da fonte ausente; reabra o caso e confirme novamente.")

    with transaction.atomic(durable=True):
        try:
            locked = Case.objects.select_for_update().get(pk=case.pk)
        except Case.DoesNotExist:
            raise Http404 from None
        _assert_nir_role(user, role, action="Confirmação de procedimento")
        if not has_procedure_review_marker(locked):
            raise ValueError(
                "Este caso não está sob o contrato de revisão de procedimento — "
                "recarregue a página."
            )
        if (
            locked.status != CaseStatus.LLM_EXTRACTING
            or not locked.manual_review_required
            or locked.manual_review_reason != PROCEDURE_DIVERGENCE_REASON
        ):
            raise ValueError(
                "Este caso não está retido por divergência de procedimento — recarregue a página."
            )
        if CaseProcedure.objects.filter(case=locked).exclude(doctor_disposition="pending").exists():
            raise ValueError("Caso com decisão médica registrada não pode ser confirmado.")
        review = latest_review_event(locked)
        if review is None or review.pk != review_pk:
            raise ValueError(
                "A revisão mudou desde a abertura; reabra o caso e confirme novamente."
            )
        source_current = source_fingerprint_for_case(locked)
        if source_current is None:
            raise ValueError("Fonte principal indisponível; reabra o caso ou fale com o suporte.")
        if source_current != source_fingerprint:
            raise ValueError("A fonte principal mudou desde a abertura; revise a fonte atual.")
        anonymized_current = anonymized_text_digest_for_case(locked)
        map_current = pseudonym_map_digest_for_case(locked)
        review_payload = review.payload if isinstance(review.payload, dict) else {}
        for digest_key, digest_current in (
            ("source_fingerprint", source_current),
            ("anonymized_text_digest", anonymized_current),
            ("pseudonym_map_digest", map_current),
        ):
            snapshot = review_payload.get(digest_key)
            if (
                not isinstance(snapshot, str)
                or not snapshot.startswith("v1:")
                or snapshot != digest_current
            ):
                raise ValueError(
                    "Fonte, texto anonimizado ou mapa mudou desde a revisão; "
                    "reabra o caso ou fale com o suporte."
                )
        previous_declared_group = locked.declared_group
        previous_declared = list(get_declared_procedure_types(locked))
        lock = claim_case_lock(locked, user=user, context=REVIEW_LOCK_CONTEXT, role=REVIEW_ROLE)
        locked.refresh_from_db()
        locked.structured_data = {}
        locked.summary_text = ""
        locked.policy_result = {}
        locked.suggested_action = {}
        locked.save(
            update_fields=["structured_data", "summary_text", "policy_result", "suggested_action"]
        )
        if use_group_flow:
            CaseProcedure.objects.filter(case=locked).update(
                detection_status=DetectionStatus.PENDING,
                declared_by_nir=False,
            )
            locked.declared_group = declared_group
            locked.manual_review_required = False
            locked.manual_review_reason = ""
            locked.save(
                update_fields=["declared_group", "manual_review_required", "manual_review_reason"]
            )
            CaseEvent.objects.create(
                case=locked,
                event_type=CaseEventType.CASE_PROCEDURES_DECLARED,
                actor_type=ActorType.USER,
                actor=user,
                actor_role=REVIEW_ROLE,
                payload={"declared_group": declared_group},
            )
            confirmation_payload: dict[str, object] = {
                "version": PROCEDURE_REVIEW_VERSION,
                "review_event_id": review.pk,
                "previous_declared_group": previous_declared_group,
                "confirmed_group": declared_group,
                "selection_changed": previous_declared_group != declared_group,
                "justification": justification,
                "source_fingerprint": source_current,
                "anonymized_text_digest": anonymized_current,
                "pseudonym_map_digest": map_current,
            }
        else:
            CaseProcedure.objects.filter(case=locked).update(
                detection_status=DetectionStatus.PENDING
            )
            set_declared_procedures(locked, (procedure_type,), user=user, role=REVIEW_ROLE)
            locked.manual_review_required = False
            locked.manual_review_reason = ""
            locked.save(update_fields=["manual_review_required", "manual_review_reason"])
            confirmation_payload = {
                "version": PROCEDURE_REVIEW_VERSION,
                "review_event_id": review.pk,
                "previous_declared_procedures": previous_declared,
                "confirmed_procedures": [procedure_type],
                "selection_changed": previous_declared != [procedure_type],
                "justification": justification,
                "source_fingerprint": source_current,
                "anonymized_text_digest": anonymized_current,
                "pseudonym_map_digest": map_current,
            }
        confirmation = CaseEvent.objects.create(
            case=locked,
            event_type=CaseEventType.CASE_PROCEDURE_REVIEW_CONFIRMED,
            actor_type=ActorType.USER,
            actor=user,
            actor_role=REVIEW_ROLE,
            payload=confirmation_payload,
        )
        locked.reprocess_after_procedure_review(
            user=user, role=REVIEW_ROLE, confirmation_event_id=confirmation.pk
        )
        release_case_lock(locked, lock.token)
        locked.refresh_from_db()
        return locked


def resubmit_case_documents(
    *,
    case: Case,
    user: User,
    role: str | None,
    files: Iterable[UploadedFile[Any]],
) -> None:
    """Reenvia os documentos de um caso retido e reenfileira o processamento (R3).

    Substitui os documentos do caso retido por **exatamente 1** PDF novo
    (design D2/P0-1): 0 ou >1 arquivo → erro nomeado sem efeito (validação
    ANTES da transação, fonte única ``_validate_single_document``). Na
    transação, com ``select_for_update`` + re-check das pré-condições
    (papel ``nir`` da equipe → retido → sem lock ativo): remove os
    ``CaseDocument`` antigos, grava o novo (position 1) e zera
    ``extracted_text``/``agency_record_number``/``agency_record_extracted_at``/
    ``manual_review_*`` — e registra ``CASE_GATE_DOCUMENTS_RESUBMITTED`` com o
    operador como ator (payload mínimo PHI-free, padrão do ``CASE_GATE_BYPASSED``). Exceção após gravação de arquivos físicos dispara a
    limpeza compensatória best-effort dos caminhos novos (D7); os arquivos
    antigos só são removidos após todas as escritas do banco terem sucesso (o
    rollback não reverte o filesystem). Fora da transação, reenfileira o
    processamento (inline em dev/teste ou enqueue no cluster pdf — slice 003).

    Raises:
        IntakeValidationError: não é exatamente 1 PDF válido (nada muda).
        PermissionError: papel ativo não-``nir`` ou ator sem o papel ``nir``.
        CaseNotRetainedError: caso fora da retenção (sem efeito).
        CaseLockConflictError: lock ativo não-expirado de outro ator (sem efeito).
    """
    _assert_intake_enabled()
    uploaded_files = list(files)
    _validate_single_document(uploaded_files)

    with transaction.atomic():
        locked = Case.objects.select_for_update().get(pk=case.pk)
        _assert_nir_role(user, role)
        _assert_format_retained(locked)
        _assert_no_active_lock(locked)
        retention_reason = locked.manual_review_reason
        old_documents = list(locked.documents.all())
        old_file_names = [document.file.name for document in old_documents if document.file.name]
        locked.documents.all().delete()

        saved_file_names: list[str] = []
        try:
            for position, uploaded_file in enumerate(uploaded_files, start=1):
                document = CaseDocument(
                    case=locked,
                    position=position,
                    original_filename=uploaded_file.name or "",
                    content_type=(uploaded_file.content_type or "").lower(),
                    size_bytes=uploaded_file.size or 0,
                    uploaded_by=user,
                )
                # Grava o arquivo antes do INSERT para conhecer o nome no
                # storage e poder compensar (unlink) se algo falhar depois.
                document.file.save(document.original_filename, uploaded_file, save=False)
                stored_name = document.file.name
                if stored_name:
                    saved_file_names.append(stored_name)
                document.save()
            locked.extracted_text = ""
            locked.agency_record_number = ""
            locked.agency_record_extracted_at = None
            locked.patient_age = None
            locked.patient_gender = ""
            locked.patient_race = ""
            locked.days_on_screen = None
            # R1 (reapresentacao-casos-filas, slice 001): o CNS estrutural é
            # zerado IMEDIATAMENTE, antes de reagendar — o documento
            # substituído limpa a identidade antiga; o reprocessamento o
            # sobrescreve (inclusive com vazio).
            locked.patient_cns = ""
            locked.origin_unit = ""
            locked.transport_type = None
            locked.manual_review_required = False
            locked.manual_review_reason = ""
            locked.save(update_fields=_RESUBMIT_CLEARED_FIELDS)
            CaseEvent.objects.create(
                case=locked,
                event_type=CaseEventType.CASE_GATE_DOCUMENTS_RESUBMITTED,
                actor_type=ActorType.USER if user is not None else ActorType.SYSTEM,
                actor=user,
                actor_role=role or "",
                payload={"reason": retention_reason},
            )
        except BaseException:
            _delete_saved_files_best_effort(saved_file_names)
            raise
        # Remoção física dos documentos antigos apenas após as escritas de
        # banco terem sucesso: rollback da transação restauraria as rows, e os
        # arquivos já removidos não voltariam (limitação documentada do D7).
        _delete_saved_files_best_effort(old_file_names)
    # Fora da transação (D7): reprocessa inline ou enfileira no cluster pdf.
    enqueue_case_processing(locked)


# ── Reenvio corrigido de caso encerrado (nir-result-closure, D4) ──────────


def create_corrected_resubmission(
    *,
    original_case: Case,
    user: User,
    role: str | None,
    file: UploadedFile[Any],
    correction_reason: str,
    declared_group: str = "",
    procedure_type: str = "",
    attachments: Sequence[UploadedFile[Any]] = (),
) -> Case:
    """Cria um NOVO caso vinculado a um caso encerrado de qualquer criador (R2/D4).

    Valida motivo, estado ``CLEANED``, PDF único e grupo SUREM único (ou
    ``procedure_type`` legado em callers pré-slice-004).
    """
    _assert_intake_enabled()
    reason = (correction_reason or "").strip()
    if not reason:
        raise IntakeValidationError("Informe o motivo do reenvio corrigido.")
    if original_case.status != CaseStatus.CLEANED:
        raise IntakeValidationError(
            "reenvio corrigido disponível apenas para casos encerrados (CLEANED) — "
            f"estado atual {original_case.status!r}"
        )
    _validate_document_file(file)
    if declared_group:
        _validate_declared_group(declared_group)
    elif procedure_type:
        _validate_declared_type(procedure_type)
    else:
        _validate_declared_group("")

    with transaction.atomic():
        new_case = create_case_with_documents(
            user=user,
            role=role,
            file=file,
            declared_group=declared_group,
            procedure_type=procedure_type,
            attachments=attachments,
            corrects_case=original_case,
            correction_reason=reason,
            correction_created_by=user,
        )
        actor_type = ActorType.USER if user is not None else ActorType.SYSTEM
        actor_role = role or ""
        CaseEvent.objects.create(
            case=original_case,
            event_type=CaseEventType.CASE_MARKED_SUPERSEDED,
            actor_type=actor_type,
            actor=user,
            actor_role=actor_role,
            payload={"corrected_case_id": str(new_case.case_id)},
        )
        CaseEvent.objects.create(
            case=new_case,
            event_type=CaseEventType.CASE_CORRECTION_CREATED,
            actor_type=actor_type,
            actor=user,
            actor_role=actor_role,
            payload={
                "original_case_id": str(original_case.case_id),
                "correction_reason": reason,
            },
        )
    return new_case

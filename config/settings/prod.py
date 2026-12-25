"""Production settings do HMD.

Falha fechado: sem ``DJANGO_SECRET_KEY_FILE``/``DJANGO_SECRET_KEY`` a
inicialização aborta com ``ImproperlyConfigured`` — nunca há fallback para
valor de build (R6). Segredos por ARQUIVO (change pilot-deployment-v0-1-1,
slice 005/R1): o arquivo apontado por ``*_FILE`` tem precedência sobre a env
correspondente e falha fechado se ilegível/vazio (mesma semântica do
``_read_secret`` de ``config.settings.db``). Cache compartilhado entre workers
(slice 001/R4): produção usa ``DatabaseCache`` (tabela ``hmd_cache``) e o guard
anti-LocMem do slice 004/R3b segue ativo — a inicialização aborta se o backend
voltar a ser por-processo.
"""

import os
from collections.abc import Mapping
from typing import Any

from django.core.exceptions import ImproperlyConfigured

from config.settings.db import _read_secret, database_config

from .base import *  # noqa: F401,F403,F405

DEBUG = False

# Arquivo com precedência sobre a env (slice 005/R1): o compose monta o
# Docker secret em ``DJANGO_SECRET_KEY_FILE``. Sem nenhuma fonte, aborta.
SECRET_KEY = _read_secret(os.environ, "DJANGO_SECRET_KEY_FILE")
if SECRET_KEY is None:
    SECRET_KEY = os.environ.get("DJANGO_SECRET_KEY")
if not SECRET_KEY:
    raise ImproperlyConfigured("DJANGO_SECRET_KEY é obrigatório em produção.")

# Cache compartilhado entre workers (change pilot-deployment-v0-1-1, slice
# 001/R4, design D3): ``DatabaseCache`` na tabela ``hmd_cache`` — criada pelo
# passo de migração ``manage.py createcachetable hmd_cache`` (idempotente; a
# tabela é de infraestrutura, não de domínio). Sobrescreve o LocMem do base.
CACHES = {
    "default": {
        "BACKEND": "django.core.cache.backends.db.DatabaseCache",
        "LOCATION": "hmd_cache",
    },
}

# Cache do anti-lockout local (change ad-kerberos, slice 004, R3b/D7):
# ``LocMemCache`` é por-processo — com múltiplos workers o limiar efetivo do
# rate-limit de login seria multiplicado. O guard segue proibindo LocMem em
# produção: qualquer troca de backend que reintroduza cache local aborta a
# inicialização. Dev/teste continuam em LocMem (limiar por processo é
# suficiente lá).
if CACHES["default"]["BACKEND"] == "django.core.cache.backends.locmem.LocMemCache":  # noqa: F405
    raise ImproperlyConfigured(
        "CACHES não pode ser LocMemCache em produção: o rate-limit de login "
        "(LOGIN_ATTEMPTS_LIMIT) exige cache compartilhado entre workers. "
        "O default daqui é DatabaseCache na tabela hmd_cache (criada pelo "
        "passo de migração via createcachetable) — este guard é self-check "
        "contra regressões de configuração."
    )

ALLOWED_HOSTS = [
    host.strip() for host in os.environ.get("ALLOWED_HOSTS", "").split(",") if host.strip()
]

# Origens confiáveis do CSRF: SEM default — o domínio real não é versionado
# neste repo (público); o compose prod exige a env (fail-closed em ambos os
# níveis). O env aceita várias origens separadas por vírgula.
CSRF_TRUSTED_ORIGINS = [
    origin.strip()
    for origin in os.environ.get("CSRF_TRUSTED_ORIGINS", "").split(",")
    if origin.strip()
]

# O TLS termina no proxy reverso, que injeta ``X-Forwarded-Proto`` (D3): ligado
# por default no piloto; ``PROXY_SSL_HEADER=false`` desliga quando não houver
# proxy HTTPS à frente.
SECURE_PROXY_SSL_HEADER: tuple[str, str] | None
if os.environ.get("PROXY_SSL_HEADER", "true").lower() in ("true", "1", "yes"):
    SECURE_PROXY_SSL_HEADER = ("HTTP_X_FORWARDED_PROTO", "https")
else:
    SECURE_PROXY_SSL_HEADER = None

# Banco por componentes ``DB_*`` + ``DB_PASSWORD_FILE`` (slice 005/R1): o
# compose do piloto não define ``DATABASE_URL``; a função pura mantém a URL
# com precedência se alguém a setar (dev).
DATABASES = {"default": database_config(os.environ, conn_max_age=600, conn_health_checks=True)}

# Validação fail-closed do provedor LLM (google-genai-provider, slice 001/R2).
_VALID_LLM_PROVIDERS = frozenset({"openrouter", "gemini"})
_llm_provider: str = LLM_PROVIDER  # noqa: F405
if _llm_provider not in _VALID_LLM_PROVIDERS:
    raise ImproperlyConfigured(
        f"LLM_PROVIDER inválido em produção: {_llm_provider!r} "
        "(valores aceitos: 'openrouter', 'gemini')."
    )

_VALID_GEMINI_THINKING_LEVELS = frozenset({"minimal", "low", "medium", "high"})
_thinking_level: str = GEMINI_THINKING_LEVEL  # noqa: F405
if _thinking_level and _thinking_level not in _VALID_GEMINI_THINKING_LEVELS:
    raise ImproperlyConfigured(
        f"GEMINI_THINKING_LEVEL inválido em produção: {_thinking_level!r} "
        "(valores aceitos: 'minimal', 'low', 'medium', 'high')."
    )

_gemini_timeout: int = GEMINI_STANDARD_TIMEOUT_SECONDS  # noqa: F405
if _gemini_timeout <= 0:
    raise ImproperlyConfigured(
        "GEMINI_STANDARD_TIMEOUT_SECONDS deve ser maior que zero em produção."
    )

_VALID_GEMINI_SERVICE_TIERS = frozenset({"", "standard", "flex"})
_gemini_service_tier: str = GEMINI_SERVICE_TIER  # noqa: F405
if _gemini_service_tier not in _VALID_GEMINI_SERVICE_TIERS:
    raise ImproperlyConfigured(
        f"GEMINI_SERVICE_TIER inválido em produção: {_gemini_service_tier!r} "
        "(valores aceitos: '', 'standard', 'flex')."
    )

_gemini_flex_timeout: int = GEMINI_FLEX_TIMEOUT_SECONDS  # noqa: F405
if _gemini_flex_timeout <= 0:
    raise ImproperlyConfigured("GEMINI_FLEX_TIMEOUT_SECONDS deve ser maior que zero em produção.")

_gemini_flex_sla: int = GEMINI_FLEX_SLA_SECONDS  # noqa: F405
if _gemini_flex_sla <= 0:
    raise ImproperlyConfigured("GEMINI_FLEX_SLA_SECONDS deve ser maior que zero em produção.")

_case_lock_lease_llm: int = CASE_LOCK_LEASE_SECONDS_LLM  # noqa: F405
if _gemini_service_tier == "flex" and _case_lock_lease_llm <= _gemini_flex_timeout:
    raise ImproperlyConfigured(
        "CASE_LOCK_LEASE_SECONDS_LLM deve ser maior que GEMINI_FLEX_TIMEOUT_SECONDS "
        "quando GEMINI_SERVICE_TIER='flex' em produção."
    )


def _validate_q_cluster_retry(cluster_name: str, cfg: Mapping[str, Any]) -> None:
    timeout = cfg.get("timeout")
    retry = cfg.get("retry")
    if (
        isinstance(timeout, int)
        and not isinstance(timeout, bool)
        and isinstance(retry, int)
        and not isinstance(retry, bool)
        and retry <= timeout
    ):
        raise ImproperlyConfigured(
            f"Q_CLUSTER ({cluster_name}) exige retry > timeout em produção "
            f"(retry={retry}, timeout={timeout})."
        )


_q_cluster: Mapping[str, Any] = Q_CLUSTER  # noqa: F405
_validate_q_cluster_retry("base", _q_cluster)
_alt_clusters = _q_cluster.get("ALT_CLUSTERS")
if isinstance(_alt_clusters, Mapping):
    for _cluster_name, _cluster_cfg in _alt_clusters.items():
        if isinstance(_cluster_cfg, Mapping):
            _validate_q_cluster_retry(f"ALT_CLUSTERS.{_cluster_name}", _cluster_cfg)

# Processamento do intake (change intake-nir-upload, slice 003, R4): em
# produção o default é enfileirar no cluster pdf — nunca processar inline sem
# intenção explícita (falha fechado). Só roda inline se a variável estiver
# explicitamente ligada.
INTAKE_RUN_TASKS_INLINE = os.environ.get("INTAKE_RUN_TASKS_INLINE", "false").lower() in (
    "true",
    "1",
    "yes",
)

# Chave geral do intake (change pilot-deployment-v0-1-1, slice 002, R1/D7):
# em produção o default é DESLIGADO — fase 1 do piloto sem upload (nenhum
# caso/documento/anexo/tarefa criado ou enfileirado). Só liga com intenção
# explícita via env, mesma convenção fail-closed dos flags *_RUN_TASKS_INLINE
# abaixo. Ativação futura junto aos workers/egress.
INTAKE_ENABLED = os.environ.get("INTAKE_ENABLED", "false").lower() in (
    "true",
    "1",
    "yes",
)

# Processamento da anonimização (change presidio-anonymization, slice 004,
# R2): em produção o default é enfileirar no cluster anonymization — nunca
# rodar inline sem intenção explícita (o processo web nunca carrega o modelo
# spaCy; só o worker anonymization). Só roda inline se a variável estiver
# explicitamente ligada.
ANONYMIZATION_RUN_TASKS_INLINE = os.environ.get(
    "ANONYMIZATION_RUN_TASKS_INLINE", "false"
).lower() in (
    "true",
    "1",
    "yes",
)

# Pipeline LLM (change llm-pipeline-per-type, slice 006, R4): em produção o
# default é enfileirar no cluster llm — nunca rodar inline sem intenção
# explícita (o processo web nunca chama a OpenRouter; só o worker-llm). Só
# roda inline se a variável estiver explicitamente ligada.
LLM_RUN_TASKS_INLINE = os.environ.get("LLM_RUN_TASKS_INLINE", "false").lower() in (
    "true",
    "1",
    "yes",
)

# Anexos (change attachment-processing-ocr, slice 002, P1 review): em
# produção o default é enfileirar no cluster attachments — nunca rodar
# inline sem intenção explícita (o envio de imagem a OCR externo acontece
# apenas no worker-attachments; o processo que conclui a anonimização não
# transcreve nada inline). Só roda inline se a variável estiver explicitamente
# ligada — mesma convenção fail-closed dos três flags acima.
ATTACHMENTS_RUN_TASKS_INLINE = os.environ.get("ATTACHMENTS_RUN_TASKS_INLINE", "false").lower() in (
    "true",
    "1",
    "yes",
)

# Reapresentação de casos (change reapresentacao-casos-filas, slice 001, R5):
# em produção o default é DESLIGADO — o lookup legado (7/15 + nome/nascimento)
# é preservado e nenhum candidato novo é persistido/confirmado/resolvido.
# Só liga com intenção explícita via env (S1–S5 aceitos). A janela única tem o
# mesmo default do base (15 dias).
CASE_REAPPEARANCE_ENABLED = os.environ.get("CASE_REAPPEARANCE_ENABLED", "false").lower() in (
    "true",
    "1",
    "yes",
)
CASE_REAPPEARANCE_WINDOW_DAYS = int(os.environ.get("CASE_REAPPEARANCE_WINDOW_DAYS", "15"))

# Segurança
CSRF_COOKIE_SECURE = True
SESSION_COOKIE_SECURE = True
SECURE_CONTENT_TYPE_NOSNIFF = True
SECURE_BROWSER_XSS_FILTER = True
SECURE_SSL_REDIRECT = False  # SSL termina no proxy/túnel
X_FRAME_OPTIONS = "DENY"

# Storage
# - default: FileField/ImageField em MEDIA_ROOT (filesystem local).
# - staticfiles: WhiteNoise com manifest e compressão (coletados em deploy).
STORAGES = {
    "default": {
        "BACKEND": "django.core.files.storage.FileSystemStorage",
    },
    "staticfiles": {
        "BACKEND": "whitenoise.storage.CompressedManifestStaticFilesStorage",
    },
}

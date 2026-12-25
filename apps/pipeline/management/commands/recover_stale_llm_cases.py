"""Comando operacional ``recover_stale_llm_cases`` (slice 003, R3, design D4).

Re-enfileira casos presos em ``LLM_EXTRACTING`` ou ``LLM_SUMMARIZING`` sem
lock ativo nem ``Schedule`` pendente, imprimindo apenas a contagem em stdout.
"""

from __future__ import annotations

from django.core.management.base import BaseCommand

from apps.pipeline.tasks import recover_stale_llm_cases


class Command(BaseCommand):
    help = "Re-enfileira casos presos no pipeline LLM sem lock ativo nem retry pendente."

    def handle(self, *args: object, **options: object) -> None:
        del args, options
        requeued = recover_stale_llm_cases()
        self.stdout.write(f"recover_stale_llm_cases: {requeued} caso(s) re-enfileirado(s).")

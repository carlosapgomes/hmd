"""Testes da reconciliação declarado × detectado (slice 004, R3/D5).

Cobre o contrato puro de ``reconcile_procedures``: classificação por tipo
(``match | missing_declaration | not_detected``) na ordem canônica do
catálogo, derivação da divergência e rejeição de tipos fora do catálogo.
"""

from __future__ import annotations

import pytest

from apps.pipeline.procedure_reconciliation import reconcile_procedures


def test_classification() -> None:
    """R3/R8: matriz declarado × detectado classificada por tipo.

    ``art_perif`` declarado e não detectado → ``not_detected``;
    ``cat_cardiaco`` em ambos → ``match``; ``nefrostomia`` detectado sem
    declaração → ``missing_declaration``.
    """
    result = reconcile_procedures(
        declared=("art_perif", "cat_cardiaco"),
        detected=("cat_cardiaco", "nefrostomia"),
    )

    assert result.match == ("cat_cardiaco",)
    assert result.missing_declaration == ("nefrostomia",)
    assert result.not_detected == ("art_perif",)
    assert result.has_divergence is True
    assert result.classification() == {
        "art_perif": "not_detected",
        "cat_cardiaco": "match",
        "nefrostomia": "missing_declaration",
    }


def test_full_match_no_divergence() -> None:
    """Declaração e detecção coincidem → sem divergência, tudo ``match``."""
    result = reconcile_procedures(("filtro_cava",), ("filtro_cava",))

    assert result.match == ("filtro_cava",)
    assert result.missing_declaration == ()
    assert result.not_detected == ()
    assert result.has_divergence is False


def test_canonical_order_independent_of_input_order() -> None:
    """Conjuntos de saída seguem a ordem canônica do catálogo (entrada fora de ordem)."""
    result = reconcile_procedures(
        declared=("nefrostomia", "art_perif"),
        detected=("art_perif", "flebografia", "nefrostomia"),
    )

    assert result.match == ("art_perif", "nefrostomia")
    assert result.missing_declaration == ("flebografia",)
    assert result.not_detected == ()
    assert result.classification() == {
        "art_perif": "match",
        "flebografia": "missing_declaration",
        "nefrostomia": "match",
    }


def test_out_of_catalog_rejected() -> None:
    """Tipo fora do catálogo é rejeitado nomeando o tipo (fail-fast)."""
    with pytest.raises(ValueError, match="fora do catálogo"):
        reconcile_procedures(("art_perif",), ("endoscopia",))
    with pytest.raises(ValueError, match="fora do catálogo"):
        reconcile_procedures(("art_perif", "inexistente"), ("art_perif",))


def test_reconcile_group_multiple_intra_group_no_divergence() -> None:
    """Slice 004 (R2): múltiplos procedimentos do mesmo grupo passam sem divergência."""
    from apps.pipeline.procedure_reconciliation import reconcile_group_with_detected

    result = reconcile_group_with_detected("cardiologia", ("cat_cardiaco", "angio_coronariana"))
    assert result.has_divergence is False
    assert result.in_group == ("cat_cardiaco", "angio_coronariana")
    assert result.out_of_group == ()
    assert result.classification() == {
        "cat_cardiaco": "match",
        "angio_coronariana": "match",
    }


def test_reconcile_group_uncataloged_only_compatible_with_radiointervencao() -> None:
    """Slice 004 (R2): nao_catalogado só é compatível com radiointervencao."""
    from apps.pipeline.procedure_reconciliation import reconcile_group_with_detected

    ok = reconcile_group_with_detected("radiointervencao", ("nao_catalogado",))
    assert ok.has_divergence is False
    assert ok.in_group == ("nao_catalogado",)

    div = reconcile_group_with_detected("cardiologia", ("nao_catalogado",))
    assert div.has_divergence is True
    assert div.in_group == ()
    assert div.out_of_group == ("nao_catalogado",)


def test_reconcile_group_empty_or_out_of_group_diverges() -> None:
    """Slice 004 (R2): 0 detectados ou qualquer tipo fora do grupo → divergência."""
    from apps.pipeline.procedure_reconciliation import reconcile_group_with_detected

    empty = reconcile_group_with_detected("cardiologia", ())
    assert empty.has_divergence is True
    assert empty.classification() == {}

    mixed = reconcile_group_with_detected("cardiologia", ("cat_cardiaco", "nefrostomia"))
    assert mixed.has_divergence is True
    assert mixed.in_group == ("cat_cardiaco",)
    assert mixed.out_of_group == ("nefrostomia",)
    assert mixed.classification() == {
        "cat_cardiaco": "match",
        "nefrostomia": "missing_declaration",
    }

    with pytest.raises(ValueError, match="grupo fora do catálogo"):
        reconcile_group_with_detected("inexistente", ("cat_cardiaco",))
    with pytest.raises(ValueError, match="fora do catálogo"):
        reconcile_group_with_detected("cardiologia", ("endoscopia",))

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


# ── Slice 001 (sem-recomendacao-por-grupo): resolve_group_detection ────────


def test_resolve_group_entry_non_catch_all_recommend() -> None:
    """Entrada, G != catch-all: só in_group (sem out_of_group nem nao_catalogado) → recommend."""
    from apps.pipeline.procedure_reconciliation import GroupResolution, resolve_group_detection

    res = resolve_group_detection(
        "cardiologia",
        ("angio_coronariana", "cat_cardiaco"),
        confirmed=False,
    )
    assert isinstance(res, GroupResolution)
    assert res.action == "recommend"
    assert res.group == "cardiologia"
    assert res.effective == ("cat_cardiaco", "angio_coronariana")
    assert res.in_group == ("cat_cardiaco", "angio_coronariana")
    assert res.out_of_group == ()
    assert res.uncataloged is False
    assert res.ignored == ()
    assert res.label_names == ()
    assert res.custom_label == ""


@pytest.mark.parametrize(
    "detected",
    [
        (),
        ("nao_catalogado",),
        ("nefrostomia",),
        ("cat_cardiaco", "nefrostomia"),
        ("cat_cardiaco", "nao_catalogado"),
        ("dren_biliar", "nefrostomia"),
    ],
)
def test_resolve_group_entry_non_catch_all_retain(detected: tuple[str, ...]) -> None:
    """Entrada, G != catch-all: qualquer outra combinação (vazio, nao_catalogado, fora, misto) → retain."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    res = resolve_group_detection(
        "neurointervencao",
        detected,
        confirmed=False,
        uncataloged_name="Embolização",
    )
    assert res.action == "retain"
    assert res.group == "neurointervencao"
    assert res.effective == ()
    assert res.ignored == ()
    assert res.label_names == ()
    assert res.custom_label == ""


def test_resolve_group_entry_catch_all_recommend_with_in_group() -> None:
    """Entrada, catch-all: in_group != () → recommend (e inclui nao_catalogado se presente)."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    pure = resolve_group_detection(
        "radiointervencao", ("nefrostomia", "dren_biliar"), confirmed=False
    )
    assert pure.action == "recommend"
    assert pure.effective == ("dren_biliar", "nefrostomia")
    assert pure.ignored == ()
    assert pure.custom_label == ""

    mixed = resolve_group_detection(
        "radiointervencao",
        ("cat_cardiaco", "nao_catalogado", "dren_biliar"),
        confirmed=False,
        uncataloged_name="  Biópsia hepática  ",
    )
    assert mixed.action == "recommend"
    assert mixed.in_group == ("dren_biliar",)
    assert mixed.out_of_group == ("cat_cardiaco",)
    assert mixed.uncataloged is True
    assert mixed.effective == ("dren_biliar", "nao_catalogado")
    assert mixed.ignored == ("cat_cardiaco",)
    assert mixed.custom_label == "Biópsia hepática"


def test_resolve_group_entry_catch_all_retain_when_only_out_of_group() -> None:
    """Entrada, catch-all: in_group == () e out_of_group != () → retain."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    res = resolve_group_detection(
        "radiointervencao",
        ("cat_cardiaco", "art_cerebral"),
        confirmed=False,
    )
    assert res.action == "retain"
    assert res.effective == ()
    assert res.in_group == ()
    assert res.out_of_group == ("art_cerebral", "cat_cardiaco")
    assert res.custom_label == ""

    res_with_uncat = resolve_group_detection(
        "radiointervencao",
        ("cat_cardiaco", "nao_catalogado"),
        confirmed=False,
        uncataloged_name="Algo",
    )
    assert res_with_uncat.action == "retain"
    assert res_with_uncat.effective == ()


def test_resolve_group_entry_catch_all_sem_recomendacao() -> None:
    """Entrada, catch-all: in_group == () e out_of_group == () → sem_recomendacao."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    only_uncat = resolve_group_detection(
        "radiointervencao",
        ("nao_catalogado",),
        confirmed=False,
        uncataloged_name="  Embolização de mioma  ",
    )
    assert only_uncat.action == "sem_recomendacao"
    assert only_uncat.effective == ("nao_catalogado",)
    assert only_uncat.uncataloged is True
    assert only_uncat.ignored == ()
    assert only_uncat.label_names == ("Embolização de mioma",)
    assert only_uncat.custom_label == "Embolização de mioma"

    empty = resolve_group_detection("radiointervencao", (), confirmed=False)
    assert empty.action == "sem_recomendacao"
    assert empty.effective == ("nao_catalogado",)
    assert empty.uncataloged is False
    assert empty.ignored == ()
    assert empty.label_names == ("Radiointervenção",)
    assert empty.custom_label == "Radiointervenção"


def test_resolve_group_confirmed_recommend_ignores_rest() -> None:
    """Pós-confirmação: in_group != () → recommend in_group, ignora o resto (nao_catalogado só entra no catch-all)."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    non_catch_all = resolve_group_detection(
        "neurointervencao",
        ("nao_catalogado", "art_cerebral", "cat_cardiaco"),
        confirmed=True,
        uncataloged_name="Outro exame",
    )
    assert non_catch_all.action == "recommend"
    assert non_catch_all.effective == ("art_cerebral",)
    assert non_catch_all.ignored == ("cat_cardiaco", "nao_catalogado")
    assert non_catch_all.custom_label == ""

    catch_all = resolve_group_detection(
        "radiointervencao",
        ("nao_catalogado", "nefrostomia", "cat_cardiaco"),
        confirmed=True,
        uncataloged_name="Drenagem pleural",
    )
    assert catch_all.action == "recommend"
    assert catch_all.effective == ("nefrostomia", "nao_catalogado")
    assert catch_all.ignored == ("cat_cardiaco",)
    assert catch_all.custom_label == "Drenagem pleural"


def test_resolve_group_confirmed_sem_recomendacao_cases() -> None:
    """Pós-confirmação sem in_group → sem_recomendacao no grupo confirmado com rótulo composto."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    # Só nao_catalogado
    only_uncat = resolve_group_detection(
        "neurointervencao",
        ("nao_catalogado",),
        confirmed=True,
        uncataloged_name="Trombectomia",
    )
    assert only_uncat.action == "sem_recomendacao"
    assert only_uncat.effective == ("nao_catalogado",)
    assert only_uncat.ignored == ()
    assert only_uncat.custom_label == "Trombectomia"

    # Só nao_catalogado sem nome extraído → fallback para UNCATALOGED_PROCEDURE_LABEL
    uncat_no_name = resolve_group_detection(
        "neurointervencao",
        ("nao_catalogado",),
        confirmed=True,
        uncataloged_name="   ",
    )
    assert uncat_no_name.action == "sem_recomendacao"
    assert uncat_no_name.custom_label == "Procedimento não catalogado"

    # Vazio → rótulo do grupo
    empty = resolve_group_detection("neurointervencao", (), confirmed=True)
    assert empty.action == "sem_recomendacao"
    assert empty.effective == ("nao_catalogado",)
    assert empty.ignored == ()
    assert empty.label_names == ("Neurointervenção",)
    assert empty.custom_label == "Neurointervenção"

    # 2 de outro grupo + nao_catalogado → ordem canônica unida por " + "
    mixed_out = resolve_group_detection(
        "neurointervencao",
        ("nao_catalogado", "nefrostomia", "cat_cardiaco"),
        confirmed=True,
        uncataloged_name="Exame extra",
    )
    assert mixed_out.action == "sem_recomendacao"
    assert mixed_out.effective == ("nao_catalogado",)
    assert mixed_out.ignored == ("cat_cardiaco", "nefrostomia")
    assert mixed_out.label_names == (
        "Cateterismo cardíaco",
        "Nefrostomia percutânea",
        "Exame extra",
    )
    assert mixed_out.custom_label == ("Cateterismo cardíaco + Nefrostomia percutânea + Exame extra")


def test_resolve_group_custom_label_truncation_120_chars() -> None:
    """D2: custom_label acima de 120 caracteres é truncado em 117 + '…'."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    long_name = "A" * 130
    res = resolve_group_detection(
        "neurointervencao",
        ("nao_catalogado",),
        confirmed=True,
        uncataloged_name=long_name,
    )
    assert res.action == "sem_recomendacao"
    assert res.custom_label == ("A" * 117) + "…"
    assert len(res.custom_label) <= 120


def test_resolve_group_invalid_inputs_raise_value_error() -> None:
    """Grupo ou tipo fora do catálogo falha rápido com ValueError."""
    from apps.pipeline.procedure_reconciliation import resolve_group_detection

    with pytest.raises(ValueError, match="grupo fora do catálogo"):
        resolve_group_detection("inexistente", ("cat_cardiaco",), confirmed=False)
    with pytest.raises(ValueError, match="fora do catálogo"):
        resolve_group_detection("cardiologia", ("endoscopia",), confirmed=False)

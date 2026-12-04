"""Dédoublonnage de la télémétrie (ADR 005 règle 4, ADR 002)."""

import pandas as pd

from indusense.silver.quality_flags import ROW
from indusense.silver.transformers.deduplicator import CONFLICT, FLAG, REMOVED, Deduplicator

from .conftest import context, frame

H0, H1 = pd.Timestamp("2025-06-01 00:00", tz="UTC"), pd.Timestamp("2025-06-01 01:00", tz="UTC")


def telemetry(rows):
    """rows : (machine, heure, température, pression, pièces) ; _row_number = position + 1."""
    machine, hour, temperature, pressure, pieces = zip(*rows, strict=True)
    f = frame("telemetry", machine_id=list(machine))
    f.data = f.data.assign(
        machine_code=list(machine), measured_at=list(hour),
        temperature_c=pd.array(temperature, dtype="Float64"), pressure_bar=pd.array(pressure, dtype="Float64"),
        pieces_produced=pd.array(pieces, dtype="Int64"),
    )
    return f


def run(f):
    dedup = Deduplicator()
    dedup.apply(f, context("telemetry"))
    return dedup.stats["telemetry"]


def test_sans_doublon_rien_ne_change():
    f = telemetry([("M1", H0, 46.3, 199.8, 49), ("M1", H1, 46.4, 199.9, 50)])
    stats = run(f)
    assert len(f.data) == 2 and not f.quarantined and len(f.flags) == 0
    assert stats["groups"] == 0


def test_reemission_premiere_ligne_conservee():
    # cas réel : MACH-01 2025-06-01 00:00, lignes 1 et 2, 46,348 contre 46,332 °C
    f = telemetry([("M1", H0, 46.348, 199.80, 49), ("M1", H0, 46.332, 199.81, 49), ("M1", H1, 47.0, 200.0, 50)])
    stats = run(f)
    assert f.data["_row_number"].tolist() == [1, 3]
    assert f.data["temperature_c"].iloc[0] == 46.348  # valeur de la première ligne, pas une moyenne
    assert f.flags.get(0) == {ROW: [FLAG]} and f.flags.get(2) is None
    (removed,) = f.quarantined
    assert (removed.rule, removed.document, removed.row_number) == (REMOVED, "deduplication@1.0.0", 2)
    assert removed.reason == (
        "clé machine_code=M1, measured_at=2025-06-01 00:00:00+00:00 : doublon de la ligne BRONZE 1 (conservée)"
    )
    assert stats == {"groups": 1, "rows_removed": 1, "groups_quarantined": 0, "rows_quarantined": 0, "kept_with_missing": 0}


def test_premiere_selon_le_numero_de_ligne_et_non_l_ordre():
    f = telemetry([("M1", H0, 46.30, 199.8, 49), ("M1", H0, 46.31, 199.8, 49)])
    f.data = f.data.iloc[::-1]  # ordre inversé
    run(f)
    assert f.data["_row_number"].tolist() == [1]


def test_groupe_de_trois():
    f = telemetry([("M1", H0, 46.30, 199.8, 49)] * 3)
    stats = run(f)
    assert f.data["_row_number"].tolist() == [1]
    assert [q.row_number for q in f.quarantined] == [2, 3]
    assert stats["rows_removed"] == 2


def test_tolerance_depassee_groupe_en_quarantaine():
    f = telemetry([("M1", H0, 46.3, 199.8, 49), ("M1", H0, 47.1, 199.8, 49), ("M1", H1, 47.0, 200.0, 50)])
    stats = run(f)
    assert f.data["_row_number"].tolist() == [3]  # aucune valeur choisie
    assert [q.rule for q in f.quarantined] == [CONFLICT, CONFLICT]
    assert "temperature_c 0.8 > 0.5" in f.quarantined[0].reason
    assert stats["groups_quarantined"] == 1 and stats["rows_quarantined"] == 2


def test_ecart_egal_a_la_tolerance_tolere():
    f = telemetry([("M1", H0, 46.0, 199.0, 49), ("M1", H0, 46.5, 200.0, 49)])  # 0,5 °C et 1 bar pile
    run(f)
    assert f.data["_row_number"].tolist() == [1]
    assert f.quarantined[0].rule == REMOVED


def test_pieces_differentes_conflit():
    f = telemetry([("M1", H0, 46.3, 199.8, 49), ("M1", H0, 46.3, 199.8, 50)])
    run(f)
    assert f.data.empty
    assert "pieces_produced 1 > 0" in f.quarantined[0].reason


def test_valeur_absente_n_est_pas_un_ecart():
    f = telemetry([("M1", H0, None, 199.8, 49), ("M1", H0, 46.3, 199.8, 49)])
    stats = run(f)
    assert f.data["_row_number"].tolist() == [1]
    assert f.data["temperature_c"].isna().all()  # première ligne telle quelle (imputation ensuite)
    assert stats["kept_with_missing"] == 1


def test_cle_incomplete_non_dedoublonnee():
    f = telemetry([("M1", None, 46.3, 199.8, 49), ("M1", None, 46.3, 199.8, 49)])
    run(f)
    assert len(f.data) == 2 and not f.quarantined  # NOT NULL : validation


def test_table_sans_regle():
    f = frame("machine", machine_code=["M1", "M1"])
    f.data["machine_code"] = f.source["machine_code"]
    Deduplicator().apply(f, context("machine"))
    assert len(f.data) == 2

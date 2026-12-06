"""Préparation de la publication SILVER : conversion des valeurs, lignes, empreinte."""

import json
import uuid
from types import SimpleNamespace

import numpy as np
import pandas as pd

from indusense.silver.pipeline import Steps
from indusense.silver.publisher import content_hash, json_value, quarantine_records, records, to_json
from indusense.silver.quarantine import QuarantinedRow

from .conftest import frame

BATCH = "00000000-0000-0000-0000-000000000001"


def test_valeurs_json():
    assert json_value(pd.NA) is None and json_value(pd.NaT) is None and json_value(float("nan")) is None
    assert json_value(np.int64(3)) == 3 and type(json_value(np.int64(3))) is int
    assert json_value(pd.Timestamp("2026-01-01 10:00", tz="UTC")) == "2026-01-01T10:00:00+00:00"
    assert to_json({"t": {"c": np.int64(2)}, "l": [np.float64(1.5), pd.NA]}) == {"t": {"c": 2}, "l": [1.5, None]}
    json.dumps(to_json({"x": [np.bool_(True)]}))  # sérialisable


def contract(*columns, key=None):
    return SimpleNamespace(
        columns=[SimpleNamespace(name=c) for c in columns], target=SimpleNamespace(primary_key=list(key or columns[:1]))
    )


def built(**columns):
    f = frame("machine", **columns)
    for name in columns:
        f.data[name] = f.source[name]
    return f


def test_lignes_triees_par_cle_avec_tracabilite():
    f = built(code=pd.array(["B", "A"], dtype="string"), valeur=pd.array([1, None], dtype="Int64"))
    f.flags.add([0], "valeur", "OUTLIER")
    run_id = uuid.uuid4()
    rows = records(f, contract("code", "valeur"), run_id)
    assert [r["code"] for r in rows] == ["A", "B"]
    assert rows[0]["valeur"] is None and rows[0]["_quality_flags"] is None  # vrai NULL
    assert rows[1]["_quality_flags"] == {"valeur": ["OUTLIER"]}
    assert rows[0]["_run_id"] == run_id and rows[0]["_batch_id"] == uuid.UUID(BATCH)
    assert set(rows[0]) == {"_run_id", "_batch_id", "_source_hash", "_row_number", "_quality_flags", "code", "valeur"}


def test_seules_les_colonnes_du_contrat_sont_publiees():
    f = built(code=pd.array(["A"], dtype="string"), interne=pd.array(["x"], dtype="string"))
    assert "interne" not in records(f, contract("code"), uuid.uuid4())[0]


def test_empreinte_independante_de_l_execution_sensible_aux_valeurs():
    f = built(code=pd.array(["A", "B"], dtype="string"), valeur=pd.array([1.0, 2.0], dtype="Float64"))
    c = contract("code", "valeur")
    first = content_hash(records(f, c, uuid.uuid4()))
    assert content_hash(records(f, c, uuid.uuid4())) == first  # autre _run_id, même contenu
    f.data.loc[1, "valeur"] = 2.5
    assert content_hash(records(f, c, uuid.uuid4())) != first
    f.data.loc[1, "valeur"] = 2.0
    f.flags.add([1], "valeur", "IMPUTED")
    assert content_hash(records(f, c, uuid.uuid4())) != first  # les indicateurs comptent


def test_lignes_de_quarantaine():
    row = QuarantinedRow(
        table="telemetry", rule="duplicate_removed", document="deduplication@1.0.0", reason="r",
        batch_id=BATCH, source_hash="a" * 64, row_number=7,
        record={"measured_at": pd.Timestamp("2026-01-01", tz="UTC"), "temperature_c": pd.NA},
    )
    run_id = uuid.uuid4()
    (record,) = quarantine_records([row], run_id, {"telemetry": "silver.telemetry"})
    assert record["target_table"] == "silver.telemetry" and record["run_id"] == run_id
    assert record["batch_id"] == uuid.UUID(BATCH) and record["row_number"] == 7
    assert record["record"] == {"measured_at": "2026-01-01T00:00:00+00:00", "temperature_c": None}


def test_ordre_des_etapes_adr_005():
    names = [step.name for step in Steps().chain()]
    assert names == [
        "renamer", "unit_converter", "columns:STD", "columns:MERGE", "anonymizer", "columns:ENC", "columns:NORM",
        "columns:DERIVE", "type_converter", "deduplicator", "validator", "outlier_detector", "imputer",
    ]

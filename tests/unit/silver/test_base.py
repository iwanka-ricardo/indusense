"""Frame SILVER, indicateurs de qualité, quarantaine, registre des méthodes."""

import pandas as pd
import pytest

from indusense.contracts.silver import TransformCode
from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.quality_flags import ROW, QualityFlags
from indusense.silver.registry import column_method, get_method, missing_methods

from .conftest import frame


def test_frame_initial_tracabilite_seule():
    f = frame("machine", machine_code=["M1", "M2"])
    assert list(f.data.columns) == ["_batch_id", "_source_hash", "_row_number"]
    assert list(f.source.columns)[-1] == "machine_code"


def test_quarantaine_retire_et_trace():
    f = frame("machine", machine_code=["M1", "M2", "M3"], operator_name=["Dupont", "Martin", "Durand"])
    f.data["code"] = f.source["machine_code"]
    f.flags.add([1], ROW, "X")
    removed = f.quarantine(pd.Series([False, True, pd.NA]), "regle", "doc@1.0.0", "motif")
    assert removed == 1
    assert f.data["code"].tolist() == ["M1", "M3"]
    assert f.source.index.tolist() == f.data.index.tolist()
    assert f.flags.get(1) is None  # indicateurs de la ligne retirée oubliés
    (row,) = f.quarantined
    assert (row.rule, row.document, row.reason, row.row_number) == ("regle", "doc@1.0.0", "motif", 2)
    assert row.record == {"code": "M2"}  # colonnes SILVER uniquement, jamais les colonnes BRONZE


def test_indicateurs_de_qualite():
    flags = QualityFlags()
    index = pd.Index([0, 1, 2])
    assert flags.add_mask(pd.Series([True, pd.NA, False], index=index, dtype="boolean"), "t", "IMPUTED") == 1
    flags.add([0], "t", "IMPUTED")  # sans doublon
    flags.add([0, 2], ROW, "DUPLICATE_KEY")
    assert flags.as_series(index).tolist() == [
        {"t": ["IMPUTED"], ROW: ["DUPLICATE_KEY"]}, None, {ROW: ["DUPLICATE_KEY"]},
    ]
    assert flags.counts() == {"DUPLICATE_KEY": 2, "IMPUTED": 1}


def test_registre():
    @column_method("essai_registre_v1", TransformCode.NORM)
    def essai(frame, column, context):
        return frame.source["x"]

    assert get_method("essai_registre_v1", TransformCode.NORM) is essai
    with pytest.raises(ValueError, match="enregistrée pour NORM, utilisée en ENC"):
        get_method("essai_registre_v1", TransformCode.ENC)
    with pytest.raises(ValueError, match="déjà enregistrée"):
        column_method("essai_registre_v1", TransformCode.NORM)(essai)
    with pytest.raises(KeyError, match="non implémentée"):
        get_method("inconnue_v1", TransformCode.STD)


def test_methodes_restant_a_implementer():
    """Se réduit à chaque commit ; vide quand toutes les transformations existent."""
    assert missing_methods(SILVER_CONFIG) == {
        "merge_local_datetime_v1",  # MERGE
        "normalize_text_v1",  # NORM
        "map_v1", "ordinal_v1",  # ENC
        "hmac_sha256_v1",  # ANO
        "maintenance_window_v1", "incident_link_check_v1", "last_incident_same_machine_v1",  # DERIVE
    }

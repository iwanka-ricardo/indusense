"""Encodages (map_v1, ordinal_v1) et normalisation de texte (normalize_text_v1)."""

import pandas as pd
import pytest

from indusense.contracts.silver import TransformCode
from indusense.silver.transformers.base import ColumnTransformer
from indusense.silver.transformers.normalizer import normalize_text

from .conftest import context, frame

TEXT = dict(unicode="NFC", strip=True, collapse_spaces=True, lowercase=True)


def build(table, code, **columns):
    f = frame(table, **{k: pd.array(v, dtype="string") for k, v in columns.items()})
    ColumnTransformer(code).apply(f, context(table))
    return f


# --- map_v1 -----------------------------------------------------------------------------
def test_equipes_codifiees():
    f = build("releves_incidents", TransformCode.ENC, shift=["matin", "apres-midi", " nuit ", None])
    assert f.data["shift_code"].tolist()[:3] == ["MORNING", "AFTERNOON", "NIGHT"]
    assert pd.isna(f.data["shift_code"].iloc[3])


def test_valeur_inconnue_conservee_pour_la_validation():
    f = build("releves_incidents", TransformCode.ENC, shift=["soir", "Matin"])
    assert f.data["shift_code"].tolist() == ["soir", "Matin"]  # exacte : la casse compte
    assert not f.quarantined  # traitée par la règle incident_shift_values


def test_type_de_maintenance():
    f = build("maintenance", TransformCode.ENC, maintenance_type=["proactive", "reactive"])
    assert f.data["maintenance_type"].tolist() == ["PROACTIVE", "REACTIVE"]


# --- ordinal_v1 -------------------------------------------------------------------------
def test_rang_de_criticite():
    f = build("machine", TransformCode.ENC, criticality=["LOW", "MEDIUM", "HIGH", "CRITICAL", None])
    assert f.data["criticality_rank"].tolist()[:3] == [1, 2, 3]
    assert f.data["criticality_rank"].isna().tolist()[3:] == [True, True]  # hors échelle : pas de rang
    assert str(f.data["criticality_rank"].dtype) == "Int64"


# --- normalize_text_v1 ------------------------------------------------------------------
def test_commentaire_normalise():
    f = build("releves_incidents", TransformCode.NORM, comment=["  Bruit   anormal\tsur l'axe ", "   ", None])
    assert f.data["comment"].iloc[0] == "bruit anormal sur l'axe"
    assert f.data["comment"].isna().tolist()[1:] == [True, True]  # vide -> absent


def test_forme_unicode_unique():
    composed, decomposed = "capteur température", "capteur température"
    values = normalize_text(pd.Series([composed, decomposed]), **TEXT)
    assert values.iloc[0] == values.iloc[1] == composed  # accents conservés, codage unique


def test_casse_conservee_si_demande():
    f = build("maintenance", TransformCode.NORM, component=["Courroie  Moteur"], description=["Changement  Courroie"])
    assert f.data["component"].iloc[0] == "courroie moteur"  # lowercase: true
    assert f.data["description"].iloc[0] == "Changement Courroie"  # lowercase: false


def test_parametres_incomplets_refuses():
    ctx = context("releves_incidents")
    columns = [
        c.model_copy(update={"transform": c.transform.model_copy(update={"params": {"unicode": "NFC"}})})
        if c.name == "comment" else c
        for c in ctx.contract.columns
    ]
    f = frame("releves_incidents", comment=pd.array(["x"], dtype="string"))
    with pytest.raises(ValueError, match="params attendus"):
        ColumnTransformer(TransformCode.NORM).apply(f, context("releves_incidents", columns=columns))


def test_forme_unicode_inconnue():
    with pytest.raises(ValueError, match="NFC ou NFKC"):
        normalize_text(pd.Series(["x"]), **{**TEXT, "unicode": "NFD"})

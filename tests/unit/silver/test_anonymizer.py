"""Pseudonymisation du badge, nom jamais repris (ADR 004, ADR 005 règle 9)."""

import dataclasses
import json
from types import SimpleNamespace

import pandas as pd
import pytest
from pydantic import SecretStr

from indusense.common.hashing import hmac_sha256
from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.transformers.anonymizer import (
    KEY_PARAM,
    Anonymizer,
    MissingKeyError,
    pseudonymization_key,
)

from .conftest import context, frame

KEY = "cle-de-test-ne-pas-utiliser"
BADGES = ["B00123", " B00123 ", None, "B00456"]


def anonymize(badges=BADGES, key=KEY):
    f = frame("releves_incidents", operator_badge=pd.array(badges, dtype="string"))
    ctx = dataclasses.replace(context("releves_incidents"), params={KEY_PARAM: key})
    anonymizer = Anonymizer()
    anonymizer.apply(f, ctx)
    return f, anonymizer


def test_pseudonyme_hmac_du_badge():
    f, _ = anonymize()
    keys = f.data["operator_key"]
    assert keys.iloc[0] == hmac_sha256("B00123", KEY)
    assert len(keys.iloc[0]) == 64 and all(c in "0123456789abcdef" for c in keys.iloc[0])
    assert keys.iloc[1] == keys.iloc[0]  # espaces autour ignorés : même opérateur, même pseudonyme
    assert pd.isna(keys.iloc[2])  # badge absent -> pseudonyme absent
    assert keys.iloc[3] != keys.iloc[0]


def test_pseudonyme_stable_mais_dependant_de_la_cle():
    first, _ = anonymize()
    again, _ = anonymize()
    other, _ = anonymize(key="autre-cle")
    assert first.data["operator_key"].tolist()[:2] == again.data["operator_key"].tolist()[:2]
    assert first.data["operator_key"].iloc[0] != other.data["operator_key"].iloc[0]


def test_badge_en_clair_retire_du_frame():
    f, anonymizer = anonymize()
    assert "operator_badge" not in f.source
    assert anonymizer.removed == {"releves_incidents": ["operator_badge"]}


def test_aucun_badge_en_clair_ni_dans_les_donnees_ni_en_quarantaine():
    f, _ = anonymize()
    f.quarantine(pd.Series([True, False, False, False]), "regle", "doc@1.0.0", "motif")
    published = f.data.astype(str).to_json() + json.dumps([q.record for q in f.quarantined], default=str)
    assert "B00123" not in published and "B00456" not in published
    assert f.quarantined[0].record["operator_key"] == hmac_sha256("B00123", KEY)


def test_cle_absente_arret_avant_calcul():
    with pytest.raises(MissingKeyError, match="clé de pseudonymisation non fournie"):
        anonymize(key="")


@pytest.mark.parametrize("secret", [None, SecretStr("")])
def test_cle_lue_dans_la_configuration(secret):
    document = SILVER_CONFIG.anonymization
    assert pseudonymization_key(document, SimpleNamespace(pseudonymization_key=SecretStr("s3cret"))) == "s3cret"
    with pytest.raises(MissingKeyError, match="PSEUDONYMIZATION_KEY absente ou vide"):
        pseudonymization_key(document, SimpleNamespace(pseudonymization_key=secret))

from indusense.contracts.bronze import BronzeContract
from indusense.ingestion.validation import check_columns, check_source_columns

ATTENDU = ["machine_id", "timestamp", "temperature_c"]


def test_colonnes_identiques():
    r = check_columns(ATTENDU, list(ATTENDU))
    assert r.ok and r.order_matches and r.errors == [] and r.warnings == []


def test_colonne_manquante():
    r = check_columns(ATTENDU, ["machine_id", "timestamp"])
    assert not r.ok
    assert r.missing == ("temperature_c",)


def test_colonne_inattendue():
    r = check_columns(ATTENDU, [*ATTENDU, "humidity"])
    assert not r.ok
    assert r.unexpected == ("humidity",)


def test_colonne_renommee_detectee_deux_fois():
    r = check_columns(ATTENDU, ["machine_id", "timestamp", "temp"])
    assert r.missing == ("temperature_c",) and r.unexpected == ("temp",)


def test_colonne_en_double():
    r = check_columns(ATTENDU, [*ATTENDU, "machine_id"])
    assert not r.ok
    assert r.duplicated == ("machine_id",)


def test_ordre_different_simple_avertissement():
    r = check_columns(ATTENDU, list(reversed(ATTENDU)))
    assert r.ok and not r.order_matches
    assert r.warnings == ["ordre des colonnes différent du contrat (association par nom)"]


def test_comparaison_stricte_casse_et_espaces():
    r = check_columns(ATTENDU, ["Machine_ID", "timestamp ", "temperature_c"])
    assert r.missing == ("machine_id", "timestamp")


def test_bom_utf8_detecte():
    # un BOM non retiré par le reader se verrait ici, au lieu de décaler silencieusement les colonnes
    r = check_columns(ATTENDU, ["﻿machine_id", "timestamp", "temperature_c"])
    assert not r.ok


def test_check_source_columns_utilise_les_noms_sources():
    contrat = BronzeContract.model_validate(
        {
            "version": "1.0.0",
            "kind": "BRONZE",
            "source": {"path": "x.csv", "format": "CSV"},
            "target": {"table": "t"},
            "columns": [{"source_name": "Valeur (°C)", "target_name": "valeur_c", "type": "NUMBER"}],
        }
    )
    assert check_source_columns(contrat, ["Valeur (°C)"]).ok
    assert not check_source_columns(contrat, ["valeur_c"]).ok

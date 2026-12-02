import copy
from pathlib import Path

import pytest
from pydantic import ValidationError

from indusense.common.config import ConfigError
from indusense.contracts.bronze import (
    JSON_SCHEMA_PATH,
    BronzeContract,
    load_bronze_contracts,
    render_json_schema,
)

ROOT = Path(__file__).resolve().parents[3]
CONTRACTS_DIR = ROOT / "config" / "bronze"

VALID = {
    "version": "1.0.0",
    "kind": "BRONZE",
    "source": {"path": "data/incoming/x.csv", "format": "CSV"},
    "target": {"table": "mesures", "natural_key": ["capteur_id", "mesure_at"]},
    "columns": [
        {"source_name": "capteur_id", "type": "IDENTIFIER"},
        {"source_name": "mesure_at", "type": "TIMESTAMP"},
        {"source_name": "Valeur (°C)", "target_name": "valeur_c", "type": "NUMBER", "unit": "CELSIUS"},
        {"source_name": "operateur", "type": "TEXT", "pii": True},
        {"source_name": "jour", "type": "DATE"},
        {"source_name": "heure", "type": "TIME"},
    ],
    "transformations": [
        {"code": "ANO", "columns": ["operateur"], "reason": "protection"},
        {"code": "MERGE", "columns": ["jour", "heure"], "target": "jour_heure", "reason": "fusion"},
    ],
}


def build(**changes):
    """Copie du contrat valide, modifiée par des chemins 'a.b.0.c' -> valeur."""
    data = copy.deepcopy(VALID)
    for dotted, value in changes.items():
        *parents, last = dotted.split("__")
        node = data
        for key in parents:
            node = node[int(key)] if key.isdigit() else node[key]
        if value is DELETE:
            del node[int(last) if last.isdigit() else last]
        elif last.isdigit():
            node[int(last)] = value
        else:
            node[last] = value
    return data


DELETE = object()


def assert_invalid(data, fragment):
    with pytest.raises(ValidationError) as exc:
        BronzeContract.model_validate(data)
    assert fragment in str(exc.value)


# --- Contrat valide ---------------------------------------------------------
def test_contrat_valide():
    c = BronzeContract.model_validate(VALID)
    assert c.qualified_table == "bronze.mesures"
    assert c.column("valeur_c").raw_name == "valeur_c_raw"
    assert all(t.status == "declared" for t in c.transformations)


def test_target_name_par_defaut_egal_au_source_name():
    c = BronzeContract.model_validate(VALID)
    assert c.column("capteur_id").source_name == "capteur_id"


def test_options_csv_par_defaut():
    c = BronzeContract.model_validate(VALID)
    assert c.source.csv_options.field_delimiter == ","
    assert c.source.csv_options.has_header is True


# --- Structure ----------------------------------------------------------------
@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"target__natual_key": ["x"]}, "Extra inputs are not permitted"),
        ({"columns__0__type": "NOMBRE"}, "Input should be"),
        ({"kind": "SILVER"}, "kind"),
        ({"version": "2.0"}, "version"),
        ({"columns": []}, "columns"),
        ({"source__format": "XLSX"}, "format"),
        ({"source__encoding": "utf-99"}, "encodage inconnu"),
        ({"source__timezone": "Paris"}, "fuseau horaire IANA inconnu"),
        ({"target__table": "Mesures"}, "table"),
        ({"columns__0__target_name": "_technique"}, "target_name"),
        ({"columns__2__target_name": DELETE}, "target_name"),  # 'Valeur (°C)' n'est pas un identifiant
        ({"transformations__0__reason": ""}, "reason"),
        ({"transformations__0__status": "executed"}, "status"),
    ],
)
def test_structure_invalide(changes, fragment):
    assert_invalid(build(**changes), fragment)


def test_source_sql_exige_sql_table():
    assert_invalid(build(source={"path": "x.sql", "format": "SQL"}), "sql.table")


def test_source_csv_refuse_options_sql():
    assert_invalid(build(source__sql={"table": "t"}), "'sql' n'est pas autorisé")


def test_source_sql_valide():
    c = BronzeContract.model_validate(build(source={"path": "x.sql", "format": "SQL", "sql": {"table": "t"}}))
    assert c.source.sql.table == "t"


# --- Cohérence ----------------------------------------------------------------
def test_cle_naturelle_inconnue():
    assert_invalid(build(target__natural_key=["inconnue"]), "natural_key référence des colonnes inconnues")


def test_transformation_sur_colonne_inconnue():
    assert_invalid(build(transformations__1__columns=["jour", "inconnue"]), "colonnes inconnues ['inconnue']")


def test_colonne_personnelle_sans_ano():
    assert_invalid(build(transformations__0=DELETE), "colonnes personnelles sans transformation ANO")


def test_ano_sur_colonne_non_personnelle():
    assert_invalid(build(transformations__0__columns=["operateur", "jour"]), "ANO sur des colonnes non marquées")


def test_merge_sans_target():
    assert_invalid(build(transformations__1__target=None), "au moins 2 colonnes et un 'target'")


def test_merge_ecrasant_une_colonne():
    assert_invalid(build(transformations__1__target="jour"), "'jour' existe déjà")


def test_noms_en_double():
    assert_invalid(build(columns__1__target_name="capteur_id"), "target_name en double")


def test_conflit_avec_miroir_raw():
    data = build()
    data["columns"].append({"source_name": "capteur_id_raw", "type": "TEXT"})
    assert_invalid(data, "conflit avec un miroir '_raw'")


def test_plusieurs_erreurs_rapportees_ensemble():
    data = build(target__natural_key=["inconnue"], transformations__0=DELETE)
    with pytest.raises(ValidationError) as exc:
        BronzeContract.model_validate(data)
    assert "natural_key" in str(exc.value) and "sans transformation ANO" in str(exc.value)


# --- Contrats du projet ---------------------------------------------------------
def test_les_contrats_du_projet_sont_valides():
    contracts = load_bronze_contracts(CONTRACTS_DIR)
    tables = sorted(c.qualified_table for c in contracts.values())
    assert tables == ["bronze.machine", "bronze.maintenance", "bronze.releves_incidents", "bronze.telemetry"]


def test_cle_naturelle_telemetry():
    contracts = {c.target.table: c for c in load_bronze_contracts(CONTRACTS_DIR).values()}
    assert contracts["telemetry"].target.natural_key == ["machine_id", "timestamp"]


def test_deux_contrats_sur_la_meme_table(tmp_path):
    for name in ("a.yml", "b.yml"):
        (tmp_path / name).write_text((CONTRACTS_DIR / "machine.yml").read_text(encoding="utf-8"), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_bronze_contracts(tmp_path)
    assert "chargent la même table bronze.machine" in str(exc.value)


def test_json_schema_synchronise_avec_le_modele():
    """Échoue si le modèle a changé sans `make schemas`."""
    assert (ROOT / JSON_SCHEMA_PATH).read_text(encoding="utf-8") == render_json_schema()

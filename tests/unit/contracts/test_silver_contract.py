"""Contrat SILVER : structure des documents et cohérence avec les contrats BRONZE.

Les tests de cohérence partent de la vraie configuration (`config/silver`),
copiée dans un dossier temporaire puis modifiée sur un seul point.
"""

import shutil
from collections.abc import Callable
from pathlib import Path

import pytest
import yaml
from pydantic import ValidationError

from indusense.common.config import ConfigError
from indusense.contracts.silver import (
    JSON_SCHEMA_PATH,
    QualityRule,
    SilverColumn,
    SilverDocument,
    load_silver_contracts,
    render_json_schema,
)

ROOT = Path(__file__).resolve().parents[3]
SILVER_DIR = ROOT / "config" / "silver"
BRONZE_DIR = ROOT / "config" / "bronze"


# --- Configuration du projet -------------------------------------------------------
def test_la_configuration_du_projet_est_valide():
    config = load_silver_contracts(SILVER_DIR, BRONZE_DIR)
    assert sorted(config.tables) == ["machine", "maintenance", "releves_incidents", "telemetry"]
    assert config.tables["telemetry"].target.primary_key == ["machine_code", "measured_at"]


def test_regles_metier_adr_005():
    config = load_silver_contracts(SILVER_DIR, BRONZE_DIR)
    telemetry, incidents = config.tables["telemetry"], config.tables["releves_incidents"]
    assert telemetry.source.timezone == "UTC"  # règle 1
    assert incidents.source.timezone == "Europe/Paris"  # règle 1
    (dedup,) = config.deduplication.rules  # règle 4
    assert (dedup.keep, dedup.tolerances["temperature_c"], dedup.tolerances["pressure_bar"]) == ("FIRST", 0.5, 1.0)
    (imputation,) = config.imputation.rules  # règle 7
    assert (imputation.max_gap_hours, imputation.barrier) == (3, "in_maintenance")
    assert all(r.action == "FLAG" for r in config.outliers.rules)  # règle 8
    assert "operator_name" in {d.column for d in incidents.dropped}  # règle 9
    assert incidents.column("operator_key").transform.method == "hmac_sha256_v1"
    severity = next(r for r in config.quality_rules.rules if r.id == "incident_severity_range")
    assert severity.params == {"min": 1, "max": 5}  # règle 10


def test_json_schema_synchronise_avec_le_modele():
    """`make schemas` doit avoir été lancé après toute modification du modèle."""
    assert (ROOT / JSON_SCHEMA_PATH).read_text(encoding="utf-8") == render_json_schema()


# --- Structure d'un document -------------------------------------------------------
def column(**changes):
    return SilverColumn.model_validate({"name": "x", "type": "INTEGER", "sources": ["x"], "description": "d", **changes})


def test_copie_exige_une_seule_source():
    with pytest.raises(ValidationError, match="exactement une colonne source"):
        column(sources=[])


def test_merge_exige_plusieurs_sources():
    transform = {"code": "MERGE", "method": "merge_v1", "reason": "r"}
    with pytest.raises(ValidationError, match="au moins deux colonnes"):
        column(sources=["a"], transform=transform)


def test_methode_versionnee_obligatoire():
    with pytest.raises(ValidationError, match="method"):
        column(transform={"code": "NORM", "method": "normalize", "reason": "r"})


def test_type_sql_invalide():
    with pytest.raises(ValidationError, match="type"):
        column(type="int; DROP TABLE x")


@pytest.mark.parametrize(
    ("changes", "fragment"),
    [
        ({"type": "RANGE", "params": {}}, "au moins une borne"),
        ({"type": "RANGE", "params": {"min": 5, "max": 1}}, "min (5.0) > max (1.0)"),
        ({"type": "ALLOWED_VALUES", "params": {"values": []}}, "params.values"),
        ({"type": "FOREIGN_KEY", "params": {"table": "t"}}, "params.table et params.columns"),
        (
            {"type": "TIME_WINDOW", "columns": ["a", "b"], "params": {"timezone": "Europe/Paris", "windows": {"X": ["6h", "14h"]}}},
            "[HH:MM, HH:MM]",
        ),
    ],
)
def test_parametres_des_regles_de_qualite(changes, fragment):
    rule = {"id": "r", "table": "t", "columns": ["a"], "action": "FLAG", "reason": "r", **changes}
    with pytest.raises(ValidationError) as exc:
        QualityRule.model_validate(rule)
    assert fragment in str(exc.value)


def test_kind_inconnu():
    with pytest.raises(ValidationError, match="kind"):
        SilverDocument.model_validate({"kind": "SILVER_AUTRE", "version": "1.0.0"})


def test_les_aberrants_ne_sont_jamais_supprimes():
    with pytest.raises(ValidationError, match="FLAG"):
        SilverDocument.model_validate({
            "version": "1.0.0", "kind": "SILVER_OUTLIERS", "description": "d",
            "rules": [{
                "table": "t", "columns": ["a"], "method": "robust_zscore_mad_v1", "threshold": 3.5,
                "action": "QUARANTINE", "reason": "r",
            }],
        })


# --- Cohérence entre documents et avec BRONZE ---------------------------------------
@pytest.fixture
def silver_dir(tmp_path) -> Path:
    shutil.copytree(SILVER_DIR, tmp_path / "silver")
    return tmp_path / "silver"


def edit(directory: Path, name: str, change: Callable[[dict], None]) -> None:
    path = directory / name
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    change(data)
    path.write_text(yaml.safe_dump(data, allow_unicode=True, sort_keys=False), encoding="utf-8")


def assert_rejected(directory: Path, fragment: str) -> None:
    with pytest.raises(ConfigError) as exc:
        load_silver_contracts(directory, BRONZE_DIR)
    assert any(fragment in e for e in exc.value.errors), exc.value.errors


def column_of(data: dict, name: str) -> dict:
    return next(c for c in data["columns"] if c["name"] == name)


def test_colonne_bronze_perdue_sans_justification(silver_dir):
    edit(silver_dir, "machine.yml", lambda d: d["columns"].remove(column_of(d, "location")))
    assert_rejected(silver_dir, "ni reprises ni écartées (dropped) : ['location']")


def test_colonne_bronze_inconnue(silver_dir):
    edit(silver_dir, "machine.yml", lambda d: column_of(d, "location").update(sources=["atelier"]))
    assert_rejected(silver_dir, "colonnes BRONZE inconnues dans bronze.machine : ['atelier']")


def test_donnee_personnelle_reprise_en_clair(silver_dir):
    def copy_name(d):
        d["dropped"] = []
        d["columns"].append({"name": "operator_name", "type": "TEXT", "sources": ["operator_name"], "description": "x"})

    edit(silver_dir, "releves_incidents.yml", copy_name)
    assert_rejected(silver_dir, "operator_name : reprend une donnée personnelle ['operator_name'] sans transformation ANO")


def test_donnee_personnelle_sans_regle_d_anonymisation(silver_dir):
    edit(silver_dir, "anonymization.yml", lambda d: d["rules"].pop())  # règle DROP de operator_name
    assert_rejected(silver_dir, "aucune règle pour la donnée personnelle releves_incidents.operator_name")


def test_unite_inconnue(silver_dir):
    edit(silver_dir, "units.yml", lambda d: d["units"].pop("BAR"))
    assert_rejected(silver_dir, "pressure_bar : unité inconnue 'BAR'")


def test_fuseau_obligatoire_pour_un_horodatage_sans_fuseau(silver_dir):
    edit(silver_dir, "telemetry.yml", lambda d: d["source"].pop("timezone"))
    assert_rejected(silver_dir, "source.timezone obligatoire : horodatages sans fuseau ['timestamp']")


def test_regle_sur_colonne_inexistante(silver_dir):
    edit(silver_dir, "imputation.yml", lambda d: d["rules"][0]["columns"].append("humidite"))
    assert_rejected(silver_dir, "colonnes inconnues dans telemetry : ['humidite']")


def test_cle_etrangere_vers_table_inconnue(silver_dir):
    edit(silver_dir, "quality_rules.yml", lambda d: d["rules"][0]["params"].update(table="machines"))
    assert_rejected(silver_dir, "table référencée inconnue 'machines'")


def test_document_de_regles_manquant(silver_dir):
    (silver_dir / "outliers.yml").unlink()
    assert_rejected(silver_dir, "un document SilverOutliers attendu, trouvé(s) : aucun")


def test_table_bronze_inconnue(silver_dir):
    edit(silver_dir, "machine.yml", lambda d: d["source"].update(bronze_table="machines"))
    assert_rejected(silver_dir, "machine : table BRONZE inconnue 'machines'")


def test_ordre_de_calcul_des_tables():
    config = load_silver_contracts(SILVER_DIR, BRONZE_DIR)
    assert config.table_order() == ["machine", "releves_incidents", "maintenance", "telemetry"]


def test_dependance_circulaire_refusee(silver_dir):
    # machine -> telemetry (dérivation fictive) alors que telemetry -> machine (clé étrangère)
    def cycle(d):
        d["columns"].append({
            "name": "heures_mesurees", "type": "INTEGER", "description": "x",
            "transform": {"code": "DERIVE", "method": "compte_v1", "params": {"source_table": "telemetry"}, "reason": "x"},
        })

    edit(silver_dir, "machine.yml", cycle)
    assert_rejected(silver_dir, "dépendances circulaires entre tables SILVER")


def test_derivation_vers_table_inconnue(silver_dir):
    def unknown(d):
        column_of(d, "in_maintenance")["transform"]["params"]["maintenance_table"] = "interventions"

    edit(silver_dir, "telemetry.yml", unknown)
    assert_rejected(silver_dir, "dérivations : tables SILVER inconnues ['interventions']")

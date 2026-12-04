"""Traçabilité SILVER sans base : empreinte de configuration, colonnes lues."""

import json
import shutil
import uuid
from datetime import UTC, datetime
from pathlib import Path

from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.lineage import SourceVersion, bronze_columns_used, config_fingerprint

SILVER_DIR = Path(__file__).resolve().parents[3] / "config" / "silver"


def test_empreinte_stable_et_versions(tmp_path):
    shutil.copytree(SILVER_DIR, tmp_path / "silver")
    first, versions = config_fingerprint(tmp_path / "silver")
    again, _ = config_fingerprint(tmp_path / "silver")
    assert first == again and len(first) == 64
    assert versions["telemetry.yml"] == "1.0.0"
    assert len(versions) == 10


def test_empreinte_change_avec_un_seuil(tmp_path):
    directory = tmp_path / "silver"
    shutil.copytree(SILVER_DIR, directory)
    before, _ = config_fingerprint(directory)
    path = directory / "imputation.yml"
    path.write_text(path.read_text(encoding="utf-8").replace("max_gap_hours: 3", "max_gap_hours: 4"), encoding="utf-8")
    after, _ = config_fingerprint(directory)
    assert before != after


def test_colonnes_lues_sans_donnee_ecartee():
    incidents = bronze_columns_used(SILVER_CONFIG.tables["releves_incidents"])
    assert "operator_name" not in incidents  # minimisation : jamais lue (ADR 005 règle 9)
    assert "operator_badge" in incidents  # lue pour être pseudonymisée
    assert incidents[:3] == ["incident_id", "date", "time"]  # ordre du contrat, sans doublon
    assert bronze_columns_used(SILVER_CONFIG.tables["machine"]).count("criticality") == 1


def test_version_serialisable():
    version = SourceVersion(
        bronze_table="bronze.telemetry", batch_id=uuid.uuid4(), source_hash="a" * 64,
        source_file="data/incoming/telemetry.csv", rows=3, ingested_at=datetime(2026, 12, 4, tzinfo=UTC),
    )
    data = json.loads(json.dumps(version.as_dict()))
    assert data["ingested_at"] == "2026-12-04T00:00:00+00:00"
    assert data["rows"] == 3

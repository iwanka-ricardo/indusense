"""Publication SILVER : remplacement complet, rejeu identique, échec sans effet.

Infrastructure (base temporaire, sources générées) : voir conftest.py. Sources
générées avec des valeurs valides pour SILVER (`silver_overrides`) ; la dernière
ligne de chaque source est la copie exacte de la première.
"""

import json
from unittest import mock

import pytest
from sqlalchemy import text

from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.meta import BatchStatus
from indusense.db.models.silver import SILVER_CONFIG, SILVER_TABLES
from indusense.silver import pipeline
from indusense.silver.pipeline import run_silver
from indusense.silver.reports import write_reports

from .conftest import PROJECT_ROOT, ROWS, bronze, count, silver_overrides, write_sources

pytestmark = pytest.mark.integration


@pytest.fixture(scope="module", autouse=True)
def silver_sources(project):
    write_sources(project, overrides=silver_overrides())


def silver(engine):
    return run_silver(
        engine, SILVER_CONFIG, BRONZE_TABLES, SILVER_TABLES, PROJECT_ROOT / "config" / "silver", "cle-de-test",
    )


def silver_rows(engine) -> dict[str, int]:
    return {name: count(engine, f"SELECT count(*) FROM {table.fullname}") for name, (_, table) in SILVER_TABLES.items()}


def test_publication_puis_rejeu_identique(engine, project):
    bronze(engine, project)
    first = silver(engine)
    assert first.ok, first.error
    rows = silver_rows(engine)
    assert rows == {name: t.rows_written for name, t in first.tables.items()}
    # copie exacte de la 1re ligne : écartée par le dédoublonnage (telemetry) ou, faute de
    # règle, groupe entier en quarantaine (clé primaire en double) ; machine ID-001 écartée,
    # les lignes qui la référencent aussi (clé étrangère)
    assert rows == {"machine": ROWS - 1, "maintenance": ROWS - 1, "releves_incidents": ROWS - 1, "telemetry": ROWS - 1}
    assert first.tables["machine"].quarantined == {"primary_key_duplicate": 2}
    assert first.tables["telemetry"].quarantined == {"duplicate_removed": 1, "telemetry_machine_fk": 1}

    second = silver(engine)
    assert second.ok, second.error
    assert silver_rows(engine) == rows  # remplacement, pas d'ajout
    assert {n: t.content_hash for n, t in second.tables.items()} == {n: t.content_hash for n, t in first.tables.items()}
    for name, (_, table) in SILVER_TABLES.items():  # toutes les lignes viennent de la dernière exécution
        assert count(engine, f"SELECT count(*) FROM {table.fullname} WHERE _run_id <> :r", r=second.run_id) == 0

    with engine.connect() as connection:
        run = connection.execute(
            text("SELECT status, rows_written, sources, details FROM meta.silver_runs WHERE run_id = :r"),
            {"r": second.run_id},
        ).one()
    assert run.status == "SUCCESS" and run.rows_written == sum(rows.values())
    assert set(run.sources) == set(SILVER_TABLES)
    assert run.details["tables"]["telemetry"]["content_hash"] == second.tables["telemetry"].content_hash


def test_rapport_conforme_aux_tables(engine, project, tmp_path):
    bronze(engine, project)
    result = silver(engine)
    contracts = {name: contract for name, (contract, _) in BRONZE_TABLES.items()}
    report_path, summary_path = write_reports(result, SILVER_CONFIG, contracts, tmp_path)
    report = json.loads(report_path.read_text(encoding="utf-8"))
    assert report["run"]["run_id"] == str(result.run_id) and report["run"]["status"] == "SUCCESS"
    assert {n: t["rows"]["published"] for n, t in report["tables"].items()} == silver_rows(engine)
    assert report["tables"]["machine"]["quarantined"] == {"primary_key_duplicate": 2}
    assert "| silver.telemetry |" in summary_path.read_text(encoding="utf-8")


def test_echec_sans_effet_sur_les_tables(engine, project):
    bronze(engine, project)
    assert silver(engine).ok
    before = silver_rows(engine)

    with mock.patch.object(pipeline, "publish", side_effect=RuntimeError("panne simulée")):
        failed = silver(engine)
    assert failed.status is BatchStatus.FAILED and "panne simulée" in failed.error
    assert silver_rows(engine) == before
    with engine.connect() as connection:
        status, error = connection.execute(
            text("SELECT status, error_message FROM meta.silver_runs WHERE run_id = :r"), {"r": failed.run_id}
        ).one()
    assert status == "FAILED" and "panne simulée" in error

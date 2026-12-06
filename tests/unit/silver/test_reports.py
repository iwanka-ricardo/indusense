"""Rapport SILVER : contenu JSON, synthèse Markdown, absence de valeurs de ligne."""

import json
import uuid
from datetime import UTC, datetime

from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.meta import BatchStatus
from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.lineage import SourceVersion
from indusense.silver.pipeline import SilverResult, TableResult
from indusense.silver.quality_flags import QualityFlags
from indusense.silver.reports import SILVER_REPORT, SILVER_SUMMARY, build_report, build_summary, write_reports

BRONZE = {name: contract for name, (contract, _) in BRONZE_TABLES.items()}
NOW = datetime(2026, 12, 4, 10, 0, tzinfo=UTC)


def table(name, read=10, written=9, quarantined=None, columns=None):
    return TableResult(
        table=f"silver.{name}",
        source=SourceVersion(f"bronze.{name}", uuid.uuid4(), "a" * 64, f"data/{name}.csv", read, NOW),
        rows_read=read, rows_written=written, quarantined=quarantined or {}, flags={},
        columns=columns or {}, content_hash="b" * 64,
    )


def result(status=BatchStatus.SUCCESS, error=None):
    r = SilverResult(
        run_id=uuid.uuid4(), code_version="0.1.0+abc", config_hash="c" * 64,
        config_versions={"telemetry.yml": "1.0.0"}, started_at=NOW, finished_at=NOW, status=status, error=error,
    )
    if status is BatchStatus.SUCCESS:
        r.tables = {name: table(name) for name in SILVER_CONFIG.tables}
        r.tables["telemetry"] = table(
            "telemetry", read=12, written=10, quarantined={"duplicate_removed": 2},
            columns={
                "temperature_c": {"missing": 3, "flags": {"OUTLIER": 1, "SENSOR_GAP": 3}},
                "_row": {"missing": None, "flags": {"production_during_maintenance": 4}},
            },
        )
        r.stats = {
            "pii_columns_removed": {"releves_incidents": ["operator_badge"], "telemetry": []},
            "deduplication": {"telemetry": {"groups": 2, "rows_removed": 2}},
            "imputation": {"telemetry": {"temperature_c": {"missing": 3, "imputed": 0, "too_long": 3}}},
        }
    return r


def test_rapport_json():
    report = build_report(result(), SILVER_CONFIG, BRONZE)
    assert report["kind"] == "SILVER_REPORT" and report["run"]["status"] == "SUCCESS"
    assert list(report["tables"]) == SILVER_CONFIG.table_order()
    telemetry = report["tables"]["telemetry"]
    assert telemetry["rows"] == {"read": 12, "published": 10, "quarantined": 2}
    assert telemetry["row_flags"] == {"production_during_maintenance": 4}
    temperature = next(c for c in telemetry["columns"] if c["name"] == "temperature_c")
    assert temperature["missing"] == 3 and temperature["null_rate"] == 0.3
    assert temperature["flags"] == {"OUTLIER": 1, "SENSOR_GAP": 3}
    assert temperature["unit"] is not None  # unité du contrat
    assert report["rules"]["imputation"]["document"].startswith("imputation@")
    json.dumps(report)  # sérialisable tel quel


def test_donnees_personnelles():
    personal = build_report(result(), SILVER_CONFIG, BRONZE)["personal_data"]
    incidents = personal["columns"]["releves_incidents"]
    assert incidents["operator_name"] == "écartée, jamais lue par SILVER"
    assert incidents["operator_badge"] == "pseudonymisée : operator_key"
    assert personal["removed_after_pseudonymization"] == {"releves_incidents": ["operator_badge"]}


def test_synthese_markdown():
    summary = build_summary(build_report(result(), SILVER_CONFIG, BRONZE))
    assert "| silver.telemetry | 12 | 10 | 2 |" in summary
    assert "- silver.telemetry : duplicate_removed 2" in summary
    assert "- silver.telemetry.temperature_c : OUTLIER 1, SENSOR_GAP 3" in summary
    assert "- silver.telemetry.ligne entière : production_during_maintenance 4" in summary
    assert "- silver.telemetry.temperature_c : 3 (30.00%)" in summary
    assert "operator_name : écartée" in summary


def test_echec():
    report = build_report(result(BatchStatus.FAILED, "RuntimeError: panne"), SILVER_CONFIG, BRONZE)
    assert report["run"]["error"] == "RuntimeError: panne" and report["run"]["totals"] is None
    assert report["tables"]["telemetry"]["rows"] is None
    summary = build_summary(report)
    assert "**FAILED**" in summary and "n'ont pas été modifiées" in summary


def test_ecriture(tmp_path):
    paths = write_reports(result(), SILVER_CONFIG, BRONZE, tmp_path / "silver")
    assert [p.name for p in paths] == [SILVER_REPORT, SILVER_SUMMARY]
    assert json.loads(paths[0].read_text(encoding="utf-8"))["kind"] == "SILVER_REPORT"
    assert not list((tmp_path / "silver").glob("*.tmp"))


def test_comptages_par_colonne():
    flags = QualityFlags()
    flags.add([0, 1], "temperature_c", "OUTLIER")
    flags.add([1], "temperature_c", "SENSOR_GAP")
    flags.add([2], "_row", "DUPLICATE_KEY")
    assert flags.counts_by_column() == {
        "_row": {"DUPLICATE_KEY": 1}, "temperature_c": {"OUTLIER": 2, "SENSOR_GAP": 1},
    }

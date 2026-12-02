import json
import uuid

from indusense.bronze.loader import LoadResult
from indusense.bronze.pipeline import RunResult, SourceRun
from indusense.bronze.reports import (
    DATA_DICTIONARY,
    INGESTION_REPORT,
    source_report,
    table_dictionary,
    write_reports,
)
from indusense.common.metadata import utc_now
from indusense.db.models.meta import BatchStatus
from indusense.ingestion.profiling import Profiler
from indusense.ingestion.readers.base_reader import RawRow

from .conftest import make_contract

ROWS = [
    ("M-01", "25.4", "2026-01-10", "Dupont"),
    ("M-02", "n/a", "", "Martin"),
    ("M-01", "25.4", "2026-01-10", "Dupont"),  # copie exacte de la ligne 1
]


def source_run(contract, rows=ROWS) -> SourceRun:
    profiler = Profiler(
        [c.name for c in contract.columns], {c.name: c.type for c in contract.columns}, contract.target.natural_key
    )
    profiler.add_all(RawRow(i, values) for i, values in enumerate(rows, start=1))
    return SourceRun(
        contract_file="config/essai.yml",
        contract=contract,
        status=BatchStatus.SUCCESS,
        batch_id=uuid.uuid4(),
        source_hash="a" * 64,
        profile=profiler.result(),
        result=LoadResult(
            rows_read=3, rows_inserted=3, cast_error_rows=1, cast_error_cells=1,
            cast_errors_by_column={"temperature": 1},
        ),
    )


def run_de(*sources) -> RunResult:
    return RunResult(uuid.uuid4(), "0.1.0+test", utc_now(), utc_now(), list(sources))


def test_rapport_volumes_doublons_manquants(contract):
    source = source_run(contract)
    report = source_report(source, run_de(source))
    assert report["status"] == "SUCCESS"
    assert report["rows"] == {"read": 3, "inserted": 3, "already_present": 0}
    duplicates = report["potential_duplicates"]
    assert duplicates["exact"]["rows"] == 2
    assert duplicates["exact"]["examples"][0]["row_numbers"] == [1, 3]
    assert duplicates["natural_key"] == {
        "columns": ["code"], "groups": 1, "rows": 2, "conflicts": 0,
        "examples": [{"key": ["M-01"], "row_numbers": [1, 3]}],
    }
    assert report["missing_values"] == {"cells": 1, "by_column": {"jour": 1}}
    assert report["cast_errors"]["by_column"] == {"temperature": 1}


def test_transformations_declarees_pas_executees(contract):
    source = source_run(contract)
    (transformation,) = source_report(source, run_de(source))["declared_transformations"]["items"]
    assert transformation["code"] == "ANO"
    assert transformation["status"] == "declared"


def test_dictionnaire(contract):
    source = source_run(contract)
    columns = {c["target_name"]: c for c in table_dictionary(source, run_de(source))["columns"]}
    temperature = columns["temperature"]
    assert temperature["source_name"] == "Température"
    assert temperature["raw_name"] == "temperature_raw"
    assert temperature["unit"] == "CELSIUS"
    assert temperature["silver_type"] == "DOUBLE PRECISION"
    assert temperature["cast_errors"] == 1
    assert (temperature["min"], temperature["max"]) == ("25.4", "25.4")
    assert any("non convertible" in w for w in temperature["quality_warnings"])
    assert columns["jour"]["null_rate"] == round(1 / 3, 6)
    assert columns["operateur"]["declared_transformations"][0]["code"] == "ANO"


def test_aucune_valeur_personnelle_publiee(contract):
    source = source_run(contract)
    run = run_de(source)
    published = json.dumps([source_report(source, run), table_dictionary(source, run)], ensure_ascii=False)
    for name in ("Dupont", "Martin"):
        assert name not in published
    operateur = next(c for c in table_dictionary(source, run)["columns"] if c["pii"])
    assert (operateur["min"], operateur["max"]) == (None, None)
    assert operateur["distinct"] == 2  # les comptages restent disponibles


def test_source_en_echec(contract):
    source = SourceRun(contract_file="config/essai.yml", contract=contract)
    source.fail("fichier introuvable : data/essai.csv")
    report = source_report(source, run_de(source))
    assert report["status"] == "FAILED"
    assert report["error"] == "fichier introuvable : data/essai.csv"
    assert report["rows"] is None and report["batch_id"] is None


def test_execution_partielle_conserve_les_autres_tables(tmp_path):
    a = make_contract("table_a", "data/a.csv")
    b = make_contract("table_b", "data/b.csv")
    first = run_de(source_run(a), source_run(b))
    write_reports(first, tmp_path)

    second = run_de(source_run(a))  # --table table_a
    write_reports(second, tmp_path)

    for name in (INGESTION_REPORT, DATA_DICTIONARY):
        tables = json.loads((tmp_path / name).read_text(encoding="utf-8"))["tables"]
        assert tables["bronze.table_a"]["run_id"] == str(second.run_id)  # remplacée
        assert tables["bronze.table_b"]["run_id"] == str(first.run_id)  # conservée
    assert not list(tmp_path.glob("*.tmp"))

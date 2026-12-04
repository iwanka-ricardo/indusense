"""Version BRONZE lue par SILVER et enregistrement des exécutions (ADR 001, ADR 005 règle 12).

Infrastructure (base temporaire, sources générées) : voir conftest.py.
"""

import dataclasses
import uuid

import pytest
from sqlalchemy import text

from indusense.contracts.bronze import SourceFormat
from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.meta import BatchStatus
from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.lineage import (
    LINEAGE_COLUMNS,
    SourceVersionError,
    finish_run,
    read_bronze,
    read_sources,
    select_source_version,
    start_run,
)

from .conftest import ROWS, bronze, sample_value, table_rows, write_sources

pytestmark = pytest.mark.integration

BRONZE = {name: table for name, (_, table) in BRONZE_TABLES.items()}


def sources(engine):
    return read_sources(engine, SILVER_CONFIG.tables, BRONZE)


def test_version_et_lignes_de_chaque_table(engine, project):
    run = bronze(engine, project)
    hashes = {s.table: s.source_hash for s in run.sources}
    for name, (version, frame) in sources(engine).items():
        assert version.source_hash == hashes[version.bronze_table]
        assert len(frame) == version.rows == ROWS + 1
        assert list(frame.columns[: len(LINEAGE_COLUMNS)]) == list(LINEAGE_COLUMNS)
        assert frame["_row_number"].tolist() == list(range(1, ROWS + 2))
    _, incidents = sources(engine)["releves_incidents"]
    assert "operator_name" not in incidents.columns  # jamais lue (minimisation)
    assert str(incidents["type_surchauffe"].dtype) == "boolean"  # types nullables


def test_rejeu_du_meme_fichier_meme_version(engine, project):
    bronze(engine, project)
    before, frame_before = sources(engine)["telemetry"]
    bronze(engine, project)  # rejeu : nouveau lot, aucune ligne insérée
    after, frame_after = sources(engine)["telemetry"]
    assert after.batch_id != before.batch_id
    assert after.source_hash == before.source_hash
    assert frame_after["_batch_id"].tolist() == frame_before["_batch_id"].tolist()  # lot du 1er chargement


def test_fichier_modifie_nouvelle_version_seule(engine, project):
    contract, _ = BRONZE_TABLES["telemetry"]
    bronze(engine, project)
    old, _ = sources(engine)["telemetry"]
    path = project / contract.source.path
    original = path.read_text(encoding=contract.source.encoding)
    try:
        first = contract.columns[2]
        write_sources(project, overrides={"telemetry": {(1, first.name): sample_value(first.type, 42)}})
        bronze(engine, project, only=["telemetry"])
        new, frame = sources(engine)["telemetry"]
        assert new.source_hash != old.source_hash
        assert set(frame["_source_hash"]) == {new.source_hash}  # l'ancienne version n'est pas lue
        assert len(frame) == ROWS + 1
        assert table_rows(engine, "bronze.telemetry") >= 2 * (ROWS + 1)  # BRONZE garde les deux
    finally:
        path.write_text(original, encoding=contract.source.encoding)
    # Retour au fichier d'origine : son rejeu n'insère aucune ligne (déjà en BRONZE),
    # mais c'est lui le dernier reçu, donc la version lue (règle « dernier lot SUCCESS »).
    (replay,) = bronze(engine, project, only=["telemetry"]).sources
    assert replay.result.rows_inserted == 0
    restored, _ = sources(engine)["telemetry"]
    assert restored.source_hash == old.source_hash


def test_lot_en_echec_ignore(engine, project):
    contract, _ = next(v for v in BRONZE_TABLES.values() if v[0].source.format is SourceFormat.CSV)
    bronze(engine, project)
    with engine.connect() as connection:
        before = select_source_version(connection, contract.qualified_table)
    path = project / contract.source.path
    original = path.read_text(encoding=contract.source.encoding)
    lines = original.splitlines(keepends=True)
    try:
        write_sources(project, raw={contract.source.path: "".join([*lines[:2], lines[2].rstrip("\n") + ",x\n", *lines[3:]])})
        (run,) = bronze(engine, project, only=[contract.target.table]).sources
        assert run.status is BatchStatus.FAILED
        with engine.connect() as connection:
            assert select_source_version(connection, contract.qualified_table).source_hash == before.source_hash
    finally:
        path.write_text(original, encoding=contract.source.encoding)


def test_aucune_version(engine):
    with engine.connect() as connection, pytest.raises(SourceVersionError, match="aucun lot SUCCESS"):
        select_source_version(connection, "bronze.inexistante")


def test_version_incomplete_refusee(engine, project):
    bronze(engine, project)
    with engine.connect() as connection:
        version = select_source_version(connection, "bronze.machine")
        tampered = dataclasses.replace(version, rows=version.rows + 1)
        with pytest.raises(SourceVersionError, match="attendues"):
            read_bronze(connection, BRONZE["machine"], ["machine_code"], tampered)


def test_execution_enregistree(engine, project):
    bronze(engine, project)
    run_id = uuid.uuid4()
    start_run(engine, run_id, "0.1.0+test", "c" * 64, {"telemetry.yml": "1.0.0"})
    versions = {name: version for name, (version, _) in sources(engine).items()}
    finish_run(engine, run_id, BatchStatus.SUCCESS, sources=versions, rows_read=24)
    with engine.connect() as connection:
        row = connection.execute(
            text("SELECT status, finished_at, sources, config_versions, rows_read FROM meta.silver_runs WHERE run_id = :r"),
            {"r": run_id},
        ).one()
    assert row.status == "SUCCESS" and row.finished_at is not None
    assert row.sources["telemetry"]["source_hash"] == versions["telemetry"].source_hash
    assert row.config_versions == {"telemetry.yml": "1.0.0"}
    assert row.rows_read == 24

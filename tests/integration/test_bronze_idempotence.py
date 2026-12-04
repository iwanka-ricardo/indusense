"""Ingestion BRONZE de bout en bout sur PostgreSQL (document §3.5 : `make bronze` ×2).

Isolement : une base temporaire est créée, migrée par Alembic (`upgrade head`,
donc les vraies migrations), puis supprimée. Les sources sont générées à partir
des vrais contrats `config/bronze/*.yml` : aucune donnée réelle n'est lue ni
versionnée, et le test suit automatiquement l'évolution des contrats.

Nécessite l'infrastructure Docker (`make up`) ; sinon le module est ignoré.
Infrastructure (base temporaire, sources générées) : voir conftest.py.
"""

import pytest
from sqlalchemy import text

from indusense.contracts.bronze import ColumnType, SourceFormat
from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.meta import BatchStatus

from .conftest import ROWS, bronze, count, sample_value, table_rows, write_sources

pytestmark = pytest.mark.integration


# --- Tests -----------------------------------------------------------------------------
def test_make_bronze_deux_fois(engine, project):
    first = bronze(engine, project)
    assert first.ok, [s.error for s in first.sources]
    for source in first.sources:
        assert source.result.rows_read == ROWS + 1
        assert source.result.rows_inserted == ROWS + 1
        assert table_rows(engine, source.table) == ROWS + 1
        # sans erreur de conversion, _cast_errors est un vrai NULL SQL (et non le JSON `null`)
        assert count(engine, f"SELECT count(*) FROM {source.table} WHERE _cast_errors IS NOT NULL") == 0

    second = bronze(engine, project)
    assert second.ok
    for source in second.sources:
        assert source.result.rows_inserted == 0  # aucune nouvelle insertion
        assert source.result.rows_skipped == ROWS + 1
        assert table_rows(engine, source.table) == ROWS + 1  # aucun doublon technique

    # Chaque exécution est tracée : un lot par source et par exécution
    for source in second.sources:
        batches = count(
            engine,
            "SELECT count(DISTINCT run_id) FROM meta.ingestion_batches WHERE target_table = :t AND status = 'SUCCESS'",
            t=source.table,
        )
        assert batches == 2


def test_lignes_identiques_du_meme_fichier_conservees(engine, project):
    bronze(engine, project)
    for contract, _ in BRONZE_TABLES.values():
        copies = count(
            engine,
            f"SELECT max(n) FROM (SELECT count(*) AS n FROM {contract.qualified_table} GROUP BY _source_hash, _row_hash) g",
        )
        assert copies == 2  # ligne 1 et sa copie : numéros différents, les deux gardées


def test_fichier_modifie_charge_comme_nouvelle_version(engine, project):
    contract, _ = next(v for v in BRONZE_TABLES.values() if v[0].source.format is SourceFormat.CSV)
    table = contract.qualified_table
    bronze(engine, project, only=[contract.target.table])
    before = table_rows(engine, table)

    path = project / contract.source.path
    original = path.read_text(encoding=contract.source.encoding)
    try:
        first = contract.columns[0]
        write_sources(project, overrides={contract.target.table: {(ROWS, first.name): sample_value(first.type, 99)}})
        (run,) = bronze(engine, project, only=[contract.target.table]).sources
        assert run.status is BatchStatus.SUCCESS
        assert run.result.rows_inserted == ROWS + 1  # nouveau hash : version chargée entièrement
        assert table_rows(engine, table) == before + ROWS + 1  # l'ancienne version reste en BRONZE
        assert count(engine, f"SELECT count(DISTINCT _source_hash) FROM {table}") >= 2
    finally:
        path.write_text(original, encoding=contract.source.encoding)


def test_erreur_de_conversion_valeur_source_conservee(engine, project):
    contract, _ = next(
        v for v in BRONZE_TABLES.values() if any(c.type is ColumnType.NUMBER for c in v[0].columns)
    )
    column = next(c for c in contract.columns if c.type is ColumnType.NUMBER)
    path = project / contract.source.path
    original = path.read_text(encoding=contract.source.encoding)
    try:
        write_sources(project, overrides={contract.target.table: {(1, column.name): "n/a"}})
        (run,) = bronze(engine, project, only=[contract.target.table]).sources
        assert run.status is BatchStatus.SUCCESS  # une valeur incorrecte ne bloque pas le chargement
        with engine.connect() as connection:
            rows = connection.execute(text(
                f"SELECT {column.name}, _cast_errors FROM {contract.qualified_table} "
                f"WHERE _source_hash = :h AND {column.raw_name} = 'n/a'"
            ), {"h": run.source_hash}).all()
        assert len(rows) == 2  # ligne 1 et sa copie exacte
        # seules les lignes en erreur sont retrouvées par IS NOT NULL
        errors_found = count(
            engine, f"SELECT count(*) FROM {contract.qualified_table} WHERE _source_hash = :h AND _cast_errors IS NOT NULL",
            h=run.source_hash,
        )
        assert errors_found == run.result.cast_error_rows == 2
        for typed, errors in rows:
            assert typed is None  # jamais remplacée par 0
            assert column.name in errors
    finally:
        path.write_text(original, encoding=contract.source.encoding)


def test_echec_en_cours_de_lecture_rien_n_est_charge(engine, project):
    contract, _ = next(v for v in BRONZE_TABLES.values() if v[0].source.format is SourceFormat.CSV)
    table = contract.qualified_table
    path = project / contract.source.path
    original = path.read_text(encoding=contract.source.encoding)
    lines = original.splitlines(keepends=True)
    corrupted = "".join([*lines[:3], lines[3].rstrip("\n") + ",champ_en_trop\n", *lines[4:]])
    before = table_rows(engine, table)
    try:
        write_sources(project, raw={contract.source.path: corrupted})
        (run,) = bronze(engine, project, only=[contract.target.table]).sources
        assert run.status is BatchStatus.FAILED
        assert table_rows(engine, table) == before  # tout ou rien : les lignes 1-2 sont annulées
        status, message = None, None
        with engine.connect() as connection:
            status, message = connection.execute(
                text("SELECT status, error_message FROM meta.ingestion_batches WHERE batch_id = :b"),
                {"b": run.batch_id},
            ).one()
        assert status == "FAILED" and message  # la trace de l'échec subsiste
    finally:
        path.write_text(original, encoding=contract.source.encoding)

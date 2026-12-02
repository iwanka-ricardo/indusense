import uuid
from datetime import UTC, datetime

from indusense.bronze.loader import BatchContext, LoadResult, _chunks, build_record, contract_columns
from indusense.common.hashing import row_hash
from indusense.ingestion.readers.base_reader import RawRow

CONTEXT = BatchContext(
    batch_id=uuid.uuid4(),
    source_file="data/essai.csv",
    source_hash="a" * 64,
    source_encoding="utf-8",
    ingested_at=datetime(2026, 12, 2, tzinfo=UTC),
)


def test_enregistrement_complet(contract):
    row = RawRow(7, ("M-01", "25.4", "2026-01-10", "Dupont"))
    record = build_record(contract, row, CONTEXT)
    assert record["_batch_id"] == CONTEXT.batch_id
    assert record["_source_file"] == "data/essai.csv"
    assert record["_source_hash"] == "a" * 64
    assert record["_row_number"] == 7
    assert record["_row_hash"] == row_hash(row.values)
    assert record["_source_encoding"] == "utf-8"
    assert record["_ingested_at"] == CONTEXT.ingested_at
    assert record["_cast_errors"] is None
    assert record["temperature_raw"] == "25.4"
    assert record["temperature"] == 25.4


def test_erreur_de_conversion_valeur_source_conservee(contract):
    record = build_record(contract, RawRow(1, ("M-01", "n/a", "", None)), CONTEXT)
    assert record["temperature_raw"] == "n/a"
    assert record["temperature"] is None
    assert set(record["_cast_errors"]) == {"temperature"}
    assert record["jour_raw"] == ""  # chaîne vide conservée telle quelle
    assert record["operateur_raw"] is None  # NULL source distinct de ''


def test_lignes_identiques_numeros_differents(contract):
    values = ("M-01", "25.4", "2026-01-10", "Dupont")
    first = build_record(contract, RawRow(1, values), CONTEXT)
    second = build_record(contract, RawRow(2, values), CONTEXT)
    assert first["_row_hash"] == second["_row_hash"]  # doublon potentiel détectable
    assert first["_row_number"] != second["_row_number"]  # clé primaire distincte : les deux sont gardées


def test_paquets():
    rows = [RawRow(i, ()) for i in range(1, 6)]
    assert [len(c) for c in _chunks(rows, 2)] == [2, 2, 1]
    assert list(_chunks([], 2)) == []


def test_lignes_ignorees():
    assert LoadResult(rows_read=10, rows_inserted=4).rows_skipped == 6


def test_colonnes_sources_dans_l_ordre_du_contrat(contract):
    assert contract_columns(contract) == ["code", "Température", "jour", "operateur"]

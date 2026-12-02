"""Chargement idempotent des lignes sources dans `bronze.*` et suivi des lots.

Idempotence (document §3.5) :
    PRIMARY KEY (_source_hash, _row_number) + INSERT ... ON CONFLICT DO NOTHING
- même fichier rejoué      -> même hash, mêmes numéros : aucune insertion ;
- lignes identiques dans un fichier -> numéros différents : toutes conservées ;
- fichier modifié           -> nouveau hash : nouvelle version, chargée entièrement.

Atomicité : les lignes d'une source sont insérées dans une seule transaction
(tout ou rien). Le lot est enregistré dans des transactions séparées, pour que
la trace d'un échec (statut FAILED, message) subsiste même après rollback.
"""

import uuid
from collections.abc import Callable, Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from itertools import islice
from typing import Any

from sqlalchemy import Connection, Engine, Table, insert, update
from sqlalchemy.dialects.postgresql import insert as pg_insert

from indusense.bronze.caster import cast_values
from indusense.bronze.schema_builder import (
    BATCH_ID,
    CAST_ERRORS,
    INGESTED_AT,
    ROW_HASH,
    ROW_NUMBER,
    SOURCE_ENCODING,
    SOURCE_FILE,
    SOURCE_HASH,
)
from indusense.common.hashing import row_hash
from indusense.common.metadata import utc_now
from indusense.contracts.bronze import BronzeContract
from indusense.db.models.meta import BatchStatus, IngestionBatch
from indusense.ingestion.readers.base_reader import RawRow

DEFAULT_CHUNK_SIZE = 5000
_BATCHES = IngestionBatch.__table__


@dataclass(frozen=True)
class BatchContext:
    """Informations techniques communes à toutes les lignes d'un lot."""

    batch_id: uuid.UUID
    source_file: str
    source_hash: str
    source_encoding: str
    ingested_at: datetime


@dataclass
class LoadResult:
    rows_read: int = 0
    rows_inserted: int = 0
    cast_error_rows: int = 0
    cast_error_cells: int = 0
    cast_errors_by_column: dict[str, int] = field(default_factory=dict)

    @property
    def rows_skipped(self) -> int:
        return self.rows_read - self.rows_inserted


def build_record(contract: BronzeContract, row: RawRow, context: BatchContext) -> dict[str, Any]:
    """Enregistrement complet d'une ligne : colonnes techniques, `_raw` et typées.

    `row.values` doit suivre l'ordre des colonnes du contrat.
    """
    cast = cast_values(contract.columns, row.values)
    record: dict[str, Any] = {
        BATCH_ID: context.batch_id,
        SOURCE_FILE: context.source_file,
        SOURCE_HASH: context.source_hash,
        ROW_NUMBER: row.row_number,
        ROW_HASH: row_hash(row.values),
        SOURCE_ENCODING: context.source_encoding,
        INGESTED_AT: context.ingested_at,
        CAST_ERRORS: cast.errors,
    }
    for column, raw in zip(contract.columns, row.values, strict=True):
        record[column.raw_name] = raw
        record[column.name] = cast.typed[column.name]
    return record


def _chunks(rows: Iterable[RawRow], size: int) -> Iterator[list[RawRow]]:
    iterator = iter(rows)
    while chunk := list(islice(iterator, size)):
        yield chunk


def load_rows(
    connection: Connection,
    table: Table,
    contract: BronzeContract,
    rows: Iterable[RawRow],
    context: BatchContext,
    chunk_size: int = DEFAULT_CHUNK_SIZE,
) -> LoadResult:
    """Insère les lignes par paquets ; seules les lignes absentes sont ajoutées.

    RETURNING ne renvoie que les lignes réellement insérées (pas celles ignorées
    par ON CONFLICT) : le décompte `rows_inserted` est exact.
    """
    statement = (
        pg_insert(table)
        .on_conflict_do_nothing(index_elements=[SOURCE_HASH, ROW_NUMBER])
        .returning(table.c[ROW_NUMBER])
    )
    result = LoadResult()
    for chunk in _chunks(rows, chunk_size):
        records = [build_record(contract, row, context) for row in chunk]
        for record in records:
            if errors := record[CAST_ERRORS]:
                result.cast_error_rows += 1
                result.cast_error_cells += len(errors)
                for name in errors:
                    result.cast_errors_by_column[name] = result.cast_errors_by_column.get(name, 0) + 1
        result.rows_read += len(records)
        result.rows_inserted += len(connection.execute(statement, records).all())
    return result


# --- Registre des lots ----------------------------------------------------------
def start_batch(engine: Engine, **fields: Any) -> None:
    """Enregistre un lot au statut RUNNING (transaction dédiée, validée immédiatement)."""
    with engine.begin() as connection:
        connection.execute(insert(_BATCHES).values(status=BatchStatus.RUNNING, **fields))


def finish_batch(
    engine: Engine,
    batch_id: uuid.UUID,
    status: BatchStatus,
    result: LoadResult | None = None,
    error_message: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    values: dict[str, Any] = {"status": status, "finished_at": utc_now(), "error_message": error_message}
    if result is not None:
        values |= {
            "rows_read": result.rows_read,
            "rows_inserted": result.rows_inserted,
            "rows_skipped": result.rows_skipped,
            "cast_error_rows": result.cast_error_rows,
            "cast_error_cells": result.cast_error_cells,
        }
    if details is not None:
        values["details"] = details
    with engine.begin() as connection:
        connection.execute(update(_BATCHES).where(_BATCHES.c.batch_id == batch_id).values(**values))


def load_source(
    engine: Engine,
    table: Table,
    contract: BronzeContract,
    rows: Iterable[RawRow],
    context: BatchContext,
    batch_fields: dict[str, Any],
    chunk_size: int = DEFAULT_CHUNK_SIZE,
    details: Callable[[LoadResult], dict[str, Any]] | None = None,
) -> LoadResult:
    """Lot complet : RUNNING -> insertion atomique -> SUCCESS (ou FAILED avec le motif).

    `details`, appelée après l'insertion, complète `meta.ingestion_batches.details`
    (ex. indicateurs de profilage calculés pendant la lecture des lignes).
    """
    start_batch(engine, batch_id=context.batch_id, started_at=context.ingested_at, **batch_fields)
    try:
        with engine.begin() as connection:  # tout ou rien pour les lignes de la source
            result = load_rows(connection, table, contract, rows, context, chunk_size)
            extra = details(result) if details else {}
    except Exception as exc:
        finish_batch(engine, context.batch_id, BatchStatus.FAILED, error_message=f"{type(exc).__name__}: {exc}")
        raise
    merged = ({"cast_errors_by_column": result.cast_errors_by_column} if result.cast_errors_by_column else {}) | extra
    finish_batch(engine, context.batch_id, BatchStatus.SUCCESS, result, details=merged or None)
    return result


def contract_columns(contract: BronzeContract) -> Sequence[str]:
    """Noms sources dans l'ordre du contrat (pour réaligner les lignes lues)."""
    return [column.source_name for column in contract.columns]

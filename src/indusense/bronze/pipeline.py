"""Orchestration de l'ingestion BRONZE : une exécution, un lot par source.

Pour chaque contrat (document §3.2) :
    fichier -> empreinte SHA-256 -> contrôle de l'encodage -> contrôle des colonnes
    -> lecture + profilage + chargement en un seul passage -> lot SUCCESS / FAILED

Le code ne connaît aucune source : tout vient des contrats `config/bronze/*.yml`.

Une source en échec n'interrompt pas les autres ; l'exécution est alors en échec
(code de sortie non nul). Échec avant chargement (fichier absent, encodage ou
colonnes non conformes) : aucun lot n'est créé, le motif figure dans le résultat.
Échec pendant le chargement : rollback des lignes, lot FAILED dans `meta`.
"""

import logging
import uuid
from collections.abc import Iterable, Iterator, Sequence
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

from sqlalchemy import Engine, Table

from indusense.bronze.loader import BatchContext, LoadResult, load_source
from indusense.common.hashing import sha256_file
from indusense.common.metadata import code_version, contract_fingerprint, new_batch_id, utc_now
from indusense.common.serialization import SERIALIZATION_SCHEME
from indusense.contracts.bronze import BronzeContract
from indusense.db.models.meta import BatchStatus
from indusense.ingestion.encoding import EncodingCheck, check_encoding
from indusense.ingestion.profiling import Profiler, SourceProfile
from indusense.ingestion.readers.base_reader import RawRow, select_columns
from indusense.ingestion.readers.registry import get_reader
from indusense.ingestion.validation import ColumnCheck, check_source_columns

logger = logging.getLogger(__name__)


@dataclass
class SourceRun:
    """Déroulement de l'ingestion d'une source (matière du rapport d'ingestion)."""

    contract_file: str
    contract: BronzeContract
    status: BatchStatus = BatchStatus.RUNNING
    batch_id: uuid.UUID | None = None
    started_at: datetime = field(default_factory=utc_now)
    finished_at: datetime | None = None
    source_hash: str | None = None
    source_size_bytes: int | None = None
    encoding: EncodingCheck | None = None
    column_check: ColumnCheck | None = None
    profile: SourceProfile | None = None
    result: LoadResult | None = None
    error: str | None = None
    warnings: list[str] = field(default_factory=list)

    @property
    def table(self) -> str:
        return self.contract.qualified_table

    def fail(self, message: str) -> "SourceRun":
        self.status, self.error, self.finished_at = BatchStatus.FAILED, message, utc_now()
        logger.error("%s : ÉCHEC - %s", self.table, message)
        return self


@dataclass
class RunResult:
    run_id: uuid.UUID
    code_version: str
    started_at: datetime
    finished_at: datetime | None = None
    sources: list[SourceRun] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return all(s.status is BatchStatus.SUCCESS for s in self.sources)


def _profiled(rows: Iterable[RawRow], profiler: Profiler) -> Iterator[RawRow]:
    """Transmet les lignes au chargement en les profilant au passage (une seule lecture)."""
    for row in rows:
        profiler.add(row)
        yield row


def _batch_details(run: SourceRun, profiler: Profiler) -> dict[str, Any]:
    """Indicateurs agrégés conservés dans `meta.ingestion_batches.details` (aucune valeur source)."""
    run.profile = profile = profiler.result()
    return {
        "missing_cells": profile.missing_cells,
        "exact_duplicate_groups": profile.exact_duplicates.groups,
        "exact_duplicate_rows": profile.exact_duplicates.rows,
        "key_duplicate_groups": profile.key_duplicates.groups,
        "key_duplicate_rows": profile.key_duplicates.rows,
        "key_conflicts": profile.key_conflicts,
        "warnings": run.warnings,
    }


def ingest_source(
    engine: Engine,
    contract_file: str,
    contract: BronzeContract,
    table: Table,
    run_id: uuid.UUID,
    project_dir: Path,
    version: str,
) -> SourceRun:
    run = SourceRun(contract_file=contract_file, contract=contract)
    source = contract.source
    path = source.resolve(project_dir)
    logger.info("%s : lecture de %s", run.table, source.path)

    # 1. Fichier et empreinte
    if not path.is_file():
        return run.fail(f"fichier introuvable : {source.path}")
    run.source_hash = sha256_file(path)
    run.source_size_bytes = path.stat().st_size

    # 2. Encodage déclaré vérifié (jamais deviné)
    run.encoding = check_encoding(path, source.encoding)
    if not run.encoding.valid:
        return run.fail(run.encoding.message)
    if run.encoding.bom:
        run.warnings.append("BOM UTF-8 présent (retiré à la lecture)")

    # 3. Colonnes reçues conformes au contrat
    reader = get_reader(source, base_dir=project_dir, encoding=run.encoding.effective_encoding)
    expected = [c.source_name for c in contract.columns]
    try:
        actual = reader.columns()
    except Exception as exc:  # SourceReadError, décodage…
        return run.fail(f"{type(exc).__name__}: {exc}")
    if actual is None:  # source sans en-tête : association par position, dans l'ordre du contrat
        actual = expected
    run.column_check = check_source_columns(contract, actual)
    if not run.column_check.ok:
        return run.fail(" ; ".join(run.column_check.errors))
    run.warnings.extend(run.column_check.warnings)

    # 4. Lecture, profilage et chargement en un passage
    profiler = Profiler(
        [c.name for c in contract.columns],
        {c.name: c.type for c in contract.columns},
        contract.target.natural_key,
    )
    rows = _profiled(select_columns(reader.rows(), actual, expected), profiler)
    context = BatchContext(
        batch_id=new_batch_id(),
        source_file=source.path,
        source_hash=run.source_hash,
        source_encoding=run.encoding.effective_encoding,
        ingested_at=run.started_at,
    )
    run.batch_id = context.batch_id
    batch_fields = {
        "run_id": run_id,
        "target_table": run.table,
        "source_file": source.path,
        "source_hash": run.source_hash,
        "source_size_bytes": run.source_size_bytes,
        "source_encoding": context.source_encoding,
        "contract_file": contract_file,
        "contract_version": contract.version,
        "contract_hash": contract_fingerprint(project_dir / contract_file),
        "code_version": version,
        "serialization_scheme": SERIALIZATION_SCHEME,
    }
    try:
        run.result = load_source(
            engine, table, contract, rows, context, batch_fields,
            details=lambda _result: _batch_details(run, profiler),
        )
    except Exception as exc:  # lot déjà marqué FAILED par load_source
        logger.exception("%s : erreur pendant le chargement", run.table)
        return run.fail(f"{type(exc).__name__}: {exc}")

    run.status, run.finished_at = BatchStatus.SUCCESS, utc_now()
    r = run.result
    logger.info(
        "%s : %d lues, %d insérées, %d déjà présentes, %d lignes avec erreur de conversion",
        run.table, r.rows_read, r.rows_inserted, r.rows_skipped, r.cast_error_rows,
    )
    return run


def run_bronze(
    engine: Engine,
    tables: dict[str, tuple[BronzeContract, Table]],
    contract_files: dict[str, str],
    project_dir: Path,
    only: Sequence[str] = (),
) -> RunResult:
    """Ingère toutes les sources (ou celles de `only`, noms de tables) ; un lot par source.

    `tables` : {table: (contrat, table SQLAlchemy)} ; `contract_files` : {table: chemin du contrat}.
    """
    unknown = sorted(set(only) - set(tables))
    if unknown:
        raise ValueError(f"tables inconnues : {unknown} (disponibles : {sorted(tables)})")

    result = RunResult(run_id=new_batch_id(), code_version=code_version(), started_at=utc_now())
    logger.info("Exécution BRONZE %s (code %s)", result.run_id, result.code_version)
    if result.code_version.endswith("-dirty"):
        logger.warning("code non commité : le résultat ne sera pas reproductible à l'identique")

    for name, (contract, table) in tables.items():
        if only and name not in only:
            continue
        result.sources.append(
            ingest_source(engine, contract_files[name], contract, table, result.run_id, project_dir, result.code_version)
        )
    result.finished_at = utc_now()
    return result

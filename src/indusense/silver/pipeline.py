"""Orchestration SILVER : une exécution recalcule et publie toutes les tables.

    clé de pseudonymisation -> meta.silver_runs RUNNING
    -> lecture BRONZE (dernière version de chaque source, un même instantané)
    -> pour chaque table, dans l'ordre des dépendances (SilverConfig.table_order) :
         renommage -> unités -> STD -> MERGE -> ANO -> ENC -> NORM -> DERIVE
         -> types -> dédoublonnage -> validation -> valeurs aberrantes -> imputation
    -> publication (remplacement complet, une transaction) -> SUCCESS

Tout ou rien : une erreur à n'importe quelle étape laisse les tables `silver.*`
inchangées et marque l'exécution FAILED avec le motif.

Le code ne connaît aucune table : tout vient des contrats `config/silver/*.yml`.
`transform` ne touche pas la base (testable sans PostgreSQL).
"""

import logging
import uuid
from collections import Counter
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Engine, Table

import indusense.silver.transformers  # noqa: F401  (enregistre les méthodes de colonne)
from indusense.common.metadata import code_version, new_batch_id, utc_now
from indusense.contracts.bronze import BronzeContract
from indusense.contracts.silver import SilverConfig, SilverTableContract, TransformCode
from indusense.db.models.meta import BatchStatus
from indusense.silver.lineage import SourceVersion, config_fingerprint, finish_run, read_sources, start_run
from indusense.silver.publisher import PublishedTable, publish, to_json
from indusense.silver.quality_flags import ROW
from indusense.silver.transformers.anonymizer import KEY_PARAM, Anonymizer
from indusense.silver.transformers.base import LINEAGE, ColumnTransformer, SilverFrame, TransformContext, Transformer
from indusense.silver.transformers.deduplicator import Deduplicator
from indusense.silver.transformers.imputer import Imputer
from indusense.silver.transformers.outlier_detector import OutlierDetector
from indusense.silver.transformers.renamer import Renamer
from indusense.silver.transformers.type_converter import TypeConverter
from indusense.silver.transformers.unit_converter import UnitConverter
from indusense.silver.validator import Validator

logger = logging.getLogger(__name__)


@dataclass
class Steps:
    """Transformers à statistiques, partagés par toutes les tables d'une exécution (rapport)."""

    anonymizer: Anonymizer = field(default_factory=Anonymizer)
    deduplicator: Deduplicator = field(default_factory=Deduplicator)
    validator: Validator = field(default_factory=Validator)
    outliers: OutlierDetector = field(default_factory=OutlierDetector)
    imputer: Imputer = field(default_factory=Imputer)

    def chain(self) -> list[Transformer]:
        """Étapes d'une table, dans l'ordre validé (ADR 005)."""
        return [
            Renamer(), UnitConverter(),
            ColumnTransformer(TransformCode.STD), ColumnTransformer(TransformCode.MERGE),
            self.anonymizer,
            ColumnTransformer(TransformCode.ENC), ColumnTransformer(TransformCode.NORM),
            ColumnTransformer(TransformCode.DERIVE),
            TypeConverter(), self.deduplicator, self.validator, self.outliers, self.imputer,
        ]

    def stats(self) -> dict[str, Any]:
        return {
            "pii_columns_removed": self.anonymizer.removed,
            "deduplication": self.deduplicator.stats,
            "validation": self.validator.stats,
            "outliers": self.outliers.stats,
            "imputation": self.imputer.stats,
        }


@dataclass
class TableResult:
    table: str
    source: SourceVersion | None
    rows_read: int
    rows_written: int
    quarantined: dict[str, int]  # {règle: lignes}
    flags: dict[str, int]  # {code: lignes}
    columns: dict[str, dict[str, Any]] = field(default_factory=dict)  # {colonne: {missing, flags}}
    content_hash: str | None = None

    def as_dict(self) -> dict[str, Any]:
        return {
            "rows_read": self.rows_read, "rows_written": self.rows_written,
            "rows_quarantined": sum(self.quarantined.values()), "quarantined": self.quarantined,
            "flags": self.flags, "columns": self.columns, "content_hash": self.content_hash,
        }


@dataclass
class SilverResult:
    run_id: uuid.UUID
    code_version: str
    config_hash: str
    config_versions: dict[str, str]
    started_at: datetime
    finished_at: datetime | None = None
    status: BatchStatus = BatchStatus.RUNNING
    error: str | None = None
    tables: dict[str, TableResult] = field(default_factory=dict)
    stats: dict[str, Any] = field(default_factory=dict)

    @property
    def ok(self) -> bool:
        return self.status is BatchStatus.SUCCESS

    def totals(self) -> dict[str, int]:
        return {
            "rows_read": sum(t.rows_read for t in self.tables.values()),
            "rows_written": sum(t.rows_written for t in self.tables.values()),
            "rows_quarantined": sum(sum(t.quarantined.values()) for t in self.tables.values()),
        }


def transform(
    config: SilverConfig,
    sources: Mapping[str, pd.DataFrame],
    bronze_contracts: Mapping[str, BronzeContract],
    params: Mapping[str, Any],
    steps: Steps | None = None,
) -> dict[str, SilverFrame]:
    """Calcule toutes les tables SILVER à partir des lignes BRONZE (sans base de données).

    `sources` : {table SILVER: lignes BRONZE} ; `bronze_contracts` : {table BRONZE: contrat}.
    """
    steps = steps or Steps()
    frames: dict[str, SilverFrame] = {}
    for name in config.table_order():
        contract: SilverTableContract = config.tables[name]
        context = TransformContext(
            config, contract, bronze_contracts[contract.source.bronze_table], params=params, frames=frames,
        )
        frame = SilverFrame.from_bronze(name, sources[name])
        for step in steps.chain():
            step.apply(frame, context)
        frames[name] = frame
        logger.info(
            "%s : %d lues, %d conservées, %d en quarantaine", name, len(sources[name]), len(frame.data),
            len(frame.quarantined),
        )
    return frames


def run_silver(
    engine: Engine,
    config: SilverConfig,
    bronze_tables: Mapping[str, tuple[BronzeContract, Table]],
    silver_tables: Mapping[str, tuple[SilverTableContract, Table]],
    config_dir: Path,
    pseudonymization_key: str,
) -> SilverResult:
    """Exécution complète, enregistrée dans `meta.silver_runs` (SUCCESS ou FAILED).

    `pseudonymization_key` est demandée par l'appelant : une clé absente arrête tout
    avant même l'enregistrement de l'exécution.
    """
    config_hash, config_versions = config_fingerprint(config_dir)
    result = SilverResult(
        run_id=new_batch_id(), code_version=code_version(), config_hash=config_hash,
        config_versions=config_versions, started_at=utc_now(),
    )
    logger.info("Exécution SILVER %s (code %s, configuration %s)", result.run_id, result.code_version, config_hash[:12])
    if result.code_version.endswith("-dirty"):
        logger.warning("code non commité : le résultat ne sera pas reproductible à l'identique")
    start_run(engine, result.run_id, result.code_version, config_hash, config_versions, result.started_at)

    versions: dict[str, SourceVersion] = {}
    try:
        read = read_sources(engine, config.tables, {name: table for name, (_, table) in bronze_tables.items()})
        versions = {name: version for name, (version, _) in read.items()}
        steps = Steps()
        frames = transform(
            config, {name: rows for name, (_, rows) in read.items()},
            {name: contract for name, (contract, _) in bronze_tables.items()},
            {KEY_PARAM: pseudonymization_key}, steps,
        )
        published = publish(engine, result.run_id, frames, silver_tables)
    except Exception as exc:
        logger.exception("Exécution SILVER %s : échec", result.run_id)
        result.status, result.error, result.finished_at = BatchStatus.FAILED, f"{type(exc).__name__}: {exc}", utc_now()
        finish_run(engine, result.run_id, BatchStatus.FAILED, sources=versions or None, error_message=result.error)
        return result

    result.tables = {name: _table_result(name, read[name], frames[name], published[name]) for name in frames}
    result.stats = steps.stats()
    result.status, result.finished_at = BatchStatus.SUCCESS, utc_now()
    finish_run(
        engine, result.run_id, BatchStatus.SUCCESS, sources=versions, **result.totals(),
        details=to_json({"tables": {n: t.as_dict() for n, t in result.tables.items()}, **result.stats}),
    )
    logger.info("Exécution SILVER %s : SUCCESS %s", result.run_id, result.totals())
    return result


def _table_result(
    name: str, source: tuple[SourceVersion, pd.DataFrame], frame: SilverFrame, published: PublishedTable
) -> TableResult:
    version, rows = source
    by_column = frame.flags.counts_by_column()
    contract_columns = [c for c in frame.data.columns if c not in LINEAGE]
    columns = {
        c: {"missing": int(frame.data[c].isna().sum()), "flags": by_column.get(c, {})} for c in contract_columns
    }
    if ROW in by_column:
        columns[ROW] = {"missing": None, "flags": by_column[ROW]}
    return TableResult(
        table=published.table, source=version, rows_read=len(rows), rows_written=published.rows,
        quarantined=dict(sorted(Counter(q.rule for q in frame.quarantined).items())),
        flags=frame.flags.counts(), columns=columns, content_hash=published.content_hash,
    )

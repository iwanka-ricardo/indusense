"""Traçabilité SILVER : quelle version BRONZE est lue, et par quelle exécution.

Version BRONZE (décisions 001 et 005, règle 12 : un nouveau fichier remplace
entièrement le précédent) :
- la version d'une table est désignée par son **dernier lot SUCCESS** ;
- ses lignes sont lues par **empreinte du fichier** (`_source_hash`), et non par
  lot : rejouer un fichier crée un lot sans insérer de ligne (idempotence), les
  lignes gardent le `_batch_id` de leur premier chargement. Un rejeu désigne donc
  la même version ; un fichier modifié désigne la nouvelle.
- contrôle : le nombre de lignes lues doit égaler `rows_read` du lot.

Minimisation : seules les colonnes BRONZE citées par le contrat SILVER sont lues.
Une colonne écartée (`dropped`, ex. operator_name) n'entre jamais en mémoire.

Exécution : chaque calcul SILVER est enregistré dans `meta.silver_runs`
(RUNNING puis SUCCESS ou FAILED), avec l'empreinte de la configuration et la
version BRONZE lue pour chaque table : un résultat SILVER est reproductible.
"""

import hashlib
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, Table, insert, select, update

from indusense.bronze.schema_builder import BATCH_ID, CAST_ERRORS, ROW_NUMBER, SOURCE_HASH
from indusense.common.config import read_yaml
from indusense.common.hashing import sha256_file
from indusense.common.metadata import utc_now
from indusense.contracts.silver import SilverTableContract
from indusense.db.models.meta import BatchStatus, IngestionBatch, SilverRun

# Colonnes techniques BRONZE lues avec chaque ligne : traçabilité (_batch_id,
# _source_hash, _row_number) et erreurs de conversion (exploitées par la validation).
LINEAGE_COLUMNS = (BATCH_ID, SOURCE_HASH, ROW_NUMBER, CAST_ERRORS)

_BATCHES = IngestionBatch.__table__
_RUNS = SilverRun.__table__


class SourceVersionError(Exception):
    """Version BRONZE introuvable ou incomplète : SILVER ne peut pas être calculé."""


@dataclass(frozen=True)
class SourceVersion:
    """Version BRONZE d'une table, désignée par son dernier lot SUCCESS."""

    bronze_table: str  # nom qualifié, ex. bronze.telemetry
    batch_id: uuid.UUID  # dernier lot SUCCESS (celui qui désigne la version)
    source_hash: str
    source_file: str
    rows: int
    ingested_at: datetime

    def as_dict(self) -> dict[str, Any]:
        """Forme JSON (meta.silver_runs.sources, rapports)."""
        data = asdict(self)
        return data | {"batch_id": str(self.batch_id), "ingested_at": self.ingested_at.isoformat()}


# --- Version BRONZE -----------------------------------------------------------------
def select_source_version(connection: Connection, bronze_table: str) -> SourceVersion:
    """Dernier lot SUCCESS de `bronze_table` (nom qualifié)."""
    row = connection.execute(
        select(
            _BATCHES.c.batch_id, _BATCHES.c.source_hash, _BATCHES.c.source_file,
            _BATCHES.c.rows_read, _BATCHES.c.started_at,
        )
        .where(_BATCHES.c.target_table == bronze_table, _BATCHES.c.status == BatchStatus.SUCCESS)
        .order_by(_BATCHES.c.started_at.desc(), _BATCHES.c.batch_id)
        .limit(1)
    ).one_or_none()
    if row is None:
        raise SourceVersionError(f"aucun lot SUCCESS pour {bronze_table} : lancer `make bronze`")
    return SourceVersion(
        bronze_table=bronze_table, batch_id=row.batch_id, source_hash=row.source_hash,
        source_file=row.source_file, rows=row.rows_read, ingested_at=row.started_at,
    )


def bronze_columns_used(contract: SilverTableContract) -> list[str]:
    """Colonnes BRONZE citées par le contrat, sans doublon, dans l'ordre du contrat."""
    return list(dict.fromkeys(source for column in contract.columns for source in column.sources))


def read_bronze(connection: Connection, table: Table, columns: Sequence[str], version: SourceVersion) -> pd.DataFrame:
    """Lignes de la version `version`, triées par numéro de ligne source.

    Types pandas « nullable » (Int64, boolean, string…) : une valeur absente reste
    absente (`<NA>`), elle n'est jamais convertie en 0 ou en NaN flottant.
    """
    statement = (
        select(*(table.c[name] for name in (*LINEAGE_COLUMNS, *columns)))
        .where(table.c[SOURCE_HASH] == version.source_hash)
        .order_by(table.c[ROW_NUMBER])
    )
    frame = pd.read_sql(statement, connection, dtype_backend="numpy_nullable")
    if len(frame) != version.rows:
        raise SourceVersionError(
            f"{version.bronze_table} : {len(frame)} lignes pour la version {version.source_hash[:12]}, "
            f"{version.rows} attendues (lot {version.batch_id})"
        )
    return frame


def read_sources(
    engine: Engine,
    contracts: Mapping[str, SilverTableContract],
    bronze_tables: Mapping[str, Table],
) -> dict[str, tuple[SourceVersion, pd.DataFrame]]:
    """Version et lignes BRONZE de chaque table SILVER, lues dans un même instantané.

    REPEATABLE READ : toutes les tables sont lues dans le même état de la base,
    même si une ingestion BRONZE se termine pendant la lecture.
    """
    sources: dict[str, tuple[SourceVersion, pd.DataFrame]] = {}
    with engine.connect().execution_options(isolation_level="REPEATABLE READ") as connection, connection.begin():
        for name, contract in contracts.items():
            table = bronze_tables[contract.source.bronze_table]
            version = select_source_version(connection, table.fullname)
            sources[name] = (version, read_bronze(connection, table, bronze_columns_used(contract), version))
    return sources


# --- Configuration ------------------------------------------------------------------
def config_fingerprint(directory: Path | str) -> tuple[str, dict[str, str]]:
    """Empreinte SHA-256 de l'ensemble des documents SILVER, et version de chacun.

    L'empreinte change dès qu'un seul octet d'un document change (seuil, méthode,
    commentaire) : deux exécutions de même empreinte ont appliqué les mêmes règles.
    """
    paths = sorted(Path(directory).glob("*.yml"))
    digest = hashlib.sha256()
    versions: dict[str, str] = {}
    for path in paths:
        digest.update(f"{path.name}\0{sha256_file(path)}\n".encode())
        versions[path.name] = str(read_yaml(path).get("version"))
    return digest.hexdigest(), versions


# --- Exécutions ---------------------------------------------------------------------
def start_run(
    engine: Engine,
    run_id: uuid.UUID,
    code_version: str,
    config_hash: str,
    config_versions: dict[str, str],
    started_at: datetime | None = None,
) -> None:
    """Enregistre l'exécution au statut RUNNING (transaction dédiée, validée immédiatement)."""
    with engine.begin() as connection:
        connection.execute(insert(_RUNS).values(
            run_id=run_id, status=BatchStatus.RUNNING, started_at=started_at or utc_now(),
            code_version=code_version, config_hash=config_hash, config_versions=config_versions,
        ))


def finish_run(
    engine: Engine,
    run_id: uuid.UUID,
    status: BatchStatus,
    *,
    sources: Mapping[str, SourceVersion] | None = None,
    rows_read: int | None = None,
    rows_written: int | None = None,
    rows_quarantined: int | None = None,
    error_message: str | None = None,
    details: dict[str, Any] | None = None,
) -> None:
    values: dict[str, Any] = {
        "status": status, "finished_at": utc_now(), "error_message": error_message,
        "rows_read": rows_read, "rows_written": rows_written, "rows_quarantined": rows_quarantined,
        "details": details,
    }
    if sources is not None:
        values["sources"] = {name: version.as_dict() for name, version in sources.items()}
    with engine.begin() as connection:
        connection.execute(update(_RUNS).where(_RUNS.c.run_id == run_id).values(**values))

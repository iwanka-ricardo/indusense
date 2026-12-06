"""Publication des tables SILVER : remplacement complet, en une transaction.

Une exécution SILVER recalcule toutes les tables à partir d'une version BRONZE
par source (ADR 001, ADR 005 règle 12). La publication :

1. prend un verrou (`pg_advisory_xact_lock`) : deux exécutions ne publient
   jamais en même temps ;
2. vide chaque table `silver.<table>` (`DELETE`, pas `TRUNCATE` : un lecteur
   continue de voir l'état précédent jusqu'à la validation) ;
3. insère les lignes calculées, triées par clé primaire, avec `_run_id` ;
4. ajoute les lignes écartées dans `silver.quarantine` (historique par exécution) ;
5. valide le tout d'un coup : en cas d'erreur, rien n'a changé.

**Idempotence** : mêmes versions BRONZE, même configuration et même code
donnent les mêmes lignes. Une empreinte SHA-256 du contenu publié (toutes les
colonnes sauf `_run_id`) le prouve : elle est enregistrée dans
`meta.silver_runs.details` et comparée d'une exécution à l'autre.
"""

import hashlib
import json
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

import pandas as pd
from sqlalchemy import Connection, Engine, Table, delete, insert, text

from indusense.common.metadata import utc_now
from indusense.contracts.silver import SilverTableContract
from indusense.db.models.silver import Quarantine
from indusense.silver.quarantine import QuarantinedRow
from indusense.silver.schema_builder import BATCH_ID, QUALITY_FLAGS, ROW_NUMBER, RUN_ID, SOURCE_HASH
from indusense.silver.transformers.base import SilverFrame

CHUNK_SIZE = 5_000
# Identifiant du verrou de publication SILVER (pg_advisory_xact_lock, entier 64 bits arbitraire)
PUBLISH_LOCK = 0x5111_7E12

_QUARANTINE = Quarantine.__table__


@dataclass(frozen=True)
class PublishedTable:
    table: str  # nom qualifié, ex. silver.telemetry
    rows: int
    content_hash: str  # SHA-256 du contenu publié, hors _run_id


# --- Conversion des valeurs ------------------------------------------------------------
def json_value(value: Any) -> Any:
    """Valeur pandas/numpy -> valeur JSON (quarantaine, empreinte). Absent -> None."""
    if value is None or value is pd.NA or value is pd.NaT:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (datetime, date)):  # pd.Timestamp compris
        return value.isoformat()
    if hasattr(value, "item"):  # scalaire numpy
        return json_value(value.item())
    return value


def to_json(value: Any) -> Any:
    """Structure (dict, liste) avec des valeurs pandas/numpy -> structure JSON."""
    if isinstance(value, Mapping):
        return {str(k): to_json(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [to_json(v) for v in value]
    return json_value(value)


def records(frame: SilverFrame, contract: SilverTableContract, run_id: uuid.UUID) -> list[dict[str, Any]]:
    """Lignes à insérer : traçabilité, indicateurs et colonnes du contrat, triées par clé primaire."""
    columns = [c.name for c in contract.columns]
    data = frame.data.loc[:, [BATCH_ID, SOURCE_HASH, ROW_NUMBER, *columns]].copy()
    data[QUALITY_FLAGS] = frame.flags.as_series(data.index)
    data = data.sort_values(contract.target.primary_key, kind="stable")
    rows = data.astype(object).where(data.notna(), None).to_dict("records")
    for row in rows:
        row[RUN_ID] = run_id
        row[BATCH_ID] = uuid.UUID(str(row[BATCH_ID]))  # lu en texte par pandas
    return rows


def content_hash(rows: Sequence[Mapping[str, Any]]) -> str:
    """Empreinte du contenu publié : indépendante de `_run_id`, sensible à toute valeur."""
    digest = hashlib.sha256()
    for row in rows:
        values = {k: json_value(v) for k, v in row.items() if k != RUN_ID}
        values[BATCH_ID] = str(row[BATCH_ID])
        digest.update(json.dumps(values, sort_keys=True, ensure_ascii=False, default=str).encode())
        digest.update(b"\n")
    return digest.hexdigest()


def quarantine_records(rows: Sequence[QuarantinedRow], run_id: uuid.UUID, tables: Mapping[str, str]) -> list[dict]:
    """Lignes de `silver.quarantine` ; `tables` : {table SILVER: nom qualifié}."""
    now = utc_now()
    return [
        {
            "run_id": run_id, "target_table": tables[r.table], "rule": r.rule, "rule_document": r.document,
            "reason": r.reason, "batch_id": uuid.UUID(r.batch_id), "source_hash": r.source_hash,
            "row_number": r.row_number, "record": to_json(r.record),
            "quarantined_at": now,
        }
        for r in rows
    ]


# --- Publication -----------------------------------------------------------------------
def _insert(connection: Connection, table: Table, rows: Sequence[dict[str, Any]]) -> None:
    for start in range(0, len(rows), CHUNK_SIZE):
        connection.execute(insert(table), rows[start:start + CHUNK_SIZE])


def publish(
    engine: Engine,
    run_id: uuid.UUID,
    frames: Mapping[str, SilverFrame],
    tables: Mapping[str, tuple[SilverTableContract, Table]],
) -> dict[str, PublishedTable]:
    """Remplace le contenu de chaque table `silver.<nom>` de `frames` ; une seule transaction."""
    prepared = {name: records(frame, tables[name][0], run_id) for name, frame in frames.items()}
    qualified = {name: tables[name][1].fullname for name in frames}
    quarantined = quarantine_records(
        [row for frame in frames.values() for row in frame.quarantined], run_id, qualified
    )
    with engine.begin() as connection:
        connection.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": PUBLISH_LOCK})
        for name, rows in prepared.items():
            table = tables[name][1]
            connection.execute(delete(table))
            _insert(connection, table, rows)
        _insert(connection, _QUARANTINE, quarantined)
    return {
        name: PublishedTable(table=qualified[name], rows=len(rows), content_hash=content_hash(rows))
        for name, rows in prepared.items()
    }

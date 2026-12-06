"""Construction des tables SILVER à partir des contrats (aucune colonne codée en dur).

Une table SILVER contient :
- des colonnes techniques de traçabilité, préfixées par '_' :
  `_run_id` (exécution SILVER, meta.silver_runs), `_batch_id`, `_source_hash`,
  `_row_number` (ligne BRONZE d'origine) et `_quality_flags` (indicateurs) ;
- les colonnes du contrat, avec leur type définitif et leur contrainte NOT NULL :
  contrairement à BRONZE, SILVER garantit ses types et sa clé primaire. Une ligne
  qui ne les respecte pas part en quarantaine avant la publication.

Aucune clé étrangère entre tables SILVER : l'intégrité référentielle est contrôlée
par les règles de qualité (`quality_rules.yml`), qui mettent en quarantaine ou
signalent selon la règle, au lieu de faire échouer toute la publication.

Les tables construites ici sont enregistrées dans `Base.metadata` : Alembic les
compare à la base pour générer les migrations.
"""

import re

from sqlalchemy import (
    CHAR,
    BigInteger,
    Boolean,
    Column,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    Numeric,
    PrimaryKeyConstraint,
    SmallInteger,
    String,
    Table,
    Text,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeEngine

from indusense.contracts.silver import SilverColumn, SilverTableContract, SilverUnits

RUNS_TABLE = "meta.silver_runs"
BATCH_TABLE = "meta.ingestion_batches"

# Colonnes techniques (préfixe '_' réservé, interdit dans les contrats)
RUN_ID = "_run_id"
BATCH_ID = "_batch_id"
SOURCE_HASH = "_source_hash"
ROW_NUMBER = "_row_number"
QUALITY_FLAGS = "_quality_flags"
TECHNICAL_COLUMNS = (RUN_ID, BATCH_ID, SOURCE_HASH, ROW_NUMBER, QUALITY_FLAGS)

_SIMPLE_TYPES: dict[str, TypeEngine] = {
    "TEXT": Text(),
    "SMALLINT": SmallInteger(),
    "INTEGER": Integer(),
    "BIGINT": BigInteger(),
    "DOUBLE PRECISION": Double(),
    "BOOLEAN": Boolean(),
    "DATE": Date(),
    "TIMESTAMPTZ": DateTime(timezone=True),
}
_SIZED_TYPE = re.compile(r"^(VARCHAR|CHAR|NUMERIC)\((\d+)(?:,(\d+))?\)$")


def sql_type(declared: str) -> TypeEngine:
    """Type SQLAlchemy d'un type SQL de contrat (liste fermée : SQL_TYPE_PATTERN)."""
    if declared in _SIMPLE_TYPES:
        return _SIMPLE_TYPES[declared]
    match = _SIZED_TYPE.match(declared)
    if match is None:
        raise ValueError(f"type SQL non pris en charge : {declared!r}")
    name, size, scale = match.groups()
    if name == "VARCHAR":
        return String(int(size))
    if name == "CHAR":
        return CHAR(int(size))
    return Numeric(int(size), int(scale))


def _technical_columns() -> list[Column]:
    return [
        Column(RUN_ID, Uuid, ForeignKey(f"{RUNS_TABLE}.run_id"), nullable=False,
               comment="Exécution SILVER ayant produit la ligne (meta.silver_runs)"),
        Column(BATCH_ID, Uuid, ForeignKey(f"{BATCH_TABLE}.batch_id"), nullable=False,
               comment="Lot BRONZE d'origine (meta.ingestion_batches)"),
        Column(SOURCE_HASH, CHAR(64), nullable=False, comment="SHA-256 du fichier source de la ligne BRONZE"),
        Column(ROW_NUMBER, Integer, nullable=False, comment="Numéro de la ligne BRONZE d'origine"),
        # none_as_null : une ligne sans indicateur a un vrai NULL SQL (comme _cast_errors en BRONZE)
        Column(QUALITY_FLAGS, JSONB(none_as_null=True), nullable=True,
               comment="Indicateurs de qualité {colonne ou _row: [codes]} ; NULL si aucun"),
    ]


def _comment(column: SilverColumn, units: SilverUnits) -> str:
    parts = []
    if column.unit:
        parts.append(f"unité {units.units[column.unit].symbol}")
    if column.transform:
        parts.append(f"{column.transform.code} {column.transform.method}")
    if column.sources:
        parts.append(f"BRONZE : {', '.join(column.sources)}")
    head = f" [{' ; '.join(parts)}]" if parts else ""
    return f"{column.description.strip()}{head}"


def build_table(contract: SilverTableContract, units: SilverUnits, metadata: MetaData) -> Table:
    """Déclare la table SILVER décrite par `contract` dans `metadata`."""
    name = contract.target.table
    columns = _technical_columns()
    columns += [
        Column(c.name, sql_type(c.type), nullable=c.nullable, comment=_comment(c, units))
        for c in contract.columns
    ]
    return Table(
        name,
        metadata,
        *columns,
        PrimaryKeyConstraint(*contract.target.primary_key, name=f"pk_{name}"),
        Index(f"ix_silver_{name}_run_id", RUN_ID),
        Index(f"ix_silver_{name}_lineage", SOURCE_HASH, ROW_NUMBER),
        schema=contract.target.schema_,
        comment=contract.description.strip(),
    )

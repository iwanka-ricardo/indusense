"""Construction des tables BRONZE à partir des contrats (aucune colonne codée en dur).

Pour chaque colonne du contrat (document §3.3) :
- `<nom>_raw` TEXT        : valeur source d'origine, jamais modifiée ;
- `<nom>`     typée       : conversion au mieux, NULL si vide ou non convertible.

Colonnes techniques (§3.4), clé primaire `(_source_hash, _row_number)` (§3.5).

Le type déclaré, l'unité et la description sont portés par les commentaires
SQL des colonnes (métadonnées du schéma), et non répétés sur chaque ligne.

Les tables construites ici sont enregistrées dans `Base.metadata` : Alembic les
compare à la base pour générer les migrations (seule source d'évolution du schéma).
"""

from sqlalchemy import (
    CHAR,
    Boolean,
    Column,
    Date,
    DateTime,
    Double,
    ForeignKey,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    Table,
    Text,
    Time,
    Uuid,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.types import TypeEngine

from indusense.contracts.bronze import BronzeContract, ColumnType
from indusense.contracts.bronze import Column as ContractColumn

# Type BRONZE de la colonne typée (le type définitif est confirmé en SILVER : `silver_type`)
SQL_TYPES: dict[ColumnType, type[TypeEngine] | TypeEngine] = {
    ColumnType.TEXT: Text,
    ColumnType.IDENTIFIER: Text,
    ColumnType.NUMBER: Double,
    ColumnType.DATE: Date,
    ColumnType.TIME: Time,
    ColumnType.TIMESTAMP: DateTime(timezone=False),
    ColumnType.TIMESTAMPTZ: DateTime(timezone=True),
    ColumnType.BOOLEAN: Boolean,
}

BATCH_TABLE = "meta.ingestion_batches"

# Noms des colonnes techniques (préfixe '_' réservé, interdit dans les contrats)
BATCH_ID = "_batch_id"
SOURCE_FILE = "_source_file"
SOURCE_HASH = "_source_hash"
ROW_NUMBER = "_row_number"
ROW_HASH = "_row_hash"
SOURCE_ENCODING = "_source_encoding"
INGESTED_AT = "_ingested_at"
CAST_ERRORS = "_cast_errors"
TECHNICAL_COLUMNS = (BATCH_ID, SOURCE_FILE, SOURCE_HASH, ROW_NUMBER, ROW_HASH, SOURCE_ENCODING, INGESTED_AT, CAST_ERRORS)


def _technical_columns() -> list[Column]:
    return [
        Column(BATCH_ID, Uuid, ForeignKey(f"{BATCH_TABLE}.batch_id"), nullable=False,
               comment="Lot d'ingestion (meta.ingestion_batches)"),
        Column(SOURCE_FILE, Text, nullable=False, comment="Fichier d'origine (chemin relatif)"),
        Column(SOURCE_HASH, CHAR(64), nullable=False, comment="SHA-256 du fichier source"),
        Column(ROW_NUMBER, Integer, nullable=False, comment="Numéro d'enregistrement dans la source (1 = premier)"),
        Column(ROW_HASH, CHAR(64), nullable=False, comment="SHA-256 des valeurs sources de la ligne"),
        Column(SOURCE_ENCODING, Text, nullable=False, comment="Encodage de lecture"),
        Column(INGESTED_AT, DateTime(timezone=True), nullable=False, comment="Horodatage de l'ingestion"),
        # none_as_null : None Python -> NULL SQL (par défaut SQLAlchemy écrirait le JSON `null`,
        # et `WHERE _cast_errors IS NOT NULL` renverrait toutes les lignes)
        Column(CAST_ERRORS, JSONB(none_as_null=True), nullable=True,
               comment="Erreurs de conversion {colonne: motif} ; NULL si aucune"),
    ]


def _comment(column: ContractColumn) -> str:
    parts = [f"type déclaré {column.type}"]
    if column.unit:
        parts.append(f"unité {column.unit}")
    if column.pii:
        parts.append("DONNÉE PERSONNELLE")
    head = ", ".join(parts)
    return f"{head}. {column.description}" if column.description else head


def _source_columns(column: ContractColumn) -> list[Column]:
    comment = _comment(column)
    return [
        Column(column.raw_name, Text, nullable=True,
               comment=f"Valeur source d'origine de '{column.source_name}' ({comment})"),
        Column(column.name, SQL_TYPES[column.type], nullable=True, comment=comment),
    ]


def build_table(contract: BronzeContract, metadata: MetaData) -> Table:
    """Déclare la table BRONZE décrite par `contract` dans `metadata`."""
    table_name = contract.target.table
    columns = _technical_columns()
    for column in contract.columns:
        columns.extend(_source_columns(column))

    return Table(
        table_name,
        metadata,
        *columns,
        PrimaryKeyConstraint(SOURCE_HASH, ROW_NUMBER, name=f"pk_{table_name}"),
        Index(f"ix_{table_name}_row_hash", ROW_HASH),
        Index(f"ix_{table_name}_batch_id", BATCH_ID),
        schema=contract.target.schema_,
        comment=contract.description,
    )

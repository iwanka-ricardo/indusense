"""Tables techniques du schéma `meta` : traçabilité des exécutions.

`meta.ingestion_batches` : un enregistrement par lot d'ingestion BRONZE
(= une source lors d'une exécution). Les lignes `bronze.*` y sont reliées
par `_batch_id`. Rejouer une source crée un nouveau lot (trace de l'exécution)
mais aucune nouvelle ligne de données (idempotence, `rows_inserted = 0`).
"""

import uuid
from datetime import datetime
from enum import StrEnum
from typing import Any

from sqlalchemy import CHAR, BigInteger, DateTime, Integer, String, Text, Uuid
from sqlalchemy import Enum as SAEnum
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from indusense.db.base import Base


class BatchStatus(StrEnum):
    RUNNING = "RUNNING"
    SUCCESS = "SUCCESS"
    FAILED = "FAILED"


class IngestionBatch(Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = {"schema": "meta", "comment": "Lots d'ingestion BRONZE (une source par exécution)"}

    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, index=True, comment="Exécution regroupant plusieurs lots")
    target_table: Mapped[str] = mapped_column(String(128), index=True, comment="Table cible, ex. bronze.telemetry")

    # Source
    source_file: Mapped[str] = mapped_column(Text, comment="Chemin relatif à la racine du projet")
    source_hash: Mapped[str] = mapped_column(CHAR(64), index=True, comment="SHA-256 des octets du fichier")
    source_size_bytes: Mapped[int] = mapped_column(BigInteger)
    source_encoding: Mapped[str] = mapped_column(String(32), comment="Encodage effectif de lecture")

    # Versions (reproductibilité)
    contract_file: Mapped[str] = mapped_column(Text)
    contract_version: Mapped[str] = mapped_column(String(32))
    contract_hash: Mapped[str] = mapped_column(CHAR(64), comment="SHA-256 du fichier de contrat")
    code_version: Mapped[str] = mapped_column(String(64), comment="Version du paquet + commit Git")
    serialization_scheme: Mapped[str] = mapped_column(String(32), comment="Convention des _row_hash")

    # Déroulement
    status: Mapped[BatchStatus] = mapped_column(
        # VARCHAR + contrôle des valeurs : ajouter un statut ne nécessite pas d'ALTER TYPE
        SAEnum(BatchStatus, name="batch_status", native_enum=False, create_constraint=True, length=16)
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Volumes
    rows_read: Mapped[int | None] = mapped_column(Integer)
    rows_inserted: Mapped[int | None] = mapped_column(Integer, comment="Nouvelles lignes chargées")
    rows_skipped: Mapped[int | None] = mapped_column(
        Integer, comment="Lignes déjà présentes (même fichier, même numéro) : idempotence"
    )
    cast_error_rows: Mapped[int | None] = mapped_column(Integer, comment="Lignes avec au moins une erreur de conversion")
    cast_error_cells: Mapped[int | None] = mapped_column(Integer)

    error_message: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, comment="Profil et informations complémentaires")


class SilverRun(Base):
    """Une exécution SILVER : recalcul complet de toutes les tables `silver.*`.

    Les tables SILVER dépendent les unes des autres (in_maintenance lit la
    maintenance, les clés étrangères lisent le référentiel machine) : une
    exécution les produit toutes, à partir d'une version BRONZE par source.
    """

    __tablename__ = "silver_runs"
    __table_args__ = {"schema": "meta", "comment": "Exécutions SILVER (recalcul complet des tables silver.*)"}

    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True)
    status: Mapped[BatchStatus] = mapped_column(
        SAEnum(BatchStatus, name="silver_run_status", native_enum=False, create_constraint=True, length=16)
    )
    started_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))

    # Versions (reproductibilité)
    code_version: Mapped[str] = mapped_column(String(64), comment="Version du paquet + commit Git")
    config_hash: Mapped[str] = mapped_column(
        CHAR(64), comment="SHA-256 de l'ensemble des documents config/silver/*.yml"
    )
    config_versions: Mapped[dict[str, Any]] = mapped_column(
        JSONB, comment="Version de chaque document SILVER {fichier: version}"
    )
    sources: Mapped[dict[str, Any] | None] = mapped_column(
        JSONB, comment="Version BRONZE lue par table {table: {batch_id, source_hash}}"
    )

    # Volumes (totaux ; détail par table et par règle dans `details`)
    rows_read: Mapped[int | None] = mapped_column(Integer, comment="Lignes BRONZE lues")
    rows_written: Mapped[int | None] = mapped_column(Integer, comment="Lignes publiées dans silver.*")
    rows_quarantined: Mapped[int | None] = mapped_column(Integer, comment="Lignes placées en quarantaine")

    error_message: Mapped[str | None] = mapped_column(Text)
    details: Mapped[dict[str, Any] | None] = mapped_column(JSONB, comment="Volumes par table et par règle")

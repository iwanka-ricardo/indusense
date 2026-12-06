"""Tables du schéma `silver`.

- `silver.<table>` : générées depuis les contrats `config/silver/*.yml`
  (kind SILVER_TABLE) par `indusense.silver.schema_builder`, comme BRONZE ;
- `silver.quarantine` : lignes écartées par une règle, conservées avec le motif.
"""

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import CHAR, BigInteger, DateTime, ForeignKey, Index, Integer, String, Table, Text, Uuid
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from indusense.contracts.silver import SilverConfig, SilverTableContract, load_silver_contracts
from indusense.db.base import Base
from indusense.settings import get_settings
from indusense.silver.schema_builder import build_table


class Quarantine(Base):
    """Ligne retirée de SILVER par une règle (QUARANTINE), avec sa trace complète.

    `record` contient les valeurs de la ligne au moment de la mise en quarantaine,
    après pseudonymisation : aucune donnée personnelle en clair (ADR 005 règle 9).
    """

    __tablename__ = "quarantine"
    __table_args__ = (
        Index("ix_quarantine_run_table", "run_id", "target_table"),
        {"schema": "silver", "comment": "Lignes écartées de SILVER : règle, motif, ligne BRONZE d'origine"},
    )

    quarantine_id: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=True)
    run_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("meta.silver_runs.run_id"))
    target_table: Mapped[str] = mapped_column(String(128), comment="Table SILVER visée, ex. silver.telemetry")
    rule: Mapped[str] = mapped_column(String(128), comment="Règle appliquée (identifiant ou code du transformer)")
    rule_document: Mapped[str] = mapped_column(String(64), comment="Document de règles et version, ex. deduplication@1.0.0")
    reason: Mapped[str] = mapped_column(Text, comment="Motif lisible")

    # Ligne BRONZE d'origine
    batch_id: Mapped[uuid.UUID] = mapped_column(Uuid, ForeignKey("meta.ingestion_batches.batch_id"))
    source_hash: Mapped[str] = mapped_column(CHAR(64))
    row_number: Mapped[int] = mapped_column(Integer)

    record: Mapped[dict[str, Any]] = mapped_column(JSONB, comment="Valeurs de la ligne (pseudonymisées)")
    quarantined_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))


def _register() -> tuple[SilverConfig, dict[str, tuple[SilverTableContract, Table]]]:
    settings = get_settings()
    config = load_silver_contracts(
        settings.project_dir / settings.silver_contracts_dir, settings.project_dir / settings.contracts_dir
    )
    tables = {
        name: (contract, build_table(contract, config.units, Base.metadata))
        for name, contract in sorted(config.tables.items())
    }
    return config, tables


# Configuration SILVER complète et {nom de table: (contrat, table SQLAlchemy)}
SILVER_CONFIG, SILVER_TABLES = _register()

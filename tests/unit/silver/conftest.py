"""Outils communs : contexte réel (contrats du projet) et frames construits à la main."""

import pandas as pd

import indusense.silver.transformers  # noqa: F401  (enregistre les méthodes de colonne)
from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.silver import SILVER_CONFIG
from indusense.silver.transformers.base import SilverFrame, TransformContext


def context(table: str, **contract_changes) -> TransformContext:
    contract = SILVER_CONFIG.tables[table]
    if contract_changes:
        contract = contract.model_copy(update=contract_changes)
    bronze, _ = BRONZE_TABLES[contract.source.bronze_table]
    return TransformContext(config=SILVER_CONFIG, contract=contract, bronze=bronze)


def frame(table: str, **columns) -> SilverFrame:
    """Frame BRONZE minimal : traçabilité générée + colonnes données."""
    size = len(next(iter(columns.values())))
    source = pd.DataFrame({
        "_batch_id": ["00000000-0000-0000-0000-000000000001"] * size,
        "_source_hash": ["a" * 64] * size,
        "_row_number": pd.array(range(1, size + 1), dtype="Int64"),
        **columns,
    })
    return SilverFrame.from_bronze(table, source)

"""Lignes retirées d'une table SILVER par une règle (action QUARANTINE).

Une ligne en quarantaine garde sa trace complète : règle et document qui l'ont
écartée, motif lisible, ligne BRONZE d'origine et valeurs SILVER déjà calculées.

Aucune donnée personnelle en clair : `record` est pris dans les colonnes SILVER
(`SilverFrame.data`), jamais dans les colonnes BRONZE (`SilverFrame.source`). Le
badge n'existe en SILVER que sous forme pseudonymisée (`operator_key`).
"""

from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class QuarantinedRow:
    table: str  # table SILVER visée
    rule: str  # identifiant de la règle ou méthode (ex. type_conversion, deduplication)
    document: str  # document de règles et version (ex. deduplication@1.0.0)
    reason: str
    batch_id: str
    source_hash: str
    row_number: int
    record: dict[str, Any]

"""Conversion des valeurs brutes en colonnes typées BRONZE, sans perte (document §3.3, §3.6).

| Situation  | `_raw`     | typée           | `_cast_errors`     |
|------------|------------|-----------------|--------------------|
| correcte   | conservée  | valeur convertie| -                  |
| vide       | conservée  | NULL            | - (pas une erreur) |
| incorrecte | conservée  | NULL            | {colonne: motif}   |

Les règles de conversion sont celles de `indusense.common.types`, partagées
avec le profilage : le profil annonce exactement les erreurs rencontrées ici.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any

from indusense.common.types import CastError, parse
from indusense.contracts.bronze import Column


@dataclass(frozen=True, slots=True)
class CastResult:
    typed: dict[str, Any]
    errors: dict[str, str] | None  # None plutôt que {} : `WHERE _cast_errors IS NOT NULL`


def cast_values(columns: Sequence[Column], values: Sequence[str | None]) -> CastResult:
    """Convertit `values` (dans l'ordre de `columns`) selon le type déclaré de chaque colonne."""
    if len(columns) != len(values):
        raise ValueError(f"{len(values)} valeurs pour {len(columns)} colonnes")
    typed: dict[str, Any] = {}
    errors: dict[str, str] = {}
    for column, raw in zip(columns, values, strict=True):
        try:
            typed[column.name] = parse(raw, column.type)
        except CastError as exc:
            typed[column.name] = None
            errors[column.name] = str(exc)
    return CastResult(typed, errors or None)

"""Inférence du type potentiel d'une colonne à partir de ses valeurs brutes.

Le type proposé est le plus spécifique que respectent TOUTES les valeurs non
manquantes, selon les règles strictes de `indusense.common.types`. C'est une
proposition technique (document §3.3), comparée ensuite au type déclaré dans
le contrat : en cas d'écart, c'est le contrat (donc le métier) qui fait foi.

Ordre de spécificité : BOOLEAN, NUMBER, DATE, TIME, TIMESTAMPTZ, TIMESTAMP,
IDENTIFIER, TEXT. Conséquences assumées :
- une colonne ne contenant que 0 et 1 est proposée BOOLEAN ;
- un identifiant purement numérique (1, 2, 3) est proposé NUMBER ;
- IDENTIFIER est proposé pour des codes sans espace mêlant lettres et chiffres
  (MACH-01, OP1002), TEXT pour tout le reste.
"""

import re
from collections.abc import Iterable

from indusense.common.types import is_missing, is_valid
from indusense.contracts.bronze import ColumnType

INFERENCE_ORDER = (
    ColumnType.BOOLEAN,
    ColumnType.NUMBER,
    ColumnType.DATE,
    ColumnType.TIME,
    ColumnType.TIMESTAMPTZ,
    ColumnType.TIMESTAMP,
    ColumnType.IDENTIFIER,
)
_IDENTIFIER_LIKE = re.compile(r"^(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9][A-Za-z0-9_\-.]*$")


def looks_like_identifier(raw: str) -> bool:
    return bool(_IDENTIFIER_LIKE.match(raw))


def _matches(raw: str, column_type: ColumnType) -> bool:
    if column_type is ColumnType.IDENTIFIER:
        return looks_like_identifier(raw)
    return is_valid(raw, column_type)


def infer_type(values: Iterable[str | None]) -> ColumnType | None:
    """Type le plus spécifique compatible avec toutes les valeurs ; None si aucune valeur."""
    present = {v for v in values if not is_missing(v)}
    if not present:
        return None
    for column_type in INFERENCE_ORDER:
        if all(_matches(v, column_type) for v in present):
            return column_type
    return ColumnType.TEXT

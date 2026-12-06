"""Registre des méthodes de colonne (STD, MERGE, NORM, ENC, ANO, DERIVE).

Un contrat SILVER désigne une méthode par son nom versionné (`to_utc_v1`) ; le
code la déclare avec le décorateur `column_method`. Une méthode reçoit le frame,
la colonne du contrat et le contexte, et renvoie les valeurs de la colonne
(une `pd.Series` alignée sur `frame.data`), éventuellement avec les lignes à
mettre en quarantaine (`ColumnOutput`).

Changer le comportement d'une méthode = nouveau nom (`_v2`) : les exécutions
passées restent explicables.
"""

from collections.abc import Callable
from dataclasses import dataclass
from typing import TYPE_CHECKING

import pandas as pd

from indusense.contracts.silver import SilverConfig, SilverColumn, TransformCode

if TYPE_CHECKING:
    from indusense.silver.transformers.base import SilverFrame, TransformContext


@dataclass(frozen=True)
class ColumnOutput:
    values: pd.Series
    rejected: pd.Series | None = None  # masque des lignes à mettre en quarantaine
    reason: str | None = None


type ColumnMethod = Callable[["SilverFrame", SilverColumn, "TransformContext"], pd.Series | ColumnOutput]

_METHODS: dict[str, tuple[TransformCode, ColumnMethod]] = {}


def column_method(name: str, code: TransformCode) -> Callable[[ColumnMethod], ColumnMethod]:
    def register(function: ColumnMethod) -> ColumnMethod:
        if name in _METHODS:
            raise ValueError(f"méthode déjà enregistrée : {name}")
        _METHODS[name] = (code, function)
        return function

    return register


def get_method(name: str, code: TransformCode) -> ColumnMethod:
    if name not in _METHODS:
        raise KeyError(f"méthode {name} non implémentée")
    registered, function = _METHODS[name]
    if registered is not code:
        raise ValueError(f"méthode {name} enregistrée pour {registered}, utilisée en {code}")
    return function


def registered() -> dict[str, TransformCode]:
    return {name: code for name, (code, _) in _METHODS.items()}


def missing_methods(config: SilverConfig) -> set[str]:
    """Méthodes citées par les contrats mais non implémentées."""
    used = {c.transform.method for t in config.tables.values() for c in t.columns if c.transform}
    return used - _METHODS.keys()

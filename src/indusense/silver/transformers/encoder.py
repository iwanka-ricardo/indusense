"""Encodage des variables catégorielles (code ENC).

`map_v1` : correspondance libellé source -> code stable (`params.mapping`).
  Comparaison exacte après suppression des espaces autour. Une valeur absente de
  la table de correspondance est **conservée telle quelle** : les règles de
  qualité (ALLOWED_VALUES) la signalent ou la mettent en quarantaine avec sa
  vraie valeur dans le motif, au lieu de la remplacer silencieusement par NULL.

`ordinal_v1` : rang 1, 2, 3… selon `params.order` (ex. LOW = 1, MEDIUM = 2,
  HIGH = 3). Une valeur hors échelle n'a pas de rang (absent) ; la règle
  ALLOWED_VALUES sur le libellé la met en quarantaine.

L'encodage destiné aux modèles (one-hot…) relève de GOLD.
"""

import pandas as pd

from indusense.contracts.silver import SilverColumn, TransformCode
from indusense.silver.registry import column_method
from indusense.silver.transformers.base import SilverFrame, TransformContext


def _params(column: SilverColumn, expected: str) -> object:
    params = column.transform.params if column.transform else {}
    if set(params) != {expected}:
        raise ValueError(f"{column.name} : params attendus {{{expected}}}, reçus {sorted(params)}")
    return params[expected]


@column_method("map_v1", TransformCode.ENC)
def map_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    mapping = _params(column, "mapping")
    if not isinstance(mapping, dict) or not mapping:
        raise ValueError(f"{column.name} : params.mapping doit être un dictionnaire non vide")
    values = frame.source[column.sources[0]].astype("string").str.strip()
    return values.map(lambda v: mapping.get(v, v), na_action="ignore").astype("string")


@column_method("ordinal_v1", TransformCode.ENC)
def ordinal_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    order = _params(column, "order")
    if not isinstance(order, list) or len(set(order)) != len(order) or not order:
        raise ValueError(f"{column.name} : params.order doit être une liste de valeurs distinctes")
    ranks = {value: rank for rank, value in enumerate(order, start=1)}
    values = frame.source[column.sources[0]].astype("string").str.strip()
    return values.map(ranks.get, na_action="ignore").astype("Int64")

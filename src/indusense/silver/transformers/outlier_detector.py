"""Valeurs atypiques (code OUT, `outliers.yml`) : signalement seulement.

Règle validée (ADR 005 règle 8) : une valeur extrême peut annoncer une panne,
ce que le projet cherche à prédire. Elle n'est **jamais supprimée ni modifiée** ;
elle reçoit un indicateur dans `_quality_flags`.

`robust_zscore_mad_v1`, par groupe `partition_by` (machine) et par colonne :
    z = 0,6745 × (x − médiane) / MAD,   MAD = médiane(|x − médiane|)
|z| > `threshold` (3,5, Iglewicz et Hoaglin) -> indicateur `OUTLIER`.
Médiane et MAD ne sont pas déformées par les valeurs extrêmes elles-mêmes,
contrairement à la moyenne et à l'écart-type. Si MAD = 0 (plus de la moitié
des valeurs identiques), l'écart absolu moyen × 1,2533 la remplace ; s'il est
nul aussi, toutes les valeurs sont égales : aucune n'est atypique.
Les valeurs absentes sont ignorées (l'imputation intervient après).

`bounds` : bornes physiquement certaines (ex. vitesse >= 0) -> `OUT_OF_BOUNDS`.
"""

import pandas as pd

from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer

OUTLIER = "OUTLIER"
OUT_OF_BOUNDS = "OUT_OF_BOUNDS"
_CONSISTENCY = 0.6745  # rend la MAD comparable à un écart-type pour une loi normale
_MEAN_AD = 1.2533  # idem pour l'écart absolu moyen (sqrt(pi / 2))


def robust_zscore(values: pd.Series) -> pd.Series:
    """Score robuste d'un groupe ; absent pour une valeur absente ou un groupe constant."""
    x = values.astype("Float64")
    median = x.median()
    deviation = (x - median).abs()
    mad = deviation.median()
    if pd.notna(mad) and mad > 0:
        return _CONSISTENCY * (x - median) / mad
    mean_ad = deviation.mean()
    if pd.notna(mean_ad) and mean_ad > 0:
        return (x - median) / (_MEAN_AD * mean_ad)
    return pd.Series(pd.NA, index=x.index, dtype="Float64")


class OutlierDetector(Transformer):
    name = "outlier_detector"

    def __init__(self) -> None:
        # {table: {colonne: {"OUTLIER": n, "OUT_OF_BOUNDS": n}}}, pour le rapport
        self.stats: dict[str, dict[str, dict[str, int]]] = {}

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        rule = next((r for r in context.config.outliers.rules if r.table == frame.table), None)
        if rule is None:
            return
        stats: dict[str, dict[str, int]] = {}
        self.stats[frame.table] = stats
        data = frame.data
        for column in rule.columns:
            if rule.partition_by:
                scores = data.groupby(rule.partition_by, sort=False, dropna=False)[column].transform(robust_zscore)
            else:
                scores = robust_zscore(data[column])
            mask = (scores.abs() > rule.threshold).fillna(False).astype(bool)
            stats.setdefault(column, {})[OUTLIER] = frame.flags.add_mask(mask, column, OUTLIER)
        for column, bounds in rule.bounds.items():
            values = data[column]
            low = (values < bounds.min) if bounds.min is not None else pd.Series(False, index=data.index)
            high = (values > bounds.max) if bounds.max is not None else pd.Series(False, index=data.index)
            mask = (low.fillna(False) | high.fillna(False)).astype(bool)
            stats.setdefault(column, {})[OUT_OF_BOUNDS] = frame.flags.add_mask(mask, column, OUT_OF_BOUNDS)

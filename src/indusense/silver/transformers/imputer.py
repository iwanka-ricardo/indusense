"""Imputation des mesures manquantes courtes (code IMP, `imputation.yml`).

Règle validée (ADR 005 règle 7, ADR 003) — méthode `linear_time_v1`, par groupe
`partition_by` (machine), dans l'ordre de `order_by` (heure), colonne par colonne :

une série de valeurs manquantes est comblée par interpolation linéaire dans le
temps entre la dernière valeur connue avant (t0, v0) et la première après (t1, v1) :
    v(t) = v0 + (v1 − v0) × (t − t0) / (t1 − t0)
si et seulement si :
- `too_long`      : la série compte au plus `max_gap_hours` valeurs, et
  t1 − t0 <= max_gap_hours + 1 heures ;
- `edge`          : v0 et v1 existent sur la même machine (pas d'extrapolation) ;
- `maintenance`   : aucune ligne de t0 à t1 inclus n'a `barrier` vrai (jamais
  d'interpolation à travers un arrêt machine) ;
- `outlier_bound` : ni v0 ni v1 ne porte l'indicateur OUTLIER (ne pas interpoler
  depuis une valeur anormale ; d'où l'imputation après la détection des aberrants).

Valeur comblée : indicateur `IMPUTED`. Valeur laissée absente : `SENSOR_GAP`
(l'absence reste un signal exploitable en GOLD) ; le motif est compté dans les
statistiques. Aucune valeur présente n'est modifiée.
"""

import numpy as np
import pandas as pd

from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer
from indusense.silver.transformers.outlier_detector import OUTLIER

IMPUTED = "IMPUTED"
SENSOR_GAP = "SENSOR_GAP"
REASONS = ("edge", "too_long", "maintenance", "outlier_bound")  # ordre de priorité du motif


def _flagged(frame: SilverFrame, labels: pd.Index, column: str, code: str) -> np.ndarray:
    return np.array([code in ((frame.flags.get(label) or {}).get(column) or []) for label in labels], dtype=bool)


class Imputer(Transformer):
    name = "imputer"

    def __init__(self) -> None:
        # {table: {colonne: {"missing": n, "imputed": n, "edge": n, ...}}}, pour le rapport
        self.stats: dict[str, dict[str, dict[str, int]]] = {}

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        rule = next((r for r in context.config.imputation.rules if r.table == frame.table), None)
        if rule is None:
            return
        self.stats[frame.table] = {}
        data = frame.data.sort_values([*rule.partition_by, rule.order_by])
        labels = data.index
        n = len(data)
        position = pd.Series(np.arange(n), index=labels, dtype="float64")
        group = data.groupby(rule.partition_by, sort=False, dropna=False).ngroup()
        times = data[rule.order_by]
        if getattr(times.dt, "tz", None) is not None:  # datetime64 numpy (UTC), pas des objets Python
            times = times.dt.tz_convert("UTC").dt.tz_localize(None)
        clock = times.to_numpy(dtype="datetime64[us]")
        if rule.barrier:
            barrier = data[rule.barrier].fillna(False).to_numpy(dtype=bool)
            # nombre cumulé de lignes « barrière » par machine
            cumulative = pd.Series(barrier.astype(int), index=labels).groupby(group).cumsum().to_numpy()
        max_span = pd.Timedelta(hours=rule.max_gap_hours + 1)

        for column in rule.columns:
            values = data[column].astype("Float64")
            missing = values.isna().to_numpy()
            stats = {"missing": int(missing.sum()), "imputed": 0, **dict.fromkeys(REASONS, 0)}
            self.stats[frame.table][column] = stats
            if not missing.any():
                continue

            known = pd.Series(~missing, index=labels)
            # série de valeurs manquantes : rupture à chaque changement d'état ou de machine
            run = ((known != known.shift()) | (group != group.shift())).cumsum()
            run_length = run.map(run.value_counts()).to_numpy()
            prev_pos = position.where(known).groupby(group).ffill().to_numpy()
            next_pos = position.where(known).groupby(group).bfill().to_numpy()
            edge = missing & (np.isnan(prev_pos) | np.isnan(next_pos))
            p = np.nan_to_num(prev_pos).astype(int)
            q = np.nan_to_num(next_pos).astype(int)
            t, t0, t1 = clock, clock[p], clock[q]
            too_long = missing & ~edge & ((run_length > rule.max_gap_hours) | ((t1 - t0) > max_span.to_timedelta64()))
            blocked = np.zeros(n, dtype=bool)
            if rule.barrier:
                blocked = missing & ~edge & ((cumulative[q] - cumulative[p] + barrier[p]) > 0)
            outlier = _flagged(frame, labels, column, OUTLIER)
            outlier_bound = missing & ~edge & (outlier[p] | outlier[q])

            reason = np.select(
                [edge, too_long, blocked, outlier_bound], list(REASONS), default="",
            )
            eligible = missing & (reason == "")
            for name in REASONS:
                stats[name] = int((reason == name).sum())

            v = values.to_numpy(dtype="float64", na_value=np.nan)
            ratio = (t - t0) / np.where(eligible, t1 - t0, np.timedelta64(1, "h"))
            filled = v[p] + (v[q] - v[p]) * ratio.astype("float64")
            result = values.copy()
            result[eligible] = filled[eligible]
            frame.data.loc[labels, column] = result
            stats["imputed"] = int(eligible.sum())
            frame.flags.add(labels[eligible], column, IMPUTED)
            frame.flags.add(labels[missing & ~eligible], column, SENSOR_GAP)

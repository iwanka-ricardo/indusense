"""Dédoublonnage des clés présentes plusieurs fois (code DEL, `deduplication.yml`).

Règle validée (ADR 005 règle 4, ADR 002) : pour une même clé,
- si les écarts restent dans les tolérances (`tolerances`, par colonne) : la
  **première ligne** (plus petit `_row_number`, traçable à une seule ligne BRONZE)
  est conservée avec l'indicateur `DUPLICATE_KEY` ; les autres sont écartées et
  tracées dans la quarantaine (`duplicate_removed`, avec la ligne conservée) ;
- si une tolérance est dépassée : **tout le groupe** est mis en quarantaine
  (`duplicate_conflict`), avec l'écart mesuré. Aucune valeur n'est choisie.

Écart d'une colonne = max - min des valeurs présentes du groupe. Une valeur
absente dans une ligne et présente dans une autre n'est pas un écart : la
première ligne est conservée telle quelle (comptée dans `kept_with_missing`).
Une ligne dont la clé est incomplète n'est pas dédoublonnée (NOT NULL contrôlé
par la validation).
"""

import pandas as pd

from indusense.bronze.schema_builder import ROW_NUMBER
from indusense.silver.quality_flags import ROW
from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer

FLAG = "DUPLICATE_KEY"
REMOVED = "duplicate_removed"
CONFLICT = "duplicate_conflict"
_EPSILON = 1e-9  # écart égal à la tolérance : toléré malgré l'arrondi flottant


def spread(values: pd.Series) -> float:
    """Écart max - min des valeurs présentes (0 si moins de deux valeurs)."""
    present = values.dropna()
    return float(present.max() - present.min()) if len(present) > 1 else 0.0


class Deduplicator(Transformer):
    name = "deduplicator"

    def __init__(self) -> None:
        self.stats: dict[str, dict[str, int]] = {}  # par table, pour le rapport SILVER

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        document = context.config.deduplication
        rule = next((r for r in document.rules if r.table == frame.table), None)
        if rule is None:
            return
        reference = f"deduplication@{document.version}"
        data = frame.data
        duplicated = data.duplicated(rule.key, keep=False) & data[rule.key].notna().all(axis=1)
        stats = {"groups": 0, "rows_removed": 0, "groups_quarantined": 0, "rows_quarantined": 0, "kept_with_missing": 0}
        self.stats[frame.table] = stats
        if not duplicated.any():
            return

        removed = pd.Series(False, index=data.index)
        conflict = pd.Series(False, index=data.index)
        reasons = pd.Series("", index=data.index, dtype=object)
        kept: list = []
        for key, group in data.loc[duplicated].groupby(rule.key, sort=False):
            group = group.sort_values(ROW_NUMBER)
            stats["groups"] += 1
            exceeded = [
                f"{column} {gap:g} > {tolerance:g}"
                for column, tolerance in rule.tolerances.items()
                if (gap := spread(group[column])) > tolerance + _EPSILON
            ]
            values = key if isinstance(key, tuple) else (key,)
            label = "clé " + ", ".join(f"{k}={v}" for k, v in zip(rule.key, values, strict=True))
            if exceeded:
                stats["groups_quarantined"] += 1
                conflict[group.index] = True
                reasons[group.index] = f"{label} : écart hors tolérance ({', '.join(exceeded)})"
                continue
            first, others = group.index[0], group.index[1:]
            kept.append(first)
            if group.loc[first, list(rule.tolerances)].isna().any() and group[list(rule.tolerances)].notna().any().any():
                stats["kept_with_missing"] += 1
            removed[others] = True
            reasons[others] = f"{label} : doublon de la ligne BRONZE {int(group.loc[first, ROW_NUMBER])} (conservée)"

        frame.flags.add(kept, ROW, FLAG)
        stats["rows_removed"] = frame.quarantine(removed, REMOVED, reference, reasons)
        stats["rows_quarantined"] = frame.quarantine(conflict, CONFLICT, reference, reasons)

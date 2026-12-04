"""Fusion de colonnes (code MERGE).

`merge_local_datetime_v1` : date + heure saisies en heure locale -> horodatage UTC
(ADR 005 règle 1). Sources attendues, dans cet ordre : une date, une heure.

- l'heure locale est celle de `source.timezone` du contrat (Europe/Paris pour
  les incidents : les équipes sont calées sur 6 h, 14 h et 22 h locales) ;
- date ou heure absente : horodatage absent (la contrainte NOT NULL du contrat
  est contrôlée par la validation, qui met la ligne en quarantaine) ;
- date ou heure présente mais illisible, heure locale ambiguë (passage à l'heure
  d'hiver) ou inexistante (passage à l'heure d'été) : quarantaine, aucune
  hypothèse sur le décalage.
"""

import pandas as pd

from indusense.contracts.silver import SilverColumn, TransformCode
from indusense.silver.registry import ColumnOutput, column_method
from indusense.silver.transformers.base import SilverFrame, TransformContext
from indusense.silver.transformers.type_converter import localize_to_utc


def _as_text(values: pd.Series) -> pd.Series:
    """Texte ISO quel que soit le type lu (date/heure Python ou chaîne)."""
    return values.astype("string").str.strip()


@column_method("merge_local_datetime_v1", TransformCode.MERGE)
def merge_local_datetime_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> ColumnOutput:
    if len(column.sources) != 2:
        raise ValueError(f"{column.name} : merge_local_datetime_v1 attend [date, heure]")
    timezone = context.contract.source.timezone
    if timezone is None:  # garanti par le contrat (heure sans fuseau)
        raise ValueError(f"{column.name} : source.timezone requis")
    day, time = (_as_text(frame.source[name]) for name in column.sources)
    complete = day.notna() & time.notna()
    local = pd.to_datetime((day + " " + time).where(complete), errors="coerce", format="ISO8601")
    unreadable = complete & local.isna()
    values, invalid = localize_to_utc(local, timezone)
    rejected = unreadable | invalid
    return ColumnOutput(
        values, rejected,
        f"date + heure illisible, ou heure locale ambiguë ou inexistante dans {timezone} (changement d'heure)",
    )

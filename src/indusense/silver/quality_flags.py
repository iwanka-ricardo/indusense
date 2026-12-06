"""Indicateurs de qualité d'une table SILVER en cours de calcul.

Une ligne conservée malgré un problème reçoit un indicateur, rangé par colonne :
`{"temperature_c": ["IMPUTED"], "_row": ["DUPLICATE_KEY"]}` (`_row` : la ligne
entière). Le dictionnaire est publié dans la colonne `_quality_flags` ; une ligne
sans indicateur y a un vrai NULL SQL.

Codes : ceux des transformers (DUPLICATE_KEY, IMPUTED, SENSOR_GAP, OUTLIER,
OUT_OF_BOUNDS) en majuscules, ou l'identifiant d'une règle de qualité
(`production_during_maintenance`…) en minuscules.
"""

from collections import Counter
from collections.abc import Hashable, Iterable

import pandas as pd

ROW = "_row"  # indicateur portant sur la ligne entière


class QualityFlags:
    def __init__(self) -> None:
        self._flags: dict[Hashable, dict[str, list[str]]] = {}

    def add(self, labels: Iterable[Hashable], column: str, code: str) -> None:
        """Ajoute `code` sur `column` pour chaque ligne (étiquette d'index) de `labels`."""
        for label in labels:
            codes = self._flags.setdefault(label, {}).setdefault(column, [])
            if code not in codes:
                codes.append(code)

    def add_mask(self, mask: pd.Series, column: str, code: str) -> int:
        """Ajoute `code` aux lignes où `mask` est vrai (NA = faux) ; renvoie le nombre de lignes."""
        labels = mask.index[mask.fillna(False).astype(bool)]
        self.add(labels, column, code)
        return len(labels)

    def drop(self, labels: Iterable[Hashable]) -> None:
        """Oublie les lignes retirées de la table (quarantaine)."""
        for label in labels:
            self._flags.pop(label, None)

    def get(self, label: Hashable) -> dict[str, list[str]] | None:
        return self._flags.get(label)

    def as_series(self, index: pd.Index) -> pd.Series:
        """Colonne `_quality_flags` alignée sur `index` (None si aucun indicateur)."""
        return pd.Series([self._flags.get(label) for label in index], index=index, dtype=object)

    def counts(self) -> dict[str, int]:
        """Nombre de lignes portant chaque code (rapport SILVER)."""
        counter: Counter[str] = Counter()
        for columns in self._flags.values():
            counter.update({code for codes in columns.values() for code in codes})
        return dict(sorted(counter.items()))

    def counts_by_column(self) -> dict[str, dict[str, int]]:
        """Nombre de lignes par colonne (ou `_row`) et par code (rapport SILVER)."""
        counts: dict[str, Counter[str]] = {}
        for columns in self._flags.values():
            for column, codes in columns.items():
                counts.setdefault(column, Counter()).update(codes)
        return {column: dict(sorted(c.items())) for column, c in sorted(counts.items())}

    def __len__(self) -> int:
        return len(self._flags)

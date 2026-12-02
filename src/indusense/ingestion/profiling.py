"""Profilage d'une source : structure, valeurs manquantes, types et doublons potentiels.

Générique : le profileur reçoit des noms de colonnes, des types déclarés et une
clé naturelle ; il ne connaît aucune source métier. Il observe et compte, il ne
modifie ni ne supprime rien (document §3.1, §3.4, §3.5).

Calcul en un seul passage ; la mémoire dépend du nombre de valeurs distinctes
par colonne et du nombre de clés, pas du nombre de lignes lues deux fois.

Doublons :
- exacts      : même `_row_hash` (même contenu sur toutes les colonnes sources) ;
- de clé      : même valeur de clé naturelle ;
- conflits    : groupes de clé dont les lignes ont des contenus différents
                (même événement supposé, valeurs divergentes : à arbitrer en SILVER).
"""

from collections import Counter
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import asdict, dataclass, field
from typing import Any

from indusense.common.hashing import row_hash
from indusense.common.types import CastError, is_missing, parse
from indusense.contracts.bronze import ColumnType
from indusense.ingestion.readers.base_reader import RawRow
from indusense.ingestion.type_inference import infer_type

MAX_EXAMPLES = 5
_ORDERED_TYPES = {
    ColumnType.NUMBER,
    ColumnType.DATE,
    ColumnType.TIME,
    ColumnType.TIMESTAMP,
    ColumnType.TIMESTAMPTZ,
}


@dataclass(frozen=True)
class ColumnProfile:
    name: str
    declared_type: ColumnType | None
    inferred_type: ColumnType | None
    count: int
    missing: int
    distinct: int
    min: str | None
    max: str | None
    is_integer: bool | None
    invalid: int
    invalid_examples: tuple[str, ...]
    top_values: tuple[tuple[str | None, int], ...]

    @property
    def missing_rate(self) -> float:
        return self.missing / self.count if self.count else 0.0

    @property
    def type_matches(self) -> bool | None:
        """Le type inféré est-il le type déclaré ? None si l'un des deux est inconnu."""
        if self.declared_type is None or self.inferred_type is None:
            return None
        return self.declared_type == self.inferred_type


@dataclass(frozen=True)
class DuplicateSummary:
    groups: int = 0
    rows: int = 0
    examples: tuple[tuple[Any, tuple[int, ...]], ...] = ()


@dataclass(frozen=True)
class SourceProfile:
    row_count: int
    columns: tuple[ColumnProfile, ...]
    natural_key: tuple[str, ...]
    exact_duplicates: DuplicateSummary
    key_duplicates: DuplicateSummary
    key_conflicts: int
    missing_cells: int = field(init=False)

    def __post_init__(self) -> None:
        object.__setattr__(self, "missing_cells", sum(c.missing for c in self.columns))

    def column(self, name: str) -> ColumnProfile:
        return next(c for c in self.columns if c.name == name)

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        for column in data["columns"]:
            column["missing_rate"] = round(column["missing"] / column["count"], 6) if column["count"] else 0.0
        return data


class Profiler:
    """Accumule les lignes une à une (`add`), puis produit le profil (`result`)."""

    def __init__(
        self,
        columns: Sequence[str],
        declared_types: Mapping[str, ColumnType] | None = None,
        natural_key: Sequence[str] = (),
    ):
        unknown = [k for k in natural_key if k not in columns]
        if unknown:
            raise ValueError(f"clé naturelle inconnue : {unknown}")
        self.columns = tuple(columns)
        self.declared_types = dict(declared_types or {})
        self.natural_key = tuple(natural_key)
        self._key_positions = [self.columns.index(k) for k in self.natural_key]
        self._values: list[Counter[str | None]] = [Counter() for _ in self.columns]
        self._row_count = 0
        self._row_hashes: Counter[str] = Counter()
        self._first_row_by_hash: dict[str, int] = {}
        self._hash_examples: list[tuple[str, tuple[int, ...]]] = []
        self._keys: Counter[tuple[str | None, ...]] = Counter()
        self._first_by_key: dict[tuple[str | None, ...], tuple[int, str]] = {}
        self._conflicting_keys: set[tuple[str | None, ...]] = set()
        self._key_examples: list[tuple[tuple[str | None, ...], tuple[int, ...]]] = []

    def add(self, row: RawRow) -> str:
        """Ajoute une ligne (valeurs dans l'ordre de `columns`) ; renvoie son `_row_hash`."""
        if len(row.values) != len(self.columns):
            raise ValueError(f"ligne {row.row_number} : {len(row.values)} valeurs pour {len(self.columns)} colonnes")
        self._row_count += 1
        for counter, value in zip(self._values, row.values, strict=True):
            counter[value] += 1

        digest = row_hash(row.values)
        self._row_hashes[digest] += 1
        first = self._first_row_by_hash.setdefault(digest, row.row_number)
        if self._row_hashes[digest] == 2 and len(self._hash_examples) < MAX_EXAMPLES:
            self._hash_examples.append((digest, (first, row.row_number)))

        if self._key_positions:
            key = tuple(row.values[i] for i in self._key_positions)
            self._keys[key] += 1
            first_row, first_digest = self._first_by_key.setdefault(key, (row.row_number, digest))
            if self._keys[key] > 1:
                if digest != first_digest:
                    self._conflicting_keys.add(key)
                if self._keys[key] == 2 and len(self._key_examples) < MAX_EXAMPLES:
                    self._key_examples.append((key, (first_row, row.row_number)))
        return digest

    def add_all(self, rows: Iterable[RawRow]) -> "Profiler":
        for row in rows:
            self.add(row)
        return self

    def _column_profile(self, name: str, counter: Counter[str | None]) -> ColumnProfile:
        declared = self.declared_types.get(name)
        present = [v for v in counter if not is_missing(v)]
        inferred = infer_type(present)

        invalid, examples = 0, []
        if declared is not None:
            for value in present:
                try:
                    parse(value, declared)
                except CastError:
                    invalid += counter[value]
                    if len(examples) < MAX_EXAMPLES:
                        examples.append(value)

        # min / max pertinents uniquement pour les types ordonnés, sur les valeurs valides
        ordering_type = declared if declared in _ORDERED_TYPES else inferred
        minimum = maximum = None
        is_integer = None
        if ordering_type in _ORDERED_TYPES:
            parsed = []
            for value in present:
                try:
                    parsed.append((parse(value, ordering_type), value))
                except CastError:
                    continue
            if parsed:
                minimum = min(parsed, key=lambda p: p[0])[1]
                maximum = max(parsed, key=lambda p: p[0])[1]
                if ordering_type is ColumnType.NUMBER:
                    is_integer = all(float(p[0]).is_integer() for p in parsed)

        return ColumnProfile(
            name=name,
            declared_type=declared,
            inferred_type=inferred,
            count=self._row_count,
            missing=sum(n for v, n in counter.items() if is_missing(v)),
            distinct=len(counter),
            min=minimum,
            max=maximum,
            is_integer=is_integer,
            invalid=invalid,
            invalid_examples=tuple(examples),
            top_values=tuple(counter.most_common(MAX_EXAMPLES)),
        )

    def result(self) -> SourceProfile:
        hash_groups = [n for n in self._row_hashes.values() if n > 1]
        key_groups = [n for n in self._keys.values() if n > 1]
        return SourceProfile(
            row_count=self._row_count,
            columns=tuple(self._column_profile(n, c) for n, c in zip(self.columns, self._values, strict=True)),
            natural_key=self.natural_key,
            exact_duplicates=DuplicateSummary(len(hash_groups), sum(hash_groups), tuple(self._hash_examples)),
            key_duplicates=DuplicateSummary(len(key_groups), sum(key_groups), tuple(self._key_examples)),
            key_conflicts=len(self._conflicting_keys),
        )

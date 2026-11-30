"""Interface commune des readers de sources.

Un reader lit une source sans rien interpréter : il renvoie les noms de
colonnes trouvés et les enregistrements, numérotés, sous forme de texte brut.
Aucune conversion de type, aucun nettoyage (document §3.1 : BRONZE ne corrige pas).

Représentation des valeurs :
- `str`  : la valeur telle qu'écrite dans la source (un champ CSV vide donne "") ;
- `None` : absence explicite de valeur, quand le format la distingue (NULL en SQL).

`_row_number` est le numéro de l'enregistrement dans la source (1 = premier
enregistrement de données, en-tête exclu). Ce n'est pas le numéro de ligne
physique : un champ CSV entre guillemets peut s'étendre sur plusieurs lignes.
"""

from abc import ABC, abstractmethod
from collections.abc import Iterator, Sequence
from dataclasses import dataclass
from pathlib import Path

from indusense.contracts.bronze import Source


@dataclass(frozen=True, slots=True)
class RawRow:
    row_number: int
    values: tuple[str | None, ...]


class SourceReadError(Exception):
    """Source illisible ou mal formée (la lecture est interrompue, rien n'est ignoré)."""


class BaseReader(ABC):
    def __init__(self, source: Source, base_dir: Path | str = ".", encoding: str | None = None):
        self.source = source
        self.path = source.resolve(Path(base_dir))
        # `encoding` permet d'imposer l'encodage effectif (ex. 'utf-8-sig' si BOM détecté)
        self.encoding = encoding or source.encoding

    @abstractmethod
    def columns(self) -> list[str] | None:
        """Noms des colonnes trouvés dans la source ; None si la source n'en fournit pas."""

    @abstractmethod
    def rows(self) -> Iterator[RawRow]:
        """Enregistrements de la source, dans leur ordre d'origine."""


def select_columns(
    rows: Iterator[RawRow], actual: Sequence[str], expected: Sequence[str]
) -> Iterator[RawRow]:
    """Réordonne les valeurs dans l'ordre `expected` (ordre du contrat).

    Indispensable pour un `_row_hash` stable : il ne doit pas dépendre de
    l'ordre des colonnes dans le fichier. Toutes les colonnes `expected`
    doivent exister dans `actual` (vérifié au préalable par la validation).
    """
    positions = [list(actual).index(name) for name in expected]
    for row in rows:
        yield RawRow(row.row_number, tuple(row.values[i] for i in positions))

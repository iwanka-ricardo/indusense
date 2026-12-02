"""Conformité d'une source reçue à son contrat (détection de dérive de schéma).

Les fonctions comparent des noms de colonnes : elles ne lisent aucun fichier
(la lecture est le rôle des readers) et fonctionnent pour tout format.

Règles :
- colonne attendue absente        -> erreur  (le chargement serait incomplet) ;
- colonne inattendue              -> erreur  (le contrat ne la décrit pas : elle serait perdue) ;
- nom de colonne en double        -> erreur  (association valeur/colonne ambiguë) ;
- ordre différent du contrat      -> avertissement (les colonnes sont associées par nom).
Les noms sont comparés à l'identique (casse, espaces, accents) : BRONZE ne corrige pas.
"""

from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass

from indusense.contracts.bronze import BronzeContract


@dataclass(frozen=True)
class ColumnCheck:
    expected: tuple[str, ...]
    actual: tuple[str, ...]
    missing: tuple[str, ...]
    unexpected: tuple[str, ...]
    duplicated: tuple[str, ...]
    order_matches: bool

    @property
    def ok(self) -> bool:
        return not (self.missing or self.unexpected or self.duplicated)

    @property
    def errors(self) -> list[str]:
        messages = []
        if self.missing:
            messages.append(f"colonnes attendues absentes : {list(self.missing)}")
        if self.unexpected:
            messages.append(f"colonnes non déclarées dans le contrat : {list(self.unexpected)}")
        if self.duplicated:
            messages.append(f"colonnes en double dans la source : {list(self.duplicated)}")
        return messages

    @property
    def warnings(self) -> list[str]:
        if self.ok and not self.order_matches:
            return ["ordre des colonnes différent du contrat (association par nom)"]
        return []


def check_columns(expected: Sequence[str], actual: Sequence[str]) -> ColumnCheck:
    """Compare des colonnes attendues et reçues ; l'ordre des listes est conservé."""
    actual_set = set(actual)
    expected_set = set(expected)
    return ColumnCheck(
        expected=tuple(expected),
        actual=tuple(actual),
        missing=tuple(c for c in expected if c not in actual_set),
        unexpected=tuple(c for c in dict.fromkeys(actual) if c not in expected_set),
        duplicated=tuple(c for c, n in Counter(actual).items() if n > 1),
        order_matches=list(actual) == list(expected),
    )


def check_source_columns(contract: BronzeContract, actual: Sequence[str]) -> ColumnCheck:
    """Compare les colonnes reçues aux `source_name` déclarés dans le contrat."""
    return check_columns([c.source_name for c in contract.columns], actual)

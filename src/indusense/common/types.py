"""Règles d'interprétation des valeurs sources texte, par type déclaré.

Ces règles sont partagées par l'inférence de type (profilage) et par la
conversion en colonnes typées (chargement BRONZE) : les deux étapes sont donc
toujours d'accord sur ce qu'est une valeur valide.

Principes (document §3.3, §3.6, §4.4) :
- Une valeur manquante (None, chaîne vide ou uniquement des espaces) n'est pas
  une erreur : elle donne NULL.
- Les formats acceptés sont stricts et explicites. Python accepte par défaut
  `20250601` comme date, `nan` ou `1_000` comme nombres : ces cas sont refusés.
  Une valeur douteuse est signalée, jamais devinée ni remplacée par zéro.
- Aucune conversion de fuseau horaire : un TIMESTAMP n'a pas de décalage, un
  TIMESTAMPTZ en a un explicite.
"""

import math
import re
from collections.abc import Callable
from datetime import date, datetime, time
from typing import Any

from indusense.contracts.bronze import ColumnType

_NUMBER = re.compile(r"^[+-]?(\d+(\.\d*)?|\.\d+)([eE][+-]?\d+)?$")
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")
_TIME = re.compile(r"^\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?$")
_DATETIME = r"\d{4}-\d{2}-\d{2}[ T]\d{2}:\d{2}(:\d{2}(\.\d{1,6})?)?"
_TIMESTAMP = re.compile(rf"^{_DATETIME}$")
_TIMESTAMPTZ = re.compile(rf"^{_DATETIME}(Z|[+-]\d{{2}}(:?\d{{2}})?)$")
_IDENTIFIER = re.compile(r"^\S+$")
_TRUE = frozenset({"1", "true"})
_FALSE = frozenset({"0", "false"})


class CastError(ValueError):
    """Valeur non convertible dans le type déclaré (motif lisible dans le message)."""


def is_missing(raw: str | None) -> bool:
    """Valeur manquante : None, chaîne vide ou composée uniquement d'espaces."""
    return raw is None or raw.strip() == ""


def _check(pattern: re.Pattern[str], raw: str, expected: str) -> None:
    if not pattern.match(raw):
        raise CastError(f"format {expected} attendu : {raw!r}")


def parse_number(raw: str) -> float:
    _check(_NUMBER, raw, "numérique (ex. 25.4, -3, 1e-3 ; séparateur décimal '.')")
    value = float(raw)
    if not math.isfinite(value):
        raise CastError(f"nombre hors limites : {raw!r}")
    return value


def parse_date(raw: str) -> date:
    _check(_DATE, raw, "date AAAA-MM-JJ")
    try:
        return date.fromisoformat(raw)
    except ValueError:
        raise CastError(f"date inexistante : {raw!r}") from None


def parse_time(raw: str) -> time:
    _check(_TIME, raw, "heure HH:MM[:SS]")
    try:
        return time.fromisoformat(raw)
    except ValueError:
        raise CastError(f"heure invalide : {raw!r}") from None


def _parse_datetime(raw: str) -> datetime:
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        raise CastError(f"date-heure invalide : {raw!r}") from None


def parse_timestamp(raw: str) -> datetime:
    _check(_TIMESTAMP, raw, "date-heure sans fuseau AAAA-MM-JJ HH:MM[:SS]")
    return _parse_datetime(raw)


def parse_timestamptz(raw: str) -> datetime:
    _check(_TIMESTAMPTZ, raw, "date-heure avec décalage (ex. 2025-06-15 10:00:00+00)")
    return _parse_datetime(raw)


def parse_boolean(raw: str) -> bool:
    lowered = raw.lower()
    if lowered in _TRUE:
        return True
    if lowered in _FALSE:
        return False
    raise CastError(f"booléen attendu (0/1, true/false) : {raw!r}")


def parse_identifier(raw: str) -> str:
    _check(_IDENTIFIER, raw, "identifiant sans espace")
    return raw


def parse_text(raw: str) -> str:
    return raw


PARSERS: dict[ColumnType, Callable[[str], Any]] = {
    ColumnType.TEXT: parse_text,
    ColumnType.NUMBER: parse_number,
    ColumnType.DATE: parse_date,
    ColumnType.TIME: parse_time,
    ColumnType.TIMESTAMP: parse_timestamp,
    ColumnType.TIMESTAMPTZ: parse_timestamptz,
    ColumnType.BOOLEAN: parse_boolean,
    ColumnType.IDENTIFIER: parse_identifier,
}


def parse(raw: str | None, column_type: ColumnType) -> Any:
    """Convertit une valeur brute selon son type ; None si manquante, `CastError` si invalide.

    Les espaces de début et de fin ne sont pas retirés : `" 25.4"` est une erreur
    de format signalée, pas une valeur silencieusement corrigée.
    """
    if is_missing(raw):
        return None
    assert raw is not None
    return PARSERS[column_type](raw)


def is_valid(raw: str, column_type: ColumnType) -> bool:
    try:
        parse(raw, column_type)
    except CastError:
        return False
    return True

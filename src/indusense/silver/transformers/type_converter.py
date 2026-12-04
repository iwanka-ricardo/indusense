"""Types SILVER définitifs et horodatages en UTC.

`TypeConverter` (dernière étape de construction des colonnes) convertit chaque
colonne vers le type pandas correspondant à son type SQL :

| SQL | pandas | contrôle |
|---|---|---|
| TEXT, VARCHAR(n), CHAR(n) | string | longueur <= n |
| SMALLINT, INTEGER, BIGINT | Int64 | valeur entière, dans les bornes du type |
| NUMERIC(p,s) | Float64 arrondi à s décimales | au plus p - s chiffres avant la virgule |
| DOUBLE PRECISION | Float64 | numérique |
| BOOLEAN | boolean | type BRONZE booléen |
| DATE | datetime64 (minuit) | date valide |
| TIMESTAMPTZ | datetime64 UTC | fuseau connu |

Une valeur absente reste absente. Une valeur **présente mais non convertible**
met la ligne en quarantaine (règle `type_conversion`) : SILVER garantit ses
types, il ne remplace jamais une valeur par 0 ni par NULL sans le dire.

Méthode STD `to_utc_v1` : horodatage BRONZE sans fuseau, interprété dans
`source.timezone` du contrat puis converti en UTC (ADR 005 règle 1). Une heure
locale ambiguë (passage à l'heure d'hiver) ou inexistante (passage à l'heure
d'été) ne peut pas être convertie sans hypothèse : quarantaine.
"""

import re

import pandas as pd

from indusense.contracts.silver import SilverColumn, TransformCode
from indusense.silver.registry import ColumnOutput, column_method
from indusense.silver.transformers.base import LINEAGE, SilverFrame, TransformContext, Transformer

RULE = "type_conversion"
_INTEGER_BOUNDS = {"SMALLINT": 2**15 - 1, "INTEGER": 2**31 - 1, "BIGINT": 2**63 - 1}
_SIZED = re.compile(r"^(VARCHAR|CHAR|NUMERIC)\((\d+)(?:,(\d+))?\)$")


def localize_to_utc(values: pd.Series, timezone: str) -> tuple[pd.Series, pd.Series]:
    """Horodatages sans fuseau -> UTC. Renvoie (valeurs UTC, masque des heures locales invalides)."""
    naive = pd.to_datetime(values)
    local = naive.dt.tz_localize(timezone, ambiguous="NaT", nonexistent="NaT")
    invalid = naive.notna() & local.isna()
    return local.dt.tz_convert("UTC"), invalid


@column_method("to_utc_v1", TransformCode.STD)
def to_utc_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> ColumnOutput:
    timezone = context.contract.source.timezone
    if timezone is None:  # garanti par le contrat
        raise ValueError(f"{column.name} : source.timezone requis pour to_utc_v1")
    values, invalid = localize_to_utc(frame.source[column.sources[0]], timezone)
    return ColumnOutput(values, invalid, f"heure locale ambiguë ou inexistante dans {timezone}")


def convert(values: pd.Series, sql_type: str) -> tuple[pd.Series, pd.Series, str]:
    """Convertit `values` vers `sql_type`. Renvoie (valeurs, masque des échecs, motif)."""
    present = values.notna()
    sized = _SIZED.match(sql_type)
    base = sized.group(1) if sized else sql_type

    if base in {"TEXT", "VARCHAR", "CHAR"}:
        converted = values.astype("string")
        if base == "TEXT":
            return converted, pd.Series(False, index=values.index), ""
        limit = int(sized.group(2))  # type: ignore[union-attr]
        return converted, converted.str.len().gt(limit).fillna(False), f"plus de {limit} caractères"

    if base in _INTEGER_BOUNDS or base in {"NUMERIC", "DOUBLE PRECISION"}:
        numbers = pd.to_numeric(values, errors="coerce").astype("Float64")
        failed = present & numbers.isna()
        if base in _INTEGER_BOUNDS:
            bound = _INTEGER_BOUNDS[base]
            bad = failed | (numbers.round() != numbers).fillna(False) | (numbers.abs() > bound).fillna(False)
            return numbers.where(~bad).astype("Int64"), bad, f"pas un entier {base}"
        if base == "NUMERIC":
            precision, scale = int(sized.group(2)), int(sized.group(3))  # type: ignore[union-attr]
            rounded = numbers.round(scale)
            bad = failed | (rounded.abs() >= 10 ** (precision - scale)).fillna(False)
            return rounded.where(~bad), bad, f"hors de {sql_type}"
        return numbers, failed, "non numérique"

    if base == "BOOLEAN":
        if not (pd.api.types.is_bool_dtype(values) or values.isna().all()):
            raise TypeError(f"BOOLEAN attendu, type pandas {values.dtype}")
        return values.astype("boolean"), pd.Series(False, index=values.index), ""

    if base == "DATE":
        dates = pd.to_datetime(values, errors="coerce")
        if dates.dt.tz is not None:
            raise TypeError("DATE attendue, horodatage avec fuseau reçu")
        return dates.dt.normalize(), present & dates.isna(), "date invalide"

    if base == "TIMESTAMPTZ":
        stamps = pd.to_datetime(values, errors="coerce", utc=False)
        if stamps.dt.tz is None and stamps.notna().any():
            raise TypeError("horodatage sans fuseau : appliquer d'abord STD to_utc_v1")
        if stamps.dt.tz is not None:
            stamps = stamps.dt.tz_convert("UTC")
        return stamps, present & stamps.isna(), "horodatage invalide"

    raise ValueError(f"type SQL non pris en charge : {sql_type}")


class TypeConverter(Transformer):
    """Dernière étape de construction : chaque colonne du contrat prend son type SILVER.

    Les colonnes sont ensuite rangées dans l'ordre du contrat (traçabilité d'abord).
    """

    name = "type_converter"

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        for column in context.contract.columns:
            if column.name not in frame.data:
                raise KeyError(f"{context.contract.table}.{column.name} : colonne non construite")
            try:
                values, failed, reason = convert(frame.data[column.name], column.type)
            except TypeError as exc:
                raise TypeError(f"{context.contract.table}.{column.name} : {exc}") from None
            frame.data[column.name] = values
            if failed.any():
                frame.quarantine(failed, RULE, context.document, f"{column.name} : {reason} ({column.type})")
        frame.data = frame.data.loc[:, [*LINEAGE, *(c.name for c in context.contract.columns)]]

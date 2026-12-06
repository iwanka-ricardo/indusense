"""Validation d'une table SILVER : contraintes du contrat et règles de qualité.

Ordre des contrôles (une ligne n'est mise en quarantaine qu'une fois, par le
premier contrôle qui l'écarte) :

1. **NOT NULL** du contrat (`nullable: false`) : quarantaine (`not_null`) ;
2. **clé primaire unique** : une clé encore présente plusieurs fois (table sans
   règle de dédoublonnage) met **tout le groupe** en quarantaine
   (`primary_key_duplicate`) : aucune règle ne dit quelle ligne garder, aucune
   n'est choisie, et la publication ne peut pas échouer sur la clé primaire ;
3. **règles de `quality_rules.yml`** de la table, dans l'ordre du fichier :
   - RANGE : valeur hors de [min, max] (bornes incluses) ;
   - ALLOWED_VALUES : valeur hors de la liste ;
   - FOREIGN_KEY : clé absente de la table référencée (état final de celle-ci) ;
   - TIME_WINDOW : heure locale hors du créneau associé au code (créneau pouvant
     passer minuit, ex. NIGHT 22:00-06:00) ;
   `when` limite le contrôle aux lignes où des colonnes valent des valeurs données ;
   une valeur absente n'est jamais une violation (NOT NULL s'en charge) ;
   action FLAG : indicateur = identifiant de la règle ; QUARANTINE : ligne retirée ;
4. **erreurs de conversion BRONZE** : une valeur que BRONZE n'a pas pu convertir
   est arrivée NULL ; la colonne SILVER qui en dérive reçoit l'indicateur `CAST_ERROR`.

Le motif de quarantaine cite la valeur fautive (jamais une donnée personnelle :
les colonnes SILVER sont déjà pseudonymisées).
"""

import json
from collections.abc import Hashable

import pandas as pd

from indusense.bronze.schema_builder import CAST_ERRORS
from indusense.contracts.silver import CheckType, QualityRule, RowAction
from indusense.silver.quality_flags import ROW
from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer

NOT_NULL = "not_null"
PRIMARY_KEY = "primary_key_duplicate"
CAST_ERROR = "CAST_ERROR"


def _minutes(hhmm: str) -> int:
    hours, minutes = hhmm.split(":")
    return int(hours) * 60 + int(minutes)


def _values(data: pd.DataFrame, columns: list[str]) -> pd.Series:
    """Valeurs à citer dans un motif : `col=valeur` (plusieurs colonnes séparées par des virgules)."""
    parts = [column + "=" + data[column].astype("string").fillna("∅") for column in columns]
    text = parts[0]
    for part in parts[1:]:
        text = text + ", " + part
    return text


def violations(rule: QualityRule, data: pd.DataFrame, reference: pd.DataFrame | None) -> tuple[pd.Series, pd.Series]:
    """Masque des lignes qui enfreignent `rule`, et motif de chaque ligne."""
    p = rule.params
    first = data[rule.columns[0]]
    match rule.type:
        case CheckType.RANGE:
            low = (first < p["min"]) if p.get("min") is not None else pd.Series(False, index=data.index)
            high = (first > p["max"]) if p.get("max") is not None else pd.Series(False, index=data.index)
            mask = (low.fillna(False) | high.fillna(False)).astype(bool)
            bounds = f"[{p.get('min', '-∞')}, {p.get('max', '+∞')}]"
            reason = _values(data, rule.columns) + f" hors de {bounds}"
        case CheckType.ALLOWED_VALUES:
            mask = (first.notna() & ~first.isin(p["values"])).astype(bool)
            reason = _values(data, rule.columns) + f" hors de {p['values']}"
        case CheckType.FOREIGN_KEY:
            if reference is None:
                raise ValueError(f"{rule.id} : table référencée {p['table']} non fournie")
            present = data[rule.columns].notna().all(axis=1)
            keys = pd.MultiIndex.from_frame(data[rule.columns].astype("string"))
            known = pd.MultiIndex.from_frame(reference[p["columns"]].astype("string"))
            mask = (present & ~pd.Series(keys.isin(known), index=data.index)).astype(bool)
            reason = _values(data, rule.columns) + f" absent de {p['table']}"
        case CheckType.TIME_WINDOW:
            code, stamp = data[rule.columns[0]], data[rule.columns[1]]
            local = stamp.dt.tz_convert(p["timezone"])
            minute = local.dt.hour * 60 + local.dt.minute
            inside = pd.Series(pd.NA, index=data.index, dtype="boolean")
            for name, (start, end) in p["windows"].items():
                lo, hi = _minutes(start), _minutes(end)
                window = (minute >= lo) & (minute < hi) if lo < hi else (minute >= lo) | (minute < hi)
                inside = inside.mask(code == name, window)
            mask = (inside == False).fillna(False).astype(bool)  # noqa: E712  (NA : code inconnu ou heure absente)
            reason = rule.columns[0] + "=" + code.astype("string") + ", heure locale " + local.dt.strftime("%H:%M") + \
                " hors du créneau"
    for column, value in rule.when.items():
        mask = mask & (data[column] == value).fillna(False).astype(bool)
    return mask, reason


class Validator(Transformer):
    name = "validator"

    def __init__(self) -> None:
        self.stats: dict[str, dict[str, int]] = {}  # {table: {règle: lignes}}, pour le rapport

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        stats: dict[str, int] = {}
        self.stats[frame.table] = stats
        quality = context.config.quality_rules

        required = [c.name for c in context.contract.columns if not c.nullable]
        missing = frame.data[required].isna()
        if missing.any().any():
            reason = missing.apply(lambda row: "colonnes obligatoires absentes : " + ", ".join(row.index[row]), axis=1)
            stats[NOT_NULL] = frame.quarantine(missing.any(axis=1), NOT_NULL, context.document, reason)

        key = context.contract.target.primary_key
        duplicated = frame.data.duplicated(key, keep=False)
        if duplicated.any():
            reason = "clé présente plusieurs fois : " + _values(frame.data, key)
            stats[PRIMARY_KEY] = frame.quarantine(duplicated, PRIMARY_KEY, context.document, reason)

        for rule in quality.rules:
            if rule.table != frame.table:
                continue
            reference = None
            if rule.type is CheckType.FOREIGN_KEY:
                target = rule.params["table"]
                reference = frame.data if target == frame.table else context.frame_of(target).data
            mask, reason = violations(rule, frame.data, reference)
            if rule.action is RowAction.QUARANTINE:
                stats[rule.id] = frame.quarantine(mask, rule.id, f"quality_rules@{quality.version}", reason)
            else:
                column = rule.columns[0] if len(rule.columns) == 1 else ROW
                stats[rule.id] = frame.flags.add_mask(mask, column, rule.id)

        stats[CAST_ERROR] = self._cast_errors(frame, context)

    @staticmethod
    def _cast_errors(frame: SilverFrame, context: TransformContext) -> int:
        """Indicateur CAST_ERROR sur les colonnes SILVER issues d'une valeur BRONZE non convertible."""
        if CAST_ERRORS not in frame.source:
            return 0
        flagged: set[Hashable] = set()
        for label, errors in frame.source[CAST_ERRORS].dropna().items():
            columns = errors if isinstance(errors, dict) else json.loads(errors)
            for column in context.contract.columns:
                if set(column.sources) & set(columns):
                    frame.flags.add([label], column.name, CAST_ERROR)
                    flagged.add(label)
        return len(flagged)

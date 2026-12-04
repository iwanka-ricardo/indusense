"""Normalisation des textes libres (code NORM).

`normalize_text_v1`, paramètres (tous obligatoires, `params`) :
- `unicode` : forme Unicode, `NFC` (recommandée : « é » toujours codé de la même
  façon) ou `NFKC` ;
- `strip` : supprimer les espaces au début et à la fin ;
- `collapse_spaces` : remplacer toute suite d'espaces (tabulations, retours à la
  ligne compris) par une seule espace ;
- `lowercase` : mettre en minuscules (les accents sont toujours conservés).

Un texte vide après normalisation devient absent. Le texte d'origine reste en
BRONZE (`<colonne>_raw`).
"""

import re
import unicodedata

import pandas as pd

from indusense.contracts.silver import SilverColumn, TransformCode
from indusense.silver.registry import column_method
from indusense.silver.transformers.base import SilverFrame, TransformContext

PARAMS = {"unicode", "strip", "collapse_spaces", "lowercase"}
_SPACES = re.compile(r"\s+")


def normalize_text(values: pd.Series, unicode: str, strip: bool, collapse_spaces: bool, lowercase: bool) -> pd.Series:
    if unicode not in {"NFC", "NFKC"}:
        raise ValueError(f"forme Unicode non prise en charge : {unicode!r} (NFC ou NFKC)")
    text = values.astype("string").map(lambda v: unicodedata.normalize(unicode, v), na_action="ignore")
    text = text.astype("string")
    if collapse_spaces:
        text = text.str.replace(_SPACES, " ", regex=True)
    if strip:
        text = text.str.strip()
    if lowercase:
        text = text.str.lower()
    return text.mask(text == "")


@column_method("normalize_text_v1", TransformCode.NORM)
def normalize_text_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    params = column.transform.params if column.transform else {}
    if set(params) != PARAMS:
        raise ValueError(f"{column.name} : params attendus {sorted(PARAMS)}, reçus {sorted(params)}")
    return normalize_text(frame.source[column.sources[0]], **params)

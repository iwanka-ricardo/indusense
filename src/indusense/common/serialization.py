"""Sérialisation stable d'une ligne source, préalable au calcul de `_row_hash`.

Convention `json-array-utf8-v1` (document d'architecture, §3.4) :

- Ordre des colonnes défini : les valeurs sont prises dans l'ordre fourni par
  l'appelant (en pratique, l'ordre des colonnes du contrat YAML).
- Valeurs nulles cohérentes : `None` devient `null`, distinct de la chaîne vide
  `""` et de la chaîne `"null"`.
- Encodage explicite : UTF-8, caractères non ASCII conservés tels quels.
- Séparateurs non ambigus : tableau JSON, les guillemets et virgules contenus
  dans les valeurs sont échappés. `["a,b", "c"]` et `["a", "b,c"]` diffèrent.

La convention est générique : elle ne connaît aucune source ni aucune colonne.
Elle n'accepte que du texte ou `None`, car BRONZE manipule les valeurs sources
brutes ; refuser les autres types évite qu'une représentation implicite
(ex. `25.40` lu comme le float `25.4`) modifie silencieusement le hash.

Aucune normalisation Unicode n'est appliquée : le hash reflète exactement la
valeur source. Toute modification de cette convention change les hashes et
doit donc faire l'objet d'une nouvelle version (`SERIALIZATION_SCHEME`).
"""

import json
from collections.abc import Iterable, Mapping, Sequence

SERIALIZATION_SCHEME = "json-array-utf8-v1"
ENCODING = "utf-8"

type RawValue = str | None


def serialize_values(values: Iterable[RawValue]) -> bytes:
    """Sérialise une suite ordonnée de valeurs brutes en octets UTF-8.

    Lève `TypeError` si une valeur n'est ni `str` ni `None`.
    """
    checked: list[RawValue] = []
    for position, value in enumerate(values):
        if value is not None and not isinstance(value, str):
            raise TypeError(
                f"Valeur en position {position} de type {type(value).__name__} : "
                "seules les valeurs texte (str) ou None sont acceptées."
            )
        checked.append(value)
    text = json.dumps(checked, ensure_ascii=False, separators=(",", ":"))
    return text.encode(ENCODING)


def serialize_record(record: Mapping[str, RawValue], columns: Sequence[str]) -> bytes:
    """Sérialise un enregistrement {colonne: valeur} selon un ordre de colonnes explicite.

    Les colonnes de `record` absentes de `columns` sont ignorées : le hash ne
    porte que sur les colonnes sources déclarées. Une colonne déclarée mais
    absente de `record` lève `KeyError` (pas de valeur implicite).
    """
    missing = [column for column in columns if column not in record]
    if missing:
        raise KeyError(f"Colonnes absentes de l'enregistrement : {missing}")
    return serialize_values(record[column] for column in columns)

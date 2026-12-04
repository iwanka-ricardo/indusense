"""Pseudonymisation des données personnelles (code ANO, `anonymization.yml`).

Règle validée (ADR 004, ADR 005 règle 9) :
- `operator_badge` -> `operator_key` = HMAC-SHA-256 du badge avec une clé secrète ;
- `operator_name` : écartée (`dropped`), jamais lue par SILVER (lineage).

Méthode `hmac_sha256_v1` : HMAC-SHA-256 (hexadécimal, 64 caractères) de la valeur
sans espaces autour, casse conservée. Valeur absente -> pseudonyme absent. Toute
évolution (normalisation, algorithme, clé) change les pseudonymes : nouvelle
version de méthode, recalcul complet de SILVER et GOLD.

La clé est lue dans la configuration (`settings`, variable `key_env` du document,
fichier `.env`), jamais dans un fichier versionné. Une clé absente ou vide arrête
l'exécution avant tout calcul.

Après calcul, `Anonymizer` retire les colonnes BRONZE personnelles du frame :
les étapes suivantes n'ont plus accès aux valeurs en clair.
"""

from typing import Any

import pandas as pd

from indusense.common.hashing import hmac_sha256
from indusense.contracts.silver import SilverAnonymization, SilverColumn, TransformCode
from indusense.silver.registry import column_method
from indusense.silver.transformers.base import ColumnTransformer, SilverFrame, TransformContext, Transformer

KEY_PARAM = "pseudonymization_key"  # TransformContext.params


class MissingKeyError(RuntimeError):
    """Clé de pseudonymisation absente : SILVER ne peut pas être calculé."""


def pseudonymization_key(document: SilverAnonymization, settings: Any) -> str:
    """Clé secrète désignée par `key_env` (ex. PSEUDONYMIZATION_KEY -> settings.pseudonymization_key)."""
    secret = getattr(settings, document.key_env.lower(), None)
    value = secret.get_secret_value() if hasattr(secret, "get_secret_value") else secret
    if not value:
        raise MissingKeyError(
            f"{document.key_env} absente ou vide : la définir dans .env (jamais dans un fichier versionné)"
        )
    return value


@column_method("hmac_sha256_v1", TransformCode.ANO)
def hmac_sha256_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    key = context.params.get(KEY_PARAM)
    if not key:
        raise MissingKeyError(f"{column.name} : clé de pseudonymisation non fournie")
    values = frame.source[column.sources[0]].astype("string").str.strip()
    return values.map(lambda v: hmac_sha256(v, key), na_action="ignore").astype("string")


class Anonymizer(Transformer):
    """Calcule les pseudonymes (méthodes ANO) puis retire les colonnes personnelles de `source`."""

    name = "anonymizer"

    def __init__(self) -> None:
        self.removed: dict[str, list[str]] = {}  # {table: colonnes BRONZE retirées}, pour le rapport

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        ColumnTransformer(TransformCode.ANO).apply(frame, context)
        personal = [c.name for c in context.bronze.columns if c.pii and c.name in frame.source]
        frame.source = frame.source.drop(columns=personal)
        self.removed[frame.table] = personal

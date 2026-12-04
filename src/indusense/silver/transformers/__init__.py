"""Transformations SILVER.

L'import de ce paquet enregistre toutes les méthodes de colonne dans le registre
(`indusense.silver.registry`) : le pipeline et les tests l'importent avant usage.
"""

from indusense.silver.transformers import (  # noqa: F401
    anonymizer,
    deduplicator,
    deriver,
    encoder,
    imputer,
    merger,
    normalizer,
    outlier_detector,
    renamer,
    type_converter,
    unit_converter,
)

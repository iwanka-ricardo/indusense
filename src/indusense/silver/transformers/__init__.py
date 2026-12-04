"""Transformations SILVER.

L'import de ce paquet enregistre toutes les méthodes de colonne dans le registre
(`indusense.silver.registry`) : le pipeline et les tests l'importent avant usage.
"""

from indusense.silver.transformers import deduplicator, merger, renamer, type_converter, unit_converter  # noqa: F401

"""Accès à PostgreSQL : un moteur SQLAlchemy unique, configuré par `indusense.settings`."""

from functools import lru_cache

from sqlalchemy import Engine, create_engine

from indusense.settings import get_settings


@lru_cache
def get_engine() -> Engine:
    """Moteur partagé ; `pool_pre_ping` détecte une connexion coupée (ex. redémarrage du conteneur)."""
    return create_engine(get_settings().database_url, pool_pre_ping=True)

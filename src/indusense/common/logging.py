"""Configuration de la journalisation des commandes du pipeline.

Les modules écrivent avec `logging.getLogger(__name__)` ; seul le point
d'entrée (CLI) configure la sortie, une fois.
"""

import logging

FORMAT = "%(asctime)s %(levelname)-7s %(name)s : %(message)s"


def configure_logging(level: int | str = logging.INFO) -> None:
    logging.basicConfig(level=level, format=FORMAT, datefmt="%Y-%m-%d %H:%M:%S", force=True)

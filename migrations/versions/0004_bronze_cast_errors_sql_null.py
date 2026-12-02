"""bronze cast errors sql null

Revision ID: 0004
Revises: 0003
Create Date: 2026-12-02 12:00:00

Correction de données (aucun changement de schéma) : jusqu'ici, une ligne sans
erreur de conversion recevait dans `_cast_errors` la valeur JSON `null` au lieu
du NULL SQL (comportement par défaut de SQLAlchemy pour JSONB). Conséquence :
`WHERE _cast_errors IS NOT NULL` renvoyait toutes les lignes.

Le code écrit désormais NULL (`JSONB(none_as_null=True)`, schema_builder.py) ;
cette migration aligne les lignes déjà chargées. Seule la colonne technique
`_cast_errors` est modifiée, jamais une valeur source (`*_raw`) ni une colonne typée.

Générique : traite toutes les tables du schéma `bronze` ayant `_cast_errors`.
Écrite à la main : une correction de données n'est pas détectée par l'autogénération.
"""
from typing import Sequence, Union

from alembic import op
from sqlalchemy import text

# revision identifiers, used by Alembic.
revision: str = '0004'
down_revision: Union[str, Sequence[str], None] = '0003'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_TABLES = text("""
    SELECT table_name FROM information_schema.columns
    WHERE table_schema = 'bronze' AND column_name = '_cast_errors'
    ORDER BY table_name
""")


def upgrade() -> None:
    """JSON `null` -> NULL SQL dans `_cast_errors` (les vraies erreurs, objets JSON, sont inchangées)."""
    connection = op.get_bind()
    for (table,) in connection.execute(_TABLES):
        op.execute(f"""UPDATE bronze."{table}" SET _cast_errors = NULL WHERE _cast_errors = 'null'::jsonb""")


def downgrade() -> None:
    """Sans effet : revenir au JSON `null` réintroduirait l'anomalie (NULL SQL est la valeur attendue)."""

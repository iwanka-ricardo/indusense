"""bronze access rights

Revision ID: 0003
Revises: 0002
Create Date: 2026-11-30 17:55:00

Droits d'accès stricts sur BRONZE (document §3.9) : les données sources,
dont les identifiants d'opérateurs, ne sont lisibles que par :
- le propriétaire des tables (utilisateur applicatif du pipeline) ;
- les rôles membres de `indusense_bronze_reader` (attribution explicite :
  GRANT indusense_bronze_reader TO <utilisateur>;).

Écrite à la main : les droits ne sont pas décrits par les modèles SQLAlchemy.
"""
from typing import Sequence, Union

from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0003'
down_revision: Union[str, Sequence[str], None] = '0002'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

READER_ROLE = "indusense_bronze_reader"


def upgrade() -> None:
    """Rôle de lecture dédié ; aucun droit pour PUBLIC sur bronze."""
    op.execute(f"""
        DO $$
        BEGIN
            IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = '{READER_ROLE}') THEN
                CREATE ROLE {READER_ROLE} NOLOGIN;
            END IF;
        END
        $$;
    """)
    op.execute("REVOKE ALL ON SCHEMA bronze FROM PUBLIC")
    op.execute("REVOKE ALL ON ALL TABLES IN SCHEMA bronze FROM PUBLIC")
    op.execute(f"GRANT USAGE ON SCHEMA bronze TO {READER_ROLE}")
    op.execute(f"GRANT SELECT ON ALL TABLES IN SCHEMA bronze TO {READER_ROLE}")
    # Tables BRONZE créées par les futures migrations : même règle automatiquement
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA bronze GRANT SELECT ON TABLES TO {READER_ROLE}")
    op.execute(f"COMMENT ON ROLE {READER_ROLE} IS 'Lecture seule des données sources BRONZE (accès restreint, §3.9)'")


def downgrade() -> None:
    op.execute(f"ALTER DEFAULT PRIVILEGES IN SCHEMA bronze REVOKE SELECT ON TABLES FROM {READER_ROLE}")
    op.execute(f"REVOKE SELECT ON ALL TABLES IN SCHEMA bronze FROM {READER_ROLE}")
    op.execute(f"REVOKE USAGE ON SCHEMA bronze FROM {READER_ROLE}")
    op.execute(f"DROP ROLE IF EXISTS {READER_ROLE}")

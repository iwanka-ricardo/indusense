"""Tables `bronze.*`, générées depuis les contrats YAML.

Les contrats (`settings.contracts_dir`) sont lus à l'import de ce module et
chaque table est déclarée dans `Base.metadata`. Ainsi, Alembic voit les tables
BRONZE comme n'importe quel modèle SQLAlchemy : modifier un contrat puis lancer
`make revision` produit la migration correspondante, à relire avant `make migrate`.
"""

from sqlalchemy import Table

from indusense.bronze.schema_builder import build_table
from indusense.contracts.bronze import BronzeContract, load_bronze_contracts
from indusense.db.base import Base
from indusense.settings import get_settings


def _register() -> dict[str, tuple[BronzeContract, Table]]:
    settings = get_settings()
    contracts = load_bronze_contracts(settings.project_dir / settings.contracts_dir)
    return {
        contract.target.table: (contract, build_table(contract, Base.metadata))
        for contract in contracts.values()
    }


# {nom de table: (contrat, table SQLAlchemy)}
BRONZE_TABLES = _register()

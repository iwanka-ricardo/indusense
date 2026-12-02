import pytest

from indusense.contracts.bronze import BronzeContract


def make_contract(table: str = "essai", path: str = "data/essai.csv") -> BronzeContract:
    """Contrat minimal couvrant : renommage, unité, clé naturelle, donnée personnelle."""
    return BronzeContract.model_validate({
        "version": "1.0.0",
        "kind": "BRONZE",
        "description": "Table de test",
        "source": {"path": path, "format": "CSV"},
        "target": {"table": table, "natural_key": ["code"]},
        "columns": [
            {"source_name": "code", "type": "IDENTIFIER", "nullable": False},
            {
                "source_name": "Température", "target_name": "temperature", "type": "NUMBER",
                "unit": "CELSIUS", "silver_type": "DOUBLE PRECISION", "description": "Mesure.",
            },
            {"source_name": "jour", "type": "DATE"},
            {"source_name": "operateur", "type": "TEXT", "pii": True},
        ],
        "transformations": [
            {"code": "ANO", "columns": ["operateur"], "method": "hmac_sha256", "reason": "Donnée personnelle."},
        ],
    })


@pytest.fixture
def contract() -> BronzeContract:
    return make_contract()

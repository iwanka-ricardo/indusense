"""Infrastructure partagée des tests d'intégration.

- `engine` : base PostgreSQL temporaire, migrée par Alembic (`upgrade head`,
  donc les vraies migrations), supprimée en fin de module ;
- `project` : dossier projet temporaire avec les vrais contrats BRONZE et des
  sources générées à partir d'eux (aucune donnée réelle lue ni versionnée).

Nécessite l'infrastructure Docker (`make up`) ; sinon les tests sont ignorés.
"""

import csv
import io
import os
import shutil
import subprocess
import sys
import uuid
from collections import defaultdict
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.exc import OperationalError

from indusense.bronze.pipeline import run_bronze
from indusense.contracts.bronze import BronzeContract, ColumnType, SourceFormat
from indusense.db.models.bronze import BRONZE_TABLES
from indusense.settings import get_settings

PROJECT_ROOT = Path(__file__).resolve().parents[2]
CONTRACTS_DIR = Path("config/bronze")
ROWS = 5  # lignes générées par source, plus une copie exacte de la première


# --- Base temporaire -------------------------------------------------------------
@pytest.fixture(scope="module")
def engine():
    settings = get_settings()
    name = f"indusense_test_{uuid.uuid4().hex[:8]}"
    admin = create_engine(settings.database_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    try:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'CREATE DATABASE "{name}"')
    except OperationalError as exc:
        admin.dispose()
        pytest.skip(f"PostgreSQL indisponible (make up) : {exc.orig}")
    try:
        migration = subprocess.run(
            [sys.executable, "-m", "alembic", "upgrade", "head"],
            cwd=PROJECT_ROOT, env={**os.environ, "DB_NAME": name}, capture_output=True, text=True,
        )
        assert migration.returncode == 0, migration.stderr
        engine = create_engine(settings.database_url.set(database=name))
        yield engine
        engine.dispose()
    finally:
        with admin.connect() as connection:
            connection.exec_driver_sql(f'DROP DATABASE IF EXISTS "{name}" WITH (FORCE)')
        admin.dispose()


# --- Sources générées depuis les contrats ------------------------------------------
def sample_value(kind: ColumnType, i: int) -> str:
    return {
        ColumnType.TEXT: f"texte {i}",
        ColumnType.IDENTIFIER: f"ID-{i:03d}",
        ColumnType.NUMBER: f"{i}.5",
        ColumnType.DATE: f"2026-01-{i:02d}",
        ColumnType.TIME: f"10:{i:02d}",
        ColumnType.TIMESTAMP: f"2026-01-01 {i:02d}:00:00",
        ColumnType.TIMESTAMPTZ: f"2026-01-01 {i:02d}:00:00+00",
        ColumnType.BOOLEAN: str(i % 2),
    }[kind]


def sample_rows(contract: BronzeContract, overrides: dict[tuple[int, str], str] | None = None) -> list[list[str]]:
    """ROWS lignes distinctes + une copie exacte de la première ; `overrides` : {(ligne, colonne): valeur}."""
    rows = [[sample_value(c.type, i) for c in contract.columns] for i in range(1, ROWS + 1)]
    for (i, name), value in (overrides or {}).items():
        rows[i - 1][[c.name for c in contract.columns].index(name)] = value
    return [*rows, list(rows[0])]


def render(contracts: list[BronzeContract], overrides) -> str:
    first = contracts[0]
    if first.source.format is SourceFormat.CSV:
        options = first.source.csv_options
        buffer = io.StringIO()
        writer = csv.writer(buffer, delimiter=options.field_delimiter, quotechar=options.quote_char, lineterminator="\n")
        writer.writerow([c.source_name for c in first.columns])
        writer.writerows(sample_rows(first, overrides.get(first.target.table)))
        return buffer.getvalue()
    statements = []
    for contract in contracts:  # plusieurs contrats peuvent lire le même script SQL
        columns = ", ".join(c.source_name for c in contract.columns)
        values = ",\n".join(
            "(" + ", ".join("'" + v.replace("'", "''") + "'" for v in row) + ")"
            for row in sample_rows(contract, overrides.get(contract.target.table))
        )
        statements.append(f"INSERT INTO {contract.source.sql.table} ({columns}) VALUES\n{values};")
    return "\n".join(statements) + "\n"


def write_sources(project: Path, overrides=None, raw: dict[str, str] | None = None) -> None:
    """Écrit les fichiers sources de tous les contrats ; `raw` : {chemin: contenu imposé}."""
    by_path: dict[str, list[BronzeContract]] = defaultdict(list)
    for contract, _ in BRONZE_TABLES.values():
        by_path[contract.source.path].append(contract)
    for path, contracts in by_path.items():
        file = project / path
        file.parent.mkdir(parents=True, exist_ok=True)
        content = (raw or {}).get(path) or render(contracts, overrides or {})
        file.write_text(content, encoding=contracts[0].source.encoding)


# Valeurs acceptées par SILVER (types définitifs, valeurs autorisées) : {table: {colonne: f(ligne)}}.
# Les autres colonnes gardent la valeur générique de sample_value (identifiants ID-00i
# communs à toutes les tables : les clés étrangères sont respectées).
SILVER_VALUES = {
    "machine": {
        "max_daily_capacity": lambda i: str(100 * i), "max_hourly_capacity_pieces": lambda i: str(10 * i),
        "criticality": lambda i: ("LOW", "MEDIUM", "HIGH")[i % 3],
    },
    "maintenance": {
        "maintenance_id": str, "maintenance_type": lambda i: ("reactive", "proactive")[i % 2],
        "duration_hours": lambda i: "1.5",
    },
    "releves_incidents": {"severity": lambda i: str(1 + i % 5), "shift": lambda i: "matin"},
    "telemetry": {"pieces_produced": lambda i: str(5 * i)},
}


def silver_overrides() -> dict[str, dict[tuple[int, str], str]]:
    """Overrides de write_sources donnant des lignes valides pour SILVER."""
    return {
        table: {(i, column): value(i) for i in range(1, ROWS + 1) for column, value in columns.items()}
        for table, columns in SILVER_VALUES.items()
    }


@pytest.fixture(scope="module")
def project(tmp_path_factory) -> Path:
    project = tmp_path_factory.mktemp("projet")
    shutil.copytree(PROJECT_ROOT / CONTRACTS_DIR, project / CONTRACTS_DIR)  # empreinte des contrats
    write_sources(project)
    return project


def bronze(engine, project, only=()):
    contract_files = {
        contract.target.table: str(CONTRACTS_DIR / f"{contract.target.table}.yml")
        for contract, _ in BRONZE_TABLES.values()
    }
    return run_bronze(engine, BRONZE_TABLES, contract_files, project, only=only)


def count(engine, sql: str, **params) -> int:
    with engine.connect() as connection:
        return connection.execute(text(sql), params).scalar_one()


def table_rows(engine, table: str) -> int:
    return count(engine, f"SELECT count(*) FROM {table}")



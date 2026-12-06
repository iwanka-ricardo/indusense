"""Point d'entrée en ligne de commande : `python -m indusense.cli <commande>`.

    make bronze                                   # toutes les sources
    uv run python -m indusense.cli bronze --table machine --table telemetry
    make silver                                   # recalcul et publication de silver.*

Code de sortie : 0 si tout a réussi (toutes les sources chargées, exécution
SILVER publiée), 1 sinon.
"""

import argparse
import logging
import os
import sys
from collections.abc import Sequence

from indusense.common.logging import configure_logging

logger = logging.getLogger("indusense")


def _bronze(args: argparse.Namespace) -> int:
    # Imports différés : `--help` ne charge ni les contrats ni la base.
    from indusense.bronze.pipeline import run_bronze
    from indusense.bronze.reports import write_reports
    from indusense.common.database import get_engine
    from indusense.contracts.bronze import load_bronze_contracts
    from indusense.db.models.bronze import BRONZE_TABLES
    from indusense.settings import get_settings

    settings = get_settings()
    project_dir = settings.project_dir
    contract_files = {
        contract.target.table: os.path.relpath(path, project_dir)
        for path, contract in load_bronze_contracts(project_dir / settings.contracts_dir).items()
    }
    result = run_bronze(get_engine(), BRONZE_TABLES, contract_files, project_dir, only=args.table or ())

    print(f"\nExécution BRONZE {result.run_id}")
    print(f"{'table':<26} {'statut':<8} {'lues':>8} {'insérées':>9} {'ignorées':>9} {'err. cast':>10}")
    for s in result.sources:
        r = s.result
        counts = (r.rows_read, r.rows_inserted, r.rows_skipped, r.cast_error_rows) if r else ("-",) * 4
        print(f"{s.table:<26} {s.status:<8} {counts[0]:>8} {counts[1]:>9} {counts[2]:>9} {counts[3]:>10}")
        if s.error:
            print(f"    -> {s.error}")

    for path in write_reports(result, project_dir / settings.artifacts_dir / "ingestion"):
        print(f"Rapport écrit : {os.path.relpath(path, project_dir)}")
    return 0 if result.ok else 1


def _silver(args: argparse.Namespace) -> int:
    from indusense.common.database import get_engine
    from indusense.db.models.bronze import BRONZE_TABLES
    from indusense.db.models.silver import SILVER_CONFIG, SILVER_TABLES
    from indusense.settings import get_settings
    from indusense.silver.pipeline import run_silver
    from indusense.silver.reports import write_reports
    from indusense.silver.transformers.anonymizer import MissingKeyError, pseudonymization_key

    settings = get_settings()
    try:
        key = pseudonymization_key(SILVER_CONFIG.anonymization, settings)
    except MissingKeyError as exc:
        logger.error("%s", exc)
        return 1
    result = run_silver(
        get_engine(), SILVER_CONFIG, BRONZE_TABLES, SILVER_TABLES,
        settings.project_dir / settings.silver_contracts_dir, key,
    )

    print(f"\nExécution SILVER {result.run_id} : {result.status}")
    if result.error:
        print(f"    -> {result.error}")
    else:
        print(f"{'table':<26} {'lues':>8} {'publiées':>9} {'quarant.':>9}  empreinte")
        for t in result.tables.values():
            print(f"{t.table:<26} {t.rows_read:>8} {t.rows_written:>9} {sum(t.quarantined.values()):>9}  "
                  f"{t.content_hash[:12]}")

    bronze = {name: contract for name, (contract, _) in BRONZE_TABLES.items()}
    for path in write_reports(result, SILVER_CONFIG, bronze, settings.project_dir / settings.artifacts_dir / "silver"):
        print(f"Rapport écrit : {os.path.relpath(path, settings.project_dir)}")
    return 0 if result.ok else 1


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="indusense", description="Pipeline de données INDUSENSE")
    parser.add_argument("-v", "--verbose", action="store_true", help="journalisation détaillée (DEBUG)")
    commands = parser.add_subparsers(dest="command", required=True)

    bronze = commands.add_parser("bronze", help="ingestion BRONZE des sources décrites par config/bronze/")
    bronze.add_argument(
        "--table", action="append", metavar="NOM",
        help="limiter à une table (répétable) ; par défaut toutes",
    )
    bronze.set_defaults(handler=_bronze)

    silver = commands.add_parser("silver", help="recalcul complet des tables silver.* depuis BRONZE")
    silver.set_defaults(handler=_silver)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    configure_logging(logging.DEBUG if args.verbose else logging.INFO)
    return args.handler(args)


if __name__ == "__main__":
    sys.exit(main())

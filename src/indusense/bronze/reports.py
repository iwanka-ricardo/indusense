"""Rapport d'ingestion et dictionnaire de données BRONZE (document §3.10).

    artifacts/ingestion/ingestion_report.json   une entrée par source : lot, volumes,
                                                doublons potentiels, manquants, erreurs
    artifacts/ingestion/data_dictionary.json    une entrée par colonne : noms, types,
                                                unité, taux de nulls, min/max…

Chaque fichier décrit le dernier état connu de chaque table : une exécution
partielle (`--table`) remplace les entrées de ses tables et conserve les autres.
Chaque entrée porte son `run_id` et son `batch_id` ; l'historique complet des
lots est dans `meta.ingestion_batches`.

Les transformations déclarées sont reprises avec `status: declared` : elles
seront exécutées en SILVER, aucune ne l'a été en BRONZE.

Données personnelles : pour une colonne `pii: true`, aucune valeur n'est
recopiée (ni min/max, ni exemple) ; seuls des comptages sont publiés.
"""

import json
import logging
from datetime import datetime
from pathlib import Path
from typing import Any

from indusense.bronze.pipeline import RunResult, SourceRun
from indusense.common.metadata import utc_now
from indusense.contracts.bronze import BronzeContract, Column
from indusense.ingestion.profiling import ColumnProfile

logger = logging.getLogger(__name__)

REPORT_FORMAT_VERSION = "1.0.0"
INGESTION_REPORT = "ingestion_report.json"
DATA_DICTIONARY = "data_dictionary.json"
TRANSFORMATIONS_NOTE = "Transformations déclarées pour SILVER : aucune n'est exécutée en BRONZE."


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _transformations(contract: BronzeContract, column: str | None = None) -> list[dict[str, Any]]:
    return [
        t.model_dump(mode="json", exclude_defaults=False)
        for t in contract.transformations
        if column is None or column in t.columns
    ]


def _run_header(run: RunResult) -> dict[str, Any]:
    return {"run_id": str(run.run_id), "code_version": run.code_version, "run_started_at": _iso(run.started_at)}


# --- Rapport d'ingestion ---------------------------------------------------------
def source_report(source: SourceRun, run: RunResult) -> dict[str, Any]:
    contract, result, profile = source.contract, source.result, source.profile
    pii = {c.name for c in contract.columns if c.pii}
    entry: dict[str, Any] = {
        **_run_header(run),
        "table": source.table,
        "status": str(source.status),
        "error": source.error,
        "warnings": source.warnings,
        "batch_id": str(source.batch_id) if source.batch_id else None,
        "ingested_at": _iso(source.started_at),
        "finished_at": _iso(source.finished_at),
        "source": {
            "file": contract.source.path,
            "format": str(contract.source.format),
            "sha256": source.source_hash,
            "size_bytes": source.source_size_bytes,
            "encoding_declared": contract.source.encoding,
            "encoding_used": source.encoding.effective_encoding if source.encoding else None,
            "bom": source.encoding.bom if source.encoding else None,
        },
        "contract": {"file": source.contract_file, "version": contract.version},
        "rows": None,
        "potential_duplicates": None,
        "missing_values": None,
        "cast_errors": None,
    }
    if result is not None:
        entry["rows"] = {"read": result.rows_read, "inserted": result.rows_inserted, "already_present": result.rows_skipped}
        entry["cast_errors"] = {
            "rows": result.cast_error_rows,
            "cells": result.cast_error_cells,
            "by_column": result.cast_errors_by_column,
        }
    if profile is not None:
        key = list(profile.natural_key)
        key_examples = (
            [] if pii & set(key)  # valeurs de clé personnelles : non publiées
            else [{"key": list(k), "row_numbers": list(rows)} for k, rows in profile.key_duplicates.examples]
        )
        entry["potential_duplicates"] = {
            "note": "Détection seulement : aucune ligne supprimée en BRONZE (décision métier en SILVER).",
            "exact": {
                "definition": "même _row_hash (contenu identique sur toutes les colonnes sources)",
                "groups": profile.exact_duplicates.groups,
                "rows": profile.exact_duplicates.rows,
                "examples": [{"row_hash": h, "row_numbers": list(rows)} for h, rows in profile.exact_duplicates.examples],
            },
            "natural_key": {
                "columns": key,
                "groups": profile.key_duplicates.groups,
                "rows": profile.key_duplicates.rows,
                "conflicts": profile.key_conflicts,
                "examples": key_examples,
            },
        }
        entry["missing_values"] = {
            "cells": profile.missing_cells,
            "by_column": {c.name: c.missing for c in profile.columns if c.missing},
        }
    entry["declared_transformations"] = {"note": TRANSFORMATIONS_NOTE, "items": _transformations(contract)}
    entry["open_questions"] = contract.open_questions
    return entry


# --- Dictionnaire de données -------------------------------------------------------
def column_entry(column: Column, profile: ColumnProfile | None, contract: BronzeContract) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "source_name": column.source_name,
        "target_name": column.name,
        "raw_name": column.raw_name,
        "declared_type": str(column.type),
        "inferred_type": None,
        "type_matches": None,
        "silver_name": column.silver_name or column.name,
        "silver_type": column.silver_type,
        "unit": column.unit,
        "nullable": column.nullable,
        "pii": column.pii,
        "description": column.description,
        "natural_key": column.name in contract.target.natural_key,
        "rows": None,
        "missing": None,
        "null_rate": None,
        "distinct": None,
        "cast_errors": None,
        "min": None,
        "max": None,
        "quality_warnings": [],
        "declared_transformations": _transformations(contract, column.name),
    }
    if profile is None:
        return entry
    entry |= {
        "inferred_type": str(profile.inferred_type) if profile.inferred_type else None,
        "type_matches": profile.type_matches,
        "rows": profile.count,
        "missing": profile.missing,
        "null_rate": round(profile.missing_rate, 6),
        "distinct": profile.distinct,
        "cast_errors": profile.invalid,
    }
    if not column.pii:
        entry |= {"min": profile.min, "max": profile.max}
    warnings = entry["quality_warnings"]
    if not column.nullable and profile.missing:
        warnings.append(f"{profile.missing} valeur(s) manquante(s) alors que le contrat déclare nullable: false")
    if profile.invalid:
        examples = "" if column.pii else f" (ex. {list(profile.invalid_examples)})"
        warnings.append(f"{profile.invalid} valeur(s) non convertible(s) en {column.type}{examples}")
    if profile.type_matches is False:
        warnings.append(f"type inféré {profile.inferred_type} différent du type déclaré {column.type}")
    return entry


def table_dictionary(source: SourceRun, run: RunResult) -> dict[str, Any]:
    contract, profile = source.contract, source.profile
    profiles = {c.name: c for c in profile.columns} if profile else {}
    return {
        **_run_header(run),
        "table": source.table,
        "description": contract.description,
        "contract": {"file": source.contract_file, "version": contract.version},
        "batch_id": str(source.batch_id) if source.batch_id else None,
        "source_file": contract.source.path,
        "natural_key": contract.target.natural_key,
        "rows": profile.row_count if profile else None,
        "columns": [column_entry(c, profiles.get(c.name), contract) for c in contract.columns],
        "declared_transformations": {"note": TRANSFORMATIONS_NOTE, "items": _transformations(contract)},
    }


# --- Écriture ------------------------------------------------------------------------
def _previous_tables(path: Path) -> dict[str, Any]:
    """Entrées des tables d'un fichier existant (conservées si non rejouées)."""
    try:
        tables = json.loads(path.read_text(encoding="utf-8")).get("tables", {})
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, AttributeError) as exc:
        logger.warning("%s illisible, il est régénéré : %s", path, exc)
        return {}
    return tables if isinstance(tables, dict) else {}


def _write(path: Path, kind: str, entries: dict[str, Any]) -> Path:
    tables = _previous_tables(path) | entries
    document = {
        "kind": kind,
        "format_version": REPORT_FORMAT_VERSION,
        "generated_at": _iso(utc_now()),
        "tables": dict(sorted(tables.items())),
    }
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(document, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    tmp.replace(path)  # remplacement atomique : jamais de fichier à moitié écrit
    return path


def write_reports(run: RunResult, directory: Path) -> list[Path]:
    """Écrit le rapport d'ingestion et le dictionnaire de données ; renvoie les chemins."""
    report = _write(
        directory / INGESTION_REPORT, "BRONZE_INGESTION_REPORT",
        {s.table: source_report(s, run) for s in run.sources},
    )
    dictionary = _write(
        directory / DATA_DICTIONARY, "BRONZE_DATA_DICTIONARY",
        {s.table: table_dictionary(s, run) for s in run.sources},
    )
    return [report, dictionary]

"""Rapport SILVER : ce qu'une exécution a lu, transformé, écarté et signalé.

    artifacts/silver/silver_report.json   rapport complet (lecture par programme) :
                                          exécution, versions, puis par table et par
                                          colonne volumes, quarantaine, indicateurs,
                                          statistiques des règles
    artifacts/silver/silver_report.md     synthèse lisible (métier, revue)

Les deux fichiers décrivent la **dernière exécution**, réussie ou non : une
exécution SILVER recalcule toutes les tables. L'historique complet est dans
`meta.silver_runs` (dont `details`) et `silver.quarantine`.

Données personnelles : le rapport ne contient que des comptages, des noms de
colonnes et des règles, jamais une valeur de ligne (pas d'exemple, pas de motif
de quarantaine, qui cite des valeurs : ils restent dans `silver.quarantine`).
"""

import json
from datetime import datetime
from pathlib import Path
from typing import Any

from indusense.common.metadata import utc_now
from indusense.contracts.bronze import BronzeContract
from indusense.contracts.silver import SilverConfig, SilverTableContract
from indusense.silver.pipeline import SilverResult, TableResult
from indusense.silver.publisher import to_json

REPORT_FORMAT_VERSION = "1.0.0"
SILVER_REPORT = "silver_report.json"
SILVER_SUMMARY = "silver_report.md"


def _iso(value: datetime | None) -> str | None:
    return value.isoformat() if value else None


def _rate(part: int | None, total: int) -> float | None:
    return round(part / total, 6) if part is not None and total else None


# --- Rapport JSON ----------------------------------------------------------------------
def column_entries(contract: SilverTableContract, table: TableResult | None) -> list[dict[str, Any]]:
    """Dictionnaire des colonnes SILVER : contrat, puis valeurs manquantes et indicateurs publiés."""
    measured = table.columns if table else {}
    entries = []
    for column in contract.columns:
        stats = measured.get(column.name, {})
        transform = column.transform
        entries.append({
            "name": column.name,
            "type": column.type,
            "nullable": column.nullable,
            "unit": column.unit,
            "sources": column.sources,
            "transform": (
                {"code": str(transform.code), "method": transform.method, "decision": transform.decision}
                if transform else None
            ),
            "description": column.description.strip(),
            "missing": stats.get("missing"),
            "null_rate": _rate(stats.get("missing"), table.rows_written) if table else None,
            "flags": stats.get("flags", {}),
        })
    return entries


def table_entry(contract: SilverTableContract, table: TableResult | None) -> dict[str, Any]:
    entry: dict[str, Any] = {
        "table": contract.qualified_table,
        "description": contract.description.strip(),
        "contract_version": contract.version,
        "primary_key": contract.target.primary_key,
        "source": table.source.as_dict() if table and table.source else None,
        "rows": None,
        "quarantined": None,
        "flags": None,
        "row_flags": None,
        "content_hash": None,
    }
    if table is not None:
        entry |= {
            "rows": {
                "read": table.rows_read, "published": table.rows_written,
                "quarantined": sum(table.quarantined.values()),
            },
            "quarantined": table.quarantined,
            "flags": table.flags,
            "row_flags": table.columns.get("_row", {}).get("flags", {}),
            "content_hash": table.content_hash,
        }
    entry["columns"] = column_entries(contract, table)
    entry["dropped"] = [{"column": d.column, "reason": d.reason.strip()} for d in contract.dropped]
    return entry


def personal_data(config: SilverConfig, bronze: dict[str, BronzeContract], result: SilverResult) -> dict[str, Any]:
    """Où sont passées les colonnes personnelles BRONZE (ADR 004, ADR 005 règle 9)."""
    entries = {}
    for name, contract in config.tables.items():
        pii = [c.name for c in bronze[contract.source.bronze_table].columns if c.pii]
        if not pii:
            continue
        dropped = {d.column for d in contract.dropped}
        entries[name] = {
            column: (
                "écartée, jamais lue par SILVER" if column in dropped
                else "pseudonymisée : " + ", ".join(
                    c.name for c in contract.columns if column in c.sources and c.transform
                )
            )
            for column in pii
        }
    removed = result.stats.get("pii_columns_removed", {})
    return {
        "columns": entries,
        "removed_after_pseudonymization": {t: cols for t, cols in removed.items() if cols},
    }


def rules(config: SilverConfig, result: SilverResult) -> dict[str, Any]:
    """Statistiques des étapes, avec la version du document de règles appliqué."""
    stats = result.stats
    return {
        "deduplication": {"document": f"deduplication@{config.deduplication.version}", "tables": stats.get("deduplication")},
        "validation": {"document": f"quality_rules@{config.quality_rules.version}", "tables": stats.get("validation")},
        "outliers": {"document": f"outliers@{config.outliers.version}", "tables": stats.get("outliers")},
        "imputation": {"document": f"imputation@{config.imputation.version}", "tables": stats.get("imputation")},
    }


def build_report(result: SilverResult, config: SilverConfig, bronze: dict[str, BronzeContract]) -> dict[str, Any]:
    return to_json({
        "kind": "SILVER_REPORT",
        "format_version": REPORT_FORMAT_VERSION,
        "generated_at": _iso(utc_now()),
        "run": {
            "run_id": str(result.run_id),
            "status": str(result.status),
            "error": result.error,
            "started_at": _iso(result.started_at),
            "finished_at": _iso(result.finished_at),
            "code_version": result.code_version,
            "config_hash": result.config_hash,
            "config_versions": result.config_versions,
            "totals": result.totals() if result.ok else None,
        },
        "tables": {
            name: table_entry(config.tables[name], result.tables.get(name)) for name in config.table_order()
        },
        "rules": rules(config, result),
        "personal_data": personal_data(config, bronze, result),
    })


# --- Synthèse Markdown -----------------------------------------------------------------
def _counts(counts: dict[str, int] | None) -> str:
    return ", ".join(f"{k} {v}" for k, v in counts.items() if v) if counts else ""


def build_summary(report: dict[str, Any]) -> str:
    run = report["run"]
    lines = [
        "# Rapport SILVER",
        "",
        f"- Exécution : `{run['run_id']}` — **{run['status']}**",
        f"- Début / fin : {run['started_at']} / {run['finished_at']}",
        f"- Code : `{run['code_version']}` ; configuration : `{run['config_hash'][:12]}`",
    ]
    if run["error"]:
        lines += ["", f"**Échec** : {run['error']}", "", "Les tables `silver.*` n'ont pas été modifiées."]
        return "\n".join(lines) + "\n"

    lines += [
        "",
        "## Tables",
        "",
        "| Table | Lues | Publiées | Quarantaine | Empreinte |",
        "|---|---:|---:|---:|---|",
    ]
    for t in report["tables"].values():
        r = t["rows"]
        lines.append(f"| {t['table']} | {r['read']} | {r['published']} | {r['quarantined']} | `{t['content_hash'][:12]}` |")

    lines += ["", "## Quarantaine (lignes écartées, par règle)", ""]
    quarantined = [(t["table"], t["quarantined"]) for t in report["tables"].values() if t["quarantined"]]
    lines += [f"- {table} : {_counts(q)}" for table, q in quarantined] or ["- aucune ligne écartée"]

    lines += ["", "## Indicateurs de qualité (lignes conservées, par colonne)", ""]
    for t in report["tables"].values():
        flagged = [(c["name"], c["flags"]) for c in t["columns"] if c["flags"]]
        if t["row_flags"]:
            flagged.append(("ligne entière", t["row_flags"]))
        for column, flags in flagged:
            lines.append(f"- {t['table']}.{column} : {_counts(flags)}")

    lines += ["", "## Valeurs manquantes publiées", ""]
    for t in report["tables"].values():
        for c in t["columns"]:
            if c["missing"]:
                lines.append(f"- {t['table']}.{c['name']} : {c['missing']} ({c['null_rate']:.2%})")

    lines += ["", "## Données personnelles", ""]
    for table, columns in report["personal_data"]["columns"].items():
        lines += [f"- {table}.{column} : {fate}" for column, fate in columns.items()]

    lines += [
        "",
        "Détail complet (versions BRONZE lues, statistiques par règle) : `silver_report.json` ;",
        "historique : `meta.silver_runs`, lignes écartées et motifs : `silver.quarantine`.",
    ]
    return "\n".join(lines) + "\n"


# --- Écriture --------------------------------------------------------------------------
def _write(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(content, encoding="utf-8")
    tmp.replace(path)  # remplacement atomique : jamais de fichier à moitié écrit
    return path


def write_reports(
    result: SilverResult, config: SilverConfig, bronze: dict[str, BronzeContract], directory: Path
) -> list[Path]:
    """Écrit le rapport JSON et sa synthèse Markdown ; renvoie les chemins."""
    report = build_report(result, config, bronze)
    return [
        _write(directory / SILVER_REPORT, json.dumps(report, indent=2, ensure_ascii=False) + "\n"),
        _write(directory / SILVER_SUMMARY, build_summary(report)),
    ]

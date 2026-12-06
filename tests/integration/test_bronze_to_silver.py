"""BRONZE -> SILVER de bout en bout, deux fois, sans donnée personnelle en aval.

Scénario de la PR (`make bronze && make silver`, deux fois) sur une base temporaire :
- deux passages donnent le même contenu SILVER (vérifié directement en base, et
  par l'empreinte enregistrée) ;
- les noms et badges d'opérateurs, présents en BRONZE, n'apparaissent nulle part
  ensuite : tables `silver.*`, `silver.quarantine`, `meta.silver_runs`, rapports ;
- le badge est remplacé par son HMAC-SHA-256 (ADR 004, ADR 005 règle 9).

Les valeurs personnelles sont des sentinelles (`SECRET-…`) faciles à rechercher
dans tout le texte d'une ligne (`ligne::text`), quelle que soit la colonne.
Infrastructure (base temporaire, sources générées) : voir conftest.py.
"""

import pandas as pd
import pytest
from sqlalchemy import text

from indusense.common.hashing import hmac_sha256
from indusense.db.models.bronze import BRONZE_TABLES
from indusense.db.models.silver import SILVER_CONFIG, SILVER_TABLES
from indusense.silver.pipeline import run_silver
from indusense.silver.reports import write_reports

from .conftest import PROJECT_ROOT, ROWS, bronze, count, silver_overrides, write_sources

pytestmark = pytest.mark.integration

KEY = "cle-de-test-bout-en-bout"
SECRET = "SECRET-"


def name(i: int) -> str:
    return f"{SECRET}NOM-{i}"


def badge(i: int) -> str:
    return f"{SECRET}BADGE-{i}"


@pytest.fixture(scope="module", autouse=True)
def sources(project):
    overrides = silver_overrides()
    for i in range(1, ROWS + 1):
        overrides["releves_incidents"] |= {(i, "operator_name"): name(i), (i, "operator_badge"): badge(i)}
    write_sources(project, overrides=overrides)


def make_silver(engine, reports_dir):
    result = run_silver(engine, SILVER_CONFIG, BRONZE_TABLES, SILVER_TABLES, PROJECT_ROOT / "config" / "silver", KEY)
    assert result.ok, result.error
    write_reports(result, SILVER_CONFIG, {n: c for n, (c, _) in BRONZE_TABLES.items()}, reports_dir)
    return result


def silver_content(engine) -> dict[str, pd.DataFrame]:
    """Contenu de chaque table SILVER hors `_run_id`, trié par clé primaire."""
    content = {}
    with engine.connect() as connection:
        for table_name, (contract, table) in SILVER_TABLES.items():
            columns = [c.name for c in table.columns if c.name != "_run_id"]
            order = ", ".join(contract.target.primary_key)
            content[table_name] = pd.read_sql(
                text(f"SELECT {', '.join(columns)} FROM {table.fullname} ORDER BY {order}"), connection
            )
    return content


def rows_containing(engine, table: str, needle: str = SECRET) -> int:
    return count(engine, f"SELECT count(*) FROM {table} AS t WHERE t::text LIKE :p", p=f"%{needle}%")


def test_bronze_puis_silver_deux_fois(engine, project, tmp_path):
    assert bronze(engine, project).ok
    first = make_silver(engine, tmp_path / "1")
    content = silver_content(engine)
    assert all(len(frame) for frame in content.values())

    replay = bronze(engine, project)  # même fichiers : aucune ligne insérée
    assert replay.ok and all(s.result.rows_inserted == 0 for s in replay.sources)
    second = make_silver(engine, tmp_path / "2")

    assert second.run_id != first.run_id
    assert {n: t.source.source_hash for n, t in second.tables.items()} == \
        {n: t.source.source_hash for n, t in first.tables.items()}
    for table_name, frame in silver_content(engine).items():  # contrôle direct, indépendant de l'empreinte
        pd.testing.assert_frame_equal(frame, content[table_name], obj=table_name)
    assert {n: t.content_hash for n, t in second.tables.items()} == {n: t.content_hash for n, t in first.tables.items()}
    assert (tmp_path / "1" / "silver_report.md").read_text(encoding="utf-8").split("## Tables")[1] == \
        (tmp_path / "2" / "silver_report.md").read_text(encoding="utf-8").split("## Tables")[1]


def test_aucune_donnee_personnelle_en_aval(engine, project, tmp_path):
    assert bronze(engine, project).ok
    result = make_silver(engine, tmp_path)

    # Les sentinelles sont bien en BRONZE : la recherche ci-dessous n'est pas vide de sens
    assert rows_containing(engine, "bronze.releves_incidents") == ROWS + 1

    for _, table in SILVER_TABLES.values():
        assert rows_containing(engine, table.fullname) == 0, table.fullname
    # La quarantaine contient des incidents (copie de la 1re ligne : clé en double)…
    assert count(
        engine, "SELECT count(*) FROM silver.quarantine WHERE run_id = :r AND target_table = 'silver.releves_incidents'",
        r=result.run_id,
    ) == 2
    # … mais aucune valeur personnelle, ni dans les valeurs ni dans les motifs
    assert rows_containing(engine, "silver.quarantine") == 0
    assert rows_containing(engine, "meta.silver_runs") == 0
    for report in tmp_path.iterdir():
        assert SECRET not in report.read_text(encoding="utf-8"), report.name

    # Pas de colonne nominative ; le badge est remplacé par son HMAC
    columns = {c.name for c in SILVER_TABLES["releves_incidents"][1].columns}
    assert not {"operator_name", "operator_badge"} & columns
    with engine.connect() as connection:
        keys = dict(connection.execute(text("SELECT incident_id, operator_key FROM silver.releves_incidents")).all())
    assert keys == {f"ID-{i:03d}": hmac_sha256(badge(i), KEY) for i in range(2, ROWS + 1)}

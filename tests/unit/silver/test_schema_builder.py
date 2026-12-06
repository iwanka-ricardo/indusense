"""Tables SILVER générées depuis les contrats : types définitifs, NOT NULL, traçabilité."""

import pytest
from pydantic import ValidationError
from sqlalchemy import CHAR, Boolean, DateTime, Double, MetaData, Numeric, SmallInteger, String, Text
from sqlalchemy.dialects.postgresql import JSONB

from indusense.contracts.silver import SilverColumn, SilverTableContract, SilverUnits
from indusense.db.models.silver import SILVER_CONFIG, SILVER_TABLES
from indusense.silver.schema_builder import TECHNICAL_COLUMNS, build_table, sql_type

UNITS = SilverUnits.model_validate({
    "version": "1.0.0", "kind": "SILVER_UNITS", "description": "d",
    "units": {"CELSIUS": {"symbol": "°C", "description": "Degré Celsius."}},
})

CONTRACT = SilverTableContract.model_validate({
    "version": "1.0.0",
    "kind": "SILVER_TABLE",
    "description": "Table de test",
    "source": {"bronze_table": "essai", "timezone": "UTC"},
    "target": {"table": "essai", "primary_key": ["code", "mesure_at"]},
    "columns": [
        {"name": "code", "type": "VARCHAR(16)", "sources": ["code"], "nullable": False, "description": "Code."},
        {
            "name": "mesure_at", "type": "TIMESTAMPTZ", "sources": ["jour"], "nullable": False,
            "transform": {"code": "STD", "method": "to_utc_v1", "reason": "UTC."}, "description": "Horodatage.",
        },
        {"name": "temperature", "type": "DOUBLE PRECISION", "sources": ["t"], "unit": "CELSIUS", "description": "Mesure."},
    ],
})


@pytest.fixture
def table():
    return build_table(CONTRACT, UNITS, MetaData())


def test_nom_schema_et_colonnes(table):
    assert (table.schema, table.name, table.comment) == ("silver", "essai", "Table de test")
    assert [c.name for c in table.columns] == [*TECHNICAL_COLUMNS, "code", "mesure_at", "temperature"]


def test_types_definitifs_et_not_null(table):
    c = table.c
    assert isinstance(c.code.type, String) and c.code.type.length == 16
    assert isinstance(c.mesure_at.type, DateTime) and c.mesure_at.type.timezone
    assert isinstance(c.temperature.type, Double)
    assert not c.code.nullable and not c.mesure_at.nullable  # SILVER impose ses contraintes
    assert c.temperature.nullable


def test_cle_primaire_du_contrat(table):
    assert [c.name for c in table.primary_key.columns] == ["code", "mesure_at"]
    assert table.primary_key.name == "pk_essai"


def test_colonnes_de_tracabilite(table):
    c = table.c
    assert not c._run_id.nullable and not c._batch_id.nullable
    assert {fk.target_fullname for fk in c._run_id.foreign_keys} == {"meta.silver_runs.run_id"}
    assert {fk.target_fullname for fk in c._batch_id.foreign_keys} == {"meta.ingestion_batches.batch_id"}
    assert isinstance(c._source_hash.type, CHAR)
    assert isinstance(c._quality_flags.type, JSONB) and c._quality_flags.type.none_as_null
    assert c._quality_flags.nullable


def test_commentaire_unite_transformation_origine(table):
    assert table.c.temperature.comment == "Mesure. [unité °C ; BRONZE : t]"
    assert table.c.mesure_at.comment == "Horodatage. [STD to_utc_v1 ; BRONZE : jour]"


@pytest.mark.parametrize(
    ("declared", "expected"),
    [
        ("TEXT", Text), ("SMALLINT", SmallInteger), ("BOOLEAN", Boolean),
        ("VARCHAR(8)", String), ("CHAR(64)", CHAR), ("NUMERIC(6,2)", Numeric),
    ],
)
def test_traduction_des_types(declared, expected):
    assert isinstance(sql_type(declared), expected)


def test_numeric_precision_et_echelle():
    numeric = sql_type("NUMERIC(6,2)")
    assert (numeric.precision, numeric.scale) == (6, 2)


@pytest.mark.parametrize("declared", ["TIMESTAMP", "FLOAT", "VARCHAR", "VARCHAR(0)", "NUMERIC(6)"])
def test_type_hors_liste_refuse_par_le_contrat(declared):
    with pytest.raises(ValidationError, match="type"):
        SilverColumn.model_validate({"name": "x", "type": declared, "sources": ["x"], "description": "d"})


def test_tables_du_projet():
    assert sorted(SILVER_TABLES) == sorted(SILVER_CONFIG.tables)
    _, telemetry = SILVER_TABLES["telemetry"]
    assert telemetry.fullname == "silver.telemetry"
    assert [c.name for c in telemetry.primary_key.columns] == ["machine_code", "measured_at"]
    _, incidents = SILVER_TABLES["releves_incidents"]
    assert "operator_name" not in incidents.c  # écartée (ADR 005 règle 9)
    assert incidents.c.operator_key.type.length == 64

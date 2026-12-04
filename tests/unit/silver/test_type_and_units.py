"""Renommage, unités, types SILVER et conversion UTC."""

import dataclasses
import shutil
from pathlib import Path

import pandas as pd
import pytest
import yaml

from indusense.common.config import ConfigError
from indusense.contracts.silver import SilverUnits, TransformCode, load_silver_contracts
from indusense.silver.transformers.base import ColumnTransformer
from indusense.silver.transformers.renamer import Renamer
from indusense.silver.transformers.type_converter import RULE, TypeConverter, convert, localize_to_utc
from indusense.silver.transformers.unit_converter import UnitConverter

from .conftest import context, frame

CONFIG = Path(__file__).resolve().parents[3] / "config"

MACHINE = dict(
    machine_code=["MACH-01", "MACH-02"],
    commissioning_date=pd.to_datetime(["2021-05-12", "2024-09-07"]).date,
    max_daily_capacity=pd.array([770.0, 800.0], dtype="Float64"),
    max_hourly_capacity_pieces=pd.array([48.0, 50.0], dtype="Float64"),
    model=["X1", "X2"], production_line=["Ligne-A", "Ligne-A"], location=["A1", "A2"],
    criticality=["MEDIUM", "LOW"],
)


def machine_without_rank():
    """Contrat machine sans criticality_rank (méthode ENC pas encore implémentée)."""
    ctx = context("machine")
    columns = [c for c in ctx.contract.columns if c.name != "criticality_rank"]
    return context("machine", columns=columns)


# --- Renommage --------------------------------------------------------------------------
def test_renommage_source_intacte():
    f, ctx = frame("machine", **MACHINE), machine_without_rank()
    Renamer().apply(f, ctx)
    assert f.data["nominal_daily_capacity"].tolist() == [770.0, 800.0]  # max_daily_capacity
    assert "max_daily_capacity" not in f.data and "max_daily_capacity" in f.source


def test_table_machine_complete():
    f, ctx = frame("machine", **MACHINE), machine_without_rank()
    for step in (Renamer(), UnitConverter(), ColumnTransformer(TransformCode.STD), TypeConverter()):
        step.apply(f, ctx)
    assert list(f.data.columns) == ["_batch_id", "_source_hash", "_row_number", *(c.name for c in ctx.contract.columns)]
    assert str(f.data["nominal_daily_capacity"].dtype) == "Int64"
    assert str(f.data["machine_code"].dtype) == "string"
    assert not f.quarantined


# --- Unités -----------------------------------------------------------------------------
def test_unites_identiques_aucune_conversion():
    f, ctx = frame("machine", **MACHINE), machine_without_rank()
    Renamer().apply(f, ctx)
    converter = UnitConverter()
    converter.apply(f, ctx)
    assert converter.converted == {}
    assert f.data["nominal_daily_capacity"].tolist() == [770.0, 800.0]


def test_conversion_declaree_appliquee():
    units = SilverUnits.model_validate({
        "version": "1.0.0", "kind": "SILVER_UNITS", "description": "d",
        "units": {u: {"symbol": u, "description": u} for u in ("PIECE_PER_DAY", "PIECE_PER_HOUR", "KPIECE_PER_DAY")},
        "conversions": [{"from": "PIECE_PER_DAY", "to": "KPIECE_PER_DAY", "factor": 0.001, "description": "milliers"}],
    })
    base = machine_without_rank()
    columns = [c.model_copy(update={"unit": "KPIECE_PER_DAY"}) if c.name == "nominal_daily_capacity" else c
               for c in base.contract.columns]
    ctx = dataclasses.replace(
        base, config=dataclasses.replace(base.config, units=units),
        contract=base.contract.model_copy(update={"columns": columns}),
    )
    f = frame("machine", **MACHINE)
    Renamer().apply(f, ctx)
    converter = UnitConverter()
    converter.apply(f, ctx)
    assert f.data["nominal_daily_capacity"].tolist() == pytest.approx([0.77, 0.8])
    assert converter.converted == {"nominal_daily_capacity": "PIECE_PER_DAY -> KPIECE_PER_DAY"}


def test_conversion_d_unite_inconnue_refusee():
    with pytest.raises(ValueError, match="unités inconnues"):
        SilverUnits.model_validate({
            "version": "1.0.0", "kind": "SILVER_UNITS", "description": "d",
            "units": {"BAR": {"symbol": "bar", "description": "b"}},
            "conversions": [{"from": "PSI", "to": "BAR", "factor": 0.0689, "description": "psi"}],
        })


def test_contrat_unite_sans_conversion_refuse(tmp_path):
    shutil.copytree(CONFIG / "silver", tmp_path / "silver")
    path = tmp_path / "silver" / "telemetry.yml"
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    next(c for c in data["columns"] if c["name"] == "pressure_bar")["unit"] = "VOLT"
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    with pytest.raises(ConfigError) as exc:
        load_silver_contracts(tmp_path / "silver", CONFIG / "bronze")
    assert any("aucune conversion BAR -> VOLT" in e for e in exc.value.errors)


# --- Types ------------------------------------------------------------------------------
def test_absent_reste_absent():
    values, failed, _ = convert(pd.Series([1.0, None, 3.0], dtype="Float64"), "INTEGER")
    assert values.tolist()[0] == 1 and values.isna().tolist() == [False, True, False]
    assert not failed.any()


@pytest.mark.parametrize(
    ("values", "sql_type", "failed"),
    [
        (["100", "abc", None], "INTEGER", [False, True, False]),  # identifiant texte -> entier
        ([12.0, 12.5], "INTEGER", [False, True]),  # pas un entier
        ([40000.0], "SMALLINT", [True]),  # hors bornes
        ([1234.567, 12345.0], "NUMERIC(6,2)", [False, True]),  # 4 chiffres avant la virgule au plus
        (["MACH-01", "MACHINE-TROP-LONGUE"], "VARCHAR(16)", [False, True]),
        (["2021-05-12", "pas une date"], "DATE", [False, True]),
    ],
)
def test_valeur_presente_non_convertible(values, sql_type, failed):
    _, mask, _ = convert(pd.Series(values), sql_type)
    assert mask.tolist() == failed


def test_numeric_arrondi_a_l_echelle():
    values, _, _ = convert(pd.Series([1.234, 1.236, 1.0]), "NUMERIC(6,2)")
    assert values.tolist() == [1.23, 1.24, 1.0]
    assert str(values.dtype) == "Float64"


def test_horodatage_sans_fuseau_refuse():
    with pytest.raises(TypeError, match="to_utc_v1"):
        convert(pd.Series(pd.to_datetime(["2026-01-01 10:00"])), "TIMESTAMPTZ")


def test_quarantaine_type_conversion():
    data = {**MACHINE, "max_hourly_capacity_pieces": pd.array([48.0, 50.5], dtype="Float64")}
    f, ctx = frame("machine", **data), machine_without_rank()
    for step in (Renamer(), UnitConverter(), TypeConverter()):
        step.apply(f, ctx)
    assert f.data["machine_code"].tolist() == ["MACH-01"]
    (row,) = f.quarantined
    assert row.rule == RULE and row.document == "machine@1.0.0"
    assert "nominal_hourly_capacity : pas un entier INTEGER" in row.reason


# --- UTC --------------------------------------------------------------------------------
def test_utc_reste_utc():
    values, invalid = localize_to_utc(pd.Series(pd.to_datetime(["2026-03-29 02:00"])), "UTC")
    assert values.iloc[0] == pd.Timestamp("2026-03-29 02:00", tz="UTC")
    assert not invalid.any()


def test_paris_vers_utc_et_changements_d_heure():
    local = pd.Series(pd.to_datetime([
        "2026-01-15 10:00",  # hiver : UTC+1
        "2026-07-15 10:00",  # été : UTC+2
        "2025-10-26 02:30",  # ambiguë (heure d'hiver : 02:30 existe deux fois)
        "2026-03-29 02:30",  # inexistante (heure d'été : on passe de 02:00 à 03:00)
        None,
    ]))
    values, invalid = localize_to_utc(local, "Europe/Paris")
    assert values.iloc[0] == pd.Timestamp("2026-01-15 09:00", tz="UTC")
    assert values.iloc[1] == pd.Timestamp("2026-07-15 08:00", tz="UTC")
    assert invalid.tolist() == [False, False, True, True, False]  # absente : pas une erreur


def test_to_utc_v1_sur_la_telemetrie():
    f = frame("telemetry", timestamp=pd.to_datetime(["2025-06-01 00:00", "2025-06-01 01:00"]))
    ColumnTransformer(TransformCode.STD).apply(f, context("telemetry"))
    assert str(f.data["measured_at"].dtype) == "datetime64[us, UTC]"
    assert not f.quarantined


def test_colonnes_dans_l_ordre_du_contrat():
    ctx = context("telemetry")
    columns = [c for c in ctx.contract.columns if c.name != "in_maintenance"]  # DERIVE pas encore implémenté
    ctx = context("telemetry", columns=columns)
    f = frame(
        "telemetry", machine_id=["MACH-01"], timestamp=pd.to_datetime(["2025-06-01 00:00"]),
        temperature_c=[46.3], pressure_bar=[199.8], voltage_mean_v=[227.4], rotation_mean_rpm=[1590.0],
        pieces_produced=[49.0],
    )
    for step in (Renamer(), UnitConverter(), ColumnTransformer(TransformCode.STD), TypeConverter()):
        step.apply(f, ctx)
    assert list(f.data.columns)[3:] == [c.name for c in columns]  # measured_at en 2e position

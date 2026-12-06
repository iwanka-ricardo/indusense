"""Imputation des séries courtes (ADR 005 règle 7, ADR 003)."""

import pandas as pd
import pytest

from indusense.silver.transformers.imputer import IMPUTED, SENSOR_GAP, Imputer
from indusense.silver.transformers.outlier_detector import OUTLIER

from .conftest import context, frame

H = pd.date_range("2025-06-01 00:00", periods=12, freq="h", tz="UTC")
NA = None


def telemetry(temperature, machines=None, maintenance=None, hours=None, outliers=()):
    n = len(temperature)
    hours = list(hours if hours is not None else H[:n])
    f = frame("telemetry", machine_id=list(machines or ["M1"] * n))
    f.data = f.data.assign(
        machine_code=list(machines or ["M1"] * n), measured_at=hours,
        temperature_c=pd.array(temperature, dtype="Float64"),
        pressure_bar=pd.array([200.0] * n, dtype="Float64"),
        voltage_mean_v=pd.array([227.0] * n, dtype="Float64"),
        rotation_mean_rpm=pd.array([1590.0] * n, dtype="Float64"),
        in_maintenance=pd.array(maintenance or [False] * n, dtype="boolean"),
    )
    f.flags.add(list(outliers), "temperature_c", OUTLIER)
    imputer = Imputer()
    imputer.apply(f, context("telemetry"))
    return f, imputer.stats["telemetry"]["temperature_c"]


def flags(f, label):
    return (f.flags.get(label) or {}).get("temperature_c")


def test_serie_courte_interpolee():
    f, stats = telemetry([40.0, NA, NA, 43.0, 44.0])
    assert f.data["temperature_c"].tolist() == pytest.approx([40.0, 41.0, 42.0, 43.0, 44.0])
    assert flags(f, 1) == [IMPUTED] and flags(f, 2) == [IMPUTED]
    assert flags(f, 0) is None  # valeur présente : ni modifiée ni signalée
    assert stats == {"missing": 2, "imputed": 2, "edge": 0, "too_long": 0, "maintenance": 0, "outlier_bound": 0}


def test_trois_heures_comblees_quatre_non():
    f, _ = telemetry([40.0, NA, NA, NA, 44.0])
    assert f.data["temperature_c"].tolist() == pytest.approx([40.0, 41.0, 42.0, 43.0, 44.0])
    f, stats = telemetry([40.0, NA, NA, NA, NA, 45.0])
    assert f.data["temperature_c"].isna().sum() == 4
    assert all(flags(f, i) == [SENSOR_GAP] for i in range(1, 5))
    assert stats["too_long"] == 4


def test_pas_d_extrapolation_en_bord_de_serie():
    f, stats = telemetry([NA, 41.0, 42.0, NA])
    assert f.data["temperature_c"].isna().tolist() == [True, False, False, True]
    assert stats["edge"] == 2 and flags(f, 0) == [SENSOR_GAP]


def test_jamais_entre_deux_machines():
    # M1 se termine par un trou, M2 commence par une valeur : pas d'interpolation entre les deux
    f, stats = telemetry([40.0, NA, 50.0], machines=["M1", "M1", "M2"], hours=[H[0], H[1], H[2]])
    assert pd.isna(f.data["temperature_c"].iloc[1])
    assert stats["edge"] == 1


def test_jamais_a_travers_une_maintenance():
    f, stats = telemetry([40.0, NA, NA, 43.0], maintenance=[False, False, True, False])
    assert f.data["temperature_c"].isna().sum() == 2
    assert stats["maintenance"] == 2


def test_borne_en_maintenance_bloque_aussi():
    f, stats = telemetry([40.0, NA, 42.0], maintenance=[True, False, False])
    assert stats["maintenance"] == 1


def test_pas_d_appui_sur_une_valeur_atypique():
    f, stats = telemetry([80.0, NA, 42.0], outliers=[0])
    assert pd.isna(f.data["temperature_c"].iloc[1])
    assert stats["outlier_bound"] == 1


def test_interpolation_selon_le_temps():
    # heure manquante dans la grille : 00h, 01h (vide), 03h -> 01h vaut v0 + 1/3 de l'écart
    f, _ = telemetry([40.0, NA, 43.0], hours=[H[0], H[1], H[3]])
    assert f.data["temperature_c"].iloc[1] == pytest.approx(41.0)


def test_ecart_de_temps_trop_grand():
    f, stats = telemetry([40.0, NA, 45.0], hours=[H[0], H[1], H[6]])  # t1 − t0 = 6 h > 4 h
    assert stats["too_long"] == 1


def test_ordre_des_lignes_indifferent():
    f, _ = telemetry([43.0, NA, 40.0], hours=[H[3], H[1], H[0]])  # lignes dans le désordre
    assert f.data.loc[1, "temperature_c"] == pytest.approx(41.0)


def test_table_sans_regle():
    f = frame("machine", machine_code=["M1"])
    Imputer().apply(f, context("machine"))
    assert len(f.flags) == 0

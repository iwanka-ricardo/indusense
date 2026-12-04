"""Valeurs atypiques : score robuste par machine, bornes physiques, jamais de suppression."""

import numpy as np
import pandas as pd
import pytest

from indusense.silver.transformers.outlier_detector import OUT_OF_BOUNDS, OUTLIER, OutlierDetector, robust_zscore

from .conftest import context, frame

MEASURES = ("temperature_c", "pressure_bar", "voltage_mean_v", "rotation_mean_rpm")


def telemetry(machines, temperature, rpm=None, pieces=None):
    n = len(machines)
    f = frame("telemetry", machine_id=list(machines))
    f.data = f.data.assign(
        machine_code=list(machines),
        temperature_c=pd.array(temperature, dtype="Float64"),
        pressure_bar=pd.array([200.0] * n, dtype="Float64"),
        voltage_mean_v=pd.array([227.0] * n, dtype="Float64"),
        rotation_mean_rpm=pd.array(rpm or [1590.0] * n, dtype="Float64"),
        pieces_produced=pd.array(pieces or [49] * n, dtype="Int64"),
    )
    detector = OutlierDetector()
    detector.apply(f, context("telemetry"))
    return f, detector.stats["telemetry"]


def normal(n, center, seed=0):
    return list(np.random.default_rng(seed).normal(center, 1.0, n).round(2))


def test_pic_signale_jamais_supprime():
    values = normal(50, 46.0) + [80.0]
    f, stats = telemetry(["M1"] * 51, values)
    assert len(f.data) == 51 and f.data["temperature_c"].iloc[50] == 80.0  # ni supprimée ni modifiée
    assert f.flags.get(50) == {"temperature_c": [OUTLIER]}
    assert stats["temperature_c"][OUTLIER] == 1


def test_score_calcule_par_machine():
    # 60 °C est normal pour M2 (machine chaude), atypique pour M1
    f, _ = telemetry(["M1"] * 30 + ["M2"] * 30 + ["M1", "M2"], normal(30, 46.0) + normal(30, 60.0, seed=1) + [60.0, 60.0])
    assert f.flags.get(60) == {"temperature_c": [OUTLIER]}
    assert f.flags.get(61) is None


def test_valeur_absente_ignoree():
    f, _ = telemetry(["M1"] * 21, normal(20, 46.0) + [None])
    assert f.flags.get(20) is None


def test_mad_nulle_ecart_moyen():
    # 9 valeurs identiques sur 10 : MAD = 0, l'écart absolu moyen prend le relais
    z = robust_zscore(pd.Series([46.0] * 9 + [50.0]))
    assert z.iloc[9] > 3.5 and z.iloc[0] == 0


def test_groupe_constant_aucun_atypique():
    assert robust_zscore(pd.Series([46.0] * 5)).isna().all()


def test_reference_mad():
    # médiane 3, écarts absolus [2, 1, 0, 1, 97] -> MAD 1 ; z(100) = 0,6745 × 97
    z = robust_zscore(pd.Series([1.0, 2.0, 3.0, 4.0, 100.0]))
    assert z.iloc[4] == pytest.approx(0.6745 * 97)


def test_bornes_physiques():
    f, stats = telemetry(["M1"] * 3, [46.0, 46.1, 46.2], rpm=[1590.0, -5.0, 1591.0], pieces=[49, 0, -1])
    assert f.flags.get(1)["rotation_mean_rpm"] == [OUTLIER, OUT_OF_BOUNDS]  # atypique et impossible
    assert f.flags.get(2) == {"pieces_produced": [OUT_OF_BOUNDS]}  # 0 pièce : valide (arrêt)
    assert stats["pieces_produced"][OUT_OF_BOUNDS] == 1


def test_pieces_jamais_testees_statistiquement():
    # capacité nominale dépassée : pas une valeur aberrante (ADR 005 règle 5)
    f, stats = telemetry(["M1"] * 21, [46.0] * 21, pieces=[49] * 20 + [114])
    assert f.flags.get(20) is None
    assert OUTLIER not in stats.get("pieces_produced", {})


def test_table_sans_regle():
    f = frame("machine", machine_code=["M1"])
    OutlierDetector().apply(f, context("machine"))
    assert len(f.flags) == 0

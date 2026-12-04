"""Fusion date + heure locale -> incident_at UTC (ADR 005 règle 1)."""

import datetime as dt

import pandas as pd
import pytest

from indusense.contracts.silver import TransformCode
from indusense.silver.transformers.base import ColumnTransformer

from .conftest import context, frame


def merge(dates, times):
    f = frame("releves_incidents", date=pd.array(dates, dtype="string"), time=pd.array(times, dtype="string"))
    ColumnTransformer(TransformCode.MERGE).apply(f, context("releves_incidents"))
    return f


def test_heure_de_paris_convertie_en_utc():
    f = merge(["2026-01-15", "2026-07-15"], ["10:23:00", "10:23:00"])
    assert f.data["incident_at"].tolist() == [
        pd.Timestamp("2026-01-15 09:23", tz="UTC"),  # hiver : UTC+1
        pd.Timestamp("2026-07-15 08:23", tz="UTC"),  # été : UTC+2
    ]
    assert not f.quarantined


def test_equipe_de_nuit_apres_minuit():
    f = merge(["2026-01-16"], ["00:06:00"])  # 00:06 à Paris = 23:06 UTC la veille
    assert f.data["incident_at"].iloc[0] == pd.Timestamp("2026-01-15 23:06", tz="UTC")


def test_heure_sans_secondes():
    f = merge(["2026-01-15"], ["10:23"])
    assert f.data["incident_at"].iloc[0] == pd.Timestamp("2026-01-15 09:23", tz="UTC")


@pytest.mark.parametrize(
    ("date", "time"),
    [
        ("2025-10-26", "02:30:00"),  # ambiguë : 02:30 existe deux fois (passage à l'heure d'hiver)
        ("2026-03-29", "02:30:00"),  # inexistante : on passe de 02:00 à 03:00 (heure d'été)
        ("2026-02-30", "10:00:00"),  # date impossible
        ("2026-01-15", "25:00:00"),  # heure impossible
    ],
)
def test_quarantaine_sans_hypothese(date, time):
    f = merge(["2026-01-15", date], ["10:00:00", time])
    assert len(f.data) == 1
    (row,) = f.quarantined
    assert (row.rule, row.document, row.row_number) == ("merge_local_datetime_v1", "releves_incidents@1.0.0", 2)
    assert row.reason.startswith("incident_at : ")


def test_partie_absente_horodatage_absent():
    f = merge(["2026-01-15", None], ["10:00:00", "11:00:00"])
    assert f.data["incident_at"].isna().tolist() == [False, True]
    assert not f.quarantined  # NOT NULL contrôlé par la validation


def test_types_python_acceptes():
    f = frame("releves_incidents", date=[dt.date(2026, 1, 15)], time=[dt.time(10, 23)])
    ColumnTransformer(TransformCode.MERGE).apply(f, context("releves_incidents"))
    assert f.data["incident_at"].iloc[0] == pd.Timestamp("2026-01-15 09:23", tz="UTC")

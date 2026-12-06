"""Colonnes dérivées : heures de maintenance, liens maintenance -> incident (ADR 005 règles 3 et 6)."""

import dataclasses

import pandas as pd

from indusense.contracts.silver import TransformCode
from indusense.silver.transformers.base import ColumnTransformer, SilverFrame

from .conftest import context, frame


def utc(text):
    return pd.Timestamp(text, tz="UTC")


def table(name, **columns):
    """Frame SILVER déjà calculé (seules les colonnes utiles)."""
    f = frame(name, **{k: v for k, v in columns.items()})
    f.data = f.data.assign(**columns)
    return f


def derive(f, name, **frames):
    ctx = dataclasses.replace(context(name), frames=frames)
    ColumnTransformer(TransformCode.DERIVE).apply(f, ctx)
    return f


MAINTENANCE = table(
    "maintenance", machine_code=["M1"], maintenance_at=[utc("2025-06-15 06:30")],
    duration_hours=pd.array([2.0], dtype="Float64"),  # 06:30 -> 08:30
)


# --- in_maintenance ---------------------------------------------------------------------
def test_heures_chevauchant_une_intervention():
    hours = pd.date_range("2025-06-15 05:00", "2025-06-15 09:00", freq="h", tz="UTC")
    f = table("telemetry", machine_code=["M1"] * 5 + ["M2"], measured_at=[*hours, hours[2]])
    derive(f, "telemetry", maintenance=MAINTENANCE)
    #               05h    06h   07h   08h   09h    M2 07h
    assert f.data["in_maintenance"].tolist() == [False, True, True, True, False, False]


def test_fin_pile_sur_l_heure():
    maintenance = table(
        "maintenance", machine_code=["M1"], maintenance_at=[utc("2025-06-15 06:00")],
        duration_hours=pd.array([1.0], dtype="Float64"),  # 06:00 -> 07:00 exactement
    )
    f = table("telemetry", machine_code=["M1", "M1"], measured_at=[utc("2025-06-15 06:00"), utc("2025-06-15 07:00")])
    derive(f, "telemetry", maintenance=maintenance)
    assert f.data["in_maintenance"].tolist() == [True, False]


def test_sans_maintenance():
    empty = table("maintenance", machine_code=pd.array([], dtype="string"), maintenance_at=pd.array([], dtype="datetime64[us, UTC]"),
                  duration_hours=pd.array([], dtype="Float64"))
    f = table("telemetry", machine_code=["M1"], measured_at=[utc("2025-06-15 06:00")])
    derive(f, "telemetry", maintenance=empty)
    assert f.data["in_maintenance"].tolist() == [False]


# --- liens maintenance -> incident ------------------------------------------------------
INCIDENTS = table(
    "releves_incidents", incident_id=["INC-1", "INC-2", "INC-3"], machine_code=["M1", "M2", "M1"],
    incident_at=[utc("2025-06-14 10:00"), utc("2025-06-15 01:00"), utc("2025-06-10 10:00")],
)


def maintenance(related, types=None, machines=None, at=None, incidents=INCIDENTS):
    n = len(related)
    f = frame("maintenance", related_incident_id=pd.array(related, dtype="string"))
    f.data = f.data.assign(
        machine_code=machines or ["M1"] * n, maintenance_at=at or [utc("2025-06-15 06:00")] * n,
        maintenance_type=types or ["REACTIVE"] * n,
    )
    return derive(f, "maintenance", releves_incidents=incidents)


def test_coherence_du_lien_saisi():
    f = maintenance(["INC-1", "INC-2", "INC-404", None])
    #                  même machine, avant | autre machine | introuvable | aucun lien
    assert f.data["incident_link_consistent"].tolist()[:3] == [True, False, False]
    assert pd.isna(f.data["incident_link_consistent"].iloc[3])


def test_incident_posterieur_incoherent():
    f = maintenance(["INC-1"], at=[utc("2025-06-14 09:00")])  # intervention avant l'incident
    assert f.data["incident_link_consistent"].tolist() == [False]


def test_incident_reconstruit_dans_les_48_h():
    f = maintenance([None, None, None], types=["REACTIVE", "PROACTIVE", "REACTIVE"],
                    at=[utc("2025-06-15 06:00"), utc("2025-06-15 06:00"), utc("2025-06-13 06:00")])
    inferred = f.data["inferred_incident_id"]
    assert inferred.iloc[0] == "INC-1"  # 20 h avant, même machine (INC-2 : autre machine)
    assert pd.isna(inferred.iloc[1])  # proactive : pas d'incident d'origine
    assert pd.isna(inferred.iloc[2])  # INC-3 est 68 h avant : hors fenêtre


def test_aucun_incident():
    """Table d'incidents vide (fichier vide ou entièrement écarté) : aucun lien, pas d'erreur."""
    empty = table(
        "releves_incidents", incident_id=pd.array([], dtype="string"), machine_code=pd.array([], dtype="string"),
        incident_at=pd.array([], dtype="datetime64[us, UTC]"),
    )
    f = maintenance(["INC-1", None], incidents=empty)
    assert f.data["incident_link_consistent"].tolist()[0] is False
    assert pd.isna(f.data["incident_link_consistent"].iloc[1])
    assert f.data["inferred_incident_id"].isna().all()


def test_table_lue_pas_encore_calculee():
    f = frame("maintenance", related_incident_id=pd.array(["INC-1"], dtype="string"))
    try:
        derive(f, "maintenance")
    except KeyError as exc:
        assert "pas encore calculée" in str(exc)
    else:
        raise AssertionError("KeyError attendue")


def test_frame_de_reference_non_modifie():
    before = INCIDENTS.data.copy()
    maintenance(["INC-1"])
    pd.testing.assert_frame_equal(INCIDENTS.data, before)
    assert isinstance(INCIDENTS, SilverFrame)

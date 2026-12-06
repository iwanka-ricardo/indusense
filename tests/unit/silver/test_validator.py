"""Validation : NOT NULL, règles de qualité, erreurs de conversion BRONZE."""

import dataclasses
import json

import pandas as pd
import pytest

from indusense.contracts.silver import QualityRule
from indusense.silver.quality_flags import ROW
from indusense.silver.validator import CAST_ERROR, NOT_NULL, PRIMARY_KEY, Validator, violations

from .conftest import context, frame


def utc(text):
    return pd.Timestamp(text, tz="UTC")


def rule(**fields):
    return QualityRule.model_validate({"id": "r", "table": "t", "action": "FLAG", "reason": "x", **fields})


def build(name, frames=None, cast_errors=None, **columns):
    n = len(next(iter(columns.values())))
    f = frame(name, _cast_errors=pd.array(cast_errors or [None] * n, dtype="string"))
    f.data = f.data.assign(**columns)
    validator = Validator()
    validator.apply(f, dataclasses.replace(context(name), frames=frames or {}))
    return f, validator.stats[name]


MACHINE = frame("machine", machine_code=["MACH-01"])
MACHINE.data = MACHINE.data.assign(machine_code=["MACH-01"])


def incidents(**changes):
    columns = dict(
        incident_id=["INC-1", "INC-2"], incident_at=[utc("2026-01-15 09:00"), utc("2026-01-15 21:30")],
        machine_code=["MACH-01", "MACH-01"], severity=pd.array([3, 4], dtype="Int64"),
        operator_key=["k1", "k2"], comment=["c", "c"], shift_code=["MORNING", "NIGHT"],
        **{t: [False, False] for t in (
            "type_surchauffe", "type_baisse_pression", "type_vibration", "type_bruit_mecanique",
            "type_surconsommation", "type_blocage_mecanique", "type_alarme_capteur", "type_arret_urgence",
            "type_defaut_qualite",
        )},
    )
    return {**columns, **changes}


# --- NOT NULL et règles -----------------------------------------------------------------
def test_ligne_valide_inchangee():
    f, stats = build("releves_incidents", {"machine": MACHINE}, **incidents())
    assert len(f.data) == 2 and not f.quarantined and len(f.flags) == 0
    assert stats["incident_severity_range"] == 0


def test_cle_primaire_en_double_groupe_en_quarantaine():
    f, stats = build("releves_incidents", {"machine": MACHINE}, **incidents(incident_id=["INC-1", "INC-1"]))
    assert f.data.empty and stats[PRIMARY_KEY] == 2
    assert {r.rule for r in f.quarantined} == {PRIMARY_KEY}
    assert f.quarantined[0].reason == "clé présente plusieurs fois : incident_id=INC-1"


def test_not_null_en_premier():
    f, stats = build("releves_incidents", {"machine": MACHINE}, **incidents(severity=pd.array([3, None], dtype="Int64")))
    (row,) = f.quarantined
    assert (row.rule, row.reason) == (NOT_NULL, "colonnes obligatoires absentes : severity")
    assert stats[NOT_NULL] == 1


def test_gravite_hors_echelle_en_quarantaine():
    f, _ = build("releves_incidents", {"machine": MACHINE}, **incidents(severity=pd.array([3, 7], dtype="Int64")))
    (row,) = f.quarantined
    assert (row.rule, row.document) == ("incident_severity_range", "quality_rules@1.0.0")
    assert row.reason == "severity=7 hors de [1, 5]"


def test_machine_inconnue_en_quarantaine():
    f, _ = build("releves_incidents", {"machine": MACHINE}, **incidents(machine_code=["MACH-01", "MACH-99"]))
    assert f.quarantined[0].reason == "machine_code=MACH-99 absent de machine"


def test_equipe_inconnue_et_creneau_signales():
    # 21:30 UTC en janvier = 22:30 à Paris : NIGHT correct ; 09:00 UTC = 10:00 : MORNING correct
    f, stats = build("releves_incidents", {"machine": MACHINE}, **incidents(shift_code=["soir", "AFTERNOON"]))
    assert not f.quarantined  # FLAG : lignes conservées
    assert f.flags.get(0) == {"shift_code": ["incident_shift_values"]}
    assert f.flags.get(1) == {ROW: ["incident_shift_hours"]}  # 22:30 n'est pas dans 14:00-22:00
    assert stats["incident_shift_values"] == 1 and stats["incident_shift_hours"] == 1


def test_production_pendant_maintenance_signalee():
    hours = [utc("2025-06-15 06:00"), utc("2025-06-15 07:00"), utc("2025-06-15 08:00")]
    f, stats = build(
        "telemetry", {"machine": MACHINE, "maintenance": frame("maintenance", x=[1])},
        machine_code=["MACH-01"] * 3, measured_at=hours,
        temperature_c=pd.array([46.0] * 3, dtype="Float64"), pressure_bar=pd.array([199.0] * 3, dtype="Float64"),
        voltage_mean_v=pd.array([227.0] * 3, dtype="Float64"), rotation_mean_rpm=pd.array([1590.0] * 3, dtype="Float64"),
        pieces_produced=pd.array([0, 49, 49], dtype="Int64"), in_maintenance=pd.array([True, True, False], dtype="boolean"),
    )
    assert f.flags.get(0) is None  # arrêt : 0 pièce, cohérent
    assert f.flags.get(1) == {"pieces_produced": ["production_during_maintenance"]}
    assert f.flags.get(2) is None  # hors maintenance
    assert stats["production_during_maintenance"] == 1


def test_erreur_de_conversion_bronze_signalee():
    errors = [None, json.dumps({"severity": "valeur non convertible"})]
    f, stats = build("releves_incidents", {"machine": MACHINE}, cast_errors=errors, **incidents())
    assert f.flags.get(1) == {"severity": [CAST_ERROR]}
    assert stats[CAST_ERROR] == 1


# --- Contrôles élémentaires -------------------------------------------------------------
@pytest.mark.parametrize(
    ("minute", "inside"),
    [("21:59", False), ("22:00", True), ("23:59", True), ("00:00", True), ("05:59", True), ("06:00", False)],
)
def test_creneau_qui_passe_minuit(minute, inside):
    r = rule(type="TIME_WINDOW", columns=["code", "at"],
             params={"timezone": "UTC", "windows": {"NIGHT": ["22:00", "06:00"]}})
    data = pd.DataFrame({"code": ["NIGHT"], "at": [utc(f"2026-01-15 {minute}")]})
    mask, _ = violations(r, data, None)
    assert mask.tolist() == [not inside]


def test_valeur_absente_jamais_en_violation():
    data = pd.DataFrame({"v": pd.array([None, 9], dtype="Int64")})
    mask, _ = violations(rule(type="RANGE", columns=["v"], params={"min": 1, "max": 5}), data, None)
    assert mask.tolist() == [False, True]

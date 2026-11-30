from datetime import UTC, date, datetime, time

import pytest

from indusense.common.types import CastError, is_missing, is_valid, parse
from indusense.contracts.bronze import ColumnType as T


@pytest.mark.parametrize("raw", [None, "", "   ", "\t"])
def test_valeurs_manquantes_donnent_none_sans_erreur(raw):
    assert is_missing(raw)
    for column_type in T:
        assert parse(raw, column_type) is None


@pytest.mark.parametrize(
    ("raw", "column_type", "expected"),
    [
        ("46.348", T.NUMBER, 46.348),
        ("-3", T.NUMBER, -3.0),
        ("+2.5", T.NUMBER, 2.5),
        (".5", T.NUMBER, 0.5),
        ("1e-3", T.NUMBER, 0.001),
        ("2025-06-01", T.DATE, date(2025, 6, 1)),
        ("05:42", T.TIME, time(5, 42)),
        ("23:59:59.5", T.TIME, time(23, 59, 59, 500000)),
        ("2025-06-01 00:00:00", T.TIMESTAMP, datetime(2025, 6, 1)),
        ("2025-06-01T13:30", T.TIMESTAMP, datetime(2025, 6, 1, 13, 30)),
        ("2025-06-15 10:00:00+00", T.TIMESTAMPTZ, datetime(2025, 6, 15, 10, tzinfo=UTC)),
        ("2025-06-15T10:00:00Z", T.TIMESTAMPTZ, datetime(2025, 6, 15, 10, tzinfo=UTC)),
        ("1", T.BOOLEAN, True),
        ("FALSE", T.BOOLEAN, False),
        ("MACH-01", T.IDENTIFIER, "MACH-01"),
        ("défaut capteur", T.TEXT, "défaut capteur"),
    ],
)
def test_valeurs_valides(raw, column_type, expected):
    assert parse(raw, column_type) == expected


@pytest.mark.parametrize(
    ("raw", "column_type"),
    [
        ("n/a", T.NUMBER),
        ("nan", T.NUMBER),
        ("inf", T.NUMBER),
        ("1_000", T.NUMBER),  # accepté par float() : refusé ici
        ("25,4", T.NUMBER),  # séparateur décimal non deviné
        (" 25.4", T.NUMBER),  # espace non retiré silencieusement
        ("1e999", T.NUMBER),  # dépassement
        ("20250601", T.DATE),  # accepté par date.fromisoformat() : refusé ici
        ("01/06/2025", T.DATE),
        ("2025-02-30", T.DATE),
        ("25:00", T.TIME),
        ("5:42", T.TIME),
        ("2025-06-15 10:00:00+00", T.TIMESTAMP),  # décalage interdit pour TIMESTAMP
        ("2025-06-15 10:00:00", T.TIMESTAMPTZ),  # décalage obligatoire pour TIMESTAMPTZ
        ("2", T.BOOLEAN),
        ("oui", T.BOOLEAN),
        ("MACH 01", T.IDENTIFIER),
    ],
)
def test_valeurs_invalides_signalees(raw, column_type):
    with pytest.raises(CastError):
        parse(raw, column_type)
    assert not is_valid(raw, column_type)


def test_le_motif_de_l_erreur_est_lisible():
    with pytest.raises(CastError, match=r"format numérique.*'n/a'"):
        parse("n/a", T.NUMBER)


def test_texte_accepte_tout():
    assert all(is_valid(v, T.TEXT) for v in ["n/a", " espaces ", "123", "€"])

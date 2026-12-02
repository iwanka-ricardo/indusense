from datetime import date

import pytest

from indusense.bronze.caster import cast_values


def test_valeurs_correctes_converties(contract):
    result = cast_values(contract.columns, ("M-01", "25.4", "2026-01-10", "Dupont"))
    assert result.typed == {"code": "M-01", "temperature": 25.4, "jour": date(2026, 1, 10), "operateur": "Dupont"}
    assert result.errors is None


@pytest.mark.parametrize("vide", ["", "   ", None])
def test_valeur_vide_donne_null_sans_erreur(contract, vide):
    result = cast_values(contract.columns, ("M-01", vide, vide, vide))
    assert result.typed["temperature"] is None
    assert result.typed["jour"] is None
    assert result.errors is None


def test_valeur_incorrecte_donne_null_et_motif(contract):
    result = cast_values(contract.columns, ("M-01", "n/a", "10/01/2026", "Dupont"))
    assert result.typed["temperature"] is None
    assert result.typed["jour"] is None
    assert set(result.errors) == {"temperature", "jour"}
    assert "n/a" in result.errors["temperature"]


def test_jamais_remplacee_par_zero(contract):
    result = cast_values(contract.columns, ("M-01", "25,4", None, None))
    assert result.typed["temperature"] is None  # et non 0 ni 25.4 deviné


def test_nombre_de_valeurs_incorrect(contract):
    with pytest.raises(ValueError, match="3 valeurs pour 4 colonnes"):
        cast_values(contract.columns, ("M-01", "1", "2026-01-10"))

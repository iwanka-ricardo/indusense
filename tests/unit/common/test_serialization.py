import pytest

from indusense.common.serialization import (
    SERIALIZATION_SCHEME,
    serialize_record,
    serialize_values,
)


def test_format_canonique():
    assert serialize_values(["MACH-01", "25.4", None]) == b'["MACH-01","25.4",null]'


def test_schema_versionne():
    assert SERIALIZATION_SCHEME == "json-array-utf8-v1"


def test_meme_valeurs_meme_octets():
    assert serialize_values(["a", None, ""]) == serialize_values(["a", None, ""])


@pytest.mark.parametrize(
    ("gauche", "droite"),
    [
        ([None], [""]),  # NULL != chaîne vide
        ([None], ["null"]),  # NULL != texte "null"
        ([""], []),  # une colonne vide != aucune colonne
        (["a,b", "c"], ["a", "b,c"]),  # séparateur dans une valeur
        (['a"', "b"], ["a", '"b']),  # guillemet dans une valeur
        (["a", "b"], ["b", "a"]),  # l'ordre des colonnes compte
        (["25.40"], ["25.4"]),  # le texte source est conservé tel quel
        (["MACH-01 "], ["MACH-01"]),  # espaces significatifs
    ],
)
def test_valeurs_differentes_octets_differents(gauche, droite):
    assert serialize_values(gauche) != serialize_values(droite)


def test_encodage_utf8_sans_echappement():
    assert serialize_values(["défaut capteur"]) == '["défaut capteur"]'.encode("utf-8")


@pytest.mark.parametrize("valeur", [25.4, 4, True, b"octets"])
def test_types_non_texte_refuses(valeur):
    with pytest.raises(TypeError, match="position 1"):
        serialize_values(["ok", valeur])


def test_record_suit_l_ordre_des_colonnes():
    record = {"b": "2", "a": "1"}
    assert serialize_record(record, ["a", "b"]) == serialize_values(["1", "2"])


def test_record_ignore_les_colonnes_non_declarees():
    record = {"a": "1", "_batch_id": "technique"}
    assert serialize_record(record, ["a"]) == serialize_values(["1"])


def test_record_colonne_manquante_refusee():
    with pytest.raises(KeyError, match="b"):
        serialize_record({"a": "1"}, ["a", "b"])

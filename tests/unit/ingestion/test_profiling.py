import pytest

from indusense.common.hashing import row_hash
from indusense.contracts.bronze import ColumnType as T
from indusense.ingestion.profiling import Profiler
from indusense.ingestion.readers.base_reader import RawRow
from indusense.ingestion.type_inference import infer_type


# --- Inférence de type -------------------------------------------------------
@pytest.mark.parametrize(
    ("values", "expected"),
    [
        (["0", "1", "1"], T.BOOLEAN),
        (["46.348", "-3", "1e3"], T.NUMBER),
        (["1", "2", "115"], T.NUMBER),  # identifiant numérique : proposé NUMBER
        (["2025-06-01", "2026-01-31"], T.DATE),
        (["05:42", "23:55"], T.TIME),
        (["2025-06-15 10:00:00+00"], T.TIMESTAMPTZ),
        (["2025-06-01 00:00:00"], T.TIMESTAMP),
        (["MACH-01", "OP9999", "INC-000001"], T.IDENTIFIER),
        (["matin", "nuit"], T.TEXT),
        (["46.3", "n/a"], T.TEXT),  # une seule valeur non numérique suffit
        (["", None, "12"], T.NUMBER),  # les manquants sont ignorés
        (["", None], None),  # aucune valeur : type inconnu
    ],
)
def test_infer_type(values, expected):
    assert infer_type(values) == expected


# --- Profilage ----------------------------------------------------------------
COLUMNS = ["machine", "heure", "temp"]
TYPES = {"machine": T.IDENTIFIER, "heure": T.TIMESTAMP, "temp": T.NUMBER}


def profil(lignes, cle=("machine", "heure")):
    rows = [RawRow(i, tuple(v)) for i, v in enumerate(lignes, start=1)]
    return Profiler(COLUMNS, TYPES, cle).add_all(rows).result()


def test_statistiques_par_colonne():
    p = profil(
        [
            ["M1", "2025-06-01 00:00:00", "46.3"],
            ["M1", "2025-06-01 01:00:00", ""],
            ["M2", "2025-06-01 00:00:00", "50"],
            ["M2", "2025-06-01 01:00:00", "n/a"],
        ]
    )
    temp = p.column("temp")
    assert p.row_count == 4
    assert (temp.missing, temp.distinct, temp.missing_rate) == (1, 4, 0.25)
    assert temp.invalid == 1 and temp.invalid_examples == ("n/a",)  # futures _cast_errors
    assert (temp.min, temp.max) == ("46.3", "50")  # valeurs valides uniquement, texte source conservé
    assert temp.inferred_type is T.TEXT and temp.type_matches is False
    assert p.missing_cells == 1


def test_min_max_numerique_et_non_lexicographique():
    p = profil([["M1", "2025-06-01 00:00:00", "9"], ["M1", "2025-06-01 01:00:00", "10"]])
    assert (p.column("temp").min, p.column("temp").max) == ("9", "10")
    assert p.column("temp").is_integer is True


def test_pas_de_min_max_pour_un_identifiant():
    p = profil([["M1", "2025-06-01 00:00:00", "1"]])
    assert p.column("machine").min is None


def test_doublons_exacts():
    ligne = ["M1", "2025-06-01 00:00:00", "46.3"]
    p = profil([ligne, ["M2", "2025-06-01 00:00:00", "1"], list(ligne)])
    assert (p.exact_duplicates.groups, p.exact_duplicates.rows) == (1, 2)
    assert p.exact_duplicates.examples[0][1] == (1, 3)
    # une copie exacte est aussi un doublon de clé, mais pas un conflit
    assert p.key_duplicates.groups == 1 and p.key_conflicts == 0


def test_conflit_de_cle_sans_doublon_exact():
    # cas réel de telemetry.csv : même machine, même heure, valeurs différentes
    p = profil([["M1", "2025-06-01 00:00:00", "46.348"], ["M1", "2025-06-01 00:00:00", "46.332"]])
    assert p.exact_duplicates.groups == 0
    assert (p.key_duplicates.groups, p.key_duplicates.rows, p.key_conflicts) == (1, 2, 1)
    assert p.key_duplicates.examples == ((("M1", "2025-06-01 00:00:00"), (1, 2)),)


def test_triplet_compte_une_fois_comme_groupe():
    lignes = [["M1", "2025-06-01 00:00:00", v] for v in ("1", "2", "3")]
    p = profil(lignes)
    assert (p.key_duplicates.groups, p.key_duplicates.rows, p.key_conflicts) == (1, 3, 1)


def test_sans_cle_naturelle():
    p = profil([["M1", "x", "1"], ["M1", "x", "1"]], cle=())
    assert p.key_duplicates.groups == 0 and p.exact_duplicates.groups == 1


def test_add_renvoie_le_row_hash():
    profiler = Profiler(COLUMNS, TYPES)
    values = ("M1", "2025-06-01 00:00:00", "46.3")
    assert profiler.add(RawRow(1, values)) == row_hash(values)


def test_cle_inconnue_refusee():
    with pytest.raises(ValueError, match="clé naturelle inconnue"):
        Profiler(COLUMNS, TYPES, ["inconnue"])


def test_nombre_de_valeurs_incorrect():
    with pytest.raises(ValueError, match="ligne 1"):
        Profiler(COLUMNS).add(RawRow(1, ("M1",)))


def test_to_dict_serialisable():
    import json

    data = profil([["M1", "2025-06-01 00:00:00", "1"]]).to_dict()
    json.dumps(data)  # ne doit pas lever
    assert data["columns"][2]["missing_rate"] == 0.0

from pathlib import Path

import pytest

from indusense.contracts.bronze import Source
from indusense.ingestion.readers.base_reader import RawRow, SourceReadError, select_columns
from indusense.ingestion.readers.csv_reader import CsvReader
from indusense.ingestion.readers.registry import get_reader
from indusense.ingestion.readers.sql_reader import SqlReader

FIXTURES = Path(__file__).resolve().parents[3] / "fixtures"


def csv_source(tmp_path, texte, nom="s.csv", encodage="utf-8", **csv):
    (tmp_path / nom).write_bytes(texte.encode(encodage))
    return Source.model_validate({"path": nom, "format": "CSV", "encoding": encodage, "csv": csv or None})


# --- CSV ---------------------------------------------------------------------
def test_csv_colonnes_et_lignes_numerotees(tmp_path):
    reader = CsvReader(csv_source(tmp_path, "a,b\n1,2\n3,4\n"), base_dir=tmp_path)
    assert reader.columns() == ["a", "b"]
    assert list(reader.rows()) == [RawRow(1, ("1", "2")), RawRow(2, ("3", "4"))]


def test_csv_valeurs_conservees_telles_quelles(tmp_path):
    texte = 'a,b,c\n" 25.40 ",,"l\'atelier, zone ""A"""\n'
    (row,) = CsvReader(csv_source(tmp_path, texte), base_dir=tmp_path).rows()
    assert row.values == (" 25.40 ", "", "l'atelier, zone \"A\"")  # vide -> "" (pas None)


def test_csv_champ_multiligne_un_seul_enregistrement(tmp_path):
    rows = list(CsvReader(csv_source(tmp_path, 'a,b\n"ligne 1\nligne 2",x\n3,y\n'), base_dir=tmp_path).rows())
    assert [r.row_number for r in rows] == [1, 2]
    assert rows[0].values[0] == "ligne 1\nligne 2"


def test_csv_options_du_contrat(tmp_path):
    src = csv_source(tmp_path, "a;b\n1;2\n", field_delimiter=";")
    assert list(CsvReader(src, base_dir=tmp_path).rows()) == [RawRow(1, ("1", "2"))]


def test_csv_sans_entete(tmp_path):
    reader = CsvReader(csv_source(tmp_path, "1,2\n3,4\n", has_header=False), base_dir=tmp_path)
    assert reader.columns() is None
    assert [r.row_number for r in reader.rows()] == [1, 2]


def test_csv_fins_de_ligne_windows(tmp_path):
    rows = list(CsvReader(csv_source(tmp_path, "a,b\r\n1,2\r\n"), base_dir=tmp_path).rows())
    assert rows == [RawRow(1, ("1", "2"))]


def test_csv_nombre_de_champs_incorrect(tmp_path):
    reader = CsvReader(csv_source(tmp_path, "a,b\n1,2\n3\n"), base_dir=tmp_path)
    with pytest.raises(SourceReadError, match="enregistrement 2 .* 1 champs au lieu de 2"):
        list(reader.rows())


def test_csv_citation_mal_fermee(tmp_path):
    with pytest.raises(SourceReadError, match="mal formé"):
        list(CsvReader(csv_source(tmp_path, 'a,b\n"1,2\n'), base_dir=tmp_path).rows())


def test_csv_encodage_incorrect(tmp_path):
    src = csv_source(tmp_path, "a\ndéfaut\n", encodage="cp1252")
    reader = CsvReader(src.model_copy(update={"encoding": "utf-8"}), base_dir=tmp_path)
    with pytest.raises(SourceReadError, match="décodage"):
        list(reader.rows())


def test_csv_bom_retire_avec_encodage_effectif(tmp_path):
    (tmp_path / "s.csv").write_bytes(b"\xef\xbb\xbfa,b\n1,2\n")
    src = Source.model_validate({"path": "s.csv", "format": "CSV"})
    assert CsvReader(src, base_dir=tmp_path).columns() == ["﻿a", "b"]  # visible si non traité
    assert CsvReader(src, base_dir=tmp_path, encoding="utf-8-sig").columns() == ["a", "b"]


def test_csv_fichier_vide(tmp_path):
    reader = CsvReader(csv_source(tmp_path, ""), base_dir=tmp_path)
    with pytest.raises(SourceReadError, match="fichier vide"):
        reader.columns()
    assert list(reader.rows()) == []


# --- SQL ---------------------------------------------------------------------
def sql_reader(table="equipement"):
    src = Source.model_validate({"path": "sql/referentiel.sql", "format": "SQL", "sql": {"table": table}})
    return SqlReader(src, base_dir=FIXTURES)


def test_sql_colonnes_de_la_table_ciblee():
    assert sql_reader().columns() == ["code", "libelle", "valeur", "actif"]


def test_sql_valeurs_brutes_et_numerotation_sur_plusieurs_insert():
    rows = list(sql_reader().rows())
    assert rows == [
        RawRow(1, ("EQ-01", "l'atelier, zone A", "2.24", "TRUE")),
        RawRow(2, ("EQ-02", "", "-3.5", "FALSE")),  # '' reste une chaîne vide
        RawRow(3, ("EQ-03", None, None, None)),  # NULL -> None
        RawRow(4, ("EQ-04", 'défaut "capteur" ; ligne 2', "1e3", "TRUE")),
    ]


def test_sql_les_autres_tables_sont_ignorees():
    assert [r.values for r in sql_reader("autre_table").rows()] == [("ne doit pas être lu",)]


def test_sql_table_absente():
    with pytest.raises(SourceReadError, match="aucun INSERT pour la table 'inconnue'"):
        sql_reader("inconnue").columns()


def test_sql_script_invalide(tmp_path):
    (tmp_path / "x.sql").write_text("INSERT INTO t (a) VALUES ('non fermé);", encoding="utf-8")
    src = Source.model_validate({"path": "x.sql", "format": "SQL", "sql": {"table": "t"}})
    with pytest.raises(SourceReadError):
        list(SqlReader(src, base_dir=tmp_path).rows())


def test_sql_insert_sans_liste_de_colonnes(tmp_path):
    (tmp_path / "x.sql").write_text("INSERT INTO t VALUES (1, 2);", encoding="utf-8")
    src = Source.model_validate({"path": "x.sql", "format": "SQL", "sql": {"table": "t"}})
    with pytest.raises(SourceReadError, match="liste de colonnes"):
        SqlReader(src, base_dir=tmp_path).columns()


# --- Registre et réalignement -------------------------------------------------
def test_registre_choisit_le_reader_selon_le_format(tmp_path):
    assert isinstance(get_reader(csv_source(tmp_path, "a\n1\n"), tmp_path), CsvReader)
    src = Source.model_validate({"path": "sql/referentiel.sql", "format": "SQL", "sql": {"table": "equipement"}})
    assert isinstance(get_reader(src, FIXTURES), SqlReader)


def test_select_columns_remet_dans_l_ordre_du_contrat():
    rows = iter([RawRow(1, ("25.4", "MACH-01", "x"))])
    aligned = list(select_columns(rows, actual=["temp", "machine", "extra"], expected=["machine", "temp"]))
    assert aligned == [RawRow(1, ("MACH-01", "25.4"))]

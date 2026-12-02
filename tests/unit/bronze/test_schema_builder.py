from sqlalchemy import CHAR, Date, Double, Integer, MetaData, Text
from sqlalchemy.dialects.postgresql import JSONB

from indusense.bronze.schema_builder import TECHNICAL_COLUMNS, build_table


def table_de(contract):
    return build_table(contract, MetaData())


def test_nom_et_schema(contract):
    table = table_de(contract)
    assert (table.schema, table.name) == ("bronze", "essai")
    assert table.comment == "Table de test"


def test_colonnes_techniques_puis_raw_et_typee_par_colonne(contract):
    names = [c.name for c in table_de(contract).columns]
    assert names == [
        *TECHNICAL_COLUMNS,
        "code_raw", "code",
        "temperature_raw", "temperature",
        "jour_raw", "jour",
        "operateur_raw", "operateur",
    ]


def test_types(contract):
    c = table_de(contract).c
    for name in ("code_raw", "temperature_raw", "jour_raw", "operateur_raw"):
        assert isinstance(c[name].type, Text), name  # valeur source d'origine : toujours du texte
    assert isinstance(c.temperature.type, Double)
    assert isinstance(c.jour.type, Date)
    assert isinstance(c._source_hash.type, CHAR)
    assert isinstance(c._row_number.type, Integer)
    assert isinstance(c._cast_errors.type, JSONB)
    assert c._cast_errors.type.none_as_null  # None -> NULL SQL, pas le JSON `null`


def test_colonnes_sources_nullables_meme_si_le_contrat_les_dit_obligatoires(contract):
    # BRONZE ne refuse aucune ligne : nullable: false est contrôlé (rapport), pas imposé
    assert table_de(contract).c.code.nullable


def test_cle_primaire_d_idempotence(contract):
    pk = table_de(contract).primary_key
    assert [c.name for c in pk.columns] == ["_source_hash", "_row_number"]
    assert pk.name == "pk_essai"


def test_lien_vers_le_lot_et_index(contract):
    table = table_de(contract)
    (fk,) = table.c._batch_id.foreign_keys
    assert fk.target_fullname == "meta.ingestion_batches.batch_id"
    assert {i.name for i in table.indexes} == {"ix_essai_row_hash", "ix_essai_batch_id"}


def test_metadonnees_dans_les_commentaires(contract):
    c = table_de(contract).c
    assert c.temperature.comment == "type déclaré NUMBER, unité CELSIUS. Mesure."
    assert "DONNÉE PERSONNELLE" in c.operateur.comment
    assert "Température" in c.temperature_raw.comment  # nom source d'origine

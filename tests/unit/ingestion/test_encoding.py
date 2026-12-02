import codecs

from indusense.ingestion.encoding import check_encoding


def ecrire(path, contenu: bytes):
    path.write_bytes(contenu)
    return path


def test_utf8_valide(tmp_path):
    r = check_encoding(ecrire(tmp_path / "a.csv", "comment\ndéfaut capteur\n".encode()), "utf-8")
    assert r.valid and not r.bom
    assert r.effective_encoding == "utf-8"


def test_bom_detecte_et_retire_a_la_lecture(tmp_path):
    r = check_encoding(ecrire(tmp_path / "a.csv", codecs.BOM_UTF8 + b"machine_id\n"), "utf-8")
    assert r.valid and r.bom
    assert r.effective_encoding == "utf-8-sig"
    assert "BOM" in r.message


def test_fichier_windows_refuse_avec_position_et_pistes(tmp_path):
    contenu = "comment\ndéfaut\n".encode("cp1252")  # 'é' = 0xE9, invalide en UTF-8
    r = check_encoding(ecrire(tmp_path / "a.csv", contenu), "utf-8")
    assert not r.valid
    assert r.error_offset == contenu.index(b"\xe9")
    assert "cp1252" in r.decodable_as
    assert "octet" in r.message


def test_erreur_detectee_au_dela_du_premier_bloc(tmp_path):
    contenu = b"a" * (3 * 1024 * 1024) + "é".encode("cp1252")
    r = check_encoding(ecrire(tmp_path / "gros.csv", contenu), "utf-8")
    assert not r.valid and r.error_offset == 3 * 1024 * 1024


def test_position_exacte_apres_un_caractere_a_cheval_sur_deux_blocs(tmp_path):
    bloc = 1024 * 1024
    debut = b"a" * (bloc - 1) + "é".encode()  # 'é' (2 octets) coupé entre le bloc 1 et le bloc 2
    contenu = debut + "é".encode("cp1252")
    r = check_encoding(ecrire(tmp_path / "a.csv", contenu), "utf-8")
    assert not r.valid and r.error_offset == len(debut)


def test_caractere_utf8_coupe_en_fin_de_fichier(tmp_path):
    r = check_encoding(ecrire(tmp_path / "a.csv", "é".encode()[:1]), "utf-8")
    assert not r.valid


def test_fichier_vide_valide(tmp_path):
    assert check_encoding(ecrire(tmp_path / "vide.csv", b""), "utf-8").valid

import pytest

from indusense.common.hashing import (
    hmac_sha256,
    record_hash,
    row_hash,
    sha256_bytes,
    sha256_file,
)

# Vecteurs de référence officiels
SHA256_VIDE = "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855"
SHA256_ABC = "ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad"  # FIPS 180-2
HMAC_RFC4231_CAS2 = "5bdcc146bf60754e6a042426089575c75a003f089d2739839dec58b964ec3843"


# --- sha256_bytes -------------------------------------------------------------
def test_sha256_vecteurs_de_reference():
    assert sha256_bytes(b"") == SHA256_VIDE
    assert sha256_bytes(b"abc") == SHA256_ABC


# --- sha256_file (_source_hash) -----------------------------------------------
def test_sha256_file_egal_au_hash_des_octets(tmp_path):
    fichier = tmp_path / "source.csv"
    fichier.write_bytes(b"abc")
    assert sha256_file(fichier) == SHA256_ABC


@pytest.mark.parametrize("chunk_size", [1, 2, 7, 1024 * 1024])
def test_sha256_file_independant_de_la_taille_des_blocs(tmp_path, chunk_size):
    contenu = b"machine_id,temperature_c\nMACH-01,46.348\n" * 1000
    fichier = tmp_path / "source.csv"
    fichier.write_bytes(contenu)
    assert sha256_file(fichier, chunk_size=chunk_size) == sha256_bytes(contenu)


def test_sha256_file_un_octet_modifie_change_le_hash(tmp_path):
    a, b = tmp_path / "a.csv", tmp_path / "b.csv"
    a.write_bytes(b"MACH-01,46.348\n")
    b.write_bytes(b"MACH-01,46.349\n")
    assert sha256_file(a) != sha256_file(b)


def test_sha256_file_sensible_aux_fins_de_ligne(tmp_path):
    unix, windows = tmp_path / "unix.csv", tmp_path / "windows.csv"
    unix.write_bytes(b"a\nb\n")
    windows.write_bytes(b"a\r\nb\r\n")
    assert sha256_file(unix) != sha256_file(windows)


def test_sha256_file_chunk_size_invalide(tmp_path):
    fichier = tmp_path / "f"
    fichier.write_bytes(b"x")
    with pytest.raises(ValueError):
        sha256_file(fichier, chunk_size=0)


# --- row_hash / record_hash (_row_hash) ---------------------------------------
def test_row_hash_format_hexadecimal():
    empreinte = row_hash(["MACH-01", "2025-06-01 00:00:00", "46.348"])
    assert len(empreinte) == 64
    assert all(c in "0123456789abcdef" for c in empreinte)


def test_row_hash_lignes_identiques_meme_hash():
    ligne = ["MACH-01", "2025-06-01 00:00:00", "46.348", "198.203"]
    assert row_hash(ligne) == row_hash(list(ligne))


def test_row_hash_lignes_proches_hash_differents():
    # Les deux premières lignes réelles de telemetry.csv : même clé, valeurs différentes
    l1 = ["MACH-01", "2025-06-01 00:00:00", "46.348", "198.203", "227.568", "1541.787", "4"]
    l2 = ["MACH-01", "2025-06-01 00:00:00", "46.332", "198.206", "227.57", "1541.76", "4"]
    assert row_hash(l1) != row_hash(l2)


def test_row_hash_null_et_vide_distincts():
    assert row_hash(["MACH-01", None]) != row_hash(["MACH-01", ""])


def test_record_hash_coherent_avec_row_hash():
    record = {"temperature_c": "46.348", "machine_id": "MACH-01"}
    assert record_hash(record, ["machine_id", "temperature_c"]) == row_hash(["MACH-01", "46.348"])


# --- hmac_sha256 (pseudonymisation SILVER) ------------------------------------
def test_hmac_vecteur_rfc4231():
    assert hmac_sha256("what do ya want for nothing?", "Jefe") == HMAC_RFC4231_CAS2


def test_hmac_stable_avec_la_meme_cle():
    assert hmac_sha256("OP9999", "cle-secrete") == hmac_sha256("OP9999", b"cle-secrete")


def test_hmac_depend_de_la_cle():
    assert hmac_sha256("OP9999", "cle-1") != hmac_sha256("OP9999", "cle-2")


def test_hmac_different_du_sha256_simple():
    assert hmac_sha256("OP9999", "cle") != sha256_bytes(b"OP9999")


@pytest.mark.parametrize("cle", ["", b""])
def test_hmac_cle_vide_refusee(cle):
    with pytest.raises(ValueError, match="PSEUDONYMIZATION_KEY"):
        hmac_sha256("OP9999", cle)

import pytest
from pydantic import BaseModel, ConfigDict

from indusense.common.config import ConfigError, load_model, load_models, read_yaml


class Exemple(BaseModel):
    model_config = ConfigDict(extra="forbid")
    nom: str
    taille: int


def ecrire(path, texte):
    path.write_text(texte, encoding="utf-8")
    return path


def test_read_yaml_dictionnaire(tmp_path):
    assert read_yaml(ecrire(tmp_path / "a.yml", "nom: x\ntaille: 3\n")) == {"nom": "x", "taille": 3}


def test_read_yaml_fichier_absent(tmp_path):
    with pytest.raises(ConfigError, match="fichier introuvable"):
        read_yaml(tmp_path / "absent.yml")


def test_read_yaml_syntaxe_invalide(tmp_path):
    with pytest.raises(ConfigError, match="YAML invalide"):
        read_yaml(ecrire(tmp_path / "a.yml", "nom: [non fermé\n"))


@pytest.mark.parametrize("texte", ["- a\n- b\n", "texte simple\n", ""])
def test_read_yaml_racine_non_dictionnaire(tmp_path, texte):
    with pytest.raises(ConfigError, match="racine du document"):
        read_yaml(ecrire(tmp_path / "a.yml", texte))


def test_read_yaml_n_execute_pas_de_code(tmp_path):
    # safe_load refuse les balises qui instancieraient des objets Python
    with pytest.raises(ConfigError, match="YAML invalide"):
        read_yaml(ecrire(tmp_path / "a.yml", "x: !!python/object/apply:os.system ['echo pirate']\n"))


def test_load_model_valide(tmp_path):
    assert load_model(ecrire(tmp_path / "a.yml", "nom: x\ntaille: 3\n"), Exemple) == Exemple(nom="x", taille=3)


def test_load_model_erreurs_localisees(tmp_path):
    with pytest.raises(ConfigError) as exc:
        load_model(ecrire(tmp_path / "a.yml", "nom: x\ntaille: grand\ninconnu: 1\n"), Exemple)
    assert exc.value.path.name == "a.yml"
    assert any(e.startswith("taille :") for e in exc.value.errors)
    assert any(e.startswith("inconnu :") for e in exc.value.errors)


def test_load_models_regroupe_les_erreurs_de_tous_les_fichiers(tmp_path):
    ecrire(tmp_path / "ok.yml", "nom: x\ntaille: 1\n")
    ecrire(tmp_path / "ko1.yml", "nom: x\n")
    ecrire(tmp_path / "ko2.yml", "taille: 1\n")
    with pytest.raises(ConfigError) as exc:
        load_models(tmp_path, Exemple)
    fichiers = {e.split(" > ")[0] for e in exc.value.errors}
    assert fichiers == {"ko1.yml", "ko2.yml"}


def test_load_models_dossier_vide(tmp_path):
    with pytest.raises(ConfigError, match="aucun fichier"):
        load_models(tmp_path, Exemple)


def test_load_models_ordre_stable(tmp_path):
    for nom in ("b.yml", "a.yml", "c.yml"):
        ecrire(tmp_path / nom, "nom: x\ntaille: 1\n")
    assert [p.name for p in load_models(tmp_path, Exemple)] == ["a.yml", "b.yml", "c.yml"]

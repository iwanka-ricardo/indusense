"""Chargement et validation de fichiers de configuration YAML.

Générique : fonctionne pour tout modèle pydantic (contrats BRONZE aujourd'hui,
règles SILVER et GOLD demain). Les erreurs sont regroupées et localisées
(fichier + chemin dans le document) pour être corrigées sans lire de trace Python.
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ValidationError


class ConfigError(Exception):
    """Configuration illisible ou invalide. `errors` liste chaque problème localisé."""

    def __init__(self, path: Path | str, errors: Iterable[str]):
        self.path = Path(path)
        self.errors = list(errors)
        details = "\n".join(f"  - {e}" for e in self.errors)
        super().__init__(f"{self.path} : configuration invalide\n{details}")


def read_yaml(path: Path | str) -> dict[str, Any]:
    """Lit un fichier YAML dont la racine doit être un dictionnaire.

    `yaml.safe_load` n'instancie aucun objet Python arbitraire.
    """
    path = Path(path)
    try:
        with path.open(encoding="utf-8") as stream:
            data = yaml.safe_load(stream)
    except FileNotFoundError:
        raise ConfigError(path, ["fichier introuvable"]) from None
    except yaml.YAMLError as exc:
        raise ConfigError(path, [f"YAML invalide : {exc}"]) from None
    if not isinstance(data, dict):
        raise ConfigError(path, ["la racine du document doit être un dictionnaire (clé: valeur)"])
    return data


def _format_validation_error(exc: ValidationError) -> list[str]:
    messages = []
    for error in exc.errors():
        location = ".".join(str(part) for part in error["loc"])
        # Un validateur peut signaler plusieurs problèmes, un par ligne.
        for line in error["msg"].removeprefix("Value error, ").splitlines():
            messages.append(f"{location} : {line}" if location else line)
    return messages


def load_model[M: BaseModel](path: Path | str, model: type[M]) -> M:
    """Lit un fichier YAML et le valide contre `model`."""
    data = read_yaml(path)
    try:
        return model.model_validate(data)
    except ValidationError as exc:
        raise ConfigError(path, _format_validation_error(exc)) from None


def load_models[M: BaseModel](
    directory: Path | str, model: type[M], pattern: str = "*.yml"
) -> dict[Path, M]:
    """Charge tous les fichiers d'un dossier ; toutes les erreurs sont rapportées ensemble."""
    directory = Path(directory)
    paths = sorted(directory.glob(pattern))
    if not paths:
        raise ConfigError(directory, [f"aucun fichier '{pattern}' trouvé"])

    loaded: dict[Path, M] = {}
    errors: list[str] = []
    for path in paths:
        try:
            loaded[path] = load_model(path, model)
        except ConfigError as exc:
            errors.extend(f"{path.name} > {e}" for e in exc.errors)
    if errors:
        raise ConfigError(directory, errors)
    return loaded

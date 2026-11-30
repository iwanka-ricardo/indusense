"""Empreintes SHA-256 et HMAC-SHA-256, indépendantes de toute source métier.

- `sha256_file`  -> `_source_hash` : identifie une version précise d'un fichier
  (calculé sur ses octets, lu par blocs pour supporter les gros fichiers).
- `row_hash`     -> `_row_hash` : identifie un contenu de ligne, à partir de la
  sérialisation stable de `indusense.common.serialization`.
- `hmac_sha256`  -> pseudonymisation stable (SILVER, opération ANO) avec une
  clé secrète, préférable à un SHA-256 avec salt public (§3.9).

Toutes les empreintes sont renvoyées en hexadécimal minuscule (64 caractères).
"""

import hashlib
import hmac
from collections.abc import Iterable, Mapping, Sequence
from pathlib import Path

from indusense.common.serialization import (
    RawValue,
    serialize_record,
    serialize_values,
)

HASH_ALGORITHM = "sha256"
DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1 Mio


def sha256_bytes(data: bytes) -> str:
    """Empreinte SHA-256 d'une suite d'octets."""
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | Path, chunk_size: int = DEFAULT_CHUNK_SIZE) -> str:
    """Empreinte SHA-256 des octets d'un fichier, lu par blocs de `chunk_size`.

    Le fichier est lu en binaire : l'empreinte ne dépend ni de l'encodage, ni
    des fins de ligne, ni de l'interprétation du contenu.
    """
    if chunk_size <= 0:
        raise ValueError("chunk_size doit être strictement positif.")
    digest = hashlib.sha256()
    with Path(path).open("rb") as stream:
        while chunk := stream.read(chunk_size):
            digest.update(chunk)
    return digest.hexdigest()


def row_hash(values: Iterable[RawValue]) -> str:
    """Empreinte d'une ligne à partir de ses valeurs sources ordonnées."""
    return sha256_bytes(serialize_values(values))


def record_hash(record: Mapping[str, RawValue], columns: Sequence[str]) -> str:
    """Empreinte d'un enregistrement {colonne: valeur} selon un ordre de colonnes explicite."""
    return sha256_bytes(serialize_record(record, columns))


def hmac_sha256(value: str, key: str | bytes) -> str:
    """Pseudonyme stable d'une valeur : HMAC-SHA-256 avec une clé secrète.

    La même valeur et la même clé donnent toujours le même pseudonyme (jointures
    possibles), mais sans la clé, il est impossible de recalculer ou vérifier
    un pseudonyme. Il s'agit d'une pseudonymisation, pas d'une anonymisation.
    """
    key_bytes = key.encode("utf-8") if isinstance(key, str) else key
    if not key_bytes:
        raise ValueError("La clé HMAC ne doit pas être vide (voir PSEUDONYMIZATION_KEY).")
    return hmac.new(key_bytes, value.encode("utf-8"), hashlib.sha256).hexdigest()

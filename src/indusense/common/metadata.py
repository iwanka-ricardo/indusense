"""Identité et versions d'une exécution du pipeline (document §6.3).

Chaque lot enregistre de quoi reproduire et expliquer un résultat :
identifiant unique, version du code (paquet + commit Git), empreinte du
contrat utilisé et convention de sérialisation des `_row_hash`.
"""

import subprocess
import uuid
from datetime import UTC, datetime
from functools import lru_cache
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path

from indusense.common.hashing import sha256_file

PACKAGE_NAME = "indusense"


def new_batch_id() -> uuid.UUID:
    """Identifiant unique d'un lot d'ingestion (une source, une exécution)."""
    return uuid.uuid4()


def utc_now() -> datetime:
    return datetime.now(UTC)


@lru_cache
def package_version() -> str:
    try:
        return version(PACKAGE_NAME)
    except PackageNotFoundError:
        return "0+unknown"


@lru_cache
def git_revision(cwd: str | None = None) -> str | None:
    """Commit Git courant, suffixé de '-dirty' si des fichiers suivis sont modifiés ; None hors Git."""
    try:
        commit = subprocess.run(
            ["git", "rev-parse", "--short=12", "HEAD"], cwd=cwd, capture_output=True, text=True, check=True
        ).stdout.strip()
        dirty = subprocess.run(
            ["git", "status", "--porcelain", "--untracked-files=no"],
            cwd=cwd, capture_output=True, text=True, check=True,
        ).stdout.strip()
    except (OSError, subprocess.CalledProcessError):
        return None
    return f"{commit}-dirty" if dirty else commit


def code_version() -> str:
    """Ex. '0.1.0+52766b1a2c3d' ; '-dirty' signale un code non commité (résultat non reproductible)."""
    revision = git_revision()
    return f"{package_version()}+{revision}" if revision else package_version()


def contract_fingerprint(path: str | Path) -> str:
    """Empreinte SHA-256 du fichier de contrat : prouve quelle règle exacte a été appliquée."""
    return sha256_file(path)

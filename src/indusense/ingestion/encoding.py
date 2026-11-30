"""Contrôle de l'encodage d'un fichier source avant sa lecture.

L'encodage est déclaré dans le contrat ; il est vérifié, jamais deviné en
silence. En cas d'échec, le rapport indique la position du premier octet
invalide et les encodages candidats sous lesquels le fichier se décode, pour
aider à corriger le contrat (ou à questionner le fournisseur).

Le BOM UTF-8 (EF BB BF) est un marqueur d'encodage, pas une donnée : il est
détecté, signalé, et les readers le retirent (encodage effectif 'utf-8-sig').
"""

import codecs
from dataclasses import dataclass, field
from pathlib import Path

DEFAULT_CANDIDATES = ("utf-8", "cp1252", "latin-1")
_CHUNK_SIZE = 1024 * 1024


@dataclass(frozen=True)
class EncodingCheck:
    declared: str
    valid: bool
    bom: bool = False
    error_offset: int | None = None
    error_reason: str | None = None
    decodable_as: tuple[str, ...] = field(default_factory=tuple)

    @property
    def effective_encoding(self) -> str:
        """Encodage à utiliser pour lire le fichier (retire le BOM s'il est présent)."""
        return "utf-8-sig" if self.bom else self.declared

    @property
    def message(self) -> str:
        if self.valid:
            return f"encodage {self.declared} vérifié" + (" (BOM UTF-8 présent)" if self.bom else "")
        hint = f" ; décodable en {list(self.decodable_as)}" if self.decodable_as else ""
        return (
            f"le fichier n'est pas en {self.declared} : octet {self.error_offset} "
            f"({self.error_reason}){hint}"
        )


def _is_utf8(encoding: str) -> bool:
    return codecs.lookup(encoding).name in {"utf-8", "utf-8-sig"}


def _first_error(path: Path, encoding: str) -> tuple[int, str] | None:
    """Décode tout le fichier par blocs ; renvoie (position, motif) de la première erreur."""
    decoder = codecs.getincrementaldecoder(encoding)(errors="strict")
    offset = 0  # octets déjà transmis au décodeur

    def position(exc: UnicodeDecodeError) -> int:
        # exc.start est relatif aux octets en attente (caractère coupé entre deux
        # blocs) suivis du bloc courant : on retranche les octets en attente.
        return offset - pending + exc.start

    with path.open("rb") as stream:
        while chunk := stream.read(_CHUNK_SIZE):
            pending = len(decoder.getstate()[0])
            try:
                decoder.decode(chunk)
            except UnicodeDecodeError as exc:
                return position(exc), exc.reason
            offset += len(chunk)
        pending = len(decoder.getstate()[0])
        try:
            decoder.decode(b"", final=True)
        except UnicodeDecodeError as exc:
            return position(exc), exc.reason
    return None


def check_encoding(
    path: str | Path, declared: str, candidates: tuple[str, ...] = DEFAULT_CANDIDATES
) -> EncodingCheck:
    path = Path(path)
    with path.open("rb") as stream:
        bom = stream.read(3) == codecs.BOM_UTF8

    error = _first_error(path, declared)
    if error is None:
        return EncodingCheck(declared=declared, valid=True, bom=bom and _is_utf8(declared))

    decodable = tuple(c for c in candidates if c != declared and _first_error(path, c) is None)
    return EncodingCheck(
        declared=declared,
        valid=False,
        bom=bom,
        error_offset=error[0],
        error_reason=error[1],
        decodable_as=decodable,
    )

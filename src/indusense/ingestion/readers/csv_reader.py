"""Lecture d'une source CSV selon les options de son contrat.

- Délimiteur, caractère de citation et présence d'en-tête viennent du contrat.
- Lecture en flux : la mémoire ne dépend pas de la taille du fichier.
- `strict=True` : une citation mal fermée est une erreur, pas une ligne devinée.
- Un enregistrement dont le nombre de champs diffère de l'en-tête interrompt la
  lecture : l'associer aux colonnes serait arbitraire.
- Les lignes entièrement vides sont ignorées par le module csv ; elles ne
  contiennent aucune donnée.
"""

import csv
from collections.abc import Iterator

from indusense.ingestion.readers.base_reader import BaseReader, RawRow, SourceReadError


class CsvReader(BaseReader):
    def _open(self):
        return self.path.open(encoding=self.encoding, newline="", errors="strict")

    def _reader(self, stream):
        options = self.source.csv_options
        return csv.reader(
            stream,
            delimiter=options.field_delimiter,
            quotechar=options.quote_char,
            strict=True,
        )

    def _decode_error(self, exc: UnicodeDecodeError) -> SourceReadError:
        return SourceReadError(f"{self.path} : décodage {self.encoding} impossible : {exc}")

    def columns(self) -> list[str] | None:
        if not self.source.csv_options.has_header:
            return None
        with self._open() as stream:
            try:
                return next(self._reader(stream))
            except StopIteration:
                raise SourceReadError(f"{self.path} : fichier vide, en-tête attendu") from None
            except UnicodeDecodeError as exc:
                # le texte est décodé par blocs : l'erreur peut survenir dès l'en-tête
                raise self._decode_error(exc) from None

    def rows(self) -> Iterator[RawRow]:
        has_header = self.source.csv_options.has_header
        with self._open() as stream:
            reader = self._reader(stream)
            expected = None
            try:
                if has_header:
                    header = next(reader, None)
                    if header is None:
                        return
                    expected = len(header)
                for number, record in enumerate(reader, start=1):
                    if expected is None:
                        expected = len(record)
                    if len(record) != expected:
                        raise SourceReadError(
                            f"{self.path} : enregistrement {number} (ligne physique {reader.line_num}) "
                            f"a {len(record)} champs au lieu de {expected}"
                        )
                    yield RawRow(number, tuple(record))
            except csv.Error as exc:
                raise SourceReadError(f"{self.path} : CSV mal formé ligne {reader.line_num} : {exc}") from None
            except UnicodeDecodeError as exc:
                raise self._decode_error(exc) from None

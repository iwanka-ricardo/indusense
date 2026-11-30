"""Association format de source -> classe de reader.

Ajouter un format (ex. Parquet, API) : écrire un reader héritant de
BaseReader, l'enregistrer ici, et ajouter la valeur à `SourceFormat`.
Le reste du pipeline ne change pas.
"""

from pathlib import Path

from indusense.contracts.bronze import Source, SourceFormat
from indusense.ingestion.readers.base_reader import BaseReader
from indusense.ingestion.readers.csv_reader import CsvReader
from indusense.ingestion.readers.sql_reader import SqlReader

_READERS: dict[SourceFormat, type[BaseReader]] = {
    SourceFormat.CSV: CsvReader,
    SourceFormat.SQL: SqlReader,
}


def register_reader(source_format: SourceFormat, reader: type[BaseReader]) -> None:
    _READERS[source_format] = reader


def get_reader(source: Source, base_dir: Path | str = ".", encoding: str | None = None) -> BaseReader:
    try:
        reader_class = _READERS[source.format]
    except KeyError:
        raise ValueError(f"aucun reader pour le format {source.format}") from None
    return reader_class(source, base_dir=base_dir, encoding=encoding)

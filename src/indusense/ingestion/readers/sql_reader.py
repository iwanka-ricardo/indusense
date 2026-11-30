"""Lecture des lignes d'une table dans un script SQL (INSERT ... VALUES).

Le script est analysé avec sqlglot, jamais exécuté : aucune base n'est
nécessaire et aucune instruction (CREATE, DROP...) n'a d'effet. Seuls les
INSERT visant la table du contrat (`source.sql.table`) sont lus, dans l'ordre
du script ; plusieurs INSERT successifs sont concaténés.

Représentation des valeurs, en texte brut :
- littéral texte ou nombre -> son contenu tel qu'écrit ('l''atelier' -> l'atelier, 2.24 -> "2.24") ;
- NULL                     -> None (absence explicite, distincte de la chaîne vide '') ;
- autre expression          -> son texte SQL (ex. TRUE, -2.5, NOW()) : rien n'est évalué.

Limite : le script est chargé en mémoire pour être analysé (adapté aux
scripts de référentiel ; un export volumineux devrait passer par un format
de type CSV).
"""

from collections.abc import Iterator

import sqlglot
from sqlglot import exp
from sqlglot.errors import SqlglotError

from indusense.ingestion.readers.base_reader import BaseReader, RawRow, SourceReadError


def _raw_value(node: exp.Expression, dialect: str) -> str | None:
    if isinstance(node, exp.Null):
        return None
    if isinstance(node, exp.Literal):
        return str(node.this)
    if isinstance(node, exp.Neg) and isinstance(node.this, exp.Literal) and not node.this.is_string:
        return f"-{node.this.this}"
    return node.sql(dialect=dialect)


def _table_name(insert: exp.Insert) -> str | None:
    target = insert.this
    table = target.this if isinstance(target, exp.Schema) else target
    return table.name.lower() if isinstance(table, exp.Table) else None


class SqlReader(BaseReader):
    def _inserts(self) -> list[exp.Insert]:
        options = self.source.sql
        assert options is not None  # garanti par la validation du contrat
        try:
            text = self.path.read_text(encoding=self.encoding, errors="strict")
        except UnicodeDecodeError as exc:
            raise SourceReadError(f"{self.path} : décodage {self.encoding} impossible : {exc}") from None
        try:
            statements = sqlglot.parse(text, read=options.dialect)
        except SqlglotError as exc:  # erreurs de découpage (TokenError) comme d'analyse (ParseError)
            raise SourceReadError(f"{self.path} : script SQL invalide : {exc}") from None
        inserts = [
            s for s in statements
            if isinstance(s, exp.Insert) and _table_name(s) == options.table.lower()
        ]
        if not inserts:
            raise SourceReadError(f"{self.path} : aucun INSERT pour la table '{options.table}'")
        return inserts

    @staticmethod
    def _insert_columns(insert: exp.Insert) -> list[str]:
        if not isinstance(insert.this, exp.Schema) or not insert.this.expressions:
            raise SourceReadError("INSERT sans liste de colonnes explicite : colonnes indéterminées")
        return [column.name for column in insert.this.expressions]

    def columns(self) -> list[str]:
        inserts = self._inserts()
        columns = self._insert_columns(inserts[0])
        for insert in inserts[1:]:
            if self._insert_columns(insert) != columns:
                raise SourceReadError(f"{self.path} : les INSERT de la table n'ont pas les mêmes colonnes")
        return columns

    def rows(self) -> Iterator[RawRow]:
        dialect = self.source.sql.dialect if self.source.sql else "postgres"
        number = 0
        for insert in self._inserts():
            width = len(self._insert_columns(insert))
            values = insert.expression
            if not isinstance(values, exp.Values):
                raise SourceReadError(f"{self.path} : INSERT sans clause VALUES non supporté")
            for row in values.expressions:
                number += 1
                cells = tuple(_raw_value(node, dialect) for node in row.expressions)
                if len(cells) != width:
                    raise SourceReadError(
                        f"{self.path} : enregistrement {number} a {len(cells)} valeurs au lieu de {width}"
                    )
                yield RawRow(number, cells)

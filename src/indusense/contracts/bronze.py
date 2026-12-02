"""Modèle du contrat BRONZE (format v2).

Un contrat décrit une source de données : comment la lire, où la charger,
quelles colonnes elle contient (types, unités, données personnelles) et quelles
transformations devront être exécutées en SILVER. Le code du pipeline ne
contient aucun nom de colonne : il lit les contrats (document §3.7).

Deux niveaux de validation :
- structure (types, champs obligatoires, valeurs autorisées) : exprimée par les
  champs pydantic et exportée en JSON Schema (`config/schema/bronze.v2.schema.json`)
  pour l'autocomplétion des fichiers YAML dans l'éditeur ;
- cohérence (une clé naturelle référence une colonne existante, une colonne
  personnelle est pseudonymisée…) : règles inter-champs de `BronzeContract`,
  non exprimables en JSON Schema.
"""

import codecs
import json
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

CONTRACT_FORMAT_VERSION = 2
JSON_SCHEMA_PATH = Path("config/schema/bronze.v2.schema.json")

# Identifiant SQL : minuscules, chiffres et "_", sans "_" initial
# (le préfixe "_" est réservé aux colonnes techniques : _batch_id, _row_hash…).
IDENTIFIER_PATTERN = r"^[a-z][a-z0-9_]*$"
RAW_SUFFIX = "_raw"

type Identifier = Annotated[
    str,
    Field(pattern=IDENTIFIER_PATTERN, max_length=59, description="Identifiant SQL en minuscules"),
]


class SourceFormat(StrEnum):
    CSV = "CSV"
    SQL = "SQL"


class ColumnType(StrEnum):
    """Type déclaré d'une colonne source (indicatif, confirmé en SILVER)."""

    TEXT = "TEXT"
    NUMBER = "NUMBER"
    DATE = "DATE"
    TIME = "TIME"
    TIMESTAMP = "TIMESTAMP"
    TIMESTAMPTZ = "TIMESTAMPTZ"
    BOOLEAN = "BOOLEAN"
    IDENTIFIER = "IDENTIFIER"


class TransformationCode(StrEnum):
    """Transformations déclarées en BRONZE, exécutées en SILVER (document §3.8)."""

    MERGE = "MERGE"  # fusionner des colonnes
    NORM = "NORM"  # normaliser
    STD = "STD"  # standardiser (noms, formats, unités)
    ENC = "ENC"  # encoder des variables catégorielles
    ANO = "ANO"  # anonymiser / pseudonymiser
    DEL = "DEL"  # dédoublonner
    IMP = "IMP"  # imputer des valeurs manquantes
    OUT = "OUT"  # traiter les valeurs aberrantes


class _StrictModel(BaseModel):
    # extra="forbid" : une clé mal orthographiée ("natual_key") est une erreur,
    # pas une option silencieusement ignorée.
    model_config = ConfigDict(extra="forbid", frozen=True)


class CsvOptions(_StrictModel):
    field_delimiter: str = Field(",", min_length=1, max_length=1)
    quote_char: str = Field('"', min_length=1, max_length=1)
    has_header: bool = True


class SqlOptions(_StrictModel):
    table: Identifier = Field(description="Table dont on extrait les INSERT dans le script SQL")
    dialect: str = "postgres"


class Source(_StrictModel):
    path: str = Field(min_length=1, description="Chemin relatif à la racine du projet")
    format: SourceFormat
    encoding: str = "utf-8"
    timezone: str | None = Field(
        None, description="Fuseau IANA des horodatages sources ; null = inconnu (aucune conversion)"
    )
    csv: CsvOptions | None = None
    sql: SqlOptions | None = None

    @field_validator("encoding")
    @classmethod
    def _known_encoding(cls, value: str) -> str:
        try:
            codecs.lookup(value)
        except LookupError:
            raise ValueError(f"encodage inconnu : {value!r}") from None
        return value

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        if value is not None and value not in available_timezones():
            raise ValueError(f"fuseau horaire IANA inconnu : {value!r}")
        return value

    @model_validator(mode="after")
    def _options_match_format(self) -> Self:
        if self.format is SourceFormat.SQL and self.sql is None:
            raise ValueError("une source SQL doit préciser 'sql.table'")
        if self.format is SourceFormat.CSV and self.sql is not None:
            raise ValueError("'sql' n'est pas autorisé pour une source CSV")
        if self.format is SourceFormat.SQL and self.csv is not None:
            raise ValueError("'csv' n'est pas autorisé pour une source SQL")
        return self

    @property
    def csv_options(self) -> CsvOptions:
        return self.csv or CsvOptions()

    def resolve(self, base_dir: Path) -> Path:
        return (base_dir / self.path).resolve()


class Target(_StrictModel):
    schema_: Identifier = Field("bronze", alias="schema")
    table: Identifier
    natural_key: list[Identifier] = Field(
        default_factory=list, description="Colonnes (target_name) identifiant un événement métier"
    )


class Column(_StrictModel):
    source_name: str = Field(min_length=1, description="Nom exact dans la source")
    target_name: Identifier | None = Field(
        None, description="Nom en BRONZE ; par défaut source_name (qui doit alors être un identifiant)"
    )
    type: ColumnType
    silver_name: Identifier | None = Field(None, description="Nom harmonisé prévu en SILVER")
    silver_type: str | None = Field(None, description="Type SQL cible prévu en SILVER")
    unit: str | None = None
    nullable: bool = True
    pii: bool = Field(False, description="Donnée personnelle : pseudonymisation (ANO) obligatoire")
    description: str | None = None

    @model_validator(mode="before")
    @classmethod
    def _default_target_name(cls, data: Any) -> Any:
        if isinstance(data, dict) and data.get("target_name") is None:
            return {**data, "target_name": data.get("source_name")}
        return data

    @property
    def name(self) -> str:
        assert self.target_name is not None  # garanti par _default_target_name
        return self.target_name

    @property
    def raw_name(self) -> str:
        return f"{self.name}{RAW_SUFFIX}"


class Transformation(_StrictModel):
    code: TransformationCode
    columns: list[Identifier] = Field(min_length=1)
    target: Identifier | None = Field(None, description="Colonne produite en SILVER, le cas échéant")
    method: str | None = Field(None, description="Méthode retenue ; null = à définir avec le métier")
    params: dict[str, Any] = Field(default_factory=dict)
    reason: str = Field(min_length=1, description="Justification (principe d'explicabilité)")
    status: Literal["declared"] = Field(
        "declared", description="Toujours 'declared' en BRONZE : la transformation n'est pas exécutée"
    )


class BronzeContract(_StrictModel):
    version: str = Field(pattern=r"^\d+\.\d+\.\d+$", description="Version sémantique du contrat")
    kind: Literal["BRONZE"]
    description: str | None = None
    source: Source
    target: Target
    columns: list[Column] = Field(min_length=1)
    transformations: list[Transformation] = Field(default_factory=list)
    open_questions: list[str] = Field(
        default_factory=list, description="Décisions métier à confirmer avant SILVER"
    )

    @model_validator(mode="after")
    def _coherence(self) -> Self:
        errors: list[str] = []
        names = [c.name for c in self.columns]
        known = set(names)

        for label, values in (("source_name", [c.source_name for c in self.columns]), ("target_name", names)):
            duplicates = sorted({v for v in values if values.count(v) > 1})
            if duplicates:
                errors.append(f"{label} en double : {duplicates}")

        collisions = sorted(known & {f"{n}{RAW_SUFFIX}" for n in names})
        if collisions:
            errors.append(f"colonnes en conflit avec un miroir '{RAW_SUFFIX}' : {collisions}")

        unknown_keys = [k for k in self.target.natural_key if k not in known]
        if unknown_keys:
            errors.append(f"natural_key référence des colonnes inconnues : {unknown_keys}")

        anonymized: set[str] = set()
        for i, t in enumerate(self.transformations):
            unknown = [c for c in t.columns if c not in known]
            if unknown:
                errors.append(f"transformations[{i}] ({t.code}) : colonnes inconnues {unknown}")
            if t.code is TransformationCode.MERGE:
                if len(t.columns) < 2 or t.target is None:
                    errors.append(f"transformations[{i}] (MERGE) : au moins 2 colonnes et un 'target'")
                elif t.target in known:
                    errors.append(f"transformations[{i}] (MERGE) : '{t.target}' existe déjà")
            if t.code is TransformationCode.ANO:
                anonymized.update(t.columns)

        pii = {c.name for c in self.columns if c.pii}
        if pii - anonymized:
            errors.append(f"colonnes personnelles sans transformation ANO : {sorted(pii - anonymized)}")
        if anonymized - pii:
            errors.append(f"ANO sur des colonnes non marquées 'pii: true' : {sorted(anonymized - pii)}")

        if errors:
            # Une erreur par ligne : ConfigError les présente séparément.
            raise ValueError("\n".join(errors))
        return self

    @property
    def qualified_table(self) -> str:
        return f"{self.target.schema_}.{self.target.table}"

    def column(self, name: str) -> Column:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)


def load_bronze_contracts(directory: Path | str) -> dict[Path, BronzeContract]:
    """Charge et valide tous les contrats d'un dossier, puis leur cohérence mutuelle."""
    from indusense.common.config import ConfigError, load_models

    contracts = load_models(directory, BronzeContract)
    errors: list[str] = []

    seen_tables: dict[str, str] = {}
    seen_sources: dict[tuple[str, str | None], str] = {}
    for path, contract in contracts.items():
        table = contract.qualified_table
        if table in seen_tables:
            errors.append(f"{path.name} et {seen_tables[table]} chargent la même table {table}")
        seen_tables[table] = path.name

        source = (contract.source.path, contract.source.sql.table if contract.source.sql else None)
        if source in seen_sources:
            errors.append(f"{path.name} et {seen_sources[source]} décrivent la même source {source}")
        seen_sources[source] = path.name

    if errors:
        raise ConfigError(directory, errors)
    return contracts


def json_schema() -> dict[str, Any]:
    """JSON Schema du contrat (structure uniquement), généré depuis le modèle."""
    schema = BronzeContract.model_json_schema(by_alias=True)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"Contrat BRONZE v{CONTRACT_FORMAT_VERSION}",
        **{k: v for k, v in schema.items() if k != "title"},
    }


def render_json_schema() -> str:
    return json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    # `make schemas` : régénère le JSON Schema à partir du modèle (source de vérité).
    JSON_SCHEMA_PATH.write_text(render_json_schema(), encoding="utf-8")
    print(f"JSON Schema écrit : {JSON_SCHEMA_PATH}")

"""Modèle du contrat SILVER (format v1).

Le dossier `config/silver/` contient deux familles de documents, distinguées par
leur champ `kind` :

- **contrats de table** (`SILVER_TABLE`, un par table) : le schéma de la table
  SILVER — chaque colonne, sa ou ses colonnes BRONZE d'origine, la transformation
  appliquée (méthode versionnée, justification, décision de référence) et les
  colonnes BRONZE volontairement écartées ;
- **règles** (un document de chaque sorte) : paramètres des traitements, lus par
  les transformers — unités, pseudonymisation, dédoublonnage, imputation, valeurs
  aberrantes, règles de qualité.

Comme pour BRONZE, deux niveaux de validation :
- structure : champs pydantic, exportés en JSON Schema
  (`config/schema/silver.v1.schema.json`) pour l'autocomplétion des YAML ;
- cohérence : à l'intérieur d'un document (validateurs des modèles), puis entre
  documents et avec les contrats BRONZE (`load_silver_contracts`) — aucune
  colonne BRONZE perdue sans justification, aucune donnée personnelle reprise
  sans pseudonymisation, aucune règle sur une colonne inexistante.

Les décisions métier sont tracées dans docs/decisions/005-regles-metier-silver.md.
"""

import json
import re
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Any, Literal, Self
from zoneinfo import available_timezones

from pydantic import BaseModel, ConfigDict, Field, RootModel, field_validator, model_validator

from indusense.contracts.bronze import BronzeContract, ColumnType, Identifier

CONTRACT_FORMAT_VERSION = 1
JSON_SCHEMA_PATH = Path("config/schema/silver.v1.schema.json")

# Méthode de transformation : nom versionné, ex. "to_utc_v1". Changer le
# comportement d'une méthode impose un nouveau suffixe (et un recalcul SILVER).
METHOD_PATTERN = r"^[a-z][a-z0-9_]*_v\d+$"
# Types SQL autorisés pour une colonne SILVER (traduits par silver/schema_builder.py).
# Horodatages : toujours TIMESTAMPTZ (UTC, ADR 005 règle 1), jamais TIMESTAMP sans fuseau.
SQL_TYPE_PATTERN = (
    r"^(TEXT|SMALLINT|INTEGER|BIGINT|DOUBLE PRECISION|BOOLEAN|DATE|TIMESTAMPTZ"
    r"|VARCHAR\([1-9]\d*\)|CHAR\([1-9]\d*\)|NUMERIC\([1-9]\d*,\d+\))$"
)
UNIT_PATTERN = r"^[A-Z][A-Z_]*$"
HOUR_MINUTE = re.compile(r"^([01]\d|2[0-3]):[0-5]\d$")

type Version = Annotated[str, Field(pattern=r"^\d+\.\d+\.\d+$", description="Version sémantique")]
type Method = Annotated[str, Field(pattern=METHOD_PATTERN, description="Méthode versionnée (ex. to_utc_v1)")]
type Reason = Annotated[str, Field(min_length=1, description="Justification (principe d'explicabilité)")]
type Decision = Annotated[str | None, Field(description="Décision de référence, ex. 'ADR 005 règle 4'")]


def _check_timezone(value: str | None) -> str | None:
    if value is not None and value not in available_timezones():
        raise ValueError(f"fuseau horaire IANA inconnu : {value!r}")
    return value


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


# --- Contrat de table --------------------------------------------------------------
class VersionPolicy(StrEnum):
    """Version BRONZE lue par SILVER (décisions 001 et 005, règle 12)."""

    LATEST_SUCCESS = "LATEST_SUCCESS"  # dernier lot SUCCESS ayant inséré des lignes


class TransformCode(StrEnum):
    """Transformations exécutées en SILVER (codes BRONZE §3.8 + DERIVE).

    DEL, IMP et OUT agissent sur les lignes, pas sur une colonne : ils sont
    paramétrés par les documents de règles (deduplication, imputation, outliers).
    """

    STD = "STD"  # standardiser (format, fuseau)
    MERGE = "MERGE"  # fusionner plusieurs colonnes en une
    NORM = "NORM"  # normaliser un texte
    ENC = "ENC"  # encoder une variable catégorielle
    ANO = "ANO"  # pseudonymiser (document anonymization)
    DERIVE = "DERIVE"  # calculer une colonne (éventuellement à partir d'autres tables)


class Transform(_StrictModel):
    code: TransformCode
    method: Method
    params: dict[str, Any] = Field(default_factory=dict)
    reason: Reason
    decision: Decision = None


class SilverColumn(_StrictModel):
    name: Identifier
    type: str = Field(
        pattern=SQL_TYPE_PATTERN,
        description="Type SQL : TEXT, VARCHAR(n), CHAR(n), SMALLINT, INTEGER, BIGINT, NUMERIC(p,s), "
        "DOUBLE PRECISION, BOOLEAN, DATE, TIMESTAMPTZ",
    )
    sources: list[Identifier] = Field(
        default_factory=list, description="Colonnes BRONZE d'origine (target_name)"
    )
    transform: Transform | None = Field(
        None, description="null = copie de l'unique colonne source (renommée si besoin), typée"
    )
    nullable: bool = True
    unit: str | None = Field(None, pattern=UNIT_PATTERN, description="Code du document units")
    description: str = Field(min_length=1)

    @model_validator(mode="after")
    def _origin(self) -> Self:
        code = self.transform.code if self.transform else None
        if code is None and len(self.sources) != 1:
            raise ValueError(f"{self.name} : une copie exige exactement une colonne source")
        if code is TransformCode.MERGE and len(self.sources) < 2:
            raise ValueError(f"{self.name} : MERGE exige au moins deux colonnes sources")
        if code in {TransformCode.STD, TransformCode.NORM, TransformCode.ENC, TransformCode.ANO} and len(
            self.sources
        ) != 1:
            raise ValueError(f"{self.name} : {code} exige exactement une colonne source")
        return self


class SilverSource(_StrictModel):
    bronze_table: Identifier
    version_policy: VersionPolicy = VersionPolicy.LATEST_SUCCESS
    timezone: str | None = Field(
        None, description="Fuseau IANA des horodatages sources sans fuseau (obligatoire s'il y en a)"
    )

    @field_validator("timezone")
    @classmethod
    def _known_timezone(cls, value: str | None) -> str | None:
        return _check_timezone(value)


class SilverTarget(_StrictModel):
    schema_: Literal["silver"] = Field("silver", alias="schema")
    table: Identifier
    primary_key: list[Identifier] = Field(min_length=1)


class DroppedColumn(_StrictModel):
    column: Identifier = Field(description="Colonne BRONZE non reprise en SILVER")
    reason: Reason
    decision: Decision = None


class SilverTableContract(_StrictModel):
    version: Version
    kind: Literal["SILVER_TABLE"]
    description: str = Field(min_length=1)
    source: SilverSource
    target: SilverTarget
    columns: list[SilverColumn] = Field(min_length=1)
    dropped: list[DroppedColumn] = Field(default_factory=list)

    @model_validator(mode="after")
    def _coherence(self) -> Self:
        errors: list[str] = []
        names = [c.name for c in self.columns]
        duplicates = sorted({n for n in names if names.count(n) > 1})
        if duplicates:
            errors.append(f"colonnes en double : {duplicates}")
        for key in self.target.primary_key:
            if key not in names:
                errors.append(f"primary_key référence une colonne inconnue : {key}")
            elif self.column(key).nullable:
                errors.append(f"colonne de clé primaire nullable : {key}")
        used = {s for c in self.columns for s in c.sources}
        dropped = [d.column for d in self.dropped]
        both = sorted(used & set(dropped))
        if both:
            errors.append(f"colonnes à la fois reprises et écartées : {both}")
        if errors:
            raise ValueError("\n".join(errors))
        return self

    @property
    def table(self) -> str:
        return self.target.table

    @property
    def qualified_table(self) -> str:
        return f"{self.target.schema_}.{self.target.table}"

    def column(self, name: str) -> SilverColumn:
        for c in self.columns:
            if c.name == name:
                return c
        raise KeyError(name)


# --- Documents de règles -----------------------------------------------------------
class Unit(_StrictModel):
    symbol: str = Field(min_length=1)
    description: str = Field(min_length=1)


class UnitConversion(_StrictModel):
    """Conversion affine : valeur SILVER = valeur BRONZE × factor + offset."""

    from_: str = Field(alias="from", pattern=UNIT_PATTERN, description="Unité BRONZE")
    to: str = Field(pattern=UNIT_PATTERN, description="Unité SILVER")
    factor: float
    offset: float = 0.0
    description: str = Field(min_length=1)

    @field_validator("factor")
    @classmethod
    def _non_zero(cls, value: float) -> float:
        if value == 0:
            raise ValueError("factor ne peut pas être nul")
        return value


class SilverUnits(_StrictModel):
    version: Version
    kind: Literal["SILVER_UNITS"]
    description: str = Field(min_length=1)
    units: dict[Annotated[str, Field(pattern=UNIT_PATTERN)], Unit] = Field(min_length=1)
    conversions: list[UnitConversion] = Field(
        default_factory=list, description="Conversions BRONZE -> SILVER ; aucune en v1 (unités identiques)"
    )

    @model_validator(mode="after")
    def _known_units(self) -> Self:
        errors: list[str] = []
        pairs = [(c.from_, c.to) for c in self.conversions]
        for source, target in pairs:
            unknown = sorted({source, target} - self.units.keys())
            if unknown:
                errors.append(f"conversion {source} -> {target} : unités inconnues {unknown}")
            if source == target:
                errors.append(f"conversion {source} -> {target} : unités identiques")
        duplicates = sorted({p for p in pairs if pairs.count(p) > 1})
        if duplicates:
            errors.append(f"conversions en double : {duplicates}")
        if errors:
            raise ValueError("\n".join(errors))
        return self

    def conversion(self, source: str, target: str) -> UnitConversion | None:
        return next((c for c in self.conversions if (c.from_, c.to) == (source, target)), None)


class AnonymizationAction(StrEnum):
    PSEUDONYMIZE = "PSEUDONYMIZE"  # HMAC de la valeur, dans la colonne `target`
    DROP = "DROP"  # colonne non reprise en SILVER


class AnonymizationRule(_StrictModel):
    table: Identifier = Field(description="Table SILVER")
    column: Identifier = Field(description="Colonne BRONZE personnelle (pii: true)")
    action: AnonymizationAction
    target: Identifier | None = Field(None, description="Colonne SILVER produite (PSEUDONYMIZE)")
    reason: Reason
    decision: Decision = None

    @model_validator(mode="after")
    def _target(self) -> Self:
        if self.action is AnonymizationAction.PSEUDONYMIZE and self.target is None:
            raise ValueError(f"{self.column} : PSEUDONYMIZE exige une colonne 'target'")
        if self.action is AnonymizationAction.DROP and self.target is not None:
            raise ValueError(f"{self.column} : DROP n'admet pas de 'target'")
        return self


class SilverAnonymization(_StrictModel):
    version: Version
    kind: Literal["SILVER_ANONYMIZATION"]
    description: str = Field(min_length=1)
    method: Literal["hmac_sha256_v1"] = Field(description="Décision 004")
    key_env: str = Field(pattern=r"^[A-Z][A-Z0-9_]*$", description="Variable d'environnement de la clé")
    rules: list[AnonymizationRule] = Field(min_length=1)


class RowAction(StrEnum):
    FLAG = "FLAG"  # ligne conservée, indicateur dans _quality_flags
    QUARANTINE = "QUARANTINE"  # ligne retirée de la table, conservée dans silver.quarantine


class DeduplicationRule(_StrictModel):
    table: Identifier
    key: list[Identifier] = Field(min_length=1)
    keep: Literal["FIRST"] = Field(description="FIRST : plus petit _row_number de la version BRONZE")
    tolerances: dict[Identifier, Annotated[float, Field(ge=0)]] = Field(
        default_factory=dict, description="Écart maximal toléré entre lignes d'une même clé, par colonne"
    )
    on_exceed: Literal["QUARANTINE"] = Field(description="Traitement du groupe si une tolérance est dépassée")
    reason: Reason
    decision: Decision = None


class SilverDeduplication(_StrictModel):
    version: Version
    kind: Literal["SILVER_DEDUPLICATION"]
    description: str = Field(min_length=1)
    rules: list[DeduplicationRule] = Field(min_length=1)


class ImputationRule(_StrictModel):
    table: Identifier
    columns: list[Identifier] = Field(min_length=1)
    partition_by: list[Identifier] = Field(min_length=1)
    order_by: Identifier
    method: Literal["linear_time_v1"]
    max_gap_hours: int = Field(gt=0, description="Séries plus longues : NULL + indicateur SENSOR_GAP")
    barrier: Identifier | None = Field(None, description="Colonne BOOLEAN à travers laquelle on n'impute jamais")
    reason: Reason
    decision: Decision = None


class SilverImputation(_StrictModel):
    version: Version
    kind: Literal["SILVER_IMPUTATION"]
    description: str = Field(min_length=1)
    rules: list[ImputationRule] = Field(min_length=1)


class Bounds(_StrictModel):
    min: float | None = None
    max: float | None = None

    @model_validator(mode="after")
    def _order(self) -> Self:
        if self.min is None and self.max is None:
            raise ValueError("au moins une borne (min ou max)")
        if self.min is not None and self.max is not None and self.min > self.max:
            raise ValueError(f"min ({self.min}) > max ({self.max})")
        return self


class OutlierRule(_StrictModel):
    table: Identifier
    columns: list[Identifier] = Field(min_length=1, description="Colonnes soumises à la détection statistique")
    partition_by: list[Identifier] = Field(default_factory=list)
    method: Literal["robust_zscore_mad_v1"]
    threshold: float = Field(gt=0)
    bounds: dict[Identifier, Bounds] = Field(
        default_factory=dict, description="Bornes physiques certaines (indicateur OUT_OF_BOUNDS)"
    )
    action: Literal["FLAG"] = Field(description="Toujours FLAG : jamais de suppression (ADR 005 règle 8)")
    reason: Reason
    decision: Decision = None


class SilverOutliers(_StrictModel):
    version: Version
    kind: Literal["SILVER_OUTLIERS"]
    description: str = Field(min_length=1)
    rules: list[OutlierRule] = Field(min_length=1)


class CheckType(StrEnum):
    RANGE = "RANGE"  # params : min et/ou max
    ALLOWED_VALUES = "ALLOWED_VALUES"  # params : values
    FOREIGN_KEY = "FOREIGN_KEY"  # params : table, columns
    TIME_WINDOW = "TIME_WINDOW"  # columns : [code, horodatage] ; params : timezone, windows


class QualityRule(_StrictModel):
    id: Identifier = Field(description="Identifiant, utilisé comme indicateur dans _quality_flags")
    table: Identifier
    type: CheckType
    columns: list[Identifier] = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)
    when: dict[Identifier, Any] = Field(
        default_factory=dict, description="Contrôle limité aux lignes où ces colonnes valent ces valeurs"
    )
    action: RowAction
    reason: Reason
    decision: Decision = None

    @model_validator(mode="after")
    def _params(self) -> Self:
        p = self.params
        match self.type:
            case CheckType.RANGE:
                Bounds.model_validate(p)
            case CheckType.ALLOWED_VALUES:
                if set(p) != {"values"} or not isinstance(p["values"], list) or not p["values"]:
                    raise ValueError(f"{self.id} : ALLOWED_VALUES exige params.values (liste non vide)")
            case CheckType.FOREIGN_KEY:
                if set(p) != {"table", "columns"} or len(p["columns"]) != len(self.columns):
                    raise ValueError(f"{self.id} : FOREIGN_KEY exige params.table et params.columns (même nombre)")
            case CheckType.TIME_WINDOW:
                if len(self.columns) != 2 or set(p) != {"timezone", "windows"}:
                    raise ValueError(f"{self.id} : TIME_WINDOW exige 2 colonnes, params.timezone et params.windows")
                _check_timezone(p["timezone"])
                for code, window in p["windows"].items():
                    if len(window) != 2 or not all(HOUR_MINUTE.match(str(h)) for h in window):
                        raise ValueError(f"{self.id} : fenêtre {code} attendue au format [HH:MM, HH:MM]")
        return self


class SilverQualityRules(_StrictModel):
    version: Version
    kind: Literal["SILVER_QUALITY_RULES"]
    description: str = Field(min_length=1)
    rules: list[QualityRule] = Field(min_length=1)

    @model_validator(mode="after")
    def _unique_ids(self) -> Self:
        ids = [r.id for r in self.rules]
        duplicates = sorted({i for i in ids if ids.count(i) > 1})
        if duplicates:
            raise ValueError(f"identifiants de règle en double : {duplicates}")
        return self


type RuleDocument = (
    SilverUnits | SilverAnonymization | SilverDeduplication | SilverImputation | SilverOutliers | SilverQualityRules
)


class SilverDocument(RootModel[Annotated[SilverTableContract | RuleDocument, Field(discriminator="kind")]]):
    """Un fichier de config/silver/ : son `kind` détermine le modèle appliqué."""


# --- Chargement et cohérence globale -----------------------------------------------
@dataclass(frozen=True)
class SilverConfig:
    tables: dict[str, SilverTableContract]
    units: SilverUnits
    anonymization: SilverAnonymization
    deduplication: SilverDeduplication
    imputation: SilverImputation
    outliers: SilverOutliers
    quality_rules: SilverQualityRules

    def dependencies(self) -> dict[str, set[str]]:
        """Tables SILVER dont chaque table a besoin : clés étrangères et dérivations.

        Une dérivation (DERIVE) désigne les tables qu'elle lit par des paramètres
        nommés `*_table` (ex. `maintenance_table: maintenance`).
        """
        needs: dict[str, set[str]] = {name: set() for name in self.tables}
        for rule in self.quality_rules.rules:
            if rule.type is CheckType.FOREIGN_KEY and rule.params["table"] != rule.table:
                needs[rule.table].add(rule.params["table"])
        for name, table in self.tables.items():
            for column in table.columns:
                if column.transform and column.transform.code is TransformCode.DERIVE:
                    needs[name] |= {
                        v for k, v in column.transform.params.items() if k.endswith("_table") and v != name
                    }
        return needs

    def table_order(self) -> list[str]:
        """Ordre de calcul : chaque table après celles dont elle dépend (tri topologique stable)."""
        needs = {name: set(deps) for name, deps in self.dependencies().items()}
        order: list[str] = []
        while needs:
            ready = sorted(name for name, deps in needs.items() if not deps - set(order))
            if not ready:
                raise ValueError(f"dépendances circulaires entre tables SILVER : {sorted(needs)}")
            order.extend(ready[:1])
            needs.pop(ready[0])
        return order


RULE_DOCUMENTS: dict[str, type[BaseModel]] = {
    "units": SilverUnits,
    "anonymization": SilverAnonymization,
    "deduplication": SilverDeduplication,
    "imputation": SilverImputation,
    "outliers": SilverOutliers,
    "quality_rules": SilverQualityRules,
}


def _check_table(contract: SilverTableContract, bronze: BronzeContract, units: SilverUnits) -> list[str]:
    """Correspondance d'un contrat de table avec son contrat BRONZE."""
    errors: list[str] = []
    bronze_columns = {c.name: c for c in bronze.columns}
    used = {s for c in contract.columns for s in c.sources}
    dropped = {d.column for d in contract.dropped}

    unknown = sorted((used | dropped) - bronze_columns.keys())
    if unknown:
        errors.append(f"colonnes BRONZE inconnues dans {bronze.qualified_table} : {unknown}")
    lost = sorted(bronze_columns.keys() - used - dropped)
    if lost:
        errors.append(f"colonnes BRONZE ni reprises ni écartées (dropped) : {lost}")

    for c in contract.columns:
        if c.unit is not None and c.unit not in units.units:
            errors.append(f"{c.name} : unité inconnue {c.unit!r} (document units)")
        if c.transform is None and c.sources[0] in bronze_columns:
            source = bronze_columns[c.sources[0]]
            if source.unit and c.unit is None:
                errors.append(f"{c.name} : unité BRONZE {source.unit} perdue (déclarer 'unit')")
            elif source.unit and c.unit != source.unit and units.conversion(source.unit, c.unit) is None:  # type: ignore[arg-type]
                errors.append(f"{c.name} : aucune conversion {source.unit} -> {c.unit} (document units)")
            if c.type == "TIMESTAMPTZ" and source.type is ColumnType.TIMESTAMP:
                errors.append(f"{c.name} : horodatage sans fuseau copié tel quel (transformation STD to_utc_v1 requise)")
        pii = [s for s in c.sources if s in bronze_columns and bronze_columns[s].pii]
        if pii and (c.transform is None or c.transform.code is not TransformCode.ANO):
            errors.append(f"{c.name} : reprend une donnée personnelle {pii} sans transformation ANO")

    naive = [
        s for s in used if s in bronze_columns and bronze_columns[s].type in {ColumnType.TIMESTAMP, ColumnType.TIME}
    ]
    if naive and contract.source.timezone is None:
        errors.append(f"source.timezone obligatoire : horodatages sans fuseau {sorted(naive)}")
    return errors


def _check_anonymization(
    config: SilverAnonymization, tables: dict[str, SilverTableContract], bronze: dict[str, BronzeContract]
) -> list[str]:
    errors: list[str] = []
    covered: set[tuple[str, str]] = set()
    for rule in config.rules:
        table = tables.get(rule.table)
        if table is None:
            errors.append(f"anonymization : table SILVER inconnue {rule.table!r}")
            continue
        covered.add((rule.table, rule.column))
        source = bronze[table.source.bronze_table]
        if rule.column not in {c.name for c in source.columns if c.pii}:
            errors.append(f"anonymization : {rule.table}.{rule.column} n'est pas une colonne BRONZE pii")
        if rule.action is AnonymizationAction.DROP:
            if rule.column not in {d.column for d in table.dropped}:
                errors.append(f"anonymization : {rule.table}.{rule.column} (DROP) absente de 'dropped'")
        else:
            try:
                target = table.column(rule.target)  # type: ignore[arg-type]
            except KeyError:
                errors.append(f"anonymization : colonne cible inconnue {rule.table}.{rule.target}")
                continue
            ok = target.transform and target.transform.code is TransformCode.ANO and target.sources == [rule.column]
            if not ok:
                errors.append(f"anonymization : {rule.table}.{rule.target} doit être ANO de [{rule.column}]")
            elif target.transform.method != config.method:  # type: ignore[union-attr]
                errors.append(f"anonymization : {rule.table}.{rule.target} n'utilise pas {config.method}")

    for name, table in tables.items():
        source = bronze[table.source.bronze_table]
        for c in source.columns:
            if c.pii and (name, c.name) not in covered:
                errors.append(f"anonymization : aucune règle pour la donnée personnelle {name}.{c.name}")
    return errors


def _rule_columns(rule: BaseModel) -> list[str]:
    """Colonnes SILVER citées par une règle (toutes doivent exister dans sa table)."""
    match rule:
        case DeduplicationRule():
            return [*rule.key, *rule.tolerances]
        case ImputationRule():
            return [*rule.columns, *rule.partition_by, rule.order_by, *([rule.barrier] if rule.barrier else [])]
        case OutlierRule():
            return [*rule.columns, *rule.partition_by, *rule.bounds]
        case QualityRule():
            return [*rule.columns, *rule.when]
    return []


def _check_rules(config: SilverConfig) -> list[str]:
    errors: list[str] = []
    for label, document in (
        ("deduplication", config.deduplication),
        ("imputation", config.imputation),
        ("outliers", config.outliers),
        ("quality_rules", config.quality_rules),
    ):
        for i, rule in enumerate(document.rules):  # type: ignore[attr-defined]
            where = f"{label}.rules[{i}]"
            table = config.tables.get(rule.table)
            if table is None:
                errors.append(f"{where} : table SILVER inconnue {rule.table!r}")
                continue
            names = {c.name for c in table.columns}
            missing = sorted(set(_rule_columns(rule)) - names)
            if missing:
                errors.append(f"{where} : colonnes inconnues dans {rule.table} : {missing}")
            if isinstance(rule, ImputationRule) and rule.barrier in names:
                if table.column(rule.barrier).type != "BOOLEAN":  # type: ignore[arg-type]
                    errors.append(f"{where} : la barrière {rule.barrier} doit être BOOLEAN")
            if isinstance(rule, QualityRule) and rule.type is CheckType.FOREIGN_KEY:
                ref = config.tables.get(rule.params["table"])
                if ref is None:
                    errors.append(f"{where} : table référencée inconnue {rule.params['table']!r}")
                else:
                    unknown = sorted(set(rule.params["columns"]) - {c.name for c in ref.columns})
                    if unknown:
                        errors.append(f"{where} : colonnes référencées inconnues {unknown}")
    for label in ("deduplication", "imputation", "outliers"):
        tables = [r.table for r in getattr(config, label).rules]
        duplicates = sorted({t for t in tables if tables.count(t) > 1})
        if duplicates:
            errors.append(f"{label} : plusieurs règles pour {duplicates}")
    return errors


def build_silver_config(
    documents: dict[Path, BaseModel], bronze: dict[str, BronzeContract], directory: Path | str = "config/silver"
) -> SilverConfig:
    """Assemble les documents chargés et vérifie leur cohérence globale."""
    from indusense.common.config import ConfigError

    errors: list[str] = []
    tables: dict[str, SilverTableContract] = {}
    rules: dict[str, list[tuple[Path, BaseModel]]] = {name: [] for name in RULE_DOCUMENTS}
    for path, document in documents.items():
        if isinstance(document, SilverTableContract):
            if document.table in tables:
                errors.append(f"{path.name} : table {document.qualified_table} déjà décrite")
            tables[document.table] = document
            continue
        for name, model in RULE_DOCUMENTS.items():
            if isinstance(document, model):
                rules[name].append((path, document))
    for name, found in rules.items():
        if len(found) != 1:
            files = [p.name for p, _ in found]
            errors.append(f"un document {RULE_DOCUMENTS[name].__name__} attendu, trouvé(s) : {files or 'aucun'}")
    if not tables:
        errors.append("aucun contrat de table (kind: SILVER_TABLE)")
    if errors:
        raise ConfigError(directory, errors)

    config = SilverConfig(tables=tables, **{name: found[0][1] for name, found in rules.items()})  # type: ignore[arg-type]

    sources: dict[str, str] = {}
    for name, table in tables.items():
        bronze_table = table.source.bronze_table
        if bronze_table not in bronze:
            errors.append(f"{name} : table BRONZE inconnue {bronze_table!r}")
            continue
        if bronze_table in sources:
            errors.append(f"{name} et {sources[bronze_table]} lisent la même table BRONZE {bronze_table}")
        sources[bronze_table] = name
        errors.extend(f"{name} > {e}" for e in _check_table(table, bronze[bronze_table], config.units))
    if not errors:
        errors.extend(_check_anonymization(config.anonymization, tables, bronze))
        errors.extend(_check_rules(config))
    if not errors:
        unknown = sorted({d for deps in config.dependencies().values() for d in deps} - tables.keys())
        if unknown:
            errors.append(f"dérivations : tables SILVER inconnues {unknown}")
        else:
            try:
                config.table_order()
            except ValueError as exc:
                errors.append(str(exc))
    if errors:
        raise ConfigError(directory, errors)
    return config


def load_silver_contracts(
    directory: Path | str = "config/silver", bronze_directory: Path | str = "config/bronze"
) -> SilverConfig:
    """Charge et valide tous les documents SILVER, puis leur cohérence avec BRONZE."""
    from indusense.common.config import load_models
    from indusense.contracts.bronze import load_bronze_contracts

    documents = {path: doc.root for path, doc in load_models(directory, SilverDocument).items()}
    bronze = {c.target.table: c for c in load_bronze_contracts(bronze_directory).values()}
    return build_silver_config(documents, bronze, directory)


def json_schema() -> dict[str, Any]:
    """JSON Schema des documents SILVER (structure uniquement), généré depuis le modèle."""
    schema = SilverDocument.model_json_schema(by_alias=True)
    return {
        "$schema": "https://json-schema.org/draft/2020-12/schema",
        "title": f"Contrat SILVER v{CONTRACT_FORMAT_VERSION}",
        **{k: v for k, v in schema.items() if k != "title"},
    }


def render_json_schema() -> str:
    return json.dumps(json_schema(), indent=2, ensure_ascii=False) + "\n"


if __name__ == "__main__":
    # `make schemas` : régénère le JSON Schema à partir du modèle (source de vérité).
    JSON_SCHEMA_PATH.write_text(render_json_schema(), encoding="utf-8")
    print(f"JSON Schema écrit : {JSON_SCHEMA_PATH}")

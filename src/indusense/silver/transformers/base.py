"""Interface commune des transformations SILVER.

Une table en cours de calcul est un `SilverFrame` :
- `source` : colonnes BRONZE lues (lecture seule, jamais publiées) ;
- `data`   : colonnes SILVER construites par les transformers, plus la traçabilité
  (`_batch_id`, `_source_hash`, `_row_number`) ; même index que `source` ;
- `flags`  : indicateurs de qualité par ligne ;
- `quarantined` : lignes retirées, avec leur motif.

Séparer `source` et `data` évite toute collision de noms (une colonne SILVER ne
peut pas écraser une colonne BRONZE encore utile) et garantit que seules les
colonnes du contrat sont publiées.

Deux sortes de transformations :
- **colonne** (STD, MERGE, NORM, ENC, ANO, DERIVE) : une méthode versionnée,
  enregistrée sous son nom (`registry.column_method`), calcule une colonne SILVER ;
  `ColumnTransformer(code)` les applique dans l'ordre du contrat ;
- **ligne** (renommage, unités, types, dédoublonnage, imputation…) : une classe
  `Transformer` qui agit sur tout le frame.
"""

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, ClassVar

import pandas as pd

from indusense.bronze.schema_builder import BATCH_ID, ROW_NUMBER, SOURCE_HASH
from indusense.contracts.bronze import BronzeContract
from indusense.contracts.silver import SilverConfig, SilverTableContract, TransformCode
from indusense.silver.quality_flags import QualityFlags
from indusense.silver.quarantine import QuarantinedRow

# Colonnes de traçabilité recopiées de BRONZE dans chaque ligne SILVER
LINEAGE = (BATCH_ID, SOURCE_HASH, ROW_NUMBER)


@dataclass(frozen=True)
class TransformContext:
    """Ce qu'une transformation peut consulter (jamais modifier)."""

    config: SilverConfig
    contract: SilverTableContract
    bronze: BronzeContract
    params: Mapping[str, Any] = field(default_factory=dict)  # paramètres d'exécution (clé HMAC…)
    # Tables SILVER déjà calculées (SilverConfig.table_order), lues par les dérivations
    # et les clés étrangères ; jamais modifiées.
    frames: Mapping[str, "SilverFrame"] = field(default_factory=dict)

    def frame_of(self, table: str) -> "SilverFrame":
        if table not in self.frames:
            raise KeyError(f"table SILVER {table} pas encore calculée (voir SilverConfig.table_order)")
        return self.frames[table]

    @property
    def document(self) -> str:
        """Référence du contrat de table, pour la quarantaine (ex. telemetry@1.0.0)."""
        return f"{self.contract.table}@{self.contract.version}"


@dataclass
class SilverFrame:
    table: str
    source: pd.DataFrame
    data: pd.DataFrame
    flags: QualityFlags = field(default_factory=QualityFlags)
    quarantined: list[QuarantinedRow] = field(default_factory=list)

    @classmethod
    def from_bronze(cls, table: str, source: pd.DataFrame) -> "SilverFrame":
        """Frame initial : `data` ne contient que la traçabilité, colonnes SILVER à construire."""
        source = source.reset_index(drop=True)
        return cls(table=table, source=source, data=source.loc[:, list(LINEAGE)].copy())

    def quarantine(self, mask: pd.Series, rule: str, document: str, reason: str | pd.Series) -> int:
        """Retire les lignes où `mask` est vrai (NA = faux) ; renvoie leur nombre.

        `reason` : un motif commun, ou une série de motifs (un par ligne, même index).
        """
        mask = mask.reindex(self.data.index).fillna(False).astype(bool)
        removed = self.data.loc[mask]
        for label, row in removed.iterrows():
            self.quarantined.append(QuarantinedRow(
                table=self.table, rule=rule, document=document,
                reason=str(reason[label]) if isinstance(reason, pd.Series) else reason,
                batch_id=str(row[BATCH_ID]), source_hash=str(row[SOURCE_HASH]), row_number=int(row[ROW_NUMBER]),
                record={k: v for k, v in row.items() if k not in LINEAGE},
            ))
        self.data = self.data.loc[~mask]
        self.source = self.source.loc[self.data.index]
        self.flags.drop(removed.index)
        return len(removed)


class Transformer(ABC):
    """Transformation d'un frame entier (modifie `frame` sur place)."""

    name: ClassVar[str]

    @abstractmethod
    def apply(self, frame: SilverFrame, context: TransformContext) -> None: ...


class ColumnTransformer(Transformer):
    """Applique les méthodes de colonne d'un code donné, dans l'ordre du contrat."""

    def __init__(self, code: TransformCode) -> None:
        self.code = code
        self.name = f"columns:{code}"

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        from indusense.silver.registry import ColumnOutput, get_method

        for column in context.contract.columns:
            if column.transform is None or column.transform.code is not self.code:
                continue
            method = get_method(column.transform.method, self.code)
            output = method(frame, column, context)
            if not isinstance(output, ColumnOutput):
                output = ColumnOutput(output)
            frame.data[column.name] = output.values.reindex(frame.data.index)
            if output.rejected is not None:
                frame.quarantine(
                    output.rejected, column.transform.method, context.document,
                    f"{column.name} : {output.reason or 'valeur rejetée'}",
                )

"""Conversion d'unités : unité BRONZE de la source -> unité SILVER de la colonne.

S'applique aux colonnes copiées (sans `transform`). Unités identiques : aucune
opération (cas de toutes les colonnes en v1). Unités différentes : conversion
affine déclarée dans `units.yml` (`valeur × factor + offset`) ; son absence est
refusée dès le chargement du contrat.
"""

from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer


class UnitConverter(Transformer):
    name = "unit_converter"

    def __init__(self) -> None:
        self.converted: dict[str, str] = {}  # {colonne: "FROM -> TO"} pour le rapport

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        units = context.config.units
        bronze = {c.name: c for c in context.bronze.columns}
        for column in context.contract.columns:
            if column.transform is not None or column.unit is None:
                continue
            source_unit = bronze[column.sources[0]].unit
            if source_unit is None or source_unit == column.unit:
                continue
            conversion = units.conversion(source_unit, column.unit)
            if conversion is None:  # garanti par le contrat ; sécurité si appelé hors chargement
                raise ValueError(f"{column.name} : aucune conversion {source_unit} -> {column.unit}")
            values = frame.data[column.name].astype("Float64")
            frame.data[column.name] = values * conversion.factor + conversion.offset
            self.converted[column.name] = f"{source_unit} -> {column.unit}"

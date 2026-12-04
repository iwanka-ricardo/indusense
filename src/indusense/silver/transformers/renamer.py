"""Renommage : colonnes SILVER copiées d'une seule colonne BRONZE (contrat sans `transform`).

Exemple : `machine_id` (BRONZE) -> `machine_code` (SILVER). La valeur est
recopiée telle quelle ; unités et types sont traités ensuite (unit_converter,
type_converter).
"""

from indusense.silver.transformers.base import SilverFrame, TransformContext, Transformer


class Renamer(Transformer):
    name = "renamer"

    def apply(self, frame: SilverFrame, context: TransformContext) -> None:
        for column in context.contract.columns:
            if column.transform is None:
                frame.data[column.name] = frame.source[column.sources[0]]

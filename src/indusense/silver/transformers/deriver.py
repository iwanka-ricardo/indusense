"""Colonnes calculées (code DERIVE), éventuellement à partir d'autres tables SILVER.

Les tables lues sont désignées par les paramètres `*_table` du contrat ; elles
sont calculées avant (SilverConfig.table_order) et lues dans leur état final
(après validation : une ligne en quarantaine n'est pas prise en compte).

- `maintenance_window_v1` (telemetry.in_maintenance, ADR 005 règle 6) : l'heure
  [t, t + 1 h) chevauche une intervention [maintenance_at, maintenance_at +
  duration_hours) sur la même machine. La machine est alors à l'arrêt.
- `incident_link_check_v1` (maintenance.incident_link_consistent, règle 3) :
  l'incident saisi existe, concerne la même machine et précède l'intervention.
  Absent si aucun incident n'est saisi.
- `last_incident_same_machine_v1` (maintenance.inferred_incident_id, règle 3) :
  dernier incident de la même machine dans les `window_hours` heures précédant
  l'intervention, pour les types `maintenance_types` seulement.
"""

import pandas as pd

from indusense.contracts.silver import SilverColumn, TransformCode
from indusense.silver.registry import column_method
from indusense.silver.transformers.base import SilverFrame, TransformContext

HOUR = pd.Timedelta(hours=1)


def _params(column: SilverColumn, *names: str) -> list:
    params = column.transform.params if column.transform else {}
    if set(params) != set(names):
        raise ValueError(f"{column.name} : params attendus {sorted(names)}, reçus {sorted(params)}")
    return [params[name] for name in names]


@column_method("maintenance_window_v1", TransformCode.DERIVE)
def maintenance_window_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    (table,) = _params(column, "maintenance_table")
    maintenance = context.frame_of(table).data
    hours: list[tuple[str, pd.Timestamp]] = []
    for machine, start, duration in maintenance[["machine_code", "maintenance_at", "duration_hours"]].itertuples(
        index=False
    ):
        end = start + pd.Timedelta(hours=float(duration))
        # heures [t, t + 1 h) telles que t < end et t + 1 h > start
        for hour in pd.date_range(start.floor("h"), (end - pd.Timedelta(microseconds=1)).floor("h"), freq="h"):
            hours.append((machine, hour))
    stopped = pd.MultiIndex.from_tuples(hours, names=["machine_code", "measured_at"]).unique() if hours else None
    if stopped is None:
        return pd.Series(False, index=frame.data.index, dtype="boolean")
    keys = pd.MultiIndex.from_frame(frame.data[["machine_code", "measured_at"]])
    return pd.Series(keys.isin(stopped), index=frame.data.index, dtype="boolean")


def _incidents(context: TransformContext, table: str) -> pd.DataFrame:
    return context.frame_of(table).data[["incident_id", "machine_code", "incident_at"]]


@column_method("incident_link_check_v1", TransformCode.DERIVE)
def incident_link_check_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    (table,) = _params(column, "incidents_table")
    incidents = _incidents(context, table).set_index("incident_id")
    linked = frame.source[column.sources[0]].astype("string").str.strip()
    found = linked.isin(incidents.index)
    # reindex plutôt que Series.map : map échoue sur une table d'incidents vide
    matched = incidents.reindex(pd.Index(linked))
    machine = pd.Series(matched["machine_code"].array, index=frame.data.index)
    at = pd.Series(matched["incident_at"].array, index=frame.data.index)
    consistent = (
        found
        & (machine.astype("string") == frame.data["machine_code"].astype("string")).fillna(False)
        & (at <= frame.data["maintenance_at"]).fillna(False)
    )
    return consistent.astype("boolean").mask(linked.isna())


@column_method("last_incident_same_machine_v1", TransformCode.DERIVE)
def last_incident_same_machine_v1(frame: SilverFrame, column: SilverColumn, context: TransformContext) -> pd.Series:
    table, window, types = _params(column, "incidents_table", "window_hours", "maintenance_types")
    result = pd.Series(pd.NA, index=frame.data.index, dtype="string")
    maintenance = frame.data.loc[frame.data["maintenance_type"].isin(types), ["machine_code", "maintenance_at"]]
    incidents = _incidents(context, table)
    if maintenance.empty or incidents.empty:
        return result
    left = maintenance.assign(_label=maintenance.index).astype({"machine_code": "string"}).sort_values("maintenance_at")
    right = incidents.astype({"machine_code": "string"}).sort_values("incident_at")
    matched = pd.merge_asof(
        left, right, left_on="maintenance_at", right_on="incident_at", by="machine_code",
        direction="backward", tolerance=pd.Timedelta(hours=window), allow_exact_matches=True,
    )
    result[matched["_label"].to_numpy()] = matched["incident_id"].astype("string").to_numpy()
    return result

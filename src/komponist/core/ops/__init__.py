"""Source-editing operations (plans, compile-gated validation, apply)."""
from __future__ import annotations

from .add_part import INSTRUMENT_TEMPLATES, AddPartPlan, InstrumentTemplate, plan_add_part
from .assign import AssignPlan, apply_assign, plan_assign_range
from .build_parts import BuildPartsResult, BuiltPart, build_parts
from .delete import DeleteBarsPlan, plan_delete_bars
from .duplicate import DuplicateBarsPlan, plan_duplicate_bars
from .export import ExportPlan, ExportSpec, Overlap, VocalLine, plan_export
from .insert import InsertBarsPlan, InsertScenePlan, plan_insert_bars, plan_insert_scene
from .meter import ChangeMeterPlan, plan_change_meter
from .normalize import NormalizePlan, RowChange, plan_normalize, plan_shift_start
from .remove_part import RemovePartPlan, plan_remove_part
from .rename import DisplayChange, RenamePlan, apply_rename, plan_rename
from .reorder import ReorderPlan, plan_reorder

__all__ = [
    "AddPartPlan", "AssignPlan", "BuildPartsResult", "BuiltPart",
    "ChangeMeterPlan", "DeleteBarsPlan", "DisplayChange",
    "DuplicateBarsPlan", "ExportPlan", "ExportSpec", "INSTRUMENT_TEMPLATES",
    "InsertBarsPlan", "InsertScenePlan", "InstrumentTemplate", "NormalizePlan",
    "Overlap", "RemovePartPlan", "RenamePlan", "ReorderPlan", "RowChange",
    "VocalLine", "apply_assign", "apply_rename", "build_parts",
    "plan_add_part", "plan_assign_range", "plan_change_meter",
    "plan_delete_bars", "plan_duplicate_bars", "plan_export",
    "plan_insert_bars", "plan_insert_scene", "plan_normalize",
    "plan_remove_part", "plan_rename", "plan_reorder", "plan_shift_start",
]

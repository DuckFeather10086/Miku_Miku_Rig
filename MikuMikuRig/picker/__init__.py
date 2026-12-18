# SPDX-License-Identifier: GPL-3.0-or-later
"""AI-first Animation Picker + Route 1 2D Viewport HUD for MikuMikuRig / Character Studio."""
from __future__ import annotations

import bpy
from bpy.props import PointerProperty

from . import animate, core, hud, ik_fk, operators, panels, preview, roundtrip, schema

_DEFAULT_CATEGORY = panels.MMR_PT_Picker.bl_category
_DEFAULT_ORDER = getattr(panels.MMR_PT_Picker, "bl_order", 0)
_DEFAULT_OPTIONS = set(getattr(panels.MMR_PT_Picker, "bl_options", set()))


def register(category: str | None = None, order: int | None = None, closed: bool | None = None):
    panels.MMR_PT_Picker.bl_category = category or _DEFAULT_CATEGORY
    panels.MMR_PT_Picker.bl_order = _DEFAULT_ORDER if order is None else order
    if closed is not None:
        panels.MMR_PT_Picker.bl_options = {"DEFAULT_CLOSED"} if closed else set()

    bpy.utils.register_class(panels.MMR_PickerSettings)
    bpy.types.Scene.mmr_picker = PointerProperty(type=panels.MMR_PickerSettings)
    for cls in operators.CLASSES:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(panels.MMR_PT_Picker)


def unregister():
    hud.stop_hud()
    bpy.utils.unregister_class(panels.MMR_PT_Picker)
    for cls in reversed(operators.CLASSES):
        bpy.utils.unregister_class(cls)
    if hasattr(bpy.types.Scene, "mmr_picker"):
        del bpy.types.Scene.mmr_picker
    bpy.utils.unregister_class(panels.MMR_PickerSettings)

    panels.MMR_PT_Picker.bl_category = _DEFAULT_CATEGORY
    panels.MMR_PT_Picker.bl_order = _DEFAULT_ORDER
    panels.MMR_PT_Picker.bl_options = set(_DEFAULT_OPTIONS)


__all__ = (
    "animate",
    "core",
    "hud",
    "ik_fk",
    "operators",
    "panels",
    "preview",
    "roundtrip",
    "schema",
    "register",
    "unregister",
)

"""Native official Asset Browser FK pose assets for MMR / Character Studio."""
import bpy

from . import panels
from . import asset_operators

_DEFAULT_CATEGORY = panels.MMR_PT_Pose_Assets.bl_category
_DEFAULT_ORDER = getattr(panels.MMR_PT_Pose_Assets, 'bl_order', 0)


def register(category=None, order=None):
    panels.MMR_PT_Pose_Assets.bl_category = category or _DEFAULT_CATEGORY
    panels.MMR_PT_Pose_Assets.bl_order = _DEFAULT_ORDER if order is None else order
    for cls in asset_operators.CLASSES:
        bpy.utils.register_class(cls)
    bpy.utils.register_class(panels.MMR_PT_Pose_Assets)
    bpy.types.ASSETBROWSER_MT_context_menu.append(asset_operators.draw_asset_menu)
    bpy.types.FILEBROWSER_HT_header.append(asset_operators.draw_asset_header)


def unregister():
    bpy.types.FILEBROWSER_HT_header.remove(asset_operators.draw_asset_header)
    bpy.types.ASSETBROWSER_MT_context_menu.remove(asset_operators.draw_asset_menu)
    bpy.utils.unregister_class(panels.MMR_PT_Pose_Assets)
    for cls in reversed(asset_operators.CLASSES):
        bpy.utils.unregister_class(cls)
    panels.MMR_PT_Pose_Assets.bl_category = _DEFAULT_CATEGORY
    panels.MMR_PT_Pose_Assets.bl_order = _DEFAULT_ORDER

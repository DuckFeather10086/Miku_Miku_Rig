"""Pose library UI panel (official Blender Asset Browser FK pose assets)."""
import bpy
from . import assets


class MMR_PT_Pose_Assets(bpy.types.Panel):
    bl_idname = "MMR_PT_pose_assets"
    bl_label = "官方姿势资产 · MMR"
    bl_space_type = 'VIEW_3D'
    bl_region_type = 'UI'
    bl_category = "MMR"
    bl_context = ""

    def draw(self, context):
        layout = self.layout
        settings = assets.pose_settings(context)
        if settings is not None:
            layout.prop(settings, 'pose_asset_directory')
        layout.operator('mmr.pose_asset_save', icon='ASSET_MANAGER')
        layout.operator('mmr.pose_asset_browse', icon='ASSET_MANAGER')
        layout.operator('mmr.pose_asset_apply', icon='POSE_HLT')
        layout.operator('mmr.pose_asset_ik', icon='CON_KINEMATIC')
        layout.label(text='FK 套姿势，IK 微调手脚落点')

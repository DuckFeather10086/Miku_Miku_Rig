# SPDX-License-Identifier: GPL-3.0-or-later
"""N-panel UI for MMR AI-First Animation Picker."""
from __future__ import annotations

import bpy
from bpy.props import StringProperty

from . import core, hud, ik_fk, schema


class MMR_PickerSettings(bpy.types.PropertyGroup):
    ai_goal: StringProperty(
        name="想要的姿态",
        default="",
        description="描述想要的全身动作，点击下方按钮生成带骨骼约束的 AI Prompt",
    )


class MMR_PT_Picker(bpy.types.Panel):
    bl_idname = "MMR_PT_picker"
    bl_label = "全身姿态 Picker · MMR"
    bl_space_type = "VIEW_3D"
    bl_region_type = "UI"
    bl_category = "MMR"
    bl_context = ""

    def draw(self, context):
        layout = self.layout
        is_open = hud.is_hud_open()
        row = layout.row(align=True)
        row.scale_y = 1.25
        row.operator(
            "mmr_picker.toggle_hud",
            text="关闭 2D 悬浮 Picker HUD" if is_open else "打开 2D 悬浮 Picker HUD",
            icon="VIEW3D",
            depress=is_open,
        )

        rig = None
        try:
            rig = core.find_rig(context)
        except Exception:
            rig = None

        if rig is None:
            layout.label(text="请选择 MMR/Rigify 控制骨架", icon="INFO")
            return

        limbs = core._available_limbs(rig)
        box = layout.box()
        box.label(text=f"四肢 IK/FK 无缝切换 ({rig.name})", icon="CON_KINEMATIC")
        grid = box.grid_flow(row_major=True, columns=2, even_columns=True, align=True)
        for lid in ("arm_R", "arm_L", "leg_R", "leg_L"):
            if lid not in limbs:
                continue
            mode = limbs[lid]["mode"]
            label = f"{schema.LIMB_SPECS[lid]['label']}: {mode}"
            op = grid.operator("mmr_picker.switch_limb_mode", text=label, depress=(mode == "IK"))
            op.limb = lid
            op.mode = "TOGGLE"
            op.snap = True

        row = box.row(align=True)
        op_rst = row.operator("mmr_picker.reset", text="全身重置", icon="LOOP_BACK")
        op_rst.scope = "ALL"
        op_mir = row.operator("mmr_picker.mirror", text="L -> R 镜像", icon="MOD_MIRROR")
        op_mir.direction = "L_to_R"

        ai_box = layout.box()
        ai_box.label(text="AI 姿态 / 动画 JSON 往返", icon="TEXT")
        settings = getattr(context.scene, "mmr_picker", None)
        if settings is not None:
            ai_box.prop(settings, "ai_goal", text="")
        row_p = ai_box.row(align=True)
        row_p.operator("mmr_picker.copy_prompt", text="复制姿态", icon="COPYDOWN")
        row_p.operator("mmr_picker.copy_animate_prompt", text="复制动画", icon="ACTION")
        ai_box.operator("mmr_picker.paste_json", icon="PASTEDOWN")
        row2 = ai_box.row(align=True)
        sub = row2.row(align=True)
        sub.enabled = core.BACKUP_PROP in rig
        sub.operator("mmr_picker.restore_previous", text="恢复应用前", icon="RECOVER_LAST")
        row2.operator("mmr_picker.copy_inspect", text="复制状态", icon="FILE_TEXT")

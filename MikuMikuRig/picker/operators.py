# SPDX-License-Identifier: GPL-3.0-or-later
"""Operators for MMR Animation Picker (UI, HUD, clipboard roundtrip, and scripts)."""
from __future__ import annotations

import json

import bpy
from bpy.props import BoolProperty, EnumProperty, StringProperty

from . import core, hud, ik_fk, roundtrip


class MMR_OT_picker_select(bpy.types.Operator):
    bl_idname = "mmr_picker.select"
    bl_label = "Select Picker Controls"
    bl_options = {"REGISTER", "UNDO"}

    nodes_json: StringProperty(name="Nodes JSON", default="[]")
    extend: BoolProperty(name="Extend", default=False)
    toggle: BoolProperty(name="Toggle", default=False)

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            targets = json.loads(self.nodes_json)
            selected = core.select_nodes(context, rig, targets, extend=self.extend, toggle=self.toggle)
            self.report({"INFO"}, f"已选中 {len(selected)} 个控制器")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_switch_limb_mode(bpy.types.Operator):
    bl_idname = "mmr_picker.switch_limb_mode"
    bl_label = "Switch Limb IK/FK"
    bl_options = {"REGISTER", "UNDO"}

    limb: StringProperty(name="Limb ID", default="arm_L")
    mode: EnumProperty(
        name="Mode",
        items=[("TOGGLE", "Toggle", ""), ("IK", "IK", ""), ("FK", "FK", "")],
        default="TOGGLE",
    )
    snap: BoolProperty(name="Snap Pose", default=True)

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            res = ik_fk.switch_limb_mode(context, rig, self.limb, self.mode, snap=self.snap)
            self.report({"INFO"}, f"{self.limb} -> {res['mode']}")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_reset(bpy.types.Operator):
    bl_idname = "mmr_picker.reset"
    bl_label = "Reset Picker Controls"
    bl_options = {"REGISTER", "UNDO"}

    scope: EnumProperty(
        name="Scope",
        items=[("ALL", "All Main Controls", ""), ("SELECTED", "Selected Controls", "")],
        default="ALL",
    )

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            if self.scope == "ALL":
                core.apply(context, rig, {"reset": True})
                self.report({"INFO"}, "已重置全身主控")
            else:
                state = core.inspect(rig, compact=True)
                sel = state["selected"]
                if not sel:
                    self.report({"WARNING"}, "未选中任何控制器")
                    return {"CANCELLED"}
                core.apply(context, rig, {"reset": sel})
                self.report({"INFO"}, f"已重置 {len(sel)} 个选中控制器")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_mirror(bpy.types.Operator):
    bl_idname = "mmr_picker.mirror"
    bl_label = "Mirror Picker Pose"
    bl_options = {"REGISTER", "UNDO"}

    direction: EnumProperty(
        name="Direction",
        items=[("L_to_R", "L -> R", ""), ("R_to_L", "R -> L", "")],
        default="L_to_R",
    )

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            core.apply(context, rig, {"mirror": self.direction})
            self.report({"INFO"}, f"已镜像姿态 ({self.direction})")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_apply_json(bpy.types.Operator):
    bl_idname = "mmr_picker.apply_json"
    bl_label = "Apply Picker JSON"
    bl_options = {"REGISTER", "UNDO"}

    payload_json: StringProperty(name="Payload JSON", default="{}")

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            res = roundtrip.apply_reply(context, rig, self.payload_json)
            self.report({"INFO"}, f"已应用 {len(res['applied_controls'])} 个控制器")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_copy_prompt(bpy.types.Operator):
    bl_idname = "mmr_picker.copy_prompt"
    bl_label = "复制姿态 Prompt"

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            settings = getattr(context.scene, "mmr_picker", None)
            goal = settings.ai_goal if settings is not None else ""
            context.window_manager.clipboard = roundtrip.build_prompt(rig, goal)
            self.report({"INFO"}, "已复制姿态 Prompt 到剪贴板")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_copy_animate_prompt(bpy.types.Operator):
    bl_idname = "mmr_picker.copy_animate_prompt"
    bl_label = "复制动画 Prompt"

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            settings = getattr(context.scene, "mmr_picker", None)
            goal = settings.ai_goal if settings is not None else ""
            context.window_manager.clipboard = roundtrip.build_animate_prompt(rig, goal)
            self.report({"INFO"}, "已复制动画 K 帧 Prompt 到剪贴板")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_paste_json(bpy.types.Operator):
    bl_idname = "mmr_picker.paste_json"
    bl_label = "粘贴 JSON 并应用"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            text = context.window_manager.clipboard
            if not text.strip():
                raise ValueError("剪贴板为空")
            res = roundtrip.apply_reply(context, rig, text)
            n_warn = len(res.get("warnings", []))
            if res.get("action") == "animate":
                msg = f"已写入 {len(res.get('keyframe_frames', []))} 个关键帧" + (f"（{n_warn} 条告警）" if n_warn else "")
            else:
                msg = f"已应用 {len(res.get('applied_controls', []))} 个控制器" + (f"（{n_warn} 条告警）" if n_warn else "")
            self.report({"INFO"}, msg)
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_restore_previous(bpy.types.Operator):
    bl_idname = "mmr_picker.restore_previous"
    bl_label = "恢复应用前姿态"
    bl_options = {"REGISTER", "UNDO"}

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            roundtrip.restore_previous(context, rig)
            self.report({"INFO"}, "已恢复到上次 AI 应用前的姿态")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


class MMR_OT_picker_copy_inspect(bpy.types.Operator):
    bl_idname = "mmr_picker.copy_inspect"
    bl_label = "复制状态 JSON"

    def execute(self, context):
        try:
            rig = core.find_rig(context)
            state = core.inspect(rig, compact=True)
            context.window_manager.clipboard = json.dumps(state, ensure_ascii=False, indent=2)
            self.report({"INFO"}, "已复制骨架语义状态 JSON")
            return {"FINISHED"}
        except Exception as exc:
            self.report({"ERROR"}, str(exc))
            return {"CANCELLED"}


CLASSES = (
    hud.MMR_OT_picker_hud,
    MMR_OT_picker_select,
    MMR_OT_picker_switch_limb_mode,
    MMR_OT_picker_reset,
    MMR_OT_picker_mirror,
    MMR_OT_picker_apply_json,
    MMR_OT_picker_copy_prompt,
    MMR_OT_picker_copy_animate_prompt,
    MMR_OT_picker_paste_json,
    MMR_OT_picker_restore_previous,
    MMR_OT_picker_copy_inspect,
)

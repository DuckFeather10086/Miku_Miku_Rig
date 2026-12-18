#!/usr/bin/env python3
"""Headless Blender 5.3 integration test for MikuMikuRig.picker.animate + Contact Sheet.

Run:
    blender -b --factory-startup --python-exit-code 1 -P test_picker_animate.py -- --out <dir>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import bpy
from bpy_extras import anim_utils
from mathutils import Vector

MMR_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(MMR_ROOT))

import MikuMikuRig
from MikuMikuRig.picker import animate, core, preview, roundtrip, schema


def _generate_rig(name: str = "AnimTest_Rig"):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.object.armature_basic_human_metarig_add()
    bpy.ops.pose.rigify_generate()
    rig = bpy.context.object
    rig.name = name
    return rig


def _create_mock_expression_controller():
    ctrl = bpy.data.objects.new("MMD Expression", None)
    bpy.context.collection.objects.link(ctrl)
    ctrl["expr_000"] = 0.0
    ctrl["Eye_Gaze_Yaw"] = 0.0
    ctrl["mmd_expression_schema"] = json.dumps(
        {
            "version": 1,
            "controls": {
                "Smile": {"object": ctrl.name, "property": "expr_000", "min": 0.0, "max": 1.0},
                "Eye_Gaze_Yaw": {"object": ctrl.name, "property": "Eye_Gaze_Yaw", "min": -1.0, "max": 1.0},
            },
        }
    )
    return ctrl


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    MikuMikuRig.register()
    bpy.ops.preferences.addon_enable(module="rigify")

    rig = _generate_rig("AnimTest_Rig")
    expr_ctrl = _create_mock_expression_controller()

    # 1. Verify animate prompt builds cleanly with expression controls listed
    anim_prompt = roundtrip.build_animate_prompt(rig, "深蹲抬手并微笑再挥手")
    assert "Smile" in anim_prompt and "keyframes" in anim_prompt

    # 2. Validation atomic guard: bad expression or bad copy_frame must fail cleanly
    try:
        core.dispatch(
            bpy.context,
            {
                "action": "animate",
                "keyframes": [
                    {"frame": 1, "expressions": {"Smile": 5.0}},
                ],
            },
        )
        raise AssertionError("Out-of-range expression accepted")
    except core.PickerError:
        pass
    try:
        core.dispatch(
            bpy.context,
            {
                "action": "animate",
                "keyframes": [
                    {"frame": 1, "copy_frame": 10},
                    {"frame": 10, "controls": {"head": {"rot_char_deg": [0, 0, 0]}}},
                ],
            },
        )
        raise AssertionError("Forward copy_frame accepted")
    except core.PickerError:
        pass

    # 3. 4-keyframe multi-mode animation with mid-animation IK->FK switch + expression sync + loop closure
    res = core.dispatch(
        bpy.context,
        {
            "action": "animate",
            "action_name": "DemoLoopAction",
            "fps": 30,
            "frame_start": 1,
            "frame_end": 45,
            "interpolation": "BEZIER",
            "clear_existing": True,
            "keyframes": [
                {
                    "frame": 1,
                    "modes": {"arm_L": "IK", "arm_R": "FK", "leg_L": "IK", "leg_R": "IK"},
                    "controls": {
                        "torso": {"loc_char_m": [0.0, 0.0, 0.0], "rot_char_deg": [0.0, 0.0, 0.0]},
                        "head": {"rot_char_deg": [0.0, 0.0, 0.0]},
                        "upper_arm_fk_R": {"rot_char_deg": [0.0, -28.0, -10.0]},
                        "forearm_fk_R": {"bend_deg": 25.0},
                    },
                    "expressions": {"Smile": 0.1, "Eye_Gaze_Yaw": 0.0},
                },
                {
                    "frame": 15,
                    "controls": {
                        "torso": {"loc_char_m": [0.0, 0.04, -0.14], "rot_char_deg": [12.0, 0.0, -12.0]},
                        "chest": {"rot_char_deg": [10.0, 0.0, 12.0]},
                        "head": {"rot_char_deg": [-10.0, 0.0, 18.0]},
                        "hand_ik_L": {"loc_char_m": [0.12, -0.28, 0.35], "rot_char_deg": [0.0, 15.0, 0.0]},
                        "forearm_fk_R": {"bend_deg": 75.0},
                    },
                    "expressions": {"Smile": 0.85, "Eye_Gaze_Yaw": 0.45},
                },
                {
                    "frame": 30,
                    "modes": {"arm_L": "FK"},
                    "controls": {
                        "torso": {"loc_char_m": [0.0, 0.0, -0.04], "rot_char_deg": [4.0, 0.0, 10.0]},
                        "head": {"rot_char_deg": [6.0, -6.0, -15.0]},
                        "upper_arm_fk_L": {"delta_rot_char_deg": [0.0, -18.0, 22.0]},
                        "forearm_fk_L": {"bend_deg": 85.0},
                    },
                    "expressions": {"Smile": 0.60, "Eye_Gaze_Yaw": -0.35},
                },
                {
                    "frame": 45,
                    "copy_frame": 1,
                },
            ],
        },
    )
    assert res["action"] == "animate"
    assert res["action_name"] == "DemoLoopAction"
    assert res["keyframe_frames"] == [1, 15, 30, 45]
    assert set(res["expression_controls"]) == {"Smile", "Eye_Gaze_Yaw"}

    # 4. Verify Blender 5.3 Layered Action FCurves + CONSTANT IK_FK
    act = rig.animation_data.action
    assert act is not None and act.name == "DemoLoopAction"
    bag = anim_utils.action_get_channelbag_for_slot(act, rig.animation_data.action_slot)
    assert bag is not None and len(bag.fcurves) > 0
    ik_fk_curves = [fc for fc in bag.fcurves if '["IK_FK"]' in fc.data_path]
    assert len(ik_fk_curves) == 4
    for fc in ik_fk_curves:
        for kp in fc.keyframe_points:
            assert kp.interpolation == "CONSTANT", (fc.data_path, kp.interpolation)

    # 5. Verify smooth Bezier midpoint interpolation at frame 8
    bpy.context.scene.frame_set(1)
    bpy.context.view_layer.update()
    z1 = core.inspect(rig, compact=True)["controls"]["torso"]["loc_char_m"][2]
    hand_1 = Vector(core.inspect(rig, compact=True)["landmarks_world_m"]["hand_L"])

    bpy.context.scene.frame_set(8)
    bpy.context.view_layer.update()
    z8 = core.inspect(rig, compact=True)["controls"]["torso"]["loc_char_m"][2]

    bpy.context.scene.frame_set(15)
    bpy.context.view_layer.update()
    z15 = core.inspect(rig, compact=True)["controls"]["torso"]["loc_char_m"][2]
    assert z15 < z8 < z1, f"Expected smooth torso Z dip at frame 8: z1={z1}, z8={z8}, z15={z15}"
    assert 0.1 < expr_ctrl["expr_000"] <= 0.9

    # 6. Verify zero-jump IK->FK transition (arm_L mode switches cleanly between frame 29 and 30)
    bpy.context.scene.frame_set(29)
    bpy.context.view_layer.update()
    assert abs(rig.pose.bones["upper_arm_parent.L"]["IK_FK"] - 0.0) < 1e-5
    bpy.context.scene.frame_set(30)
    bpy.context.view_layer.update()
    assert abs(rig.pose.bones["upper_arm_parent.L"]["IK_FK"] - 1.0) < 1e-5

    # 7. Verify exact loop closure at frame 45 vs frame 1
    bpy.context.scene.frame_set(45)
    bpy.context.view_layer.update()
    st45 = core.inspect(rig, compact=True)
    hand_45 = Vector(st45["landmarks_world_m"]["hand_L"])
    loop_err = (hand_45 - hand_1).length
    assert loop_err < 0.001, f"Loop closure error too large: {loop_err}"
    assert abs(expr_ctrl["expr_000"] - 0.1) < 1e-4

    # 8. Render showcase Contact Sheet (6 tiles, 2x3 grid, 3/4 view) into Miku_Miku_Rig/preview/
    showcase_sheet = MMR_ROOT / "preview" / "picker_anim_contact_sheet.png"
    sheet_meta = preview.render_contact_sheet(
        bpy.context,
        rig,
        showcase_sheet,
        frames=[1, 8, 15, 23, 30, 45],
        view="three_quarter",
        tile_size=360,
        cols=3,
        annotate=False,
    )
    assert showcase_sheet.is_file() and showcase_sheet.stat().st_size > 10000

    # 9. Save blend and test batch.py end-to-end with action='animate'
    src_blend = out_dir / "anim_source.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(src_blend))

    batch_out = out_dir / "batch_anim_run"
    batch_out.mkdir(parents=True, exist_ok=True)
    req_file = batch_out / "request.json"
    req_file.write_text(
        json.dumps(
            {
                "action": "animate",
                "fps": 24,
                "loop": True,
                "frame_start": 1,
                "frame_end": 25,
                "clear_existing": True,
                "keyframes": [
                    {"frame": 1, "modes": {"arm_L": "IK"}, "controls": {"torso": {"loc_char_m": [0, 0, 0]}}},
                    {"frame": 13, "controls": {"torso": {"loc_char_m": [0, 0, -0.08]}, "hand_ik_L": {"loc_char_m": [0.08, -0.25, 0.28]}}},
                ],
                "preview": True,
                "views": ["front"],
                "preview_frames": [1, 7, 13, 19, 25],
                "cols": 3,
                "tile_size": 256,
            }
        ),
        encoding="utf-8",
    )

    batch_script = MMR_ROOT / "MikuMikuRig" / "picker" / "batch.py"
    proc = subprocess.run(
        [
            bpy.app.binary_path,
            "--background",
            "--factory-startup",
            "--python-exit-code",
            "1",
            str(src_blend),
            "--python",
            str(batch_script),
            "--",
            "--request",
            str(req_file),
            "--out-dir",
            str(batch_out),
        ],
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert proc.returncode == 0, f"batch.py animate failed:\n{proc.stdout}\n{proc.stderr}"
    assert (batch_out / "character.blend").is_file()
    assert (batch_out / "contact_sheet_front.png").is_file()
    brep = json.loads((batch_out / "report.json").read_text(encoding="utf-8"))
    assert brep["action"] == "animate"
    assert brep["keyframe_frames"] == [1, 13, 25]  # loop=True auto-closed to frame_end=25
    assert brep["preview"]["kind"] == "contact_sheet"

    MikuMikuRig.unregister()
    print(
        "MMR PICKER ANIMATE SELFTEST PASSED",
        json.dumps({"loop_err_m": round(loop_err, 6), "sheet_grid": sheet_meta["grid"]}),
    )


if __name__ == "__main__":
    main()

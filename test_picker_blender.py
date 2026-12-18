#!/usr/bin/env python3
"""Headless Blender 5.3 integration test for MikuMikuRig.picker.

Run:
    blender -b --factory-startup --python-exit-code 1 -P test_picker_blender.py -- --out <dir>
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
from pathlib import Path

import bpy
from mathutils import Vector

MMR_ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(MMR_ROOT))

import MikuMikuRig
from MikuMikuRig.picker import core, ik_fk, preview, roundtrip, schema


def _generate_rig(name: str = "Test_Rig"):
    if bpy.context.object and bpy.context.object.mode != "OBJECT":
        bpy.ops.object.mode_set(mode="OBJECT")
    bpy.ops.object.select_all(action="DESELECT")
    bpy.ops.object.armature_basic_human_metarig_add()
    bpy.ops.pose.rigify_generate()
    rig = bpy.context.object
    rig.name = name
    return rig


def _org_matrices(rig, limb_id: str):
    return [rig.pose.bones[n].matrix.copy() for n in schema.LIMB_SPECS[limb_id]["org"]]


def _max_org_err(rig, limb_id: str, expected):
    actual = _org_matrices(rig, limb_id)
    pos_err = max((a.translation - b.translation).length for a, b in zip(actual, expected))
    rot_err = max(a.to_quaternion().rotation_difference(b.to_quaternion()).angle for a, b in zip(actual, expected))
    return pos_err, rot_err


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])
    out_dir = args.out.resolve()
    out_dir.mkdir(parents=True, exist_ok=True)

    # 1. Clean register / unregister cycle
    MikuMikuRig.register()
    MikuMikuRig.unregister()
    MikuMikuRig.register()
    bpy.ops.preferences.addon_enable(module="rigify")

    rig = _generate_rig("PickerTest_Rig")

    # 2. Inspect baseline
    st0 = core.inspect(rig)
    assert st0["rig"] == "PickerTest_Rig"
    assert st0["height_m"] > 1.0, st0["height_m"]
    assert set(st0["limbs"].keys()) == {"arm_L", "arm_R", "leg_L", "leg_R"}
    assert "head" in st0["controls"] and "hand_ik_L" in st0["controls"]
    assert "hand_L" in st0["landmarks_world_m"]

    # 3. Apply clean anatomical hinge pose + IK right hand + head/chest/torso
    # Note: rig_ui.py is NOT registered as a running script (pure mathutils ik_fk).
    res1 = core.apply(
        bpy.context,
        rig,
        {
            "modes": {"arm_L": "FK", "arm_R": "IK", "leg_L": "IK", "leg_R": "IK"},
            "controls": {
                "torso": {"loc_char_m": [0.0, 0.0, -0.06], "rot_char_deg": [8.0, 0.0, -10.0]},
                "chest": {"rot_char_deg": [6.0, 4.0, 12.0]},
                "head": {"rot_char_deg": [12.0, -6.0, 22.0]},
                "upper_arm_fk_L": {"rot_char_deg": [-25.0, 35.0, 15.0]},
                "forearm_fk_L": {"bend_deg": 55.0},
                "hand_ik_R": {"loc_char_m": [-0.08, -0.28, 0.25], "rot_char_deg": [0.0, 15.0, 0.0]},
                "foot_ik_L": {"loc_char_m": [0.06, -0.10, 0.08]},
            },
            "select": ["head", "hand_ik_R"],
        },
    )
    assert set(res1["state"]["selected"]) == {"head", "hand_ik_R"}, res1["state"]["selected"]
    assert res1["state"]["limbs"]["arm_L"]["mode"] == "FK"
    assert res1["state"]["limbs"]["arm_R"]["mode"] == "IK"

    # Character-frame roundtrip check
    head_rot = res1["state"]["controls"]["head"]["rot_char_deg"]
    for got, exp in zip(head_rot, (12.0, -6.0, 22.0)):
        assert abs(got - exp) < 0.2, (head_rot, exp)
    torso_loc = res1["state"]["controls"]["torso"]["loc_char_m"]
    for got, exp in zip(torso_loc, (0.0, 0.0, -0.06)):
        assert abs(got - exp) < 1e-3, (torso_loc, exp)

    # Test world_pos_m placement on hand_ik_R
    target_world = [-0.28, -0.32, 1.38]
    res_w = core.apply(bpy.context, rig, {"controls": {"hand_ik_R": {"world_pos_m": target_world}}})
    got_world = res_w["state"]["controls"]["hand_ik_R"]["world_pos_m"]
    err_w = (Vector(got_world) - Vector(target_world)).length
    assert err_w < 0.002, f"world_pos_m mismatch: got={got_world}, target={target_world}"

    # 4. Seamless IK <-> FK switching WITHOUT rig_ui.py
    snap_errors = {}
    # 4a. Clean anatomical hinge arm_L: FK -> IK -> FK must have < 1mm pos and < 0.02 rad full 3D rot
    exp_arm_l = _org_matrices(rig, "arm_L")
    sw_l = ik_fk.switch_limb_mode(bpy.context, rig, "arm_L", "IK", snap=True)
    snap_errors["arm_L_FK_to_IK_hinge"] = _max_org_err(rig, "arm_L", exp_arm_l)
    assert snap_errors["arm_L_FK_to_IK_hinge"][0] < 0.001, snap_errors["arm_L_FK_to_IK_hinge"]
    assert snap_errors["arm_L_FK_to_IK_hinge"][1] < 0.02, snap_errors["arm_L_FK_to_IK_hinge"]
    assert "warning" not in sw_l, sw_l

    exp_arm_l2 = _org_matrices(rig, "arm_L")
    ik_fk.switch_limb_mode(bpy.context, rig, "arm_L", "FK", snap=True)
    snap_errors["arm_L_IK_to_FK"] = _max_org_err(rig, "arm_L", exp_arm_l2)
    assert snap_errors["arm_L_IK_to_FK"][0] < 0.001, snap_errors["arm_L_IK_to_FK"]
    assert snap_errors["arm_L_IK_to_FK"][1] < 0.02, snap_errors["arm_L_IK_to_FK"]

    # 4b. Off-hinge FK pose on arm_L: rot_char_deg=[-55, 0, 0] -> FK -> IK snaps < 2mm + emits axial-roll warning
    off_res = core.apply(
        bpy.context,
        rig,
        {"controls": {"forearm_fk_L": {"rot_char_deg": [-55.0, 0.0, 0.0]}}},
    )
    exp_off = _org_matrices(rig, "arm_L")
    sw_off = ik_fk.switch_limb_mode(bpy.context, rig, "arm_L", "IK", snap=True)
    off_pos, off_rot = _max_org_err(rig, "arm_L", exp_off)
    snap_errors["arm_L_FK_to_IK_off_hinge"] = (off_pos, off_rot)
    assert off_pos < 0.002, (off_pos, off_rot)
    assert "warning" in sw_off, f"Expected axial roll warning for off-hinge pose: {sw_off}"
    # Restore clean pose for remaining tests
    ik_fk.switch_limb_mode(bpy.context, rig, "arm_L", "FK", snap=True)
    core.apply(bpy.context, rig, {"controls": {"forearm_fk_L": {"bend_deg": 55.0}}})

    # 4c. arm_R: IK -> FK -> IK (with pole_vector=True as well!)
    exp_arm_r = _org_matrices(rig, "arm_R")
    ik_fk.switch_limb_mode(bpy.context, rig, "arm_R", "FK", snap=True)
    snap_errors["arm_R_IK_to_FK"] = _max_org_err(rig, "arm_R", exp_arm_r)
    assert snap_errors["arm_R_IK_to_FK"][0] < 0.001, snap_errors["arm_R_IK_to_FK"]
    assert snap_errors["arm_R_IK_to_FK"][1] < 0.02, snap_errors["arm_R_IK_to_FK"]

    ik_fk.set_pole_vector(bpy.context, rig, "arm_R", True)
    exp_arm_r2 = _org_matrices(rig, "arm_R")
    ik_fk.switch_limb_mode(bpy.context, rig, "arm_R", "IK", snap=True)
    snap_errors["arm_R_FK_to_IK_pole"] = _max_org_err(rig, "arm_R", exp_arm_r2)
    assert snap_errors["arm_R_FK_to_IK_pole"][0] < 0.001, snap_errors["arm_R_FK_to_IK_pole"]
    assert snap_errors["arm_R_FK_to_IK_pole"][1] < 0.02, snap_errors["arm_R_FK_to_IK_pole"]

    # 4d. leg_L: IK -> FK -> IK
    exp_leg_l = _org_matrices(rig, "leg_L")
    ik_fk.switch_limb_mode(bpy.context, rig, "leg_L", "FK", snap=True)
    snap_errors["leg_L_IK_to_FK"] = _max_org_err(rig, "leg_L", exp_leg_l)
    assert snap_errors["leg_L_IK_to_FK"][0] < 0.001, snap_errors["leg_L_IK_to_FK"]
    assert snap_errors["leg_L_IK_to_FK"][1] < 0.02, snap_errors["leg_L_IK_to_FK"]

    exp_leg_l2 = _org_matrices(rig, "leg_L")
    ik_fk.switch_limb_mode(bpy.context, rig, "leg_L", "IK", snap=True)
    snap_errors["leg_L_FK_to_IK"] = _max_org_err(rig, "leg_L", exp_leg_l2)
    assert snap_errors["leg_L_FK_to_IK"][0] < 0.001, snap_errors["leg_L_FK_to_IK"]
    assert snap_errors["leg_L_FK_to_IK"][1] < 0.02, snap_errors["leg_L_FK_to_IK"]

    # 5. Atomic rollback on invalid input
    before_bad = core.inspect(rig, compact=True)
    try:
        core.apply(bpy.context, rig, {"controls": {"nonexistent_bone": {"rot_char_deg": [10, 0, 0]}}})
        raise AssertionError("Invalid node accepted")
    except ik_fk.PickerError:
        pass
    try:
        core.apply(bpy.context, rig, {"controls": {"head": {"loc_char_m": [1, 0, 0]}}})
        raise AssertionError("Non-translatable translation accepted")
    except ik_fk.PickerError:
        pass
    try:
        core.apply(bpy.context, rig, {"controls": {"head": {"bend_deg": 45.0}}})
        raise AssertionError("bend_deg accepted on non-hinge node")
    except ik_fk.PickerError:
        pass
    assert core.inspect(rig, compact=True)["controls"] == before_bad["controls"], "Pose mutated on error"

    # 6. Mirror L_to_R + Roundtrip + Restore
    prompt_text = roundtrip.build_prompt(rig, "抬起左臂打招呼")
    assert "head" in prompt_text and "hand_ik_L" in prompt_text and "bend_deg" in prompt_text
    rt_res = roundtrip.apply_reply(
        bpy.context,
        rig,
        '```json\n{"modes": {"arm_L": "IK"}, "controls": {"hand_ik_L": {"loc_char_m": [0.12, -0.25, 0.35]}}, "mirror": "L_to_R"}\n```',
    )
    assert rt_res["state"]["limbs"]["arm_R"]["mode"] == "IK"
    assert abs(rt_res["state"]["controls"]["hand_ik_R"]["loc_char_m"][0] + 0.12) < 0.02
    restored = roundtrip.restore_previous(bpy.context, rig)
    assert restored["state"]["controls"]["hand_ik_R"]["world_pos_m"] == before_bad["controls"]["hand_ik_R"]["world_pos_m"]

    # 7. Save source blend and run batch.py end-to-end in a fresh Blender subprocess
    src_blend = out_dir / "source_rig.blend"
    bpy.ops.wm.save_as_mainfile(filepath=str(src_blend))

    batch_out = out_dir / "batch_run"
    batch_out.mkdir(parents=True, exist_ok=True)
    req_file = batch_out / "request.json"
    req_file.write_text(
        json.dumps(
            {
                "action": "apply",
                "modes": {"arm_L": "IK", "arm_R": "FK"},
                "controls": {
                    "head": {"rot_char_deg": [8.0, 0.0, 25.0]},
                    "hand_ik_L": {"loc_char_m": [0.10, -0.25, 0.30]},
                    "upper_arm_fk_R": {"rot_char_deg": [0.0, -35.0, -15.0]},
                    "forearm_fk_R": {"bend_deg": 60.0},
                },
                "preview": True,
                "annotate": True,
                "views": ["front", "side"],
                "size": 640,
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
    assert proc.returncode == 0, f"batch.py failed:\n{proc.stdout}\n{proc.stderr}"
    assert (batch_out / "report.json").is_file()
    assert (batch_out / "character.blend").is_file()
    assert (batch_out / "front.png").is_file() and (batch_out / "front.png").stat().st_size > 2000
    assert (batch_out / "side.png").is_file() and (batch_out / "side.png").stat().st_size > 2000

    batch_report = json.loads((batch_out / "report.json").read_text(encoding="utf-8"))
    assert batch_report["action"] == "apply"
    assert batch_report["state"]["limbs"]["arm_L"]["mode"] == "IK"
    assert batch_report["state"]["limbs"]["arm_R"]["mode"] == "FK"
    assert "head" in batch_report["preview"]["markers"]["front"]

    # Clean unregister check
    MikuMikuRig.unregister()

    report = {
        "ok": True,
        "snap_errors": {k: {"pos_m": round(v[0], 6), "rot_rad": round(v[1], 6)} for k, v in snap_errors.items()},
        "batch_markers_front": list(batch_report["preview"]["markers"]["front"].keys()),
        "batch_blend": str(batch_out / "character.blend"),
    }
    (out_dir / "selftest_report.json").write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("MMR PICKER BLENDER SELFTEST PASSED", json.dumps(report["snap_errors"]))


if __name__ == "__main__":
    main()

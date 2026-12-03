import os
import sys

repo = os.path.dirname(os.path.abspath(__file__))
if repo not in sys.path:
    sys.path.insert(0, repo)

import bpy
import MikuMikuRig
from MikuMikuRig.rig import preset as rig_preset_module


SOURCE_NAME = "Genesis 9"
RIG_NAME = "Genesis 9_Rig"
TEST_PRESET_NAME = "Genesis9_AutoTest"


def log(message):
    print(f"[TEST] {message}")


def ensure(condition, message):
    if not condition:
        raise AssertionError(message)


def set_active(obj):
    bpy.ops.object.mode_set(mode='OBJECT')
    bpy.ops.object.select_all(action='DESELECT')
    obj.select_set(True)
    bpy.context.view_layer.objects.active = obj


def get_source():
    return bpy.data.objects[SOURCE_NAME]


def get_rig():
    return bpy.data.objects[RIG_NAME]


def result_finished(result):
    return result == {'FINISHED'} or "FINISHED" in result


def test_generate_from_preset():
    scene = bpy.context.scene
    source = get_source()
    ensure("Genesis9" in rig_preset_module.preset_dict_dict["rig"], "Genesis9 preset missing")
    scene.mmr_property.rig_preset_name = "Genesis9"
    old_ptr = get_rig().as_pointer()
    set_active(source)
    result = bpy.ops.mmr.rig_preset()
    ensure(result_finished(result), "Generate rig with Genesis9 preset failed")
    rig = get_rig()
    ensure(rig.as_pointer() != old_ptr, "Rig object was not replaced on regenerate")
    for bone_name in ("upper_arm_fk.L", "forearm_fk.L", "hand_fk.L", "hand_ik.L"):
        ensure(bone_name in rig.pose.bones, f"Missing expected control bone: {bone_name}")
    log("generate_from_preset: pass")


def test_switch_preset_and_regenerate():
    scene = bpy.context.scene
    source = get_source()
    rig_preset_module.preset_dict_dict["rig"][TEST_PRESET_NAME] = dict(
        rig_preset_module.preset_dict_dict["rig"]["Genesis9"]
    )
    scene.mmr_property.rig_preset_name = TEST_PRESET_NAME
    old_ptr = get_rig().as_pointer()
    set_active(source)
    result = bpy.ops.mmr.rig_preset()
    ensure(result_finished(result), "Generate rig after preset switch failed")
    ensure(get_rig().as_pointer() != old_ptr, "Rig was not regenerated after preset switch")
    log("switch_preset_and_regenerate: pass")


def test_regenerate_with_existing_pose_from_selected_rig():
    scene = bpy.context.scene
    scene.mmr_property.rig_preset_name = TEST_PRESET_NAME
    rig = get_rig()
    set_active(rig)
    bpy.ops.object.mode_set(mode='POSE')
    pose_bone = rig.pose.bones["upper_arm_fk.L"]
    pose_bone.rotation_mode = "XYZ"
    pose_bone.rotation_euler = (0.35, -0.15, 0.1)
    bpy.context.view_layer.update()
    old_ptr = rig.as_pointer()
    result = bpy.ops.mmr.rig_preset()
    ensure(result_finished(result), "Regenerate from selected _Rig failed")
    ensure(get_rig().as_pointer() != old_ptr, "Rig was not recreated when regenerating from posed _Rig")
    log("regenerate_with_existing_pose_from_selected_rig: pass")


def test_set_min_ik_loop():
    scene = bpy.context.scene
    rig = get_rig()
    set_active(rig)
    scene.mmr_property.min_ik_loop = 77
    result = bpy.ops.mmr.set_min_ik_loop()
    ensure(result_finished(result), "set_min_ik_loop operator failed")
    ik_constraints = [
        constraint
        for pose_bone in rig.pose.bones
        for constraint in pose_bone.constraints
        if constraint.type == 'IK'
    ]
    ensure(ik_constraints, "No IK constraints found on generated rig")
    ensure(
        min(constraint.iterations for constraint in ik_constraints) >= 77,
        "Not all IK constraints were updated",
    )
    log("set_min_ik_loop: pass")


def main():
    MikuMikuRig.register()
    try:
        test_generate_from_preset()
        test_switch_preset_and_regenerate()
        test_regenerate_with_existing_pose_from_selected_rig()
        test_set_min_ik_loop()
        log("all workflow tests passed")
    finally:
        rig_preset_module.preset_dict_dict["rig"].pop(TEST_PRESET_NAME, None)
        MikuMikuRig.unregister()


if __name__ == "__main__":
    main()

# SPDX-License-Identifier: GPL-3.0-or-later
"""Multi-frame keyframe animation engine for MMR Animation Picker.

Supports Blender 5.3 Layered Actions / Slots, zero-jump mid-animation IK/FK
switching, loop closure (`copy_frame` / `loop`), and synchronized facial
expression keyframing when an `mmd_expression_schema` controller is present.
"""
from __future__ import annotations

import json
import math

import bpy
from bpy_extras import anim_utils

from ..pose_lib import rig_adapter as adapter
from . import core, ik_fk, schema
from .ik_fk import PickerError

_VALID_INTERP = {"BEZIER", "LINEAR", "CONSTANT"}
_EXPR_SCHEMA_TAG = "mmd_expression_schema"

_ALLOWED_ANIMATE_KEYS = {
    "action",
    "rig",
    "action_name",
    "fps",
    "frame_start",
    "frame_end",
    "interpolation",
    "clear_existing",
    "loop",
    "sparse",
    "expression_controller",
    "keyframes",
    # Optional batch/preview/bridge keys
    "preview",
    "annotate",
    "views",
    "size",
    "tile_size",
    "cols",
    "preview_frames",
    "save_blend",
    "preview_dir",
}

_ALLOWED_KEYFRAME_KEYS = {
    "frame",
    "copy_frame",
    "interpolation",
    "expressions",
    "reset",
    "modes",
    "snap_modes",
    "pole_vectors",
    "controls",
    "mirror",
    "select",
}

_POSE_KEYFRAME_KEYS = {
    "reset",
    "modes",
    "snap_modes",
    "pole_vectors",
    "controls",
    "mirror",
    "select",
}


def _find_expression_controller(name: str | None = None):
    if name:
        obj = bpy.data.objects.get(name)
        if obj is None or _EXPR_SCHEMA_TAG not in obj:
            raise PickerError(f"Expression controller {name!r} not found or missing {_EXPR_SCHEMA_TAG}")
        return obj
    candidates = [o for o in bpy.data.objects if _EXPR_SCHEMA_TAG in o]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise PickerError("No mmd_expression_schema controller found in scene")
    raise PickerError(
        "Multiple expression controllers found; specify 'expression_controller': "
        + ", ".join(o.name for o in candidates)
    )


def _expression_schema(ctrl) -> dict:
    return json.loads(ctrl[_EXPR_SCHEMA_TAG])


def _validate_expressions(ctrl, values: dict) -> None:
    if not isinstance(values, dict):
        raise PickerError("keyframe 'expressions' must be an object mapping control_name -> float")
    controls = _expression_schema(ctrl).get("controls", {})
    for name, raw_val in values.items():
        if name not in controls:
            raise PickerError(f"Unknown expression control {name!r} on {ctrl.name}")
        if isinstance(raw_val, bool) or not isinstance(raw_val, (int, float)) or not math.isfinite(float(raw_val)):
            raise PickerError(f"expressions[{name!r}] must be a finite number")
        val = float(raw_val)
        cinfo = controls[name]
        lo = float(cinfo.get("min", 0.0))
        hi = float(cinfo.get("max", 1.0))
        if val < lo - 1e-6 or val > hi + 1e-6:
            raise PickerError(f"expressions[{name!r}]={val} out of range [{lo}, {hi}]")


def _apply_and_key_expressions(ctrl, values: dict[str, float], frame: int) -> list:
    controls = _expression_schema(ctrl).get("controls", {})
    keyed_targets = []
    for name, raw_val in values.items():
        cinfo = controls[name]
        target = bpy.data.objects.get(cinfo["object"])
        if target is None:
            raise PickerError(f"Expression target object {cinfo['object']!r} missing")
        prop = cinfo["property"]
        lo = float(cinfo.get("min", 0.0))
        hi = float(cinfo.get("max", 1.0))
        val = max(lo, min(hi, float(raw_val)))
        target[prop] = val
        target.keyframe_insert(data_path=f"[{json.dumps(prop, ensure_ascii=False)}]", frame=frame)
        if target not in keyed_targets:
            keyed_targets.append(target)
    return keyed_targets


def _key_pose_bone(pb, frame: int, *, key_loc: bool, key_scale: bool = False) -> None:
    if pb.rotation_mode == "QUATERNION":
        pb.keyframe_insert(data_path="rotation_quaternion", frame=frame)
    elif pb.rotation_mode == "AXIS_ANGLE":
        pb.keyframe_insert(data_path="rotation_axis_angle", frame=frame)
    else:
        pb.keyframe_insert(data_path="rotation_euler", frame=frame)
    if key_loc:
        pb.keyframe_insert(data_path="location", frame=frame)
    if key_scale:
        pb.keyframe_insert(data_path="scale", frame=frame)


def _key_limb_props(rig, limb_id: str, frame: int) -> None:
    spec = schema.LIMB_SPECS[limb_id]
    pb = rig.pose.bones.get(spec["prop"])
    if pb is None:
        return
    if "IK_FK" in pb:
        pb.keyframe_insert(data_path='["IK_FK"]', frame=frame)
    if "pole_vector" in pb:
        pb.keyframe_insert(data_path='["pole_vector"]', frame=frame)


def _get_channelbag(id_obj):
    anim = getattr(id_obj, "animation_data", None)
    if anim is None or anim.action is None:
        return None
    action = anim.action
    slot = getattr(anim, "action_slot", None)
    if slot is not None and hasattr(anim_utils, "action_get_channelbag_for_slot"):
        return anim_utils.action_get_channelbag_for_slot(action, slot)
    if hasattr(action, "fcurves"):
        return action
    return None


def _polish_fcurves(
    id_obj,
    frame_interp: dict[int, str],
    constant_props: tuple[str, ...] = ('["IK_FK"]', '["pole_vector"]'),
) -> None:
    bag = _get_channelbag(id_obj)
    if bag is None:
        return
    for fc in bag.fcurves:
        force_const = any(p in fc.data_path for p in constant_props)
        for kp in fc.keyframe_points:
            f_int = int(round(kp.co.x))
            if force_const:
                kp.interpolation = "CONSTANT"
            elif f_int in frame_interp:
                interp = frame_interp[f_int]
                kp.interpolation = interp
                if interp == "BEZIER":
                    kp.handle_left_type = "AUTO_CLAMPED"
                    kp.handle_right_type = "AUTO_CLAMPED"
        fc.update()


def _limb_all_node_ids(nodes: dict[str, dict], limb_id: str) -> list[str]:
    return [nid for nid, spec in nodes.items() if spec["limb"] == limb_id]


def _validate_animate_request(rig, request: dict) -> tuple[list[dict], object | None]:
    if not isinstance(request, dict):
        raise PickerError("Animate request must be a JSON object")
    bad_top = set(request) - _ALLOWED_ANIMATE_KEYS
    if bad_top:
        raise PickerError(f"Unsupported animate keys: {sorted(bad_top)}")

    global_interp = str(request.get("interpolation", "BEZIER")).upper()
    if global_interp not in _VALID_INTERP:
        raise PickerError(f"Invalid interpolation {global_interp!r}; expected one of {sorted(_VALID_INTERP)}")

    if "fps" in request and request["fps"] is not None:
        fps = request["fps"]
        if isinstance(fps, bool) or not isinstance(fps, int) or not (1 <= fps <= 240):
            raise PickerError("'fps' must be an integer in [1, 240]")

    for bound in ("frame_start", "frame_end"):
        if bound in request and request[bound] is not None:
            v = request[bound]
            if isinstance(v, bool) or not isinstance(v, int):
                raise PickerError(f"'{bound}' must be an integer")
    if request.get("frame_start") is not None and request.get("frame_end") is not None:
        if request["frame_start"] > request["frame_end"]:
            raise PickerError("frame_start must be <= frame_end")

    kfs_raw = request.get("keyframes")
    if not isinstance(kfs_raw, list) or not kfs_raw:
        raise PickerError("'keyframes' must be a non-empty list of keyframe objects")

    seen_frames: set[int] = set()
    parsed: list[dict] = []
    has_expressions = False

    for idx, kf in enumerate(kfs_raw):
        if not isinstance(kf, dict):
            raise PickerError(f"keyframes[{idx}] must be an object")
        bad_kf = set(kf) - _ALLOWED_KEYFRAME_KEYS
        if bad_kf:
            raise PickerError(f"Unsupported keys in keyframes[{idx}]: {sorted(bad_kf)}")
        frame = kf.get("frame")
        if isinstance(frame, bool) or not isinstance(frame, int):
            raise PickerError(f"keyframes[{idx}].frame must be an integer")
        if frame in seen_frames:
            raise PickerError(f"Duplicate keyframe frame: {frame}")
        seen_frames.add(frame)

        interp = str(kf.get("interpolation", global_interp)).upper()
        if interp not in _VALID_INTERP:
            raise PickerError(f"keyframes[{idx}].interpolation invalid: {interp!r}")

        pose_payload = {k: v for k, v in kf.items() if k in _POSE_KEYFRAME_KEYS}
        if pose_payload:
            core._validate_payload(rig, pose_payload)
        if "expressions" in kf and kf["expressions"] is not None:
            has_expressions = True

        parsed.append({**kf, "frame": frame, "interpolation": interp})

    parsed.sort(key=lambda item: item["frame"])

    earlier_frames: set[int] = set()
    for kf in parsed:
        if "copy_frame" in kf and kf["copy_frame"] is not None:
            cf = kf["copy_frame"]
            if isinstance(cf, bool) or not isinstance(cf, int) or cf not in earlier_frames:
                raise PickerError(
                    f"Keyframe {kf['frame']} copy_frame={cf!r} must reference an earlier frame in keyframes"
                )
        earlier_frames.add(kf["frame"])

    expr_ctrl = None
    if has_expressions:
        expr_ctrl = _find_expression_controller(request.get("expression_controller"))
        for kf in parsed:
            if "expressions" in kf and kf["expressions"] is not None:
                _validate_expressions(expr_ctrl, kf["expressions"])

    return parsed, expr_ctrl


def animate(context, rig, request: dict) -> dict:
    """Apply multi-frame keyframed pose & optional expression animation to `rig`."""
    keyframes, expr_ctrl = _validate_animate_request(rig, request)
    scene = context.scene
    nodes = core.resolve_nodes(rig)
    limbs = core._available_limbs(rig)

    if request.get("loop", False) and len(keyframes) >= 2:
        last_f = keyframes[-1]["frame"]
        end_f = request.get("frame_end")
        if keyframes[-1].get("copy_frame") != keyframes[0]["frame"] and end_f is not None and end_f > last_f:
            keyframes.append({
                "frame": end_f,
                "copy_frame": keyframes[0]["frame"],
                "interpolation": keyframes[-1]["interpolation"],
            })

    if request.get("fps") is not None:
        scene.render.fps = int(request["fps"])
    scene.frame_start = int(request["frame_start"]) if request.get("frame_start") is not None else keyframes[0]["frame"]
    scene.frame_end = int(request["frame_end"]) if request.get("frame_end") is not None else keyframes[-1]["frame"]

    anim = rig.animation_data_create()
    action_name = request.get("action_name")
    if action_name:
        act = bpy.data.actions.get(action_name) or bpy.data.actions.new(action_name)
        anim.action = act
        slot = next((s for s in act.slots if s.target_id_type == "OBJECT" and s.name_display == rig.name), None)
        if slot is None:
            slot = act.slots.new("OBJECT", rig.name)
        anim.action_slot = slot

    if request.get("clear_existing", False):
        bag = _get_channelbag(rig)
        if bag is not None:
            bag.fcurves.clear()
        if expr_ctrl is not None:
            ebag = _get_channelbag(expr_ctrl)
            if ebag is not None:
                ebag.fcurves.clear()

    # Collect union of all controls & limbs touched across keyframes
    touched_nodes: set[str] = set()
    switching_limbs: set[str] = set()
    for kf in keyframes:
        if kf.get("reset") is True:
            touched_nodes.update(nodes.keys())
        elif isinstance(kf.get("reset"), list):
            touched_nodes.update(core._expand_targets(nodes, kf["reset"]))
        for nid in (kf.get("controls") or {}):
            touched_nodes.add(nid)
            mid = nodes[nid].get("mirror_id")
            if kf.get("mirror") and mid and mid in nodes:
                touched_nodes.add(mid)
        if kf.get("mirror"):
            for nid, spec in nodes.items():
                if spec.get("mirror_id") in touched_nodes:
                    touched_nodes.add(nid)
        for lid in (kf.get("modes") or {}):
            switching_limbs.add(lid)
            touched_nodes.update(_limb_all_node_ids(nodes, lid))
        for lid in (kf.get("pole_vectors") or {}):
            switching_limbs.add(lid)
            touched_nodes.update(_limb_all_node_ids(nodes, lid))

    if not touched_nodes:
        touched_nodes.update(nodes.keys())

    # Include ik_base bones for limbs that are IK or switching modes
    ik_base_bones: set[str] = set()
    for lid, spec in schema.LIMB_SPECS.items():
        if lid in limbs and (limbs[lid]["mode"] == "IK" or lid in switching_limbs):
            ik_base_bones.add(spec["ik_base"])

    sparse = bool(request.get("sparse", False))
    warnings: list[str] = []
    frame_snapshots: dict[int, dict] = {}
    frame_expr_values: dict[int, dict[str, float]] = {}
    frame_interp: dict[int, str] = {}
    prev_modes = {lid: st["mode"] for lid, st in limbs.items()}
    prev_frame: int | None = None
    animated_expr_keys: set[str] = set()
    expr_targets_touched: list = []

    with adapter.pose_operation(context, rig):
        for kf_idx, kf in enumerate(keyframes):
            f = kf["frame"]
            frame_interp[f] = kf["interpolation"]
            scene.frame_set(f)

            # Determine if any limb changes mode on this keyframe
            req_modes = kf.get("modes") or {}
            switching_here = [
                lid for lid, target in req_modes.items()
                if target.upper() == "TOGGLE" or target.upper() != prev_modes.get(lid)
            ]

            # Hold IK_FK / pole_vector at frame - 1 so no interpolation occurs prior to the switch
            if switching_here and prev_frame is not None and f - prev_frame > 1:
                hold_f = f - 1
                scene.frame_set(hold_f)
                frame_interp.setdefault(hold_f, kf["interpolation"])
                for lid in switching_here:
                    _key_limb_props(rig, lid, hold_f)
                    for nid in _limb_all_node_ids(nodes, lid):
                        spec = nodes[nid]
                        _key_pose_bone(rig.pose.bones[spec["bone"]], hold_f, key_loc=spec["translatable"])
                    ik_b = schema.LIMB_SPECS[lid]["ik_base"]
                    if ik_b in rig.pose.bones:
                        _key_pose_bone(rig.pose.bones[ik_b], hold_f, key_loc=False, key_scale=True)
                scene.frame_set(f)

            if kf.get("copy_frame") is not None:
                cf = kf["copy_frame"]
                core._restore_snapshot(context, rig, frame_snapshots[cf])
                pose_payload = {k: v for k, v in kf.items() if k in _POSE_KEYFRAME_KEYS}
                if pose_payload:
                    res = core.apply(context, rig, pose_payload, record_backup=False)
                    warnings.extend(res["warnings"])
                if expr_ctrl is not None and cf in frame_expr_values:
                    merged_expr = dict(frame_expr_values[cf])
                    if kf.get("expressions"):
                        merged_expr.update(kf["expressions"])
                    expr_targets_touched.extend(_apply_and_key_expressions(expr_ctrl, merged_expr, f))
                    frame_expr_values[f] = merged_expr
                    animated_expr_keys.update(merged_expr.keys())
            else:
                pose_payload = {k: v for k, v in kf.items() if k in _POSE_KEYFRAME_KEYS}
                if pose_payload:
                    res = core.apply(context, rig, pose_payload, record_backup=False)
                    warnings.extend(res["warnings"])
                if expr_ctrl is not None and kf.get("expressions"):
                    expr_vals = dict(kf["expressions"])
                    expr_targets_touched.extend(_apply_and_key_expressions(expr_ctrl, expr_vals, f))
                    frame_expr_values[f] = expr_vals
                    animated_expr_keys.update(expr_vals.keys())

            frame_snapshots[f] = core._export_snapshot(rig)
            limbs_now = core._available_limbs(rig)
            prev_modes = {lid: st["mode"] for lid, st in limbs_now.items()}

            if sparse and kf_idx > 0:
                frame_nodes = set(kf.get("controls") or {})
                for lid in switching_here:
                    frame_nodes.update(_limb_all_node_ids(nodes, lid))
            else:
                frame_nodes = touched_nodes

            for nid in sorted(frame_nodes):
                spec = nodes[nid]
                _key_pose_bone(rig.pose.bones[spec["bone"]], f, key_loc=spec["translatable"])
            for bname in sorted(ik_base_bones):
                pb = rig.pose.bones.get(bname)
                if pb is not None:
                    _key_pose_bone(pb, f, key_loc=False, key_scale=True)
            for lid in limbs_now:
                _key_limb_props(rig, lid, f)

            prev_frame = f

        _polish_fcurves(rig, frame_interp)
        for tgt in dict.fromkeys(expr_targets_touched):
            _polish_fcurves(tgt, frame_interp, constant_props=())

    scene.frame_set(keyframes[0]["frame"])
    context.view_layer.update()

    act = rig.animation_data.action if rig.animation_data else None
    return {
        "action": "animate",
        "action_name": act.name if act else None,
        "fps": int(scene.render.fps),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "keyframe_frames": [kf["frame"] for kf in keyframes],
        "animated_controls": sorted(touched_nodes),
        "expression_controls": sorted(animated_expr_keys),
        "warnings": list(dict.fromkeys(warnings)),
        "state": core.inspect(rig),
    }


def inspect_timeline(context, rig) -> dict:
    """Return active action name, frame range, fps, and existing keyframe frame indices."""
    scene = context.scene
    bag = _get_channelbag(rig)
    frames: set[int] = set()
    if bag is not None:
        for fc in bag.fcurves:
            for kp in fc.keyframe_points:
                frames.add(int(round(kp.co.x)))
    act = rig.animation_data.action if getattr(rig, "animation_data", None) else None
    return {
        "action": "inspect_timeline",
        "rig": rig.name,
        "action_name": act.name if act else None,
        "fps": int(scene.render.fps),
        "frame_current": int(scene.frame_current),
        "frame_start": int(scene.frame_start),
        "frame_end": int(scene.frame_end),
        "keyframe_frames": sorted(frames),
    }

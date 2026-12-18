# SPDX-License-Identifier: GPL-3.0-or-later
"""AI-first semantic pose & selection engine for MMR/Rigify rigs."""
from __future__ import annotations

import json
import math

import bpy
from mathutils import Euler, Quaternion, Vector

from ..pose_lib import rig_adapter as adapter
from . import ik_fk, schema
from .ik_fk import PickerError

BACKUP_PROP = "mmr_picker_previous_pose"

_ALLOWED_APPLY_KEYS = {
    "action",
    "rig",
    "reset",
    "modes",
    "snap_modes",
    "pole_vectors",
    "controls",
    "mirror",
    "select",
    # Optional batch/preview/bridge keys ignored by core.apply when passed via dispatch
    "preview",
    "annotate",
    "views",
    "size",
    "save_blend",
    "preview_dir",
}

_ALLOWED_CONTROL_KEYS = {
    "reset",
    "rot_char_deg",
    "delta_rot_char_deg",
    "local_rot_deg",
    "bend_deg",
    "loc_char_m",
    "delta_loc_char_m",
    "world_pos_m",
}

_HINGE_NODES = {"forearm_fk_L", "forearm_fk_R", "shin_fk_L", "shin_fk_R"}


def is_mmr_rig(obj) -> bool:
    if obj is None or obj.type != "ARMATURE":
        return False
    pbones = obj.pose.bones
    return "torso" in pbones and (
        "upper_arm_parent.L" in pbones or "thigh_parent.L" in pbones or bool(obj.data.get("rig_id"))
    )


def find_rig(context, rig_name: str | None = None):
    if rig_name:
        obj = bpy.data.objects.get(rig_name)
        if obj is None:
            raise ik_fk.PickerError(f"Armature {rig_name!r} not found")
        if not is_mmr_rig(obj):
            raise ik_fk.PickerError(f"Object {rig_name!r} is not an MMR/Rigify control rig")
        return obj

    active = getattr(context, "active_object", None) or getattr(context, "object", None)
    if is_mmr_rig(active):
        return active

    scene = getattr(context, "scene", None)
    candidates = [o for o in (scene.objects if scene else bpy.data.objects) if is_mmr_rig(o)]
    if not candidates:
        candidates = [o for o in bpy.data.objects if is_mmr_rig(o)]
    if len(candidates) == 1:
        return candidates[0]
    if not candidates:
        raise ik_fk.PickerError("No MMR/Rigify control rig found in scene")
    raise ik_fk.PickerError(
        "Multiple MMR/Rigify rigs found; specify 'rig': " + ", ".join(o.name for o in candidates)
    )


def resolve_nodes(rig) -> dict[str, dict]:
    pbones = rig.pose.bones
    resolved: dict[str, dict] = {}
    for spec in schema.PICKER_NODES:
        bone_name = next((b for b in spec["bones"] if b in pbones), None)
        if bone_name is not None:
            resolved[spec["id"]] = {**spec, "bone": bone_name}
    return resolved


def _available_limbs(rig) -> dict[str, dict]:
    out = {}
    for limb_id, spec in schema.LIMB_SPECS.items():
        if spec["prop"] in rig.pose.bones:
            out[limb_id] = ik_fk.get_limb_state(rig, limb_id)
    return out


def _is_node_active(spec: dict, limbs: dict[str, dict]) -> bool:
    limb_id = spec["limb"]
    role = spec["mode_role"]
    if limb_id is None or limb_id not in limbs or role == "always":
        return True
    state = limbs[limb_id]
    if role == "FK":
        return state["mode"] == "FK"
    if role == "IK":
        return state["mode"] == "IK"
    if role == "IK_POLE":
        return state["mode"] == "IK" and state["pole_vector"]
    return True


def _rest_quat(rig, bone_name: str) -> Quaternion:
    return rig.data.bones[bone_name].matrix_local.to_quaternion().normalized()


def bone_rot_to_char_quat(rig, bone_name: str) -> Quaternion:
    pb = rig.pose.bones[bone_name]
    q_rest = _rest_quat(rig, bone_name)
    return (q_rest @ ik_fk._pose_quat(pb) @ q_rest.inverted()).normalized()


def bone_rot_to_char_deg(rig, bone_name: str) -> list[float]:
    eul = bone_rot_to_char_quat(rig, bone_name).to_euler("XYZ")
    return [round(math.degrees(v), 2) for v in (eul.x, eul.y, eul.z)]


def set_bone_rot_char_deg(rig, bone_name: str, rot_deg, *, delta: bool = False) -> None:
    pb = rig.pose.bones[bone_name]
    q_rest = _rest_quat(rig, bone_name)
    q_req = Euler(tuple(math.radians(v) for v in rot_deg), "XYZ").to_quaternion()
    if delta:
        q_char = (q_req @ bone_rot_to_char_quat(rig, bone_name)).normalized()
    else:
        q_char = q_req.normalized()
    q_local = (q_rest.inverted() @ q_char @ q_rest).normalized()
    ik_fk._set_pose_quat(pb, q_local)


def set_bone_local_rot_deg(rig, bone_name: str, rot_deg) -> None:
    pb = rig.pose.bones[bone_name]
    q_local = Euler(tuple(math.radians(v) for v in rot_deg), "XYZ").to_quaternion()
    ik_fk._set_pose_quat(pb, q_local)


def bone_loc_char_m(rig, bone_name: str) -> list[float]:
    pb = rig.pose.bones[bone_name]
    v = _rest_quat(rig, bone_name) @ pb.location
    return [round(v.x, 4), round(v.y, 4), round(v.z, 4)]


def set_bone_loc_char_m(rig, bone_name: str, loc_m, *, delta: bool = False) -> None:
    pb = rig.pose.bones[bone_name]
    q_rest = _rest_quat(rig, bone_name)
    req = Vector(tuple(float(v) for v in loc_m))
    if delta:
        cur = q_rest @ pb.location
        target_char = cur + req
    else:
        target_char = req
    pb.location = q_rest.inverted() @ target_char


def set_bone_world_pos_m(context, rig, bone_name: str, world_pos_m) -> None:
    pb = rig.pose.bones[bone_name]
    target_arm = rig.matrix_world.inverted() @ Vector(tuple(float(v) for v in world_pos_m))
    mat = pb.matrix.copy()
    mat.translation = target_arm
    pb.matrix = mat
    context.view_layer.update()


def _body_height_m(rig) -> float:
    candidates = ("head", "foot_fk.L", "foot_fk.R", "foot_ik.L", "foot_ik.R")
    zs = [rig.data.bones[n].head_local.z for n in candidates if n in rig.data.bones]
    if len(zs) < 2:
        return 0.0
    return round(max(zs) - min(zs), 4)


def _landmarks_world_m(rig) -> dict[str, list[float]]:
    out = {}
    mw = rig.matrix_world
    pbones = rig.pose.bones
    for lm_id, candidates in schema.LANDMARK_BONES.items():
        bname = next((b for b in candidates if b in pbones), None)
        if bname is not None:
            pos = mw @ pbones[bname].head
            out[lm_id] = [round(pos.x, 4), round(pos.y, 4), round(pos.z, 4)]
    return out


def _bone_selected(rig, bone_name: str) -> bool:
    pb = rig.pose.bones.get(bone_name)
    if pb is None:
        return False
    return bool(getattr(pb, "select", False))


def inspect(rig, *, compact: bool = False) -> dict:
    bpy.context.view_layer.update()
    limbs = _available_limbs(rig)
    nodes = resolve_nodes(rig)
    controls = {}
    selected = []
    mw = rig.matrix_world

    for node_id, spec in nodes.items():
        bname = spec["bone"]
        active = _is_node_active(spec, limbs)
        sel = _bone_selected(rig, bname)
        if sel:
            selected.append(node_id)
        entry = {
            "bone": bname,
            "tag": spec["tag"],
            "group": spec["group"],
            "active": active,
            "selected": sel,
            "rot_char_deg": bone_rot_to_char_deg(rig, bname),
        }
        if spec["translatable"]:
            entry["loc_char_m"] = bone_loc_char_m(rig, bname)
        if spec["translatable"] or (spec["limb"] and active and spec["mode_role"] == "IK"):
            wpos = mw @ rig.pose.bones[bname].head
            entry["world_pos_m"] = [round(wpos.x, 4), round(wpos.y, 4), round(wpos.z, 4)]
        if not compact and spec["soft_rot_limits_deg"] is not None:
            entry["soft_limits_deg"] = [list(r) for r in spec["soft_rot_limits_deg"]]
        controls[node_id] = entry

    return {
        "schema": schema.SCHEMA_VERSION,
        "rig": rig.name,
        "rig_id": rig.data.get("rig_id"),
        "height_m": _body_height_m(rig),
        "frame": {
            "x": "+char_left",
            "y": "+back / -front",
            "z": "+up",
            "units": {"pos": "meters", "rot": "degrees"},
        },
        "limbs": limbs,
        "landmarks_world_m": _landmarks_world_m(rig),
        "controls": controls,
        "selected": selected,
    }


def _expand_targets(nodes: dict[str, dict], targets: list[str]) -> list[str]:
    out: list[str] = []
    for item in targets:
        if not isinstance(item, str):
            raise PickerError(f"Target must be string, got {type(item).__name__}")
        if item == "all":
            out.extend(nodes.keys())
        elif item in nodes:
            out.append(item)
        else:
            grouped = [nid for nid, spec in nodes.items() if spec["group"] == item]
            if not grouped:
                raise PickerError(f"Unknown picker node or group: {item!r}")
            out.extend(grouped)
    # Deduplicate preserving order
    return list(dict.fromkeys(out))


def select_nodes(context, rig, targets: list[str], *, extend: bool = False, toggle: bool = False) -> list[str]:
    nodes = resolve_nodes(rig)
    resolved_ids = _expand_targets(nodes, targets)

    if getattr(context, "object", None) is not rig:
        if context.object and context.object.mode != "OBJECT":
            bpy.ops.object.mode_set(mode="OBJECT")
        bpy.ops.object.select_all(action="DESELECT")
        rig.select_set(True)
        context.view_layer.objects.active = rig
    if rig.mode != "POSE":
        bpy.ops.object.mode_set(mode="POSE")

    if not extend and not toggle:
        for pb in rig.pose.bones:
            pb.select = False

    last_bone = None
    for nid in resolved_ids:
        bname = nodes[nid]["bone"]
        pb = rig.pose.bones[bname]
        pb.select = (not pb.select) if toggle else True
        if pb.select:
            last_bone = rig.data.bones[bname]

    if last_bone is not None:
        rig.data.bones.active = last_bone

    return [nid for nid, spec in nodes.items() if _bone_selected(rig, spec["bone"])]


def _validate_vec3(value, field: str) -> tuple[float, float, float]:
    if not isinstance(value, (list, tuple)) or len(value) != 3:
        raise PickerError(f"{field} must be a 3-element array [x, y, z]")
    out = []
    for v in value:
        if isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(float(v)):
            raise PickerError(f"{field} elements must be finite numbers")
        out.append(float(v))
    return (out[0], out[1], out[2])


def _validate_payload(rig, payload: dict) -> dict[str, dict]:
    if not isinstance(payload, dict):
        raise PickerError("Payload must be a JSON object")
    unknown_top = set(payload) - _ALLOWED_APPLY_KEYS
    if unknown_top:
        raise PickerError(f"Unsupported payload keys: {sorted(unknown_top)}")

    nodes = resolve_nodes(rig)
    limbs = _available_limbs(rig)

    if "reset" in payload:
        r = payload["reset"]
        if not isinstance(r, (bool, list)):
            raise PickerError("'reset' must be a boolean or list of node/group IDs")
        if isinstance(r, list):
            _expand_targets(nodes, r)

    if "modes" in payload:
        modes = payload["modes"]
        if not isinstance(modes, dict):
            raise PickerError("'modes' must be an object mapping limb_id -> IK|FK|TOGGLE")
        for limb_id, target in modes.items():
            if limb_id not in limbs:
                raise PickerError(f"Unknown or unavailable limb in modes: {limb_id!r}")
            if not isinstance(target, str) or target.upper() not in {"IK", "FK", "TOGGLE"}:
                raise PickerError(f"Invalid mode {target!r} for {limb_id}; expected IK, FK, or TOGGLE")

    if "pole_vectors" in payload:
        pv = payload["pole_vectors"]
        if not isinstance(pv, dict):
            raise PickerError("'pole_vectors' must be an object mapping limb_id -> bool")
        for limb_id, enabled in pv.items():
            if limb_id not in limbs:
                raise PickerError(f"Unknown or unavailable limb in pole_vectors: {limb_id!r}")
            if not isinstance(enabled, bool):
                raise PickerError(f"pole_vectors[{limb_id!r}] must be boolean")

    if "controls" in payload:
        ctrls = payload["controls"]
        if not isinstance(ctrls, dict):
            raise PickerError("'controls' must be an object mapping node_id -> transform spec")
        for nid, spec in ctrls.items():
            if nid not in nodes:
                raise PickerError(f"Unknown or unavailable picker node: {nid!r}")
            if not isinstance(spec, dict):
                raise PickerError(f"controls[{nid!r}] must be an object")
            bad = set(spec) - _ALLOWED_CONTROL_KEYS
            if bad:
                raise PickerError(f"Unsupported keys for controls[{nid!r}]: {sorted(bad)}")
            rot_keys = [k for k in ("rot_char_deg", "delta_rot_char_deg", "local_rot_deg", "bend_deg") if k in spec]
            if len(rot_keys) > 1:
                raise PickerError(f"controls[{nid!r}] cannot combine {rot_keys}")
            for k in rot_keys:
                if k == "bend_deg":
                    if nid not in _HINGE_NODES:
                        raise PickerError(f"controls[{nid!r}] does not support bend_deg (only {sorted(_HINGE_NODES)})")
                    val = spec[k]
                    if isinstance(val, bool) or not isinstance(val, (int, float)) or not math.isfinite(float(val)):
                        raise PickerError(f"controls[{nid}].bend_deg must be a finite number")
                else:
                    _validate_vec3(spec[k], f"controls[{nid}].{k}")
            loc_keys = [k for k in ("loc_char_m", "delta_loc_char_m", "world_pos_m") if k in spec]
            if len(loc_keys) > 1:
                raise PickerError(f"controls[{nid!r}] cannot combine {loc_keys}")
            if loc_keys and not nodes[nid]["translatable"]:
                raise PickerError(f"controls[{nid!r}] ({nodes[nid]['bone']}) does not support translation")
            for k in loc_keys:
                _validate_vec3(spec[k], f"controls[{nid}].{k}")
            if "reset" in spec and not isinstance(spec["reset"], bool):
                raise PickerError(f"controls[{nid!r}].reset must be boolean")

    if "mirror" in payload and payload["mirror"] is not None:
        if payload["mirror"] not in {"L_to_R", "R_to_L"}:
            raise PickerError("'mirror' must be 'L_to_R' or 'R_to_L'")

    if "select" in payload and payload["select"] is not None:
        if not isinstance(payload["select"], list):
            raise PickerError("'select' must be a list of node/group IDs")
        _expand_targets(nodes, payload["select"])

    return nodes


def _export_snapshot(rig) -> dict:
    bones_to_save = {spec["bone"] for spec in resolve_nodes(rig).values()}
    for spec in schema.LIMB_SPECS.values():
        bones_to_save.add(spec["prop"])
        bones_to_save.update(spec["fk"])
        bones_to_save.update((spec["ik_base"], spec["pole"], spec["ik_end"]))
        bones_to_save.update(spec["extra"])
    snap = {}
    for bname in sorted(bones_to_save):
        pb = rig.pose.bones.get(bname)
        if pb is None:
            continue
        snap[bname] = {
            "loc": [float(v) for v in pb.location],
            "mode": pb.rotation_mode,
            "quat": [float(v) for v in pb.rotation_quaternion],
            "euler": [float(v) for v in pb.rotation_euler],
            "axis": [float(v) for v in pb.rotation_axis_angle],
            "scale": [float(v) for v in pb.scale],
            "props": {
                k: (bool(v) if isinstance(v, bool) else (int(v) if isinstance(v, int) else float(v)))
                for k, v in pb.items()
                if isinstance(v, (int, float, bool))
            },
        }
    return snap


def _restore_snapshot(context, rig, snap: dict) -> None:
    with adapter.pose_operation(context, rig):
        for bname, entry in snap.items():
            pb = rig.pose.bones.get(bname)
            if pb is None:
                continue
            pb.rotation_mode = entry["mode"]
            pb.location = entry["loc"]
            pb.rotation_quaternion = entry["quat"]
            pb.rotation_euler = entry["euler"]
            pb.rotation_axis_angle = entry["axis"]
            pb.scale = entry["scale"]
            for k, v in entry.get("props", {}).items():
                pb[k] = v
        rig.update_tag()
        context.view_layer.update()


def _check_soft_limits(nid: str, spec: dict, rot_deg: list[float], warnings: list[str]) -> None:
    limits = spec.get("soft_rot_limits_deg")
    if not limits:
        return
    for axis, val, (lo, hi) in zip(("X", "Y", "Z"), rot_deg, limits):
        if val < lo or val > hi:
            warnings.append(
                f"{nid} {axis} rotation {val:.1f} deg exceeds comfortable range [{lo:.0f}, {hi:.0f}]"
            )


def apply(context, rig, payload: dict, *, record_backup: bool = True) -> dict:
    nodes = _validate_payload(rig, payload)
    previous = _export_snapshot(rig) if record_backup else None

    warnings: list[str] = []
    mode_changes: list[dict] = []
    applied_controls: list[str] = []

    with adapter.pose_operation(context, rig):
        # 1. Reset
        reset_req = payload.get("reset", False)
        if reset_req is True:
            for spec in nodes.values():
                ik_fk._reset_bone_basis(rig.pose.bones[spec["bone"]])
            for lspec in schema.LIMB_SPECS.values():
                pb_base = rig.pose.bones.get(lspec["ik_base"])
                if pb_base is not None:
                    ik_fk._reset_bone_basis(pb_base)
            context.view_layer.update()
        elif isinstance(reset_req, list) and reset_req:
            for nid in _expand_targets(nodes, reset_req):
                ik_fk._reset_bone_basis(rig.pose.bones[nodes[nid]["bone"]])
            context.view_layer.update()

        # 2. Switch limb IK/FK modes
        snap_modes = bool(payload.get("snap_modes", True))
        for limb_id, target_mode in (payload.get("modes") or {}).items():
            res = ik_fk.switch_limb_mode(context, rig, limb_id, target_mode, snap=snap_modes)
            mode_changes.append(res)
            if "warning" in res:
                warnings.append(res["warning"])

        # 3. Pole vectors
        for limb_id, enabled in (payload.get("pole_vectors") or {}).items():
            res = ik_fk.set_pole_vector(context, rig, limb_id, enabled)
            mode_changes.append(res)
            if "warning" in res:
                warnings.append(res["warning"])

        limbs_now = _available_limbs(rig)

        # 4. Controls in hierarchical parent-first order
        ctrls_req = payload.get("controls") or {}
        for nid in schema.NODE_ORDER:
            if nid not in ctrls_req:
                continue
            spec = nodes[nid]
            bname = spec["bone"]
            pb = rig.pose.bones[bname]
            cspec = ctrls_req[nid]

            if not _is_node_active(spec, limbs_now):
                warnings.append(
                    f"{nid} ({bname}) is inactive under current {spec['limb']} mode ({limbs_now[spec['limb']]['mode']})"
                )

            if cspec.get("reset"):
                ik_fk._reset_bone_basis(pb)
                context.view_layer.update()

            if "rot_char_deg" in cspec:
                set_bone_rot_char_deg(rig, bname, cspec["rot_char_deg"], delta=False)
                if any(pb.lock_rotation):
                    local_eul = ik_fk._pose_quat(pb).to_euler("XYZ")
                    locked_deg = [
                        abs(math.degrees(local_eul[idx]))
                        for idx, locked in enumerate(pb.lock_rotation)
                        if locked
                    ]
                    if locked_deg and max(locked_deg) > 5.0:
                        warnings.append(
                            f"{nid} ({bname}) has locked local axes (off-hinge {max(locked_deg):.1f} deg); "
                            "prefer 'bend_deg' or 'local_rot_deg' for clean hinge bending"
                        )
            elif "delta_rot_char_deg" in cspec:
                set_bone_rot_char_deg(rig, bname, cspec["delta_rot_char_deg"], delta=True)
            elif "local_rot_deg" in cspec:
                set_bone_local_rot_deg(rig, bname, cspec["local_rot_deg"])
            elif "bend_deg" in cspec:
                set_bone_local_rot_deg(rig, bname, (float(cspec["bend_deg"]), 0.0, 0.0))

            if "loc_char_m" in cspec:
                set_bone_loc_char_m(rig, bname, cspec["loc_char_m"], delta=False)
            elif "delta_loc_char_m" in cspec:
                set_bone_loc_char_m(rig, bname, cspec["delta_loc_char_m"], delta=True)
            elif "world_pos_m" in cspec:
                set_bone_world_pos_m(context, rig, bname, cspec["world_pos_m"])

            context.view_layer.update()
            _check_soft_limits(nid, spec, bone_rot_to_char_deg(rig, bname), warnings)
            applied_controls.append(nid)

        # 5. Optional Mirror L <-> R
        mirror_dir = payload.get("mirror")
        if mirror_dir in {"L_to_R", "R_to_L"}:
            src_side = "L" if mirror_dir == "L_to_R" else "R"
            dst_side = "R" if mirror_dir == "L_to_R" else "L"
            for base in ("arm", "leg"):
                src_limb, dst_limb = f"{base}_{src_side}", f"{base}_{dst_side}"
                if src_limb in limbs_now and dst_limb in limbs_now:
                    src_mode = limbs_now[src_limb]["mode"]
                    if limbs_now[dst_limb]["mode"] != src_mode:
                        mode_changes.append(
                            ik_fk.switch_limb_mode(context, rig, dst_limb, src_mode, snap=False)
                        )
                    src_pv = limbs_now[src_limb]["pole_vector"]
                    if limbs_now[dst_limb]["pole_vector"] != src_pv:
                        rig.pose.bones[schema.LIMB_SPECS[dst_limb]["prop"]]["pole_vector"] = src_pv
            for nid in schema.NODE_ORDER:
                if nid not in nodes:
                    continue
                spec = nodes[nid]
                mid = spec.get("mirror_id")
                if not mid or mid not in nodes or not nid.endswith(f"_{src_side}"):
                    continue
                src_bone = spec["bone"]
                dst_bone = nodes[mid]["bone"]
                q_src = bone_rot_to_char_quat(rig, src_bone)
                q_mir = Quaternion((q_src.w, q_src.x, -q_src.y, -q_src.z)).normalized()
                q_rest_dst = _rest_quat(rig, dst_bone)
                ik_fk._set_pose_quat(rig.pose.bones[dst_bone], (q_rest_dst.inverted() @ q_mir @ q_rest_dst).normalized())
                if spec["translatable"] and nodes[mid]["translatable"]:
                    lx, ly, lz = bone_loc_char_m(rig, src_bone)
                    set_bone_loc_char_m(rig, dst_bone, (-lx, ly, lz), delta=False)
                applied_controls.append(mid)
            context.view_layer.update()

        # 6. Optional Selection
        if "select" in payload and payload["select"] is not None:
            select_nodes(context, rig, payload["select"], extend=False, toggle=False)

    if previous is not None:
        rig[BACKUP_PROP] = json.dumps(previous, ensure_ascii=False)

    return {
        "applied_controls": list(dict.fromkeys(applied_controls)),
        "mode_changes": mode_changes,
        "warnings": warnings,
        "state": inspect(rig),
    }


def restore_previous(context, rig) -> dict:
    raw = rig.get(BACKUP_PROP)
    if not raw:
        raise PickerError("No previous pose backup available to restore")
    snap = json.loads(raw)
    _restore_snapshot(context, rig, snap)
    del rig[BACKUP_PROP]
    return {"applied_controls": [], "mode_changes": [], "warnings": [], "state": inspect(rig)}


def dispatch(context, request: dict) -> dict:
    """Unified pure-data entrypoint for headless batch, live TCP bridge, and scripts."""
    if not isinstance(request, dict):
        raise PickerError("Request must be a JSON object")
    rig = find_rig(context, request.get("rig"))
    action = request.get("action")
    if action is None:
        if "keyframes" in request and request["keyframes"] is not None:
            action = "animate"
        else:
            mutation_keys = {"reset", "modes", "pole_vectors", "controls", "mirror", "select"}
            action = "apply" if any(k in request and request[k] is not None for k in mutation_keys) else "inspect"

    if action == "inspect":
        return {"action": "inspect", "state": inspect(rig)}
    if action == "inspect_timeline":
        from . import animate
        return animate.inspect_timeline(context, rig)
    if action == "animate":
        from . import animate
        return animate.animate(context, rig, request)
    if action == "restore":
        res = restore_previous(context, rig)
        return {"action": "restore", **res}
    if action == "apply":
        payload = {k: v for k, v in request.items() if k not in {"action", "rig", "preview", "annotate", "views", "size", "save_blend", "preview_dir"}}
        res = apply(context, rig, payload)
        return {"action": "apply", **res}
    raise PickerError(f"Unknown action {action!r}; expected inspect, inspect_timeline, apply, animate, or restore")

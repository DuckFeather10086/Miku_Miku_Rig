# SPDX-License-Identifier: GPL-3.0-or-later
"""Self-contained seamless IK <-> FK switching for MMR/Rigify rigs.

Works even when Rigify's generated rig_ui.py operators are not registered
(e.g. headless Blender without --enable-autoexec or newly loaded files).
"""
from __future__ import annotations

import math

import bpy
from mathutils import Matrix, Quaternion, Vector

from ..pose_lib import rig_adapter as adapter
from . import schema


class PickerError(ValueError):
    pass


def _pose_quat(pb) -> Quaternion:
    if pb.rotation_mode == "QUATERNION":
        return pb.rotation_quaternion.normalized()
    if pb.rotation_mode == "AXIS_ANGLE":
        return Quaternion(Vector(pb.rotation_axis_angle[1:]), pb.rotation_axis_angle[0]).normalized()
    return pb.rotation_euler.to_quaternion().normalized()


def _set_pose_quat(pb, quat: Quaternion) -> None:
    q = quat.normalized()
    if pb.rotation_mode == "QUATERNION":
        pb.rotation_quaternion = q
    elif pb.rotation_mode == "AXIS_ANGLE":
        axis, angle = q.to_axis_angle()
        pb.rotation_axis_angle = (angle, axis.x, axis.y, axis.z)
    else:
        pb.rotation_euler = q.to_euler(pb.rotation_mode, pb.rotation_euler)


def _reset_bone_basis(pb) -> None:
    pb.location = (0.0, 0.0, 0.0)
    pb.scale = (1.0, 1.0, 1.0)
    _set_pose_quat(pb, Quaternion((1.0, 0.0, 0.0, 0.0)))


def _require_limb(rig, limb_id: str) -> dict:
    spec = schema.LIMB_SPECS.get(limb_id)
    if spec is None:
        raise PickerError(f"Unknown limb: {limb_id!r}; expected one of {tuple(schema.LIMB_SPECS)}")
    required = [spec["prop"], *spec["fk"], *spec["org"], spec["ik_base"], spec["pole"], spec["ik_end"], *spec["extra"]]
    missing = [n for n in required if n not in rig.pose.bones]
    if missing:
        raise PickerError(f"Rig {rig.name!r} is missing bones for {limb_id}: {missing}")
    return spec


def get_limb_mode(rig, limb_id: str) -> str:
    spec = _require_limb(rig, limb_id)
    val = float(rig.pose.bones[spec["prop"]].get("IK_FK", 0.0))
    return "IK" if val < 0.5 else "FK"


def get_limb_state(rig, limb_id: str) -> dict:
    spec = _require_limb(rig, limb_id)
    prop = rig.pose.bones[spec["prop"]]
    ik_fk = float(prop.get("IK_FK", 0.0))
    return {
        "mode": "IK" if ik_fk < 0.5 else "FK",
        "ik_fk": round(ik_fk, 4),
        "pole_vector": bool(prop.get("pole_vector", False)),
        "ik_stretch": round(float(prop.get("IK_Stretch", 1.0)), 4),
    }


def _limb_org_matrices(rig, spec: dict) -> list[Matrix]:
    return [rig.pose.bones[name].matrix.copy() for name in spec["org"]]


def _quat_angle(a: Matrix, b: Matrix) -> float:
    ang = a.to_quaternion().rotation_difference(b.to_quaternion()).angle
    return min(ang, abs(2.0 * math.pi - ang))


def _dir_angle(a: Matrix, b: Matrix) -> float:
    va = a.to_3x3().col[1].normalized()
    vb = b.to_3x3().col[1].normalized()
    return va.angle(vb, 0.0)


def _check_match(rig, spec: dict, expected: list[Matrix]) -> tuple[float, float, float]:
    actual = _limb_org_matrices(rig, spec)
    size = max(rig.data.bones[name].length for name in spec["fk"])
    pos_err = max((a.translation - b.translation).length for a, b in zip(actual, expected))
    end_rot_err = _quat_angle(actual[2], expected[2])
    dir_err = max(_dir_angle(actual[i], expected[i]) for i in (0, 1))
    full_rot_limb = max(_quat_angle(actual[i], expected[i]) for i in (0, 1))

    if pos_err > max(size * 0.005, 2e-3) or end_rot_err > 0.025 or dir_err > 0.025:
        raise PickerError(
            f"{spec['prop']} IK/FK match jumped: pos_err={pos_err:.5f}m, "
            f"end_rot={end_rot_err:.4f}rad, dir_err={dir_err:.4f}rad"
        )
    roll_warn_deg = math.degrees(full_rot_limb)
    return pos_err, end_rot_err, roll_warn_deg


def _snap_ik_to_fk(context, rig, spec: dict) -> float:
    expected = _limb_org_matrices(rig, spec)
    for fk_name, org_name, expected_m in zip(spec["fk"], spec["org"], expected):
        rest_delta = rig.data.bones[org_name].matrix_local.inverted() @ rig.data.bones[fk_name].matrix_local
        pb_fk = rig.pose.bones[fk_name]
        pb_fk.matrix = expected_m @ rest_delta
        context.view_layer.update()
    rig.pose.bones[spec["prop"]]["IK_FK"] = 1.0
    rig.update_tag()
    context.view_layer.update()
    _, _, roll_warn_deg = _check_match(rig, spec, expected)
    return roll_warn_deg


def _initial_pole_position(expected: list[Matrix], limb_len: float, fallback_pole_pos: Vector) -> Vector:
    p0 = expected[0].translation
    p1 = expected[1].translation
    p2 = expected[2].translation
    chord = p2 - p0
    if chord.length_squared > 1e-8:
        t = (p1 - p0).dot(chord) / chord.length_squared
        proj = p0 + chord * t
        perp = p1 - proj
    else:
        perp = Vector((0.0, 0.0, 0.0))
    if perp.length < 1e-4:
        candidate = expected[0].to_3x3() @ Vector((0.0, 0.0, -1.0))
        if chord.length_squared > 1e-8:
            c_dir = chord.normalized()
            candidate = candidate - c_dir * candidate.dot(c_dir)
        perp = candidate if candidate.length > 1e-4 else (fallback_pole_pos - p1)
    if perp.length < 1e-5:
        perp = Vector((0.0, 1.0, 0.0))
    return (p0 + p2) * 0.5 + perp.normalized() * limb_len


def _golden_minimize(fn, lo: float, hi: float, iters: int = 18) -> float:
    inv_phi = (math.sqrt(5.0) - 1.0) / 2.0
    c = hi - inv_phi * (hi - lo)
    d = lo + inv_phi * (hi - lo)
    fc = fn(c)
    fd = fn(d)
    for _ in range(iters):
        if fc < fd:
            hi = d
            d = c
            fd = fc
            c = hi - inv_phi * (hi - lo)
            fc = fn(c)
        else:
            lo = c
            c = d
            fc = fd
            d = lo + inv_phi * (hi - lo)
            fd = fn(d)
    best = (lo + hi) * 0.5
    fn(best)
    return best


def _refine_ik_match(context, rig, spec: dict, expected: list[Matrix]) -> None:
    """Two-stage IK alignment: 1-DOF twist/pole golden search + scale correction."""
    prop = rig.pose.bones[spec["prop"]]
    base = rig.pose.bones[spec["ik_base"]]
    pole = rig.pose.bones[spec["pole"]]
    end = rig.pose.bones[spec["ik_end"]]
    use_pole = bool(prop.get("pole_vector", False))
    allow_stretch = float(prop.get("IK_Stretch", 1.0)) > 1e-4

    exp_y0 = expected[0].to_3x3().col[1].normalized()
    exp_p1 = expected[1].translation

    if use_pole:
        axis = expected[-1].translation - expected[0].translation
        axis = axis.normalized() if axis.length > 1e-6 else Vector((0.0, 0.0, 1.0))
        center = expected[0].translation.copy()
        pole_base_mat = pole.matrix.copy()

        def eval_angle(theta: float) -> float:
            mat = pole_base_mat.copy()
            mat.translation = center + Matrix.Rotation(theta, 3, axis) @ (pole_base_mat.translation - center)
            pole.matrix = mat
            context.view_layer.update()
            actual = _limb_org_matrices(rig, spec)
            act_y0 = actual[0].to_3x3().col[1].normalized()
            return (actual[1].translation - exp_p1).length + 0.1 * (act_y0 - exp_y0).length
    else:
        if base.rotation_mode in {"QUATERNION", "AXIS_ANGLE"}:
            base.rotation_mode = "ZXY"

        def eval_angle(theta: float) -> float:
            base.rotation_euler[1] = theta
            context.view_layer.update()
            actual = _limb_org_matrices(rig, spec)
            act_y0 = actual[0].to_3x3().col[1].normalized()
            return (actual[1].translation - exp_p1).length + 0.1 * (act_y0 - exp_y0).length

    # Stage A: 16-sample global sweep + golden-section refinement (avoids 180-deg flip)
    n_samples = 16
    step = (2.0 * math.pi) / n_samples
    best_theta = 0.0
    best_err = float("inf")
    for k in range(n_samples):
        theta = -math.pi + k * step
        err = eval_angle(theta)
        if err < best_err:
            best_err = err
            best_theta = theta
    _golden_minimize(eval_angle, best_theta - step, best_theta + step, iters=18)

    # Stage B: Rigify-style multiplicative scale correction when IK_Stretch is enabled
    if allow_stretch:
        input_scale = expected[0].to_scale()
        for _ in range(4):
            cur_scale = rig.pose.bones[spec["org"][0]].matrix.to_scale()
            base.scale = [v * i / max(c, 1e-6) for v, i, c in zip(base.scale, input_scale, cur_scale)]
            context.view_layer.update()
            if all(abs((c - i) / max(i, 1e-6)) < 1e-3 for i, c in zip(input_scale, cur_scale)):
                break

    # Stage C: Minor end-effector position polish if IK solver left > 0.3 mm residual
    actual = _limb_org_matrices(rig, spec)
    end_delta = expected[2].translation - actual[2].translation
    if 3e-4 < end_delta.length < 0.03:
        end_mat = end.matrix.copy()
        end_mat.translation = end_mat.translation + end_delta
        end.matrix = end_mat
        context.view_layer.update()


def _snap_fk_to_ik(context, rig, spec: dict) -> float:
    expected = _limb_org_matrices(rig, spec)
    prop = rig.pose.bones[spec["prop"]]
    pb_base = rig.pose.bones[spec["ik_base"]]
    pb_pole = rig.pose.bones[spec["pole"]]
    pb_end = rig.pose.bones[spec["ik_end"]]

    for extra_name in spec["extra"]:
        _reset_bone_basis(rig.pose.bones[extra_name])

    if not bool(prop.get("pole_vector", False)):
        pb_base.rotation_mode = "ZXY"
    _reset_bone_basis(pb_base)
    context.view_layer.update()

    end_rest_delta = rig.data.bones[spec["org"][2]].matrix_local.inverted() @ rig.data.bones[spec["ik_end"]].matrix_local
    pb_end.matrix = expected[2] @ end_rest_delta
    context.view_layer.update()

    limb_len = sum(rig.data.bones[n].length for n in spec["fk"][:2])
    if bool(prop.get("pole_vector", False)):
        pole_world = _initial_pole_position(expected, max(limb_len, 0.2), pb_pole.matrix.translation)
        pmat = pb_pole.matrix.copy()
        pmat.translation = pole_world
        pb_pole.matrix = pmat
        context.view_layer.update()

    prop["IK_FK"] = 0.0
    rig.update_tag()
    context.view_layer.update()

    _refine_ik_match(context, rig, spec, expected)
    _, _, roll_warn_deg = _check_match(rig, spec, expected)
    return roll_warn_deg


def switch_limb_mode(
    context,
    rig,
    limb_id: str,
    target_mode: str = "TOGGLE",
    *,
    snap: bool = True,
) -> dict:
    """Switch a limb between IK and FK, optionally snapping seamlessly."""
    spec = _require_limb(rig, limb_id)
    mode_req = str(target_mode).upper()
    if mode_req not in {"IK", "FK", "TOGGLE"}:
        raise PickerError(f"Invalid target_mode {target_mode!r}; expected IK, FK, or TOGGLE")

    current = get_limb_mode(rig, limb_id)
    desired = ("FK" if current == "IK" else "IK") if mode_req == "TOGGLE" else mode_req

    if current == desired:
        return {"limb": limb_id, "changed": False, **get_limb_state(rig, limb_id)}

    roll_warn_deg = 0.0
    with adapter.pose_operation(context, rig):
        if not snap:
            rig.pose.bones[spec["prop"]]["IK_FK"] = 0.0 if desired == "IK" else 1.0
            rig.update_tag()
            context.view_layer.update()
        elif desired == "FK":
            roll_warn_deg = _snap_ik_to_fk(context, rig, spec)
        else:
            roll_warn_deg = _snap_fk_to_ik(context, rig, spec)

    out = {"limb": limb_id, "changed": True, "from": current, **get_limb_state(rig, limb_id)}
    if roll_warn_deg > 5.0:
        out["warning"] = (
            f"{limb_id} axial roll differs by {roll_warn_deg:.1f} deg due to 1-DOF IK hinge constraint"
        )
    return out


def set_pole_vector(context, rig, limb_id: str, enabled: bool) -> dict:
    """Enable/disable pole_vector on a limb while preserving the current limb pose."""
    spec = _require_limb(rig, limb_id)
    prop = rig.pose.bones[spec["prop"]]
    current = bool(prop.get("pole_vector", False))
    desired = bool(enabled)
    if current == desired:
        return {"limb": limb_id, "changed": False, **get_limb_state(rig, limb_id)}

    mode = get_limb_mode(rig, limb_id)
    roll_warn_deg = 0.0
    with adapter.pose_operation(context, rig):
        expected = _limb_org_matrices(rig, spec)
        prop["pole_vector"] = desired
        if mode == "IK":
            limb_len = sum(rig.data.bones[n].length for n in spec["fk"][:2])
            pb_base = rig.pose.bones[spec["ik_base"]]
            if desired:
                pole_pos = _initial_pole_position(
                    expected, max(limb_len, 0.2), rig.pose.bones[spec["pole"]].matrix.translation
                )
                pb_pole = rig.pose.bones[spec["pole"]]
                pmat = pb_pole.matrix.copy()
                pmat.translation = pole_pos
                pb_pole.matrix = pmat
            else:
                pb_base.rotation_mode = "ZXY"
                _reset_bone_basis(pb_base)
            context.view_layer.update()
            _refine_ik_match(context, rig, spec, expected)
            _, _, roll_warn_deg = _check_match(rig, spec, expected)
        else:
            rig.update_tag()
            context.view_layer.update()

    out = {"limb": limb_id, "changed": True, **get_limb_state(rig, limb_id)}
    if roll_warn_deg > 5.0:
        out["warning"] = (
            f"{limb_id} axial roll differs by {roll_warn_deg:.1f} deg due to 1-DOF IK hinge constraint"
        )
    return out

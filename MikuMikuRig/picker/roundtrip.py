# SPDX-License-Identifier: GPL-3.0-or-later
"""Capability-grounded AI prompt builder and validated JSON pose/animation roundtrip."""
from __future__ import annotations

import json

_ALLOWED_POSE_KEYS = {
    "reset",
    "modes",
    "snap_modes",
    "pole_vectors",
    "controls",
    "mirror",
    "select",
}

_ALLOWED_ANIMATE_KEYS = {
    "action",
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
}

_ALLOWED_REPLY_KEYS = _ALLOWED_POSE_KEYS | _ALLOWED_ANIMATE_KEYS


def _compact_rig_summary(rig) -> dict:
    from . import core

    state = core.inspect(rig, compact=True)
    return {
        "rig": state["rig"],
        "height_m": state["height_m"],
        "limbs": state["limbs"],
        "landmarks_world_m": state["landmarks_world_m"],
        "controls": {
            nid: {
                k: v
                for k, v in info.items()
                if k in ("active", "rot_char_deg", "loc_char_m", "world_pos_m")
            }
            for nid, info in state["controls"].items()
        },
    }


def build_prompt(rig, goal: str = "") -> str:
    """Build a concise, grounded prompt containing the rig's live state and axis rules."""
    summary = _compact_rig_summary(rig)
    target = goal.strip() or "【在这里填写想要的全身动作描述】"
    return (
        "请为这个 Blender MMR/Rigify 角色编排全身姿态。\n"
        f"目标：{target}\n\n"
        "坐标与旋转约定（角色自身坐标系，单位：度 / 米）：\n"
        "- +X = 角色左手方向（左移/低头+X）；-Y = 角色正面（前倾-X/前伸-Y）；+Z = 向上（左转+Z）。\n"
        "- 只使用 controls 中已列出的 node_id；不要编造骨骼名或输出 Python 代码。\n"
        "- 四肢仅操作当前 active=true 的控制器，或先在 modes 中切换 IK / FK（默认无缝对齐）。\n"
        "- IK 末端（hand_ik_L/R, foot_ik_L/R）可用 world_pos_m（世界坐标米）或 loc_char_m（角色系相对位移米）+ rot_char_deg。\n"
        "- FK 链与躯干/头颈用 rot_char_deg: [rx, ry, rz]（或增量 delta_rot_char_deg）；肘/膝铰链（forearm_fk_L/R, shin_fk_L/R）优先用 bend_deg 避免轴向扭转。\n\n"
        "只回复一个 JSON 对象，例如：\n"
        '{\n'
        '  "reset": false,\n'
        '  "modes": {"arm_L": "IK", "arm_R": "FK"},\n'
        '  "controls": {\n'
        '    "head": {"rot_char_deg": [10, 0, -18]},\n'
        '    "hand_ik_L": {"loc_char_m": [0.05, -0.25, 0.15]}\n'
        '  }\n'
        '}\n\n'
        "角色当前状态：\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
    )


def build_animate_prompt(rig, goal: str = "") -> str:
    """Build a multi-frame keyframe animation prompt (with optional expression sync)."""
    import bpy
    from . import animate as anim_mod

    summary = _compact_rig_summary(rig)
    timeline = anim_mod.inspect_timeline(bpy.context, rig)
    expr_controls = None
    try:
        ctrl = anim_mod._find_expression_controller(None)
        expr_controls = list(anim_mod._expression_schema(ctrl).get("controls", {}).keys())
    except Exception:
        expr_controls = None

    target = goal.strip() or "【在这里填写想要的循环/分段动画描述，如：自然呼吸并抬手招手】"
    expr_hint = (
        f"- 检测到表情控制器，可在关键帧加 \"expressions\": {{控制名: 数值}}，可用名: {expr_controls[:24]}\n"
        if expr_controls
        else ""
    )
    return (
        "请为这个 Blender MMR/Rigify 角色编排多帧关键帧动画。\n"
        f"目标：{target}\n\n"
        "约定（角色自身坐标系，单位：度 / 米）：\n"
        "- +X = 角色左手方向；-Y = 角色正面；+Z = 向上。\n"
        "- 只使用 controls 中的 node_id；肘/膝铰链（forearm_fk_L/R, shin_fk_L/R）优先用 bend_deg。\n"
        "- 如需循环动画，在最后一帧设 \"copy_frame\": 1（或设 \"loop\": true）。\n"
        "- 如需中途切换 IK/FK，直接在对应帧写 \"modes\"，系统会自动在上一帧锁定过渡避免跳变。\n"
        + expr_hint
        + "\n只回复一个 JSON 对象，例如：\n"
        '{\n'
        '  "action": "animate",\n'
        '  "fps": 30,\n'
        '  "interpolation": "BEZIER",\n'
        '  "keyframes": [\n'
        '    {"frame": 1, "modes": {"arm_L": "IK", "leg_L": "IK", "leg_R": "IK"}, "controls": {"torso": {"loc_char_m": [0, 0, 0]}}},\n'
        '    {"frame": 18, "controls": {"torso": {"loc_char_m": [0, 0, -0.04]}, "hand_ik_L": {"loc_char_m": [0.10, -0.24, 0.30]}}},\n'
        '    {"frame": 36, "copy_frame": 1}\n'
        '  ]\n'
        '}\n\n'
        "当前时间轴："
        + json.dumps(timeline, ensure_ascii=False)
        + "\n角色当前状态：\n"
        + json.dumps(summary, ensure_ascii=False, indent=2)
    )


def _unique_object(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"JSON 包含重复字段: {key}")
        result[key] = value
    return result


def parse_reply(text: str) -> dict:
    """Parse raw JSON or a ```json fenced block, rejecting duplicate/unknown keys."""
    raw = text.strip()
    if raw.startswith("```"):
        lines = raw.splitlines()
        if len(lines) < 3 or lines[0].strip().lower() not in ("```", "```json") or lines[-1].strip() != "```":
            raise ValueError("请粘贴完整 JSON，或一个完整的 ```json 代码块")
        raw = "\n".join(lines[1:-1]).strip()

    data = json.loads(raw, object_pairs_hook=_unique_object)
    if not isinstance(data, dict):
        raise ValueError("JSON 顶层必须是对象")
    extra = set(data) - _ALLOWED_REPLY_KEYS
    if extra:
        raise ValueError(f"JSON 包含不支持的字段: {sorted(extra)}")
    has_pose = any(k in data for k in ("reset", "modes", "pole_vectors", "controls", "mirror", "select"))
    has_anim = "keyframes" in data or data.get("action") == "animate"
    if not has_pose and not has_anim:
        raise ValueError("JSON 至少需包含 controls、modes、reset、mirror 或 keyframes 之一")
    return data


def apply_reply(context, rig, text: str) -> dict:
    from . import core

    payload = parse_reply(text)
    if "keyframes" in payload or payload.get("action") == "animate":
        payload_with_rig = {"action": "animate", "rig": rig.name, **payload}
        return core.dispatch(context, payload_with_rig)
    return core.apply(context, rig, payload)


def restore_previous(context, rig) -> dict:
    from . import core

    return core.restore_previous(context, rig)

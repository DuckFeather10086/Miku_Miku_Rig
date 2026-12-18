# SPDX-License-Identifier: GPL-3.0-or-later
"""Capability-grounded AI prompt builder and validated JSON pose roundtrip."""
from __future__ import annotations

import json

_ALLOWED_REPLY_KEYS = {
    "reset",
    "modes",
    "snap_modes",
    "pole_vectors",
    "controls",
    "mirror",
    "select",
}


def build_prompt(rig, goal: str = "") -> str:
    """Build a concise, grounded prompt containing the rig's live state and axis rules."""
    from . import core

    state = core.inspect(rig, compact=True)
    summary = {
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
    if not any(k in data for k in ("reset", "modes", "pole_vectors", "controls", "mirror", "select")):
        raise ValueError("JSON 至少需包含 controls、modes、reset 或 mirror 之一")
    return data


def apply_reply(context, rig, text: str) -> dict:
    from . import core

    payload = parse_reply(text)
    return core.apply(context, rig, payload)


def restore_previous(context, rig) -> dict:
    from . import core

    return core.restore_previous(context, rig)

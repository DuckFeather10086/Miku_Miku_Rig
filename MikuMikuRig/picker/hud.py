# SPDX-License-Identifier: GPL-3.0-or-later
"""Route 1: Native 3D Viewport floating 2D Animation Picker HUD (gpu + blf)."""
from __future__ import annotations

import json
import math

import blf
import bpy
import gpu
from gpu_extras.batch import batch_for_shader

from . import core, ik_fk, schema

_FONT_ID = 0


class _HUDState:
    running: bool = False
    draw_handle = None
    # Bottom-right anchor offset & size (logical pixels before ui_scale)
    x: float | None = None
    y: float | None = None
    w: float = 260.0
    h: float = 410.0
    collapsed: bool = False

    hover_kind: str | None = None
    hover_id: str | None = None
    hover_label: str = ""

    drag_mode: str | None = None  # "move" | "resize" | "box"
    drag_start: tuple[float, float] = (0.0, 0.0)
    orig_rect: tuple[float, float, float, float] = (0.0, 0.0, 260.0, 410.0)
    box_cur: tuple[float, float] = (0.0, 0.0)
    status_text: str = ""


_state = _HUDState()


def is_hud_open() -> bool:
    return _state.running


def _ui_scale(context) -> float:
    try:
        return max(0.75, float(context.preferences.system.ui_scale))
    except Exception:
        return 1.0


def _ensure_rect(region) -> tuple[float, float, float, float]:
    scale = _ui_scale(bpy.context)
    min_w, min_h = 200.0 * scale, 290.0 * scale
    if _state.x is None or _state.y is None:
        _state.w = 265.0 * scale
        _state.h = 415.0 * scale
        _state.x = max(16.0, region.width - _state.w - 22.0)
        _state.y = 24.0

    w = max(min_w, min(_state.w, max(min_w, region.width - 20.0)))
    header_h = 26.0 * scale
    h = header_h if _state.collapsed else max(min_h, min(_state.h, max(min_h, region.height - 20.0)))
    x = max(8.0, min(_state.x, max(8.0, region.width - w - 8.0)))
    y = max(8.0, min(_state.y, max(8.0, region.height - h - 8.0)))
    return (x, y, w, h)


def _layout_metrics(rect: tuple[float, float, float, float], scale: float) -> dict:
    x, y, w, h = rect
    header_h = 26.0 * scale
    footer_h = 28.0 * scale
    pad = 10.0 * scale
    canvas = (x + pad, y + footer_h + pad * 0.6, w - pad * 2.0, max(20.0, h - header_h - footer_h - pad * 1.6))

    btn_close = (x + w - 22.0 * scale, y + h - header_h + 4.0 * scale, 18.0 * scale, 18.0 * scale)
    btn_collapse = (x + w - 43.0 * scale, y + h - header_h + 4.0 * scale, 18.0 * scale, 18.0 * scale)
    resize_grip = (x, y, 14.0 * scale, 14.0 * scale)
    header = (x, y + h - header_h, w, header_h)

    actions = [
        ("reset", "Reset"),
        ("mirror", "Mirror"),
        ("copy_ai", "CopyAI"),
        ("paste_ai", "Paste"),
        ("undo_ai", "Undo"),
    ]
    action_rects = []
    gap = 4.0 * scale
    inner_x = x + 16.0 * scale
    inner_w = max(80.0, w - 24.0 * scale)
    bw = (inner_w - gap * (len(actions) - 1)) / len(actions)
    by = y + 5.0 * scale
    bh = footer_h - 9.0 * scale
    for idx, (aid, label) in enumerate(actions):
        action_rects.append((aid, label, (inner_x + idx * (bw + gap), by, bw, bh)))

    return {
        "header": header,
        "btn_close": btn_close,
        "btn_collapse": btn_collapse,
        "resize_grip": resize_grip,
        "canvas": canvas,
        "actions": action_rects,
        "scale": scale,
    }


def _in_rect(mx: float, my: float, r: tuple[float, float, float, float]) -> bool:
    return r[0] <= mx <= r[0] + r[2] and r[1] <= my <= r[1] + r[3]


def _uv_to_px(u: float, v: float, canvas: tuple[float, float, float, float]) -> tuple[float, float]:
    cx, cy, cw, ch = canvas
    return (cx + u * cw, cy + v * ch)


def _draw_quad(shader, x: float, y: float, w: float, h: float, color: tuple[float, float, float, float]) -> None:
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h))
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_rect_outline(shader, x: float, y: float, w: float, h: float, color: tuple[float, float, float, float], width: float = 1.0) -> None:
    verts = ((x, y), (x + w, y), (x + w, y + h), (x, y + h), (x, y))
    gpu.state.line_width_set(width)
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_circle(shader, cx: float, cy: float, r: float, color: tuple[float, float, float, float], segments: int = 18) -> None:
    verts = [(cx, cy)]
    for i in range(segments + 1):
        ang = 2.0 * math.pi * i / segments
        verts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_circle_outline(shader, cx: float, cy: float, r: float, color: tuple[float, float, float, float], width: float = 1.5, segments: int = 18) -> None:
    verts = []
    for i in range(segments + 1):
        ang = 2.0 * math.pi * i / segments
        verts.append((cx + math.cos(ang) * r, cy + math.sin(ang) * r))
    gpu.state.line_width_set(width)
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_diamond(shader, cx: float, cy: float, r: float, color: tuple[float, float, float, float]) -> None:
    verts = ((cx, cy + r), (cx + r, cy), (cx, cy - r), (cx - r, cy))
    batch = batch_for_shader(shader, "TRI_FAN", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_diamond_outline(shader, cx: float, cy: float, r: float, color: tuple[float, float, float, float], width: float = 1.5) -> None:
    verts = ((cx, cy + r), (cx + r, cy), (cx, cy - r), (cx - r, cy), (cx, cy + r))
    gpu.state.line_width_set(width)
    batch = batch_for_shader(shader, "LINE_STRIP", {"pos": verts})
    shader.bind()
    shader.uniform_float("color", color)
    batch.draw(shader)


def _draw_text(x: float, y: float, text: str, size: float, color: tuple[float, float, float, float]) -> None:
    blf.position(_FONT_ID, x, y, 0)
    blf.size(_FONT_ID, max(9, int(round(size))))
    blf.color(_FONT_ID, *color)
    blf.draw(_FONT_ID, text)


def _node_geometry(node: dict, canvas: tuple[float, float, float, float]) -> tuple[float, float, float, float]:
    cx, cy = _uv_to_px(node["uv"][0], node["uv"][1], canvas)
    base = min(canvas[2], canvas[3])
    s = max(4.5, node["size"] * base)
    shape = node["shape"]
    if shape == "bar":
        return (cx, cy, s * 1.15, max(5.0, s * 0.24))
    if shape == "pill":
        return (cx, cy, s * 0.85, max(5.5, s * 0.48))
    return (cx, cy, s, s)


def _hit_test(context, mx: float, my: float) -> tuple[str | None, str | None, str]:
    region = context.region
    rect = _ensure_rect(region)
    if not _in_rect(mx, my, rect):
        return (None, None, "")
    scale = _ui_scale(context)
    m = _layout_metrics(rect, scale)

    if _in_rect(mx, my, m["btn_close"]):
        return ("close", "close", "Close HUD")
    if _in_rect(mx, my, m["btn_collapse"]):
        return ("collapse", "collapse", "Collapse / Expand")
    if _in_rect(mx, my, m["header"]):
        return ("header", "header", "Drag to move")
    if _state.collapsed:
        return ("panel", "panel", "")
    if _in_rect(mx, my, m["resize_grip"]):
        return ("resize", "resize", "Drag to resize")

    for aid, label, arect in m["actions"]:
        if _in_rect(mx, my, arect):
            return ("action", aid, label)

    rig = None
    try:
        rig = core.find_rig(context)
    except Exception:
        rig = None

    if rig is not None:
        limbs = core._available_limbs(rig)
        canvas = m["canvas"]
        bw, bh = 54.0 * scale, 18.0 * scale
        for lid, uv in schema.LIMB_BADGE_UV.items():
            if lid not in limbs:
                continue
            bx, by = _uv_to_px(uv[0], uv[1], canvas)
            brect = (bx - bw * 0.5, by - bh * 0.5, bw, bh)
            if _in_rect(mx, my, brect):
                return ("badge", lid, f"Toggle {schema.LIMB_SPECS[lid]['short']} IK/FK")

        nodes = core.resolve_nodes(rig)
        # Prefer active nodes when overlapping, then reverse draw order.
        ordered = sorted(
            nodes.values(),
            key=lambda spec: (1 if core._is_node_active(spec, limbs) else 0),
            reverse=True,
        )
        for spec in ordered:
            cx, cy, rx, ry = _node_geometry(spec, canvas)
            if abs(mx - cx) <= rx + 3.0 and abs(my - cy) <= ry + 3.0:
                return ("node", spec["id"], f"{spec['label']} ({spec['bone']})")

    return ("canvas", "canvas", "")


def _draw_callback() -> None:
    if not _state.running:
        return
    try:
        context = bpy.context
        region = context.region
        if region is None or context.area is None or context.area.type != "VIEW_3D":
            return

        rect = _ensure_rect(region)
        x, y, w, h = rect
        scale = _ui_scale(context)
        m = _layout_metrics(rect, scale)
        shader = gpu.shader.from_builtin("UNIFORM_COLOR")
        gpu.state.blend_set("ALPHA")

        # Panel background + border
        _draw_quad(shader, x, y, w, h, (0.08, 0.09, 0.12, 0.86))
        _draw_rect_outline(shader, x, y, w, h, (0.30, 0.35, 0.44, 0.90), 1.2)

        # Header
        hx, hy, hw, hh = m["header"]
        _draw_quad(shader, hx, hy, hw, hh, (0.13, 0.15, 0.20, 0.95))

        try:
            rig = core.find_rig(context)
        except Exception:
            rig = None

        title = f"MMR Picker · {rig.name}" if rig is not None else "MMR Picker (No Rig)"
        if len(title) > 24:
            title = title[:23] + "…"
        _draw_text(hx + 8.0 * scale, hy + 7.0 * scale, title, 11.5 * scale, (0.92, 0.94, 0.98, 1.0))

        # Collapse & Close buttons
        for kind, brect, label, col in (
            ("collapse", m["btn_collapse"], "+" if _state.collapsed else "-", (0.25, 0.30, 0.38, 0.9)),
            ("close", m["btn_close"], "x", (0.55, 0.22, 0.24, 0.9)),
        ):
            hov = _state.hover_kind == kind
            c = (min(1.0, col[0] + 0.18), min(1.0, col[1] + 0.18), min(1.0, col[2] + 0.18), 1.0) if hov else col
            _draw_quad(shader, *brect, c)
            _draw_text(brect[0] + 5.0 * scale, brect[1] + 4.0 * scale, label, 11.0 * scale, (0.96, 0.96, 0.98, 1.0))

        if _state.collapsed:
            gpu.state.blend_set("NONE")
            return

        canvas = m["canvas"]
        # Silhouette guide lines
        line_verts = []
        for u1, v1, u2, v2 in schema.SILHOUETTE_SEGMENTS:
            line_verts.append(_uv_to_px(u1, v1, canvas))
            line_verts.append(_uv_to_px(u2, v2, canvas))
        gpu.state.line_width_set(1.5)
        batch_lines = batch_for_shader(shader, "LINES", {"pos": line_verts})
        shader.bind()
        shader.uniform_float("color", (0.34, 0.40, 0.50, 0.55))
        batch_lines.draw(shader)

        if rig is not None:
            limbs = core._available_limbs(rig)
            nodes = core.resolve_nodes(rig)

            # IK/FK Badges
            bw, bh = 54.0 * scale, 18.0 * scale
            for lid, uv in schema.LIMB_BADGE_UV.items():
                if lid not in limbs:
                    continue
                mode = limbs[lid]["mode"]
                bx, by = _uv_to_px(uv[0], uv[1], canvas)
                rx, ry = bx - bw * 0.5, by - bh * 0.5
                is_hov = _state.hover_kind == "badge" and _state.hover_id == lid
                if mode == "IK":
                    bg = (0.12, 0.52, 0.68, 0.95 if is_hov else 0.85)
                    fg = (0.85, 0.97, 1.0, 1.0)
                else:
                    bg = (0.68, 0.45, 0.12, 0.95 if is_hov else 0.85)
                    fg = (1.0, 0.95, 0.84, 1.0)
                _draw_quad(shader, rx, ry, bw, bh, bg)
                _draw_rect_outline(shader, rx, ry, bw, bh, (0.85, 0.90, 0.98, 0.7 if is_hov else 0.35), 1.0)
                short = schema.LIMB_SPECS[lid]["short"].split()[0] + " " + mode
                _draw_text(rx + 6.0 * scale, ry + 4.0 * scale, short, 10.0 * scale, fg)

            # Picker Nodes (inactive first, active on top)
            ordered_nodes = sorted(
                nodes.values(),
                key=lambda spec: (1 if core._is_node_active(spec, limbs) else 0),
            )
            for spec in ordered_nodes:
                nid = spec["id"]
                bname = spec["bone"]
                active = core._is_node_active(spec, limbs)
                selected = core._bone_selected(rig, bname)
                hovered = _state.hover_kind == "node" and _state.hover_id == nid
                cx, cy, rx, ry = _node_geometry(spec, canvas)

                role = spec["mode_role"]
                if not active:
                    fill = (0.20, 0.22, 0.26, 0.45)
                    outline = (0.42, 0.45, 0.52, 0.55)
                elif role in ("IK", "IK_POLE"):
                    fill = (0.18, 0.76, 0.94, 0.92)
                    outline = (0.80, 0.98, 1.0, 0.95)
                elif role == "FK":
                    fill = (0.94, 0.64, 0.18, 0.92)
                    outline = (1.0, 0.92, 0.74, 0.95)
                else:
                    fill = (0.36, 0.84, 0.48, 0.90)
                    outline = (0.82, 0.98, 0.86, 0.95)

                if selected:
                    outline = (1.0, 0.92, 0.25, 1.0)
                elif hovered:
                    outline = (1.0, 1.0, 1.0, 1.0)

                shape = spec["shape"]
                if shape in ("bar", "pill"):
                    _draw_quad(shader, cx - rx, cy - ry, rx * 2.0, ry * 2.0, fill)
                    _draw_rect_outline(shader, cx - rx, cy - ry, rx * 2.0, ry * 2.0, outline, 2.2 if selected else 1.2)
                elif shape == "diamond":
                    _draw_diamond(shader, cx, cy, rx, fill)
                    _draw_diamond_outline(shader, cx, cy, rx, outline, 2.2 if selected else 1.2)
                else:
                    _draw_circle(shader, cx, cy, rx, fill)
                    _draw_circle_outline(shader, cx, cy, rx, outline, 2.2 if selected else 1.2)
        else:
            _draw_text(canvas[0] + 18.0 * scale, canvas[1] + canvas[3] * 0.5, "Select an MMR Rig", 12.0 * scale, (0.75, 0.78, 0.84, 0.9))

        # Box-select marquee
        if _state.drag_mode == "box":
            x0, y0 = _state.drag_start
            x1, y1 = _state.box_cur
            bx, by = min(x0, x1), min(y0, y1)
            bw, bh = abs(x1 - x0), abs(y1 - y0)
            _draw_quad(shader, bx, by, bw, bh, (0.25, 0.65, 1.0, 0.20))
            _draw_rect_outline(shader, bx, by, bw, bh, (0.45, 0.82, 1.0, 0.92), 1.2)

        # Bottom action buttons
        for aid, label, arect in m["actions"]:
            is_hov = _state.hover_kind == "action" and _state.hover_id == aid
            bg = (0.24, 0.28, 0.36, 0.95) if is_hov else (0.16, 0.18, 0.24, 0.92)
            _draw_quad(shader, *arect, bg)
            _draw_rect_outline(shader, *arect, (0.45, 0.52, 0.64, 0.65), 1.0)
            _draw_text(arect[0] + 5.0 * scale, arect[1] + 5.0 * scale, label, 9.5 * scale, (0.92, 0.94, 0.98, 1.0))

        # Resize grip triangle (bottom-left)
        gx, gy, gw, gh = m["resize_grip"]
        tri = ((gx + 2.0, gy + 2.0), (gx + gw - 2.0, gy + 2.0), (gx + 2.0, gy + gh - 2.0))
        batch_tri = batch_for_shader(shader, "TRI_FAN", {"pos": tri})
        shader.bind()
        shader.uniform_float("color", (0.55, 0.62, 0.74, 0.75))
        batch_tri.draw(shader)

        # Hover tooltip / status pill just above header
        tip = _state.hover_label or _state.status_text
        if tip:
            ty = y + h + 4.0 * scale
            if ty + 18.0 * scale < region.height:
                tw = min(w, (len(tip) * 6.5 + 14.0) * scale)
                _draw_quad(shader, x, ty, tw, 18.0 * scale, (0.06, 0.08, 0.11, 0.90))
                _draw_text(x + 6.0 * scale, ty + 5.0 * scale, tip, 10.0 * scale, (0.95, 0.96, 0.99, 1.0))

        gpu.state.blend_set("NONE")
    except Exception:
        # Never spam Blender's draw loop with uncaught exceptions.
        try:
            gpu.state.blend_set("NONE")
        except Exception:
            pass


def _tag_all_view3d() -> None:
    wm = getattr(bpy.context, "window_manager", None)
    if wm is None:
        return
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()


def stop_hud() -> None:
    _state.running = False
    _state.drag_mode = None
    _state.hover_kind = None
    _state.hover_id = None
    _state.hover_label = ""
    if _state.draw_handle is not None:
        try:
            bpy.types.SpaceView3D.draw_handler_remove(_state.draw_handle, "WINDOW")
        except Exception:
            pass
        _state.draw_handle = None
    _tag_all_view3d()


class MMR_OT_picker_hud(bpy.types.Operator):
    """Toggle the floating 2D Animation Picker HUD inside the 3D Viewport."""

    bl_idname = "mmr_picker.toggle_hud"
    bl_label = "Toggle 2D Picker HUD"
    bl_options = {"REGISTER"}

    def _finish_box_select(self, context, extend: bool) -> None:
        x0, y0 = _state.drag_start
        x1, y1 = _state.box_cur
        bx0, bx1 = min(x0, x1), max(x0, x1)
        by0, by1 = min(y0, y1), max(y0, y1)
        if bx1 - bx0 < 5.0 and by1 - by0 < 5.0:
            return
        try:
            rig = core.find_rig(context)
        except Exception:
            return
        rect = _ensure_rect(context.region)
        m = _layout_metrics(rect, _ui_scale(context))
        canvas = m["canvas"]
        limbs = core._available_limbs(rig)
        nodes = core.resolve_nodes(rig)

        active_hits = []
        all_hits = []
        for spec in nodes.values():
            cx, cy, _, _ = _node_geometry(spec, canvas)
            if bx0 <= cx <= bx1 and by0 <= cy <= by1:
                all_hits.append(spec["id"])
                if core._is_node_active(spec, limbs):
                    active_hits.append(spec["id"])
        targets = active_hits or all_hits
        if targets:
            bpy.ops.mmr_picker.select("EXEC_DEFAULT", nodes_json=json.dumps(targets), extend=extend, toggle=False)
            _state.status_text = f"Selected {len(targets)} controls"

    def _handle_action(self, aid: str) -> None:
        if aid == "reset":
            bpy.ops.mmr_picker.reset("EXEC_DEFAULT", scope="ALL")
            _state.status_text = "Reset all controls"
        elif aid == "mirror":
            bpy.ops.mmr_picker.mirror("EXEC_DEFAULT", direction="L_to_R")
            _state.status_text = "Mirrored L -> R"
        elif aid == "copy_ai":
            bpy.ops.mmr_picker.copy_prompt("EXEC_DEFAULT")
            _state.status_text = "Copied AI prompt"
        elif aid == "paste_ai":
            bpy.ops.mmr_picker.paste_json("EXEC_DEFAULT")
            _state.status_text = "Applied AI JSON"
        elif aid == "undo_ai":
            bpy.ops.mmr_picker.restore_previous("EXEC_DEFAULT")
            _state.status_text = "Restored previous pose"

    def modal(self, context, event):
        if not _state.running:
            stop_hud()
            return {"FINISHED"}

        # Never swallow ESC (needed by animators to cancel transforms).
        if event.type == "ESC":
            return {"PASS_THROUGH"}

        if context.area is None or context.area.type != "VIEW_3D" or context.region is None:
            return {"PASS_THROUGH"}
        if _state.drag_mode is None and context.region.type != "WINDOW":
            return {"PASS_THROUGH"}

        mx = float(event.mouse_region_x)
        my = float(event.mouse_region_y)
        scale = _ui_scale(context)

        if _state.drag_mode == "move":
            if event.type == "MOUSEMOVE":
                ox, oy, _, _ = _state.orig_rect
                _state.x = ox + (mx - _state.drag_start[0])
                _state.y = oy + (my - _state.drag_start[1])
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _state.drag_mode = None
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if _state.drag_mode == "resize":
            if event.type == "MOUSEMOVE":
                ox, oy, ow, oh = _state.orig_rect
                dx = mx - _state.drag_start[0]
                dy = my - _state.drag_start[1]
                new_w = max(200.0 * scale, ow - dx)
                new_h = max(290.0 * scale, oh - dy)
                _state.x = ox + (ow - new_w)
                _state.y = oy + (oh - new_h)
                _state.w = new_w
                _state.h = new_h
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _state.drag_mode = None
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        if _state.drag_mode == "box":
            if event.type == "MOUSEMOVE":
                _state.box_cur = (mx, my)
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if event.type == "LEFTMOUSE" and event.value == "RELEASE":
                _state.box_cur = (mx, my)
                _state.drag_mode = None
                self._finish_box_select(context, extend=bool(event.shift))
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        rect = _ensure_rect(context.region)
        if not _in_rect(mx, my, rect):
            if _state.hover_kind is not None:
                _state.hover_kind = None
                _state.hover_id = None
                _state.hover_label = ""
                _tag_all_view3d()
            return {"PASS_THROUGH"}

        if event.type == "MOUSEMOVE":
            kind, hid, label = _hit_test(context, mx, my)
            if (kind, hid, label) != (_state.hover_kind, _state.hover_id, _state.hover_label):
                _state.hover_kind, _state.hover_id, _state.hover_label = kind, hid, label
                _tag_all_view3d()
            return {"PASS_THROUGH"}

        if event.type == "LEFTMOUSE" and event.value == "PRESS":
            kind, hid, label = _hit_test(context, mx, my)
            _state.hover_kind, _state.hover_id, _state.hover_label = kind, hid, label
            _state.status_text = ""

            if kind == "close":
                stop_hud()
                return {"FINISHED"}
            if kind == "collapse":
                _state.collapsed = not _state.collapsed
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if kind == "header":
                _state.drag_mode = "move"
                _state.drag_start = (mx, my)
                _state.orig_rect = rect
                return {"RUNNING_MODAL"}
            if kind == "resize":
                _state.drag_mode = "resize"
                _state.drag_start = (mx, my)
                _state.orig_rect = rect
                return {"RUNNING_MODAL"}
            if kind == "node" and hid:
                bpy.ops.mmr_picker.select(
                    "EXEC_DEFAULT",
                    nodes_json=json.dumps([hid]),
                    extend=bool(event.shift),
                    toggle=bool(event.shift),
                )
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if kind == "badge" and hid:
                bpy.ops.mmr_picker.switch_limb_mode("EXEC_DEFAULT", limb=hid, mode="TOGGLE", snap=True)
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if kind == "action" and hid:
                try:
                    self._handle_action(hid)
                except Exception as exc:
                    _state.status_text = str(exc)[:40]
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            if kind == "canvas":
                _state.drag_mode = "box"
                _state.drag_start = (mx, my)
                _state.box_cur = (mx, my)
                _tag_all_view3d()
                return {"RUNNING_MODAL"}
            return {"RUNNING_MODAL"}

        # Allow G/R/S/etc. hotkeys to work immediately even while cursor rests over HUD
        return {"PASS_THROUGH"}

    def invoke(self, context, event):
        if _state.running:
            stop_hud()
            return {"FINISHED"}
        if context.area is None or context.area.type != "VIEW_3D":
            self.report({"WARNING"}, "请在 3D 视口中打开 Picker HUD")
            return {"CANCELLED"}
        _state.running = True
        _state.drag_mode = None
        _state.status_text = ""
        _state.draw_handle = bpy.types.SpaceView3D.draw_handler_add(_draw_callback, (), "WINDOW", "POST_PIXEL")
        context.window_manager.modal_handler_add(self)
        _tag_all_view3d()
        return {"RUNNING_MODAL"}

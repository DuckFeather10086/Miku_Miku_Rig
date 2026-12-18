# SPDX-License-Identifier: GPL-3.0-or-later
"""Isolated multi-view unlit diagnostic render with optional Set-of-Mark picker tags."""
from __future__ import annotations

from pathlib import Path

import bmesh
import bpy
import numpy as np
from bpy_extras.object_utils import world_to_camera_view
from mathutils import Matrix, Vector

from . import core

# Minimal 5x7 uppercase/digit/underscore bitmap glyphs for zero-dependency PIL-free tagging.
_FONT_5X7: dict[str, tuple[str, ...]] = {
    "A": ("01110", "10001", "10001", "11111", "10001", "10001", "10001"),
    "B": ("11110", "10001", "10001", "11110", "10001", "10001", "11110"),
    "C": ("01111", "10000", "10000", "10000", "10000", "10000", "01111"),
    "D": ("11110", "10001", "10001", "10001", "10001", "10001", "11110"),
    "E": ("11111", "10000", "10000", "11110", "10000", "10000", "11111"),
    "F": ("11111", "10000", "10000", "11110", "10000", "10000", "10000"),
    "G": ("01111", "10000", "10000", "10111", "10001", "10001", "01110"),
    "H": ("10001", "10001", "10001", "11111", "10001", "10001", "10001"),
    "I": ("01110", "00100", "00100", "00100", "00100", "00100", "01110"),
    "K": ("10001", "10010", "10100", "11000", "10100", "10010", "10001"),
    "L": ("10000", "10000", "10000", "10000", "10000", "10000", "11111"),
    "M": ("10001", "11011", "10101", "10101", "10001", "10001", "10001"),
    "N": ("10001", "11001", "10101", "10011", "10001", "10001", "10001"),
    "O": ("01110", "10001", "10001", "10001", "10001", "10001", "01110"),
    "P": ("11110", "10001", "10001", "11110", "10000", "10000", "10000"),
    "R": ("11110", "10001", "10001", "11110", "10100", "10010", "10001"),
    "S": ("01111", "10000", "10000", "01110", "00001", "00001", "11110"),
    "T": ("11111", "00100", "00100", "00100", "00100", "00100", "00100"),
    "U": ("10001", "10001", "10001", "10001", "10001", "10001", "01110"),
    "1": ("00100", "01100", "00100", "00100", "00100", "00100", "01110"),
    "2": ("01110", "10001", "00001", "00110", "01000", "10000", "11111"),
    "3": ("11110", "00001", "00001", "01110", "00001", "00001", "11110"),
    "_": ("00000", "00000", "00000", "00000", "00000", "00000", "11111"),
}

_VIEW_DIRS: dict[str, Vector] = {
    "front": Vector((0.0, -1.0, 0.0)),
    "side": Vector((1.0, 0.0, 0.0)),
    "three_quarter": Vector((-0.65, -0.76, 0.14)).normalized(),
    "back": Vector((0.0, 1.0, 0.0)),
}


def _collect_preview_meshes(rig) -> list:
    """Collect meshes driven directly by `rig` or by a source armature constrained to `rig`."""
    driven_rigs = {rig}
    for obj in bpy.data.objects:
        if obj.type != "ARMATURE" or obj is rig:
            continue
        if any(getattr(c, "target", None) is rig for pb in obj.pose.bones for c in pb.constraints):
            driven_rigs.add(obj)

    return [
        o for o in bpy.data.objects
        if o.type == "MESH"
        and not o.hide_render
        and not o.hide_viewport
        and len(o.data.vertices) > 0
        and not o.name.startswith("WGT-")
        and "总控" not in o.name
        and (
            o.parent in driven_rigs
            or any(m.type == "ARMATURE" and m.object in driven_rigs for m in o.modifiers)
        )
    ]


def _add_limb_capsule(bm: bmesh.types.BMesh, p0: Vector, p1: Vector, r0: float, r1: float) -> None:
    vec = p1 - p0
    if vec.length < 0.008:
        return
    z = vec.normalized()
    up = Vector((1.0, 0.0, 0.0)) if abs(z.x) < 0.8 else Vector((0.0, 1.0, 0.0))
    x = up.cross(z).normalized()
    y = z.cross(x).normalized()
    n_seg = 8
    ring0 = []
    ring1 = []
    for i in range(n_seg):
        import math
        ang = 2.0 * math.pi * i / n_seg
        dir_xy = x * math.cos(ang) + y * math.sin(ang)
        ring0.append(bm.verts.new(p0 + dir_xy * r0))
        ring1.append(bm.verts.new(p1 + dir_xy * r1))
    for i in range(n_seg):
        j = (i + 1) % n_seg
        bm.faces.new((ring0[i], ring0[j], ring1[j], ring1[i]))
    bm.faces.new(tuple(reversed(ring0)))
    bm.faces.new(tuple(ring1))


def _build_rig_proxy_mesh(rig) -> bpy.types.Mesh:
    """Build a readable 3D clay mannequin along evaluated ORG/control bones when no mesh exists."""
    bm = bmesh.new()
    mw = rig.matrix_world
    pbones = rig.pose.bones

    org_bones = [
        pb for pb in pbones
        if pb.name.startswith("ORG-") and not any(
            k in pb.name for k in ("eye", "lid", "brow", "jaw", "lip", "ear", "nose", "cheek", "temple", "forehead", "chin", "teeth", "tongue")
        )
    ]
    if not org_bones:
        org_bones = [pb for pb in pbones if not pb.name.startswith(("MCH-", "DEF-", "VIS_"))]

    for pb in org_bones:
        p0 = mw @ pb.head
        p1 = mw @ pb.tail
        length = (p1 - p0).length
        if length < 0.01:
            continue
        lname = pb.name.lower()
        if "spine.006" in lname or lname == "head":
            center = (p0 + p1) * 0.5
            r = max(length * 0.52, 0.075)
            bmesh.ops.create_icosphere(
                bm,
                subdivisions=2,
                radius=r,
                matrix=Matrix.Translation(center) @ Matrix.Diagonal((0.88, 0.96, 1.08, 1.0)),
            )
        elif "spine.003" in lname or "spine.002" in lname:
            _add_limb_capsule(bm, p0, p1, 0.11, 0.13)
        elif "spine" in lname:
            _add_limb_capsule(bm, p0, p1, 0.10, 0.105)
        elif "hand" in lname or "foot" in lname:
            _add_limb_capsule(bm, p0, p1, 0.036, 0.028)
        elif "toe" in lname:
            _add_limb_capsule(bm, p0, p1, 0.026, 0.018)
        else:
            r = min(max(length * 0.15, 0.024), 0.062)
            _add_limb_capsule(bm, p0, p1, r * 1.1, r * 0.85)

    bmesh.ops.recalc_face_normals(bm, faces=bm.faces)
    mesh = bpy.data.meshes.new("_picker_rig_proxy")
    bm.to_mesh(mesh)
    bm.free()
    return mesh


def _make_proxy_material(created_mats: list):
    """Directional clay-style emission material so the 3D proxy reads clearly without lights."""
    mat = bpy.data.materials.new("_picker_proxy_clay")
    created_mats.append(mat)
    mat.use_nodes = True
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    geom = tree.nodes.new("ShaderNodeNewGeometry")
    vec_math = tree.nodes.new("ShaderNodeVectorMath")
    vec_math.operation = "DOT_PRODUCT"
    vec_math.inputs[1].default_value = (0.45, -0.75, 0.48)
    map_range = tree.nodes.new("ShaderNodeMapRange")
    map_range.inputs["From Min"].default_value = -1.0
    map_range.inputs["From Max"].default_value = 1.0
    map_range.inputs["To Min"].default_value = 0.26
    map_range.inputs["To Max"].default_value = 0.86
    ramp = tree.nodes.new("ShaderNodeMix")
    ramp.data_type = "RGBA"
    ramp.inputs["A"].default_value = (0.28, 0.31, 0.38, 1.0)
    ramp.inputs["B"].default_value = (0.78, 0.82, 0.88, 1.0)
    emission = tree.nodes.new("ShaderNodeEmission")
    tree.links.new(geom.outputs["Normal"], vec_math.inputs[0])
    tree.links.new(vec_math.outputs["Value"], map_range.inputs["Value"])
    tree.links.new(map_range.outputs["Result"], ramp.inputs["Factor"])
    tree.links.new(ramp.outputs["Result"], emission.inputs["Color"])
    tree.links.new(emission.outputs[0], out.inputs["Surface"])
    return mat


def _make_unlit_material(original, created_mats: list, notes: list[str]):
    mat = bpy.data.materials.new("_picker_unlit")
    created_mats.append(mat)
    mat.use_nodes = True
    mat.use_backface_culling = True
    tree = mat.node_tree
    tree.nodes.clear()
    out = tree.nodes.new("ShaderNodeOutputMaterial")
    if original and "outline" in original.name.lower():
        trans = tree.nodes.new("ShaderNodeBsdfTransparent")
        tree.links.new(trans.outputs[0], out.inputs["Surface"])
        return mat

    emission = tree.nodes.new("ShaderNodeEmission")
    emission.inputs["Color"].default_value = original.diffuse_color if original else (0.72, 0.74, 0.78, 1.0)
    tree.links.new(emission.outputs[0], out.inputs["Surface"])

    tex = None
    if original and original.use_nodes:
        image_name = original.get("expression_albedo")
        candidates = [
            n for n in original.node_tree.nodes
            if n.type == "TEX_IMAGE" and n.image
            and any(w in (n.name + " " + n.label + " " + n.image.name).lower()
                    for w in ("diffuse", "albedo", "basecolor", "base_color", "maintex", "_d.png", "_diff"))
        ]
        if image_name:
            tex = next(
                (n for n in original.node_tree.nodes if n.type == "TEX_IMAGE" and n.image and n.image.name == image_name),
                None,
            )
        elif len(candidates) >= 1:
            tex = candidates[0]

    if tex is not None:
        node = tree.nodes.new("ShaderNodeTexImage")
        node.image = tex.image
        node.interpolation = tex.interpolation
        node.extension = tex.extension
        tree.links.new(node.outputs["Color"], emission.inputs["Color"])
        trans = tree.nodes.new("ShaderNodeBsdfTransparent")
        mix = tree.nodes.new("ShaderNodeMixShader")
        tree.links.new(node.outputs["Alpha"], mix.inputs[0])
        tree.links.new(trans.outputs[0], mix.inputs[1])
        tree.links.new(emission.outputs[0], mix.inputs[2])
        tree.links.new(mix.outputs[0], out.inputs["Surface"])
    elif original:
        notes.append(f"{original.name}: flat color")
    return mat


def _draw_filled_circle(buf: np.ndarray, cx: int, cy: int, radius: int, rgba: tuple[float, float, float, float]) -> None:
    h, w, _ = buf.shape
    y0, y1 = max(0, cy - radius), min(h, cy + radius + 1)
    x0, x1 = max(0, cx - radius), min(w, cx + radius + 1)
    if y0 >= y1 or x0 >= x1:
        return
    yy, xx = np.ogrid[y0:y1, x0:x1]
    mask = (xx - cx) ** 2 + (yy - cy) ** 2 <= radius ** 2
    buf[y0:y1, x0:x1][mask] = rgba


def _draw_rect(buf: np.ndarray, x0: int, y0: int, x1: int, y1: int, rgba: tuple[float, float, float, float]) -> None:
    h, w, _ = buf.shape
    cx0, cx1 = max(0, x0), min(w, x1)
    cy0, cy1 = max(0, y0), min(h, y1)
    if cx0 < cx1 and cy0 < cy1:
        buf[cy0:cy1, cx0:cx1] = rgba


def _draw_tag(buf: np.ndarray, x: int, y: int, text: str, fg: tuple[float, float, float, float]) -> None:
    char_w, char_h, gap = 5, 7, 1
    tw = len(text) * (char_w + gap) - gap
    pad_x, pad_y = 3, 2
    _draw_rect(buf, x - pad_x, y - pad_y, x + tw + pad_x, y + char_h + pad_y, (0.06, 0.08, 0.12, 0.92))
    cur_x = x
    for ch in text:
        glyph = _FONT_5X7.get(ch.upper())
        if glyph:
            for row_idx, row in enumerate(glyph):
                py = y + (char_h - 1 - row_idx)
                if not (0 <= py < buf.shape[0]):
                    continue
                for col_idx, bit in enumerate(row):
                    if bit == "1":
                        px = cur_x + col_idx
                        if 0 <= px < buf.shape[1]:
                            buf[py, px] = fg
        cur_x += char_w + gap


def _annotate_png(
    png_path: Path,
    marker_items: list[dict],
    bg_rgba: tuple[float, float, float, float] | None = None,
) -> dict[str, dict]:
    img = bpy.data.images.load(str(png_path), check_existing=False)
    try:
        w, h = img.size[0], img.size[1]
        buf = np.array(img.pixels[:], dtype=np.float32).reshape((h, w, 4))
        if bg_rgba is not None:
            alpha = buf[:, :, 3:4]
            bg = np.array(bg_rgba, dtype=np.float32).reshape((1, 1, 4))
            buf[:, :, :3] = buf[:, :, :3] * alpha + bg[:, :, :3] * (1.0 - alpha)
            buf[:, :, 3:4] = 1.0

        placed_boxes: list[tuple[int, int, int, int]] = []
        recorded: dict[str, dict] = {}

        for item in marker_items:
            px, py = int(round(item["px"][0])), int(round(item["px"][1]))
            color = item["color"]
            tag = item["tag"]
            _draw_filled_circle(buf, px, py, 5, (0.05, 0.05, 0.08, 0.95))
            _draw_filled_circle(buf, px, py, 3, color)

            tw = len(tag) * 6 + 6
            th = 11
            tx = min(max(4, px + 7), w - tw - 4)
            ty = min(max(4, py - 4), h - th - 4)
            for step in range(8):
                overlap = any(
                    not (tx + tw < bx0 or tx > bx1 or ty + th < by0 or ty > by1)
                    for bx0, by0, bx1, by1 in placed_boxes
                )
                if not overlap:
                    break
                ty = min(max(4, ty + (12 if step % 2 == 0 else -24)), h - th - 4)
            placed_boxes.append((tx, ty, tx + tw, ty + th))
            _draw_tag(buf, tx, ty, tag, color)
            recorded[item["id"]] = {"tag": tag, "px": [px, py]}

        img.pixels[:] = buf.ravel().tolist()
        img.filepath_raw = str(png_path)
        img.file_format = "PNG"
        img.save()
        return recorded
    finally:
        bpy.data.images.remove(img)


def render_views(
    context,
    rig,
    out_dir: Path,
    *,
    views: tuple[str, ...] | list[str] = ("front", "side"),
    size: int = 640,
    annotate: bool = True,
    bg_rgba: tuple[float, float, float, float] | None = None,
) -> dict:
    if not 128 <= int(size) <= 2048:
        raise ValueError("Preview size must be 128..2048")
    views = tuple(views)
    for v in views:
        if v not in _VIEW_DIRS:
            raise ValueError(f"Unknown preview view {v!r}; expected one of {tuple(_VIEW_DIRS)}")

    out_dir = Path(out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    context.view_layer.update()

    state = core.inspect(rig, compact=True)
    nodes = core.resolve_nodes(rig)
    deps = context.evaluated_depsgraph_get()
    source_meshes = _collect_preview_meshes(rig)

    temp_scene = bpy.data.scenes.new("Picker Preview (temporary)")
    created_objects, created_meshes, created_mats, created_cams = [], [], [], []
    notes: list[str] = []

    try:
        temp_scene.render.engine = "BLENDER_EEVEE"
        temp_scene.render.resolution_x = int(size)
        temp_scene.render.resolution_y = int(size)
        temp_scene.render.resolution_percentage = 100
        temp_scene.render.image_settings.file_format = "PNG"
        temp_scene.render.film_transparent = True
        temp_scene.view_settings.view_transform = "Standard"

        lo = Vector((1e9, 1e9, 1e9))
        hi = Vector((-1e9, -1e9, -1e9))

        if source_meshes:
            for obj in source_meshes:
                ev = obj.evaluated_get(deps)
                mesh = bpy.data.meshes.new_from_object(ev, depsgraph=deps)
                created_meshes.append(mesh)
                copy = bpy.data.objects.new(obj.name + " _pk_prev", mesh)
                created_objects.append(copy)
                copy.matrix_world = ev.matrix_world
                temp_scene.collection.objects.link(copy)
                originals = list(mesh.materials) or [None]
                mesh.materials.clear()
                for orig in originals:
                    mesh.materials.append(_make_unlit_material(orig, created_mats, notes))
                for c in ev.bound_box:
                    w = ev.matrix_world @ Vector(c)
                    lo = Vector(map(min, lo, w))
                    hi = Vector(map(max, hi, w))
        else:
            proxy_mesh = _build_rig_proxy_mesh(rig)
            created_meshes.append(proxy_mesh)
            proxy_obj = bpy.data.objects.new("_picker_proxy_obj", proxy_mesh)
            created_objects.append(proxy_obj)
            temp_scene.collection.objects.link(proxy_obj)
            proxy_mesh.materials.append(_make_proxy_material(created_mats))
            notes.append("No character mesh bound to rig; rendered 3D bone mannequin proxy")

        mw = rig.matrix_world
        for spec in nodes.values():
            pb = rig.pose.bones[spec["bone"]]
            for pt in (mw @ pb.head, mw @ pb.tail):
                lo = Vector(map(min, lo, pt))
                hi = Vector(map(max, hi, pt))

        center = (lo + hi) * 0.5
        span = max(hi.x - lo.x, hi.y - lo.y, hi.z - lo.z, 0.5)
        ortho_scale = span * 1.32
        dist = max(span * 3.0, 2.0)

        cam_data = bpy.data.cameras.new("_picker_cam")
        created_cams.append(cam_data)
        cam_data.type = "ORTHO"
        cam_data.ortho_scale = ortho_scale
        cam_data.clip_start = 0.01
        cam_data.clip_end = max(100.0, dist * 4.0)
        cam = bpy.data.objects.new("_picker_cam", cam_data)
        created_objects.append(cam)
        temp_scene.collection.objects.link(cam)
        temp_scene.camera = cam

        view_paths: dict[str, str] = {}
        markers_out: dict[str, dict] = {}

        for view_name in views:
            direction = _VIEW_DIRS[view_name]
            cam.location = center + direction * dist
            cam.rotation_euler = (center - cam.location).to_track_quat("-Z", "Y").to_euler()
            temp_scene.view_layers[0].update()

            out_png = out_dir / f"{view_name}.png"
            temp_scene.render.filepath = str(out_png)
            bpy.ops.render.render(write_still=True, scene=temp_scene.name)
            view_paths[view_name] = str(out_png)

            if annotate or bg_rgba is not None:
                items = []
                if annotate:
                    for nid, cinfo in state["controls"].items():
                        if not cinfo["active"]:
                            continue
                        spec = nodes[nid]
                        wpos = mw @ rig.pose.bones[spec["bone"]].head
                        co_ndc = world_to_camera_view(temp_scene, cam, wpos)
                        if not (0.0 <= co_ndc.x <= 1.0 and 0.0 <= co_ndc.y <= 1.0):
                            continue
                        role = spec["mode_role"]
                        if role in ("IK", "IK_POLE"):
                            col = (0.20, 0.88, 1.00, 1.0)
                        elif role == "FK":
                            col = (1.00, 0.72, 0.22, 1.0)
                        else:
                            col = (0.45, 0.96, 0.55, 1.0)
                        items.append({
                            "id": nid,
                            "tag": spec["tag"],
                            "px": (co_ndc.x * size, co_ndc.y * size),
                            "color": col,
                        })
                markers_out[view_name] = _annotate_png(out_png, items, bg_rgba=bg_rgba)

        return {"views": view_paths, "markers": markers_out, "notes": sorted(set(notes))}
    finally:
        bpy.data.scenes.remove(temp_scene)
        for obj in created_objects:
            bpy.data.objects.remove(obj, do_unlink=True)
        for mesh in created_meshes:
            bpy.data.meshes.remove(mesh)
        for mat in created_mats:
            bpy.data.materials.remove(mat)
        for cam_d in created_cams:
            bpy.data.cameras.remove(cam_d)

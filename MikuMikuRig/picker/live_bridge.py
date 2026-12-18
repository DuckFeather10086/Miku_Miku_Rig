# SPDX-License-Identifier: GPL-3.0-or-later
"""Pure-Python client bridge to an open Blender instance running blender_mcp_addon."""
from __future__ import annotations

import json
import os
import socket
from pathlib import Path


class LiveBridgeError(RuntimeError):
    pass


_FIXED_DISPATCH_TEMPLATE = r"""
import importlib, json, sys
from pathlib import Path
import bpy

_REQ = json.loads(__REQ_JSON__)
_FALLBACK_ROOTS = json.loads(__ROOTS_JSON__)

def _import_picker():
    for mod_name in (
        "bl_ext.user_default.character_studio.picker",
        "bl_ext.user_default.miku_miku_rig.picker",
        "MikuMikuRig.picker",
    ):
        try:
            return importlib.import_module(mod_name)
        except ImportError:
            pass
    for root in _FALLBACK_ROOTS:
        if Path(root).is_dir() and root not in sys.path:
            sys.path.insert(0, root)
    return importlib.import_module("MikuMikuRig.picker")

_picker = _import_picker()
_res = _picker.core.dispatch(bpy.context, _REQ)
_rig = _picker.core.find_rig(bpy.context, _REQ.get("rig"))

if _REQ.get("preview") and _REQ.get("preview_dir"):
    _views = _REQ.get("views") or ("front", "side")
    _size = int(_REQ.get("size", 640))
    _annotate = bool(_REQ.get("annotate", True))
    _res["preview"] = _picker.preview.render_views(
        bpy.context, _rig, Path(_REQ["preview_dir"]),
        views=_views, size=_size, annotate=_annotate,
    )

if _res.get("action") in ("apply", "restore"):
    try:
        bpy.ops.ed.undo_push(message="MMR Picker AI Pose")
    except Exception:
        pass

wm = getattr(bpy.context, "window_manager", None)
if wm is not None:
    for win in wm.windows:
        for area in win.screen.areas:
            if area.type == "VIEW_3D":
                area.tag_redraw()

result = _res
"""


def default_host() -> str:
    return os.environ.get("BLENDER_MCP_HOST", "127.0.0.1")


def default_port() -> int:
    raw = os.environ.get("BLENDER_MCP_PORT", "9876")
    try:
        return int(raw)
    except ValueError:
        return 9876


def _build_dispatch_code(request: dict, fallback_roots: list[str] | None = None) -> str:
    req_literal = json.dumps(json.dumps(request, ensure_ascii=False))
    roots = fallback_roots or [r"O:\code\Miku_Miku_Rig", "/mnt/o/code/Miku_Miku_Rig"]
    roots_literal = json.dumps(json.dumps(roots, ensure_ascii=False))
    return (
        _FIXED_DISPATCH_TEMPLATE
        .replace("__REQ_JSON__", req_literal)
        .replace("__ROOTS_JSON__", roots_literal)
    )


def send_live_request(
    request: dict,
    *,
    host: str | None = None,
    port: int | None = None,
    timeout: float = 25.0,
    fallback_roots: list[str] | None = None,
) -> dict:
    """Send a JSON picker request to a live Blender instance via blender_mcp_addon TCP."""
    target_host = host or default_host()
    target_port = int(port if port is not None else default_port())
    code = _build_dispatch_code(request, fallback_roots=fallback_roots)
    wire_payload = (json.dumps({"type": "execute", "code": code, "strict_json": True}) + "\0").encode("utf-8")

    try:
        with socket.create_connection((target_host, target_port), timeout=timeout) as sock:
            sock.settimeout(timeout)
            sock.sendall(wire_payload)
            chunks: list[bytes] = []
            while True:
                data = sock.recv(65536)
                if not data:
                    break
                nul_idx = data.find(b"\0")
                if nul_idx != -1:
                    chunks.append(data[:nul_idx])
                    break
                chunks.append(data)
    except OSError as exc:
        raise LiveBridgeError(
            f"Cannot connect to live Blender MCP socket at {target_host}:{target_port} ({exc}). "
            "Ensure Blender is open with blender_mcp_addon running, or pass live=False for headless mode."
        ) from exc

    raw = b"".join(chunks).decode("utf-8", errors="replace").strip()
    if not raw:
        raise LiveBridgeError("Live Blender closed the connection without returning a response")
    try:
        resp = json.loads(raw)
    except json.JSONDecodeError as exc:
        raise LiveBridgeError(f"Invalid JSON response from live Blender: {raw[:200]}") from exc

    if resp.get("status") != "ok":
        raise LiveBridgeError(resp.get("message") or f"Live Blender error: {resp}")
    res = resp.get("result")
    if not isinstance(res, dict):
        raise LiveBridgeError(f"Unexpected result payload from live Blender: {res!r}")
    return res

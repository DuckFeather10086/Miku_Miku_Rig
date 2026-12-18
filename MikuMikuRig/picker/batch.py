# SPDX-License-Identifier: GPL-3.0-or-later
"""Headless Blender batch endpoint for MMR Animation Picker (pure JSON, no LLM code)."""
from __future__ import annotations

import argparse
import importlib
import json
import sys
from pathlib import Path

import bpy


def _load_picker():
    here = Path(__file__).resolve()
    pkg_root = here.parents[1]
    parent_dir = here.parents[2]
    if str(parent_dir) not in sys.path:
        sys.path.insert(0, str(parent_dir))
    return importlib.import_module(f"{pkg_root.name}.picker")


def main():
    picker = _load_picker()
    core = picker.core
    preview = picker.preview

    parser = argparse.ArgumentParser()
    parser.add_argument("--request", required=True)
    parser.add_argument("--out-dir", help="Output directory; defaults to request.json parent")
    args = parser.parse_args(sys.argv[sys.argv.index("--") + 1:])

    request_path = Path(args.request).resolve()
    request = json.loads(request_path.read_text(encoding="utf-8"))
    directory = Path(args.out_dir).resolve() if args.out_dir else request_path.parent
    directory.mkdir(parents=True, exist_ok=True)

    out_blend = directory / "character.blend"
    if bpy.data.filepath and Path(bpy.data.filepath).resolve() == out_blend:
        raise ValueError("Output must differ from source; use a fresh run directory")

    result = core.dispatch(bpy.context, request)
    rig = core.find_rig(bpy.context, request.get("rig"))

    if request.get("preview", True):
        views = request.get("views") or ("front", "side")
        size = int(request.get("size", 640))
        annotate = bool(request.get("annotate", True))
        result["preview"] = preview.render_views(
            bpy.context, rig, directory, views=views, size=size, annotate=annotate
        )

    if result["action"] in ("apply", "restore") and request.get("save_blend", True):
        bpy.ops.wm.save_as_mainfile(filepath=str(out_blend))
        result["blend"] = str(out_blend)

    (directory / "report.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )
    print("[mmr_picker] " + json.dumps({"action": result["action"], "rig": rig.name}, ensure_ascii=False))


if __name__ == "__main__":
    main()

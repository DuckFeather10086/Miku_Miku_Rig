import bpy
import tomllib
from pathlib import Path

from . import base
from . import settings
from . import rig
from . import mmr_operators
from . import mmr_translation


def _load_manifest():
    """Metadata for extensions lives in blender_manifest.toml (bl_info is removed at load)."""
    manifest_path = Path(__file__).resolve().parent / "blender_manifest.toml"
    if not manifest_path.is_file():
        return {"name": "MikuMikuRig", "version": "0.7.0"}
    with open(manifest_path, "rb") as f:
        return tomllib.load(f)


_MANIFEST = _load_manifest()


def _addon_version_str():
    return str(_MANIFEST.get("version", "0.0.0"))


# Panels (Rig, Extra, About); animation, cloth, and capsule physics removed
class MikuMikuRig_1(base.Mmr_Panel_Base):
    bl_idname = "MMR_PT_panel_1"
    bl_label = "Auto MMD rig"

    def draw(self, context):
        scene = context.scene
        mmr_property = scene.mmr_property
        layout = self.layout
        layout.label(text="Select armature then press the button")
        layout.operator("mmr.rig_preset", text="Generate MMD rig")
        layout.prop(mmr_property, 'bent_IK_bone', text="Bent IK bone")
        layout.prop(mmr_property, 'wrist_rotation_follow', text="Wrist rotation follow arm")
        layout.prop(mmr_property, 'auto_shoulder', text="Shoulder IK")
        layout.prop(mmr_property, 'solid_rig', text="Replace the controller")
        layout.prop(mmr_property, 'pole_target', text="Use pole target")


class MikuMikuRig_2(base.Mmr_Panel_Base):
    bl_idname = "MMR_PT_panel_2"
    bl_label = "Extra"

    def draw(self, context):
        scene = context.scene
        mmr_property = scene.mmr_property
        layout = self.layout
        layout.prop(mmr_property, 'min_ik_loop', text="Min IK loop")
        layout.operator("mmr.set_min_ik_loop", text="Set min IK loop")


class MikuMikuRig_5(base.Mmr_Panel_Base):
    bl_idname = "MMR_PT_panel_5"
    bl_label = "About"
    bl_options = {'DEFAULT_CLOSED'}

    def draw(self, context):
        scene = context.scene
        mmr_property = scene.mmr_property
        layout = self.layout
        layout.label(text="MikuMikuRig")
        layout.label(text="版本号:" + _addon_version_str())
        layout.label(text="作者:小威廉伯爵")
        layout.prop(mmr_property, 'debug', text="Debug")


_panel_classes = (MikuMikuRig_1, MikuMikuRig_2, MikuMikuRig_5)
_builder_panels = (MikuMikuRig_1, rig.preset.MMR_Arm_Panel, MikuMikuRig_2)
_saved_panel_state = {}

def _standalone_modules():
    from . import picker, pose_lib
    return (
        base,
        settings,
        rig,
        pose_lib,
        picker,
        mmr_operators,
    )


_builder_modules = (
    base,
    settings,
    rig,
    mmr_operators,
)


def register():
    for module in _standalone_modules():
        module.register()
    mmr_translation.register_module()
    for cls in _panel_classes:
        bpy.utils.register_class(cls)
    print(f"Registered: {_MANIFEST.get('name', 'MikuMikuRig')} version {_addon_version_str()}")


def unregister():
    for cls in reversed(_panel_classes):
        bpy.utils.unregister_class(cls)
    mmr_translation.unregister_module()
    for module in reversed(_standalone_modules()):
        module.unregister()
    print(f"Unregistered: {_MANIFEST.get('name', 'MikuMikuRig')}")


def register_builder(category="构建", order_base=3):
    """Register only rig-generation UI under the builder tab (no pose_lib / About)."""
    _saved_panel_state.clear()
    for idx, cls in enumerate(_builder_panels):
        _saved_panel_state[cls] = (
            cls.bl_category,
            set(getattr(cls, "bl_options", set())),
            getattr(cls, "bl_order", 0),
        )
        cls.bl_category = category
        cls.bl_options = {'DEFAULT_CLOSED'}
        cls.bl_order = order_base + idx
    for module in _builder_modules:
        module.register()
    mmr_translation.register_module()
    for cls in (MikuMikuRig_1, MikuMikuRig_2):
        bpy.utils.register_class(cls)


def unregister_builder():
    for cls in (MikuMikuRig_2, MikuMikuRig_1):
        bpy.utils.unregister_class(cls)
    mmr_translation.unregister_module()
    for module in reversed(_builder_modules):
        module.unregister()
    for cls, (cat, opts, order) in _saved_panel_state.items():
        cls.bl_category = cat
        cls.bl_options = opts
        cls.bl_order = order
    _saved_panel_state.clear()

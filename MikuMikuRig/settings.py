# MikuMikuRig settings: Scene property group
import bpy
from bpy.props import BoolProperty, EnumProperty, IntProperty, StringProperty


def _get_rig_preset_items(self, context):
    """Lazy import to avoid circular dependency."""
    from . import rig
    return rig.preset.get_rig_preset_item(self, context)


class MMR_property(bpy.types.PropertyGroup):
    # Rig options
    upper_body_controller: BoolProperty(default=True, description="上半身控制器")
    wrist_rotation_follow: BoolProperty(default=False, description="手腕旋转跟随手臂")
    bent_IK_bone: BoolProperty(default=False, description="弯曲IK骨骼")
    auto_shoulder: BoolProperty(default=False, description="肩膀联动")
    solid_rig: BoolProperty(default=False, description="实心控制器")
    pole_target: BoolProperty(default=False, description="极向目标")
    extra_source_controllers: BoolProperty(default=False, description="为额外源骨骼生成简易控制器")
    min_ik_loop: IntProperty(default=10, description="最小IK迭代次数", min=1)
    rig_preset_name: EnumProperty(
        items=_get_rig_preset_items,
        description="Choose the preset you want to use",
    )
    quick_assign_index: IntProperty(default=1, description="快速指定序号", min=1)
    quick_assign_mod: BoolProperty(default=False, description="快速指定模式")
    extra_options1: BoolProperty(default=False, description="高级选项")
    extra_options2: BoolProperty(default=False, description="高级选项")
    debug: BoolProperty(default=False, description="Debug")

    # Native pose assets live outside the extension installation directory.
    pose_asset_directory: StringProperty(
        name="姿势资产目录",
        subtype='DIR_PATH',
        default="",
        description="留空使用全局 MMR Poses 资产库；保存时自动注册",
    )
    pose_asset_category: StringProperty(name="分类", default="通用姿势")


_classes = (MMR_property,)


def register():
    for c in _classes:
        bpy.utils.register_class(c)
    bpy.types.Scene.mmr_property = bpy.props.PointerProperty(type=MMR_property)


def unregister():
    del bpy.types.Scene.mmr_property
    for c in reversed(_classes):
        bpy.utils.unregister_class(c)

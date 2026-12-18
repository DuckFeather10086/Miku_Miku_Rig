# Miku_Miku_Rig

MikuMikuRig 是一个以 Rigify 生成为核心的 Blender 插件。当前分支参考原作者的模块化思路进行了重构，保留主控生成功能，并将动画导入/布料流程替换为更适合通用角色工作流的姿势库与胶囊碰撞体功能。

20260313：

- 支持 Blender 5.0
- 插件结构改为模块化
- 删除动画导入 / 布料转换模块
- 新增 JSONL 姿势库
- 新增挂载到源骨骼的低面数胶囊碰撞体

MikuMikuRig is a Blender add-on focused on Rigify controller generation. This branch has been refactored into a modular structure, keeping the main rig generation workflow while replacing animation import and cloth conversion with a JSONL pose library and bone-attached capsule colliders.

## 全身姿态 Animation Picker（0.9.0 · AI 姿态 + 关键帧动画 + 3D 视口 2D HUD）

N → MMR → **全身姿态 Picker · MMR**（在 Character Studio 中挂载于 **角色** 页签）：

- **AI 语义控制面**：以角色坐标系（`+X` 左、`-Y` 正面、`+Z` 上，米/度）统一读写全身主控，支持纯 `mathutils` 无依赖四肢 IK↔FK 无缝切换、肘/膝 `bend_deg` 铰链速记、Set-of-Mark 节点标注多视角渲染、Headless MCP 与活体 Blender 实时连接（`live_bridge`）。
- **多帧关键帧动画（`animate` / `mmr_animate`）**：原生写入 Blender 5.3 Layered Action / Slot，支持中途 IK↔FK 无跳变自动保持帧、循环闭合（`copy_frame` / `loop`）、联动 `mmd_expression_schema` 表情 K 帧，以及多格 **Contact Sheet 动作分解拼图**。
- **路线 1 3D 视口 2D 悬浮 HUD**：原生 `gpu` + `blf` 半透明人形画布，支持点击/Shift 加选/框选、一键 IK↔FK 切换徽章、以及与 AI 姿态/动画剪贴板 JSON 往返。

[详细协议与使用说明](docs/PICKER.md)

![HUD 预览](preview/picker_hud_preview.png)

![多帧动画 Contact Sheet](preview/picker_anim_contact_sheet.png)

![Set-of-Mark 正面标注](preview/picker_som_front.png)

![Set-of-Mark 侧面标注](preview/picker_som_side.png)

## 官方姿势资产（0.6.0 / Blender 5.2）

N → MMR → **官方姿势资产 · MMR**：保存 FK 姿势资产，自动注册固定库和分类，使用官方缩略图浏览；通过 **MMR · FK 应用** 跨体型套姿势，再 **对齐并切到 IK** 微调手脚。旧 JSONL 库保留在折叠面板。

[使用方法、处理范围与验证](docs/POSE_ASSETS.md)

## 功能 Functions

- 一键为任意人形骨架生成 Rigify 控制器
- 支持预设驱动的骨骼映射，并可在已有 `_Rig` 上重新生成
- 提供 JSONL 姿势库：保存 / 加载 / 删除 Rigify 姿势
- 可为源骨骼批量生成低面数胶囊碰撞体
- 保留最小 IK 迭代次数设置工具

- Generate Rigify controllers for humanoid armatures
- Use preset-driven bone mapping and regenerate from an existing `_Rig`
- Save / load / delete Rigify poses with a JSONL pose library
- Choose a custom pose-library directory
- Optionally sync FK/IK before saving poses
- Save poses for all bones, including hidden bone layers / collections
- Generate low-poly capsule colliders attached to source bones
- Keep a utility for setting minimum IK iterations




![picture1](https://github.com/958261649/Miku_Miku_Rig/blob/main/preview/QQ%E6%88%AA%E5%9B%BE20210616125213.png)

![picture2](https://github.com/958261649/Miku_Miku_Rig/blob/main/preview/QQ%E6%88%AA%E5%9B%BE20210616125406.png)

视频演示：
https://www.bilibili.com/video/BV1vZ4y1P71a/

## 文档 / Docs

- **[AI：从骨架树生成 Rigify 骨骼映射](docs/AI_RIGIFY_MAPPING_TOOL.md)** — 供 AI 使用的工具说明：根据输出的骨架树结构，自动生成匹配 Rigify 控制器的 metarig 骨骼映射（preset.json 格式）。

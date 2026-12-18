# MMR 全身姿态 Animation Picker（AI 优先 + 3D 视口 2D HUD）

`MikuMikuRig.picker` 为标准 Rigify / `MMR_Rig_relative4` 人形控制骨架提供一套**底层数据驱动、上层双端共用**的全身姿态控制面：

- **AI 端**：结构化 JSON 语义读写（角色坐标系度/米 + 无依赖两阶段 IK↔FK 无缝对齐 + Set-of-Mark 标注渲染），同时支持 Headless MCP（`blenderDazPipeline` `mmr_pose`）与活体 Blender 实时连接（`live=True` 经 `blender_mcp_addon` TCP 桥接）。
- **人工端**：3D 视口内悬浮 2D 画布 HUD（路线 1：`gpu` + `blf` 原生绘制，支持框选、Shift 加选、4 个一键 IK↔FK 切换徽章、拖拽/缩放/折叠、AI Prompt/JSON 剪贴板往返），以及 N 面板 **MMR → 全身姿态 Picker**（在 `Character Studio` 下挂载于 **`角色`** 页签）。

---

## 1. 范围与坐标系约定

- **覆盖范围**：全身主控（`root`、`torso`、`hips`、`spine_low`、`spine_mid`、`chest`、`neck`、`head`、`shoulder_L/R`、双臂 FK/IK/Pole、双腿 FK/IK/Heel/Spin/Toe/Pole）。
- **排除范围**：头发/裙摆/胸部等附加物理骨（交由物理模块），以及脸部表情形态键（交由 `mmd_segment.expression`）。
- **角色坐标系**（消除各骨骼 `bone.roll` 差异，正反向可逆）：
  - `+X`：角色左手方向
  - `-Y`：角色正面（`+Y` 为背面）
  - `+Z`：向上
  - 位置单位：**米（m）**；旋转单位：**度（deg）**。

---

## 2. AI JSON 控制契约（`core.dispatch` / `mmr_pose`）

### 读取状态（`inspect`）

```json
{ "action": "inspect" }
```

返回：
- `limbs`：`arm_L`、`arm_R`、`leg_L`、`leg_R` 当前模式（`IK` / `FK`）、`pole_vector`、`ik_stretch`。
- `landmarks_world_m`：关键关节（`head`、`chest`、`pelvis`、`hand_L/R`、`elbow_L/R`、`foot_L/R`、`knee_L/R`、`toe_L/R`）的实时世界坐标。
- `controls`：每个 `node_id` 的绑定骨名、`active` 状态、`selected`、`rot_char_deg`，以及可平移动节点的 `loc_char_m` / `world_pos_m`。

### 应用姿态（`apply`）

```json
{
  "action": "apply",
  "reset": false,
  "modes": { "arm_L": "IK", "arm_R": "FK" },
  "pole_vectors": { "arm_L": false },
  "controls": {
    "torso": { "loc_char_m": [0.0, 0.0, -0.05], "rot_char_deg": [6, -4, -10] },
    "head": { "rot_char_deg": [10, -6, 22] },
    "hand_ik_L": { "loc_char_m": [0.14, -0.28, 0.34] },
    "upper_arm_fk_R": { "rot_char_deg": [-15, -32, -18] },
    "forearm_fk_R": { "bend_deg": 62.0 }
  },
  "mirror": null,
  "select": ["hand_ik_L", "head"]
}
```

- `modes`：切换任意肢体到 `IK` / `FK` / `TOGGLE`；默认 `snap_modes=true`，由纯 `mathutils` 两阶段求解器（16 点全局扫角 + 黄金分割精修 + 伸缩校正）完成无缝对齐，**不依赖 `rig_ui.py` 注册或 `--enable-autoexec`**。
- `controls` 字段支持：
  - 旋转：`rot_char_deg`、`delta_rot_char_deg`、`local_rot_deg`，以及肘/膝铰链专用 `bend_deg`（直接绕局部 X 轴弯曲，避免触发 1-DOF IK 轴向扭转）。
  - 平移（仅可平移节点）：`loc_char_m`、`delta_loc_char_m`、`world_pos_m`。
- 错误原子回滚：任何字段校验失败或 IK/FK 跳变检查失败都会通过 `pose_operation` 完整回滚，不留半截脏状态；成功应用前会自动记录快照，可用 `{"action": "restore"}` 恢复。

### 接入模式（Option C）

1. **Headless 批处理**：`MikuMikuRig/picker/batch.py --request request.json`（或通过 `blenderDazPipeline` MCP 工具 `mmr_pose(..., live=False)`），输出带 Set-of-Mark 节点标签的 `front.png`/`side.png` 与新 `character.blend`。
2. **活体 Blender 实时连接**：`mmr_pose(..., live=True)` 通过 `MikuMikuRig/picker/live_bridge.py` 连接已打开的 `blender_mcp_addon`（默认 `127.0.0.1:9876`），直接修改当前场景、压入 Undo 历史并立即刷新 3D 视口 2D HUD。

---

## 3. 3D 视口 2D 悬浮 HUD（路线 1）

在 N 面板点击 **打开 2D 悬浮 Picker HUD**：

- **左键点选节点**：选中对应控制器（按住 `Shift` 加选/反选），随后可直接按 `G` / `R` / `S` 调整。
- **画布空白处拖拽**：拉出蓝色框选框批量选中多个主控（自动优先匹配当前 IK/FK 激活节点）。
- **四角 IK / FK 徽章**：点击 `L IK` / `R FK` 等胶囊直接无缝切换并吸附对应肢体。
- **顶部拖拽移动 · 左下角拖拽缩放 · `[−]` 折叠 · `[×]` 关闭**（绝不拦截 `ESC` 键）。
- **底部快捷栏**：`Reset`、`Mirror`（L→R）、`CopyAI`（复制带实时状态的 Prompt）、`Paste`（粘贴 AI 返回 JSON 并应用）、`Undo`（恢复上一次 AI 应用前姿态）。

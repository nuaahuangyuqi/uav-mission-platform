# UMP 插件开发总览与职责边界宪章

本目录（`plugins/`）存放实验室无人机任务规划平台（UMP）的全部业务与硬件扩展插件。微内核（`backend/src/ump/core/`）不包含任何具体任务、规划算法、战术航线或飞控协议代码，所有扩展能力均通过本目录下的 **5 类标准插件** 挂载运行。

---

## 1. 五类插件全景数据流与职责切分

```text
  [前端动态表单 @rjsf]
          │  task_config + FrameConfig
          ▼
 ┌─────────────────┐  compile_mission()          ┌─────────────────┐
 │ 1. TaskPlugin   │ ──────────────────────────► │    MissionIR    │ (干什么 What + 空间/载荷约束)
 └─────────────────┘  evaluate_goal(mission, kb) └────────┬────────┘
                                                          │
          ┌───────────────────────────────────────────────┘
          ▼  plan(mission, kb) / replan(mission, kb, event, active_graph)
 ┌─────────────────┐                             ┌─────────────────┐
 │ 2. PlannerPlugin│ ──────────────────────────► │PlanGraph / Patch│ (谁先干谁后干 Who & When)
 └─────────────────┘  经 Validator 双侧安全校验  └────────┬────────┘
          ▲                                               │
          │ SystemEvent (trigger_replan=True)             ▼  展开复合节点 compile_fallback()
 ┌────────┴────────┐                             ┌─────────────────┐
 │ 4. MonitorPlugin│ ◄── 只读快照 ── ┌─────────┐ │ 3. SkillPlugin  │ (怎么飞 How: L0 微步序列)
 └────────┬────────┘                 │ WorldKB │ └────────┬────────┘
          │ KBDelta                  └────▲────┘          │ L0 原语 + build_progress_delta()
          └──────────► WorldStore ◄───────┴───────────────┼──────┐
                           ▲                              ▼      │
                           │ update_telemetry()  ┌───────────────┴─┐
                           └──────────────────── │ 5. DronePlugin  │ (通信/坐标边界 ↔ 仿真器/飞控)
                                                 └─────────────────┘
```

### “我的需求应该写进哪一类插件？”速查决策表

| 插件类别 | 目录位置 | 抽象基类（ABC） | 核心只做一件事 | **绝对禁止越界的边界（Violation = 设计错误）** |
| :--- | :--- | :--- | :--- | :--- |
| **`task`** | `plugins/tasks/` | `TaskPlugin` | 把用户在界面配置的高层意图编译为标准 `MissionIR`，并定义任务目标是否达成的判据 `evaluate_goal()` | 禁止决定哪架飞机飞哪条航线；禁止生成 `PlanGraph`；禁止做经纬度转换或访问网络 |
| **`planner`** | `plugins/planners/` | `PlannerPlugin` | 根据 `MissionIR` 与只读 `WorldKB` 快照，计算多机任务分配与执行顺序图 `PlanGraph`，并在事件触发时输出增量补丁 `GraphPatch` | 禁止原地修改 `kb` 或 `active_graph`；禁止直接调用无人机接口或发 HTTP/WS；单次求解受超时预算约束 |
| **`skill`** | `plugins/skills/` | `SkillPlugin` | 将单个宏观技能节点（如区域弓字形扫描、环绕侦察）展开为 L0 原语微步序列，并在每步完成/被抢占时生成进度 `KBDelta` | 禁止做多机协同分配；禁止内部 `sleep` 或直接控制飞机；必须纯确定性地支持 `resume_from` 断点切片 |
| **`monitor`** | `plugins/monitors/` | `MonitorPlugin` | 周期性检查只读 `WorldKB` 或解析机载载荷数据包 `packet`，提炼知识增量 `KBDelta`（如新目标、动态禁飞区）与触发事件 `SystemEvent` | 禁止原地修改 `kb`；禁止直接改 `PlanGraph` 或下发急停/飞行指令；必须做好边沿触发防重复报警 |
| **`drone`** | `plugins/drones/` | `DronePlugin` | 作为单架多旋翼的纯通信/SDK 适配器，执行 L0 原语、同步刹停确认、上报遥测，并在通信边界收敛一切外部坐标系变换 | 禁止包含任务规划或扫描航线逻辑；禁止把经纬度/NED/动捕偏置泄漏进平台内部 |

---

## 2. 插件自动发现、隔离加载与前端零代码渲染机制

平台启动时调用 `PluginRegistry.scan("plugins")`（见 `backend/src/ump/core/registry.py`），递归扫描所有子目录下的 `plugin.yaml`：

1. **目录与模块隔离**：每个插件目录可自由命名为 `plugin.py` 并拆分子模块（如 `geometry.py`, `solver.py`）。注册器会按目录路径哈希构造独立虚拟包名（`_ump_plugin_<hash>`），因此：
   * 不同插件目录都叫 `plugin.py` **不会发生模块名覆盖冲突**；
   * 插件内部拆分的辅助文件请使用**相对导入**（如 `from .solver import solve`）。
2. **入口类无参构造**：`plugin.yaml` 中 `entry_point: "plugin:MyPluginClass"` 指定的类必须支持**无参实例化 `MyPluginClass()`**。运行期参数由内核通过方法入参 `config: BaseModel` 传入。
3. **前端零代码自动表单（`@rjsf/core`）**：
   * `TaskPlugin`、`PlannerPlugin`、`MonitorPlugin`、`DronePlugin` 的 `get_config_model()` 返回 **Pydantic v2 `BaseModel` 子类**（`SkillPlugin` 为 `get_param_model()`）；
   * 注册器自动调用 `model_json_schema()` 通过 `GET /api/plugins` 暴露给前端；
   * **新增任何插件只需新建目录并重启后端，前端零代码改动即可自动渲染下拉项、参数校验表单，甚至对 `TaskPlugin` 自动生成地图标绘工具按钮**。

### `plugin.yaml` 标准清单格式

```yaml
id: "my_custom_plugin"          # 全局唯一标识（蛇形命名，必填）
name: "中文显示名称"             # 前端下拉框展示名
version: "1.0.0"
category: "planner"             # 必选其一: task | planner | skill | monitor | drone
entry_point: "plugin:MyPlanner" # 相对当前目录的 模块名:类名（无参构造）
runtime: "in_process"           # 固定为 in_process
supported_modes: ["indoor", "outdoor"] # 支持的场地模式，前端切换室内/室外时自动过滤
author: "Lab"
description: "插件用途简述"
```

---

## 3. 所有插件开发者必须死守的 6 条全局红线

1. **【物理隔离红线】严禁导入仿真器代码**：`plugins/` 下任何文件严禁 `import sim_server` 或 `simulators` 下的任何模块。
2. **【跨插件解耦红线】插件之间严禁互相直接 `import`**：例如 `PlannerPlugin` 严禁直接导入某个具体的 `SkillPlugin` 或 `MonitorPlugin` 类；跨组件协作唯一合法媒介是 `MissionIR`、`PlanNode(skill_name, skill_params)`、`WorldKB`/`KBDelta`（含 `blackboard` 命名空间键）与 `SystemEvent`。
3. **【纯米制 ENU 坐标红线】**：`task`、`planner`、`skill`、`monitor` 四类插件内部只允许使用局部右手笛卡尔坐标系 **`ENU`**（单位：米；`x` 东、`y` 北、`z` 为相对场地原点的离地高度 **AGL**；`yaw` 以正东为 `0`、逆时针为正，由 `PointENU` 自动归一化至 $[-\pi, \pi]$）。经纬度 `WGS-84` 与动捕偏置只允许出现在 `DronePlugin` 通信边界内（借助 `GeoTransformer`）。
4. **【逻辑时钟红线】严禁调用 `time.time()`**：一切时间戳、防抖、到访时刻记录必须来自传入快照 `kb.timestamp` 或注入的 `ClockProvider.now()`，确保 `1x / 5x / 20x` 倍速仿真下行为严格等价。
5. **【只读快照红线】严禁原地修改输入模型**：传入插件的 `WorldKB`（根模型 `frozen=True`）、`MissionIR`、`PlanGraph` 均视为只读输入；状态变更只能通过返回新的 `KBDelta`、`PlanGraph` 或 `GraphPatch` 交由内核原子提交。
6. **【Pydantic v2 强契约红线】**：配置与参数模型全面使用 Pydantic v2（`ConfigDict(allow_inf_nan=False)`、`Field`、`field_validator`、`model_validate`、`model_dump`、`model_copy`），严禁使用 `.dict()`、`@validator` 等 v1 废弃语法。

---

## 4. 各类插件详细开发手册导航

开发具体插件前，请直接阅读对应目录下的完整工程指南（含精确接口签名、前端联动规则、内核校验门禁、最小可运行模板与自检清单）：

1. [TaskPlugin 开发指南（任务定义与目标评估）](./tasks/README.md)
2. [PlannerPlugin 开发指南（全局规划与在线重规划）](./planners/README.md)
3. [SkillPlugin 开发指南（宏观技能与微步断点展开）](./skills/README.md)
4. [MonitorPlugin 开发指南（态势感知与事件触发）](./monitors/README.md)
5. [DronePlugin 开发指南（多旋翼通信与飞控适配准入）](./drones/README.md)

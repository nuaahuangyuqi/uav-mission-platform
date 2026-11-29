# UMP 插件架构与内置插件目录说明书

> **文档定位**：与 [系统总体架构文档](./ARCHITECTURE.md) 配套，详细拆解 UMP 五类插件抽象接口（ABC）、加载与扩展机制、全部 **11 个内置插件**的功能与参数契约，以及二次开发新增插件的接入规范。

---

## 1. 插件体系架构深度解析

UMP 微内核不耦合任何业务任务、规划算法、具体技能展开或机载传感器逻辑，所有业务能力全部以**自包含插件**形式落在 `plugins/<category>/<plugin_id>/` 下，经由 `backend/src/ump/interfaces/` 中的 **5 个抽象基类（ABC）** 接入微内核。

### 1.1 五类插件抽象基类（ABC）契约速查

| 类别 (`category`) | 抽象基类与源码路径 | 核心职责 | 必须实现的抽象方法 | 关键可选扩展钩子 |
| :--- | :--- | :--- | :--- | :--- |
| **`drone`** | `DronePlugin`<br>`ump/interfaces/drone_plugin.py` | 屏蔽仿真器或实机飞控协议差异；承担通信边界双向坐标转换 | `get_config_model()`<br>`async connect(config, frame)`<br>`async disconnect()`<br>`get_capabilities() -> (skills, payloads)`<br>`async execute_skill(cmd_id, skill_name, params, progress_cb)`<br>`async cancel_skill(cmd_id, timeout_sec=3.0) -> bool`<br>`async emergency_stop(mode="HOVER")`<br>`get_latest_state() -> DroneState` | `state_in_frame(frame)`（预检投影）<br>`async operating_limits(frame)`（上报物理围栏）<br>`async update_frame(frame)`（免断连重对齐）<br>`bind_payload_handler(handler)`（上报载荷包）<br>`async fetch_camera_frame(kind)` / `fetch_camera_info()` / `fetch_world_map()` |
| **`task`** | `TaskPlugin`<br>`ump/interfaces/task_plugin.py` | 将用户任务参数与地图标绘编译为标准 `MissionIR`；按 `WorldKB` 评估任务是否达成 | `get_config_model()`<br>`compile_mission(config, frame, drone_ids) -> MissionIR`<br>`evaluate_goal(mission, kb) -> (achieved, progress, details)` | `compile_task(config, frame, drone_ids, items=())`（接收前端/外部注入的 `SpatialTaskItem` 列表） |
| **`planner`** | `PlannerPlugin`<br>`ump/interfaces/planner_plugin.py` | 根据任务与世界快照生成初始 `PlanGraph`，响应事件输出版本化增量 `GraphPatch` | `get_config_model()`<br>`plan(mission, kb, config) -> PlanGraph`<br>`replan(mission, kb, event, active_graph, config) -> GraphPatch \| None` | 支持通过 `plugin.yaml` 声明 `runtime: http` 挂载跨语言远端规划服务 |
| **`skill`** | `SkillPlugin`<br>`ump/interfaces/skill_plugin.py` | 定义高级复合技能名称与参数校验；当执行端不原生支持时降级展开为 L0 微步序列，并支持断点续跑 | 类属性 `skill_name: str`<br>`get_param_model()`<br>`compile_fallback(params, drone_state, resume_from=None) -> list[dict]` | `can_native_execute(drone_caps) -> bool`<br>`build_progress_delta(item_id, completed_steps, total_steps, completed_sub_cmds) -> KBDelta \| None` |
| **`monitor`** | `MonitorPlugin`<br>`ump/interfaces/monitor_plugin.py` | 在调度周期或收到执行端载荷数据包时更新世界知识库并发布系统事件 | `get_config_model()`<br>`async on_world_tick(kb, config) -> (KBDelta \| None, list[SystemEvent])` | `default_payload_config(payloads) -> BaseModel \| None`（按机群载荷自动启用默认监控）<br>`async on_payload_packet(drone_id, packet, kb, config)` |

> **L0 必选原生技能常量**：`L0_REQUIRED_SKILLS = ("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")`。任何 `DronePlugin.get_capabilities()` 返回的原生技能列表均必须包含全部 5 个 L0 原语；除此之外，执行端还可根据自身挂载载荷额外上报扩展原生技能（如 `DROP_PAYLOAD`）。

### 1.2 清单规范（`plugin.yaml`）与动态注册机制

`PluginRegistry`（`backend/src/ump/core/registry.py`）启动时递归扫描 `UMP_PLUGINS_DIR`（默认 `plugins/`）下全部 `plugin.yaml`，按 `PluginManifest` 模型校验并注册：

```yaml
id: "my_planner"                      # 必填：全局唯一插件 ID
name: "自定义规划器"                    # 前端展示名称
version: "1.0.0"                      # 版本号
category: "planner"                   # 必填：task | planner | skill | monitor | drone
entry_point: "plugin:MyPlanner"       # in_process 时必填，格式 module:Class，无参构造
runtime: "in_process"                 # 可选：in_process（默认）| http（仅 planner）
endpoint: null                        # runtime=http 时必填，如 http://127.0.0.1:9300
timeout_sec: 5.0                      # runtime=http 请求超时秒数（默认 5.0）
supported_modes: ["indoor", "outdoor"] # 支持场地模式（空列表表示不限）
supported_tasks: ["search_and_inspect"] # planner 专用：兼容任务 ID 列表（空列表表示兼容全部任务）
author: "UMP Team"
description: "插件简短功能说明"
```

关键加载特性：

1. **命名空间隔离 + 支持目录内相对导入**：为避免各插件都使用 `plugin.py` 产生模块名冲突，`PluginRegistry._load_plugin()` 为每个插件目录构造独立虚拟包名 `_ump_plugin_<sha256(dir)>`。因此插件目录内可以自由拆分辅助文件并通过 `from .geometry import ...` 相对导入，做到**高度自包含**。
2. **坏插件隔离（`strict=False`）**：平台启动采用非严格扫描模式；单个插件因 YAML 格式错误、导入异常或接口未实现导致加载失败时，不会阻塞其他插件加载，错误信息保存在 `registry.load_errors` 并通过 `GET /api/healthz` 返回（状态降级为 `degraded`）。
3. **动态配置表单（零前端硬编码）**：注册时自动调用 `config_model.model_json_schema()`（技能插件调用 `get_param_model().model_json_schema()`），经 `GET /api/plugins` 下发给前端 `@rjsf/core` 自动渲染表单。在 Pydantic `Field(title=..., description=...)` 中写好中文标注即可直接呈现为友好表单文案。

### 1.3 跨语言 / 隔离进程规划器协议（`runtime: http`）

若规划算法依赖特殊运行环境（C++、ROS2、Gurobi/OR-Tools 独立容器、独立 GPU 服务），无需写 Python 胶水代码，只需在 `plugins/planners/<id>/plugin.yaml` 中声明 `runtime: http` 与 `endpoint`，微内核会自动用 `HttpPlannerProxy`（`backend/src/ump/core/http_planner.py`）代理：

| 远端规划服务接口 | 请求 / 响应契约 |
| :--- | :--- |
| `GET /schema` | 启动扫描时调用，返回标准 JSON Schema 对象（直接透传至前端 RJSF 动态渲染配置表单） |
| `POST /plan` | 请求体 `{"mission": MissionIR, "kb": WorldKB, "config": dict}`；返回合法的 `PlanGraph` JSON |
| `POST /replan` | 请求体 `{"mission": MissionIR, "kb": WorldKB, "event": SystemEvent, "active_graph": PlanGraph, "config": dict}`；返回 `GraphPatch` JSON，无需重规划时返回 `204 No Content` 或 JSON `null` |

### 1.4 内置插件全景协作关系与组合矩阵

```mermaid
flowchart TB
    subgraph TASKS["任务插件 (TaskPlugin)"]
        T1["search_and_inspect\n搜索区与点巡检"]
        T2["cargo_search_delivery\n搜索与物资投送"]
    end

    subgraph PLANNERS["规划器插件 (PlannerPlugin)"]
        P1["greedy_event_planner\n贪心事件规划器"]
        P2["fov_obstacle_planner\n前倾相机避障规划器"]
        P3["cargo_search_delivery_planner\n避障搜索与单架次投送规划器"]
    end

    subgraph SKILLS["技能插件 (SkillPlugin) & 执行端原生动作"]
        S1["patrol_area\n(PATROL_AREA)"]
        S2["inspect_point\n(INSPECT_POINT)"]
        S3["fov_search_area\n(FOV_SEARCH_AREA)"]
        N1["执行端原生动作\nTAKEOFF / GOTO / HOVER / RTL / LAND / DROP_PAYLOAD"]
    end

    subgraph MONITORS["监控插件 (MonitorPlugin)"]
        M1["virtual_target_and_battery\n虚拟/RGB-D目标、相机覆盖与低电"]
        M2["cargo_delivery_monitor\n投放区视觉观测、落箱确认与低电"]
    end

    subgraph DRONES["无人机适配器 (DronePlugin)"]
        D1["sim_drone_adapter\n独立仿真器网络适配器"]
    end

    T1 --> P1 & P2
    T2 --> P3

    P1 --> S1 & S2 & N1
    P2 --> S3 & S2 & N1
    P3 --> S3 & N1

    S1 & S2 & S3 -->|"compile_fallback 展开为 L0 微步"| D1
    N1 -->|"原生直发"| D1

    D1 -->|"遥测 & payload_packets"| M1 & M2
    M1 -->|"TARGET_DETECTED / LOW_BATTERY"| P1 & P2
    M2 -->|"TARGET_DETECTED / LOW_BATTERY"| P3
    M1 & M2 -.->|"KBDelta (目标/覆盖/落箱)"| T1 & T2
```

#### 典型场景推荐插件组合表

| 典型任务场景 | TaskPlugin | PlannerPlugin | 自动调用的 Skill / 原生动作 | MonitorPlugin | 推荐仿真器 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| 基础弓字形扫描 + 定点巡检 / 持续循环 / 动态插单 | `search_and_inspect` | `greedy_event_planner` | `PATROL_AREA`、`INSPECT_POINT`、L0、可选 `DROP_PAYLOAD` | `virtual_target_and_battery` | `simple_multirotor_sim` (5×) 或 `pybullet_multirotor_sim` |
| 多障碍前倾相机 FOV 避障视觉搜索 + 目标巡检 | `search_and_inspect` | `fov_obstacle_planner` | `FOV_SEARCH_AREA`、`INSPECT_POINT`、L0 | `virtual_target_and_battery`（开启 `enable_rgbd`） | `pybullet_multirotor_sim`（`search` 预设） |
| 40×40m 多障碍协同视觉搜索 + 单架次切绳物资投送 | `cargo_search_delivery` | `cargo_search_delivery_planner` | `FOV_SEARCH_AREA`、原生 `DROP_PAYLOAD`、L0 | `cargo_delivery_monitor`（开启 `replan_on_detection`） | `pybullet_multirotor_sim`（`cargo_delivery` 预设） |

---

## 2. 全部 11 个内置插件详述

### 2.1 无人机适配器插件（`plugins/drones/`）

#### 1. `sim_drone_adapter`（独立仿真器网络适配器）

* **基本信息**：类别 `drone` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/drones/sim_drone_adapter/plugin.py`
* **核心职责与机制**：
  * 纯网络通信适配器，通过 `httpx.AsyncClient` + `websockets` 对接任何实现 **UMP Wire Protocol v1.2** 的独立仿真器或实机桥接端。
  * **只读能力与状态发现**：`connect()` 仅校验目标 `drone_id` 存在并等待首帧 WS 遥测，直接采信执行端上报的 `pose`、`home_pose`、`capabilities` 与 `payloads`，不在连接阶段篡改执行端配置。
  * **时钟注入与载荷分发**：收到 WS 遥测帧后向 `SimClock` 注入 `(sim_time, time_scale)`，更新 `WorldStore`，并将 `payload_packets` 经 `PayloadCallback` 投递给调度器与监控插件。
  * **双边界坐标自动换算**：支持室内外刚体对齐（`FleetTransform`）及跨大地原点投影（`wire_geo_origin`）；下发指令时递归转换参数中的点位、二维多边形与高度，上行时统一转换位姿、返航原点、观测目标、落地坐标与地面覆盖点；支持 `update_frame()` 免断连重对齐与 `state_in_frame()` 预检投影。
  * **指令执行与断线对账**：`execute_skill()` 幂等发起 HTTP 执行后在协程内等待 WS 终态事件并转发 `progress_cb`；若 WS 断流或超过 `reconcile_interval_sec` 未收更新，自动轮询 `GET /drones/{drone_id}/skills/{cmd_id}` 完成终态对账。`cancel_skill()` 同步确认执行端刹停。
  * **可选能力代理**：实现 `operating_limits()`（读 `/world/export_map` 对齐物理围栏）、`fetch_world_map()`、`fetch_camera_frame()` 与 `fetch_camera_info()`。
* **关键配置参数（`SimDroneConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `base_url` | `AnyHttpUrl` | `http://127.0.0.1:9200` | 执行端 HTTP 服务地址（留空时后端自动回落至 `UMP_SIM_BASE_URL`） |
| `drone_id` | `str` | `"uav_1"` | 绑定的执行端无人机机号 |
| `request_timeout_sec` | `float` | `2.0` | 单次 HTTP 请求与等待首帧遥测的超时秒数 |
| `reconnect_delay_sec` | `float` | `0.2` | 遥测 WS 断线后重连等待间隔（秒） |
| `reconcile_interval_sec` | `float` | `2.0` | 遥测静默时主动对账指令状态的轮询间隔（秒） |
| `command_timeout_sec` | `float` | `120.0` | 有限时长技能指令的最长等待秒数 |
| `wire_geo_origin` | `GeoOrigin \| None` | `None` | 室外跨原点场景下执行端自身的 WGS-84 大地原点 |

* **扩展/替换参考**：接入新实机飞控或非 Wire 协议仿真器时，参考 [plugins/drones/README.md](../plugins/drones/README.md) 与准入测试套件 `backend/tests/test_drone_adapter_compliance.py`。

---

### 2.2 任务定义插件（`plugins/tasks/`）

#### 2. `search_and_inspect`（搜索区与点巡检）

* **基本信息**：类别 `task` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/tasks/search_and_inspect/plugin.py`
* **核心职责与机制**：
  * 通用区域搜索与多点巡检任务编译器，支持**表单参数编译**与**外部地图标绘 `SpatialTaskItem` 注入**两种模式（若传入非空外部 `items`，优先采用外部项并继承全局 `required_payloads`）。
  * 为每项任务自动补充静态技能需求：若 `item.metadata["native_skill"]` 已指定原生动作（如 `DROP_PAYLOAD`），则要求该原生技能；否则默认映射 `area -> PATROL_AREA`、`point -> INSPECT_POINT`。
  * 支持 `continuous=True` 持续循环巡逻模式（透传至 `MissionIR.is_continuous`）。
  * **目标完成评估（`evaluate_goal`）**：所有 `mission.items` 均在 `kb.completed_items` 中，且 `kb.targets` 中所有 `requires_inspection=True` 且置信度 $\ge$ `min_target_confidence` 的目标均已 `confirmed=True` 时，判定任务完成。
* **输入 / 输出**：输入 `SearchConfig` + `FrameConfig` + `drone_ids` + 可选外部 `items`；输出 `MissionIR`。
* **关键配置参数（`SearchConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `search_polygon` | `list[tuple[float, float]]` | `[]` | 搜索区域 ENU 多边形顶点（传入外部任务项时可留空） |
| `search_altitude` | `float` | `3.0` | 区域搜索离地高度（米，`> 0`） |
| `min_target_confidence` | `float` | `0.0` | 计入必检目标的最低置信度（`0..1`） |
| `inspection_points` | `list[PointENU]` | `[]` | 预设巡检点列表 |
| `required_payloads` | `list[str]` | `[]` | 机群须具备的载荷标识列表（如 `["rgbd_camera"]`） |
| `continuous` | `bool` | `False` | 是否开启首尾相接的持续循环巡逻 |

* **协作插件**：搭配 `greedy_event_planner` 或 `fov_obstacle_planner` 使用。

#### 3. `cargo_search_delivery`（搜索与物资投送）

* **基本信息**：类别 `task` | 版本 `1.0.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/tasks/cargo_search_delivery/plugin.py`
* **核心职责与机制**：
  * 面向多障碍场景下“先视觉搜索隐藏投放区、发现后立即单架次飞抵切绳投送”的任务编译器。
  * 编译阶段校验 `drop_altitude` 位于场地限高 `[min_alt, max_alt]` 内；为 `area` 项注入技能需求 `["FOV_SEARCH_AREA", "DROP_PAYLOAD"]`，为 `point` 项默认绑定原生技能 `DROP_PAYLOAD`；并在 `MissionIR.custom_params` 写入 `drop_altitude`、`target_label`、`min_target_confidence`、`single_sortie=True`。
  * **单架次完成评估（`evaluate_goal`）**：无待投送的已发现投放区（`pending_zones` 为空），且满足“所有参与机均已完成一次投送（`drop:<target_id>` 数量 $\ge$ 机数）”或“已投送数 + 已扫完搜索区数 $\ge \max(\text{任务项数}, \text{机数})$”时判定任务达成。
* **输入 / 输出**：输入 `CargoSearchDeliveryConfig` + `FrameConfig` + `drone_ids` + 可选外部 `items`；输出 `MissionIR`。
* **关键配置参数（`CargoSearchDeliveryConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `search_polygon` | `list[tuple[float, float]]` | `[]` | 待搜索区域多边形顶点（使用外部绘制区域时可留空） |
| `search_altitude` | `float` | `3.2` | 视觉搜索离地高度（米，$\ge 1.5$，保证吊挂货箱离地安全） |
| `drop_altitude` | `float` | `2.5` | 投放区上方悬停切绳离地高度（米，$\ge 1.5$） |
| `target_label` | `str` | `"drop_zone"` | 与监控插件约定的投放区视觉标签 |
| `min_target_confidence` | `float` | `0.55` | 触发投送的最低视觉检测置信度 |
| `required_payloads` | `list[str]` | `["rgbd_camera", "cargo_dropper"]` | 参与机群默认须同时具备相机与投送载荷 |

* **协作插件**：专配 `cargo_search_delivery_planner` 与 `cargo_delivery_monitor`。

---

### 2.3 规划算法插件（`plugins/planners/`）

#### 4. `greedy_event_planner`（贪心事件规划器）

* **基本信息**：类别 `planner` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 兼容任务 `search_and_inspect` | 源码：`plugins/planners/greedy_event_planner/plugin.py`
* **核心职责与机制**：
  * **初始规划（`plan`）**：按单机能力与载荷匹配候选机群，基于“当前负载最少优先 + 距任务首点最近”的贪心策略分配任务项；为每架有任务的飞机串联 `TAKEOFF -> [任务节点...] -> RTL`（或在 `is_continuous=True` 时生成首尾回环边 `loop_target_node_id`，若飞机处于 `manual_standby` 空中悬停则省去 `TAKEOFF`）。
  * **支持原生动作与异构机群**：若任务项声明 `metadata.native_skill`，直接生成对应原生技能节点并合并 `metadata.skill_params`，仅分配给具备该原生能力与所需载荷的无人机。
  * **动态重规划（`replan`）**：响应 4 类事件：
    * `NEW_TASK_ITEM`：普通优先级（`priority < 2`）追加到最近合格机执行链末尾；紧急优先级（`priority >= 2`）标记 `repeat_in_loop=False`，**抢占当前正在执行的任务节点**，完成后自动接回原任务断点（支持循环链回环边迁移 `loop_target_updates`）。
    * `TARGET_DETECTED`：择近抢占并发起 `INSPECT_POINT`（携带 `target_id`），巡检完无缝续扫剩余航段。
    * `LOW_BATTERY`：令低电无人机立即 `cancel` 当前任务并切入 `RTL`，将其未完成任务（带断点进度）转交给电量 $\ge$ `min_recovery_battery_pct` 的其他合格机。
    * `DRONE_OFFLINE`：回收掉线机未完成任务项并重分配给在线健康机。
* **关键配置参数（`PlannerConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `takeoff_altitude` | `float` | `3.0` | 起飞离地高度（米） |
| `line_spacing` | `float` | `2.0` | `PATROL_AREA` 弓字形扫描行距（米） |
| `speed` | `float` | `4.0` | 扫描与巡检飞行速度（米/秒） |
| `hover_sec` | `float` | `1.0` | 巡检点悬停时长（逻辑秒） |
| `min_recovery_battery_pct` | `float` | `25.0` | 重规划接管任务的最低电量门槛（%） |

#### 5. `fov_obstacle_planner`（前倾相机避障规划器）

* **基本信息**：类别 `planner` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 兼容任务 `search_and_inspect` | 源码：`plugins/planners/fov_obstacle_planner/plugin.py`
* **核心职责与机制**：
  * 面向带障碍物与禁飞区的三维场地，结合 `MissionIR.custom_params["obstacles"]` 与 `frame.no_fly_zones` / `kb.dynamic_nfz` 构造分层避障自由空间（`FlightSpace`）。
  * **初始规划（`plan`）**：将 `area` 项编排为 `FOV_SEARCH_AREA` 节点，将 `point` 项编排为 `INSPECT_POINT` 节点；在起飞点、各任务节点入口与返航点之间自动插入 **A\* 绕障转场 `GOTO` 链**，并为 `FOV_SEARCH_AREA` 锁定 `entry_xy` 以保证抢占续扫步数一致；巡检目标若正下方存在低矮障碍，自动计算安全的越障巡检高度。
  * **动态重规划（`replan`）**：响应 `TARGET_DETECTED`（按距离排序尝试可达无人机，若最近机与目标被贯穿禁行区阻隔则自动尝试下一架，插入绕障巡检后无损续扫）、`LOW_BATTERY`（低电机绕障返航 + 剩余任务交接）与 `DRONE_OFFLINE`（故障机任务接管）。
* **关键配置参数（`PlannerConfig`，继承 `CameraScanConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `camera_hfov_deg` | `float` | `60.0` | 相机水平视场角（度） |
| `camera_vfov_deg` | `float` | `46.8` | 相机竖直视场角（度） |
| `camera_pitch_deg` | `float` | `45.0` | 相机前倾下俯角（度，须保证四角射线均交于前方地面） |
| `overlap_ratio` | `float` | `0.2` | 相邻扫描航带按近边幅宽的重叠比例（`0 <= r < 1`） |
| `obstacle_clearance_m` | `float` | `0.8` | 障碍物与禁飞区外扩安全余量（米） |
| `takeoff_altitude` | `float` | `3.0` | 起飞离地高度及动态巡检最低建议高度（米） |
| `speed` | `float` | `4.0` | 扫描、巡检与绕障转场速度（米/秒） |
| `hover_sec` | `float` | `1.0` | 目标上方悬停观察时长（逻辑秒） |
| `min_recovery_battery_pct` | `float` | `25.0` | 重规划接管任务的最低电量门槛（%） |

#### 6. `cargo_search_delivery_planner`（避障搜索与单架次投送规划器）

* **基本信息**：类别 `planner` | 版本 `1.0.0` | 支持模式 `indoor`, `outdoor` | 兼容任务 `cargo_search_delivery` | 源码：`plugins/planners/cargo_search_delivery_planner/plugin.py` & `geometry.py`
* **核心职责与机制**：
  * **自包含多机协同分区**：当单个大搜索区配合 $\ge 2$ 架无人机时，调用私有模块 `geometry.py` 的 `partition_polygon()` 自动将区域等面积切分为 $N$ 块，再经 `assign_polygons()`（匈牙利最优指派）按各机当前位置最优分配子区域，互不重叠搜索；若用户已手工切分多个区域或点位，则逐项负载均衡分配。
  * **三维绕障编排**：全链路（起飞 → 绕障入场 → `FOV_SEARCH_AREA` → 绕障返航）均在 `FlightSpace` 下生成无碰撞转场 `GOTO`。
  * **单架次视觉触发投送重规划（`replan`）**：
    * 收到 `TARGET_DETECTED`（标签匹配 `target_label` 且置信度达标）时，筛选尚未安排/完成过 `DROP_PAYLOAD` 且具备 `cargo_dropper` 载荷与 `DROP_PAYLOAD` 能力的可用无人机（**发现者优先，其次距离最近**）。
    * 计算安全切绳悬停高度 `drop_hover_altitude`（自动避让周边障碍），抢占该机当前搜索任务，生成“绕障抵近 → 原生 `DROP_PAYLOAD` 切绳投送 → 绕障直接 `RTL` 返航”链条（**单架次约束**：每机最多投送一次，投毕直接返航）。
    * 同时响应 `LOW_BATTERY` 与 `DRONE_OFFLINE`，对故障机未完成搜索/投送任务执行安全接管。
* **关键配置参数（`CargoDeliveryPlannerConfig`，继承 `CameraScanConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `camera_hfov_deg` / `camera_vfov_deg` / `camera_pitch_deg` / `overlap_ratio` / `obstacle_clearance_m` | `float` | `60.0` / `46.8` / `45.0` / `0.2` / `0.8` | 继承自 `CameraScanConfig`，含义同上 |
| `takeoff_altitude` | `float` | `3.2` | 起飞离地高度（米，$\ge 1.5$） |
| `speed` | `float` | `4.0` | 搜索、绕障转场与抵近投放区的速度（米/秒） |
| `drop_hover_sec` | `float` | `0.8` | 飞抵投放区上方稳姿悬停并切绳的逻辑时长（秒） |
| `min_recovery_battery_pct` | `float` | `25.0` | 重规划与故障接管的最低电量门槛（%） |

---

### 2.4 技能编译插件（`plugins/skills/`）

> **关于共享纯算法模块**：`backend/src/ump/algorithms/fov_search.py` 与 `routing.py` 沉淀了前倾相机几何投影、扫带裁剪与 2D 栅格 A\* 避障转场的纯函数，供 `fov_search_area`、`fov_obstacle_planner`、`cargo_search_delivery_planner` 复用。**后续新增独立任务/规划算法时应遵循插件自包含原则，在各自插件目录内维护私有模块，不再向内核扩张算法库。**

#### 7. `patrol_area`（区域弓字形扫描）

* **基本信息**：类别 `skill` | 技能名 `PATROL_AREA` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/skills/patrol_area/plugin.py`
* **核心职责与机制**：
  * 将多边形区域按 `line_spacing` 切割为交替换向的弓字形扫描线（支持凹多边形单行多段），编译为有序 L0 `GOTO` 微步序列；若提供 `geofence_polygon`，先校验扫描区完整落于围栏内。
  * **断点续扫**：`compile_fallback()` 校验 `resume_from.total_steps` 一致性后按 `completed_steps` 切片返回剩余微步。
  * **进度回写（`build_progress_delta`）**：每完成一步即写入 `PartialProgress`、更新 `area_coverage_ratio` 与 `area_last_visited_ts`（通过 `bind_clock(clock)` 共享平台逻辑时钟）；全部完成时将 `item_id` 写入 `mark_items_completed`。
* **关键参数（`PatrolParams`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `polygon` | `list[tuple[float, float]]` | 必填（$\ge 3$ 点） | 扫描区域 ENU 顶点 |
| `altitude` | `float` | 必填（`> 0`） | 扫描离地高度（米） |
| `line_spacing` | `float` | `2.0` | 相邻扫描线间距（米） |
| `speed` | `float` | `4.0` | 扫描飞行速度（米/秒） |
| `geofence_polygon` | `list[tuple[float, float]]` | `[]` | 可选：围栏校验多边形 |

#### 8. `inspect_point`（定点巡检）

* **基本信息**：类别 `skill` | 技能名 `INSPECT_POINT` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/skills/inspect_point/plugin.py`
* **核心职责与机制**：
  * 编译为 2 个 L0 微步：`GOTO(point, speed)` → `HOVER(duration=hover_sec)`。
  * 仅在全部微步完成后（`completed_steps == total_steps`）生成 `KBDelta`：标记 `item_id` 完成，并通过 `confirm_target_ids`（或 `upsert_targets`）将目标状态原子置为 `confirmed=True`。
* **关键参数（`InspectParams`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `point` | `PointENU` | 必填 | 巡检目标悬停位姿（ENU） |
| `hover_sec` | `float` | `1.0` | 悬停巡检时长（逻辑秒） |
| `speed` | `float` | `4.0` | 飞抵速度（米/秒） |
| `target` | `DiscoveredTarget \| None` | `None` | 可选：需直接写入并确认的目标对象 |
| `target_id` | `str \| None` | `None` | 可选：仅按 ID 确认知识库中已登记目标（推荐用法） |

#### 9. `fov_search_area`（前倾相机覆盖搜索）

* **基本信息**：类别 `skill` | 技能名 `FOV_SEARCH_AREA` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/skills/fov_search_area/plugin.py`
* **核心职责与机制**：
  * 根据相机视场参数（`hfov`, `vfov`, `pitch`, `overlap_ratio`）与飞行高度计算地面近边投影幅宽与最优航带间距，结合 `obstacles`、`geofence_polygon`、`no_fly_zones` 在自由空间内裁剪扫带，并为每个扫描段自动生成**沿航向对准前倾相机朝向（`yaw`）的 `GOTO` 微步**，段间自动插入 A\* 绕障转场点。
  * **固定接入点续扫**：通过 `entry_xy`（或首步 `completed_waypoints[0]`）锁定接入路径，确保抢占打断后重新编译的微步总数严格一致，支持精准断点续扫。
  * 每步回写 `PartialProgress`、覆盖比例、访问时间戳与完成标记。
* **关键参数（`SearchParams`，继承 `CameraScanConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `polygon` | `list[tuple[float, float]]` | 必填（$\ge 3$ 点） | 搜索区域外环顶点（ENU） |
| `altitude` | `float` | 必填（`> 0`） | 固定搜索高度（米） |
| `speed` | `float` | 必填（`> 0`） | 扫描与段间转场速度（米/秒） |
| `camera_hfov_deg` / `camera_vfov_deg` / `camera_pitch_deg` / `overlap_ratio` / `obstacle_clearance_m` | `float` | `60.0` / `46.8` / `45.0` / `0.2` / `0.8` | 相机光学几何与避障余量参数 |
| `obstacles` / `geofence_polygon` / `no_fly_zones` | `list` | `[]` | 障碍物轮廓与高度、围栏、禁飞区 |
| `entry_xy` | `tuple[float, float] \| None` | `None` | 规划器指定的固定扫描接入点（保证续扫步数一致） |

---

### 2.5 状态监控插件（`plugins/monitors/`）

#### 10. `virtual_target_and_battery`（目标发现与低电监控）

* **基本信息**：类别 `monitor` | 版本 `1.2.0` | 支持模式 `indoor`, `outdoor` | 源码：`plugins/monitors/virtual_target_and_battery/plugin.py`
* **核心职责与机制**：
  * **载荷自动默认启用（`default_payload_config`）**：只要参与机群中任意无人机携带 `rgbd_camera` 载荷且用户未显式配置该监控器，平台自动启用默认实例（`enable_rgbd=True, replan_on_vision=False, low_battery_pct=0`），实现“无感地图视野覆盖与观测打点，不打断原定搜索流程”。
  * **周期巡检（`on_world_tick`）**：
    1. 检查在空无人机与预设 `targets` 列表的 3D 距离，进入 `detection_radius` 后入库 `DiscoveredTarget` 并发布 `TARGET_DETECTED(trigger_replan=True)`；
    2. 监测机群电量低于 `low_battery_pct` 时通过黑板边沿去重，首次越限时发布 `LOW_BATTERY(severity="WARN", trigger_replan=True)`。
  * **载荷包实时解析（`on_payload_packet`）**：
    1. 处理 `type="camera_coverage"`：在任务 ENU 统一量化地表可见网格，增量写入 `kb.blackboard["camera_footprints"]`、`covered_cells` 与按搜索区面积相交计算的 `visual_coverage_ratio`；
    2. 处理 `type="vision_detection"`：按置信度与同类水平合并半径去重（`drop_zone` 标签强制不低于 `2.2m`），写入 `DiscoveredTarget` 并按 `replan_on_vision` 决定是否触发重规划与设置 `requires_inspection`。
* **关键配置参数（`MonitorConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `targets` | `list[VirtualTarget]` | `[]` | 虚拟目标列表（含 `target_id`、`label`、`point`） |
| `detection_radius` | `float` | `1.0` | 虚拟目标 3D 探测半径（米） |
| `enable_rgbd` | `bool` | `False` | 是否启用 RGB-D `vision_detection` 观测解析 |
| `replan_on_vision` | `bool` | `True` | 视觉发现目标后是否触发规划器插队巡检 |
| `min_vision_confidence` | `float` | `0.55` | 最低视觉识别置信度 |
| `vision_merge_radius` | `float` | `0.75` | 同类视觉目标水平合并半径（米；`drop_zone` 下限 `2.2m`） |
| `low_battery_pct` | `float` | `20.0` | 低电量告警阈值（%） |
| `drone_ids` | `list[str]` | `[]` | 限定监控机号列表（留空监控全部） |

#### 11. `cargo_delivery_monitor`（投放区视觉与投送监控）

* **基本信息**：类别 `monitor` | 版本 `1.0.0` | 支持模式 `indoor` | 源码：`plugins/monitors/cargo_delivery_monitor/plugin.py`
* **核心职责与机制**：
  * 专为搜索与物资投送任务设计的事件与落箱监控器。
  * **载荷包解析（`on_payload_packet`）**：
    1. `type="vision_detection"`（匹配 `target_label`）：使用至少 `2.2m` 合并半径（覆盖 1.4m 方形琥珀靶心不同视角遮挡下的质心偏移）去重入库 `DiscoveredTarget`（`requires_inspection=False`），发布 `TARGET_DETECTED` 事件并根据 `replan_on_detection` 决定是否触发 `cargo_search_delivery_planner` 抢占投送；
    2. `type="cargo_dropped"`：解析仿真器上报的真实触地坐标 `pose`、切绳位置 `drop_pose`、`in_drop_zone` 与 `zone_id`，记录至 `kb.blackboard["cargo_drops"][drone_id]`；若命中投放区则原子确认对应目标（`confirm_target_ids`）。
  * **周期巡检（`on_world_tick`）**：监测在空机低电并发布 `LOW_BATTERY`；同时兜底同步已完成的 `drop:<target_id>` 任务项并确认对应目标。
* **关键配置参数（`MonitorConfig`）**：

| 参数名 | 类型 | 默认值 | 说明 |
| :--- | :--- | :--- | :--- |
| `target_label` | `str` | `"drop_zone"` | 匹配的投放区视觉识别标签 |
| `min_vision_confidence` | `float` | `0.55` | 低于此值的视觉观测不入库 |
| `vision_merge_radius` | `float` | `2.2` | 视觉观测合并半径（米，`drop_zone` 强制 $\ge 2.2$） |
| `replan_on_detection` | `bool` | `True` | 开启时视觉发现投放区立即触发投送重规划；关闭时仅地图登记 |
| `low_battery_pct` | `float` | `20.0` | 飞行中低电量告警阈值（%） |
| `drone_ids` | `list[str]` | `[]` | 限定监控机号列表（留空监控全部） |

---

## 3. 新增插件开发指引与自检清单

### 3.1 新增进程内插件的 3 个步骤

以新增一个规划器 `my_planner` 为例（其余 4 类完全对称）：

1. **创建独立插件目录**：
   ```text
   plugins/planners/my_planner/
   ├── plugin.yaml      # 声明 id、category、entry_point、supported_tasks
   ├── plugin.py        # 实现 PlannerPlugin 子类与 Pydantic v2 配置模型
   └── solver.py        # 可选：私有辅助算法，通过 from .solver import ... 导入
   ```
2. **编写强类型配置模型与入口类**：
   * 使用 Pydantic v2 `BaseModel`（配置 `ConfigDict(allow_inf_nan=False)`），为需要前端展示的字段标注 `Field(title=..., description=...)`。
   * 入口类必须提供**无参构造方法**，完整实现对应 ABC 抽象方法。
3. **重启后端即刻生效**：
   * 无需修改 `backend/src/ump/` 或 `frontend/src/` 任何一行代码。
   * 访问 `GET /api/healthz` 确认 `plugin_errors` 为空、访问 `GET /api/plugins` 确认新插件及其 Schema 已就绪，前端配置区将自动出现该插件及其中文表单。

### 3.2 关键扩展点速查

| 扩展需求 | 推荐接入方式 |
| :--- | :--- |
| **用非 Python / 独立进程写规划算法** | 新建仅含 `plugin.yaml` 的目录，设 `runtime: http` 与 `endpoint: http://...`，服务端实现 `GET /schema`、`POST /plan`、`POST /replan` |
| **新增执行端特有原生动作（如喷洒、采样）** | 执行端在 `capabilities` 上报新技能名并在 `/skill/execute` 实现它；任务或插单在 `SpatialTaskItem.metadata` 中声明 `native_skill` 与 `skill_params`；微内核与 `sim_drone_adapter` 自动递归对齐坐标并直发 |
| **让新技能支持抢占后无损续跑** | 在 `SkillPlugin.compile_fallback()` 中检查 `resume_from: PartialProgress` 并返回剩余切片；在 `build_progress_delta()` 中每步更新 `upsert_partial_progress` |
| **按载荷自动挂载被动数据解析** | 在 `MonitorPlugin` 实现 `default_payload_config(payloads)`，当机群含特定载荷时自动生效 |
| **接入新真机或新仿真器** | 方式 A（推荐）：在飞控/仿真侧实现 UMP Wire Protocol v1.2，直接复用 `sim_drone_adapter`；<br>方式 B：新增 `plugins/drones/<my_adapter>/` 实现 `DronePlugin`，并用 `pytest backend/tests/test_drone_adapter_compliance.py` 跑通 8 项准入门禁 |

### 3.3 插件开发红线自检清单

提交或上线新插件前，逐条核对：

- [ ] **零跨层导入**：未 `import simulators.*`，微内核代码未反向 `import plugins.*`。
- [ ] **插件自包含**：新增算法私有辅助模块位于自身插件目录下，未向 `backend/src/ump/` 扩张耦合代码。
- [ ] **纯 ENU 内部语义**：`Task` / `Planner` / `Skill` / `Monitor` 内部全部使用任务 ENU（米、AGL、`yaw` 弧度），未混入经纬度或执行端偏置。
- [ ] **严禁 `time.time()`**：如需当前时间，统一读取 `kb.timestamp` 或注入 `ClockProvider`。
- [ ] **不原地篡改 `WorldKB`**：一切状态变更通过返回 `KBDelta` 提交，确保无并发脏写。
- [ ] **Pydantic v2 规范**：严禁使用 `.dict()`、`.json()`、`.parse_obj()`、`@validator` 等 v1 废弃语法。
- [ ] **遵守图调度契约（仅 Planner）**：初始图与重规划候选图必须无环、满足同机严格全序（单机不可并发两节点）、`GraphPatch.base_version == active_graph.version`，且 `plan()` / `replan()` 单次计算耗时应远低于 `5.0s`。

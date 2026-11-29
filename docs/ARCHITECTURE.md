# 实验室无人机任务规划平台（UMP）系统总体架构文档

> **文档定位**：面向课题组成员与二次开发者的技术架构主文档，忠实反映当前仓库已落地的完整系统架构。  
> **配套文档**：关于五类插件抽象接口（ABC）、扩展机制及全部 11 个内置插件的详细功能与参数说明，请参阅 [插件架构与内置插件说明书](./PLUGINS.md)。

---

## 1. 系统定位与核心架构原则

### 1.1 系统定位

UMP（UAV Mission Platform）是一套面向科研实验室的**工程化无人机任务规划与执行平台**。其核心目标是提供一个清晰、可插拔、严格解耦的“任务定义 → 协同规划 → 安全校验 → 异步调度 → 事件闭环重规划”底座，使研究者能够以极低成本接入新任务场景、新规划算法、新技能原语、新机载监控逻辑以及不同仿真器或真实无人机执行端。

### 1.2 平台与执行端的职责边界

系统在设计上严格划分**任务决策层（平台微内核与插件）**与**底层执行层（仿真器 / 实机飞控）**的边界：

* **平台侧负责**：全局场地/空域管理、任务编译与目标评估、多机协同任务分配与航路规划、DAG 依赖调度、基于事件（视觉探测、低电、离线、动态插单）的增量重规划、安全边界预检与急停接管。
* **执行端负责**：自身初位/返航点维护、载荷与原生动作能力上报、L0 基础运动原语（起飞/飞抵/悬停/返航/降落）及扩展原生动作（如切绳投放 `DROP_PAYLOAD`）的闭环控制、底层轨迹跟踪、动力学与物理传感采集。

### 1.3 六条架构解耦硬红线

所有内核演进与插件二次开发均必须遵守以下 6 条架构红线：

1. **微内核/插件与独立仿真器绝对物理隔离**：`backend/` 与 `plugins/` 严禁 `import` `simulators/` 下的任何模块（反之亦然）；仿真适配器必须 100% 通过网络协议（HTTP + WebSocket）通信。
2. **微内核零具体插件耦合**：`backend/src/ump/core/` 与 `backend/src/ump/api/` 严禁直接导入 `plugins/` 下的任何具体插件类，全部通过 `PluginRegistry` 扫描 `plugin.yaml` 动态加载，仅通过 5 个抽象基类（ABC）交互。
3. **内部坐标系与单位绝对纯粹**：微内核模型（`MissionIR`、`WorldKB`、`PlanGraph`）以及 `Task`、`Planner`、`Skill`、`Monitor` 四类插件内部，**只允许使用局部右手笛卡尔坐标系 ENU**（单位：米，`z` 为相对场地原点的离地高度 AGL，`yaw` 归一化至 $[-\pi, \pi]$ 弧度）。WGS-84 经纬度及刚体对齐变换严格收敛在 `GeoTransformer`、地图导入层与 `DronePlugin` 边界内。
4. **统一抽象时钟**：禁止在内核与插件中直接调用 `time.time()`；所有时间戳、心跳离线判据（逻辑时间 3.0s）、事件防抖窗口（逻辑时间 1.0s）及异步等待均须经 `ClockProvider` 获取，以保证倍速仿真（如 5×）下行为完全等价。
5. **WorldKB 只读快照与强类型 `KBDelta` 原子合并**：传递给规划器与监控器的 `WorldKB` 为冻结/深拷贝快照，插件严禁原地修改；任何状态写入必须返回 `KBDelta`，交由 `WorldStore` 在协程锁内原子合并。
6. **前端零插件硬编码**：后端通过 `GET /api/plugins` 下发各插件 Pydantic v2 模型导出的 `config_json_schema`，前端基于 `@rjsf/core` 动态渲染配置表单；新增插件目录并重启后端后，前端零代码修改即可接入使用。

---

## 2. 系统总体分层与物理部署全景

UMP 在运行时由 **3 个物理隔离的进程域**构成（前端控制台、后端平台服务、独立执行端/仿真器），并支持通过 HTTP 挂载第 4 类独立进程（跨语言或隔离环境的远程规划器服务）。

```mermaid
flowchart TB
    subgraph FE["前端地面站进程 (frontend/ · Vite + React · 默认 :5173)"]
        UI["任务编排 / 场地与对齐 / 机群管理 / 监控与时间轴"]
        RJSF["RJSF 动态表单引擎"]
        MAP["双地图引擎 (Cesium 3D/2D & Flat Canvas ENU)"]
        CAM["实时相机预览浮窗 (RGB / Depth)"]
    end

    subgraph BE["后端平台进程 (backend/ · FastAPI + Uvicorn · 默认 :8000)"]
        subgraph API["API 接入层 (ump/api/)"]
            REST["REST API (plugins / missions / events / maps / drones)"]
            WS_OUT["实时推流 (WS /ws/missions/{run_id})"]
        end

        subgraph CORE["微内核层 (ump/core/)"]
            REG["PluginRegistry\n清单扫描 / 坏插件隔离"]
            VAL["Validator\n静态三检 / 图与微步校验"]
            WS["WorldStore\n只读快照 / KBDelta 合并 / 心跳"]
            EB["EventBus\n发布订阅 / 三元组防抖"]
            SCH["PlanScheduler\nDAG 调度 / 微步续跑 / 重规划闭环"]
            CLK["ClockProvider\nMonotonicClock / SimClock"]
            STORE["SQLite 持久化 (storage.py)\n& 运行记录器 (recorder.py)"]
        end

        subgraph PLUGINS["五大插件槽位 (plugins/ · 通过 5 个 ABC 接入)"]
            P_TASK["TaskPlugin\n任务编译与目标评估"]
            P_PLAN["PlannerPlugin\n初始规划与增量重规划"]
            P_SKILL["SkillPlugin\n高级技能 → L0 微步展开"]
            P_MON["MonitorPlugin\n世界巡检与载荷包解析"]
            P_DRONE["DronePlugin\n无人机通信与坐标边界"]
        end
    end

    subgraph REMOTE["可选：独立规划器进程 (runtime: http)"]
        HTTP_P["远端 HTTP 规划服务\n(/schema, /plan, /replan)"]
    end

    subgraph EXEC["独立执行端进程 (simulators/ 或实机桥接 · 默认 :9200)"]
        SIM1["simple_multirotor_sim\n轻量运动学倍速仿真器"]
        SIM2["pybullet_multirotor_sim\nPyBullet 动力学 + RGB-D + 挂箱物理仿真"]
        REAL["真实无人机执行端\n(遵循 Wire Protocol v1.2 或自定义 DronePlugin)"]
    end

    UI <-->|"HTTP REST (Vite Proxy)"| REST
    RJSF -.->|"消费 config_json_schema"| REST
    WS_OUT -->|"4Hz 世界快照 / 图 / 事件"| MAP
    REST -->|"按需 JPEG / 内参"| CAM

    REST --> REG & VAL & WS & SCH & STORE
    WS & SCH & EB --> WS_OUT

    REG --> P_TASK & P_PLAN & P_SKILL & P_MON & P_DRONE
    SCH <--> P_TASK & P_PLAN & P_SKILL & P_MON & P_DRONE
    SCH <--> WS & EB & VAL & CLK & STORE
    P_PLAN -.->|"HttpPlannerProxy"| HTTP_P

    P_DRONE <-->|"UMP Wire Protocol v1.2 (HTTP 控制 + WS /ws/telemetry)"| EXEC
```

### 仓库核心目录与职责映射

| 目录路径 | 归属层级 | 核心职责 |
| :--- | :--- | :--- |
| `backend/src/ump/main.py` | 平台组装层 | FastAPI 生命周期、平台共享状态初始化、SQLite 恢复、默认机群接入与运行收尾 |
| `backend/src/ump/interfaces/` | 抽象契约层 | 定义 5 类插件的抽象基类（ABC）与 `L0_REQUIRED_SKILLS` 常量 |
| `backend/src/ump/core/models/` | 数据契约层 | Pydantic v2 核心不可变/强类型模型（几何、任务、知识库、执行图、事件） |
| `backend/src/ump/core/` | 微内核层 | 时钟、注册表、HTTP 规划器代理、校验器、图合并、WorldStore、EventBus、调度器、持久化与记录器 |
| `backend/src/ump/algorithms/` | 共享纯算法模块 | 前倾相机 FOV 几何投影、避障扫带生成与 A* 路径规划（供视觉搜索技能/规划器复用） |
| `backend/src/ump/api/` | Web 接口层 | `plugins_api.py`、`missions_api.py`、`events_api.py`、`ws_stream.py` 四个路由模块 |
| `plugins/` | 插件生态层 | 按 `drones/`、`tasks/`、`planners/`、`skills/`、`monitors/` 存放 11 个自包含内置插件 |
| `simulators/simple_multirotor_sim/` | 独立仿真器 A | 20Hz 运动学仿真与 5Hz 遥测服务，支持高倍速（如 5×）回归与闭环验证 |
| `simulators/pybullet_multirotor_sim/` | 独立仿真器 B | 基于 `gym-pybullet-drones` 的 48Hz 控制 / 240Hz 物理仿真，内置 RGB-D 相机、遮挡覆盖、吊挂切绳货箱与原生 3D GUI |
| `frontend/` | 前端地面站 | React + TypeScript 控制台，支持 Cesium 3D/2D 与 Canvas 2D 双引擎切换及 RJSF 动态表单 |
| `scripts/launch.py` & `launch.yaml` | 一键运维层 | 统一编排仿真器、后端、前端的端口清理、预设切换、前台/后台启停与健康探活 |

---

## 3. 后端微内核深度剖析

### 3.1 核心数据契约（`backend/src/ump/core/models/`）

内核全部数据结构基于 **Pydantic v2**，全局启用 `allow_inf_nan=False` 防止非法浮点值污染调度与几何计算。

| 模型文件 | 核心数据结构 | 关键字段与语义 |
| :--- | :--- | :--- |
| `geo.py` | `PointENU`、`GeoOrigin`、`FleetTransform`（别名 `MocapTransform`）、`FrameConfig`、`ExternalMap`、`GeoTransformer` | 描述 ENU 点位（`yaw` 自动归一化至 $[-\pi, \pi]$）、室内/室外坐标系配置、围栏/静态禁飞区/限高、外部地图障碍物与双边界坐标转换 |
| `mission.py` | `SpatialTaskItem`、`MissionIR` | 任务中间表示：`items` 支持 `point` / `corridor` / `area` / `depot` / `dynamic_target` 五类空间项，可携带 `priority (1..10)`、`required_payloads`、`dependencies` 及扩展 `metadata`（如 `required_skills`、`native_skill`、`skill_params`）；`is_continuous` 声明是否持续循环巡逻 |
| `world_kb.py` | `DroneState`、`DiscoveredTarget`、`PartialProgress`、`WorldKB`、`KBDelta` | `WorldKB` 为 `frozen=True` 只读世界状态，含机群遥测、已完成项、覆盖率、微步断点进度、发现目标、动态禁飞区及开放 `blackboard`；所有修改通过强类型 `KBDelta` 原子提交 |
| `plan_graph.py` | `PlanNode`、`PlanGraph`、`GraphPatch` | 并发有向执行图：`PlanNode` 支持 `SKILL` 与 `SYNC_BARRIER`，状态涵盖 `PENDING` / `READY` / `RUNNING` / `SUCCEEDED` / `FAILED` / `PREEMPTED` / `SKIPPED`，通过 `loop_target_node_id` 与 `repeat_in_loop` 支持循环任务链；`GraphPatch` 携带 `base_version` 实现乐观锁增量更新 |
| `event.py` | `SystemEvent`、`EventType` | 统一事件信封，含 12 种事件类型（`TARGET_DETECTED`、`TARGET_CONFIRMED`、`NEW_TASK_ITEM`、`LOW_BATTERY`、`DRONE_OFFLINE`、`MANUAL_TAKEOVER`、`NODE_SUCCEEDED`、`NODE_FAILED`、`OPERATOR_INJECT`、`EMERGENCY_STOP`、`PATCH_REJECTED`、`GOAL_ACHIEVED`），带 `severity`、`trigger_replan` 与 `dedup_key` |

### 3.2 统一坐标系与刚体对齐（`geo.py`）

UMP 通过 `FrameConfig` + `GeoTransformer` 将外部世界坐标与内部规划坐标彻底解耦：

* **任务 ENU（内核唯一基准）**：所有 `MissionIR`、`WorldKB`、`PlanGraph` 与障碍物几何均处于任务 ENU。
* **外部地图导入（`parse_external_map`）**：支持 UMP Map JSON 与 GeoJSON `FeatureCollection`；室外 GeoJSON 默认按 WGS-84 经纬度通过 PROJ `topocentric` 管道投影至 `geo_origin` 下的任务 ENU，声明 `crs: "ENU"` 则直接按米制 ENU 解析。
* **执行端刚体对齐（`FleetTransform`）**：当室内动捕/仿真机群原点与场地地图原点存在平移或航向偏差（`offset_x/y/z`, `yaw_offset`），或室外执行端使用不同大地原点（`wire_geo_origin`）时，**坐标双向换算完全收敛在 `DronePlugin` 内部**：
  * 上行遥测 / 观测包 / 覆盖点 / 返航原点：执行端 Wire ENU $\rightarrow$ 任务 ENU；
  * 下行指令参数（支持递归转换嵌套坐标对象、二维多边形与高度）：任务 ENU $\rightarrow$ 执行端 Wire ENU。
* 适配器还可通过 `update_frame(frame)` 实现免断连原地重对齐，通过 `state_in_frame(frame)` 为不同候选场地提供预检投影。

### 3.3 统一抽象时钟（`clock.py`）

| 实现类 | 适用场景 | 核心机制 |
| :--- | :--- | :--- |
| `MonotonicClock` | 实机运行（`UMP_CLOCK_MODE=realtime`） | 封装单调时钟，时间缩放恒为 `1.0` |
| `SimClock` | 仿真运行（`UMP_CLOCK_MODE=sim`，默认） | 由外部仿真遥测帧中的 `(sim_time, time_scale)` 驱动；跨进程模式下启用 `extrapolate=True`，在两帧遥测间隙按 `time_scale` 平滑外推逻辑时间，并保证单调不回退 |

所有逻辑延时等待统一调用 `await clock.sleep(logical_sec)`，内部按当前 `time_scale` 换算实际休眠时长，使 5× 仿真下 `HOVER`、心跳超时与事件防抖保持与 1× 完全等价的逻辑语义。

### 3.4 静态预检与运行期安全校验（`validator.py` & `plan_updates.py`）

`Validator` 承担任务发射前与执行图生效前的**双道防线**：

1. **任务静态三检（`validate_mission`）**：
   * **空间几何校验**：检查任务项坐标有限性、多边形合法性、全部顶点是否位于 `geofence_polygon` 内、高度是否在 `[min_alt, max_alt]` 内、是否侵入静态/动态禁飞区；同时校验执行端通过 `operating_limits()` 上报的物理围栏（越界返回 `OUTSIDE_OPERATING_GEOFENCE`）及机群起飞前水平位置。
   * **能力与载荷匹配**：检查每项任务所需的 `required_payloads` 与 `required_skills` 是否至少有一架就绪无人机满足（支持原生动作与经 `SkillPlugin` 降级到 L0 的复合技能），生成 `skill_mapping[drone_id][skill_name]`。
   * **机群就绪校验**：参与无人机均须在线且处于 `mission_ready`（`active_cmd_id is None` 且为 `IDLE` 或经人工恢复待命 `manual_standby=True` 的 `HOVERING`）。
2. **执行图动态校验（`validate_graph` & `prepare_execution`）**：
   * **拓扑与防死锁校验**：使用 `TopologicalSorter` 验证非循环依赖边无环；强制检查**同机严格全序**（同一架无人机在任意时刻不可出现两个可并发执行的非终态节点）；校验 `loop_target_node_id` 合法性。
   * **节点载荷与路径边界校验**：校验每个节点对应无人机具备所需技能与载荷；对技能降级展开后的全部 L0 微步坐标与连线再次进行围栏、限高与禁飞区检查，杜绝规划器生成穿禁飞区或越界航点。

### 3.5 世界知识库、事件总线与状态持久化

* **`WorldStore`（`world_store.py`）**：
  * 持有平台单一事实来源（`WorldKB`），内部用 `asyncio.Lock` 串行化写入。
  * 对外通过 `await snapshot()` 返回深拷贝冻结快照，确保规划器与监控器读取过程无竞态、不可篡改。
  * 提供 `update_telemetry()`（维护遥测与 `active_cmd_id` 归属）、`apply_delta(KBDelta)`（原子合并目标 upsert/确认、任务项完成、覆盖率、微步进度、进度重置、动态禁飞区和 `blackboard_patch`）及 `check_heartbeats()`（逻辑时间超过 `3.0s` 未收遥测即标为 `OFFLINE` 并生成 `DRONE_OFFLINE` 事件）。
* **`EventBus`（`event_bus.py`）**：
  * 基于 `asyncio.Queue` 的轻量广播总线，支持 `with event_bus.subscribe() as queue` 订阅。
  * 按 `(source, event_type, dedup_key)` 进行逻辑时间 `1.0s` 窗口防抖，防止高频传感器或周期巡检引发重规划风暴。
* **SQLite 持久化与运行记录（`storage.py` & `recorder.py`）**：
  * `storage.py` 默认落盘至 `experiments/platform_state.db`（可通过 `UMP_DB_PATH=:memory:` 关闭持久化），维护 3 张表：外部地图库（含当前激活地图与对齐配置）、机群连接档案、历史任务运行摘要；后端重启后自动恢复活动地图并按档案重连机群。
  * `recorder.py` 在 `experiments/<run_id>/` 下记录每次运行的配置快照、事件流、轨迹、规划/重规划耗时与校验结果，用于离线排查与复盘。

### 3.6 DAG 调度引擎与动态重规划闭环（`scheduler.py`）

`PlanScheduler` 是整个平台的运行时中枢，每个任务运行对应一个一次性 `PlanScheduler` 实例，生命周期状态机为：

```
IDLE ──▶ PRECHECK ──▶ PLANNING ──▶ EXECUTING ◀──▶ REPLANNING ──▶ COMPLETED / ABORTED
```

其核心工程机制包括：

1. **原生优先 + 微步降级 + 断点续跑**：
   * 节点就绪后，若执行端 `capabilities` 包含 `node.skill_name`，直接作为原生指令下发；否则通过 `PluginRegistry.get_skill()` 调用 `SkillPlugin.compile_fallback(params, drone_state, resume_from)` 展开为有序 L0 微步列表。
   * 每完成一个微步，调度器调用 `SkillPlugin.build_progress_delta()` 生成 `KBDelta` 原子写入 `WorldStore`（记录 `PartialProgress`）。若该节点被动态事件抢占取消，后续重规划重新编排该任务项时会自动读取 `PartialProgress`，跳过已完成航段实现**无损续扫**。
2. **乐观锁 `GraphPatch` 合并与同步刹停确认**：
   * 当 `EventBus` 收到 `trigger_replan=True` 的事件（如 `TARGET_DETECTED`、`NEW_TASK_ITEM`、`LOW_BATTERY`、`DRONE_OFFLINE`）时，调度器冻结快照并调用 `planner.replan()`。
   * 返回的 `GraphPatch` 必须携带 `base_version == active_graph.version`；若并发期间图版本已变，调度器丢弃过期补丁并基于最新快照重算（最多重试 `MAX_PATCH_RETRIES = 2` 次）。
   * 若补丁通过 `Validator` 校验且包含 `cancel_drone_ids`，调度器先向对应无人机并发调用 `cancel_skill()`，**严格等待执行端确认速度归零并进入 `HOVERING`/`IDLE`（同步刹停）**后，才原子提交新图并派发接管节点，避免旧动作与新指令互相踩踏。
3. **算法隔离与急停兜底**：
   * `plan()` 与 `replan()` 均为同步 CPU 算法，调度器通过线程隔离执行并施加 `5.0s` 超时保护（`ALGORITHM_TIMEOUT`）。一旦超时或抛异常，捕获并记录告警；按策略（默认 `abort`，可配 `reject`）决定令在空机群立即切入 `HOVER` 终止任务，或拒绝该次补丁继续执行原图。
4. **周期巡检与目标达成**：
   * 调度器以 `tick_interval`（默认 `0.2s` 逻辑时间）驱动心跳检查、各 `MonitorPlugin.on_world_tick()` 轮询、目标完成评估（`TaskPlugin.evaluate_goal()`）以及循环任务链的 `loop_target_node_id` 重置推进。

#### 核心执行与事件重规划闭环时序

```mermaid
sequenceDiagram
    autonumber
    participant Client as 前端 / API 调用方
    participant API as FastAPI (missions_api)
    participant Task as TaskPlugin
    participant Val as Validator
    participant Sch as PlanScheduler
    participant Plan as PlannerPlugin
    participant Store as WorldStore & EventBus
    participant Mon as MonitorPlugin
    participant Drone as DronePlugin (适配器)

    Client->>API: POST /api/missions/start
    API->>Task: compile_task(config, frame, drone_ids, items)
    Task-->>API: MissionIR
    API->>Val: validate_mission(mission, kb)
    Val-->>API: ValidationResult (ok=True)
    API-->>Client: 202 Accepted {run_id}

    API->>Sch: run(mission, planner, config)
    Sch->>Plan: plan(mission, kb_snapshot, config) [超时 5s 隔离]
    Plan-->>Sch: PlanGraph (v1)
    Sch->>Val: validate_graph(graph, frame, kb)
    Val-->>Sch: ValidationResult (ok=True)

    loop DAG 并发推进
        Sch->>Val: prepare_execution(ready_node, frame, kb)
        Sch->>Drone: execute_skill(cmd_id, skill, params, progress_cb)
        Drone-->>Store: 持续写入遥测 (DroneState) & 载荷包
        Drone->>Sch: on_payload_packet(drone_id, packet)
        Sch->>Mon: on_payload_packet / on_world_tick(kb_snapshot, cfg)
        Mon-->>Sch: (KBDelta, [SystemEvent(trigger_replan=True)])
        Sch->>Store: apply_delta(KBDelta) & publish(SystemEvent)
    end

    Note over Sch,Plan: 收到触发重规划的事件（如 TARGET_DETECTED / NEW_TASK_ITEM / LOW_BATTERY）
    Sch->>Plan: replan(mission, kb_snapshot, event, active_graph, config)
    Plan-->>Sch: GraphPatch (base_version=v1, cancel_drone_ids, upsert_nodes)
    Sch->>Val: validate_graph(candidate_graph_v2)
    alt 校验通过且需抢占当前动作
        Sch->>Drone: cancel_skill(active_cmd_id)
        Drone-->>Sch: True (已确认刹停进入 HOVERING/IDLE)
        Sch->>Sch: 原子切换至 PlanGraph (v2) 并派发新节点
    else 版本过期
        Sch->>Sch: 丢弃旧补丁，基于最新快照重试 (≤2 次)
    end
```

---

## 4. 插件架构机制概览

微内核不承载任何具体业务场景、规划算法、传感器协议或飞控 SDK，全部扩展能力通过 **5 类正交插件槽位** 注入：

```mermaid
flowchart LR
    T["TaskPlugin\n编译 MissionIR\n评估任务完成度"] -->|"MissionIR"| P["PlannerPlugin\n初始规划 PlanGraph\n事件重规划 GraphPatch"]
    P -->|"PlanNode (技能名+参数)"| S["SkillPlugin\n高级技能 → L0 微步\n断点续跑与进度 Delta"]
    S -->|"L0 / 原生指令"| D["DronePlugin\n网络/SDK 通信\n坐标双向转换 & 同步刹停"]
    D -->|"遥测 DroneState 与载荷包 payload_packet"| M["MonitorPlugin\n视觉/覆盖/低电/落箱解析\n生成 KBDelta + SystemEvent"]
    M -->|"SystemEvent (trigger_replan)"| P
    M -->|"KBDelta (目标/覆盖/黑板)"| T
```

* **声明式清单发现**：每个插件位于 `plugins/<category>/<plugin_id>/`，包含 `plugin.yaml` 与入口 Python 模块。后端启动时由 `PluginRegistry.scan(plugins_dir, strict=False)` 自动递归加载；每个插件目录被分配基于路径哈希的独立虚拟包名（`_ump_plugin_<hash>`），既避免不同插件都叫 `plugin.py` 时的命名冲突，又支持插件目录内部的相对导入（保持**插件自包含原则**）。
* **坏插件隔离与健康可观测**：单个插件清单语法错误、依赖缺失或加载异常不会导致平台崩溃，错误被记录在 `registry.load_errors` 中并通过 `GET /api/healthz` 暴露（状态降级为 `degraded`）。
* **任务与规划器兼容绑定**：规划器可在 `plugin.yaml` 中声明 `supported_tasks` 与 `supported_modes`；`GET /api/plugins?task_id=...&mode=...` 自动筛选兼容规划器，避免不匹配的组合被误发射。
* **跨语言/进程外扩展（`runtime: http`）**：`planner` 类别额外支持 `runtime: http` 与 `endpoint`，由内核 `HttpPlannerProxy` 代理 `/schema`、`/plan`、`/replan`，允许用 C++、ROS2、MATLAB 或独立 GPU 容器提供规划算法。

> 完整的 5 类 ABC 签名、清单规范、全部 11 个内置插件结构化卡片与新增插件指南，请阅读 **[docs/PLUGINS.md](./PLUGINS.md)**。

---

## 5. 独立仿真器与通信协议

### 5.1 双独立仿真器架构对比

仓库在 `simulators/` 下内置两套完全独立、均实现 **UMP Drone Wire Protocol v1.2** 的仿真器，可根据研发阶段无缝切换：

| 对比维度 | 轻量级运动学仿真器 (`simulators/simple_multirotor_sim`) | PyBullet 物理与视觉仿真器 (`simulators/pybullet_multirotor_sim`) |
| :--- | :--- | :--- |
| **启动命令** | `python -m sim_server --port 9200 --time-scale 5.0` | `python -m pybullet_sim --port 9200 [--gui] [--scene ...]` |
| **物理与控制步频** | 20 Hz 运动学积分 + 5 Hz 遥测 | 240 Hz PyBullet 物理步进 / 48 Hz 四旋翼四电机控制（基于 `gym-pybullet-drones`，支持 `cf2x` / `cf2p` 机型） |
| **时间加速** | 原生支持任意 `--time-scale`（常用 `5.0`） | 固定 `1.0×` 实时物理步进（`sim_time = tick / 48`） |
| **原生动作支持** | 5 个 L0 原语 + `DROP_PAYLOAD`（配置 `cargo_dropper` 载荷后） | 5 个 L0 原语 + `DROP_PAYLOAD`（真实吊挂绳索切绳 + 货箱自由落体物理触地检测） |
| **视觉与场景能力** | 无相机，适合逻辑/调度/多机协同快速回归 | 真实前倾 RGB-D 渲染（默认 `160×120`、`45°` 下倾）、按需高帧率预览（默认上限 `10 Hz`）、真实深度遮挡投影与地面覆盖点、障碍物/红球/琥珀色投放区识别、`GET /world/export_map` 场景导出 |
| **载荷与初位管理** | 启动参数 `--drones` / `--initial-positions` / `--geofence-bounds` / `--max-altitude` + 调试配置接口 | 启动参数 `--drones` / `--drone-payloads` / `--scene`（如 40×40m 9 障碍 2 投放区场景）+ 调试配置接口；**平台侧只读发现，不在连接时覆写载荷或初位** |
| **核心模块结构** | `flight.py`（运动状态机与 200 条指令缓存）、`service.py`（HTTP/WS 服务）、`__main__.py`（CLI） | `scene.py`（场景与导图）、`flight.py`（Aviary 机群与轨迹控制）、`cargo.py`（吊挂绳索与落箱检测）、`camera.py`（RGB-D 渲染与视觉/覆盖包）、`gui.py`（3D 跟随视角与手动卸货）、`service.py`（线程安全快照与按需 JPEG 编码）、`wire.py` |

### 5.2 UMP Drone Wire Protocol v1.2（平台 ↔ 执行端）

任何遵循以下协议的仿真器或实机桥接服务，均可直接通过内置 `sim_drone_adapter` 零代码接入平台：

| 方向 / 端点 | 方法与语义 |
| :--- | :--- |
| `GET /drones` | 返回执行端当前托管的全部无人机状态列表（含实时位姿、返航原点 `home_pose`、电量、`capabilities`、`payloads` 与 `active_cmd_id`） |
| `POST /drones/{drone_id}/skill/execute` | 请求 `{cmd_id, skill_name, params}`。**强幂等、非阻塞启动**：若 `cmd_id` 已在运行或位于最近 200 条终态缓存中，直接返回现存状态不重复执行；新指令立即返回 `{cmd_id, status, result}` |
| `POST /drones/{drone_id}/skill/cancel` | 请求 `{cmd_id}`。**同步刹停确认**：执行端须先将速度归零并切入 `HOVERING`（空中）或 `IDLE`（地面）、将 `cmd_id` 记为 `PREEMPTED` 后，再返回 `200 OK {cancelled, drone_status}` |
| `GET /drones/{drone_id}/skills/{cmd_id}` | 终态对账接口：查询活动指令或最近 200 条终态缓存，返回 `{cmd_id, status, progress, result, error}`（未找到返回 404）；WS 断流重连或超时由适配器主动调用对账 |
| `POST /drones/{drone_id}/emergency_stop` | 请求 `{mode: "HOVER" \| "RTL"}`，最高优先级立即覆盖当前一切动作 |
| `WS /ws/telemetry` | 持续推送 `{sim_time, time_scale, drones: [...], skill_events: [...], payload_packets?: [...]}`；其中 `payload_packets` 承载 `vision_detection`、`camera_coverage`、`cargo_dropped` 等载荷观测包 |
| **可选视觉与地图扩展** | `GET /world/export_map`（导出静态地图 JSON）、`GET /drones/{drone_id}/camera/{rgb\|depth\|info}`（按需取 JPEG 帧与相机内参） |
| **仿真器调试专用接口** | `POST /drones/{drone_id}/configure` 与 `POST /drones/configure`（供独立调试/测试脚本重配仿真初位、载荷或电量，平台正常连接路径不调用） |

### 5.3 平台对外接口（前端/外部系统 ↔ 后端）

#### REST API（前缀 `/api`）

| 归属模块 | 路由 | 核心用途 |
| :--- | :--- | :--- |
| `plugins_api.py` | `GET /api/plugins` | 按类别返回已加载插件清单与 `config_json_schema`，支持 `?task_id=&mode=` 筛选 |
| `plugins_api.py` | `GET /api/healthz` | 健康探针：时钟模式、在线/总机数、当前 `active_run_id`、已加载插件数与 `plugin_errors` |
| `plugins_api.py` | `GET /api/drones`、`POST /api/drones/connect`、`POST /api/drones/{drone_id}/recover` | 机群心跳状态查询、按插件 Schema 动态连接/替换机群、任务结束后单机恢复待命（`standby`）或返航（`RTL`） |
| `plugins_api.py` | `GET /api/drones/{drone_id}/camera/{info\|rgb\|depth}` | 代理读取无人机相机内参与实时 JPEG 图像 |
| `plugins_api.py` | `GET /api/maps`、`GET /api/maps/active`、`POST /api/maps/import`、`POST /api/maps/import_from_sim`、`POST /api/maps/{map_id}/activate` | 外部场地地图管理、一键从仿真器导入地图、切换活动地图与机群刚体对齐 |
| `missions_api.py` | `POST /api/missions/validate`、`POST /api/missions/start` | 任务编译与静态三检预检；通过后异步启动调度器并返回 `202 {run_id}` |
| `missions_api.py` | `GET /api/missions/{run_id}`、`POST /api/missions/{run_id}/stop` | 查询活动运行状态（或 SQLite 历史运行摘要）；提交全局急停（`HOVER` / `RTL`） |
| `events_api.py` | `POST /api/missions/{run_id}/inject_event` | 运行期动态注入事件（人工目标 `TARGET_DETECTED`、动态普通/抢占插单 `NEW_TASK_ITEM` 等） |

#### 实时推流（`ws_stream.py`）

* **端点**：`WS /ws/missions/{run_id}`
* **统一帧结构**：`{"type": "world_snapshot" | "plan_snapshot" | "event" | "log", "timestamp": float, "data": ...}`
  * `world_snapshot`：约 `4 Hz` 推送 `WorldKB` 快照（含机群位姿、发现目标、覆盖率、视野轮廓、投送记录等）；
  * `plan_snapshot`：仅在首次连接或调度器 `graph_version` 递增时按需推送，附带展开后的 `waypoints[node_id]`，减少带宽开销；
  * `event` / `log`：事件总线触发或调度状态迁移时实时推送。

### 5.4 一键启停与运行环境配置

系统提供基于声明式配置 `launch.yaml` 的统一启停工具 `./scripts/launch.py`，可一键拉起或独立重启任意模块：

```bash
# 按 launch.yaml 默认配置前台启动（仿真器 + 后端 + 前端）
./scripts/launch.py

# 常用临时覆盖（不改 launch.yaml）
./scripts/launch.py --sim simple                      # 切换 5x 轻量运动学仿真器
./scripts/launch.py --preset search                   # 切换 PyBullet 48x48m 默认搜索场景
./scripts/launch.py --preset cargo_delivery           # 切换 PyBullet 40x40m 搜投双机场景
./scripts/launch.py --only backend                    # 仅重启后端服务
./scripts/launch.py --stop all                        # 停止所有服务端口
./scripts/launch.py --bg                              # 后台启动（日志落盘至 experiments/launch_logs/）
```

#### 关键后端环境变量

| 环境变量 | 默认值 | 说明 |
| :--- | :--- | :--- |
| `UMP_CLOCK_MODE` | `sim` | 时钟模式：`sim`（外推仿真时钟）或 `realtime`（实机单调时钟） |
| `UMP_AUTO_CONNECT_SIM` | `1` | 启动时是否自动按 SQLite 档案或默认配置接入机群（设为 `0` 关闭） |
| `UMP_SIM_BASE_URL` | `http://127.0.0.1:9200` | 适配器配置未填 `base_url` 时的默认执行端地址 |
| `UMP_DEFAULT_DRONES` | `uav_1,uav_2` | SQLite 机群档案为空时的默认连接机号（逗号分隔） |
| `UMP_SIM_PLUGIN_ID` | `sim_drone_adapter` | 自动连接使用的无人机适配器插件 ID |
| `UMP_PLUGINS_DIR` | `<repo>/plugins` | 插件扫描根目录 |
| `UMP_EXPERIMENTS_DIR` | `<repo>/experiments` | 运行日志与默认数据库存放目录 |
| `UMP_DB_PATH` | `<UMP_EXPERIMENTS_DIR>/platform_state.db` | SQLite 路径，设为 `:memory:` 可每次干净启动 |
| `UMP_MAPS_DIR` | 未设置 | 可选：启动时自动扫描导入的 `.json` / `.geojson` 地图目录 |

---

## 6. 前端控制台与平台的交互边界（简要）

前端（`frontend/`，React + TypeScript + Vite）完全作为平台的纯展示与操作客户端运行，与后端保持严格的数据驱动解耦：

* **零业务插件硬编码**：所有任务参数、规划器超参、监控器参数及无人机适配器连接表单，均直接消费 `GET /api/plugins` 返回的 `config_json_schema`，由 `SchemaForm`（`@rjsf/core`）自动生成中文表单与校验。
* **双地图引擎抽象（`frontend/src/map/`）**：通过统一的 `IMapEngine` 接口与 `MapEngineRegistry` 在 **Cesium 3D/2D** 与 **Flat Canvas ENU** 两种渲染引擎间无缝切换，两者消费同一份只读 `MapSceneSnapshot`。
* **页面刷新与运行态恢复**：页面加载时先探查 `GET /api/healthz`；若后端存在活动运行（`active_run_id`），自动拉取运行状态与执行图并重连 `WS /ws/missions/{run_id}` 恢复实时监控视图。
* **交互闭环**：支持非模态 3 步任务编排抽屉、地图标绘、预检问题精准定位、发射确认、运行期右键动态注入目标/插单、任务本地预设导入导出以及实时 RGB/深度相机预览。

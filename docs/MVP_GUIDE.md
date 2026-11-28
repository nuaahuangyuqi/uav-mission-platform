# 实验室无人机任务规划平台 — MVP 开发实施指南

> **文档版本：** v1.2（零歧义定稿版）  
> **目标周期：** 2 周（约 12–14 个工作日）  
> **核心目标：** 在纯仿真环境下，彻底解耦**独立仿真器**与**平台微内核**，跑通“任务配置 → 初始规划与双侧安全校验 → 宏观动作分发与进度留存 → 发现目标/低电事件 → 同步刹停抢占重调度”完整闭环，并沉淀通用多旋翼合规测试套件  
> **架构依据：** [开发级工程设计文档（EDD v1.2）](./ENGINEERING_DESIGN.md)

---

## 1. MVP 范围裁剪红线

| 维度 | MVP 必须实现（In-Scope） | 明确推迟至 V1.1+（Out-of-Scope） |
| :--- | :--- | :--- |
| **微内核** | `ClockProvider`（支持 1x 与倍速仿真）、5 类插件自动加载器、`GeoTransformer`、`WorldKB` + 强类型 `KBDelta`、输入/输出双侧 `Validator`、`PlanGraph`（全序校验、上游失败传播、乐观锁 `GraphPatch`、微步降级与进度回写）、JSONL/CSV 录包 | 复杂 `loop` 持续巡逻策略、远程 HTTP 跨机器算法代理、多用户权限 |
| **多旋翼与仿真** | ① **独立仿真服务** `simulators/simple_multirotor_sim`（独立进程，支持倍速时钟与 `GET /skills/{cmd_id}` 终态对账）；② 平台内纯通信适配器 `plugins/drones/sim_drone_adapter`；③ 通用多旋翼适配器合规测试套件（含幂等、同步刹停与丢包对账测试） | PX4 MAVSDK 适配器、大疆 M300/M350 PSDK 机载代理与适配器 |
| **Web 前端** | 单页控制台：RJSF 动态插件表单 + 2D 视口（飞机/目标/航点/围栏）+ 启动/全局急停 + 地图右键“模拟发现目标” + 节点/事件状态栏 | 3D 视口、拖拽式 DAG 图形编辑器、历史日志倍速回放播放器 |

---

## 2. MVP 最小组件与插件清单

### 2.1 外部独立进程（与平台完全解耦）
* **`simulators/simple_multirotor_sim`：** 独立 Python FastAPI/WebSocket 服务（默认 `127.0.0.1:9200`）。实现 20Hz 运动学步进、倍速时钟（`--time-scale 1.0 | 5.0`）、模拟耗电、L0 基础原语（含 `TAKEOFF` 幂等语义）、同步刹停取消与 `cmd_id` 终态持久化缓存。

### 2.2 平台内 6 个最小验证插件（`plugins/`）
1. **`plugins/drones/sim_drone_adapter`（DronePlugin）：** 纯通信适配器，通过 `httpx` / `websockets` 对接外部仿真服务，实现断线重连后自动调用 `GET /skills/{cmd_id}` 终态对账。
2. **`plugins/tasks/search_and_inspect`（TaskPlugin）：** 支持标绘 1 个搜索多边形区域 + 若干离散巡检点，编译为标准 `MissionIR`。
3. **`plugins/planners/greedy_event_planner`（PlannerPlugin）：**
   * `plan()`：均分区域和点，生成满足同机全序约束的 `[TAKEOFF → PATROL_AREA / INSPECT_POINT → RTL]` 图；
   * `replan()`：收到 `TARGET_DETECTED` 后选最近无人机生成携带 `base_version` 的 `GraphPatch` 抢占其当前动作，插入 `INSPECT_POINT(target)`；重排区域扫描时读取 `WorldKB.partial_progress` 从断点续扫。
4. **`plugins/skills/patrol_area`（SkillPlugin）：** 按行间距编译为弓字形 `GOTO` 序列，实现 `resume_from` 断点续飞与 `build_progress_delta()` 覆盖率回写。
5. **`plugins/skills/inspect_point`（SkillPlugin）：** 通用降级编译为 `GOTO` + `HOVER(hover_sec)`。
6. **`plugins/monitors/virtual_target_and_battery`（MonitorPlugin）：** 返回强类型 `KBDelta`（写入发现目标）与 `TARGET_DETECTED` / `LOW_BATTERY` 事件。

---

## 3. 分阶段开发实施路线与验收清单

### 阶段 M1：微内核数据契约、时钟与图调度引擎（第 1–4 天）

> **交付目标：** 完成微内核核心模型、双侧校验器、5 类插件抽象基类与 `PlanGraph` 调度引擎，并通过纯内存单元测试验证所有异常与并发边界。

#### 任务清单
- [ ] 初始化 Monorepo 目录结构与 `backend/pyproject.toml`（核心依赖：`fastapi`, `uvicorn`, `pydantic>=2.0`, `pyyaml`, `pyproj`, `shapely`, `httpx`, `websockets`, `pytest`, `pytest-asyncio`）。
- [ ] 实现 `ump/core/clock.py`（`MonotonicClock` 与 `SimClock`）及 `ump/core/models/` 全部 5 个 Pydantic 模型（含 `PointENU` 有限数校验、`yaw` 归一化与强类型 `KBDelta`）。
- [ ] 编写 `GeoTransformer` 单元测试：验证 `ENU ↔ WGS-84` 往返误差 `< 1cm`，室内 `MocapTransform` 旋转平移可逆。
- [ ] 实现 `ump/interfaces/` 5 个插件抽象基类与 `core/registry.py`（自动扫描 `plugin.yaml`）。
- [ ] 实现 `core/validator.py`：同时覆盖**输入侧静态三检**与**输出侧二次校验**（拦截越界航点、`NaN` 及同机无依赖并发节点）。
- [ ] 实现 `core/world_store.py`（`KBDelta` 原子合并）、`core/event_bus.py`（基于 `ClockProvider` 的 1 秒防抖）及 `core/recorder.py`。
- [ ] 实现 `core/scheduler.py`：覆盖 `depends_on` 推进、上游 `FAILED` 级联 `SKIPPED` 传播、`GraphPatch` 乐观锁版本比对、微步降级与 `partial_progress` 回写、`cmd_id` 防竞态校验。

#### 验收标准
- [ ] 核心单元测试 100% 通过，明确覆盖：过期 `GraphPatch` 被丢弃重算、同机非法并发图被 `Validator` 拦截、上游节点失败触发下游 `SKIPPED` 且无死锁。

---

### 阶段 M2：独立仿真器 + 仿真器适配器解耦闭环（第 5–8 天）

> **交付目标：** 分别在两个终端启动**独立仿真器**与**平台微内核**，跨进程跑通双机搜救、中途抢占、断点续扫与倍速仿真闭环。

#### 任务清单
- [ ] 在 `simulators/simple_multirotor_sim/` 开发独立多旋翼仿真服务：
  * 实现 20Hz 运动学步进、模拟耗电与 `--time-scale` 倍速时钟推送；
  * 实现 **UMP Drone Wire Protocol v1.2**：`cmd_id` 幂等执行、同步刹停 `cancel`、`GET /skills/{cmd_id}` 终态缓存及 `WS /ws/telemetry`；
  * 实现 `TAKEOFF` 幂等语义（已在目标高度直接返回 `SUCCEEDED`）。
- [ ] 在 `plugins/drones/sim_drone_adapter/` 实现纯通信适配器（严禁 `import` 仿真器代码），实现 WS 断线重连后的 `GET /skills/{cmd_id}` 终态对账。
- [ ] 编写其余 5 个示例插件并运行端到端集成测试 `backend/tests/test_e2e_decoupled_sim.py`（同时测试 1x 与 5x 倍速）。

#### 验收标准
- [ ] 平台与仿真器完全分进程运行，强杀仿真器进程后平台在逻辑时间 `3.0s` 内触发 `DRONE_OFFLINE` 重调度。
- [ ] 模拟 WS 断线 1 秒期间动作恰好完成，重连后适配器通过 `GET /skills/{cmd_id}` 自动对账推进调度器，无卡死。
- [ ] 受抢占无人机在确认目标后，若继续原区域扫描能从 `partial_progress` 断点续扫，不重复扫描已完成航段。
- [ ] `experiments/` 生成结构完整的 `config_snapshot.json`、`events.jsonl` 与 `trajectories.csv`。

---

### 阶段 M3：FastAPI 服务端与极简 Web 控制台（第 9–12 天）

> **交付目标：** 打开浏览器即可选择插件、自动渲染表单、在地图上画区域点击运行，并能右键地图“注入发现目标”触发重调度。

#### 任务清单
- [ ] 实现 `ump/api/` 4 个接口模块（`/api/plugins`、`/api/drones`、`/api/missions/*`、`/ws/missions/{run_id}`）。
- [ ] 初始化 `frontend/`（Vite + React + TypeScript + `@rjsf/core`）。
- [ ] 实现 `SchemaForm.tsx` 动态表单、`MapViewport.tsx`（室内米制 Canvas / 室外底图切换）与右侧 `PlanGraph` / 事件时间线状态栏。
- [ ] 集成启动前预检提示、全局一键 `HOVER/RTL` 急停与地图右键“模拟发现目标”事件注入。

#### 验收标准
- [ ] 浏览器完成一次端到端双机仿真运行，右键注入目标后最近飞机立即刹停改道。
- [ ] **插件解耦验收：** 新增一个带自定义超参的空壳 `PlannerPlugin` 目录并重启后端，前端自动渲染新算法及参数表单，**前端零代码改动**。

---

### 阶段 M4：通用多旋翼适配器合规测试套件（第 13–14 天）

> **交付目标：** 沉淀一套自动化**通用多旋翼适配器合规测试套件（Adapter Compliance Test Suite）**，作为未来接入 PX4、大疆或任意多旋翼的唯一准入门禁。

#### 任务清单
- [ ] 编写 `backend/tests/test_drone_adapter_compliance.py`，针对任意 `DronePlugin` 实现自动验证 8 项硬性契约：
  1. `get_capabilities()` 必须包含全部 L0 必选原语（`TAKEOFF`, `GOTO`, `HOVER`, `RTL`, `LAND`）；
  2. `connect()` 与 `disconnect()` 幂等且无资源泄漏；
  3. `TAKEOFF` 幂等性：已在目标高度再次调用 `TAKEOFF` 直接返回 `SUCCEEDED`；
  4. 相同 `cmd_id` 重复下发幂等，不触发重复飞行；
  5. `GOTO` 执行期间正常回调 `progress_cb` 且到达误差在阈值内；
  6. `cancel_skill(cmd_id)` 同步等待至无人机进入 `HOVERING/IDLE` 后再返回 `True`，且耗时 `< 500ms`；
  7. 模拟 WS 断线后通过 `GET /skills/{cmd_id}` 终态对账恢复状态；
  8. `emergency_stop("HOVER")` 立即生效且过期 `cmd_id` 回执不污染新状态。
- [ ] 使用该套件验证 `sim_drone_adapter` 100% 通过，并编写 `plugins/drones/README.md` 说明未来适配 PX4 / 大疆的接入流程。

#### 验收标准
- [ ] `sim_drone_adapter` 通过全部 8 项合规测试，形成标准化真机适配器验收门禁。

---

## 4. 仓库初始化建议命令

```bash
mkdir -p uav-mission-platform/{docs,experiments,frontend/src/components}
mkdir -p uav-mission-platform/backend/{tests,src/ump/{core/models,interfaces,api}}
mkdir -p uav-mission-platform/plugins/{tasks,planners,skills,monitors,drones/sim_drone_adapter}
mkdir -p uav-mission-platform/simulators/simple_multirotor_sim/src/sim_server
```
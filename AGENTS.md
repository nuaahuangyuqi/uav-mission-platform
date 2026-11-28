# AGENTS.md — 实验室无人机任务规划平台（UMP）全局开发与协作宪章

本文件是本仓库所有 AI 编码代理（Codex）与架构审查代理（Reviewer/Orchestrator）的最高行动准则。执行任何开发、修改或测试任务前，必须完整遵守本规范。

---

## 1. 权威文档源与阶段边界

1. **架构与契约唯一权威源**：`docs/ENGINEERING_DESIGN.md`（EDD v1.2）
2. **分阶段范围与验收标准**：`docs/MVP_GUIDE.md`（MVP 指南 v1.2）
3. **跨阶段实时交接状态源**：`docs/HANDOFF.md`（**每次开工前必读，每次收工前必更**）
4. **审查官专属记忆账本**：`docs/ORCHESTRATOR_MEMORY.md`（仅供架构审查 Agent 维护，**Codex 严禁修改**）
5. **阶段受控原则**：
   * 全流程分为 `M1（微内核与调度引擎）` → `M2（独立仿真器与 6 个插件闭环）` → `M3（FastAPI 与 React 控制台）` → `M4（通用多旋翼合规测试套件）`。
   * **严格按当次 Prompt 指定的阶段范围实施**，保持变更局部化，严禁跨阶段抢跑未要求的模块，严禁擅自实现 `MVP_GUIDE.md` 第 1 节列为 Out-of-Scope 的特性。

---

## 2. 运行环境与工程构建规范（Conda & Tooling）

* **指定 Python 环境**：统一使用本机 Conda 环境 `ump`（Python 3.11+，环境路径：`/opt/homebrew/Caskroom/miniforge/base/envs/ump`）。
  * 在非交互式终端中运行命令时，优先直接调用环境内可执行文件（如 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest`、`/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python`）或使用 `conda run -n ump <cmd>`。
  * **严禁**新建 `.venv` / `venv`，**严禁**向 `base` 环境安装依赖，**严禁**在未说明理由的情况下引入文档清单之外的新第三方依赖。
* **离线友好的包构建配置**：
  * `backend/pyproject.toml` 与 `simulators/simple_multirotor_sim/pyproject.toml` 统一使用标准 `setuptools.build_meta` 作为构建后端，采用 `src/` 布局。
  * 在沙箱内执行可编辑安装时，统一使用离线模式：`pip install --no-build-isolation --no-deps -e <path>`。
* **前端环境（M3 阶段）**：使用系统 Node.js 与 `npm`，代码位于 `frontend/`。

---

## 3. 编码风格与可维护性要求（Coding Standards）

科研平台的核心诉求是**清晰、模块化、易理解、易二次修改**，而非过度复杂的工业级包装：

1. **极简直接（KISS & YAGNI）**：
   * 用最直观、扁平的控制流实现正确逻辑。
   * 禁止引入无实际需求的工厂类、依赖注入框架、元类魔法、过度泛型或深层类继承体系。
   * 优先使用普通函数与显式参数传递，最小化跨模块共享可变状态。
2. **模块职责单一与核心逻辑剥离**：
   * 每个模块只承担一项明确职责（参考 EDD 2.2 目录树），保持单向依赖，严禁循环导入（Circular Imports）。
   * 将核心纯逻辑（如坐标变换、静态/动态图校验、弓字形航线生成、增量合并）与 `asyncio` 协程编排/网络 I/O 解耦，便于直接单测与阅读。
3. **Pydantic v2 强类型契约**：
   * 全面使用 **Pydantic v2** 语法（`BaseModel`、`ConfigDict`、`Field`、`field_validator`、`model_validate`、`model_dump`、`model_copy`、`model_json_schema`）。
   * **严禁**使用 Pydantic v1 已废弃接口（如 `.dict()`、`.json()`、`.parse_obj()`、`@validator`）。
   * 所有公开函数、抽象基类实现与核心内部方法必须标注清晰的 Python Type Hints。
4. **可读性与关键中文注释**：
   * 模块、类、函数与变量命名需自解释，让阅读者无需逆向工程即可理解意图。
   * 在**非显而易见的设计机制处必须编写简明中文注释**（例如：`GraphPatch` 乐观锁版本不匹配丢弃重算、同机严格全序拓扑判据、`cancel_skill` 同步刹停确认语义、微步 `resume_from` 断点偏移计算、`SimClock` 倍速时间换算）。不要为直白语法写冗余注释。
5. **显式失败与克制防御**：
   * 禁止编写掩盖问题的宽泛 `try ... except Exception: pass` 或静默降级兜底。核心前置假设违反（如出现 `NaN/Inf`、越界坐标、非法并发图）时必须明确报错或返回结构化校验失败信息。
   * 唯一允许捕获通用异常并兜底的边界是 EDD 9.2 规定的算法隔离层（调用外部插件 `plan()` / `replan()` 抛错或超 `5.0s` 时，捕获异常、记录告警日志并令在空机群切入 `HOVER`）。
6. **最小必要测试与适度自验收（严禁过度验收）**：
   * 由 Codex 在收工前自行完成本阶段代码自检与必要测试验收，但**严格控制测试规模**：只针对 `docs/MVP_GUIDE.md` 验收清单列出的核心契约与关键边界编写精炼测试，禁止编写琐碎冗余单测、压力测试或额外 Lint/CI 脚本。
   * 测试跑通一次即可写入 `docs/HANDOFF.md` 收工，**禁止无改动反复重跑测试或做发散性探索检查**；单测优先用逻辑时钟/倍速模式，避免真实长 `sleep` 拖慢执行。

---

## 4. 架构解耦硬红线（Decoupling Redlines — 违反即验收不通过）

1. **【红线 1】微内核/插件与独立仿真器绝对物理隔离**
   * `backend/` 与 `plugins/` 下任何文件**严禁 `import` `simulators/` 下的任何模块或共享代码**；反之亦然。
   * `plugins/drones/sim_drone_adapter` 必须是 100% 纯网络通信适配器（仅通过 `httpx` 与 `websockets` 对接仿真服务）。
2. **【红线 2】微内核零业务/零具体插件耦合**
   * `backend/src/ump/core/` 与 `backend/src/ump/api/` **严禁直接 `import` `plugins/` 目录下的具体插件类**。
   * 所有插件只能通过 `core/registry.py` 扫描 `plugins/**/plugin.yaml` 动态加载，并仅通过 `ump/interfaces/` 中的 5 个抽象基类（ABC）交互。
3. **【红线 3】内部坐标系与单位绝对纯粹**
   * 内核模型（`MissionIR`, `WorldKB`, `PlanGraph`）以及 `Task`、`Planner`、`Skill`、`Monitor` 四类插件内部，**只允许使用局部右手笛卡尔坐标系 `ENU`**（单位：米；`z` 严格为相对原点地面高度 AGL；`yaw` 归一化至 $[-\pi, \pi]$ 弧度）。
   * 经纬度（`WGS-84`）、`MocapTransform` 刚体校正及底层飞控坐标转换，严格收敛在 `GeoTransformer`、前端地图输入转换层与 `DronePlugin` 内部，严禁跨层污染。
4. **【红线 4】统一抽象时钟（禁用硬编码真实时钟）**
   * 内核与插件中所有时间戳记录、任务耗时、心跳超时判据（逻辑时间 `3.0s`）、事件防抖窗口（逻辑时间 `1.0s`），**严禁直接调用 `time.time()`**，必须统一通过注入的 `ClockProvider`（`now()` / `time_scale()`）获取。
   * 涉及逻辑时长等待（如 `HOVER(duration)` 或仿真周期推进）时必须兼容 `time_scale` 倍速，确保 5x 倍速下行为等价且加速执行。
5. **【红线 5】WorldKB 只读快照与强类型 `KBDelta` 原子合并**
   * 传递给 `PlannerPlugin` 与 `MonitorPlugin` 的 `WorldKB` 必须是深拷贝/只读快照，插件严禁原地篡改 `kb`；一切知识库变更必须返回强类型 `KBDelta`，由 `WorldStore` 协程安全地原子合并。
6. **【红线 6】前端零插件硬编码**
   * 前端插件配置区必须完全依赖 `GET /api/plugins` 返回的 `config_json_schema`（基于 `@rjsf/core`）动态渲染，保证新增带超参的插件目录并重启后端后，**前端零代码改动即可使用**。

---

## 5. 跨模块零歧义接口锁定（消除文档简写歧义）

为确保 M1～M4 各模块一次对接成功，以下跨进程与前后端边界统一按此规范实现：

1. **UMP Drone Wire Protocol v1.2 路由与异步协作模型**
   * 统一采用 `docs/ENGINEERING_DESIGN.md` 第 7.2 节带 `{drone_id}` 的完整路径（`MVP_GUIDE.md` 中的 `GET /skills/{cmd_id}` 为简写，一律以完整路径为准）：
     * `GET /drones`：返回仿真器当前托管的所有无人机状态列表。
     * `POST /drones/{drone_id}/skill/execute`：请求体 `{ "cmd_id": str, "skill_name": str, "params": dict }`。
       * **幂等与非阻塞启动语义**：若 `cmd_id` 已存在（正在运行或已在最近 200 条终态缓存中），直接幂等返回当前记录，严禁重复触发动作；若是新指令，仿真器校验并启动后台运动状态机（若如 `TAKEOFF` 已满足 `z >= altitude - 0.3` 则直接置为 `SUCCEEDED`），立即返回 `{ "cmd_id": str, "status": "RUNNING" | "SUCCEEDED" | "FAILED", "result": dict }`。
       * **适配器等待语义**：`SimDroneAdapter.execute_skill(...)` 发起该 POST 后，在适配器协程内通过 `WS /ws/telemetry` 接收进度回调 `progress_cb(progress)` 与终态通知，直到该 `cmd_id` 进入终态后返回结果字典；若 WS 断线重连或等待超时，适配器主动调用下方 `GET /drones/{drone_id}/skills/{cmd_id}` 完成终态对账。
     * `POST /drones/{drone_id}/skill/cancel`：请求体 `{ "cmd_id": str }`。仿真器必须将飞机速度清零并切入 `HOVERING`（空中）或 `IDLE`（地面）、将该 `cmd_id` 终态记为 `PREEMPTED` 后，再同步返回 `200 OK` `{ "cancelled": bool, "drone_status": "HOVERING" | "IDLE" }`。
     * `GET /drones/{drone_id}/skills/{cmd_id}`：查询仿真器内存最近 200 条指令缓存，返回 `{ "cmd_id": str, "status": "RUNNING" | "SUCCEEDED" | "FAILED" | "PREEMPTED", "progress": float, "result": dict, "error": str | None }`（不存在返回 404）。
     * `POST /drones/{drone_id}/emergency_stop`：请求体 `{ "mode": "HOVER" | "RTL" }`，最高优先级立即覆盖当前动作。
     * `WS /ws/telemetry`：按遥测频率（默认 5Hz，随 `time_scale` 推进 `sim_time`）推送 JSON 帧：
       ```json
       {
         "sim_time": 12.35,
         "time_scale": 1.0,
         "drones": [
           {
             "drone_id": "uav_1",
             "status": "EXECUTING",
             "pose": {"x": 10.0, "y": 5.0, "z": 15.0, "yaw": 0.0},
             "battery_pct": 96.4,
             "active_cmd_id": "run1_000001",
             "cmd_progress": 0.45
           }
         ],
         "skill_events": [
           {
             "drone_id": "uav_1",
             "cmd_id": "run1_000001",
             "status": "SUCCEEDED",
             "progress": 1.0,
             "result": {}
           }
         ]
       }
       ```
2. **平台机群接入与 REST 路由归属**
   * `ump/api/` 保持 EDD 2.2 规定的 4 个路由模块（`plugins_api.py`, `missions_api.py`, `events_api.py`, `ws_stream.py`）；其中 `GET /api/drones`（及用于连接/注册机群实例的管理端点，如 `POST /api/drones/connect`）统一放入 `plugins_api.py`（或由 `main.py` 聚合挂载），并在后端启动时支持通过环境变量或配置文件自动连接默认仿真机群（默认 `uav_1`, `uav_2`），确保前端加载即可获取在线 `IDLE` 无人机列表。

---

## 6. 双视角文档交接要求（`docs/HANDOFF.md` 强制协议）

`docs/HANDOFF.md` 同时服务于两位读者：
* **面向下一阶段 Codex（研发续接视角）**：无需通读全部历史源码即可精准获知当前代码拓扑、核心类/函数精确签名、启动方式与待衔接入口。
* **面向架构审查/指挥 Agent（全局验收视角）**：一目了然掌握真实完成度、红线合规情况、测试实跑证据、设计取舍及潜在风险。

### 6.1 强制执行动作
1. **开工前（Entry Gate）**：开始任何任务前，先阅读 `docs/HANDOFF.md`，确认上一阶段已完成基线、已有公共工具及遗留注意事项，严禁重复造轮子或破坏已通过测试的契约。
2. **收工前（Exit Gate）**：完成代码与全部必跑测试后，**必须如实更新 `docs/HANDOFF.md`**（未更新交接文档视为本阶段任务未完成）。严禁虚报未实际执行的测试命令，任何失败、跳过或折中实现必须坦诚写明。

### 6.2 `docs/HANDOFF.md` 必须维护的标准结构
每次更新 `docs/HANDOFF.md` 时，保持精炼、结构化，必须包含以下 6 个板块：

1. **全局里程碑总览（Milestone Status）**：表格展示 `M1 / M2 / M3 / M4` 当前状态（`PENDING` / `IN_PROGRESS` / `DONE`）、完成时间与一句话结论。
2. **本阶段交付清单与架构落点（What Changed & Module Map）**：按模块列出新增/修改的核心文件、各自单一职责，以及关键跨模块数据流向。
3. **关键契约与运行入口快照（API & Interface Snapshot — 供后续 Codex 对接）**：列出后续阶段将直接调用的核心类/方法签名、环境变量、服务端/仿真器启动命令、默认端口等硬信息（只写接口契约，不贴大段实现代码）。
4. **解耦与红线合规自检（Redline Compliance Checklist — 供审查 Agent 核验）**：逐条核对第 4 节 6 条红线与 Pydantic v2 规范（如附上静态检查命令结果：是否零跨层 `import`、零 `time.time()` 调用）。
5. **实跑测试与客观验收记录（Verification Evidence — 供审查 Agent 核验）**：记录实际运行的具体命令、通过用例数量、耗时、已覆盖的边界场景，以及当前尚未覆盖的范围。
6. **实现决策说明与下一阶段衔接提示（Design Notes & Next-Stage Hooks）**：简要说明本阶段做出的非显而易见实现选择、如何修改核心参数，以及下一阶段可直接复用的钩子或注意事项。

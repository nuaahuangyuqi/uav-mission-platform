# UMP MVP 跨阶段开发与审查交接文档

## 1. 全局里程碑总览

| 阶段 | 名称 | 状态 | 完成日期（北京时间） | 最近验证结果 |
| :--- | :--- | :--- | :--- | :--- |
| M1 | 微内核数据契约、时钟与图调度引擎 | `DONE` | 2026-11-28 | 11 个纯内存用例通过，静态搜索零命中 |
| M2 | 独立仿真器、网络适配器与 6 插件 | `DONE` | 2026-11-28 | 4 个跨进程用例与 11 个 M1 回归用例通过 |
| M3 | FastAPI 服务与 Web 控制台 | `DONE` | 2026-11-28 | 18 个后端用例通过，前端构建与浏览器双机联调通过 |
| M4 | 通用多旋翼适配器合规测试套件 | `DONE` | 2026-11-28 | 8 项 5× 仿真门禁及全量 26 个后端用例通过 |
| M5 | 微内核完备化封版补强 | `DONE` | 2026-11-28 | 26 个原用例与 9 个 M5 用例全部通过 |
| M6 | 外部地图、机群初位与对齐、任务规则和规划器绑定 | `DONE` | 2026-11-29 | 35 个原用例与 4 个 M6 用例全部通过 |
| M7 | Cesium 航迹与任务控制台 | `DONE` | 2026-11-29 | 构建、静态扫描与无头 Chrome 的 5× 仿真联调通过 |
| M8 | PyBullet RGB-D 仿真、地图导出与视觉巡检 | `DONE` | 2026-11-29 | 39 项后端回归与 2 项 PyBullet 联调通过，macOS GUI 返回相机首帧 |
| M9 | FOV 避障搜索、真实覆盖与相机预览 | `DONE` | 2026-11-29 | 45 项后端测试通过，其中 3 项为 M9，前端构建及静态扫描通过 |
| M10 | PyBullet 四旋翼动力学与 GUI 优化 | `DONE` | 2026-11-29 | 45 项后端回归、3 项仿真专项及 macOS GUI 冒烟通过 |

## 2. 本阶段交付清单与架构落点

| 路径（相对仓库根目录） | 职责 |
| :--- | :--- |
| `backend/pyproject.toml` | Setuptools 的 `src/` 布局。模型与校验依赖在主依赖组，服务和测试依赖分别在 `services`、`test` 选项组 |
| `backend/src/ump/core/clock.py` | 1x 单调时钟、由外部仿真时间驱动的时钟、断流外推和倍速异步等待 |
| `backend/src/ump/core/models/` | ENU 与转换器、任务、知识库和增量、执行图和补丁、系统事件的统一导出 |
| `backend/src/ump/interfaces/`、`core/registry.py` | 五类插件 ABC、按清单发现插件、按类别和技能名查询、导出配置 Schema |
| `backend/src/ump/core/validator.py`、`core/plan_updates.py` | 任务静态三检、执行图与降级微步校验，以及候选图合并和下游跳过 |
| `backend/src/ump/core/world_store.py`、`core/event_bus.py` | 逻辑时间快照、遥测与指令归属、`KBDelta` 原子合并、心跳离线和事件防抖 |
| `backend/src/ump/core/scheduler.py`、`core/recorder.py` | 运行生命周期、并发 DAG、重规划与刹停接管、微步续跑、实验配置和日志落盘 |
| `backend/tests/test_contracts.py`、`test_scheduler.py` | 内存契约与调度验收，使用可控仿真时钟、临时实验目录和假插件 |
| `simulators/simple_multirotor_sim/src/sim_server/` | `flight.py` 实现五个 L0 原语和指令缓存，`service.py` 驱动 20 Hz 运动与 5 Hz 遥测并暴露 Wire Protocol v1.2，`__main__.py` 提供 CLI |
| `plugins/drones/sim_drone_adapter/` | 通过 HTTP 下发和查证指令、通过 WebSocket 推送遥测和终态，在通信边界转换坐标 |
| `plugins/tasks/`、`plugins/planners/` | 编译搜索区和巡检点，按机分配依赖链，按目标、低电和离线事件生成版本化补丁 |
| `plugins/skills/`、`plugins/monitors/` | 扫描与巡检展开为 L0 微步，通过 `KBDelta` 更新航段和目标进度，虚拟监控上报探测和低电 |
| `backend/tests/test_e2e_decoupled_sim.py` | 用临时端口拉起独立进程，验证双机协作、抢占与续扫、掉线对账和强杀心跳 |
| `backend/src/ump/main.py` | 应用生命周期、默认接入、共享平台状态、机群重连和任务收尾 |
| `backend/src/ump/api/plugins_api.py`、`missions_api.py` | 插件 Schema、机群管理、任务编译预检、任务启动与急停 |
| `backend/src/ump/api/events_api.py`、`ws_stream.py` | 人工目标入库及广播、世界快照、航点、计划和状态推送 |
| `frontend/src/` | 全屏航迹控制台、JSON Schema 表单、Cesium 地球与 Canvas ENU 地图 |
| `backend/tests/test_api_m3.py` | 动态插件、任务预检与独立 5× 仿真下 REST/WS 闭环 |
| `frontend/src/components/SchemaForm.tsx`、`frontend/src/utils/labels.ts` | 中文表单操作、就地校验、运行状态及错误文案 |
| 内置任务、规划器、监控器配置及 `PointENU` | 以 JSON Schema 的 `title` / `description` 提供中文字段名和填写说明 |
| `backend/tests/test_drone_adapter_compliance.py` | 8 项适配器准入门禁，复用独立仿真进程和可替换的 `target` fixture |
| `plugins/drones/README.md` | 插件清单、跨进程桥接和直连 SDK 选型、原语与 Wire Protocol 契约及准入流程 |
| `plugins/drones/sim_drone_adapter/plugin.py`（M4 边界修正） | 统一 HTTP／WS 指令记录，在确认刹停后立刻更新同一指令的本地状态 |
| `core/models/geo.py`、`core/validator.py` | 解析静态与动态禁飞区，检查点、任务几何、航段、同机回环目标和执行节点的载荷 |
| `core/scheduler.py`、`core/plan_updates.py`、`core/world_store.py` | 拒绝非法补丁、保留抢占节点、接收任务项、复核目标并原子清除回环断点 |
| `core/models/event.py`、`core/event_bus.py`、`core/recorder.py` | 细粒度事件防抖、求解记录与任务指标 |
| `api/missions_api.py`、`api/events_api.py`、`backend/tests/test_kernel_hardening.py` | 传入任务插件，校验人工新增任务项载荷格式，覆盖 M5 核心边界 |
| `core/models/geo.py`、`core/validator.py` | 统一室内外机群刚体对齐，将外部地图转为 ENU，检查无人机起飞前的水平位置 |
| `interfaces/task_plugin.py`、`plugins/tasks/search_and_inspect/plugin.py`、`core/registry.py` | 注入外部空间项，补齐任务技能与载荷规则，按清单筛选兼容规划器 |
| `main.py`、`core/world_store.py`、`api/plugins_api.py`、`api/missions_api.py` | 导入和激活地图，动态连接与缩编机群，在任务坐标系内预检，保持活动地图与单次任务配置独立 |
| `interfaces/drone_plugin.py`、`plugins/drones/sim_drone_adapter/plugin.py`、`sim_server/{flight,service}.py` | 网络下发初位配置，维护返航初位及航向，基于原始遥测免断连重对齐 |
| `backend/tests/test_m6_map_fleet_and_task_binding.py` | 规划器筛选、外部地图与任务项、机群缩编、双坐标变换与返航闭环 |
| `frontend/src/App.tsx`、`frontend/src/api/{client,useRun}.ts` | 汇总任务配置和活动场地，统一发起 REST 请求，按 run ID 订阅 WS 世界、执行图与事件 |
| `frontend/src/map/` | 通过注册表切换 Cesium 和 Canvas。两个引擎消费同一 `MapSceneSnapshot`，向控制台返回 ENU 拾取、相机和选中对象 |
| `frontend/src/components/`、`frontend/src/styles/` | 任务与连接弹窗、动态 Schema、对齐预览、可拖动浮窗、运行监控和时间轴 |
| `frontend/public/` | `assets/cesium/` 内含标准 Cesium 1.86 运行时、声明、Workers、Assets 与 Widgets。另含 `assets/models/quadcopter.glb` 和 `icons/{uav,target}.svg` |
| `simulators/pybullet_multirotor_sim/src/pybullet_sim/` | `scene.py` 建模与导出静态地图，`flight.py` 管理 Aviary、机群、L0 轨迹参考和四电机控制，`camera.py` 从真实位置和航向采集 RGB-D 并生成载荷包，`service.py` 通过队列和快照发布 HTTP/WS 并按需编码 JPEG，`wire.py` 定义原协议模型，`__main__.py` 管理主线程步进和后台 HTTP 生命周期 |
| `interfaces/drone_plugin.py`、`main.py`、`core/scheduler.py`、`sim_drone_adapter/plugin.py` | 适配器将 Wire ENU 观测转到任务 ENU，平台送入活动任务，调度器串行交给配置的监控插件 |
| `virtual_target_and_battery/plugin.py`、`greedy_event_planner/plugin.py`、`inspect_point/plugin.py`、`core/{models/world_kb,world_store}.py` | 监控按同标签和水平距离合并检测，发布 `TARGET_DETECTED`。规划器插入巡检并衔接原航段，巡检以目标 ID 原子确认知识库观测 |
| `core/models/geo.py` | 分别验证导入地图的障碍物与禁飞区几何，障碍物位置及高度供显示和无人机侧避障使用 |
| `api/missions_api.py`、`interfaces/monitor_plugin.py`、目标监控与搜索任务插件 | 根据参与机群载荷启用默认监控，将 RGB-D 观测经 `KBDelta` 发到地图。巡检型观测仍由任务插件纳入完成判据 |
| `api/plugins_api.py`、`core/{world_store,validator}.py`、贪心规划器、前端服务与连接面板 | 处理任务结束后的平台待命恢复和单机返航，真实遥测状态与平台接管许可分别保存 |
| `interfaces/drone_plugin.py`、`sim_drone_adapter/plugin.py`、`api/missions_api.py`、`core/{validator,scheduler}.py` | 预检同时校验任务围栏与执行端围栏。出现节点失败时，任务结论使用对应的指令和原因 |
| `pybullet_sim/{scene,__main__}.py`、`frontend/src/map/{scene,engines/*}.ts` | 默认场地围栏扩大为 48×48 米，原生窗口按场地范围取景。地图在 Cesium 3D、Cesium 2D 和 Canvas 2D 中以同一机体尺寸绘制 |
| `interfaces/drone_plugin.py`、`sim_drone_adapter/plugin.py`、`api/plugins_api.py` | 可选相机和场地接口。适配器经 HTTP 代理 RGB、深度和内参，导出的地图走现有导入和激活流程 |
| `pybullet_sim/{camera,service,flight}.py`、`core/models/{geo,world_kb}.py` | 复用同一帧深度生成理论视野和可见地表网格。遥测携带可选返航原点，适配器将返航点和覆盖点转换到任务 ENU |
| `core/scheduler.py`、`virtual_target_and_battery/plugin.py` | 调度器提供任务区几何快照，监控器合并最新视野、累计覆盖和按区域统计的视觉覆盖率，统一通过 `KBDelta` 写入 |
| `api/missions_api.py`、`ump/algorithms/{fov_search,routing}.py`、`plugins/{skills/fov_search_area,planners/fov_obstacle_planner}/` | 预检和启动共用活动地图障碍物输入。纯函数生成扫描航带和 A* 转场。规划器负责同机任务链、返航和重规划，技能展开固定的可续扫微步 |
| `frontend/src/components/{CameraPanel,Dialogs}.tsx`、`App.tsx`、`map/{scene,engines/*}.ts` | 控制台导入并激活仿真地图，通过可拖动浮窗串行取图，Cesium 与 Canvas 消费相同的覆盖几何 |
| `backend/tests/test_m9_fov_search_and_camera_ui.py` | 覆盖四角投影、避障和续扫、巡检和任务交接，以及独立无头 PyBullet 的导图、相机、深度遮挡和 FOV 搜索 |
| `simulators/pybullet_multirotor_sim/tests/test_flight_and_camera.py` | 按逻辑 tick 验证两种机型的四电机飞行、同步接管、返航和重配，以及相机错峰和 JPEG 延迟编码 |
| `frontend/src/App.tsx`、`api/useRun.ts`、`components/ConsolePanels.tsx` | 保存本次任务的参与机群。任务中止后，工具栏和监控面板用实时遥测判断哪些参与无人机仍可返航 |

任务输入经 `Validator` 预检后交给 `PlannerPlugin`，初始图或补丁候选图通过输出校验后由调度器推进。遥测进入 `WorldStore`，监控插件和微步执行通过 `KBDelta` 回写，`EventBus` 将事件分发给记录器和调度器，触发事件再进入重规划队列。

## 3. 关键契约与运行入口快照

- 时钟：`ClockProvider.now() -> float`、`time_scale() -> float`、`async sleep(logical_sec: float) -> None`。实现为 `MonotonicClock()` 与 `SimClock(scale: float = 1.0, *, extrapolate: bool = False)`。跨进程运行时传 `extrapolate=True`，M1 的手动时钟继续使用默认值。适配器收到仿真时钟帧后调用 `SimClock.update(sim_time: float, scale: float = 1.0) -> None`。
- 坐标：`GeoTransformer(frame: FrameConfig)`。接口为 `lla_to_enu(lat: float, lon: float, altitude: float) -> PointENU`、`enu_to_lla(point: PointENU) -> tuple[float, float, float]`（纬度、经度、高度），以及 `mocap_to_enu(point: PointENU) -> PointENU`、`enu_to_mocap(point: PointENU) -> PointENU`。PROJ 的 WGS-84 高度与原点使用同一椭球高基准，如输入来自 AMSL 源，转换边界需先统一高程基准。
- 注册：`PluginRegistry.scan(root: str | Path) -> list[PluginRegistration]`、`register(manifest: PluginManifest, plugin: Plugin) -> PluginRegistration`、`get(plugin_id: str) -> PluginRegistration`、`by_category(category: PluginCategory) -> list[PluginRegistration]`、`get_skill(skill_name: str) -> SkillPlugin | None`。注册条目含 `manifest`、`plugin`、`config_json_schema`。扫描入口为相对清单目录的 `module:Class`，入口类使用无参构造，异名实例可由调用端构造后编程式注册。
- 校验：`Validator(registry: PluginRegistry)`。入口为 `validate_mission(mission: MissionIR, kb: WorldKB, required_skills: Iterable[str] = (), *, in_flight: bool = False) -> ValidationResult`、`validate_graph(graph: PlanGraph, frame: FrameConfig, kb: WorldKB, *, mission: MissionIR | None = None) -> ValidationResult`，下发前调用 `prepare_execution(node: PlanNode, frame: FrameConfig, kb: WorldKB)`。结果为 `ok`、`issues[{code, location, message}]`、`skill_mapping[drone_id][skill_name]`。任务插件可通过 `MissionIR.custom_params["required_skills"]` 或 `SpatialTaskItem.metadata["required_skills"]` 声明静态技能需求。
- 知识库：`WorldStore(clock: ClockProvider, initial: WorldKB | None = None)`。异步入口为 `snapshot() -> WorldKB`、`apply_delta(delta: KBDelta) -> None`、`update_telemetry(state: DroneState, *, received_at: float | None = None) -> None`、`check_heartbeats() -> list[SystemEvent]`。收到真实遥测时更新一次，`received_at` 可指定同一逻辑时钟上的接收时刻。
- 事件和记录：`EventBus(clock: ClockProvider)` 的 `with subscribe() as queue` 返回 `asyncio.Queue[SystemEvent]`，`async publish(event: SystemEvent) -> bool` 返回是否已分发。按 `(source, event_type, dedup_key)` 防抖。 `ExperimentRecorder(clock: ClockProvider, root: str | Path = "experiments")` 提供 `start(run_id: str, config: dict[str, Any]) -> Path`、`record_event(event: SystemEvent) -> None`、`record_trajectories(kb: WorldKB) -> None`、`record_plan(stage, outcome, solve_time_ms, version, *, event_id=None, graph=None, patch=None, validation=None, reason=None)`、`finalize(final_state: str, failure_reason: str | None, kb: WorldKB) -> None`。
- 调度：`PlanScheduler(clock, world_store, event_bus, validator, drones: Mapping[str, DronePlugin], *, recorder: ExperimentRecorder | None = None, monitors: tuple[tuple[MonitorPlugin, BaseModel], ...] = (), tick_interval: float = 0.2, algorithm_timeout: float | None = None, replan_failure_policy: Literal["abort", "reject"] = "abort", task_plugin: TaskPlugin | None = None)`。异步入口为 `run(mission: MissionIR, planner: PlannerPlugin, config: BaseModel, *, run_id: str | None = None) -> SchedulerState`、`stop(mode: Literal["HOVER", "RTL"] = "HOVER") -> None`（提交急停事件，等待 `run()` 返回可观察收尾）、`on_payload_packet(drone_id: str, packet: dict[str, Any]) -> None`。可读 `state`、`last_validation`、`failure_reason` 和隔离副本 `active_graph: PlanGraph | None`。
- 插件衔接：`TaskPlugin.compile_mission(config, frame, drone_ids) -> MissionIR`，`evaluate_goal(mission, kb) -> tuple[bool, float, dict[str, Any]]`。`PlannerPlugin.plan(mission, kb, config) -> PlanGraph`、`replan(mission, kb, event, active_graph, config) -> GraphPatch | None` 均为同步函数。`SkillPlugin.compile_fallback(params, drone_state, resume_from: PartialProgress | None = None) -> list[dict[str, Any]]`，每步为 `{"skill_name": "GOTO", "params": {...}}` 等 L0 原语。`build_progress_delta(item_id, completed_steps, total_steps, completed_sub_cmds) -> KBDelta | None`。`MonitorPlugin.on_world_tick(kb, config)` 与 `on_payload_packet(drone_id, packet, kb, config)` 均为协程，返回 `tuple[KBDelta | None, list[SystemEvent]]`。
- 适配器衔接：`DronePlugin.connect(config, frame)`、`disconnect()`、`execute_skill(cmd_id, skill_name, params, progress_cb) -> dict[str, Any]`、`cancel_skill(cmd_id, timeout_sec: float = 3.0) -> bool`、`emergency_stop(mode = "HOVER")` 均为协程。`ProgressCallback = Callable[[float], Awaitable[None]]`。建议终态字典携带 `status` 和可选 `error`。`get_latest_state() -> DroneState` 与 `get_capabilities() -> tuple[list[str], list[str]]` 为同步方法。必选原语由 `L0_REQUIRED_SKILLS` 导出。
- 仿真启动命令为 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m sim_server --host 127.0.0.1 --port 9200 --time-scale 1.0`。这些参数可省略。默认 `--drones uav_1,uav_2`，初始点分别为 `(0,0,0)`、`(1,0,0)`。用 `--initial-positions '{"uav_2":[8,0,0]}'` 覆盖指定 ID，起飞点高度须为 0。仿真 CLI 通过参数配置。
- 平台从仓库根路径调用 `PluginRegistry.scan("plugins")`。用 `type(registry.get("sim_drone_adapter").plugin)(clock=clock, world_store=world)` 按机新建适配器，传统一的外推 `SimClock` 和 `WorldStore`。`SimDroneAdapter(*, clock: SimClock | None = None, world_store: WorldStore | None = None)`，支持 `bind_telemetry(*, clock: SimClock | None = None, world_store: WorldStore | None = None) -> None`、`async connect(config: BaseModel, frame: FrameConfig) -> None`（等待首帧）和 `async disconnect() -> None`。连接后按 `drone_id` 传入 `PlanScheduler`。用 `registry.get_skill("PATROL_AREA").bind_clock(clock)` 让到访时间与平台共享时钟。
- 仿真端路由为 `GET /drones`、`POST /drones/{drone_id}/skill/execute`、`POST /drones/{drone_id}/skill/cancel`、`GET /drones/{drone_id}/skills/{cmd_id}`、`POST /drones/{drone_id}/emergency_stop` 和 `WS /ws/telemetry`。每机保留最近 200 条终态，查询活动指令和终态用同一路径。

| 插件 ID | 配置模型及字段 |
| :--- | :--- |
| `sim_drone_adapter` | `SimDroneConfig`，`base_url=http://127.0.0.1:9200`、`drone_id=uav_1`、`request_timeout_sec=2`、`reconnect_delay_sec=0.2`、`reconcile_interval_sec=2`、`command_timeout_sec=120`、`wire_geo_origin=None` |
| `search_and_inspect` | `SearchConfig`，必填 `search_polygon`，`search_altitude=3`、`inspection_points=[]`、`required_payloads=[]` |
| `greedy_event_planner` | `PlannerConfig`，`takeoff_altitude=3`、`line_spacing=2`、`speed=4`、`hover_sec=1`、`min_recovery_battery_pct=25` |
| `patrol_area` | `PatrolParams`，必填 `polygon`、`altitude`，`line_spacing=2`、`speed=4`、`geofence_polygon=[]` |
| `inspect_point` | `InspectParams`，必填 `point: PointENU`，`hover_sec=1`、`speed=4`、`target=None` |
| `virtual_target_and_battery` | `MonitorConfig`，`targets=[]`（各项含 `target_id`、`point` 及可选 `label`）、`detection_radius=1`、`low_battery_pct=20`、`drone_ids=[]`（全部） |

### M3 启动与接口

用三个终端分别运行。前两个命令可从仓库根目录运行，后端也可从 `backend/` 启动。

```bash
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m sim_server --time-scale 5.0
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m uvicorn ump.main:app --host 127.0.0.1 --port 8000
cd frontend
npm run dev
```

- 默认仿真器 `127.0.0.1:9200`，后端 `127.0.0.1:8000`，前端 `http://127.0.0.1:5173`。Vite 代理 `/api`、`/ws` 到后端。后端可由 `UMP_CORS_ORIGINS` 指定逗号分隔的允许来源，默认允许 5173 端口的 localhost 和 127.0.0.1。
- `UMP_PLUGINS_DIR`、`UMP_EXPERIMENTS_DIR` 默认指向仓库内的 `plugins/`、`experiments/`。仿真连接默认开启，可用 `UMP_AUTO_CONNECT_SIM=0` 关闭。默认 `UMP_SIM_BASE_URL=http://127.0.0.1:9200`、`UMP_DEFAULT_DRONES=uav_1,uav_2`、`UMP_SIM_PLUGIN_ID=sim_drone_adapter`。仿真器未就绪时，后端继续服务，可用控制台的连接按钮重试。

| 方法及路径 | 请求与响应 |
| :--- | :--- |
| `GET /api/plugins` | 按类别分组的 Manifest 列表，条目带 `config_json_schema` |
| `GET /api/drones` | 检查心跳并返回 `list[DroneState]` |
| `POST /api/drones/connect` | 可选 `drone_ids`、`base_url`、`plugin_id`、`frame`，空对象连接默认机群 |
| `POST /api/missions/validate` | `{frame, drone_ids, task_plugin_id, task_config, planner_plugin_id, planner_config, monitors: [{plugin_id, config}]}` → `{ok, issues, skill_mapping, mission}` |
| `POST /api/missions/start` | 同预检请求，接受时返回 202 和 `{run_id}`，冲突返回 409，预检失败返回 422 和结构化详情 |
| `GET /api/missions/{run_id}` | `{run_id, state, active_graph, failure_reason, validation}` |
| `POST /api/missions/{run_id}/stop` | `{mode: "HOVER" 或 "RTL"}`，202 表示已提交急停 |
| `POST /api/missions/{run_id}/inject_event` | `SystemEvent`，可省略 ID、来源和时间戳。人工探测的载荷为 `{point: PointENU, target_id?, label?}`。`NEW_TASK_ITEM` 接受 `payload: SpatialTaskItem` 或 `payload: {item: SpatialTaskItem}`，启用重规划并默认用 `item_id` 防抖 |
| `WS /ws/missions/{run_id}` | 统一帧为 `{type, timestamp, data}`，4 Hz 发送世界与计划快照，并在事件或状态变化时发送 `event`、`log`。计划帧附 `waypoints[node_id]` |

### M6 地图、机群与任务入口

- `parse_external_map(data: dict[str, Any], *, map_id: str | None = None, name: str | None = None) -> ExternalMap`。接受 UMP Map JSON 或 `FeatureCollection`，GeoJSON 默认 WGS84，`crs: "ENU"` 表示坐标已是米制 ENU。转换时优先用 `frame.geo_origin`，缺省使用首个多边形顶点。多边形使用单外环，障碍物及高度保存在 `obstacles`，静态禁飞区由显式的 `frame.no_fly_zones` 决定。
- `FleetTransform` 与 `MocapTransform` 互为别名。`FrameConfig.fleet_transform` 与 `mocap_transform` 双向同步。`GeoTransformer.fleet_to_enu(point: PointENU) -> PointENU` 和 `enu_to_fleet(point: PointENU) -> PointENU` 处理平移和偏航。
- `TaskPlugin.compile_task(config, frame, drone_ids, items: Sequence[SpatialTaskItem] = ()) -> MissionIR` 可接收外部任务项。`SearchAndInspect` 在提供外部任务项时采用该列表，并继承规则所需载荷。示例贪心规划器的任务项执行类型为 `area` 与 `point`。其他类型需配套规划器。
- `PluginRegistry.planners_for_task(task_plugin_id, *, mode=None)` 查找兼容规划器。`PluginManifest.supported_tasks` 空列表表示支持所有任务类型。
- `DronePlugin.update_frame(frame) -> DroneState | None` 为异步原地对齐接口。`state_in_frame(frame) -> DroneState | None` 为预检投影接口。默认返回 `None`，平台在需要切换且适配器不支持原地对齐时重新连接。
- `UMP_MAPS_DIR` 指向启动扫描的 `.json` 与 `.geojson` 目录，缺省不扫描。通过 REST 导入的地图保存在当前平台进程，重启后从目录重新加载。
- `GET /api/maps` 列出地图，`GET /api/maps/active` 返回当前地图或 `null`。`POST /api/maps/import` 接收原始地图 JSON，可通过查询参数 `map_id`、`name` 覆盖标识。 `POST /api/maps/{map_id}/activate` 可传 `{fleet_transform}` 刷新机群对齐。
- `GET /api/plugins?task_id=...&mode=...` 按任务筛选规划器、按场地模式筛选插件。`POST /api/missions/validate` 和 `/start` 可省略 `frame`，使用平台当前地图的坐标配置，并可传 `items: list[SpatialTaskItem]`。规划器任务不匹配报 `INCOMPATIBLE_PLANNER_TASK`。
- `POST /api/drones/connect` 接收旧 `drone_ids` 或新 `drones: [{drone_id, initial_pose?, payloads?, base_url?, plugin_id?, config?}]`。`replace: true` 缩编平台连接。仿真器的 `POST /drones/{drone_id}/configure` 接受 `{initial_pose?, payloads?, battery_pct?}`，`POST /drones/configure` 接受 `{drones: [{drone_id, initial_pose?, payloads?, battery_pct?}], replace?}`。仿真器批量 `replace` 会移除未列出的仿真实体。

### M4 适配器准入

- 在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_drone_adapter_compliance.py -q`。默认在临时端口启动独立 5× 仿真子进程，按清单加载 `SimDroneAdapter`，HTTP 探针直接连接仿真地址。
- 换适配器时只替换测试文件的 `target` fixture 并返回 `ComplianceTarget`。它接受 `DronePlugin`、Pydantic 配置、`FrameConfig`、`ClockProvider` 和共享 `WorldStore`，以及真实资源观测、执行端状态和终态、遥测断流与对账请求探针。详见 [多旋翼适配器开发与准入](../plugins/drones/README.md)。


### M7 航迹控制台入口

- 启动方式沿用 M3 的三个终端命令。Vite 的 `/api` 和 `/ws` 代理见 `frontend/vite.config.mts`。Cesium 脚本和样式从 `/assets/cesium/` 加载。
- 地图入口为 `IMapEngine.mount(host, callbacks)`、`render(scene: MapSceneSnapshot)` 和 `unmount()`。通过 `MapEngineRegistry.register(id, create)` 和 `switchTo(id, host, callbacks)` 更换引擎并重绘最近一帧。地图事件从 `MapEngineCallbacks` 回传，任务 WS 由 `useRun()` 管理。
- `api.validate(body)` 返回编译后的 `mission.frame` 与 `mission.items`。启动后，地图以编译结果绘制任务几何，并叠加 WS 遥测和航线。运行期右键调用同一个注入接口，分别提交 `TARGET_DETECTED` 和 `NEW_TASK_ITEM`。

### M8 启动与演示

```bash
/opt/homebrew/Caskroom/miniforge/base/bin/conda install -n ump -c conda-forge --freeze-installed pybullet pillow
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pip install --no-build-isolation --no-deps -e simulators/pybullet_multirotor_sim
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m pybullet_sim --gui
```

- 去掉 `--gui` 即为默认无头模式。默认参数为 `--host 127.0.0.1 --port 9200 --drones uav_1,uav_2 --camera-pitch-deg 45`。仿真按 1× 步进，默认载荷为 `rgbd_camera`。
- 默认实验场围栏从东、北各 `-24 m` 到 `24 m`，由 `scene.py` 的 `DEFAULT_HALF_EXTENT` 控制。地图机体尺寸从 `frontend/src/map/scene.ts` 的 `DRONE_FOOTPRINT_M` 读取，默认宽和长均为 0.30 m。
- 地图读取 `GET /world/export_map`，也可在启动前运行 `python -m pybullet_sim --export-map /tmp/pybullet-map.json` 导出后退出。将导出 JSON 交给 `POST /api/maps/import` 后激活，或放进 `UMP_MAPS_DIR`。自定义场景通过 `--scene` 读取，字段与导出格式一致，另有仿真器私有的 `targets: [{x, y, radius?}]`，半径默认 0.3 m。
- 后端沿用 `UMP_SIM_BASE_URL` 和默认接入方式。默认场景演示可将 `uav_1` 初位设为 `{x: 0, y: -2.8, z: 0, yaw: 1.5708}`，选择单机搜索区 `[[0,-2],[6,-2],[6,0.9],[0,0.9]]`、高度 3 m、行距 1.8 m 和速度 2.8 m/s。任务载荷填 `rgbd_camera`，选择「目标发现与低电监控」，打开「启用 RGB-D 目标发现」并留空虚拟目标。
- 取图接口为 `GET /drones/{drone_id}/camera/{rgb,depth,info}`。前两项是 JPEG，后者为参数和仿真时间戳。WS 帧在原 Wire 字段旁增加可选 `payload_packets: [{drone_id, packet}]`，检测包用 `type="vision_detection"`、`label`、`pose`、`confidence`、`pixel_area` 上报。
- `DronePlugin.bind_payload_handler(handler: PayloadCallback) -> None` 为可选的适配器入口，回调签名为 `async (drone_id: str, packet: dict[str, Any]) -> None`。巡检的 `target_id` 由 `KBDelta.confirm_target_ids` 更新对应目标状态。
- `MonitorPlugin.default_payload_config(payloads: frozenset[str]) -> BaseModel | None` 可为实际参与机群提供默认载荷监控。内置 RGB-D 默认在地图标出观测，显式选用监控器并打开视觉发现可插入巡检。默认观测的 `requires_inspection=False`，任务可在正常完成搜索后结束。
- 「服务与连接」的单机按钮使用 `POST /api/drones/{drone_id}/recover` 和 `{action: "standby" | "RTL"}`。恢复待命只更新平台的 `manual_standby`，真实悬停位置保留。返航通过既有 `DronePlugin.emergency_stop("RTL")` 发送。任务执行中继续通过任务的悬停／返航急停按钮下发。
- `DronePlugin.operating_limits(frame: FrameConfig) -> FrameConfig | None` 以协程形式提供与任务 ENU 对齐的执行端边界。仿真适配器通过 `GET /world/export_map` 读取。越出执行端围栏时，REST 预检和启动请求返回 `OUTSIDE_OPERATING_GEOFENCE`。支持任务地图编辑和仿真场地边界独立管理。

### M9 相机、覆盖和避障规划入口

- 启动沿用 M3 的平台和 Vite 命令，以及 M8 的 `python -m pybullet_sim`。在「外部地图与空域」点「从仿真器导入地图」，在任务配置里选「前倾相机避障规划器」。顶部「相机」打开预览，支持 RGB、深度图和约 3 Hz 串行刷新。
- `DronePlugin` 的三个可选协程为 `fetch_camera_frame(kind: Literal["rgb", "depth"]) -> tuple[bytes, str] | None`、`fetch_camera_info() -> dict[str, Any] | None` 和 `fetch_world_map() -> dict[str, Any] | None`，默认均返回 `None`。
- `GET /api/drones/{drone_id}/camera/{rgb,depth}` 返回 JPEG，`GET /api/drones/{drone_id}/camera/info` 返回焦距、主点、FOV、下倾角和仿真时间戳。无相机返回 404，尚未取得首帧时返回 503。
- `POST /api/maps/import_from_sim` 接收可选请求体 `{map_id?, name?, activate?}`，默认自动激活并返回 `ExternalMap`。活动地图的障碍物通过 `MissionIR.custom_params["obstacles"]` 提供给规划器。PyBullet 遥测的可选 `home_pose` 提供任务 ENU 中的返航点。
- Wire `payload_packets` 中的 `camera_coverage` 每帧每机最多一条，含 `footprint`、`ground_points` 和 `cell_size_m`。任务 WS 的 `world_snapshot.blackboard` 含 `camera_footprints`、`covered_cells`、`coverage_cell_size_m`、`visual_coverage_ratio`。覆盖率按搜索区与已见网格的相交面积统计。
- `fov_search_area` 注册 `FOV_SEARCH_AREA`，通过 `SearchParams` 指定多边形、飞行高度、相机参数、围栏及障碍物。 `fov_obstacle_planner` 支持 `search_and_inspect`，额外配置起飞高度、速度、巡检悬停时间和接管电量阈值。算法入口为 `fov_geometry(altitude, hfov_deg, vfov_deg, pitch_deg, overlap_ratio) -> FovGeometry` 与 `sweep_route(options: SearchParams, space: FlightSpace) -> list[Waypoint]`。

### M10 四旋翼仿真入口

- 在 `ump` 环境运行 `python -m pybullet_sim --port 9200 --drones uav_1,uav_2` 即启动无头仿真。加 `--gui` 启动原生窗口，可加 `--gui-shadows` 打开实时阴影。通过 `--drone-model cf2x|cf2p` 选择机型，默认 `cf2x`。
- RGB-D 参数为 `--camera-width 160 --camera-height 120 --camera-pitch-deg 45`。每机 `--camera-hz` 默认 GUI 为 2 Hz，DIRECT 为 3 Hz。每个控制 tick 最多采集一架，机群相机请求总频率超过 48 Hz 时按轮次分配采集机会。需要旧分辨率时传 `--camera-width 240 --camera-height 180`。
- `Fleet(scene, ids, *, model=DroneModel.CF2X, gui=False, gui_shadows=False)` 由物理主线程持有，`step() -> None` 推进一次 48 Hz 控制，Aviary 内推进 5 次 240 Hz 物理。HTTP 配置通过现有 `POST /drones/configure` 与 `POST /drones/{drone_id}/configure` 入队。Wire 的 `sim_time` 为控制 tick 除以 48，`time_scale` 保持 1.0。地图、相机和载荷入口沿用 M8/M9。
- 任务运行中仍通过 `POST /api/missions/{run_id}/stop` 发悬停或返航急停。任务收尾并进入 `ABORTED` 后，控制台「返航」依据 `GET /api/drones` 重新筛选参与机群中悬停且无活动指令的无人机，分别以 `POST /api/drones/{drone_id}/recover` 下发 `{"action":"RTL"}`。任务记录保留中止状态。

## 4. 解耦与红线合规自检

- [x] 红线 1：双向静态搜索零命中。测试从临时工作目录启动独立仿真进程，平台适配器只通过 HTTP 和 WebSocket 访问。
- [x] 红线 2：内核以 ABC 调用插件，具体入口由清单加载。静态搜索未命中具体插件导入。
- [x] 红线 3：任务、状态与执行图采用米制 ENU／AGL，坐标变换通过 `GeoTransformer` 在适配器边界调用，yaw 在坐标模型归一化。
- [x] 红线 4：静态搜索未命中 `time.time()` 或其直接导入。自然时间仅用于实验目录名，记录时间戳使用注入时钟。
- [x] 红线 5：`WorldKB` 根模型冻结，容器和子模型深拷贝隔离。插件增量、遥测和指令归属均由 `WorldStore` 在锁内更新。
- [x] 红线 6：浏览器从 `GET /api/plugins` 动态渲染配置。把含 `beam_width` 和枚举 `strategy` 的规划器加到临时插件目录，前端直接渲染两项参数。
- [x] 使用 Pydantic v2 API，静态搜索未命中 `pydantic.v1`、`.parse_obj()`、`.dict()`、`.json()` 或旧装饰器。
- [x] M5 实跑 `rg -n` 扫描后端、插件、仿真器的跨层导入、内核和 API 的具体插件导入、直接墙钟、Pydantic v1 调用，以及前端的具体插件名与配置字段，均零命中。M5 几何输入为 ENU，目标评估与求解使用深拷贝，回环清理由 `WorldStore` 在锁内合并。

- [x] M6 实跑 `rg -n` 静态扫描双向跨层导入、具体插件类导入、直接墙钟、Pydantic v1 写法与前端插件硬编码，全部零命中。地图经导入边界转换为 ENU，原始遥测和指令转换留在适配器。机群删减通过 `WorldStore.remove_drones` 加锁提交。


- [x] M7 的业务地图数据和标绘回调采用 ENU。经纬度作为地理锚点和显示数据。五类插件来自 API，任务、规划器与监控表单由 RJSF 根据 Schema 渲染。红线 1、2、4、5 和 Pydantic v2 沿用 M6 基线，本轮验收范围为前端。
- [x] M8 静态搜索覆盖 1）双向跨层导入，2）内核和 API 导入具体插件，4）直接墙钟，6）前端视觉专用字段及 Pydantic v1 写法，均零命中。3）观测由米制深度反投影到 Wire ENU，适配器在边界对齐到任务 ENU；5）监控消费深拷贝快照，观测与确认通过 `WorldStore.apply_delta` 加锁写入。
- [x] M9 用 Python AST 和 `rg` 扫描六条红线及 Pydantic v1 写法，七项均为零命中。依次检查双向跨层导入、内核及 API 导入具体插件、越过坐标转换边界的调用、直接墙钟、插件中原地写 `kb`、前端具体插件 ID／配置字段，以及 Pydantic v1 调用与装饰器。覆盖点在适配器边界对齐，监控只返回 `KBDelta`，客户端按通用几何键绘制。
- [x] M10 的 Python AST 和 `rg` 扫描对上述七项均为零命中。仿真器依赖范围局限于自身包，飞行状态和相机包沿用 ENU／AGL。主循环用 `perf_counter()` 配速，Wire 时钟按 tick 推进。调度器继续通过 `WorldStore.snapshot()`／`apply_delta()` 交接知识库，前端表单继续从 `config_json_schema` 渲染。

## 5. 实跑测试与客观验收记录

- 在仓库根目录执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pip install --no-build-isolation --no-deps -e backend`，安装成功。
- 在仓库根目录执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q`。首轮因重规划残留旧变量引用得到 `5 failed, 6 passed in 4.97s`，移除该引用后复跑得到 `11 passed in 0.27s`。根目录执行时 pytest-asyncio 提示默认异步 fixture 的事件循环作用域未配置。
- 实测室外坐标往返小于 1 cm、室内正逆变换、清单动态加载与配置 Schema、静态和输出校验、心跳和事件防抖、旧补丁失效重算、跨机同步屏障失败传播、等待刹停后接管、进度增量和续跑、过期回调丢弃、候选图降级微步越界、算法异常和短超时触发 HOVER、实验三件套落盘。超时用例临时缩短阈值，生产默认仍为 5.0 秒。
- 运行 `rg -n --glob '*.py'` 静态搜索 `backend plugins simulators`，匹配项覆盖直接墙钟、跨层导入、Pydantic v1 调用和装饰器，结果为零命中。
- M2 在仓库根目录执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pip install --no-build-isolation --no-deps -e simulators/simple_multirotor_sim`，安装成功。
- M2 最终执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，`15 passed in 13.31s`。首轮因系统代理转发本地探测得到 `4 failed, 11 passed in 49.20s`。改直连后两个故障用例因直接实例化 Pydantic 基类失败，得到 `2 failed, 13 passed in 11.64s`。换成具体配置模型后定向验证得到 `2 passed, 2 deselected in 2.81s`，随后完成最终全套。
- M2 实测用 1×、5× 各完成一次双机任务，两次均确认目标、等刹停回执后接管、从原 `item_id` 的断点续扫。通过原始 HTTP 下发序列核对已完成航点只下发一次，检查三个非空实验文件。用约 1 秒 WebSocket 断线验证重连请求 GET 取回终态并推进依赖节点。强杀用例验证距最后遥测超过 3.0 逻辑秒后在一个轮询区间内检测离线，并将事件交给重规划。
- M2 用 `rg -n --glob '*.py'` 在 `backend plugins simulators` 扫描直接墙钟、双向跨层导入和 Pydantic v1 写法，均为零命中。低电任务转交、凹多边形航段连线、非恒等坐标映射和完整 L0 合规不在本次端到端用例覆盖范围，真机及浏览器待后续阶段实测。

- M3 在仓库根执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，结果 `18 passed, 1 warning in 14.83s`。含 15 个 M1/M2 回归与 3 个 M3 用例。Starlette 的 TestClient 对已安装的 httpx 发出弃用提示。
- M3 使用现有 `frontend/node_modules` 执行 `npm run build`。修复 RJSF 校验器和 Leaflet 调用的类型错误后，`tsc --noEmit` 与 Vite 构建成功，最终 Vite 耗时 1.09 秒。主 JS 产物 641.32 kB，Vite 提示超过默认的 500 kB 告警线。
- M3 用本机 Chrome headless 连接 Vite、FastAPI 和独立 5× 仿真，实测默认双机、临时规划器动态表单、室内标绘与预检、右键目标注入和最近无人机抢占。修复表单自动补空顶点后，分别验收了 HOVER 急停与任务自然完成及目标确认，并屏蔽瓦片请求验证室外标绘。RTL 按钮复用同一急停接口，本阶段端到端用例执行 HOVER。
- M3 用 `rg` 静态扫描双向跨层导入、`ump/` 直接导入具体插件、直接墙钟、Pydantic v1 写法以及前端具体插件名和配置字段分支，均零命中。

- M4 在仓库根运行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_drone_adapter_compliance.py -q`。首轮 `2 failed, 6 passed in 8.95s`，暴露 WS 与 HTTP 指令记录字段不一致，以及刹停成功时适配器仍显示上一帧的执行状态。修复后 `8 passed in 8.94s`，含资源关闭、缓存幂等、GOTO 精度、同步刹停低于 500 ms、断流对账和急停后旧回执隔离。
- M4 最终运行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，`26 passed, 1 warning in 23.57s`。18 个 M1～M3 用例和 8 个 M4 用例全部通过。唯一警告为 Starlette TestClient 的 httpx 弃用提示。
- M4 静态扫描双向跨层导入、直接墙钟、Pydantic v1 写法和前端插件名／字段硬编码均零命中。M4 验收使用独立仿真器，真机准入需接入对应适配器与台架后实测。前端沿用 M3 构建结果。

- 中文界面维护验证：`npm run build` 通过，Vite 仍提示主包大小超过 500 kB。后端 `pytest backend/tests -q` 结果为 `26 passed, 1 warning in 24.23s`，警告仍为 Starlette TestClient 的 httpx 弃用提示。
- 本机 Chrome headless 连接独立 5× 仿真、FastAPI 和 Vite，实测中文插件字段及临时插件的自定义中文标题、列表添加／排序／删除、嵌套目标坐标、即时校验、机群刷新反馈以及双机任务、右键注入和急停。

- M5 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_kernel_hardening.py -q`，得到 `9 passed in 0.26s`。补上跨同步屏障回环用例后执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，得到 `35 passed, 1 warning in 23.74s`，警告来自 Starlette TestClient 的 httpx 弃用提示。
- M5 覆盖静态与动态禁飞区、凹围栏与微步航段、单机载荷、补丁或算法拒绝后继续执行、保留抢占节点、目标达成事件及末尾复核、跨已完成屏障连续回环与急停、运行期接单检查、事件防抖和两类实验归档。M5 专项使用内存插件和可控逻辑时间，全量回归另含既有跨进程仿真与 REST/WS 用例。真机仍需台架验证。

- M6 专项命令 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m6_map_fleet_and_task_binding.py -q` 得到 `4 passed, 1 warning in 1.66s`。整理平台对齐和地图状态流程后，全量命令 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q` 得到 `39 passed, 1 warning in 24.98s`。警告为既有 Starlette TestClient 的 httpx 弃用提示。
- M6 验证了不兼容规划器返回 422、WGS84 围栏与建筑转换后拦截穿障、外部任务继承技能载荷、三机动态配置与缩编、仿真批量无效规格拦截，以及 5× 独立仿真中启用不同大地原点和非零刚体变换后的 GOTO 与 RTL。真机对齐仍需台架验证。


- M7 在 `frontend/` 执行 `npm run build`，类型检查及 Vite 构建通过。Vite 耗时 1.51 秒，主 JS 为 551.32 kB，提示超过默认的 500 kB 告警线。
- M7 在 `frontend/src/` 用 `rg -n` 扫描六个内置插件 ID 及插件专用配置键，零命中。用 `rg --files --hidden frontend/public | rg '(^|/)(fzse\.js|tileset(/|$))'` 扫描禁用资产，零命中。Leaflet 在源代码、依赖清单和锁文件中均为零命中。Cesium 目录经 `diff -qr` 与本地资产源核对一致。
- M7 首次构建发现动态 Schema 属性的类型收窄问题，修正后通过。首轮浏览器测试发现禁用天空盒时运行时可能没有日月对象，修正可选对象访问后通过 Cesium 初始化。随后修正了冒烟脚本的表单定位与拖拽时序。
- M7 在仓库根运行 `node /private/tmp/ump-m7-smoke.mjs`。Chrome headless 使用 SwiftShader，仿真、FastAPI 和 Vite 分别用本地端口 19520、19580 和 19573。最终一次用时 17.6 秒，零未捕获异常、零控制台错误。覆盖 Cesium 3D/2D、Canvas 热切换、主题、浮窗拖拽／折叠／关闭／专注。测试屏蔽天地图请求以走离线网格路径。
- M7 实测默认双机在线、WGS84 GeoJSON 导入及激活、规划器按任务及场地筛选、Shift 拖动对齐预览、应用非零对齐后刷新遥测、地图标绘写入 Schema、真实预检和启动。浏览器收到 8 帧世界快照及含航点的执行图，右键目标引发正在执行的节点进入 `PREEMPTED`，图版本从 4 推进到 7。任务中切换到 Canvas 后仍可查看时间轴，随后 HOVER 请求返回 202，WS 收到 `ABORTED` 终态。真机、在线天地图瓦片与 RTL 浏览器路径尚未实测。

- M8 在 `ump` 环境安装 Conda Forge 的 `pybullet`、`pillow`，分别提供刚体／渲染与 JPEG 编码。NumPy 与 Shapely 沿用环境现有版本。运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pip install --no-build-isolation --no-deps -e simulators/pybullet_multirotor_sim` 成功。
- M8 在仓库根运行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，最终为 `41 passed, 1 warning in 50.05s`。原 39 项用例全部通过，唯一警告为既有 Starlette TestClient 的 httpx 弃用提示。
- 两项新增测试用独立 DIRECT 进程验证了五个 L0 原语、批量缩编、碰撞失败、幂等、同步刹停、急停返航、RGB 和深度 JPEG、障碍物两侧的检测差异、3D 表面观测、REST 与自定义场景 CLI 导出、平台地图激活、视觉触发巡检、确认和续扫。首轮发现巡检误把观测高度当成航点高度，随后修正。一次全量验证还复现了进度和取消同时到达时的 M4 超时，改用 `asyncio.timeout` 后通过。
- macOS Apple M2 通过 `python -m pybullet_sim --gui --port <临时端口> --drones gui_demo` 启动了原生 OpenGL 窗口，`GET /drones/gui_demo/camera/info` 返回 200 和首帧参数，SIGTERM 正常退出。首次 GUI 探测超时，加载场景期间关闭重绘后验证成功。GUI 内完整任务未另跑。
- 障碍物与禁飞区改为独立导入后，在仓库根执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，结果为 `41 passed, 1 warning in 51.69s`，警告仍为 Starlette TestClient 的 httpx 弃用提示。GeoJSON 用例验证同一轮廓作为建筑时允许穿越、显式设为禁飞区时拒绝。
- 当前演示后端重新加载了 4 个地图版本并激活 PyBullet 原始导出。经前端代理实测，围栏顶点及 3 个障碍与 `GET /world/export_map` 一致，两架无人机的 ENU 位姿与 `GET /drones` 一致。覆盖障碍的搜索区在 3 m 和 6 m 均通过预检，同一轮廓显式设为禁飞区时返回 `INSIDE_NO_FLY_ZONE`。用户手画的围栏和禁飞区留在修订地图内。
- 本次查看三个实验的 `config_snapshot.json`，均没有启用监控器，事件记录中没有 `TARGET_DETECTED`。加入默认 RGB-D 标记后执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q` 为 `42 passed, 1 warning in 66.10s`，包含真实图像的默认标记和显式巡检两种路径。
- 加入恢复待命与单机返航后，全量运行的首次用例误把第二架尚在悬停的无人机加入下一任务，得到 `1 failed, 41 passed, 1 warning in 66.10s`。将复用验证限于已恢复的无人机后，执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_api_m3.py -q`，`3 passed, 1 warning in 3.19s`，覆盖任务中拒绝恢复、悬停位置保留、空中接续任务和独立返航着陆。前端 `npm run build` 通过，Vite 构建耗时 1.51 秒，仍有 500 kB 主包警告。演示后端已更新并恢复 5 个地图版本和原对齐参数，同一 PyBullet 进程的两架无人机重新在线。
- 任务 `33bbae0875604abeaf898faf9b8ab883` 的第一条巡逻微步为 `uav_2 GOTO (2.376, -18.092, 3.000)`，旧 PyBullet 围栏到北向 `-12 m`，执行端回执为目标超出围栏或限高。平台此后按实际场地二次校验任务区。新一轮 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q` 为 `42 passed, 1 warning in 66.58s`，覆盖扩大任务地图仍拒绝执行端越界、带平移的围栏校验和任务中止原因为实际指令错误。
- 在 `frontend/` 执行 `npm run build` 通过，Vite 构建耗时 1.42 秒，仍有既有主包大小警告。演示 PyBullet GUI 和后端已用 48 米场地启动，控制台活动地图与导出一致且两架机待命。经前端代理，用原任务几何预检通过，扩大任务图并提交超出 48 米围栏的新几何时仍被拒绝。

- M9 最终在仓库根执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，结果为 `45 passed, 1 warning in 92.67s`。含原 42 个用例和 3 个 M9 用例，警告为既有 Starlette TestClient 的 httpx 弃用提示。
- M9 专项验证不同高度的前视距离和航带间距、航段避开膨胀障碍和禁飞区、低障碍可越过、接续航点和步数一致、目标巡检抬高、低电及离线转交。无头 PyBullet 临时端口联调验证导入与激活、RGB 和深度 JPEG、内参、缺相机 404、墙前实际遮挡、执行绕障搜索及红球入库。
- M9 首次全量命令在新测试的列表推导语法处停止。修正后一次全量执行为 `6 failed, 39 passed, 1 warning in 57.15s`，原因是旧插件发现断言固定数量以及取图误调用路径属性。修正这两处后，专项仿真完成任务，但在飞过墙两侧后仍要求全程累计覆盖率小于 100% 的断言失败。最终用单帧遮挡与实际执行航段验证遮挡和绕障。
- M9 在 `frontend/` 执行 `npm run build`，TypeScript 和 Vite 构建通过，Vite 用时 1.08 秒，主 JS 556.43 kB，仍有 500 kB 主包警告。相机和覆盖的端到端验收使用无头 PyBullet 与平台接口，浏览器交互未另跑。

- M10 在仓库根执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pip install --no-build-isolation --no-deps -e simulators/pybullet_multirotor_sim`，离线可编辑安装通过。实测版本为 gym-pybullet-drones 2.2.0、PyBullet 3.2.5、SciPy 1.17.1、Gymnasium 1.3.0。
- M10 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests -q`，最终 `3 passed, 6 warnings in 2.12s`。覆盖 CF2X 和 CF2P 的四电机转速、18 米航段、急停速度连续、闭环悬停、着陆、地面异地返航和两种重配路径，以及 RGB-D 错峰与 JPEG 缓存。警告来自 Gymnasium Box 精度转换，另有 pytest-asyncio 配置弃用提示。
- M10 macOS Apple M2 实跑 `python -m pybullet_sim --gui --port <临时端口> --drones uav_1`。原生窗口启动，`GET /drones` 和 `GET /drones/uav_1/camera/rgb` 返回 200，扩编后新机 RGB 返回 200，SIGTERM 退出码为 0。另以 3 米起飞后的 RGB 和深度图确认实际渲染，日志显示 Apple 4.1 Metal 渲染器，未触发 TinyRenderer 降级。冒烟脚本曾把日志需含 OpenGL 字样、地面纯色 RGB 当作判据，后用真实渲染器输出及升空图像确认。窗口绘制 FPS 未单独量化。
- M10 后端首轮为 `43 passed, 2 failed, 1 warning in 105.86s`。M9 仍断言旧主点，M8 视觉巡检在 30 秒等待结束时已达成目标并处于最后约 1 米的返航下降。调整新主点断言，按物理落地完成标准将巡检测试等待上限改为 45 秒。
- M10 最终 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q` 为 `45 passed, 1 warning in 160.81s`，警告为 Starlette TestClient 的 httpx 弃用提示。覆盖 Wire 指令缓存、碰撞失败与接管、静态地图导出、红球检测与巡检、遮挡深度覆盖和 FOV 搜索。
- M10 后续修复悬停急停后返航按钮不可用。在 `frontend/` 执行 `npm run build` 通过，Vite 用时 1.45 秒，保留既有主包大小提醒。在仓库根运行临时 Chrome 脚本 `node /private/tmp/ump-return-smoke.6ynTxn`，使用独立 5× 运动学仿真验证任务中止后两处按钮可用，只向参与任务且仍悬停的无人机发出 RTL，该机返航落地后按钮禁用，其他无人机保持悬停。早期脚本未成功向配置表单传入搜索区，改为装载外部任务项后通过。本次修复仅涉及前端，复用原返航接口。
- M10 FIX1 修复碰撞后快速取消悬停再降落时的二次擦碰。取消保留法向脱离参考，`LAND` 先到合法降落区域内的脱离点再垂直下降。只有悬停和脱离段容许与同一障碍的延续接触，正常撞墙仍返回「碰撞」。沿用原测试断言。
- M10 FIX1 在仓库根以 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest` 顺序执行。定向 `backend/tests/test_m8_pybullet.py -k test_pybullet_wire_camera_and_occlusion -q` 连续 3 次均为 `1 passed, 2 deselected`，分别用时 15.37、15.47、15.27 秒。`simulators/pybullet_multirotor_sim/tests -q` 为 `3 passed, 6 warnings in 1.75s`。`backend/tests -q` 为 `45 passed, 1 warning in 161.30s`。警告来自既有 Gymnasium Box 精度、pytest-asyncio 配置和 Starlette TestClient 弃用提示。

## 6. 实现决策说明与下一阶段衔接提示

- 节点状态改变、复合技能微步完成、运行期任务项更新和补丁提交会推进图版本。算法线程使用各自的快照，主循环继续推进。补丁过期最多重算两次。默认 5 秒预算可通过 `algorithm_timeout` 调整，使用事件循环的真实耗时。Python 工作线程超时后的迟到结果会丢弃。
- 重规划先验证候选图，再等待适配器确认刹停，随后回写进度、撤销旧指令归属、提交补丁。调度器在接管后的实际下发点按最新状态再编译、校验微步。技能插件负责根据 `resume_from` 跳过已完成步数，调度器用偏移恢复累计进度，并把 `completed_waypoints` 恢复成历史 GOTO 记录。
- 外推时钟在每帧记录单调锚点，并取帧时间与当前外推时间的较大值。失去遥测后继续按当前倍率推进。心跳门限是距末次遥测严格大于 3.0 逻辑秒，检测粒度由调度器的 tick 决定。
- 适配器直接连接配置的仿真地址。WS 重连首帧立即触发活动指令 GET 对账，常规对账间隔和执行时限按仿真逻辑时间计，HTTP 请求与重连间隔按真实时间计。室内在适配器边界应用动捕变换，室外同原点时 Wire ENU 可直接交换，不同原点时用 `wire_geo_origin` 转换。
- 区域、走廊与已知航段整体检查围栏和禁飞区。禁飞区边界计入相交。动态禁飞区检查仍活动的航线，历史抢占和完成节点保留原轨迹。凹围栏内的非法直连由规划器改道。动态目标由巡检微步结束后写回 `confirmed=True`。
- 活跃 DAG 由 `depends_on` 驱动。`loop_target_node_id` 指向自身或同机技能祖先。每轮仅重置该回环路径上的同机技能与其任务项的完成标记、微步断点。已完成的跨机同步屏障可复用，同机调度按拓扑顺序推进。
- 调整阈值可查看 `world_store.HEARTBEAT_TIMEOUT`、`event_bus.DEBOUNCE_SECONDS`、`scheduler.ALGORITHM_TIMEOUT` 与 `scheduler.MAX_PATCH_RETRIES`。`PlanScheduler` 每个任务建一个实例，实验目录由指定或生成的 `run_id` 命名。

- M3 每次启动任务使用新的知识库，保留当前机群遥测，使上次的目标、覆盖率和完成项不会进入新任务。任务和重连互斥。机群重新连接时先让新连接接收遥测，成功后再替换旧连接。应用关闭时先提交 HOVER 并等待任务收尾，再断开适配器。
- M5 由微内核保留被补丁移除的运行节点并标记 `PREEMPTED`，同 ID upsert 可以替换。默认 `replan_failure_policy="abort"`。选 `"reject"` 时，算法失败或候选校验失败只发布 `PATCH_REJECTED`，活动指令继续执行。已经发出刹停而未收到确认时，仍按安全中止处理。
- 通过 `task_plugin` 接入有限任务的目标判据，首次达成发布 `GOAL_ACHIEVED`，图执行结束时重新复核。动态任务项预检复用几何与技能/载荷校验，使用在线可执行机群。合法项按 ID 更新任务快照，规划器负责把新增项编入图。现有示例规划器收到 `NEW_TASK_ITEM` 会返回无补丁。
- `plans.jsonl` 每次求解尝试一条记录，含过期重算。`metrics.json` 的重规划次数按尝试计，平均求解时间含初始规划。每机航程与最小三维间距基于同帧遥测采样，间距仅统计在线且离地的无人机，距离标准差使用总体标准差。目标确认时间优先取事件时间或首次观测确认的逻辑时间。
- 地图在前端坐标边界做 WGS-84 与 ENU 转换，任务点位以米制 ENU 传输。`FrameConfig.geo_origin` 是室外基准元数据。地图根据 Schema 的点和坐标对形态发现可绘制字段，任务表单和视口共享同一份配置。

- M4 的 `cancel_skill()` 仅在本地活动指令仍与请求 ID 相符时采用 HTTP 回执中的刹停状态，避免回执覆盖其他指令。HTTP 与 WS 的终态字典统一去除 WS 分发用的 `drone_id`。仿真协议路由与返回载荷保持原契约。
- M4 急停用例在新指令已占用 `WorldStore` 归属时释放旧回执。旧回执来自仿真器真实的指令终态缓存，再由测试控制其交给旧调度协程的时间。

- 中文字段说明从插件与坐标模型的 JSON Schema 元数据读取。第三方插件可在配置模型里用 `Field(title=..., description=...)` 提供中文名称和帮助。表单操作用带可见文字的按钮模板替代默认图标按钮，执行状态仅在显示层翻译，API 仍接收原有状态值与载荷标识。运行中的后端须重启以重新扫描 Schema，Vite 页面刷新后即可取得中文字段。

- M6 地图激活保留原始地图，激活时的 `fleet_transform` 属于本次对齐。显式任务 `frame` 可用于单次任务和适配器，不会改写外部地图或活动地图。仿真初位使用 Wire 局部坐标且 `z=0`，连接缓存剔除一次性 `initial_pose`。缩编平台连接后，仿真器可继续托管其他客户端使用的无人机。
- 下发坐标先解除刚体对齐，再按需转换到仿真器的大地原点。遥测先换回地图大地原点，再应用刚体对齐。预检用适配器提供的临时坐标快照，拒绝越界时不会改写当前机群对齐。

- M7 的默认地理锚点在 `map/scene.ts`，场地自带原点优先。Cesium 斜视拾取和场地 ENU 地平面求交，避免高程原点造成横向偏移。天地图加载失败时回到离线网格，WebGL 初始化或渲染失败时改用 Canvas。主题变量集中在 `styles/theme.css`。
- M7 的右键疑似目标按契约提交 `z=0`，当时用 `min_alt=0` 的仿真地图验证重规划。M8 的巡检航点按场地最低飞行高度抬高。紧急插单经 API 提交，是否生成新航段由所选规划器支持决定，当前内置示例规划器尚无该扩展。
- M8 将物理步进设为 120 Hz，按逻辑 tick 为每架相机安排约 4 Hz 的采样，遥测推送为 5 Hz。GUI 与 DIRECT 由主线程调用 Bullet，HTTP 在守护线程运行。取消在主线程清零刚体速度并记录终态后才返回。适配器使用 `asyncio.timeout` 等待遥测，保留与进度同时发生的协程取消。
- 相机参数及最小红色连通域位于 `camera.py`。反投影先线性化深度缓冲，再用像素质心和相机姿态恢复 ENU 表面观测。默认最小连通域为 12 像素，深度 JPEG 的灰度范围为 0–12 m。围栏、障碍物和红球在 `scene.py`，红球作为可见地标，导出通过字段白名单只保留静态地图。 [PyBullet 深度换算示例](https://github.com/bulletphysics/bullet3/blob/master/examples/pybullet/examples/getCameraImageTest.py)
- 参与无人机挂载 RGB-D 时，默认监控按 0.75 m 水平半径合并同标签观测。显式监控配置优先，启用视觉巡检时可触发重规划。巡检航点取观测高度和场地最低飞行高度的较大值，知识库保留相机观测坐标。
- 平台只为停稳、无活动指令的悬停无人机设置待命许可。连续悬停遥测保留许可，下发新任务指令、返航或掉线后清除。内置规划器继续执行处于悬停待命的无人机时从第一个任务航段开始。
- 平台任务和航段沿用围栏、显式静态及动态禁飞区校验，物理障碍由无人机侧处理。PyBullet 保留碰撞仿真。旧平台输出的地图可能已把障碍轮廓写进 `no_fly_zones`，可从原始场景重新导入，或仅移除能追溯到旧自动合并的轮廓。
- 执行端有独立边界时，预检在任务坐标中分别验证任务配置和执行端声明的几何边界。任务地图无需改写。PyBullet 的障碍物仍供显示及仿真碰撞使用，旧运动学仿真器的地图接口返回 404 时沿用任务围栏。
- Cesium 3D 按现有 glTF 模型的实际 X／Z 外廓归一到 0.30×0.30 m，取消模型最小像素尺寸。Cesium 2D 使用按米计量的 Billboard。Canvas 2D 用每米像素数换算尺寸，远景仍可通过标签和点击范围选中无人机。
- M9 的航带间距使用梯形近边宽度乘以 `1 - overlap_ratio`，起点只在合法空间内回退。A* 先用 0.5 米网格，必要时细化为 0.25 米，简化后逐段验证。布局固定的扫描微步保留断点。巡检后或换机时，规划器生成独立接入航段，再从旧下标续扫。PyBullet 提供真实返航点，规划器先绕到其上方再下发 RTL。
- 相机取样步长和网格大小可在 `pybullet_sim/camera.py` 调整。规划器表单的相机参数应与实际相机内参一致。理论视野可向地平线截断，实际覆盖只由深度采样累计。区域的视觉覆盖率与原有任务微步进度分别记录。

- M10 的 `flight.py` 用 `Physics.PYB_GND_DRAG_DW` 启用 URDF 惯量、四电机、近地效应、阻力和下洗。沿航段推进的参考限制加减速，内环输入误差也受限。调巡航或垂直速度可从 `MAX_SPEED`、`MAX_CLIMB_SPEED`、`MAX_DESCENT_SPEED` 入手，默认分别为 3.5、2.2、1.6 m/s。
- 取消和 HOVER 急停先在物理线程锁定当前位置和零参考速度、写指令终态，再返回 HTTP 回执。实际速度由之后的 PID 步进降低。碰撞时根据接触法线设置脱离表面的悬停参考。降至 3.5 cm 内并靠近降落点后切桨，由地面接触和低速确认着陆。
- 机群 ID 变化时关闭旧 Aviary，重建后加载同一场景并恢复未重配机体的物理状态和指令记录。仅重配已有 ID 时原地更新刚体并重置控制器。相机从观测提取位置和 yaw，固定 pitch，忽略机身 roll/pitch。GUI 优先使用硬件渲染并在调用异常时切换一次，DIRECT 使用 TinyRenderer。JPEG 缓存在 HTTP 线程请求的当前帧对象上。

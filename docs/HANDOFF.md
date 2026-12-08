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
| M11 | 后端工程底座加固与插件隔离 | `DONE` | 2026-11-29 | 5 项定向测试、50 项后端回归通过，静态扫描七项零命中 |
| M12 | 自定义原生动作、异构匹配、插单与循环 | `DONE` | 2026-11-29 | 7 项定向、53 项后端回归通过，静态扫描七项零命中 |
| M13 | 前端工程能力对齐与地图渲染修复 | `DONE` | 2026-11-29 | 构建、红线扫描、独立 5× 仿真浏览器冒烟与近景相机回归通过，瓦片容错用受控响应验收 |
| M14 | 地面站交互、标绘与安全控制 | `DONE` | 2026-11-29 | 构建和红线扫描通过，独立 5× 仿真 Chrome 冒烟零未捕获异常、零控制台错误 |
| M14_FIX1 | 返航遥测、场地绘制、PyBullet GUI 相机与任务切换 | `DONE` | 2026-11-29 | PyBullet 5 项、M8/M9 6 项、Chrome 专项与原生 GUI 相机冒烟通过 |
| M14 相机预览提速 | 实时 RGB／深度图按需采样 | `DONE` | 2026-11-29 | 原生 PyBullet GUI 至 Chrome 取帧约 7.9 次/秒，构建及 12 项回归通过 |
| M14 二维机位标记 | 无人机航向三角箭头 | `DONE` | 2026-11-29 | 构建通过，Chrome 验证两个引擎的四向航向、跟随位姿、缩放和拾取 |
| M15 | 80×80 米飞行围栏、中央 40×40 米搜索区与模拟货箱投放 | `IN_PROGRESS` | — | 任务预设在搜索区外留有边缘转场空间。场景、观测监控与手动投放联调通过。视觉触发的自主投放任务与规划器未实现 |
| M15 载荷与连接解耦 | 执行端启动配置、平台只读发现、连接 Schema 表单 | `DONE` | 2026-11-29 | 13 项仿真、64 项后端测试、前端构建及启动预览通过 |
| 搜索覆盖与视野遮挡修复 | 覆盖图元同步替换、RGB-D 遮挡裁剪与净空覆盖率 | `DONE` | 2026-11-30 | 14 项 PyBullet、13 项 M9/M15 测试、前端构建及 Chrome 像素检查通过 |
| M17 | 六机多障碍场景与视觉覆盖测绘 | `IN_PROGRESS` | — | 19 项仿真和 12 项后端测试通过，实测六机接入与四区预检 |
| M18 | 四层日志、任务现场包与一键诊断 | `DONE` | 2026-11-30 | 15 项专项测试、启动预览及最新任务诊断通过 |
| 六机运行故障修复 | 指令下发、覆盖遥测、物理状态读取与退出记录 | `DONE` | 2026-11-30 | 改前复现超时，改后 GUI 145 秒和最终无头 160 秒分别收到 116 / 143 条启动回执 |
| 执行时间轴回看 | 历史帧拖动、步进、播放与自动回实时 | `DONE` | 2026-11-30 | TypeScript、生产构建和时间线逻辑断言通过 |
| 回放档案 | 保存单个 JSON 与加载本地文件离线回放 | `DONE` | 2026-11-30 | TypeScript、生产构建和档案往返断言通过 |
| M21 | 异构搜索与物资投送调度 L1 效率优化 | `DONE` | 2026-11-30 | 四机扫描航程缩短 36.28%，定向回归 18 项通过 |
| M21_FIX1 | 缩短异构搜投初始规划耗时 | `DONE` | 2026-11-30 | `plan()` 实测 0.304 秒，M17／M9 共 9 项通过 |
| M22 | 系统总配置与分阶段超时 | `DONE` | 2026-11-30 | 15 项通过，启动预览显示后端配置路径 |
| PyBullet 相机异常退出修复 | 可见外环自交与单帧异常隔离 | `DONE` | 2026-11-30 | 19 项回归通过，1,667 个归档机位重算通过，六机 GUI 复跑越过原退出点 |
| 在线重规划冲突修复 | 区分执行图状态与微步进度 | `DONE` | 2026-11-30 | 30 项调度、API 与异构规划用例通过 |
| M24 | PX4 原生 MAVLink 直连适配器 | `DONE` | 2026-12-07 | UDP 飞控桩通过 8 项门禁和 3 项飞控专项，既有回归 12 项通过，外部 SITL 待联调 |
| M25_FIX1 | PX4 拒因、位置设定点、地面高度与显示锚定 | `IN_PROGRESS` | — | 四项修复已实现，进程内 MAVLink 专项 4 项通过。指定验收的本地端口绑定受限，待网络回归 |
| M26 | OS 主控台、集群认证、遥测隔离与单机控制 | `IN_PROGRESS` | — | PX4 双摇杆已接入，进程内 MAVLink 桩和前端构建通过。待 5× 跨进程回归、外部 SITL 与真机验收 |
| M27 | PX4 SSH 串口直连、局域网发现与 Ubuntu 机载部署 | `DONE` | 2026-12-08 | 本地飞控桩跑通 SSH 密码接入、TCP/UDP 发现，前端构建通过，真机台架待联调 |
| M28 | Tello 单机 Wi-Fi、室内光流和图传 | `DONE` | 2026-12-08 | 本地 UDP 飞控桩跑通发现、激活、L0、摇杆与图传管道，真机待首飞 |
| M28_FIX1 | Tello 控制、WS 遥控及图传断连恢复 | `DONE` | 2026-12-08 | M28／M26 共 16 项通过，前端类型检查、构建及红线扫描通过 |

## 2. 本阶段交付清单与架构落点

- M28 的 `plugins/drones/tello_adapter/config.py` 和清单注册室内适配器并提供 RJSF 配置 Schema。`tello_io.py` 管理 UDP 回执与状态帧。`plugin.py` 将状态帧积分为本地 ENU，映射到场地坐标并通过既有遥测绑定写入 WorldStore，同时将 L0 和摇杆转换为飞控指令。`video.py` 单独接收 UDP 图传、管理 ffmpeg 管道并缓存最近一帧 JPEG。
- 适配器通过 `DronePlugin.uses_task_flight_limits` 请求完整场地配置，用于校验原生起飞高度和自主直线返航。平台传递场景时兼容原有适配器的坐标变换契约。已激活且遥测在线的单机可在故障时请求急停重试。
- Tello 的地址、端口、图传及其他参数由配置模型提供默认值。`FleetManagementView.tsx` 按 Schema 的 `x-ump-advanced-config` 折叠手动配置。展开后显示实际默认值，手动接入若留空机号则采用 Schema 默认机号。
- M28 接入修复。 `tello_io.py` 通过事件循环的 socket 可读通知接收 UDP，遥测和视频复用同一个方法，兼容 Uvicorn 使用的 uvloop。 `plugin.py` 分别报告 SDK 握手回执超时和首帧遥测超时。
- M28 握手超时修复。`tello_io.py` 在 macOS 为默认 Tello 地址选取同网段的广播网卡，并将控制 socket 限定在该网卡。没有直连网段时，接入返回明确原因。`plugin.py` 让默认目标的扫描和接入共用本地 UDP 8889。
- M28 立即降落。`DronePlugin.supports_priority_land` 和 `default_manual_takeoff_altitude_m` 经机群状态传到控制台。Tello 默认起飞高度为 0.8 m。操控舱标题栏的「立即降落」绕过普通指令与悬停急停的等待。此时关闭虚拟摇杆会话，拒绝其他单步动作抢占降落。
- M28 真机遥控接管。`plugin.py` 用连续三帧离地低速遥测确认原生起飞，默认起飞无需等迟到 ACK。悬停原语的等待可直接取消，再由摇杆接管。`manual_control.py` 对被起降状态暂时拒绝的有效摇杆帧续租，仍不发送这类杆量。
- M28_FIX1 的 `tello_io.py` 让动作、摇杆和保活共享同一个已连接 UDP socket，控制回执也走 `receive_udp()`。`plugin.py` 从电量回执和落地遥测核验控制链路，再通过 `_publish()` 把故障和恢复状态写入 `WorldStore`。`video.py` 限制解码管道堆积，适配器在控制链路空闲时回收并重启退出的解码器。
- M28_FIX1 的 `manual_control.py` 分开计时摇杆零帧与 WS 释放，`ws_stream.py` 按当前会话所有者续租心跳。`VirtualRcPad.tsx` 在失焦时回中，断线时用零杆量重连。`SingleControlView.tsx` 给遥测恢复留 1.5 秒，并独立显示与清理轮询错误。明确开始全局任务时立即停用摇杆。
- `FleetManagementView.tsx` 与 `api/client.ts` 为发现结果提供通用的单行和批量接入激活。单机接入后直接打开单机控制，批量接入后进入激活状态页。 `virtualRc.ts` 与 `VirtualRcPad.tsx` 独立设置并保存水平、垂直、偏航速度上限，滑块和 1/2/3 预设即时更新现有摇杆会话。
- 桌面文件 `滨河科创园.geojson` 是虚构的 WGS84 地图样例，包含围栏、建筑、禁飞区、水系、道路和地标，共 63 个要素。

- M27 的 `config.py` 解析 SSH 地址，`ssh_serial_remote.py` 在 Ubuntu 上用标准库选串口、设波特率并转发原始字节。`ssh_tunnel.py` 管理本机 OpenSSH 进程和 stderr。`mavlink_io.py` 把 SSH、TCP、UDP 及本地串口字节交给同一 MAVLink 解析器。
- PX4 的 SSH 登录密码是适配器 Schema 的只写字段。RJSF 渲染密码框，机群表单提交后清空只写字段。平台使用完整配置连接，再将 Schema 中排除序列化的字段从机群档案移除。
- `drone_plugin.py` 定义 `DiscoveredDrone` 与可选 `discover()`。`plugins_api.py` 从注册表并发查询适配器，再补齐显示名和 ID。PX4 的 `discovery.py` 负责 MAVLink 心跳探测。`FleetManagementView.tsx` 允许修改机号和挑选结果，向已有接入入口透传配置，接着走待认证与激活。
- `docs/onboard_ubuntu/` 提供 NetworkManager 顺序轮询、Python 串口转发、两个 systemd 单元及中文台架手册。飞控心跳走 UDP 广播，遥测与控制走 TCP 或 SSH。

- `px4_mavlink_adapter` 向现有单机页面声明单步与速度控制能力。`plugin.py` 仲裁指令、摇杆与飞手接管，`mavlink_io.py` 将机体水平速度与转向转换为 PX4 本地 NED MAVLink 设定点，`telemetry.py` 记录航向新鲜度。平台通过 `DronePlugin` 查询可用条件，先校验围栏及控制权，再取消可抢占的单步指令。
- 单机操控舱在航点表单上方常显双圆形摇杆。未选机、当前适配器无遥控能力或遥测不可用时显示原因和禁用态。键位、指针与杆位模式在 `frontend/src/state/virtualRc.ts` 合成为速度控制帧。
- 集群管理表格通过 `FleetManagementView.tsx` 的列组和 `console.css` 的固定布局锁定各页签列宽。长端点和状态文字在各自单元格换行，窄屏仅表格区域横向滚动。
- M26_FIX1 顶栏由 `OsHeader.tsx` 提供，`HomePortal.tsx` 为默认视图，`FleetManagementView.tsx` 承接接入、认证、激活流程。任务视图保留标绘、任务编排、运行监控、动态调度与回放。`App.tsx` 保有 `useRun()`，模块切换无需重建任务 WebSocket。
- `SingleControlView.tsx` 提供结构化航点、仿真单步指令、机位到目标的地图引导线、跟随与相机预览。`VirtualRcPad.tsx` 提供两种杆位布局、限速、多键输入和指针摇杆。Cesium 与 Canvas 复用 `MapSurface` 和共享的 `sceneShapes()`。
- M26 的 `core/storage.py` 兼容迁移 SQLite 机群表，`core/fleet.py` 管理登记、认证、激活和断开。平台保留连接适配器，只有激活的适配器进入 `Platform.drones` 并向 `WorldStore` 写遥测。旧任务 WS 以当前激活机群过滤历史 WorldStore 中的实时快照。
- `core/manual_control.py` 管理逐步指令及最近 50 条记录、遥控会话和归零。全局任务与单机控制共用平台锁检查控制权。`validator.py` 复用活动场地的高度、围栏和禁飞区；`plugins_api.py` 和 `ws_stream.py` 暴露入口。
- `SimDroneAdapter` 经 HTTP 向两个独立仿真器转发摇杆帧。运动学仿真步进速度，PyBullet 更新位置和偏航参考并由 DSLPID 跟随。两端支持地面锁定、摇杆归中及断流看门狗。
- 控制台「集群管理」保留动态适配器表单，增加批量认证、激活和断开。激活机型按所宣告的能力显示单机控制、指令记录和急停。

- M25_FIX1 的 `telemetry.py` 接收按命令索引的 ACK、按消息编号拼接的飞控告警，并维护地面零偏。`mavlink_io.py` 在纯位置设定点中屏蔽三轴速度。`coords.py` 双向换算校准后的 AGL，`plugin.py` 将拒因写入指令失败回执，仅对地面上锁时发布的位姿使用锚点。M24 测试文件新增四个回归用例。

- M24 在 `plugins/drones/px4_mavlink_adapter/` 中新增模式 B 适配器。`plugin.yaml` 和 `config.py` 提供动态发现与中文配置表单，`mavlink_io.py` 负责非阻塞 TCP、UDP、POSIX 串口与 MAVLink v2 编解码，`telemetry.py` 归集飞控消息，`coords.py` 完成 NED、本地 ENU 和任务 ENU 之间的双向转换，`plugin.py` 编排飞行指令、发布遥测并维护终态缓存。
- MAVLink → 飞控状态 → 任务 ENU → `DroneState` → `WorldStore.update_telemetry`。下发时，任务 ENU 航点经反向投影转成本地 NED 设定点。`backend/tests/test_m24_px4_mavlink_adapter.py` 通过标准 UDP MAVLink 报文验证这条链路。
- `backend/pyproject.toml` 将 `pymavlink` 列为主依赖，插件注册时需要导入协议模块，依赖随平台安装可直接扫描清单。指定的 `ump` 环境已具备该依赖。

- [PlanGraph 与 GraphPatch 对比图](images/03_plan_graph_and_replan_patch.png)展示双机合法依赖、同机无序分叉，以及巡检插队、刹停确认和第 7 步续扫。

- [任务生命周期时序图](images/02_mission_lifecycle_sequence.png)沿 8 条生命线展示 4 个阶段与 18 个步骤，执行循环内标注周期 tick 与载荷包双通道。

- 插件开发文档配图见 [插件与微内核架构图](images/01_plugin_kernel_architecture.png)。图中展示 5 类插件槽位、6 个内核模块、三类数据流和执行端物理边界。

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
| `interfaces/drone_plugin.py`、`plugins/drones/sim_drone_adapter/plugin.py`、`sim_server/{flight,service}.py` | 执行端维护返航初位与航向。适配器读取遥测并支持免断连重对齐 |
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
| `backend/src/ump/core/storage.py`、`main.py`、`api/missions_api.py` | REST 地图和成功接入的机群档案写入 SQLite。初始化先恢复活动地图和对齐，再按档案接入机群。任务结束先写摘要，再淘汰旧运行，状态接口可从 SQLite 读取摘要 |
| `backend/src/ump/core/registry.py`、`core/http_planner.py`、`api/plugins_api.py` | 逐清单加载并向健康探针报告失败项。HTTP 规划器在扫描时获取配置 Schema，运行时通过现有规划器 ABC 向调度器交付执行图和补丁 |
| `backend/src/ump/core/scheduler.py`、`api/ws_stream.py`、`plugins/drones/sim_drone_adapter/plugin.py` | WebSocket 比较调度器图版本后按需复制和发送执行图。仿真适配器只向 `SimClock` 注入仿真时钟帧 |
| `backend/tests/test_m11_engineering_hardening.py` | 用临时 SQLite、测试适配器、本地 HTTP 服务及可控 WS 验证 M11 契约 |
| `sim_server/{flight,service,__main__}.py`、`pybullet_sim/{flight,wire}.py` | 按载荷上报原生能力，执行飞抵、悬停、投放、取消和急停。PyBullet 复用物理步进和接触检测 |
| `plugins/drones/sim_drone_adapter/plugin.py` | 递归对齐下发参数和回执中的坐标对象、二维多边形与高度，兼容 HTTP、WS 和对账的终态 |
| `plugins/tasks/search_and_inspect/plugin.py`、`plugins/planners/greedy_event_planner/plugin.py` | 编译任务项技能需求与循环开关，按单机技能和载荷匹配，在事件补丁中插单、续扫和迁移回环边 |
| `core/validator.py`、`core/scheduler.py`、`core/{models/plan_graph,plan_updates}.py` | 补齐同机预检、原生任务完成登记和运行中的回环边更新。核心代码通过已有接口驱动，动作名由插件和仿真器解析 |
| `backend/tests/test_m12_native_skills_and_dynamic_ops.py`、`simulators/pybullet_multirotor_sim/tests/test_flight_and_camera.py` | 验证双机 5× 网络闭环、重规划、持续巡逻和 PyBullet 投放 |
| `frontend/src/map/scene.ts`、`map/engines/{CesiumMapEngine,FlatEnuCanvasEngine}.ts` | 共享固定 ENU 网格边界和地面分层。Cesium 批绘网格、插值机体位姿、联动跟随机位并保留出现缺片的底图。Canvas 缓存米制网格路径 |
| `frontend/src/App.tsx`、`api/{client,useRun}.ts`、`types.ts` | 健康探针查到活动运行后先读取状态和图，再订阅实时世界、图和事件。会话存储按运行 ID 补充任务场地、机群和已有轨迹 |
| `frontend/src/components/{Dialogs,DroneCapabilities,ConsolePanels,TaskItemFields,DispatchCard,CameraPanel}.tsx` | 结构化机群连接、载荷与原生能力、外部任务项编辑、右键调度、单机监控操作和相机元数据 |
| `frontend/src/components/{MissionDrawer,Dialogs,FloatingPanel}.tsx`、`styles/console.css` | 场地与对齐弹窗、三个任务编排步骤、紧凑发射确认卡。抽屉占用独立布局空间，拖动面板限制在地图工作区 |
| `frontend/src/state/{usePresets,useAirspaceDraft,validationLocation}.ts` | 本地任务预设和文件编解码、活动地图草稿、预检问题到区块／表单控件／地图对象的定位 |
| `frontend/src/App.tsx`、`api/useRun.ts`、`components/ConsolePanels.tsx`、`map/` | 当前配置预检与发射，标绘快捷键和几何量，持久严重告警，执行节点依赖及回环徽标，选择节点后联动机体和航段 |
| `frontend/src/App.tsx`、`components/{MissionDrawer,Dialogs}.tsx` | 机群按飞行状态切换串行轮询频率。任务选择器显示完整插件目录，切换后重建任务表单、重新查询兼容插件并废止旧预检 |
| `frontend/src/map/{scene,engines/*}.ts` | 按场地和网格内容缓存覆盖形状。Cesium 绘制缓存独立于普通实体，并按每机遥测间隔插值 |
| `simulators/pybullet_multirotor_sim/src/pybullet_sim/{service,camera,flight}.py` | GUI 停地及返航时复用相机缓存，预览需求由物理线程按时隙处理。RTL 根据高度和距离选航段，水平转场与偏航可以并行 |
| `frontend/src/components/CameraPanel.tsx`、`pybullet_sim/{service,__main__}.py` | 面板串行取图并解码后换帧，相机内参独立低频读取。仿真器在后台观测之外按需采集预览帧 |
| `frontend/src/map/droneHeadingMarker.ts`、`map/engines/{CesiumMapEngine,FlatEnuCanvasEngine}.ts` | 共享二维三角箭头纹理。两个引擎分别以无人机 ENU 位置与偏航角绘制可选中的机位标记 |
| `simulators/pybullet_multirotor_sim/scenes/cargo_search_delivery_40x40.json`、`pybullet_sim/scene.py` | 定义 80×80 米飞行围栏、九个着色障碍和两个地面投放区。投放区仅渲染于仿真场景，导出地图保留静态地图字段 |
| `simulators/pybullet_multirotor_sim/scenes/cargo_search_40x40.preset.json` | 可导入控制台的视觉搜索预设，统计范围为中央 40×40 米，航线用活动地图的飞行围栏 |
| `simulators/pybullet_multirotor_sim/scenes/{cargo_search_dual_40x40,cargo_drop_dual_operator}.preset.json` | 双机南北分区搜索与预先指定点的双机模拟投送。两个预设分别复用前倾相机避障规划器和贪心事件规划器 |
| `pybullet_sim/gui.py`、`pybullet_sim/__main__.py` | 在物理主线程更新原生 GUI 跟随视角，处理机位切换及操作员手动卸货 |
| `pybullet_sim/{cargo,flight,camera,service}.py`、`sim_server/flight.py` | PyBullet 用控制 tick 更新挂载、切绳和物资触地，RGB-D 独立记录琥珀色地面标记。仿真器经 WebSocket 上报，两个仿真器的投放终态均提供 `landing_pose` |
| `launch.yaml`、`scripts/launch.py`、`pybullet_sim/{__main__,flight}.py` | 启动器校验逐机载荷并以 JSON 传给 PyBullet。物理机群先挂货箱，再通过 Wire 发布载荷与能力 |
| `sim_drone_adapter/plugin.py`、`main.py`、`api/plugins_api.py`、`frontend/src/{components/Dialogs.tsx,components/SchemaForm.tsx,types.ts}` | 平台用通用连接参数打开适配器，从 Wire 首帧读取状态。前端用插件 Schema 编辑连接参数，从遥测只读展示载荷和能力 |
| `plugins/{drones/sim_drone_adapter,monitors/cargo_delivery_monitor}/plugin.py` | 适配器统一转换观测与落地 ENU 坐标。显式选择的监控器通过 `KBDelta` 写入去重观测、投放结果与目标确认，并发布低电告警 |
| `plugins/monitors/{virtual_target_and_battery,cargo_delivery_monitor}/plugin.py` | 两种监控器处理 `drop_zone` 时使用至少 2.2 米的水平合并半径，覆盖琥珀靶心在不同视角下的定位偏差 |
| `simulators/pybullet_multirotor_sim/tests/test_cargo_delivery.py`、`backend/tests/test_m15_cargo_search_delivery.py` | 验证场地隐私、两处相机视线、货箱动力学、独立进程和操作员明确给定位置后的返航 |
| `frontend/src/map/scene.ts`、`engines/CesiumMapEngine.ts` | 维护覆盖网格顺序与高程。Cesium 使用单个同步 `Primitive`，Canvas 直接消费共享的形状顺序 |
| `pybullet_sim/{__main__,camera,camera_visibility}.py` | 启动时将场景障碍交给相机。深度反投影后用棱柱几何过滤候选格和目标，裁剪可见视野后经原有 Wire 遥测发送 |
| `core/scheduler.py`、`plugins/{drones/sim_drone_adapter,monitors/virtual_target_and_battery}/plugin.py` | 调度器发布任务地图障碍，适配器对齐 Wire 坐标，监控器按当前机位复核新格并经 `KBDelta` 累加，覆盖率以搜索净空面积计算 |
| `pybullet_sim/{__main__,flight}.py`、`scripts/launch.py`、`launch.yaml` | 将预设的逐机 ENU 初位传给独立仿真器。仿真器共用机群配置的起飞点校验，将初位写入返航原点与遥测 |
| `simulators/pybullet_multirotor_sim/scenes/survey_64x64.json`、`survey_6uav_64x64.preset.json` | 120×120 米围栏内布置 17 个障碍。控制台预设将中央 64×64 米分为四区，由四架相机机测绘，另两架留在地面 |
| `simulators/pybullet_multirotor_sim/tests/test_survey_scene.py`、`backend/tests/test_m17_survey.py` | 分别校验初位与 GUI 按键逻辑、预设数据与四条测绘执行链 |
| `scripts/launch.py` | 为每次启动分配会话目录，前台同步输出到终端、单服务日志和汇总日志，后台直写单服务日志 |
| `backend/src/ump/core/{logging_setup,recorder,scheduler}.py`、`ump/{main,api/missions_api}.py` | 后端启动配置日志，任务 API 传入插件 ID，调度器把指令阶段、逻辑时间和运行日志交给记录器 |
| `plugins/drones/sim_drone_adapter/plugin.py` | 沿用原 `cmd_id` 进行 HTTP 对账，保留原始 POST 异常和查询结果，记录取消、急停、断流及恢复 |
| `pybullet_sim/{__main__,service,flight}.py`、`sim_server/{__main__,service}.py` | 各仿真进程独立配置日志。PyBullet 记录关键路由、物理调用耗时及异常堆栈，运动学仿真记录拒绝和步进故障 |
| `pybullet_sim/{service,flight}.py`、`sim_drone_adapter/plugin.py`、`virtual_target_and_battery/plugin.py`、`core/scheduler.py` | 仿真端按连接发送新增覆盖观测并重读瞬态失败的机体状态。适配器复用指令 ID 重试并逐帧让出事件循环。监控器在工作线程计算覆盖。调度器分别记录停止原因和执行端回执 |
| `scripts/diagnose_run.py` | 从实验目录读取结论、配置、事件及指令，用 `cmd_id` 在指定启动会话中定位仿真日志 |
| `frontend/src/state/timelineHistory.ts`、`api/useRun.ts` | WebSocket 快照按运行进入时间线。缓冲共享轨迹、覆盖格和图引用，控制台读取实时数据或选中帧 |
| `frontend/src/components/{ConsolePanels,CameraPanel}.tsx`、`styles/console.css` | 时间轴滑块、步进、4 fps 播放和关键事件刻度，联动甘特图、监控及相机实时提示 |
| `frontend/src/App.tsx`、`map/{types,engines/CesiumMapEngine}.ts` | 展示取选中帧，顶部机群、急停和告警取实时数据。Cesium 回看即时定位，Canvas 沿用即时绘制 |
| `frontend/src/state/replayArchive.ts` | 定义 JSON V1，按对象引用合并共享池，校验并还原帧、全量事件和场地 |
| `frontend/src/api/useRun.ts`、`state/timelineHistory.ts` | 按需读取最新档案快照，切换在线与离线数据源，离线播放停在末帧 |
| `frontend/src/App.tsx`、`components/{ConsolePanels,CameraPanel}.tsx`、`styles/console.css` | 提供下载、文件选择与退出入口。离线地图只读、暂停机群轮询和相机取图，退出恢复真实场地和编辑界面 |
| `backend/src/ump/algorithms/fov_search.py` | 提供中心幅宽、末端收口和转场高度比较。按扫描段几何代价排列八种起扫组合，依次验证至首条可飞航线。技能从节点参数还原扫描和断点 |
| `backend/src/ump/algorithms/routing.py` | 用 Shapely Prepared Geometry 加速围栏和障碍物判交。Y 轴扫描的交换坐标空间也建立索引 |
| `plugins/monitors/coverage_gap_monitor/plugin.py` | 等整个搜索区或全部分区完成，再读取视觉覆盖率和轮次标记，通过 `KBDelta` 和事件请求运行期补看 |
| `plugins/planners/recon_confirm_delivery_planner/{plugin,visibility}.py` | 初始构链和联合视野复用按节点 ID 保存的扫描航线。合并进场和扫描可见性，分配共享盲区的补看点。投送机可提前进场，在 `DROP_PAYLOAD` 节点等待查证，故障移交沿用这条依赖 |
| `plugins/planners/cargo_search_delivery_planner/plugin.py` | 共用 L1 扫描与 2.5D 转场，为低高度首个扫描点显式接入垂直下降航段 |
| `ump.yaml`、`backend/src/ump/core/config.py` | 校验平台、调度、知识库和插件配置，合并环境变量并按规划器 ID 解析超时 |
| `backend/src/ump/core/{scheduler,world_store,event_bus,registry}.py` | 接收阶段预算、刹停时限、逻辑心跳与防抖阈值。注册 HTTP 规划器时解析客户端时限 |
| `backend/src/ump/{main,api/missions_api,api/plugins_api}.py` | 后端启动加载配置，任务启动时解析所选规划器预算，API 提供只读配置快照 |
| `launch.yaml`、`scripts/launch.py`、`docs/SYSTEM_CONFIG.md` | 将配置文件路径传给后端，记录字段、覆盖顺序和任务排障入口 |
| `pybullet_sim/{camera_visibility,camera}.py` | 用射线端点凸包构造可见条带，再裁去障碍阴影。外环计算失败时记录光心和朝向，RGB-D 帧、深度覆盖格及目标包仍沿原管线发布 |
| `core/scheduler.py`、`api/ws_stream.py` | 执行图节点状态及结构变化推进图版本。微步推进独立通知 WS 刷新，并按补丁涉及的飞机及任务项校验续飞断点 |

任务输入经 `Validator` 预检后交给 `PlannerPlugin`，初始图或补丁候选图通过输出校验后由调度器推进。遥测进入 `WorldStore`，监控插件和微步执行通过 `KBDelta` 回写，`EventBus` 将事件分发给记录器和调度器，触发事件再进入重规划队列。

## 3. 关键契约与运行入口快照

- M28 从仓库根目录运行 `./scripts/launch.py -c launch.tello.yaml`。后端 8000、前端 5173，使用 `realtime` 和 `experiments/tello_platform_state.db`。Tello 默认 `192.168.10.1`，SDK 控制 UDP 8889，本地状态 8890、图传 11111。 `UMP_TELLO_DISCOVER_HOST` 只覆盖扫描目标。
- `TelloDroneAdapter.bind_telemetry(*, clock, world_store)` 复用平台绑定。 `state_in_frame(frame)` 和 `update_frame(frame)` 对原始积分位姿及起飞点做刚体变换。 `fetch_camera_frame("rgb")` 返回 JPEG 字节和 `image/jpeg`。发现结果沿用 `DiscoveredDrone`，`POST /api/fleet/connect` 同时传 `auto_authenticate=true` 和 `auto_activate=true` 即可接入激活。
- M28_FIX1 的 `await TelloIO.request(message, timeout, *, idle_for=0.0, priority=False) -> bool` 在收到有效回执后返回 `True`，锁内复查空闲条件后跳过请求时返回 `False`。`priority=True` 供优先降落跳过电量冲刷，终态由落地遥测确认。REST 遥控 0.6 秒闲置后归零并释放。WS 自最后一次发给飞控的杆量计时 0.6 秒归零，自最后一帧有效遥控消息或 `ping` 计时 3.0 秒释放，随后关闭码为 `4409`。
- 对声明支持立即降落的已激活适配器，`POST /api/drones/{id}/commands` 的 `{"skill_name":"LAND"}` 走紧急分支，遥测过期时仍尝试发送。在全局任务中会中止涉及这架机的任务。HTTP 202 表示降落指令进入执行，终态从 `GET /api/drones/{id}/commands` 读取。
- M27 新接口 `DronePlugin.discover(*, timeout_sec: float = 2.5) -> list[DiscoveredDrone]` 默认返回空列表。`POST /api/fleet/discover` 的请求体可省略，支持 `timeout_sec`（0.5–10 秒）和 `plugin_ids`。发现结果的 `plugin_id`、`config` 连同用户填写的 `drone_id` 可直接送入 `POST /api/fleet/connect`。
- PX4 地址支持 `ssh://user@host` 和 `ssh://user@host:22/dev/ttyACM0?baud=921600`。真机沿用 `UMP_CLOCK_MODE=realtime`、后端 8000 和前端 5173。Ubuntu 转发入口为 `python3 /opt/ump-onboard/px4_mavlink_onboard.py --device auto --baud 921600`，默认 TCP 5760、UDP 广播 14550。Wi-Fi 单次检查用 `/opt/ump-onboard/wifi_roam_priority.sh --once`，环境选项为 `WIFI_IFACE`、`CHECK_INTERVAL_SEC` 与 `PREEMPT_HIGHER_PRIORITY`。安装命令见 `docs/onboard_ubuntu/README.md`。
- SSH 密码用现有接入 API 的 `config.ssh_password` 可选字符串传入。留空使用公钥。SSH 登录和机群认证各沿用自己的入口。

- M26_FIX1 的 `FleetDroneEntry` 补充 `authenticated_at` 与 `single_command_supported`。认证时间来自平台逻辑时钟。仿真和 PX4 适配器分别通过 `supports_single_commands` 与 `supports_manual_control` 声明能力。`manual_control_block_reason() -> str | None` 提供非零杆量的即时接管条件，`set_manual_control(forward_mps, right_mps, up_mps, yaw_rate_rps) -> bool` 保持原签名。批量接入复用模板配置或按适配器 Schema 对选定数值字段逐机递增。
- M26 使用既有启动命令和端口，后端默认 8000，前端默认 5173，运动学仿真默认 9200。新入口 `GET /api/fleet` 和 `POST /api/fleet/{connect,authenticate,activate,disconnect}` 返回 `list[FleetDroneEntry]`。接入支持 `drones` 或 `drone_ids` 加模板 `config`。认证动作支持 `approve`、`reject` 和 `revoke`。非空 `UMP_FLEET_AUTH_SECRET` 使用密钥核验，否则检查适配器在线及原语能力。
- `POST /api/drones/{id}/commands` 返回 202 和 `SingleCommandRecord`，GET 同一路径得到 `{active, commands}`。同前缀的 `/commands/cancel`、`/emergency_stop` 和 `/manual_control` 复用现有 API 模块。遥控 WS 为 `/ws/drones/{id}/control`，接收 `{type:"rc", ...}`／`{type:"ping"}`，每 80 ms 尝试推送 `{type:"snapshot", timestamp, telemetry, command}`。
- `DronePlugin.set_manual_control(forward_mps, right_mps, up_mps, yaw_rate_rps) -> bool` 提供可选实现。`supports_manual_control` 由适配器声明，当前由仿真适配器提供。执行端入口为 `POST /drones/{id}/manual_control`。

- M25_FIX1 沿用 M24 的调用签名和启动配置。模式切换、解锁收到本次命令的新拒绝 ACK 时返回 `status="FAILED"`，`error` 包含操作、MAV_RESULT 名称及最近 2 秒内可用的 PX4 告警文本。调度器把 `error` 传给节点失败原因，任务因此失败时，控制台沿用已有的 `failure_reason` 红色告警。

- M24 入口为 `px4_mavlink_adapter` / `Px4MavlinkAdapter(*, clock=None, world_store=None)`。`bind_telemetry(*, clock=None, world_store=None)` 复用平台注入接口，`connect(config, frame)` 等待首份可用遥测，`state_in_frame(frame) -> DroneState | None` 提供预检快照，`await update_frame(frame) -> DroneState | None` 重投影并刷新共享遥测。
- `execute_skill(cmd_id, skill_name, params, progress_cb)` 返回 `cmd_id/status/progress/result/error`，其中 `result.pose` 是任务 ENU。`cancel_skill(cmd_id, timeout_sec=3.0) -> bool` 以 480 ms 为最长刹停确认窗口，`emergency_stop(mode="HOVER" | "RTL")` 覆盖进行中的指令。默认 `connection_url=udpout:127.0.0.1:14540`，支持 `udpin`、`tcp`、`serial`。
- 用 `UMP_CLOCK_MODE=realtime UMP_AUTO_CONNECT_SIM=0 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m uvicorn ump.main:app --host 127.0.0.1 --port 8000` 启动。现有平台的 `realtime` 对应 `MonotonicClock`，`monotonic` 会被配置校验拒绝。通过 `POST /api/drones/connect` 的 `drones[].config.connection_url` 传入地址。连接参数、SITL 与卸桨台架说明见 [PX4 插件 README](../plugins/drones/px4_mavlink_adapter/README.md)。

- 时钟：`ClockProvider.now() -> float`、`time_scale() -> float`、`async sleep(logical_sec: float) -> None`。实现为 `MonotonicClock()` 与 `SimClock(scale: float = 1.0, *, extrapolate: bool = False)`。跨进程运行时传 `extrapolate=True`，M1 的手动时钟继续使用默认值。适配器收到仿真时钟帧后调用 `SimClock.update(sim_time: float, scale: float = 1.0) -> None`。
- 坐标：`GeoTransformer(frame: FrameConfig)`。接口为 `lla_to_enu(lat: float, lon: float, altitude: float) -> PointENU`、`enu_to_lla(point: PointENU) -> tuple[float, float, float]`（纬度、经度、高度），以及 `mocap_to_enu(point: PointENU) -> PointENU`、`enu_to_mocap(point: PointENU) -> PointENU`。PROJ 的 WGS-84 高度与原点使用同一椭球高基准，如输入来自 AMSL 源，转换边界需先统一高程基准。
- 注册：`PluginRegistry.scan(root: str | Path, *, strict: bool = True) -> list[PluginRegistration]`、`register(manifest: PluginManifest, plugin: Plugin) -> PluginRegistration`、`get(plugin_id: str) -> PluginRegistration`、`by_category(category: PluginCategory) -> list[PluginRegistration]`、`get_skill(skill_name: str) -> SkillPlugin | None`。注册条目含 `manifest`、`plugin`、`config_json_schema`。进程内插件入口为相对清单目录的 `module:Class`，入口类使用无参构造，异名实例可由调用端构造后编程式注册。
- 校验：`Validator(registry: PluginRegistry)`。入口为 `validate_mission(mission: MissionIR, kb: WorldKB, required_skills: Iterable[str] = (), *, in_flight: bool = False) -> ValidationResult`、`validate_graph(graph: PlanGraph, frame: FrameConfig, kb: WorldKB, *, mission: MissionIR | None = None) -> ValidationResult`，下发前调用 `prepare_execution(node: PlanNode, frame: FrameConfig, kb: WorldKB)`。结果为 `ok`、`issues[{code, location, message}]`、`skill_mapping[drone_id][skill_name]`。任务插件可通过 `MissionIR.custom_params["required_skills"]` 或 `SpatialTaskItem.metadata["required_skills"]` 声明静态技能需求。
- 知识库：`WorldStore(clock: ClockProvider, initial: WorldKB | None = None)`。异步入口为 `snapshot() -> WorldKB`、`apply_delta(delta: KBDelta) -> None`、`update_telemetry(state: DroneState, *, received_at: float | None = None) -> None`、`check_heartbeats() -> list[SystemEvent]`。收到真实遥测时更新一次，`received_at` 可指定同一逻辑时钟上的接收时刻。
- 事件和记录：`EventBus(clock: ClockProvider)` 的 `with subscribe() as queue` 返回 `asyncio.Queue[SystemEvent]`，`async publish(event: SystemEvent) -> bool` 返回是否已分发。按 `(source, event_type, dedup_key)` 防抖。 `ExperimentRecorder(clock: ClockProvider, root: str | Path = "experiments")` 提供 `start(run_id: str, config: dict[str, Any]) -> Path`、`record_event(event: SystemEvent) -> None`、`record_trajectories(kb: WorldKB) -> None`、`record_plan(stage, outcome, solve_time_ms, version, *, event_id=None, graph=None, patch=None, validation=None, reason=None)`、`finalize(final_state: str, failure_reason: str | None, kb: WorldKB) -> None`。
- 调度：`PlanScheduler(clock, world_store, event_bus, validator, drones: Mapping[str, DronePlugin], *, recorder: ExperimentRecorder | None = None, monitors: tuple[tuple[MonitorPlugin, BaseModel], ...] = (), tick_interval: float = 0.2, algorithm_timeout: float | None = None, replan_failure_policy: Literal["abort", "reject"] = "abort", task_plugin: TaskPlugin | None = None)`。异步入口为 `run(mission: MissionIR, planner: PlannerPlugin, config: BaseModel, *, run_id: str | None = None) -> SchedulerState`、`stop(mode: Literal["HOVER", "RTL"] = "HOVER") -> None`（提交急停事件，等待 `run()` 返回可观察收尾）、`on_payload_packet(drone_id: str, packet: dict[str, Any]) -> None`。可读 `state`、`last_validation`、`failure_reason` 和隔离副本 `active_graph: PlanGraph | None`。
- 插件衔接：`TaskPlugin.compile_mission(config, frame, drone_ids) -> MissionIR`，`evaluate_goal(mission, kb) -> tuple[bool, float, dict[str, Any]]`。`PlannerPlugin.plan(mission, kb, config) -> PlanGraph`、`replan(mission, kb, event, active_graph, config) -> GraphPatch | None` 均为同步函数。`SkillPlugin.compile_fallback(params, drone_state, resume_from: PartialProgress | None = None) -> list[dict[str, Any]]`，每步为 `{"skill_name": "GOTO", "params": {...}}` 等 L0 原语。`build_progress_delta(item_id, completed_steps, total_steps, completed_sub_cmds) -> KBDelta | None`。`MonitorPlugin.on_world_tick(kb, config)` 与 `on_payload_packet(drone_id, packet, kb, config)` 均为协程，返回 `tuple[KBDelta | None, list[SystemEvent]]`。
- 适配器衔接：`DronePlugin.connect(config, frame)`、`disconnect()`、`execute_skill(cmd_id, skill_name, params, progress_cb) -> dict[str, Any]`、`cancel_skill(cmd_id, timeout_sec: float = 3.0) -> bool`、`emergency_stop(mode = "HOVER")` 均为协程。`ProgressCallback = Callable[[float], Awaitable[None]]`。建议终态字典携带 `status` 和可选 `error`。`get_latest_state() -> DroneState` 与 `get_capabilities() -> tuple[list[str], list[str]]` 为同步方法。必选原语由 `L0_REQUIRED_SKILLS` 导出。
- 仿真启动命令为 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python -m sim_server --host 127.0.0.1 --port 9200 --time-scale 1.0`。这些参数可省略。默认 `--drones uav_1,uav_2`，初始点分别为 `(0,0,0)`、`(1,0,0)`。用 `--initial-positions '{"uav_2":[8,0,0]}'` 覆盖指定 ID，起飞点高度须为 0。仿真 CLI 通过参数配置。
- 平台默认从仓库的 `plugins/` 目录以 `strict=False` 加载插件。按机新建适配器，用 `bind_telemetry(*, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None` 接入平台时钟和知识库。`SimDroneAdapter` 的构造函数接受同名参数，`async connect(config: BaseModel, frame: FrameConfig) -> None` 等待首帧，`async disconnect() -> None` 关闭连接。连接后按 `drone_id` 传入 `PlanScheduler`。用 `registry.get_skill("PATROL_AREA").bind_clock(clock)` 让到访时间与平台共享时钟。
- 仿真端路由为 `GET /drones`、`POST /drones/{drone_id}/skill/execute`、`POST /drones/{drone_id}/skill/cancel`、`GET /drones/{drone_id}/skills/{cmd_id}`、`POST /drones/{drone_id}/emergency_stop` 和 `WS /ws/telemetry`。每机保留最近 200 条终态，查询活动指令和终态用同一路径。

| 插件 ID | 配置模型及字段 |
| :--- | :--- |
| `sim_drone_adapter` | `SimDroneConfig`，`base_url=http://127.0.0.1:9200`、`drone_id=uav_1`、`request_timeout_sec=2`、`reconnect_delay_sec=0.2`、`reconcile_interval_sec=2`、`command_timeout_sec=120`、`wire_geo_origin=None` |
| `search_and_inspect` | `SearchConfig`，`search_polygon=[]`、`search_altitude=3`、`inspection_points=[]`、`required_payloads=[]`、`continuous=False`。提供外部任务项时可省略搜索区域 |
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
| `POST /api/drones/connect` | 可选 `drone_ids` 或 `drones: [{drone_id, plugin_id?, config?}]`，另有 `plugin_id`、`frame`、`replace`。空对象连接默认机群 |
| `POST /api/missions/validate` | `{frame, drone_ids, task_plugin_id, task_config, planner_plugin_id, planner_config, monitors: [{plugin_id, config}]}` → `{ok, issues, skill_mapping, mission}` |
| `POST /api/missions/start` | 同预检请求，接受时返回 202 和 `{run_id}`，冲突返回 409，预检失败返回 422 和结构化详情 |
| `GET /api/missions/{run_id}` | `{run_id, state, active_graph, failure_reason, validation}` |
| `POST /api/missions/{run_id}/stop` | `{mode: "HOVER" 或 "RTL"}`，202 表示已提交急停 |
| `POST /api/missions/{run_id}/inject_event` | `SystemEvent`，可省略 ID、来源和时间戳。人工探测的载荷为 `{point: PointENU, target_id?, label?}`。`NEW_TASK_ITEM` 接受 `payload: SpatialTaskItem` 或 `payload: {item: SpatialTaskItem}`，启用重规划并默认用 `item_id` 防抖 |
| `WS /ws/missions/{run_id}` | 统一帧为 `{type, timestamp, data}`。世界快照 4 Hz；每次连接首次看到图或图版本变化时发送计划快照，附 `waypoints[node_id]`；事件或状态变化时发送 `event`、`log` |

### M6 地图、机群与任务入口

- `parse_external_map(data: dict[str, Any], *, map_id: str | None = None, name: str | None = None) -> ExternalMap`。接受 UMP Map JSON 或 `FeatureCollection`，GeoJSON 默认 WGS84，`crs: "ENU"` 表示坐标已是米制 ENU。转换时优先用 `frame.geo_origin`，缺省使用首个多边形顶点。多边形使用单外环，障碍物及高度保存在 `obstacles`，静态禁飞区由显式的 `frame.no_fly_zones` 决定。
- `FleetTransform` 与 `MocapTransform` 互为别名。`FrameConfig.fleet_transform` 与 `mocap_transform` 双向同步。`GeoTransformer.fleet_to_enu(point: PointENU) -> PointENU` 和 `enu_to_fleet(point: PointENU) -> PointENU` 处理平移和偏航。
- `TaskPlugin.compile_task(config, frame, drone_ids, items: Sequence[SpatialTaskItem] = ()) -> MissionIR` 可接收外部任务项。`SearchAndInspect` 在提供外部任务项时采用该列表，并继承规则所需载荷。示例贪心规划器的任务项执行类型为 `area` 与 `point`。其他类型需配套规划器。
- `PluginRegistry.planners_for_task(task_plugin_id, *, mode=None)` 查找兼容规划器。`PluginManifest.supported_tasks` 空列表表示支持所有任务类型。
- `DronePlugin.update_frame(frame) -> DroneState | None` 为异步原地对齐接口。`state_in_frame(frame) -> DroneState | None` 为预检投影接口。默认返回 `None`，平台在需要切换且适配器不支持原地对齐时重新连接。
- `UMP_MAPS_DIR` 指向启动扫描的 `.json` 与 `.geojson` 目录，缺省不扫描。先恢复 SQLite 地图，再加载目录中其余地图。
- `GET /api/maps` 列出地图，`GET /api/maps/active` 返回当前地图或 `null`。`POST /api/maps/import` 接收原始地图 JSON，可通过查询参数 `map_id`、`name` 覆盖标识。 `POST /api/maps/{map_id}/activate` 可传 `{fleet_transform}` 刷新机群对齐。
- `GET /api/plugins?task_id=...&mode=...` 按任务筛选规划器、按场地模式筛选插件。`POST /api/missions/validate` 和 `/start` 可省略 `frame`，使用平台当前地图的坐标配置，并可传 `items: list[SpatialTaskItem]`。规划器任务不匹配报 `INCOMPATIBLE_PLANNER_TASK`。
- `POST /api/drones/connect` 的 `replace: true` 缩编平台连接。仿真器调试接口 `POST /drones/{drone_id}/configure` 接受 `{initial_pose?, payloads?, battery_pct?}`，`POST /drones/configure` 接受 `{drones: [{drone_id, initial_pose?, payloads?, battery_pct?}], replace?}`。调试接口的批量 `replace` 会移除未列出的仿真实体，独立于平台连接列表。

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
- 后端沿用 `UMP_SIM_BASE_URL` 和默认接入方式。默认场景演示可在仿真器调试接口将 `uav_1` 初位设为 `{x: 0, y: -2.8, z: 0, yaw: 1.5708}`，选择单机搜索区 `[[0,-2],[6,-2],[6,0.9],[0,0.9]]`、高度 3 m、行距 1.8 m 和速度 2.8 m/s。任务载荷填 `rgbd_camera`，选择「目标发现与低电监控」，打开「启用 RGB-D 目标发现」并留空虚拟目标。
- 取图接口为 `GET /drones/{drone_id}/camera/{rgb,depth,info}`。前两项是 JPEG，后者为参数和仿真时间戳。WS 帧在原 Wire 字段旁增加可选 `payload_packets: [{drone_id, packet}]`，检测包用 `type="vision_detection"`、`label`、`pose`、`confidence`、`pixel_area` 上报。
- `Camera.capture(client, position, yaw, timestamp, *, observe=True)` 返回相机帧和观测包。若单帧的外环叠合抛出 `GEOSException`，该帧的 `camera_coverage.footprint` 为空数组，`ground_points` 仍为遮挡校验后的深度覆盖格。
- `DronePlugin.bind_payload_handler(handler: PayloadCallback) -> None` 为可选的适配器入口，回调签名为 `async (drone_id: str, packet: dict[str, Any]) -> None`。巡检的 `target_id` 由 `KBDelta.confirm_target_ids` 更新对应目标状态。
- `MonitorPlugin.default_payload_config(payloads: frozenset[str]) -> BaseModel | None` 可为实际参与机群提供默认载荷监控。内置 RGB-D 默认在地图标出观测，显式选用监控器并打开视觉发现可插入巡检。默认观测的 `requires_inspection=False`，任务可在正常完成搜索后结束。
- 「服务与连接」的单机按钮使用 `POST /api/drones/{drone_id}/recover` 和 `{action: "standby" | "RTL"}`。恢复待命只更新平台的 `manual_standby`，真实悬停位置保留。返航通过既有 `DronePlugin.emergency_stop("RTL")` 发送。任务执行中继续通过任务的悬停／返航急停按钮下发。
- `DronePlugin.operating_limits(frame: FrameConfig) -> FrameConfig | None` 以协程形式提供与任务 ENU 对齐的执行端边界。仿真适配器通过 `GET /world/export_map` 读取。越出执行端围栏时，REST 预检和启动请求返回 `OUTSIDE_OPERATING_GEOFENCE`。支持任务地图编辑和仿真场地边界独立管理。

### M9 相机、覆盖和避障规划入口

- 启动沿用 M3 的平台和 Vite 命令，以及 M8 的 `python -m pybullet_sim`。在「外部地图与空域」点「从仿真器导入地图」，在任务配置里选「前倾相机避障规划器」。顶部「相机」打开预览，支持 RGB、深度图和约 3 Hz 串行刷新。
- `DronePlugin` 的三个可选协程为 `fetch_camera_frame(kind: Literal["rgb", "depth"]) -> tuple[bytes, str] | None`、`fetch_camera_info() -> dict[str, Any] | None` 和 `fetch_world_map() -> dict[str, Any] | None`，默认均返回 `None`。
- `GET /api/drones/{drone_id}/camera/{rgb,depth}` 返回 JPEG，`GET /api/drones/{drone_id}/camera/info` 返回焦距、主点、FOV、下倾角和仿真时间戳。无相机返回 404，尚未取得首帧时返回 503。
- `POST /api/maps/import_from_sim` 接收可选请求体 `{map_id?, name?, activate?}`，默认自动激活并返回 `ExternalMap`。活动地图的障碍物通过 `MissionIR.custom_params["obstacles"]` 提供给规划器。PyBullet 遥测的可选 `home_pose` 提供任务 ENU 中的返航点。
- Wire `payload_packets` 中的 `camera_coverage` 每帧每机最多一条，含 `footprint`（空列表或至少三点的 ENU 外环）、`ground_points` 和 `cell_size_m`。任务 WS 的 `world_snapshot.blackboard` 含 `camera_footprints`、`covered_cells`、`coverage_cell_size_m`、`visual_coverage_ratio` 和 `map_obstacles`。`map_obstacles` 取自 `MissionIR.custom_params["obstacles"]`，默认 `[]`。覆盖率统计已见网格与搜索净空的相交面积。
- `Camera(pitch_deg, *, width=160, height=120, gui=False, obstacles=())` 在 PyBullet 进程内用场景障碍物初始化遮挡几何。后台采集仍用 `capture(client, position, yaw, timestamp, *, observe=True)`，预览传 `observe=False`。
- `fov_search_area` 注册 `FOV_SEARCH_AREA`，通过 `SearchParams` 指定多边形、飞行高度、相机参数、围栏及障碍物。 `fov_obstacle_planner` 支持 `search_and_inspect`，额外配置起飞高度、速度、巡检悬停时间和接管电量阈值。算法入口为 `fov_geometry(altitude, hfov_deg, vfov_deg, pitch_deg, overlap_ratio) -> FovGeometry` 与 `sweep_route(options: SearchParams, space: FlightSpace) -> list[Waypoint]`。

### M10 四旋翼仿真入口

- 在 `ump` 环境运行 `python -m pybullet_sim --port 9200 --drones uav_1,uav_2` 即启动无头仿真。加 `--gui` 启动原生窗口，可加 `--gui-shadows` 打开实时阴影。通过 `--drone-model cf2x|cf2p` 选择机型，默认 `cf2x`。
- RGB-D 参数为 `--camera-width 160 --camera-height 120 --camera-pitch-deg 45`。每机后台观测 `--camera-hz` 默认 GUI 为 2 Hz，DIRECT 为 3 Hz。`--preview-hz` 默认 10 Hz，限制仿真器额外的按需预览采集。每个控制 tick 最多采集一架，机群后台相机请求总频率超过 48 Hz 时按轮次分配采集机会。需要旧分辨率时传 `--camera-width 240 --camera-height 180`。
- `Fleet(scene, ids, *, model=DroneModel.CF2X, gui=False, gui_shadows=False, drone_payloads: Mapping[str, Sequence[str]] | None = None)` 由物理主线程持有，`step() -> list[dict[str, Any]]` 推进一次 48 Hz 控制并返回本 tick 的货箱落地包，Aviary 内推进 5 次 240 Hz 物理。仿真器调试接口的 HTTP 配置仍通过队列交接。Wire 的 `sim_time` 为控制 tick 除以 48，`time_scale` 保持 1.0。
- 任务运行中仍通过 `POST /api/missions/{run_id}/stop` 发悬停或返航急停。任务收尾并进入 `ABORTED` 后，控制台「返航」依据 `GET /api/drones` 重新筛选参与机群中悬停且无活动指令的无人机，分别以 `POST /api/drones/{drone_id}/recover` 下发 `{"action":"RTL"}`。任务记录保留中止状态。

### M11 后端配置和健康探针

- `UMP_DB_PATH` 默认是 `UMP_EXPERIMENTS_DIR/platform_state.db`，其中实验目录默认指向仓库的 `experiments/`。设置 `UMP_DB_PATH=:memory:` 时三个状态表随平台实例释放。自动接入开关仍为 `UMP_AUTO_CONNECT_SIM`。启用后优先按保存的机群档案重连，档案为空时使用默认环境变量配置。
- `UMP_CLOCK_MODE=sim|realtime` 默认 `sim`，分别使用外推 `SimClock` 与 `MonotonicClock`。当适配器 Schema 声明 `base_url` 且连接配置中未填写时，后端使用 `UMP_SIM_BASE_URL`，默认 `http://127.0.0.1:9200`。
- `GET /api/healthz` 返回 `status`、`clock_mode`、`online_drones`、`total_drones`、`active_run_id`、`loaded_plugins` 和 `plugin_errors`。探针按心跳统计在线状态。每个插件加载错误含 `path`、`plugin_id`、`error`，有加载错误时状态为 `degraded`。
- HTTP 规划器清单使用 `category: planner`、`runtime: http`、`endpoint` 和可选的 `timeout_sec`（默认 5 秒）。同步代理直连 `GET /schema` 取 JSON Schema，`POST /plan` 接收 `{mission, kb, config}` 并返回 `PlanGraph`，`POST /replan` 另接收 `event` 和 `active_graph` 并返回 `GraphPatch`。204 或 JSON `null` 表示无补丁。远端 Schema 直接进入 `GET /api/plugins` 的 `config_json_schema`。
- `GET /api/missions/{run_id}` 对内存里的运行提供完整状态，对 SQLite 历史提供同结构的摘要，`active_graph` 与 `validation` 为 `null`。已淘汰或重启前的运行支持此查询。

### M12 原生动作与运行期任务

- PyBullet 通过 `--drone-payloads` 在启动时挂载货箱，调试脚本可直接使用仿真器的 `POST /drones/{drone_id}/configure` 补货或重配。指定的载荷列表会替换该机原列表，可同时保留相机。运动学仿真器可通过其调试接口设置模拟载荷。
- `DROP_PAYLOAD` 参数为 `{point: {x, y, z, yaw?}, duration?: 1.0, speed?: 4.0, payload_name?: "cargo_dropper"}`。悬停时间是逻辑秒，速度单位 m/s。终态 `result` 含 `dropped`、`payload_name` 和 `drop_pose`。平台侧的点使用任务 ENU，仿真端的点使用 Wire ENU。
- 运动学仿真可通过 `--geofence-bounds MIN_X MIN_Y MAX_X MAX_Y` 和 `--max-altitude MAX_ALTITUDE` 设置 Wire ENU 的矩形边界和限高。配置后，`GOTO` 与投放共享目标点校验。省略参数时沿用运动学仿真原有活动范围，由平台继续校验任务围栏。PyBullet 使用场地文件的围栏与限高。
- 外部任务项使用 `metadata.native_skill` 指定原生动作，`metadata.skill_params` 可覆盖默认 `point` 或补充动作参数，载荷要求填 `required_payloads`。运行中沿用 `POST /api/missions/{run_id}/inject_event` 的 `NEW_TASK_ITEM` 入口。贪心规划器按 `priority >= 2` 抢占，普通任务接到执行链末尾。
- `PlanNode.repeat_in_loop: bool = True` 控制回环重置。 `GraphPatch.loop_target_updates: dict[str, str | None]` 支持对现有节点调整回环边，按 `base_version` 校验并提交。

### M13 前端运行入口

- 开发启动沿用 M3 命令，5× 运动学仿真、后端和 Vite 默认分别使用 9200、8000 和 5173 端口。生产构建在 `frontend/` 运行 `npm run build`。
- `api.healthz()` 读时钟模式、在线机群统计、插件加载结果和活动运行 ID。`useRun().begin(id, droneIds?, status?)` 用 REST 状态初始化执行图，随后从任务 WebSocket 读取实时遥测和含航点的图。
- `api.connect({ drones, replace })` 每行传 `drone_id`，以及选填的 `plugin_id` 和 `config`。省略 `drones` 时连接默认机群。选中适配器后，连接表单按它的 Schema 渲染参数。机位、返航点、载荷与能力在 `GET /api/drones` 中随遥测更新。
- `api.cameraInfo(droneId, signal)` 读取分辨率、水平和垂直 FOV、下倾角及相机帧时间戳。监控读取 `world.blackboard.visual_coverage_ratio`，支持按区域的映射和整体数值。
- 右键目标提交 `TARGET_DETECTED` 的 `{point, label}`，动态插单提交 `NEW_TASK_ITEM` 的 `{item}`。普通优先级为 1，紧急优先级为 10。原生动作和参数沿用 `metadata.native_skill` 与 `metadata.skill_params`。

### M14 地面站工作入口

- 启动命令沿用 M3 和 M13。顶栏「场地与对齐」管理地图及刚体变换，「任务编排」打开非模态抽屉。首次点击「启动任务」执行当前配置预检，配置通过后再点开确认卡。确认后调用 `POST /api/missions/start`，后端继续执行启动前校验。
- `useAirspaceDraft(active)` 维护当前活动地图的修订 ID、名称和草稿 `Frame`，保存时通过 `POST /api/maps/import` 和 `POST /api/maps/{map_id}/activate` 提交。内联场地直接修改浏览器中的 `Frame`。
- 任务预设使用 `localStorage['ump-mission-presets']`。每条记录和导出的文件均为 `{name, setup}`，`setup` 包含任务、规划、监控参数、外部项及参与机号。初始化仍读取旧的 `ump-mission-setup`，导入也接受旧结构的任务请求 JSON。
- 执行图节点读取 `depends_on`、`loop_target_node_id` 与 `repeat_in_loop`，任务 WS 提供的航点用于地图高亮。急停继续走原任务接口，`CRITICAL` 事件和运行失败原因显示在地图顶部。

### M14_FIX1 返航和任务选择

- 任务 WebSocket 继续间隔约 250 ms 推送世界快照。任务结束后，`GET /api/drones` 在机群运动或在空时每 240 ms 刷新，稳定待命后恢复 2000 ms。自动轮询和手动刷新共享进行中的请求。
- 编排第一步用 `GET /api/plugins` 刷新目录。切换任务后使用 `GET /api/plugins?task_id=...&mode=...` 更新兼容规划器与监控器，配置表单由对应插件 Schema 重新挂载。
- PyBullet 启动方式沿用 M10。GUI 和 DIRECT 模式下，`GET /drones/{drone_id}/camera/rgb|depth` 返回当前缓存帧并请求后续刷新，`/camera/info` 只读当前帧信息。物理主线程继续拥有 Bullet 资源。
- 相机浮窗显示且启用实时刷新时，`CameraPanel` 每秒最多发出约 8 次串行取图请求，元数据约每秒读一次。暂停后保留画面，切换无人机或通道时可单独获取新画面。
- Canvas ENU 平面和 Cesium 顶栏切换后的 2D 模式均使用 24 px 机位箭头，读取已有 `Drone.pose`。箭头中心随水平位置移动，尖端随偏航角旋转，点击沿用原机位选中入口。

### M15 仿真场地与控制台演示

在仓库根目录用 `ump` 环境一键启动单机投送场景、后端和前端。

```bash
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python scripts/launch.py --preset cargo_delivery_single
```

1. 加 `--headless` 可无头运行。仿真器默认在 `127.0.0.1:9200`，控制台在 `http://127.0.0.1:5173`。`uav_1` 随预设挂载相机和货箱。连接后打开「场地与对齐」，点击「从仿真器导入地图」。需从南侧起飞坪演示时，可在仿真器调试接口设置初位 `(0, -16, 0)`。
2. 在「任务编排」用「导入任务配置」载入 `simulators/pybullet_multirotor_sim/scenes/cargo_search_40x40.preset.json`，以 `uav_1` 搜索中央区域。预设选择「搜索区与点巡检」和「前倾相机避障规划器」。投送监控登记标记，通用监控统计相机覆盖。顶部「相机」可切换 RGB 或深度图。
3. 演示物理投放时，操作员提前指定投放点。现有「贪心事件规划器」可按 M12 的外部点任务项下发 `DROP_PAYLOAD`。在地图工具栏选点并设置高度、原生动作和 `cargo_dropper` 载荷。从与投放点同侧的无遮挡位置起飞，供现有规划器直接飞抵并返航。该演示使用操作员填写的点，视觉观测只在任务视图中显示。

- 私有场景字段为 `drop_zones: [{zone_id, name, polygon}]` 与 `targets`。`GET /world/export_map` 只含 `map_id`、`name`、`crs`、`frame`、`obstacles`。
- 飞行围栏由场景 JSON 的 `frame.geofence_polygon` 定义，范围为东、北各 −40 到 40 米。搜索边界由任务预设的 `task_config.search_polygon` 定义，范围为东、北各 −20 到 20 米。保持活动地图的外圈围栏，使扫描从边缘外接入并在外圈转场。
- PyBullet 原生窗口默认跟随第一架无人机。数字键 `1`–`9` 按当前机群顺序切换，`0` 回全场视角，Ctrl 加鼠标拖动可旋转，滚轮可缩放。跟随继续使用用户调整后的角度和距离。
- 在 PyBullet 窗口中选中已挂货的无人机，等它完成当前指令并停稳悬停后按 `U`，从当前机位手动卸下模拟货箱。`Fleet.unload_at_hover(drone_id: str)` 复用原生 `DROP_PAYLOAD` 的悬停、切绳及落地遥测，一箱卸完后可通过机群重配挂新箱。
- PyBullet 的物理投放终态含 `landing_pose`、`in_drop_zone`、`zone_id`。遥测发出 `cargo_dropped`，其中 `pose` 为落地位置，`drop_pose` 为切绳时机位。`world_snapshot.blackboard.cargo_drops` 以机号索引最近的投放结果。场地的 `drop_zones` 用于判定落点是否命中。运动学仿真以投放点的水平位置及 `z=0` 返回估计落点。

### M15 双机搜索与指定点投送

1. 一键启动使用 `python scripts/launch.py --preset cargo_delivery`，两架机均挂载相机和货箱。需要使用南北两处起飞坪时，在仿真器调试接口把初位设为 `uav_1 (0,-16,0)` 与 `uav_2 (0,22,0)`。若后端已有不同的保存机群，可在「服务与连接」勾选「替换当前机群」，再点「连接默认仿真机群」。
2. 在「任务编排 → 导入任务配置」选 `cargo_search_dual_40x40.preset.json`。南北各 800 m²，分别分配给两架机。搜索路径按相机近边视场排航带并用 A* 绕障。单机对照用 `cargo_search_40x40.preset.json`。
3. 模拟投送选 `cargo_drop_dual_operator.preset.json`。该文件明确给出两个开阔演示点，每架机执行 `TAKEOFF → DROP_PAYLOAD → RTL`。点位由任务项给定，落地只结束返航动作。视觉观测只写入知识库。两处演示点与场景中的视觉投放区独立，箱子落地可用 `landing_pose` 验证。

### 启动载荷与只读接入

- `launch.yaml` 的 `simulator.pybullet.presets.<预设>.drone_payloads` 按机设置载荷，预设的映射整体覆盖通用项。省略某机时由 PyBullet 使用 `["rgbd_camera"]`，配置空列表可卸除该机的默认相机。添加 `cargo_dropper` 会挂载物理货箱，并从第一帧遥测上报 `DROP_PAYLOAD`。
- 单独启动 PyBullet 可用 `python -m pybullet_sim --drones uav_1,uav_2 --drone-payloads '{"uav_1":["rgbd_camera","cargo_dropper"]}'`。用 `python scripts/launch.py --preset cargo_delivery --dry-run` 可预览逐机载荷、投送机及最终启动参数。
- `SimDroneAdapter.connect(config, frame)` 先用 Wire `GET /drones` 检查机号，再等待 `WS /ws/telemetry` 的首帧。请求不存在的机号时，`POST /api/drones/connect` 返回 HTTP 422 和 `执行端未找到无人机 <机号>`。

### M17 六机场景与测绘入口

- 仓库根目录运行 `./scripts/launch.py --preset survey_6uav`，默认仿真器、后端、前端端口依次为 9200、8000、5173。已有机群档案时，可在控制台勾选「替换当前机群」后连接默认六机。
- 在「场地与对齐」导入仿真地图，再在「任务编排」导入 `simulators/pybullet_multirotor_sim/scenes/survey_6uav_64x64.preset.json`。预设以 `search_and_inspect` 编译区域，以 `fov_obstacle_planner` 规划航线，通过 `virtual_target_and_battery` 累计覆盖格。
- `Fleet(..., initial_positions=...)` 和 `python -m pybullet_sim --drones scout_1 --initial-positions '{"scout_1":[-20,-40,0]}'` 接收逐机的 `[x, y, z]`，单位为 ENU 米且 `z=0`。省略某架机的初位时，沿用原起飞点分配规则。GUI 的 `1`–`6` 按预设机群顺序跟随，`0` 切换全景。

### M18 日志与排障入口

- `./scripts/launch.py` 和 `./scripts/launch.py --bg` 都将服务日志写到 `experiments/logs/<YYYYMMDD_HHMMSS>/`，`latest` 指向最近启动。前台另写 `combined.log`，保留服务名前缀。`--dry-run` 可预览目录及文件名。
- 后端进程用 `UMP_LOG_LEVEL` 调整控制台级别，仿真器用 `UMP_SIM_LOG_LEVEL`。默认 `INFO`，另支持 `DEBUG`、`WARNING`、`ERROR`。`httpx` 在后端使用 `DEBUG` 时放开，其余级别默认为 `WARNING`。
- `ExperimentRecorder.runtime_log() -> Iterator[None]` 作为上下文管理器挂载并关闭文件处理器。`record_command(record: dict[str, Any]) -> None` 自动补齐 `ClockProvider.now()`。`PlanScheduler.run(..., *, run_id=None, planner_plugin_id=None, monitor_plugin_ids=None)` 接受可选的归档标签，原调用仍有效。
- `./scripts/diagnose_run.py [实验目录或 run_id] [--session 启动会话目录]` 默认选 `experiments/` 的最新任务和 `experiments/logs/latest`。查历史故障时可用 `--session experiments/logs/<YYYYMMDD_HHMMSS>` 指定当时的会话。
- `PlanScheduler.stop(mode="HOVER", *, source="operator")` 默认记录操作员急停。平台收尾传入 `source="shutdown"`，事件带 `requested_by`。`commands.jsonl` 的 `EMERGENCY_HOVER_UNCONFIRMED` / `EMERGENCY_RTL_UNCONFIRMED` 表示执行端未确认，原指令仍可按 ID 对账。

### 执行时间轴回看入口

- `useRun()` 提供 `history`、`playbackIndex: number | null`、`playing` 与 `seek(index: number)`、`togglePlayback()`、`returnToLive()`。`null` 跟随最新帧，事件刻度定位到首个时间戳不早于该事件的帧。切到末帧立即回实时。
- `recordFrame(history, world, plan, nodeRoutes)` 保存 `timestamp`、`elapsedSec`、轻量 `world`、最近收到的图及航段引用、`trackCounts`、`coveredCellCount`。`restoreWorld(frame)` 和 `restoreTracks(frame, tracks, trackDropped)` 用截止长度还原地图数据。控制用 `liveWorld`、`livePlan` 和 `liveEvents`，`MapSceneSnapshot.instantPose` 由回看状态驱动。
- 运行和构建沿用 M13 前端入口。现有 `/ws/missions/{run_id}` 供给帧与事件，服务地址和端口沿用当前配置。

### 单文件离线回放入口

- `serializeReplayArchive(input): ReplayArchiveV1` 接受时间线、全量事件、运行状态、ISO 保存时间及场地上下文。输出 `schema_version: 1`，帧用索引引用 `plans`、`node_routes_pool`、`covered_pools`，轨迹由 `tracks`、`track_dropped` 和逐帧截止长度还原。
- `parseReplayArchive(raw: unknown)` 校验版本、帧与共享池范围，返回 `{ timeline, events, runId, log, frame, obstacles, items, clockMode?, mapName? }`。没有计划或覆盖池时相应索引为 `null`，有覆盖池时只取该帧的前缀。
- `useRun().snapshotForArchive()` 直接读取最新时间线与全量事件。`loadReplay(timeline, events, runId, log)` 断开旧任务订阅并停到末帧，`exitReplay()` 清空离线状态。`seekFrame(history, index, { allowLive: false })` 将下标限制在档案帧范围内。

### M21 搜投规划与联合覆盖入口

- `fov_geometry(altitude, hfov_deg, vfov_deg, pitch_deg, overlap_ratio, *, swath_mode="near")` 默认按近边宽度计算。`choose_best_sweep_options(base, entry_xy, exit_xy=None) -> SearchParams` 选定轴向、行序和首行方向。两个搜投规划器共用中心幅宽和收口规则。
- `efficient_search_route(base, entry_xy, exit_xy=None) -> tuple[SearchParams, list[Waypoint]]` 同时返回 L1 参数和已验证的航线。异构规划器仅在单次 `plan()` 内按搜索节点 ID 复用航线，重规划仍从技能参数生成航线。
- `find_joint_static_occluded_cells(area_polygons, routes, altitude, camera, obstacles, *, grid_step_m=1.5, sample_spacing_m=2.0, route_altitudes=None)` 返回全场未见的去重网格。规划器传入各航点实际高度，整条航线同高时可用公共 `altitude`。
- 运行期覆盖监控先读 `blackboard["task_area_expected_parts"][area_id]`，缺省时根据机群相机与投送载荷推导。区域自身的完成标记可直接通过门槛。异构预设入口为 `./scripts/launch.py --preset recon_delivery_6uav`，默认仿真器、后端、前端端口依次为 9200、8000、5173。

### M22 配置入口

- `load_system_config(config_path: str | Path | None = None, *, root: Path | None = None) -> tuple[SystemConfig, Path | None]` 按显式路径、`UMP_CONFIG_PATH`、仓库 `ump.yaml` 的顺序选一份 YAML。环境变量覆盖文件中的平台和全局预算字段。配置手册见 [SYSTEM_CONFIG.md](SYSTEM_CONFIG.md)。
- `GET /api/config` 返回 `{config_path, config}`。默认平台任务用 15 秒初始规划预算与 5 秒在线重规划预算。`SystemConfig.resolve_planner_timeouts(id)` 返回应用插件覆盖后的两个值，`resolve_http_planner_timeout(id, manifest_timeout_sec)` 解析远端客户端时限。
- 直接构造 `PlanScheduler(..., plan_timeout=None, replan_timeout=None, cancel_timeout=3.0)` 时，未提供的阶段预算回退到 `algorithm_timeout`，默认 5 秒。`WorldStore(..., heartbeat_timeout=3.0)` 和 `EventBus(..., debounce_seconds=1.0)` 使用逻辑秒。`PluginRegistry.scan(..., http_timeout_resolver=None)` 沿用清单超时。
- `PlanScheduler.graph_version` 是补丁比对的执行图版本。`graph_stream_revision` 返回 `(graph_version, microstep_revision)`，供 `/ws/missions/{run_id}` 判断是否发送新的 `plan_graph`，其消息结构沿用当前 Wire。重试耗尽时发布含原事件 ID 和原因的 `PATCH_REJECTED`，任务继续当前有效计划。

## 4. 解耦与红线合规自检

- M28_FIX1 的 AST 与前端文本扫描共核对 35 个后端模块、29 个插件模块、18 个仿真器 Python 模块及 39 个前端源文件。① 仿真器与后端／插件无互相导入。② 后端无具体插件导入。③ 原有机体系到 ENU 的换算边界沿用。④ 新增超时与重试沿用逻辑时钟，`time.time()` 零命中。⑤ 遥测通过 `WorldStore` 发布，规划快照与 `KBDelta` 路径沿用。⑥ 前端继续使用通用适配器能力与配置 Schema，Tello 字符串零命中。Pydantic v1 调用零命中，HTTP 响应的 `.json()` 按客户端解码调用核对。
- M28 静态扫描通过。① Tello 插件不导入仿真器，飞控通信走标准库 UDP。② 后端经注册表和 `DronePlugin` 获取适配器，核心无具体插件导入。③ 状态与指令边界做机体系和 ENU 转换。④ 遥测、积分、保活、看门狗和超时使用 ClockProvider，扫描未发现 `time.time()`。⑤ 向 WorldStore 发布强类型遥测，规划知识库沿用 `KBDelta`。⑥ 前端无 Tello 字符串，配置与发现走通用 Schema 和 API。Pydantic 沿用 v2，零新增 Python 第三方依赖。
- M27 六条红线自检：① SSH、TCP 与 UDP 仅传输字节，无仿真器互相导入。② 核心/API 仅经注册表与 DronePlugin 调用，无具体插件或 pymavlink 导入。③ 坐标转换继续由适配器处理，发现结果不传坐标。④ 网络探测和串口 I/O 使用单调超时，业务时钟继续注入。⑤ 机群认证和激活沿用原 WorldStore 与 KBDelta 契约。⑥ 前端按统一发现响应渲染，手动配置用已有 Schema，插件 ID 扫描零命中。PX4 目录中 `time.time()` 和 Pydantic v1 调用扫描零命中。
- SSH 密码接入延续上述红线。密码用 Pydantic v2 的 `SecretStr`，登录通过本机套接字供 OpenSSH 一次读取。前端扫描 PX4 插件 ID 和 `ssh_password` 字段名均零命中。

- PX4 摇杆沿用注册表、四路由、`DronePlugin`、WorldStore 与 KBDelta 契约。平台继续用 ENU 和既有 RJSF Schema，NED 转换收敛在 PX4 插件内。对修改的 Python 模块静态搜索无跨层导入、`time.time()` 及 Pydantic v1 方法，摇杆断流用注入的实时时钟判断，零新增依赖。
- M26_FIX1 保留注册表与四个路由模块，地图预览只用 ENU。静态搜索双向跨层导入、`time.time()` 和 Pydantic v1 写法均为零。RJSF 从现有 Schema 生成配置表单。仿真器与适配器继续经 HTTP/WS 交互，任务 KBDelta 契约及 M25_FIX1 在途补丁保留。
- M26 静态搜索双向跨层导入、`time.time()` 和 Pydantic v1 写法均为零。仿真与适配器经 HTTP/WS 通信，平台通过注册表与 `DronePlugin` 交互。航点及世界遥测使用 ENU／AGL，摇杆按机体水平系转换。平台时间来自注入时钟，世界快照隔离复制，原有任务增量仍经 `KBDelta`。适配器表单复用 `config_json_schema` 与 RJSF。路由仍为 4 个模块，零新增依赖。M25_FIX1 的适配器及测试补丁保留。

- M25_FIX1 扫描 5 个插件 Python 模块，仿真器导入、`time.time()` 及 Pydantic v1 调用均为零。ACK 与告警时刻取注入时钟，飞控预流沿用实际秒。NED 与高度偏差换算限于适配器，沿用注册发现、`WorldStore.update_telemetry` 与现有配置 Schema。`git status --short -- backend/src/ump frontend` 无输出。审查账本已有工作区差异，本阶段未编辑。

- M24 逐项自检。① 新插件只接收 MAVLink 字节流，AST 扫描零仿真器导入。② 内核与 API 仍经清单和 `DronePlugin` 交互，`backend/src/ump/` 零改动。③ 任务接口与 `WorldStore` 全部接收 ENU，NED 和地理坐标在插件内换算。④ 心跳时间戳、逻辑超时、定时悬停沿用 `ClockProvider`，AST 扫描零 `time.time()` 和 `SimClock.update(...)`，硬件协议频率与预流使用事件循环的实际秒。⑤ 遥测仅通过 `WorldStore.update_telemetry` 更新，无 `WorldKB` 原地修改。⑥ 配置由清单注册的 Pydantic v2 Schema 提供，`frontend/` 零改动，AST 扫描零 Pydantic v1 调用。

- [x] 相机异常退出修复位于独立仿真器，几何仍使用米制 ENU（红线 1、3）。接口、控制 tick、后端注册和知识库增量沿用原入口，前端继续使用动态 Schema（红线 2、4、5、6）。Pydantic v2 模型和依赖清单沿用当前版本。
- [x] 重规划冲突修复只使用通用执行图、调度状态和 WS 流。生产文件 AST 检查无跨层、具体插件导入、直接墙钟和 Pydantic v1 导入（红线 1、2、4）。坐标、知识库增量和动态 Schema 沿用原入口（红线 3、5、6）。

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
- [x] M11 用 Python AST 扫描双向跨层导入、具体插件导入、越界坐标转换调用、直接墙钟、插件原地写 `kb`、前端插件 ID 硬编码和 Pydantic v1 写法，七项均为零命中。远程代理只序列化调度器提供的 ENU 快照，执行图和补丁继续通过原校验。健康探针读取知识库快照，Schema 仍由前端动态消费。
- [x] M12 用 Python AST 和 `rg` 扫描上述七项，均零命中。路径转换位于适配器，规划器读取隔离快照，原生完成标记经 `KBDelta` 写入。前端沿用现有表单 Schema 和事件接口，依赖清单无差异。
- [x] M13 的红线 1、2、4、5 与 Pydantic v2 沿用 M12 基线。本轮业务位姿、拾取结果、事件坐标均为 ENU（红线 3）。适配器和扩展配置来自插件清单及 JSON Schema，载荷和原生动作候选来自在线机群状态（红线 6）。对 `frontend/src` 的具体插件 ID、插件配置键和自定义动作／载荷名静态扫描零命中。
- [x] M14 仅更新前端和交接文档，红线 1、2、4、5 和 Pydantic v2 沿用兼容基线。标绘长度与闭合面积按 ENU 平面计算（红线 3）。任务、规划、监控与适配器设置继续消费实时插件清单和 JSON Schema，前端插件 ID、插件专用配置键和自定义动作／载荷名扫描零命中（红线 6）。
- [x] M14_FIX1 的仿真器只依赖自身包和原有第三方库（红线 1），内核、API 与知识库更新沿用既有契约（红线 2、5）。位置和覆盖继续使用米制 ENU（红线 3），相机调度按控制 tick、浏览器按自身单调计时估算到达间隔（红线 4）。任务和兼容插件由 API 提供，`frontend/src` 的插件 ID、插件专用配置键和自定义动作／载荷名扫描零命中（红线 6）。Pydantic v2 契约沿用既有模型。
- [x] 相机提速沿用独立仿真和 HTTP 接口（红线 1、2），采样时隙按控制 tick，投影仍为米制 ENU，目标与覆盖继续走原有观测管线（红线 3–5）。`rg` 扫描 `frontend/src` 的具体插件 ID 和自定义动作／载荷名零命中（红线 6）。请求与响应模型沿用原有 Pydantic v2 契约。
- [x] 二维机位标记仅读取既有 ENU 位姿（红线 3），前端具体插件 ID、自定义动作和载荷名扫描零命中（红线 6）。仿真隔离、内核调用、时钟、知识库及 Pydantic v2 契约沿用原实现。
- [x] M15 的 AST 静态检查中，双向跨层导入、内核和 API 导入具体插件、直接墙钟及常用 Pydantic v1 调用均零命中。`git status --porcelain -- backend/src/ump frontend` 为空。落地包和相机包在适配器边界转入任务 ENU，仿真器按控制 tick 推进，监控器以 `KBDelta` 更新快照，中文配置通过注册器生成 Pydantic v2 Schema。
- [x] 载荷与连接解耦的 AST 扫描中，双向跨层导入、内核/API 具体插件导入、`time.time()` 及 `pydantic.v1` 导入均零命中。平台连接链路中 `/configure` 零命中。适配器在网络边界转换 Wire ENU 位姿，通过注入时钟标记遥测并交由 `WorldStore.update_telemetry()` 更新。连接参数由 Pydantic v2 配置模型生成 Schema，仅机号由前端通用区域填写。
- [x] 搜索覆盖修复用 `rg` 扫描双向跨层导入（红线 1）、内核和 API 具体插件导入（红线 2）、直接墙钟及常用 Pydantic v1 写法，均零命中。视线、网格和区域相交使用米制 ENU，坐标对齐只在适配器边界完成（红线 3）。相机沿用控制 tick，调度器沿用注入时钟（红线 4）。监控读取快照，调度器串行处理相机包并经 `KBDelta` 原子更新（红线 5）。地图读取通用场景数据，配置表单仍由 `config_json_schema` 渲染（红线 6）。视野顶点数通过 Pydantic v2 `field_validator` 校验。
- [x] M17 的启动配置经 CLI 传到独立仿真器，实测平台通过 HTTP 和 WebSocket 接入（红线 1）。测试通过清单查找现有插件（红线 2）。初位采用米制 ENU 和 Pydantic v2 `GroundPose` 校验（红线 3）。遥测继续按仿真 tick 推进（红线 4），覆盖格沿用快照和 `KBDelta` 合并（红线 5），预设通过现有 Schema 表单导入（红线 6）。变更的生产 Python 文件静态扫描跨层导入、直接墙钟及 Pydantic v1 API 均零命中。
- [x] M18 的 AST 扫描覆盖两套仿真、后端和插件。双向跨层导入、内核和 API 的具体插件导入、直接 `time.time()` 和常用 Pydantic v1 写法均零命中（红线 1、2、4）。指令记录直接读取内核 ENU 参数（红线 3），知识库仍经 `WorldStore` 更新（红线 5）。前端 Schema 管线和依赖清单无差异（红线 6）。运行记录用注入时钟，运维日志用 `logging` 格式化时间，调用耗时用 `perf_counter()`。
- [x] 六机故障修复的 6 个生产文件通过 AST 检查，双向跨层导入、内核具体插件导入、直接墙钟和 Pydantic v1 导入零命中。适配器仍走 Wire HTTP/WS，覆盖观测仍为 ENU，经原有快照和 `KBDelta` 合并。重试复用 Wire 指令体和请求超时，前端动态 Schema 沿用原管线。
- [x] 时间轴只消费既有 REST／WS 契约，红线 1、2、5 与 Pydantic v2 沿用服务端基线。位姿和覆盖格使用原 ENU 坐标（红线 3），时钟展示及事件截止以快照时间为准，250 ms 仅用于浏览器回放步进（红线 4）。动态 Schema 入口沿用原实现，常用内置插件 ID 在 `frontend/src` 的 `rg` 扫描零命中（红线 6）。
- [x] 回放档案只在浏览器读写本地 JSON，红线 1、2、5 与 Pydantic v2 沿用服务端基线。场地、机位与轨迹保留 ENU（红线 3），回放时钟使用档案时间戳，`saved_at` 是文件保存时间（红线 4）。动态 Schema 与 npm 依赖沿用原配置（红线 6）。

- [x] M21 的 AST 扫描覆盖变更文件、内核、API 和仿真器源代码共 42 个 Python 文件。跨层导入、内核或 API 导入具体插件、直接墙钟、坐标转换越层、插件原地写快照和常用 Pydantic v1 调用均零命中。扫描与转场使用米制 ENU／AGL，偏航由 `atan2` 生成。监控通过 `KBDelta` 写入轮次标记，前端继续走动态 Schema。
- [x] M21_FIX1 复核沿用独立仿真与插件注册边界。Shapely 索引用于本地 ENU 几何，航线缓存只在初始规划调用内存活。逻辑时钟、`KBDelta`、动态 Schema 和 Pydantic v2 契约沿用原入口。性能计时由测试读取单调时钟。
- [x] M22 对 9 个新增或变更的生产 Python 文件做 AST 检查，跨层及具体插件导入、直接墙钟与常用 Pydantic v1 调用零命中。心跳和防抖依旧通过 `ClockProvider`，几何仍在 ENU 层，知识库更新沿用 `KBDelta`，插件表单仍由 Schema 渲染。配置模型用 Pydantic v2 校验。

## 5. 实跑测试与客观验收记录

- M28_FIX1 单次运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py backend/tests/test_m26_fleet_control.py`，`16 passed, 1 warning in 14.21s`。包括 asyncio／uvloop 固定源端口和迟到 `ok`、忙回执与第三次连续丢包进入 `FAULT`、有效电量回执恢复、优先降落回执缺失后复核并再次起飞、0.7 秒刹停抢占、0.8 秒无杆量归零、`ping` 续租和续租后 3.1 秒释放、M26 REST 0.6 秒归零释放、解码子进程退出后重启并重新取到 JPEG。警告来自 Starlette TestClient。
- M28_FIX1 单次运行 `cd frontend && npx tsc --noEmit && npm run build`，两步通过，Vite 用时 1.18 秒，提示主包超过 500 kB。AST 和前端文本红线扫描零命中。真机 Wi-Fi、真实 H.264 和浏览器的切窗／重连交互待联调。
- M28 实跑 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py backend/tests/test_m26_fleet_control.py`，`8 passed, 1 warning in 5.71s`。覆盖 UDP 发现和超时、活动连接时跳过扫描、光流积分和地面锚定、场地变换、五个 L0 原语、分段航点、并发 ID 幂等、旧回执隔离、刹停确认、保活、正偏航右转、图传分片与进程回收、缺少解码器降级、API 自动认证激活和场地限高。警告来自 Starlette TestClient。
- 前端实跑 `cd frontend && npx tsc --noEmit && npm run build`，通过，Vite 构建耗时 1.15 秒，提示主包超过 500 kB。AST 与前端字符串红线扫描通过。`./scripts/launch.py -c launch.tello.yaml --dry-run` 确认仅启动后端和前端。图传测试以本地子进程模拟解码输出，真机飞行、固件坐标响应和实际 H.264 画面待实机联调。
- 默认接入补充回归实跑 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py::test_discover_connect_and_activate_through_api`，`1 passed in 1.03s`。核对插件 Schema 的高级设置标记、默认 ID、地址、三类端口及图传开关，并继续验证发现和激活。前端首次类型检查指出 Schema 默认值的类型未收窄，修正后重跑 `cd frontend && npx tsc --noEmit && npm run build` 通过，Vite 1.15 秒，仍有主包大小提示。
- 接入 HTTP 500 修复实跑 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py`，`7 passed in 4.16s`。在 asyncio 和 uvloop 下验证图传 UDP、无 SDK 回执及无遥测均返回带明确原因的 HTTP 503，以及超时后原机号可再次接入激活。排查时 Mac 已切到普通 Wi-Fi，待切回 Tello 后验证真实握手。
- 已重启原配置下空闲的本地前后端。健康接口和前端首页返回 HTTP 200。对新进程发起只使用回环 UDP 的无回执探测，接入接口返回 HTTP 503 并给出 SDK 握手回执超时，机群列表保持为空。
- 握手修复实跑 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py`，`8 passed in 4.21s`。新增了直连网卡筛选和扫描/接入源端口一致性检查。macOS 回环实测确认 socket 成功设置接口范围并收到 UDP 回执。已重启空闲后端，Mac 当前接在 `192.168.1.0/24`，系统去往 `192.168.10.1` 的默认路由走 `utun5`。当前实例的接入 API 返回基于实测网卡的 HTTP 503 原因。切到 Tello Wi-Fi 后的真机握手仍待验证。
- 立即降落实跑 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py backend/tests/test_m26_fleet_control.py`，最终 `12 passed, 1 warning in 7.57s`。前两次分别修正了 UDP 桩与运行中真机的状态端口冲突，以及测试需要同时等待适配器状态和 API 历史的异步终态。覆盖抢占等待回执的起飞和悬停急停、首条降落被拒绝后的重试、遥测陈旧时发送，以及无回执但收到落地遥测时保留控制故障。前端 `npx tsc --noEmit && npm run build` 通过，Vite 1.34 秒，提示主包超过 500 kB。新降落分支仅用本地桩验证，等待用户确认真机停桨后再重启当前后端。
- 已按用户要求运行 `./scripts/launch.py -c launch.tello.yaml --stop backend,frontend`，原控制台前后端已退出，8000 和 5173 无监听。随后运行 `./scripts/launch.py -c launch.tello.yaml --dry-run` 验证重启入口使用实时时钟并启动前后端。实际启动由用户执行。
- 遥控接管回归运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -q backend/tests/test_m28_tello_adapter.py backend/tests/test_m26_fleet_control.py`，`12 passed, 1 warning in 10.71s`。UDP 桩覆盖起飞 ACK 缺失时遥测确认成功、早推杆拒绝期间会话续租、悬停接管、原固定端口摇杆发送、电量查询先收到旧 `ok`、立即降落回归。确认旧控制台无任务、真机离线且最后高度为零后，按 `./scripts/launch.py -c launch.tello.yaml --bg` 加载改动，后台健康接口与前端首页均返回 HTTP 200。改动后尚未实飞。
- M27 SSH 密码补充：再次执行下列三文件 pytest 命令，得到 `26 passed, 1 skipped, 1 warning in 25.63s`。新增用例通过真实本机 askpass 辅助进程向 SSH 桩传入带空格和 Unicode 的密码，验证单次读取、无明文进程参数或环境、非 SSH 连接拒绝密码且响应脱敏、机群内存与 SQLite 配置过滤。首次用例在测试线程中访问了服务线程的 SQLite 对象，改为在服务线程读取后通过。TypeScript、Vite（1.33 秒）和 RJSF 密码输入渲染断言通过。实际 Ubuntu SSH 密码登陆待台架确认。

- M27 最终运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m27_px4_discovery_and_ssh.py backend/tests/test_m24_px4_mavlink_adapter.py backend/tests/test_m26_fleet_control.py -q`，结果 `25 passed, 1 skipped, 1 warning in 25.23s`。覆盖 SSH 地址校验、伪 SSH 子进程的遥测/起飞/航点/回收及 stderr 透传，回环 TCP 5760 和 UDP 主动/被动发现、插件单独失败、发现配置直接提交为待认证机群，以及 Bash `bash -n` 和机载 Python `py_compile`。跳过项为未配置 `PX4_MAVLINK_URL` 的外部 SITL，警告来自 Starlette TestClient。
- `frontend/` 执行 `npx tsc --noEmit && npm run build`，TypeScript 与 Vite 构建通过，Vite 耗时 1.09 秒并提示主包大于 500 kB。`git diff --check` 与红线扫描通过。ARP 邻居在回环测试中使用固定输入，尚待 Ubuntu/PX4 真机、实际局域网广播、NetworkManager 切网和 systemd 开机联调。

- 滨河科创园样例通过 `ump` 环境的 `python -` 脚本生成并从桌面文件回读。Shapely 验证了 63 个要素的几何有效性、围栏内包含关系、多边形环方向及建筑与禁飞区互不重叠。`parse_external_map()` 成功解析 1 个围栏、4 个禁飞区及 30 个有高度的障碍物。验证覆盖文件和解析器，未运行浏览器导入。

- PX4 摇杆在 `ump` 环境运行 `pytest -p no:cacheprovider backend/tests/test_m24_px4_mavlink_adapter.py backend/tests/test_m26_fleet_control.py backend/tests/test_contracts.py -q -k 'px4_rc or m26_migrates or m26_fleet_isolation or test_contracts'`，结果为 8 项通过、17 项未选、8.02 秒。飞控桩验证地面门禁、四轴转换与掩码、回中和 0.6 秒断流恢复位置保持、切回航点、急停返航和飞手接管。首次测试的航向被桩收到的定点设定覆盖，改用航点指令设定测试航向后通过。`frontend/` 的 `npm run build` 通过，Vite 构建 1.17 秒。UDP 绑定被沙箱拒绝，MAVLink 使用进程内字节流。外部 SITL、真机及指定远端端点未联调。
- 双摇杆改动在 `frontend/` 运行 `npm run build` 通过，Vite 构建耗时 1.19 秒。另用 Node 和现有前端工具链执行进程内断言，验证四键并发、松开单个键、两种杆位、方向键别名、限速和回中，并验证单机页在无机、无遥控能力及可用三种状态时都渲染双摇杆。未运行浏览器或飞行联调。
- 2026-12-08 查看本地启动日志，确认同一后端先接收 5× 运动学仿真遥测，随后在接入 PX4 时提示改用 `realtime`。直接调用 PX4 原有心跳判据，注入 1 Hz 心跳：5× 情况在 0.7 秒、1.7 秒判离线，在新心跳到达时恢复。实时时钟在相同序列中保持在线，并在真正停止输入后判离线。本轮未采集真机链路包或重启后端。前端 `npm run build` 通过，Vite 构建耗时 1.54 秒，仍有包体积提示。
- M26_FIX1 一次执行指定的 pytest 文件清单（另传 `--tb=short`）得到 `6 failed, 17 passed, 1 skipped, 23 errors in 5.01s`。6 个失败及 23 个初始化错误均为回环 TCP 或 UDP 绑定被拒。通过项含进程内机群隔离、保持遥控连接时启动 GOTO 并被推杆抢占、M6 规划器断言及 PyBullet 定向回归。新增 5× 独立运动学仿真测试在绑定端口时停止。
- 在 `frontend/` 执行 `npm run build`，首次发现 Schema 字段与对话框类型导入有误，修复后 TypeScript 与 Vite 构建成功（1.14 s）。Vite 仍有 500 kB 包体积提示。浏览器端口返回连接被拒，视图切换与键鼠交互仍待浏览器验收。
- M26 的 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m26_fleet_control.py backend/tests/test_contracts.py backend/tests/test_scheduler.py backend/tests/test_m11_engineering_hardening.py -q -k 'not http_planner'` 得 `20 passed, 1 deselected in 1.59s`。覆盖旧库迁移、认证拒绝与脱敏、双重遥测隔离、会话互斥、指令抢占、WS 断开与平台看门狗归零。
- `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests -q` 得 `27 passed in 3.57s`。运动学仿真进程内验证机身偏航约定、离地联锁、围栏、落地、执行端看门狗和 HTTP 急停抢占。实际 `SimDroneAdapter` 通过 HTTPX ASGITransport 向运动学仿真路由各发送一条上升帧和归零帧，均成功。前端 `npm run build` 通过，Vite 提示包体积大于 500 kB。
- 历史用例 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_api_m3.py backend/tests/test_m6_map_fleet_and_task_binding.py backend/tests/test_m11_engineering_hardening.py -q` 得 `1 failed, 5 passed, 6 errors in 1.49s`。6 个环境错误来自回环端口绑定被拒。M6 插件清单断言漏列当前基线中的 `recon_confirm_delivery_planner`。独立进程、浏览器联调及 PX4 真机验收未完成。

- M25_FIX1 于 2026-12-07 执行指定命令 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m24_px4_mavlink_adapter.py backend/tests/test_contracts.py backend/tests/test_drone_adapter_compliance.py -q`。结果为 `5 failed, 4 passed, 1 skipped, 18 errors in 0.89s`。4 项契约通过，15 项 PX4 本地用例与 8 项仿真适配器用例在绑定回环端口时报 `PermissionError: [Errno 1] Operation not permitted`。外部 SITL 因未配置端点跳过。
- 补充验证用临时 pytest 夹具将双向字节流通过事件循环递送，保留适配器、飞控桩、pymavlink 编解码和 WorldStore。命令为 `PYTHONPATH=/tmp /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest -p m25_fix1_inprocess backend/tests/test_m24_px4_mavlink_adapter.py -k 'arm_denied or velocity_feedforward or ground_offset or ground_anchor' -q`，结果为 `4 passed, 12 deselected in 5.52s`。覆盖 1 秒内返回完整 51 字节拒因、线包三轴速度掩码、室内及室外的 −0.28 m 零偏与实际 3 m 爬升、停机抖动、搬动、跨 ±π 航向与起飞实时位置。修复后的真机、外部 SITL 与浏览器红色告警均未实测。

- M24 执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m24_px4_mavlink_adapter.py -q`，最终为 `11 passed, 1 skipped in 7.05s`。涵盖全部 8 项门禁与室内 ENU/NED 航向、室外 HOME 投影及全局定位兜底、POSCTL 接管，另在相应用例中验证了定时 HOVER、LAND 和 RTL 落地上锁。刹停测试确认收到新速度遥测、在 500 ms 内返回，断流期间则返回未确认。外部 SITL 用例因未配置 `PX4_MAVLINK_URL` 跳过。
- 执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_contracts.py backend/tests/test_drone_adapter_compliance.py -q`，`12 passed in 10.25s`。使用同一 Python 环境将 MAVLink v2 心跳通过本地 TCP 与 57600 波特率伪终端收发，核对动态插件 Schema 和平台时钟配置，均通过。AST 扫描 5 个插件模块及 `git diff --check` 通过。现场数传、真实飞行和实机刹停耗时待测。

- 05:10 归档 `63cfa3a87a0e481a9aa8e7b54daa999b` 中，第一处目标的投放已由 `carrier_2` 确认成功。第二处目标事件 `a56dd595c1c2404c8a27c2d02bebfbb1` 的补丁涉及 `scout_3` 和 `carrier_1`，三次分别从版本 93、95、96 求解，提交时图为 95、96、97。第一次冲突时 `carrier_2` 完成节点并开始返航，第二次冲突仅是无关的 `scout_1` 完成微步，第三次冲突是 `scout_3` 完成微步。补丁均未提交，现场只读查询确认 `carrier_1` 地面待命。现场任务仍用原后端运行，修复验收使用隔离测试。
- `UMP_DB_PATH=:memory: /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_scheduler.py backend/tests/test_kernel_hardening.py backend/tests/test_api_m3.py backend/tests/test_m22_system_config.py -q` 得 `25 passed, 1 warning in 4.22s`。覆盖无关微步并发提交、相关微步刷新断点、节点终态变化重算、两次重试耗尽后发布拒绝和保留原图。警告为既有 Starlette TestClient 依赖弃用提示。相同环境运行 `pytest backend/tests/test_m17_recon_confirm_delivery.py -q` 得 `5 passed in 5.82s`，覆盖异构计划、跨机依赖和任务移交。未重新发射整场 GUI 任务。

- 2026-11-30 05:01:18，`experiments/logs/20261130_045746/simulator.log` 的首次致命异常发生在仿真时间 95.562 秒，调用链为 `Simulation.step → Camera.capture → clip_footprint → union_all`。相邻射线交点几乎重合，拼接的条带发生自交，GEOS 报 `unable to assign free hole to a shell`。进程随后关闭，六路 WS 断开，启动器再关闭后端。退出前还有 0.81–1.03 秒的指令查询排队。
- 用 `ump` 环境读取归档 `experiments/20261130_045846_2f4f72149bc0432483a65d0ba5364ec2/trajectories.csv`，逐个重算 1,667 个相机机位。旧版在 `scout_4` 的两个机位复现同类拓扑错误。新版通过全部重算，两个复现位姿均返回非空有效外环，其余非空外环也通过有效性检查。
- `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests/test_flight_and_camera.py simulators/pybullet_multirotor_sim/tests/test_recon_delivery_scene.py -q` 得 `15 passed, 31 warnings in 3.39s`。覆盖两处故障机位、墙体遮挡、空外环时保留深度覆盖和目标观测、首帧和下一帧、控制步进。警告来自 Gymnasium 浮点精度与 Starlette TestClient 依赖弃用提示。
- `UMP_DB_PATH=:memory: /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m9_fov_search_and_camera_ui.py -q` 得 `4 passed in 60.49s`，覆盖遮挡后的外环与地面格、平台转发相机图像和完整单机覆盖任务。四个变更 Python 文件通过 AST 检查，跨层导入、直接墙钟与 Pydantic v1 导入零命中。
- 用 `ump` 执行临时脚本 `/tmp/ump-camera-repair.LI8DXJ/replay_gui.py gui fixed --seconds 330`，以临时端口、内存数据库和单个任务 WS 订阅复跑原六机 GUI 任务。取到仿真时间 105.104 秒的新相机帧时，任务仍为 `EXECUTING`，已越过原 95.562 秒的退出点。仿真器共返回 112 次指令启动 HTTP 200，无慢调用告警与物理主循环异常。机群 HTTP 探针 96 次均为 200，最长 178 毫秒。测试主动收尾，4 架在空机的 HOVER 均确认。本次未等待整场任务终态，亦未接入浏览器预览。原始日志位于 `/tmp/ump-camera-repair.LI8DXJ/fixed/`。
- 改前同场景 12 秒原生 GUI 分段采样显示，单次 OpenGL 相机读回中位约 39 毫秒，整个地面覆盖计算中位约 4.4 毫秒。前者超过 48 Hz 的单步预算。修复后的六机 GUI 复跑仍低于实时速度，约 148 秒真实时间推进了 104 秒仿真时间。

- M22 在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m22_system_config.py backend/tests/test_scheduler.py backend/tests/test_m11_engineering_hardening.py -q && ./scripts/launch.py --dry-run`。结果为 `15 passed, 1 warning in 1.46s`，警告来自 Starlette TestClient 对 httpx 的弃用提示。预览输出包含仓库 `ump.yaml` 的绝对 `UMP_CONFIG_PATH`。测试覆盖配置优先级、非法 YAML、HTTP 预算解析及注册、慢初始规划成功与在线重规划超时拒绝、任务快照和配置查询。启动器验收止于预览。
- M21_FIX1 运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m17_recon_confirm_delivery.py backend/tests/test_m9_fov_search_and_camera_ui.py -q`。临时 pytest 插件读取原 M17 计时点，并校验用时小于 1.5 秒。首轮 `plan()` 为 0.315 秒，结果为 `1 failed, 8 passed in 63.36s`。几何代价排序改变了起扫顺序，预设现在生成 1 个联合补看点。更新 M17 的场景断言后，用同一命令得 `9 passed in 63.06s`，`plan()` 实测 0.304 秒。M9 原有用例通过，M21 四机扫描航程仍通过缩短至少 30% 的验收。
- M21 在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m9_fov_search_and_camera_ui.py backend/tests/test_m15_cargo_search_delivery.py backend/tests/test_m17_recon_confirm_delivery.py -q`，首轮 `1 failed, 17 passed in 125.39s`。旧断言要求固定场景至少生成一个静态补看点。诊断显示联合视野后只剩 5 个互不相邻的盲格，均低于 2 格成簇阈值。更新断言后仅复跑变更的用例 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m17_recon_confirm_delivery.py::test_m17_heterogeneous_plan_validation_and_static_relooks -q`，得 `1 passed in 4.03s`。
- 64×64 米场景的四机扫描航程由 1589.90 m 降至 1013.15 m（36.28%），执行图通过 `Validator.validate_graph`。回归还覆盖 M9 默认扫描和续扫、M15 无头仿真自主投送、M17 两类故障依赖移交，以及首个分区完成时不触发和四区全完成后触发 Round 1。本轮未实测六机端到端总耗时。

- PlanGraph 与 GraphPatch 对比图在 Conda `ump` 中使用 Python 生成 SVG，采用 PingFang SC 与 Menlo 栅格化为 2200 × 1200 PNG。检查了 70 个文字边界与重叠情况，并复查了预览中的中文字形、依赖箭头和状态徽章。本次仅更新配图与交接说明，未运行应用回归测试。

- 任务时序图使用 Conda `ump` 的 Python/Pillow 与 Hiragino Sans GB 绘制，校验 PNG 可解码、尺寸为 2400 × 1700、文字字形与边界，并人工复查调用箭头、返回箭头和阶段框。仅涉及配图及交接文档。

- 架构配图使用 Conda `ump` 中的 Python/Pillow 以 2× 绘制。Pillow 校验 PNG 可解码、尺寸为 2400 × 1400，并检查 Hiragino Sans GB 字形和画布边界。人工检查预览中的中文、卡片文字与箭头。仅修改文档和配图，未运行应用回归测试。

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
- M11 定向执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m11_engineering_hardening.py -q`，结果为 `5 passed, 1 warning in 1.35s`。覆盖活动地图与机群对齐恢复、运行淘汰及重启后查询、坏清单隔离和健康探针、HTTP 规划及事件重规划、实时时钟下无 `base_url` 的适配器、图版本节流。
- M11 全量执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，结果为 `50 passed, 1 warning in 165.31s`。各用例使用临时目录或内存数据库。两次测试的警告均为既有 Starlette TestClient 的 httpx 弃用提示。
- 全量运行期间补齐仿真地图导入的原有多适配器回退行为。用 `ump/bin/python` 的内联异步检查模拟两个适配器，验证首个返回同 ID 的冲突地图后继续尝试下一个，且成功激活的地图重启后可恢复。该分支在修改后单独验证通过。
- M12 定向执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m12_native_skills_and_dynamic_ops.py simulators/pybullet_multirotor_sim/tests -q`，最终为 `7 passed, 8 warnings in 6.89s`。覆盖独立 5× 异构机群、非零平移与偏航下的投放坐标往返、同机能力预检、普通插单及 RTL 中追加、紧急插单同步接管和断点续扫、目标巡检后继续循环两轮及低电返航。PyBullet 用逻辑 tick 验证投放、幂等、限位、碰撞、同步取消和急停。警告为 Gymnasium 将 Box 边界转为 float32 时的精度提示。
- M12 全量执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests -q`，结果为 `53 passed, 1 warning in 162.64s`，包含 M1～M11 的 50 项回归。警告为既有 Starlette TestClient 的 httpx 弃用提示。M12 验证使用仿真器及内存适配器。

- M13 在 `frontend/` 执行 `npm run build`，`tsc --noEmit` 和 Vite 通过。Vite 耗时 1.58 秒，主 JS 为 574.70 kB，保留既有 500 kB 主包警告。首次构建发现 Schema 必填字段回调缺少类型，补齐后通过。
- M13 在仓库根执行 `node /private/tmp/ump-m13-smoke.mjs`，使用本机 Chrome headless、SwiftShader、独立 5× 运动学仿真、FastAPI 和 Vite，最终用时 26.8 秒，零未捕获异常、零控制台错误。Cesium 室内网格测得 106 条、间距 2 m，平移和缩放沿用同一网格批次，Canvas 缩放沿用同一组路径。模型起落架底面换算到场地高度为 0，场地地坪和地面投影圆环已生成。早期冒烟在脚本读相机位置处中断，同时发现默认 favicon 返回 404。修正脚本并使用已有图标后通过。
- 天地图在线影像样瓦片返回 HTTP 403。浏览器用受控影像响应和损坏的注记响应验证容错，请求 44 块瓦片，其中 22 块注记解码失败，未请求 0 级瓦片。相机到达 250 km 后缩回，两个图层对象保持，影像重新可见。
- 实测从界面载入现有机群，修改逐机载荷并提交结构化连接，后端上报的新增原生能力出现在监控和任务机群选择列表。修改外部任务项 ID 后启动任务，刷新触发健康检查、状态查询和遥测重连，恢复执行图和已有轨迹，收到 21 帧遥测。跟随视角随无人机移动。右键提交带原生动作和参数的优先级 10 插单，事件返回 202 且执行图出现该节点，悬停急停返回 202 后收到 `ABORTED` 终态。实时钟、插件降级、实际相机元数据与视觉覆盖显示未另跑浏览器场景。
- M13 近景修复在 `frontend/` 执行 `npm run build` 通过，Vite 耗时 1.90 秒，保留既有主包大小警告。运行 `node /private/tmp/ump-camera-fix-check.mjs`，在 Chrome headless 的 Apple M2 ANGLE Metal 环境用时 4.2 秒，零未捕获异常、零控制台错误。近景检查各圆环顶点到圆心的半径一致。实际拖动、滚轮停止后未测到相机继续移动。模拟遥测插值的 10 个绘制帧里，模型起落架、标签位置与投影中心的坐标对齐误差小于 0.01 mm，2D/3D 切换时投影按模式显隐。测试使用独立地图视图和模拟遥测。首轮滚轮检查起始距离处于 Cesium 的最小缩放区间，调至 4.5 米后完成验证。

- M14 在 `frontend/` 执行 `npm run build`，TypeScript 与 Vite 通过。Vite 耗时 2.11 秒，主 JS 为 593.24 kB，保留既有 500 kB 主包告警。 `git diff --check -- frontend docs/HANDOFF.md` 通过。
- M14 在仓库根目录执行 `node /private/tmp/ump-m14-smoke.mjs`，本机 Chrome headless 使用 ANGLE Metal，独立 5× 运动学仿真、FastAPI 和 Vite 分别使用 19920、19980、19973。最终 10.4 秒，零未捕获异常、零控制台错误。抽屉打开后，地图保留 1008 px 宽的独立视口。实测拖点中的线段预览、按钮和 Backspace 撤点、实时面积、Enter 完成并写入 Schema 表单，抽屉保持打开。
- 连续画两个静态禁飞区并删除一个，草稿期间导入请求为 0，命名后导入及激活一次，地图列表净增 1 个。实测保存并切换单机／双机预设，预检问题可点击定位到机群。有效配置执行一次 REST 预检，经确认卡发出一次启动请求。任务运行时点击带依赖信息的时间轴节点可高亮机体及航段，并显示回环标志。悬停急停进入 `ABORTED`，超过 4 秒横幅仍保留，手动关闭后消失。
- 首轮冒烟因文本断言未覆盖换行中止，改正断言后跑通。复查屏幕截图发现 Cesium 草稿折线可能晚于顶点显示，切换到直接更新折线图元后完成最终验证。预设文件导入、导出和逐项场地问题定位未单独跑浏览器场景。
- M14 虚拟目标选点补充在 `frontend/` 运行 `npm run build` 通过，Vite 耗时 2.85 秒，保留既有主包告警。仓库根目录运行 `node /private/tmp/ump-monitor-pick-smoke.mjs`，独立 5× 仿真和无头 Chrome 用时 6.8 秒。实测 Esc 取消、连续为两项分别选点、保留 2.75 m 手填高度及空高度默认 0 m，抽屉保持打开，两项坐标随实际预检请求提交并通过。零未捕获异常、零控制台错误，前端红线扫描零命中。

- M14_FIX1 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests -q`，最终 `5 passed, 10 warnings in 3.89s`。新增用例在 DIRECT 下启用 GUI 的调度策略，验证地面及返航相机缓存、按需预览，以及机头接近反向时同高度 RTL 在半秒内已开始平移。警告为既有 Gymnasium 的浮点精度提示。
- M14_FIX1 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m8_pybullet.py backend/tests/test_m9_fov_search_and_camera_ui.py -q`，`6 passed in 131.35s`。覆盖 RGB-D、遮挡、视觉目标发现、FOV 搜索和回程。原生 macOS GUI 另用 `python -m pybullet_sim --gui --port 20121 --drones gui_check` 验证首次成像、地面静止 0.7 秒后时间戳不变，以及读取 RGB 后缓存刷新。渲染日志为 OpenGL 4.1 Metal，未量化 GUI 帧率。
- M14_FIX1 在 `frontend/` 执行 `npm run build` 通过，Vite 耗时 2.01 秒，主 JS 为 598.31 kB，保留既有主包告警。 `git diff --check` 对本阶段文件通过。
- M14_FIX1 执行 `node /private/tmp/ump-m14-fix1-smoke.mjs`，独立 5× 运动学仿真、挂载临时插件目录的 FastAPI、Vite 及无头 Chrome 用时 9.0 秒，零未捕获异常、零控制台错误。两个任务来回切换并分别预检通过，核对了 Schema 字段、标绘、兼容规划器、刷新目录及室外专用任务在室内的提示。实际中止后点击返航，监测到 10 次 RTL 位姿更新，最大刷新间隔 243 ms，请求无重叠。验证 4000 个覆盖格输入内容相等时复用，相同长度但内容变化时重新计算。浏览器脚本修正了断言对插件卡片标题和描述的匹配后通过。

- 相机提速在 `frontend/` 执行 `npm run build` 通过，Vite 用时 2.17 秒并报告既有主包大小提示。仿真器 `pytest simulators/pybullet_multirotor_sim/tests -q` 通过 6 项（4.74 秒），新增验证预览提速时双机后台观测次数及每 tick 采集上限。`pytest backend/tests/test_m8_pybullet.py backend/tests/test_m9_fov_search_and_camera_ui.py -q` 通过 6 项（134.82 秒）。两次均使用 `ump` 环境。
- 仓库根目录执行 `node /private/tmp/ump-camera-preview-smoke.mjs`，原生 macOS PyBullet GUI、FastAPI、Vite 与无头 Chrome 联调。单机起飞约 3 秒内采样到 27 个相机时间戳，浏览器取图约 7.94 次/秒，完成 24 次画面替换，图像内容有 15 种，元数据请求 3 次。模拟单次元数据慢 450 ms 时取图继续，切换深度图与暂停检查通过，地面未打开窗口时相机缓存稳定。零未捕获异常、零控制台错误。前两次测量使用 JPEG 内容变化次数作为采样频率断言，修正为分别记录出帧时间戳、显示更新和 JPEG 内容。未测多路同时打开时的 GUI 帧率。
- 二维机位标记在 `frontend/` 执行 `npm run build` 通过，Vite 用时 1.76 秒并报告既有主包大小提示。仓库根目录执行 `node /private/tmp/ump-2d-arrow-smoke.mjs`，用模拟 ENU 位姿和无头 Chrome 的实际画面核对两个引擎的东、北、西、南指向、移动、连续缩小及点击拾取，切回 Cesium 3D 后模型可见。零未捕获异常、零控制台错误。首轮像素断言高估窄尖端的填充面积，按可见箭头修正阈值后通过。

- M15 在仓库根目录用 `ump` 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests backend/tests/test_m15_cargo_search_delivery.py backend/tests/test_m12_native_skills_and_dynamic_ops.py -q`，结果为 `12 passed, 14 warnings in 22.34s`。警告均来自 Gymnasium 的 `float32` 范围转换。覆盖两处地面标记的可见与遮挡、默认场景回归、挂载起飞、切绳、物理触地、重配和落地包去重。独立无头仿真联调覆盖插件清单与 Schema、双载荷、覆盖热图数据、带平移的投放坐标、操作员指定点后的实际触地与返航。原生 GUI 和浏览器步骤未另跑，视觉触发自主投放未验收。
- M15 外扩围栏在 `ump` 执行 `pytest simulators/pybullet_multirotor_sim/tests backend/tests/test_m15_cargo_search_delivery.py -q`，首轮 `9 passed, 1 failed in 31.46s`。新增航线用例通过，40 米搜索区东西两侧均有区外航点，所有航点落在 80 米飞行围栏内，执行图校验通过。投放回归中，HTTP 终态已返回，WS 地面状态还未同步。调整测试等候地面遥测后，定向执行 `pytest backend/tests/test_m15_cargo_search_delivery.py::test_manual_simulator_drop_and_visual_observations_over_wire -q`，`1 passed in 17.37s`。重启本地 PyBullet GUI 后，从控制台代理核对了活动地图、待命状态及 40 米预设通过任务预检。未发起全场搜索。
- M15 跟随与手动卸货在 `ump` 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests backend/tests/test_m15_cargo_search_delivery.py -q`，`11 passed, 16 warnings in 20.32s`。在临时双机原生 macOS PyBullet 窗口用 CoreGraphics 发送实际按键和鼠标事件，确认 `2` 切机，Ctrl 拖动改变俯仰和偏航，起飞期间保留手动视角并跟随高度，`U` 切绳后箱体落地且只上报一次。
- M15 双机用同一命令得到 `13 passed, 18 warnings in 37.01s`。新测试验证只执行返航时两机货箱均保留，并通过平台接口向独立 PyBullet 的两架机各调度一次指定点 `DROP_PAYLOAD`。两条执行链均成功，遥测记录两个箱子的落点。当前 GUI 仿真已重启为双机，两个预设均通过控制台代理预检。
- M15 视觉去重用 `ump` 执行 `PYTHONDONTWRITEBYTECODE=1 /opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m15_cargo_search_delivery.py -q`，结果为 `6 passed in 33.79s`。重放近期任务日志的东侧四次观测和西侧一次观测，分别使用通用监控、投送监控及同时启用，均只登记两个标记。红球仍按 0.75 米分别登记，双机指定点 `DROP_PAYLOAD` 联调通过。新版后端已加载并恢复三张地图，两架机在线，投送预设通过预检。
- 2026-11-29 本地双机服务重启。使用 `ump` 环境启动 `python -m pybullet_sim --scene simulators/pybullet_multirotor_sim/scenes/cargo_search_delivery_40x40.json --drones uav_1,uav_2 --gui` 和 `python -m uvicorn ump.main:app --host 127.0.0.1 --port 8000`，在 `frontend/` 执行 `npm run dev -- --port 5173 --strictPort`。后端沿用 `UMP_DB_PATH=:memory:`，通过 API 恢复三张地图、原活动地图以及两架机的起飞点和载荷。通过 Python `urllib` 请求 `GET /drones`（9200）及 `/`、`/api/healthz`、`/api/drones`、`/api/maps/active`、`/api/plugins` 和两机的 `/api/drones/{drone_id}/camera/rgb`（5173），返回正常。两架机均为 `IDLE`，两路 RGB 返回 JPEG，11 个插件加载成功。验证范围为启动、接入和相机取图。
- 2026-11-29 本地服务已按要求关闭。后端退出前的健康接口显示无活动任务。先向 Vite 和 Uvicorn 发送 SIGTERM，待进程退出后关闭 PyBullet GUI。用 `lsof -nP -iTCP:9200 -iTCP:8000 -iTCP:5173 -sTCP:LISTEN` 确认三个端口均已释放。
- 载荷与连接解耦验证使用 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests/ -q`，结果为 `13 passed, 20 warnings in 3.14s`。首轮旧测试假定默认场景可重复投放同一箱货，改为挂新箱后验证取消。另验证启动即生成箱体与挂绳、未配置的机号沿用默认相机，以及拒绝未知机号和非字符串载荷。警告来自 Gymnasium Box 精度和 pytest-asyncio 配置。
- 在仓库根执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/ -q`，结果为 `64 passed, 1 warning in 209.14s`。覆盖 PyBullet 异构机群启动后的 HTTP、首帧 WS 和平台能力一致，未知机号返回 422，连接与 SQLite 重启恢复仅发出 `GET /drones`，以及 `cargo_delivery` 与 `search` 的 dry-run 参数。首轮为 `1 failed, 63 passed`，修正了运动学仿真不提供可选 `home_pose` 的用例断言，PyBullet 集成用例核对该字段。警告来自 Starlette TestClient 弃用提示。
- 在 `frontend/` 执行 `npm run build`，TypeScript 和 Vite 构建通过，Vite 耗时 1.79 秒，仍有 500 kB 主包大小提示。在仓库根执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python scripts/launch.py --preset cargo_delivery --dry-run`，摘要及启动命令均显示两架机挂载 `rgbd_camera,cargo_dropper`。本轮界面验证范围为构建，仿真联调使用独立无头进程。

同场地、同相机参数及 3.2 m 扫描高度，分别生成单机、双机执行图并展开 FOV 航点。在无头 PyBullet 中按控制 tick 回放，计时从起飞到最后一架返航着陆，使用 2 Hz 实际深度帧和 0.5 m 网格统计中央搜索区的可见地面。

| 配置 | 仿真完成时间 | 合计航程 | 地面覆盖 |
| :--- | ---: | ---: | ---: |
| 单机 | 538.1 s | 905.3 m | 97.00% |
| 双机 | 291.9 s | 946.8 m | 97.47% |

该场景双机搜索用时缩短 45.8%，总航程增加 4.6%。两架机航程为 489.7 m 和 457.1 m，同时在空时实测最小间距 17.0 m。

- 搜索覆盖修复在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests/ -q`，`14 passed, 22 warnings in 3.68s`。覆盖墙内和墙后格排除、整幅遮挡空视野、开阔地连续采样。警告为 Gymnasium `float32` 精度提示，另有 pytest-asyncio 配置弃用提示。
- 在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m9_fov_search_and_camera_ui.py backend/tests/test_m15_cargo_search_delivery.py -q`，`13 passed in 114.26s`。覆盖非四边形和空视野包、累计格与净空覆盖率、从墙两侧分别观测、调度器发布地图障碍及原有仿真流程。首轮 PyBullet 对完全被遮挡的射线返回空几何，导致射线坐标访问越界和 M9 仿真进程断连。跳过空几何后，单项仿真和两组回归均通过。
- 在 `frontend/` 运行 `npm run build`，TypeScript 和 Vite 构建通过，Vite 用时 2.27 秒，保留既有主包大小提示。临时 Chrome 无头像素检查验证 Cesium 3D 同帧显示新增格且旧格颜色保持、实体墙挡住墙后格、Cesium 2D 显隐正常，以及 Canvas 覆盖面出现在任务填充上方。检查使用合成地图与覆盖包。早期脚本分别遇到 Vite 热重载和 Cesium 脚本尚未完成初始化，使用独立静态测试页并等待 Viewer 就绪后通过。
- M17 运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest simulators/pybullet_multirotor_sim/tests/ -q`，最终为 `19 passed, 24 warnings in 3.86s`。包含物理步进后的六机初位、载荷与间距，以及模拟按键的 `1`–`6` 跟随和 `0` 全景。首轮 `1 failed, 18 passed`，原因是把物理步进后的位姿按浮点精确值比较。修正后精确核对返航点，并以 0.001 的绝对容差核对实测位姿。警告为 Gymnasium 浮点精度和 pytest-asyncio 配置提示。
- M17 运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m17_survey.py backend/tests/test_m15_cargo_search_delivery.py backend/tests/test_launch_config.py -q`，`12 passed in 55.44s`。四个区域生成的四条执行链均通过校验，地面待命机无计划节点。
- M17 运行 `./scripts/launch.py --preset survey_6uav --dry-run`，核对场景路径、机号、载荷、初位和后端接入变量。使用该命令生成的无头启动参数在临时端口启动独立进程，`GET /drones` 上报六架 `IDLE`，临时平台导入 17 个障碍，`POST /api/missions/validate` 接受四区预设。验证止于预检和执行图校验，未实飞全场，也未打开原生 GUI。
- M17 指令故障复测运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_drone_adapter_compliance.py -q`，5× 运动学仿真得 `8 passed in 9.70s`。另以独立端口和内存数据库启动 `survey_6uav` 原生 GUI 测绘。95 次指令启动返回 HTTP 200，最慢 3.098 秒。约 250 秒时，`Fleet._update()` 将 `getContactPoints()` 返回的 `None` 当集合遍历，PyBullet 进程退出。随后状态 GET 报 `ReadError`、`ConnectError`，六架机被标为离线，任务中止。日志见 `/tmp/ump-survey-debug.W5v1yT/sim-gui.log`。上次「启动状态未知」后仿真进程仍在线，本次未复现相同报错。测绘复测止于中止状态。
- `recon_delivery_6uav` 运行排查（2026-11-30）：02:11 的实验 `20261130_021115_1e7c119f7df74ed5a1fd11d80ea5d9cd` 实际使用 `cargo_search_delivery` 和 `CargoSearchDeliveryPlanner`。初始图已通过校验，六架机各出现一次「启动状态未知」，首个是 `scout_1` 的 `GOTO`（`_000041`），最终 13 个节点成功、6 个失败、23 个依赖节点跳过。故障后在同一仿真进程上查询六条指令均为 HTTP 404，六条早先指令仍为 HTTP 200。02:09 的运行记录为操作员急停。
- 本次使用 `scripts/launch.py --config /tmp/ump-recon-debug.svnQI8/launch.yaml --preset recon_delivery_6uav --headless --only simulator,backend` 在临时端口与内存数据库启动。六架机接入，导入 17 个障碍后异构任务预检通过。通过真实适配器并发发送 6 条 `TAKEOFF` 和 48 条短 `HOVER`，54 条启动均为 HTTP 200 且全部执行成功。日志见 `/tmp/ump-recon-debug.svnQI8/stack.log`。原 GUI 进程另作 256 次只读 HTTP 查询，均为 200，最慢 0.204 秒。
- 用 `httpx.MockTransport` 注入启动 POST 读超时，后续 GET 分别返回 404、读超时、有记录，依次得到「启动状态未知」「启动状态未知」「成功」。原运行日志只保留外层 `OSError` 文案，首个 HTTP 传输异常的具体类型仍缺失。无头复测覆盖基础指令和任务预检，未复现原 GUI 任务的偶发错误。
- M18 在仓库根执行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m18_logging_and_diagnostics.py backend/tests/test_launch_config.py simulators/pybullet_multirotor_sim/tests/test_flight_and_camera.py -q`，`15 passed, 18 warnings in 5.04s`。覆盖运行日志卸载和关闭、逻辑时间指令记录、`ReadTimeout` 与对账 404 保留、诊断关联、最近 10 次保留、前台 stdout/stderr 和末尾无换行输出，以及 PyBullet 接触查询返回 `None` 后继续步进。警告为 Gymnasium 的 `float32` 边界精度提示。
- `./scripts/launch.py --preset recon_delivery_6uav --dry-run` 退出码 0，显示会话目录规则、保留数量和日志文件。`/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/python scripts/diagnose_run.py` 退出码 0，实读当时最新的实验和 `latest` 会话，按未收终态的 `cmd_id` 命中真实仿真日志。读取时任务尚未生成 `metrics.json`，诊断以配置、事件、指令及日志展示。本轮未另外执行整场 GUI 飞行验收。

- 2026-11-30 02:33 六机 GUI 运行 `99c14dbaac2e44e29f8a6cba3dcbdfa3`。用 `ump` 运行 `python scripts/diagnose_run.py` 并与 `experiments/logs/20261130_023310/` 及本次任务原始日志交叉核对。02:34:47–48 的 `_000028` 至 `_000032` 五条 `GOTO` 均在 `connect_tcp` 超时，首条对账同样超时，其余四条返回 404。仿真日志随后记录 `_000033` 至 `_000036` 启动成功。`_000027` 的平台 POST 耗时 5.32 秒，对应仿真接口内耗时 40.9 毫秒。连接延迟发生在哪一侧仍需分段测量。
- 同次运行 02:35:54.610，`Fleet.step()` 调用 `BaseAviary.step()` 时，PyBullet 读取机体位姿报 `GetBasePositionAndOrientation failed`，进程退出并断开六路遥测。后端清理会调用 `scheduler.stop("HOVER")`，与人工急停共用事件和文案。本次收尾记录为 `ABORTED / 操作员急停`，六条急停请求均因连接失败而无执行端确认。本次为日志排查，未重跑任务。
- 六机故障修复回放使用 02:33 归档任务的区域与旧搜投规划器，经临时端口、内存数据库和一个平台任务 WS 订阅运行。为复现六机同时工作，六架均挂载相机与虚拟投放载荷。现行异构预设直接搭配旧任务会因没有同机双载荷而被预检拒绝。改前 GUI 复现建连超时与指令失败并中止，修复后 GUI 跑满 145 秒窗口，116 次启动获 HTTP 200，仿真时钟超过原位姿故障的 88.875 秒。后端健康探测的中位数从 0.563 秒降至 0.059 秒，最大值从 2.958 秒降至 0.534 秒。主动结束观测时六条 HOVER 均获确认，任务终态记录为「平台服务关闭」。原始日志保存在 `/tmp/ump-six-repair.Nr8cX8/{baseline-six,fixed-gui}/`。
- 第一轮修复后，同配置无头回放跑满 145 秒，105 次启动获 HTTP 200，后端健康探测中位 0.252 秒、最大 1.772 秒。后段有 7 次指令对账报错和 5 次建连重试，5 条重试指令在收尾时仍未收到启动回执。使用 `ump` 运行临时对照脚本 `/tmp/ump-six-repair.Nr8cX8/replay.py`，参数依次为 `gui baseline-six`、`gui fixed-gui`、`headless fixed-headless`，三次均设 `--seconds 145`。修复后的回放按观察窗口主动收尾。
- 将覆盖计算移到工作线程并在遥测帧之间让出执行机会后，以 `headless fixed-headless-final --seconds 160` 复测。143 次指令启动均获 HTTP 200，137 次成功完成，余下 6 条在试验收尾获确认并抢占。建连重试、对账失败、节点失败和物理主循环异常均为 0。后端健康探测最大 0.702 秒。最后一条启动时仿真钟为 140.854 秒。日志在 `/tmp/ump-six-repair.Nr8cX8/fixed-headless-final/`，回放止于主动收尾。
- 最终代码在仓库根运行 `/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_m18_logging_and_diagnostics.py backend/tests/test_scheduler.py backend/tests/test_api_m3.py backend/tests/test_drone_adapter_compliance.py backend/tests/test_m9_fov_search_and_camera_ui.py simulators/pybullet_multirotor_sim/tests/test_flight_and_camera.py -q`，`39 passed, 23 warnings in 74.49s`。故障注入覆盖首次建连失败和重试耗尽、读超时对账、瞬态位姿读取失败且无重复物理步、持续位姿失败日志、覆盖首帧与更新、部分急停无回执。回归另覆盖完整的单机 FOV 任务和 5× 适配器契约。警告来自 Gymnasium 的浮点精度和 Starlette TestClient 的依赖弃用提示。
- 时间轴在 `frontend/` 实跑 `npx tsc --noEmit`、`npm run build` 和 `node scripts/check-timeline.mjs`，均退出 0。Vite 构建耗时 1.20 秒，主 JS 603.79 kB，保留既有 500 kB 体积提示。逻辑脚本覆盖快照和计划引用、事件时间定位、后台追加时锁定回看、末尾回实时、覆盖格去重和共享切片、缩减换池、轨迹裁剪以及 2:1 降采样保留首尾与下标映射。浏览器和仿真联调未纳入本轮验收。
- 回放档案在 `frontend/` 实跑 `npx tsc --noEmit`、`npm run build`、`node scripts/check-timeline.mjs` 均退出 0。Vite 构建耗时 1.63 秒，主 JS 614.54 kB，保留既有 500 kB 体积提示。脚本验证 JSON 往返、三个共享池去重与引用还原、覆盖格换池、轨迹裁剪偏移、201 条事件与场地元数据保留、离线末帧钳位、错误版本、空帧、越界索引和损坏的障碍物坐标。浏览器交互与仿真联调未纳入本轮验收。

## 6. 实现决策说明与下一阶段衔接提示

- M28_FIX1 的固定端口上，普通动作超时或被取消后用 0.8 秒电量查询隔开迟到 `ok`，优先降落直接发送并以新鲜遥测为准。SDK 动作 ACK 没有 ID，冲刷依赖数值回应把旧回执隔开。`plugin.py` 的 `KEEPALIVE_*` 与 `LINK_RETRY_SEC` 控制 2 秒保活超时、连续 3 次失联门槛及故障探针退避。故障期间在遥测仍新鲜时用 `battery?` 复查当前 SDK 会话。
- 图传最多重启 3 次，每次间隔至少 2 秒，配额在下次连接重置。`VIDEO_RETRY_*` 在 `plugin.py`，256 KiB 管道阈值在 `video.py`。遥控两级超时在 `manual_control.py`，断线退避 300／800／1500 ms 在 `VirtualRcPad.tsx`，收到服务端快照后重置重试次数。
- M28 连接时用首帧偏航校准起飞航向，位置积分留在执行端本地系，切换场地只替换映射。锚点和巡航速度在适配器配置表单调整。Tello 的 `stop` 需等待新鲜低速遥测才能确认。航段同时受 SDK 5 米单轴限制和单段运动时长约束。光流会累积漂移，返航沿经围栏校验的直线返回后降落。首次实机检查见 `plugins/drones/tello_adapter/README.md`。
- Tello 与官方 `Tello3.py` 示例使用相同的 Wi-Fi UDP SDK 握手。切换到本版后重启后端以读取新的 Schema。日常接入可直接扫描并激活，仅在调整设备参数时打开高级设置。 [官方 Tello SDK 2.0 中文说明](https://dl-cdn.ryzerobotics.com/downloads/Tello/Tello_SDK_2.0_%E4%BD%BF%E7%94%A8%E8%AF%B4%E6%98%8E.pdf#page=2)
- 真机事件中，2.5 m 起飞指令发出后，下一条指令先进入旧的刹停流程并返回 HTTP 409。后来悬停急停返回 503，遥测在最后一次 0.65 m 高度读数后掉线。新分支先发原地 `land`，用新收到的连续落地遥测确认，而不是沿用取消指令的刹停回执。遥测断流或控制链路报错时停止 SDK 保活，给机载失联保护留出条件。
- 后一次 0.8 m 实飞中，命令历史有两次起飞分别用时约 6.5 和 8.8 秒，末次起飞等待 13 秒后进入 3 秒刹停超时。18:22:07 的后端日志记录 `battery?` 收到 `ok` 后误置故障。修复将离地停稳定义与 SDK ACK 分开，避免两类回执问题阻断手控接管。
- 滨河科创园的围栏与建筑采用单外环 `Polygon`。禁飞区在 `properties.frame.no_fly_zones` 定义，同时提供 `MultiPolygon` 供 GIS 显示。UMP 解析器只从要素中读取 `Polygon`，因此带岛屿挖孔的河道、湿地、道路及地标保留为 GIS 图层。

- M27 按飞控地址与系统编号聚合同机发现结果，优先 TCP，其次主动 UDP，最后固定 UDP 监听。被动心跳可以触发源地址的 TCP 验证，避免机载广播被误当作双向连接。前端默认扫描 1 秒，API 默认 2.5 秒，单台 TCP 探测最多 0.4 秒。扫描全程不持平台锁。
- SSH 优先选择有 CRC 校验通过的 MAVLink v2 心跳的串口，找不到时回退首个可打开的设备。串口和波特率探测顺序在 `ssh_serial_remote.py`，登录超时与端口在 SSH 地址或 PX4 Schema 调整。显式断开会关闭 stdin、终止并回收 SSH 子进程。
- `ssh_tunnel.py` 中的 `ssh_askpass_env()` 只在连接期间创建本机临时套接字。密码只供首个请求读取，进程的参数和环境只传辅助程序与套接字路径。机群档案保留地址，后端重启后用密码重连时需重新填写。
- Ubuntu 转发服务按客户端拼接完整 MAVLink 帧后写串口，避免半帧交错。UDP 广播只发飞控心跳。用 `systemctl edit ump-px4-mavlink` 可配置固定串口和广播地址。切到 SSH 直连前停机载转发，确保单一串口占用。

- 双摇杆左侧固定 WASD，右侧固定 IJKL，方向键为右杆别名。Mode 1 / 2 仅调整各杆对应的升降和前后轴。切换目标机或失去遥控许可时释放本机遥控。PX4 与仿真器复用同一页面和键位。
- PX4 与倍速仿真共用后端时，默认 3 个逻辑秒的心跳阈值在 5× 下相当于约 0.6 个真实秒。`SimClock` 断开仿真源后仍按上次倍率外推。真机联调可在 `launch.yaml` 将 `backend.clock_mode` 设为 `realtime` 再启动后端，实时心跳仍保留原有超时保护。
- M26_FIX1 的零杆帧维持连接。收到新单步指令时，执行端先退出当前速度控制，浏览器仍可通过同一个会话用非零帧抢占航点。M28_FIX1 后 Space 回中，并在有运行中的单步指令时请求取消。窗口失焦只回中，隐藏页面、切换模块或停用遥控时同时清理会话。
- PX4 摇杆要求实时时钟、已解锁并离地、新鲜本地位置及航向、由 UMP 持有 Offboard。摇杆复用既有设定点循环，零杆或 0.6 秒断流后锁定最新本地位姿。失去遥测或飞控退出 Offboard 时停发；飞手接管后沿用 M24 的人工接管锁存。M26 继续标记 `IN_PROGRESS`，等待外部飞行验证。
- M26 新入口默认先进入待认证和未激活状态。旧 SQLite 机群记录迁移后同样待认证。历史 `Platform.connect_drones` 与 `POST /api/drones/connect` 省略激活选项时，在未配置认证密钥的环境继续自动握手并激活。配置密钥后通过集群接口提交认证，再单独激活。
- 仿真虚拟遥控看门狗使用 0.6 逻辑秒，前端连接打开后约 18 Hz 发送并在失焦、切页或释放时归零。紧急停止以运动执行端回执为准，在途启动指令凭 `cmd_id` 保留 `PREEMPTED` 终态。

- M25_FIX1 在收到地面上锁状态与新鲜本地位置后校准。地面显示高度固定为零，校准后任务高度使用 `raw_local_z - ground_z_offset`，下发目标与判稳同用飞控本地高度。若在空中首次接入且无地面样本，沿用已有坐标投影。显示锚点按 0.25 m 与 0.05 rad 两个阈值判断，解锁或离地即清除。Offboard 预流及起飞目标均读取实时位姿。
- 成功 ACK 仍需心跳确认，缺少 ACK 时保留原超时。新增用例从已在 Offboard 的地面桩开始测量解锁拒绝，实际由其他模式起飞时仍执行原有预流。用户报告的 17 步搜索与 RTL、急停实飞记录属于修复前基线。

- M24 的终态缓存保留最近 200 条记录，同一 `cmd_id` 的并发调用共用终态。模式、解锁和到达以遥测为准，旧 `COMMAND_ACK` 无法完成新指令。遥控器切人工模式后停发设定点及模式命令，接管状态锁存至落地上锁。
- `config.py` 调整 `offboard_hz`、速度和指令超时。室外原点优先使用手填值，其次使用 `GPS_GLOBAL_ORIGIN`、从 `HOME_POSITION` 换算的原点，最后回退到解锁前的首帧全局定位。飞行期间保留已确定的原点。只有全局定位时可上报室外位置，Offboard 动作还需要新鲜的本地位置和航向。
- `plugin.py` 的刹停检测用新位置速度帧和飞控模式来确认，超出窗口返回 `False`。SITL 或实机联调时可按真实遥测频率检查刹停确认耗时和 PX4 本身的 Offboard 丢链配置。

- 重规划仍按原规则严格验证图版本，丢弃过期补丁且最多重算两次。微步进度以调度器在求解前保存的 `completed_steps` 比对补丁触及的飞机和共享任务项。无关运行节点推进微步时，提交从最新执行图生成候选图，保留该节点进度。WS 使用独立的微步序号推送原有进度字段。
- 相机外环参数在 `camera_visibility.py` 的 `FOOTPRINT_RAYS`。条带由相邻射线上两段可见区间的四个端点取凸包，剔除零面积结果，合并后再与真实可见区域求交，避免端点舍入误差制造自交和跨墙填充。单帧错误日志含 `eye`、`forward` 供复放。慢帧排查分别量取 Bullet 渲染与外环计算，当前变更聚焦相机几何造成的进程退出。

- M22 在后端启动时加载一次系统配置。按需修改 `scheduler.planner_timeouts` 或 `world` 后重启后端。算法和刹停预算按真实时间计，巡检、心跳与防抖按逻辑时间计。某插件有阶段覆盖且未显式指定 HTTP 时限时，默认的客户端时限至少覆盖两个阶段预算中的较大值。任务预算写入现有 `experiments/<YYYYMMDD_HHMMSS>_<run_id>/config_snapshot.json` 的 `config` 对象。
- M21_FIX1 的 `_sweep_legs()` 只做几何裁剪、回退和收口。被障碍阻断的扫描段间转场以直线距离乘 1.35 估算，候选按该估算排序。完整 `sweep_route()` 仍逐段规划实际转场，首个可行候选通过后即采用。
- M21 将选定的扫线参数保存在 `FOV_SEARCH_AREA` 节点，续扫和换机从同一航点序列继续。静态补看预算取搜索机数量乘以 `max_static_relook_per_drone`。调联合视野采样可从 `visibility_grid_step_m` 和 `sample_spacing_m` 入手。
- 转场的升降折算系数在 `efficient_transit()`，默认每上升 1 m 按 2.5 m 水平航程比较。投送待命高度在 `_carrier_delivery_chain()`，以实际查证高度加 2 m 为目标，受场地限高约束。搜索接入和等待期间均使用显式 GOTO 高度。
- 当实际参与分区的搜索机少于知识库内同角色的无人机，监控需要调用方提供 `task_area_expected_parts`，当前调度器只发布区域多边形。

- 回放文件使用 `ump-replay-<runId>-<YYYYMMDD_HHMMSS>.json`，时间取 UTC。保存使用当前缓冲中全部已保留帧，加载后可以再次导出。离线回放使用网格底图，任务控制、标绘和空域编辑暂停，退出后恢复原有地图、编辑草稿和机群轮询。
- 离线加载先展示末帧，从末帧播放会从第 0 帧开始，播完停在末帧。在线拖到末尾仍回实时。步进速度继续由 `useRun.ts` 的 `PLAYBACK_INTERVAL_MS` 控制。档案保存相机视野与覆盖格等快照数据，相机面板在离线模式显示提示。

- 时间轴每个运行只留在当前页面内存。WebSocket 重连成功回实时并接续缓冲，任务终态保留缓冲，`begin()` 清空上一任务。刷新页面后从新收到的帧开始记录，同一运行可从 `sessionStorage` 补回最近 1500 点／机的轨迹。事件历史按任务保留，实时记录仍展示最近 200 条。
- 帧和轨迹上限在 `timelineHistory.ts` 的 `FRAME_LIMIT`（2400）与 `TRACK_LIMIT`（6000／机）调整，播放节奏在 `useRun.ts` 的 `PLAYBACK_INTERVAL_MS`（250）调整。降采样保留首帧、偶数下标和最新帧，旧奇数下标落到相邻前帧。轨迹超限后，早期帧只显示轨迹池里尚存的点。覆盖数组缩减时创建新池，旧帧继续引用原池。

- 机体状态读取遇到 `pybullet.error` 时，若客户端仍在线就只重读一遍位姿和速度。物理步进和控制输入不重放。再次失败时保留原异常，并在日志记录客户端、刚体 ID 和机号映射后退出。由于改前 GUI 回放自然复现的是建连超时，位姿读取失败由故障注入分别验证瞬态恢复和持续失败。
- PyBullet 在 WS 首帧发送当前覆盖观测，后续按观测 tick 发送更新。指令终态和其它载荷包沿用各自游标。启动 POST 遇到 `ConnectTimeout` 时仅复用相同请求体重试一次。读超时仍按原 ID 查状态，重试也失败时进入现有对账流程。平台急停保留本地节点抢占记录，收到执行端确认后才将对应指令记为 `PREEMPTED`。
- 覆盖监控用 `asyncio.to_thread` 对现有世界快照计算 `KBDelta`。调度器仍按原顺序处理监控器和应用增量。适配器处理完一帧后主动让出事件循环，使已在 WS 缓冲中的帧与指令 HTTP 协程轮流推进。

- M18 的启动目录由本地时间命名，同秒并发启动时等到下一秒分配。保留数量在 `scripts/launch.py` 的 `SESSION_RETENTION` 调整，`latest` 以相对软链接原子替换。
- `runtime.log` 记录 `INFO` 及以上。根 logger 的文件处理器按任务上下文排除其他运行及超时后迟归的规划线程，平台后台遥测等进程日志在任务期间也会进入该文件。任务结束即移除并关闭处理器。
- `commands.jsonl` 的 `dispatch` 是调度器提交指令，`cancel` 是刹停反馈或急停请求，`preempted` 是调度器或执行端标记的抢占终态。急停请求的 `status` 标有 `REQUESTED`，可用相同 `cmd_id` 在适配器及仿真日志对照回执。诊断把缺终态的指令也列出，以便查看运行中或中途退出的任务。
- PyBullet 的慢调用阈值在 `pybullet_sim/service.py` 的 `SLOW_CALL_SECONDS`，默认 0.5 秒。路由日志中的 `latency_ms` 从请求入队量到 HTTP 协程收到结果，包含物理线程排队和执行时间。接触查询返回 `None` 时统一视为无接触。

- 节点状态改变、复合技能微步完成、运行期任务项更新和补丁提交会推进图版本。算法线程使用各自的快照，主循环继续推进。补丁过期最多重算两次。默认 5 秒预算可通过 `algorithm_timeout` 调整，使用事件循环的真实耗时。Python 工作线程超时后的迟到结果会丢弃。
- 重规划先验证候选图，再等待适配器确认刹停，随后回写进度、撤销旧指令归属、提交补丁。调度器在接管后的实际下发点按最新状态再编译、校验微步。技能插件负责根据 `resume_from` 跳过已完成步数，调度器用偏移恢复累计进度，并把 `completed_waypoints` 恢复成历史 GOTO 记录。
- 外推时钟在每帧记录单调锚点，并取帧时间与当前外推时间的较大值。失去遥测后继续按当前倍率推进。心跳门限是距末次遥测严格大于 3.0 逻辑秒，检测粒度由调度器的 tick 决定。
- 适配器直接连接配置的仿真地址。WS 重连首帧立即触发活动指令 GET 对账，常规对账间隔和执行时限按仿真逻辑时间计，HTTP 请求与重连间隔按真实时间计。室内在适配器边界应用动捕变换，室外同原点时 Wire ENU 可直接交换，不同原点时用 `wire_geo_origin` 转换。
- 区域、走廊与已知航段整体检查围栏和禁飞区。禁飞区边界计入相交。动态禁飞区检查仍活动的航线，历史抢占和完成节点保留原轨迹。凹围栏内的非法直连由规划器改道。动态目标由巡检微步结束后写回 `confirmed=True`。
- 活跃 DAG 由 `depends_on` 驱动。`loop_target_node_id` 指向自身或同机技能祖先。每轮仅重置该回环路径上的同机技能与其任务项的完成标记、微步断点。已完成的跨机同步屏障可复用，同机调度按拓扑顺序推进。
- 调整阈值可查看 `world_store.HEARTBEAT_TIMEOUT`、`event_bus.DEBOUNCE_SECONDS`、`scheduler.ALGORITHM_TIMEOUT` 与 `scheduler.MAX_PATCH_RETRIES`。`PlanScheduler` 每个任务建一个实例，实验目录由指定或生成的 `run_id` 命名。

- M3 每次启动任务使用新的知识库，保留当前机群遥测，使上次的目标、覆盖率和完成项不会进入新任务。任务和重连互斥。机群重新连接时先让新连接接收遥测，成功后再替换旧连接。应用关闭时先提交 HOVER 并等待任务收尾，再断开适配器。
- M5 由微内核保留被补丁移除的运行节点并标记 `PREEMPTED`，同 ID upsert 可以替换。默认 `replan_failure_policy="abort"`。选 `"reject"` 时，算法失败或候选校验失败只发布 `PATCH_REJECTED`，活动指令继续执行。已经发出刹停而未收到确认时，仍按安全中止处理。
- 通过 `task_plugin` 接入有限任务的目标判据，首次达成发布 `GOAL_ACHIEVED`，图执行结束时重新复核。动态任务项预检复用几何与技能/载荷校验，使用在线可执行机群。合法项按 ID 更新任务快照，由所选规划器编入图。M12 起贪心规划器支持 `NEW_TASK_ITEM`。
- `plans.jsonl` 每次求解尝试一条记录，含过期重算。`metrics.json` 的重规划次数按尝试计，平均求解时间含初始规划。每机航程与最小三维间距基于同帧遥测采样，间距仅统计在线且离地的无人机，距离标准差使用总体标准差。目标确认时间优先取事件时间或首次观测确认的逻辑时间。
- 地图在前端坐标边界做 WGS-84 与 ENU 转换，任务点位以米制 ENU 传输。`FrameConfig.geo_origin` 是室外基准元数据。地图根据 Schema 的点和坐标对形态发现可绘制字段，任务表单和视口共享同一份配置。

- M4 的 `cancel_skill()` 仅在本地活动指令仍与请求 ID 相符时采用 HTTP 回执中的刹停状态，避免回执覆盖其他指令。HTTP 与 WS 的终态字典统一去除 WS 分发用的 `drone_id`。仿真协议路由与返回载荷保持原契约。
- M4 急停用例在新指令已占用 `WorldStore` 归属时释放旧回执。旧回执来自仿真器真实的指令终态缓存，再由测试控制其交给旧调度协程的时间。

- 中文字段说明从插件与坐标模型的 JSON Schema 元数据读取。第三方插件可在配置模型里用 `Field(title=..., description=...)` 提供中文名称和帮助。表单操作用带可见文字的按钮模板替代默认图标按钮，执行状态仅在显示层翻译，API 仍接收原有状态值与载荷标识。运行中的后端须重启以重新扫描 Schema，Vite 页面刷新后即可取得中文字段。

- M6 地图激活保留原始地图，激活时的 `fleet_transform` 属于本次对齐。显式任务 `frame` 可用于单次任务和适配器。仿真初位由执行端维护，使用 Wire 局部坐标且 `z=0`。缩编平台连接后，仿真器可继续托管其他客户端使用的无人机。
- 下发坐标先解除刚体对齐，再按需转换到仿真器的大地原点。遥测先换回地图大地原点，再应用刚体对齐。预检用适配器提供的临时坐标快照，拒绝越界时不会改写当前机群对齐。

- M7 的默认地理锚点在 `map/scene.ts`，场地自带原点优先。Cesium 斜视拾取和场地 ENU 地平面求交，避免高程原点造成横向偏移。WebGL 初始化或渲染失败时改用 Canvas。主题变量集中在 `styles/theme.css`，天地图的缺片处理见下方 M13 说明。
- M7 的右键疑似目标按契约提交 `z=0`，当时用 `min_alt=0` 的仿真地图验证重规划。M8 的巡检航点按场地最低飞行高度抬高。紧急插单沿用同一 API，选择贪心规划器即可编排运行期新任务。
- M8 将物理步进设为 120 Hz，按逻辑 tick 为每架相机安排约 4 Hz 的采样，遥测推送为 5 Hz。GUI 与 DIRECT 由主线程调用 Bullet，HTTP 在守护线程运行。取消在主线程清零刚体速度并记录终态后才返回。适配器使用 `asyncio.timeout` 等待遥测，保留与进度同时发生的协程取消。
- 相机参数及最小红色连通域位于 `camera.py`。反投影先线性化深度缓冲，再用像素质心和相机姿态恢复 ENU 表面观测。默认最小连通域为 12 像素，深度 JPEG 的灰度范围为 0–12 m。围栏、障碍物和红球在 `scene.py`，红球作为可见地标，导出通过字段白名单只保留静态地图。 [PyBullet 深度换算示例](https://github.com/bulletphysics/bullet3/blob/master/examples/pybullet/examples/getCameraImageTest.py)
- 参与无人机挂载 RGB-D 时，默认监控按 0.75 m 水平半径合并同标签观测。显式监控配置优先，启用视觉巡检时可触发重规划。巡检航点取观测高度和场地最低飞行高度的较大值，知识库保留相机观测坐标。
- 平台只为停稳、无活动指令的悬停无人机设置待命许可。连续悬停遥测保留许可，下发新任务指令、返航或掉线后清除。内置规划器继续执行处于悬停待命的无人机时从第一个任务航段开始。
- 平台任务和航段沿用围栏、显式静态及动态禁飞区校验，物理障碍由无人机侧处理。PyBullet 保留碰撞仿真。旧平台输出的地图可能已把障碍轮廓写进 `no_fly_zones`，可从原始场景重新导入，或仅移除能追溯到旧自动合并的轮廓。
- 执行端有独立边界时，预检在任务坐标中分别验证任务配置和执行端声明的几何边界。任务地图无需改写。PyBullet 的障碍物仍供显示及仿真碰撞使用，旧运动学仿真器的地图接口返回 404 时沿用任务围栏。
- Cesium 3D 按现有 glTF 模型的实际 X／Z 外廓归一到 0.30×0.30 m，取消模型最小像素尺寸。二维机位箭头使用固定屏幕像素尺寸，样式和尺寸在 `droneHeadingMarker.ts` 调整。纹理默认指北，ENU 偏航正东为零、逆时针为正。Canvas 以 `π/2 - yaw` 顺时针旋转，Cesium Billboard 以 `yaw - π/2` 逆时针旋转并复用原有插值位姿。
- M9 的航带间距使用梯形近边宽度乘以 `1 - overlap_ratio`，起点只在合法空间内回退。A* 先用 0.5 米网格，必要时细化为 0.25 米，简化后逐段验证。布局固定的扫描微步保留断点。巡检后或换机时，规划器生成独立接入航段，再从旧下标续扫。PyBullet 提供真实返航点，规划器先绕到其上方再下发 RTL。
- 相机取样步长和网格大小可在 `pybullet_sim/camera.py` 调整。规划器表单的相机参数应与实际相机内参一致。理论视野可向地平线截断，实际覆盖只由深度采样累计。区域的视觉覆盖率与原有任务微步进度分别记录。

- M10 的 `flight.py` 用 `Physics.PYB_GND_DRAG_DW` 启用 URDF 惯量、四电机、近地效应、阻力和下洗。沿航段推进的参考限制加减速，内环输入误差也受限。调巡航或垂直速度可从 `MAX_SPEED`、`MAX_CLIMB_SPEED`、`MAX_DESCENT_SPEED` 入手，默认分别为 3.5、2.2、1.6 m/s。
- 取消和 HOVER 急停先在物理线程锁定当前位置和零参考速度、写指令终态，再返回 HTTP 回执。实际速度由之后的 PID 步进降低。碰撞时根据接触法线设置脱离表面的悬停参考。降至 3.5 cm 内并靠近降落点后切桨，由地面接触和低速确认着陆。
- 机群 ID 变化时关闭旧 Aviary，重建后加载同一场景并恢复未重配机体的物理状态和指令记录。仅重配已有 ID 时原地更新刚体并重置控制器。相机从观测提取位置和 yaw，固定 pitch，忽略机身 roll/pitch。GUI 优先使用硬件渲染并在调用异常时切换一次，DIRECT 使用 TinyRenderer。JPEG 缓存在 HTTP 线程请求的当前帧对象上。

- M11 将活动地图切换和对齐变换作为一次 SQLite 提交，从仿真器导入并激活时等适配器对齐成功后提交。静态地图首次激活时也保存地图快照，以便重启恢复。机群档案在整批连接成功后保存，缩编时按新机群替换档案。启动时逐个恢复已保存的连接。
- 任务摘要在任务结束后落盘，使用平台逻辑时钟记录起止时刻。内存上限在 `main.py` 的 `MAX_RETAINED_RUNS` 调整，默认 50 个已结束运行。SQLite 保存终态摘要；运行中途进程退出时，任务执行状态不会续跑。
- 远程规划器由远端校验具体配置，平台校验输出图。调度器的默认 5 秒算法预算仍适用，清单里的 `timeout_sec` 用于 HTTP 请求。仅在启动扫描时获取远端 Schema，服务就绪后重启平台即可重新加载。

- M12 补齐三处内核边界。预检要求同一架无人机同时满足任务项技能与载荷，分散在不同无人机时返回 `NO_MATCHING_DRONE`。原生动作成功由调度器通过 `KBDelta` 记录完成项。普通插单通过版本化的回环边更新迁移正在运行的循环末节点，继续当前指令并接入新节点。
- 循环里的初始任务与普通插单随每轮重复。紧急插单和已探测目标巡检只执行一次，抢占后续接本轮并保留原回环起点。受抢占的扫描沿用原 `item_id` 的微步断点。低电机退出其循环并按既有原语返航。
- 两套仿真器将投放进度分给飞抵和悬停两个阶段。PyBullet 的 `DROP_PAYLOAD` 在物理线程同步清零线速度与角速度，然后由现有控制器接管悬停。投放成功表示执行端记录了一次虚拟载荷投放，可用指令终态缓存查证。

- M13 的网格参数集中在 `scene.ts` 的 `siteGrid()`，室内 2 m、室外 10 m，围栏外留 3 格。地面图层的毫米至厘米级高度偏移由同文件的 `ground` 管理。Cesium 引擎用 `modelSkidBottom` 对齐模型底面，`poseBlendMs` 默认 150 ms。模型、标签、垂线、投影环和跟随视角使用同一份插值位姿。
- 天地图使用 WebMercator 层级 1～18，限制缩放距离为 250 km。Cesium 1.86 在瓦片失败时会回查父级，请求入口拦截 0 级。影像和注记各自保留已加载图层，切换底图时才替换图层。
- 任务恢复以服务端活动运行 ID 为准。同一标签页保留本页启动时的场地、初始任务项、参与机群和每机最近 1500 个轨迹点。其他标签页可以接管实时监控和急停，使用活动地图和图节点推导显示上下文。任务状态接口未提供其他页面的历史轨迹和单次运行场地。
- 结构化连接表从状态接口回填机号和适配器。展开已选适配器的 Schema 表单可填写执行端地址和超时，未填写的参数沿用已保存配置或后端默认值。原生能力筛选集中在 `utils/labels.ts`，任务属性编辑和右键调度共用 `TaskItemFields.tsx`。
- SQLite 旧机群档案可恢复。仿真适配器按 Pydantic v2 默认规则忽略旧档案的载荷与初位键，连接成功后的能力和位置取自 Wire。异构机群需在对应启动预设的 `drone_payloads` 下逐机修改，补货及调整起飞点可由仿真器的独立调试接口完成。
- M13 近景中使用同一局部 ENU `PolylineCollection` 绘制地面环和高度线。环由 64 段闭合折线组成，飞机平移时更新现有图元位置。遥测插值在 Cesium 的 `preUpdate` 中执行，与相机输入处在同一帧。手势打断自动飞行，使用椭球参照进行拖动和缩放。随包 Cesium 1.86 在惯性系数为 0 时仍运行衰减分支，设置为 1 可跳过该分支，升级 Cesium 时需核对这一行为。

- M14 的预检结果绑定活动地图、场地、机群对齐和完整任务配置。空域草稿、未应用的对齐和进行中的标绘会拦下发射。确认卡显示手动选择的监控器，自动启用的监控器由后端决定。加载预设时保留未接入的机号，操作员可勾除或通过预检看到问题。
- 草稿 ID 在首次修改时生成，同一草稿的重试沿用这个 ID。Cesium 标绘预览仅更新已存在的折线图元，放弃草稿恢复当前活动地图。标绘长度和面积可在 `utils/geo.ts` 的 `drawingMetrics()` 调整。
- 执行时间轴保留 WS 最近一次给出的节点航点，以支持选中已完成节点。没有航点时仍能选中关联机体或显示节点参数提供的目标点。严重告警在当前页面保留至手动关闭，急停事件和急停失败原因通过运行 ID 合并，避免同一次急停重复出现。
- 监控配置的「在地图上选点」从 RJSF 解析后的 ENU 对象字段动态生成，包含数组中的嵌套坐标。回填沿用表单字段自己的更新回调，仅替换本项的东、北坐标，保留手填高度与航向。配置或场地发生变化会结束待选点状态，避免写入已换位或删除的目标。

- M14_FIX1 的 Cesium 位姿插值按每机实际到达间隔做指数平滑，限制在 180–420 ms。很长的待命或断流间隔不参与平滑估算。累计覆盖通过网格尺寸和逐点内容判等复用形状，Cesium 对无变化的覆盖批次直接跳过。
- PyBullet GUI 的周期相机在 RTL 或地面姿态稳定时暂停，默认仍保留每架相机首帧。稳定判定对比上次后台观测的位置 3 cm 与偏航 0.04 rad。RTL 在已到返航高度时直接平移，偏航参考误差上限为 1 rad，下降前仍对准起始航向。
- `Simulation(fleet, camera, *, camera_hz, preview_hz=10.0)` 给后台观测与额外预览各自分配采样时隙。后台观测优先，同一架机若同时收到预览请求就复用该帧。额外预览只拍图，省去目标识别与覆盖反投影。仿真预览上限高于浏览器的 8 Hz 取图目标，给控制 tick 和网络调度留余量。浏览器目标调整 `CameraPanel.tsx` 的 `FRAME_INTERVAL_MS`，仿真端调整 `--preview-hz`。

- M15 的物理货箱随执行端的 `cargo_dropper` 载荷挂载。`cargo.py` 管理绳长、阻尼、刚体接触与触地判定，`flight.py` 只在投放指令进入悬停阶段后切绳。挂载物为无碰撞视觉体，箱底保持在地面以上。切绳后箱体独立推进，因此此时取消指令仍会收到落地包。判稳条件为触地附近速度小于 0.06 m/s 持续 0.25 秒，达到 2.5 秒上限时使用当时的箱体位姿。
- 投放区几何、障碍色与位置在场地 JSON 调整，颜色阈值与最小连通域在 `camera.py` 调整。新监控器发布观测事件，`trigger_replan=False`。相机覆盖继续由已有通用监控处理。无头联调使用预先给定的模拟投放点，M15 的视觉触发自主投放、对应任务和规划插件缺失。
- FOV 规划以 40 米任务多边形切扫描线，起扫点根据近边视场沿航带向外回退，转场和避障校验使用 80 米围栏。场地更新后可用新地图 ID 重新导入并激活，保留原地图修订。
- 原生窗口旋转和缩放由 Bullet 处理，跟随逻辑读取窗口当前的角度、距离，并更新观察中心。相机初始跟随距离和俯视角在 `gui.py` 调整。手动卸货检查现有货箱及悬停状态，原样使用当前机位和航向生成投放动作。
- 投送区琥珀靶心为 1.4 米正方形，遮挡及经过视野边缘时，反投影质心会在其约 1.98 米的对角范围内变化。两种监控器把 `drop_zone` 的观测合并半径下限设为 2.2 米，跨机共用任务快照上的目标 ID。其它类别继续使用各自配置半径。旧任务已记录的标记保留在原记录，新任务从空知识库开始。
- **M15 自动搜投闭环补全（2026-11-29）**：新增纯自包含任务插件 `plugins/tasks/cargo_search_delivery/`、避障搜索与单架次投送规划器 `plugins/planners/cargo_search_delivery_planner/`（内含等面积多边形切分与匈牙利指派 `geometry.py`），并在 `plugins/monitors/cargo_delivery_monitor/plugin.py` 增设默认开启的 `replan_on_detection` 开关与 `drop:*` 确认兜底；同时补充前端可直接导入的单/双机自动搜投预设 `cargo_search_delivery_single_40x40.preset.json` 与 `cargo_search_delivery_dual_40x40.preset.json`。独立实跑 `pytest backend/tests/test_m15_cargo_search_delivery.py simulators/pybullet_multirotor_sim/tests/ -q` 全部通过（`18 passed in 58.17s`），涵盖独立无头 PyBullet“起飞搜索 → RGB-D 发现隐藏投放区 → 动态绕障抵近 → 切绳自由落体命中投放区 → 确认并返航”全自动端到端闭环，`backend/src/ump/` 与 `frontend/` 零改动。

- 覆盖层高程在 `scene.ts` 的 `ground` 调整。Cesium 先加入同步图元、同帧移除旧图元。实体障碍物以不透明材质写入深度，覆盖层只读深度。Canvas 按共享形状顺序绘制。
- 相机在 `camera.py` 以 2 像素步长反投影、筛选 −0.10～0.12 m 高度内及水平 30 m 内的地面点。`camera_visibility.py` 的 `FOOTPRINT_RAYS` 默认 33，使用障碍物投影裁剪射线及射线间的边界。Wire 每帧只能表示一个无洞外环，有多个可见连通片时上报面积最大的一片。覆盖格独立从可见深度采样。
- 平台按数据包到达时的无人机位姿检查新格，缺省高度的地图障碍按全高遮挡处理。覆盖格沿用当前任务的固定网格，已记录的格保留。覆盖率按区域修订增量累计，修订变化时用累计格重新计算。净空面积不超过 `1e-6` m² 时返回 0。
- M17 的阵容、载荷和停机坪在 `launch.yaml` 的 `survey_6uav` 下调整，围栏与障碍在场景 JSON 调整，四个区域与测绘高度在任务预设调整。初位校验复用 `Fleet.configure_fleet()` 的边界和机身间距判据。预设机号顺序与区域顺序对应，现有规划器按相机载荷筛选并逐区分配。
- **M17 异构“侦察—查证—处置”跨机协同链与遮挡感知盲区补看补全（2026-11-30）**：
  - 新增 120×120m 围栏 / 64×64m 17 障碍 + 2 遮挡隐蔽投放区（`nw_courtyard_pad`、`ne_shadow_pad`）场景 `simulators/pybullet_multirotor_sim/scenes/recon_delivery_64x64.json`、前端一键任务预设 `recon_delivery_6uav_64x64.preset.json`，并在 `launch.yaml` 新增且默认启用 `recon_delivery_6uav`（4 搜索机 `scout_1..4` 挂 `rgbd_camera` + 2 投送机 `carrier_1..2` 挂 `cargo_dropper`，保留原有 `GuiControls` `1`–`6` 切机与 `0` 全景逻辑）。
  - 新增纯自包含插件：`plugins/tasks/recon_confirm_delivery/`（按异构角色拆分 `area` 与机群技能校验）、`plugins/planners/recon_confirm_delivery_planner/`（`partition.py` 净空面积加权二分 + 匈牙利最优指派；`visibility.py` 3D LOS 预规划/运行期盲区检测与 Next-Best-View 调姿补看求解；`plugin.py` 跨机 `confirm → DROP_PAYLOAD` `depends_on` DAG、A* 最小航程防冲突投送指派与离线跨机依赖修复）、`plugins/monitors/coverage_gap_monitor/`（边沿触发 `OPERATOR_INJECT(kind="coverage_gap")` 闭环补看监控）。
  - 实跑验证：`pytest simulators/pybullet_multirotor_sim/tests/test_recon_delivery_scene.py simulators/pybullet_multirotor_sim/tests/test_survey_scene.py backend/tests/test_m17_recon_confirm_delivery.py backend/tests/test_m17_survey.py backend/tests/test_launch_config.py backend/tests/test_m15_cargo_search_delivery.py -k "not autonomous" -q` 得 `22 passed in 60.19s`；`./scripts/launch.py --preset recon_delivery_6uav --dry-run` 通过；AST 六大红线扫描 `REDLINE_VIOLATIONS: []`；`backend/src/ump/` 与 `frontend/` 零改动。

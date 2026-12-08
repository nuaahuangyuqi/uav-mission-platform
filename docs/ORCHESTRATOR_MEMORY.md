# UMP 指挥与审查官持久记忆账本（ORCHESTRATOR MEMORY）

> **维护者**：Antigravity（总指挥 & 独立审查官） | **Codex 只读禁改**  
> **新对话恢复指引**：读取本文件 + `docs/HANDOFF.md` + `git status --short`，即可无损恢复全部推进上下文。

---

## 1. 当前全局状态机（Current State）

* **当前所处阶段**：`M28（大疆 Tello 单机 Wi-Fi 适配器 + 实时图传 + 极简一键接入 + 虚拟摇杆无级调速）`
* **当前子状态**：`M28_PROMPT_ISSUED`（2026-12-08 基于 M27_APPROVED 下发至 Codex）
* **M28 核心目标与必查验收项**：
  1. 新增 `plugins/drones/tello_adapter/` 单机 Wi-Fi 适配器（纯标准库 UDP 8889/8890，零新增 Python 第三方依赖；串行命令锁与无回执高频 `rc` 发送分离；默认 5s 保活防 15s 自动降落）；
  2. 方案 A 室内光流航位推算（基于初始锚点与 `ClockProvider.now()` 积分 `vgx/vgy` 与 `yaw`，高度优先 `tof` 回退 `h`，地面 `IDLE` 锚定防漂移），完整实现 5 个 L0 原语、`cmd_id` 200 条终态幂等缓存、`cancel_skill` 同步刹停确认、`emergency_stop` 悬停/软件返航（严禁误发断电停桨 `emergency`），以及 `set_manual_control`（`yaw_rate_rps > 0` 为顺时针右转，与全平台一致）；
  3. 实时图传：Python 监听 `video_port`（默认 `11111`）喂给本机 `ffmpeg` 子进程解码 MJPEG，实现 `fetch_camera_frame("rgb")` / `fetch_camera_info()` 并在启用图传时上报 `rgb_camera` 载荷，断开时发 `streamoff` 并干净回收子进程与 socket；无 `ffmpeg` 时优雅降级不阻塞飞行；
  4. 极简一键接入：`TelloDroneAdapter.discover()` 主动探测 `192.168.10.1:8889` 返回 `DiscoveredDrone`；前端 `FleetManagementView.tsx` 通用支持发现列表「一键接入并激活」（复用 `POST /api/fleet/connect` 的 `auto_authenticate: true, auto_activate: true`，零硬编码 Tello）；新增 `launch.tello.yaml` 与 `plugins/drones/tello_adapter/README.md`；
  5. 虚拟摇杆无级调速：升级 `frontend/src/state/virtualRc.ts` 与 `VirtualRcPad.tsx`，支持水平速度（0.2–3.5 m/s）、垂直速度（0.2–1.6 m/s）、偏航角速度（0.2–2.0 rad/s）滑块+数值自由微调与 `localStorage` 持久化，保留 `1/2/3` 快捷预设并实时生效，严守后端 `ControlFrame` 限幅；
  6. 红线与最小验收：新增 `backend/tests/test_m28_tello_adapter.py`（Mock UDP 桩覆盖核心契约/光流定位/摇杆/发现/图传管线），前端 `npx tsc --noEmit && npm run build` 绿灯，静态红线全绿，`docs/HANDOFF.md` 已更新。
* **当前基线与下一阶段衔接备忘**：
  - 集群隔离入口为 `GET /api/fleet` 与 `POST /api/fleet/{connect,authenticate,activate,disconnect}`，未激活机解绑 `WorldStore` 且掩码 `telemetry=None`，`GET /api/drones` 与任务/地图仅对已激活机生效。
  - 单机控制入口为 `POST /api/drones/{id}/commands`、`WS /ws/drones/{id}/control` 与 `/manual_control`（`0.6s` 看门狗归零悬停），`SimDroneAdapter` 与 `Px4MavlinkAdapter` 均已实现 `set_manual_control`；注意真机/外部 SITL 联调须设 `UMP_CLOCK_MODE=realtime`。
  - 前端为 4 视图无侧边栏架构（`'home' | 'fleet' | 'control' | 'mission'`），切换视图保持 `useRun` 任务 WebSocket 不断流，单机控制复用 `MapSurface` 与 `VirtualRcPad`。
* **历史基线备忘**：
  - `35c064b` 为 M1～M23 稳定基线；M24～M27 已全部 `APPROVED`。

---

## 2. 已验收里程碑折叠摘要（All Approved）

* **M1～M5（微内核、独立仿真器、6 插件、合规套件与内核封版）**：`APPROVED`（35 用例绿灯，6 份插件手册已封版）。
* **M6（外部地图、机群初位与对齐、任务规则和规划器绑定）**：`APPROVED`（`39 passed`；红线零命中）。
* **M7（航迹风格新一代 Cesium 实时任务控制台全功能实装）**：`APPROVED`（`tsc --noEmit` 与 Vite 构建通过，红线零命中）。
* **M8（PyBullet RGB-D 仿真、地图导出与视觉巡检闭环）**：`APPROVED`（`42 passed`，红线零命中）。
* **M9（严格前倾相机 FOV 避障搜索 + 真实覆盖 + 相机预览浮窗与一键导图）**：`APPROVED`（M9 专项与前端构建通过，红线零命中）。
* **M10（`gym-pybullet-drones` 四旋翼动力学 + GUI 流畅度优化 + FIX1 碰撞后着陆修复）**：`APPROVED`（`simulators` `3 passed`、`backend` `45 passed`、前端构建通过、红线零命中）。
* **M11（后端工程底座加固与插件隔离）**：`APPROVED`（SQLite 持久化、坏插件隔离 + `/api/healthz`、`runtime: http` 远程规划器、`UMP_CLOCK_MODE` & `base_url` 去硬编码、`ws_stream` 版本节流；全量 `50 passed`、红线零命中）。
* **M12（自定义原生动作原语 + 异构机群匹配 + 动态插单与持续循环）**：`APPROVED`（通用坐标递归转换、双仿真器原生闭环、同机能力载荷校验、`NEW_TASK_ITEM` 普通/抢占插单与持续循环巡逻；全量 `53 passed`、红线零命中）。
* **M13（前端工程能力对齐 + 3 项地图渲染核心修复）**：`APPROVED`（固定 2m/10m 静态网格、glTF 起落架贴地与 150ms 同帧插值 + 地面投影环与地坪棱线、天地图 1～18 级容错保图、`/api/healthz` 刷新恢复运行态、结构化异构连接与右键动态调度浮卡；构建与红线全绿）。
* **M14（前端地面站工作流重构 + 标绘/防呆/预设收官）**：`APPROVED`（非模态 3 步任务编排抽屉 + 独立场地/对齐弹窗 + 发射确认卡、标绘撤点/快捷键/实时边长面积 + RJSF 嵌套坐标选点、空域编辑草稿态批量保存、预检点击定位 + `CRITICAL` 持久横幅 + 增强时间轴联动 + 本地任务预设导入导出）。
* **M14_FIX1（流畅度/返航闪现修复 + 多任务切换 + 实时相机提速与 2D 航向箭头）**：`APPROVED`（2026-11-29 独立验收：`simulators` `6 passed` (2.98s)、前端构建 1.53s 绿灯、源码零红线违规；非运行态返航动态高频轮询、Cesium 自适应帧间隔 180–420ms 插值、覆盖缓存、PyBullet GUI 停地/RTL 暂停周期相机 + RTL 并行平移偏航 + 按需 ~8Hz 相机预览提速、完整任务插件目录切换、2D 航向三角箭头）。
* **M15（40×40m 多障碍场景 + 吊挂切绳自由落体 + 自动搜索投送插件闭环）**：`APPROVED`（2026-11-29：`18 passed` (58.17s)、红线全绿；Codex 完成 PyBullet 场景/货箱绳索自由落体/RGB-D `drop_zone` 检测与基础监控，Antigravity 依用户授权补齐 `cargo_search_delivery`、`cargo_search_delivery_planner`、`replan_on_detection` 及单/双机预设并跑通端到端自动搜投验证）。
* **M16（载荷与连接只读解耦 + 搜索覆盖防闪烁/防破面与 3D 视野遮挡修复）**：`APPROVED`（执行端启动装配载荷与 RJSF 连接表单、Cesium 同步单图元原子替换与地表分层拉开、PyBullet 高密度深度反投影 + 3D 视线遮挡裁剪与净空覆盖率统计）。
* **M17（64×64m 17 障碍 6 机异构“侦察—查证—处置”跨机协同链 + 遮挡感知盲区补看）**：`APPROVED`（2026-11-30：`22 passed` (60.19s)、红线全绿；新增 `recon_delivery_64x64.json`、`recon_confirm_delivery`、`recon_confirm_delivery_planner`、`coverage_gap_monitor` 与 `recon_delivery_6uav` 启动预设）。
* **M18（四层轻量级统一日志与一键排障体系 + 适配器异常透传 + PyBullet 碰撞空值修复）**：`APPROVED`（2026-11-30：`15 passed` (2.63s)、`launch.py --dry-run` 与 `diagnose_run.py` 通过、AST 红线零违规）。
* **M19（前端执行时间轴拖动回看 + 末尾回归实时 + 默认实时模式）**：`APPROVED`（2026-11-30：`tsc --noEmit` + Vite 构建 1.75s 全绿、`frontend/scripts/check-timeline.mjs` 断言全绿；`timelineHistory.ts` 实现轨迹/覆盖共享池切片与 2:1 降采样，`CesiumMapEngine` 支持 `instantPose` 无拖影定位）。
* **M24（Mac 端原生 MAVLink 直连真机插件 `px4_mavlink_adapter`）**：`APPROVED`（2026-12-07 独立验收：`23 passed, 1 skipped` in 16.50s，覆盖 8 项准入门禁 + ENU↔NED/室外 `HOME_POSITION` 自动对齐/RC `MANUAL` 退让；微内核与前端零改动，四项红线扫描全绿）。
* **M25_FIX1（PX4 真机拒因透传、速度掩码、地面高度校准与静止锚定）**：`APPROVED`（2026-12-08 随 M26 联调复核：`test_m24_px4_mavlink_adapter.py` 全绿，保留 4 项修复）。
* **M26（UAV Swarm OS 主控台 + 集群认证激活隔离 + 虚拟遥控与同源地图单机控制）**：`APPROVED`（2026-12-08 独立验收：红线与结构扫描 0 违规，后端+双仿真器+PX4 联调 `48 passed, 1 skipped in 38.84s`，前端 `tsc --noEmit && vite build` 1.83s 通过；待外部 PX4 SITL 与真机实飞验证）。
* **M27（PX4 SSH 零部署直连 + 通用局域网一键发现前后端 + Ubuntu 机载多 Wi-Fi 轮询与自启套件）**：`APPROVED`（2026-12-08 独立验收：后端 `26 passed, 1 skipped` (25.44s)、前端 `tsc --noEmit && vite build` (1.11s)、机载脚本语法及四项红线扫描全绿；`DiscoveredDrone` + `POST /api/fleet/discover` 全解耦，SSH 密码只写不落盘）。

---

## 3. 已锁定架构边界与后续备忘

* **项目定位**：纯工程化实验室无人机任务规划与执行系统（不做实验回放与多算法对比）。
* **职责边界**：无人机底层控制、航点跟踪、避障、多机防撞归执行端自主实现，不耦合进平台微内核。
* **插件自包含原则**：所有新增任务与规划算法均以独立、自包含插件目录落在 `plugins/` 下（内部允许相对导入私有辅助模块），严禁向 `backend/src/ump/` 扩张共享算法库。
* **推进状态**：M1～M22 仿真与控制台全栈基线已稳态封口；汇报演示完成后，进入实验室真机（PX4 / 大疆工业机）适配器对接阶段。

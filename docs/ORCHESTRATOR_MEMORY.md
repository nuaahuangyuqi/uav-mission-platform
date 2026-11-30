# UMP 指挥与审查官持久记忆账本（ORCHESTRATOR MEMORY）

> **维护者**：Antigravity（总指挥 & 独立审查官） | **Codex 只读禁改**  
> **新对话恢复指引**：读取本文件 + `docs/HANDOFF.md` + `git status --short`，即可无损恢复全部推进上下文。

---

## 1. 当前全局状态机（Current State）

* **当前所处阶段**：`M23_WAREHOUSE_SECURITY_PATROL`（80×80m 仓库十机动态安保巡检 + 纯视觉红蓝双色球敌我识别 + 原生伴飞驱离 + 定时软收尾）
* **当前子状态**：`M23_PROMPT_ISSUED`（2026-11-30 已完成需求细化与合理性分析，并下发完整 Codex 实施指令）
* **本次下发核心目标与待查验收重点**：
  1. **PyBullet 仿真与启动器**：新增 `warehouse_security_80x80.json`（140×140m 围栏 / 80×80m 仓库 / 2.0~2.2m 中性色货架与四向大门）、开局一次刷新+过道 2D 寻路移动的红/蓝双色球（默认各 3 个，可由 `launch.yaml` 及 CLI 调节 `friendly_count` / `intruder_count` / `person_seed` / 速度）、多连通域红蓝视觉检测、`security_deterrent` 载荷与原生 `EXPEL_INTRUDER` 伴飞驱离状态机、`warehouse_security_10uav`（10 机 + `camera_hz: 1.5`）预设；
  2. **平台插件层（零内核业务耦合）**：新增 `warehouse_security_patrol`（任务，定时 `evaluate_goal`）、`warehouse_security_monitor`（纯视觉无 ID 动态最近邻关联 + 蓝球静默更新 + 红球去重/区外过滤/触发驱离 + 软收尾与宽限超时触发）、`warehouse_security_planner`（10 机分区循环巡逻 + `EXPEL_INTRUDER` 择优抢占/排队/断点续巡 + 定时软收尾 `RTL→LAND`）；
  3. **前端通用标注（零插件硬编码）**：`CesiumMapEngine` 与 `FlatEnuCanvasEngine` 支持读取 `DiscoveredTarget.attributes` 通用样式字段（`marker_color` / `status_text`）区分蓝球友方、红球在区/驱离中、已驱离留痕，同时支持移动位置实时刷新；
  4. **验收红线与必跑测试**：6 条红线静态零命中、`simulators` 人员移动/红蓝检测/`EXPEL_INTRUDER` 专项单测、`backend` 定时软收尾/蓝球不触发/红球驱离与多机不重复派单专项单测、`launch.py --dry-run` 校验 `warehouse_security_10uav` 预设、前端 `tsc --noEmit` + Vite 构建通过。
* **历史并行项备忘**：
  - `M20_REPLAY_FILE_SAVE_LOAD`、`M21_FIX1`、`M22_SYSTEM_CONFIG` 在 `HANDOFF.md` 均已报 `DONE`（待有空时顺带做一次回归抽检）。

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

---

## 3. 已锁定架构边界与后续备忘

* **项目定位**：纯工程化实验室无人机任务规划与执行系统（不做实验回放与多算法对比）。
* **职责边界**：无人机底层控制、航点跟踪、避障、多机防撞归执行端自主实现，不耦合进平台微内核。
* **插件自包含原则**：所有新增任务与规划算法均以独立、自包含插件目录落在 `plugins/` 下（内部允许相对导入私有辅助模块），严禁向 `backend/src/ump/` 扩张共享算法库。
* **推进状态**：M1～M14 底座闭环已完备；当前进入首批典型任务插件与场景落地，优先实现 M15（40×40m 多障碍视觉搜索 + 吊挂切绳单架次物资投送）。

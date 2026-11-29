# UMP 指挥与审查官持久记忆账本（ORCHESTRATOR MEMORY）

> **维护者**：Antigravity（总指挥 & 独立审查官） | **Codex 只读禁改**  
> **新对话恢复指引**：读取本文件 + `docs/HANDOFF.md` + `git status --short`，即可无损恢复全部推进上下文。

---

## 1. 当前全局状态机（Current State）

* **当前所处阶段**：`M16_COVERAGE_AND_OCCLUSION_FIX`（搜索覆盖网格渲染防闪烁/防破面 + 3D 视野遮挡闭环修复）
* **当前子状态**：`PROMPT_ISSUED`（2026-11-30 已向用户下发 Codex 修复指令；前序 `M16_FLEET_DECOUPLING` Codex 已在 `HANDOFF.md` 标记 `DONE`，待本轮一并回归验收）
* **本次重点待查验收项**：
  1. **前端 Cesium 覆盖渲染防闪烁与防 Z-Fighting**：`CesiumMapEngine.syncCoverage` 弃用逐条 `entities.remove/add` 异步重建，改用同步单 `Primitive`（`asynchronous: false` + `depthMask: false`）原子替换；`scene.ts` 拉开地表各层高程并将 `coverage` 置于 `site-floor`/`grid`/`task` 之上；`addCameraFootprints` 放宽至 `polygon.length >= 3`；
  2. **PyBullet 高密度采样与 3D 视野遮挡**：`camera.py` 加密深度采样（解决远端斑驳漏格）、收紧地面高度容差至 `[-0.10, 0.12]`（剔除墙根误判）、结合 `scene.obstacles` 执行障碍物内点剔除 + 3D 视线遮挡校验 + 遮挡裁剪后的真实可见视野多边形 `footprint`；
  3. **后端/监控器兜底遮挡与净空覆盖率**：`scheduler.py` 将 `map_obstacles` 随任务区写入 `blackboard`；`virtual_target_and_battery/plugin.py` 放宽 `CameraCoverage.footprint` 至 `min_length=3`、对 `ground_points` 做障碍物内点与 3D 视线遮挡兜底过滤、保证 `covered_cells` 严格单调累加，并在 `_coverage_ratios` 中按扣除障碍物后的净空地面面积统计覆盖率；
  4. **验收门禁**：PyBullet 专项测试、后端 M9/M15 及相关回归测试、`frontend` 构建（`npm run build`）全绿，六大红线零违规。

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

---

## 3. 已锁定架构边界与后续备忘

* **项目定位**：纯工程化实验室无人机任务规划与执行系统（不做实验回放与多算法对比）。
* **职责边界**：无人机底层控制、航点跟踪、避障、多机防撞归执行端自主实现，不耦合进平台微内核。
* **插件自包含原则**：所有新增任务与规划算法均以独立、自包含插件目录落在 `plugins/` 下（内部允许相对导入私有辅助模块），严禁向 `backend/src/ump/` 扩张共享算法库。
* **推进状态**：M1～M14 底座闭环已完备；当前进入首批典型任务插件与场景落地，优先实现 M15（40×40m 多障碍视觉搜索 + 吊挂切绳单架次物资投送）。

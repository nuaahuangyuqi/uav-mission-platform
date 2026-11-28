# UMP MVP 跨阶段开发与审查交接文档（HANDOFF）

> **用途说明**：本文件是 Codex（研发执行侧）与审查/指挥 Agent（架构把控侧）的共享状态账本。每个阶段开工前必读、收工前必更，严禁虚报测试结果或遗漏破坏性变更。

---

## 1. 全局里程碑总览（Milestone Status）

| 阶段 | 名称 | 状态 | 核心目标摘要 | 最近验证结果 |
| :--- | :--- | :--- | :--- | :--- |
| **M1** | 微内核数据契约、时钟与图调度引擎 | `PENDING` | `ClockProvider`、5 大 Pydantic 模型、`GeoTransformer`、5 类插件 ABC + `Registry`、双侧 `Validator`、`WorldStore`、`EventBus`、`Recorder`、`Scheduler` 纯内存闭环 | 待开始 |
| **M2** | 独立仿真器 + 适配器与 6 插件闭环 | `PENDING` | 独立进程 `simple_multirotor_sim`（Wire Protocol v1.2）+ 6 个最小验证插件 + 1x/5x 跨进程抢占与断点续扫端到端测试 | 待开始 |
| **M3** | FastAPI 服务端与极简 Web 控制台 | `PENDING` | REST + WS 接口、`@rjsf/core` 动态插件表单、2D 室内/室外视口、一键急停、右键目标注入、新增插件零前端改动验证 | 待开始 |
| **M4** | 通用多旋翼适配器合规测试套件 | `PENDING` | 8 项硬性合规门禁自动化测试 `test_drone_adapter_compliance.py` + 真机接入指南 `plugins/drones/README.md` | 待开始 |

---

## 2. 本阶段交付清单与架构落点（What Changed & Module Map）

* **当前基线（M0 初始化）**：
  * `docs/ENGINEERING_DESIGN.md`：EDD v1.2 工程设计定稿。
  * `docs/MVP_GUIDE.md`：MVP 分阶段实施与验收清单 v1.2。
  * `AGENTS.md`：全局编码准则、6 条解耦红线、Wire Protocol v1.2 细化契约与双视角交接规范。
  * 业务代码与目录骨架尚未创建，待 M1 阶段初始化。

---

## 3. 关键契约与运行入口快照（API & Interface Snapshot）

* **Conda 环境**：`ump`（`/opt/homebrew/Caskroom/miniforge/base/envs/ump`，Python 3.11+）
* **待 M1 沉淀的核心入口**：
  * `ump.core.clock`: `ClockProvider`, `MonotonicClock`, `SimClock`
  * `ump.core.models`: `geo`, `mission`, `world_kb`, `plan_graph`, `event`
  * `ump.interfaces`: `TaskPlugin`, `PlannerPlugin`, `SkillPlugin`, `MonitorPlugin`, `DronePlugin`
  * `ump.core`: `PluginRegistry`, `Validator`, `WorldStore`, `EventBus`, `ExperimentRecorder`, `PlanScheduler`

---

## 4. 解耦与红线合规自检（Redline Compliance Checklist）

- [ ] 红线 1：`backend/`、`plugins/` 与 `simulators/` 零代码互相 `import`
- [ ] 红线 2：`ump/core/` 与 `ump/api/` 零静态 `import` 具体插件实现
- [ ] 红线 3：内核与非适配器插件内部严格使用 `ENU` 坐标（米 / AGL / $[-\pi, \pi]$ 弧度）
- [ ] 红线 4：内核与插件零 `time.time()` 调用，全部走 `ClockProvider`
- [ ] 红线 5：`WorldKB` 快照只读，状态更新统一走强类型 `KBDelta`
- [ ] 红线 6（M3 起适用）：前端插件表单基于 JSON Schema 动态渲染，零插件硬编码
- [ ] 全面使用 Pydantic v2 API，零 v1 废弃方法调用

---

## 5. 实跑测试与客观验收记录（Verification Evidence）

* 暂无（待 M1 完成后填入实际运行的 `pytest` 命令、通过数、耗时与边界覆盖详情）。

---

## 6. 实现决策说明与下一阶段衔接提示（Design Notes & Next-Stage Hooks）

* **给 M1 Codex 的启动提示**：
  1. 先按 `MVP_GUIDE.md` 第 4 节与 `ENGINEERING_DESIGN.md` 第 2.2 节初始化目录结构及 `backend/pyproject.toml`（使用 `setuptools.build_meta`），并以 `pip install --no-build-isolation --no-deps -e backend` 完成本地可编辑安装。
  2. 严格聚焦 **M1 范围**（不要提前编写 M2 的外部仿真器、6 个业务插件或 M3 的 FastAPI 路由与前端），单元测试中使用内存 Mock / Stub 插件覆盖所有异常传播、乐观锁丢弃重算、微步进度回写与双侧校验边界。

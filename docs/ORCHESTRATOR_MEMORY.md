# UMP 指挥与审查官持久记忆账本（ORCHESTRATOR MEMORY）

> **维护者**：Antigravity（总指挥 & 独立审查官） | **Codex 只读禁改**  
> **新对话恢复指引**：读取本文件 + `docs/HANDOFF.md` + `git status --short`，即可无损恢复全部推进上下文。

---

## 1. 当前全局状态机（Current State）

* **当前所处阶段**：`M0_SETUP`（基础设施准备完毕，等待确认 Conda `ump` 环境安装完成）
* **当前子状态**：`AWAITING_ENV_CONFIRMATION` → 下一步动作：验证环境并输出 **阶段 M1 Codex 执行指令**
* **阶段审批进度**：
  * `M1`（微内核契约、时钟与图调度引擎）：`PENDING`
  * `M2`（独立仿真器 + 6 插件跨进程闭环）：`PENDING`
  * `M3`（FastAPI 服务端 + React 动态控制台）：`PENDING`
  * `M4`（通用多旋翼适配器 8 项合规测试套件）：`PENDING`

---

## 2. 用户协作约定与本机环境基线

* **协作与省额度模式**：分阶段推进。Codex 负责编码 + 自行完成本阶段**最小必要测试自验收**（提示词中明确禁止 Codex 过度测试和反复空跑）；Antigravity 只负责**轻量指挥 + 单回合极简抽检**（仅读 `HANDOFF.md` 并用单条命令跑核心 `pytest` 与红线 `grep`，绿灯即放行，不浪费额度通读全量源码）。用户负责手动配环境与运行 `codex`。
* **本机软硬件环境**：
  * 架构：macOS `arm64`（Apple Silicon）
  * Conda：Miniforge `conda 26.3.2`，约定使用独立环境 `ump`（`/opt/homebrew/Caskroom/miniforge/base/envs/ump`，Python 3.11 + `pyproj` / `shapely` / `fastapi` / `uvicorn[standard]` / `pydantic>=2.6` / `httpx` / `websockets` / `pytest` / `pytest-asyncio` / `pytest-timeout` + 离线构建 `setuptools` / `wheel`）
  * 前端环境：已检出 `node v26.3.0` / `npm 11.16.0`（供 M3 阶段使用）
  * Git 状态：已向用户提供 `git init` 与 `ump` 环境创建指令，待执行确认。

---

## 3. 已锁定的跨模块关键防坑决策（审查必查项）

1. **Wire Protocol 路径统一**：强制按 `ENGINEERING_DESIGN.md` 7.2 节带 `{drone_id}` 的完整路径实现（`/drones/{drone_id}/skill/execute|cancel`、`GET /drones/{drone_id}/skills/{cmd_id}`、`POST /drones/{drone_id}/emergency_stop`、`WS /ws/telemetry`），消除 `MVP_GUIDE.md` 中 `/skills/{cmd_id}` 简写歧义。
2. **异步动作与断线对账模型**：HTTP `execute` 幂等非阻塞启动，适配器 `execute_skill()` 内部通过 `WS /ws/telemetry` 监听进度与终态，断线重连或超时主动调 `GET /drones/{drone_id}/skills/{cmd_id}` 终态对账。
3. **沙箱离线构建兼容**：所有 `pyproject.toml` 使用 `setuptools.build_meta`，安装使用 `pip install --no-build-isolation --no-deps -e <path>`。
4. **机群管理接口挂载**：`GET /api/drones` 归入 `ump/api/plugins_api.py`（或 `main.py` 挂载），默认支持自动连接仿真器 `uav_1, uav_2`。

---

## 4. 已完成阶段归档摘要（Approved History）

* **M0（规则与交接体系建立）**：已完成 `AGENTS.md`（Codex 全局宪章）、`GEMINI.md`（指挥官记忆与审查规则）、`docs/HANDOFF.md`（初始交接单）编写。

---

## 5. 当前待办与下一步动作（Next Actions）

1. 用户确认 `git init` 与 Conda `ump` 环境安装完毕（或让我直接运行命令自检 `ump` 环境与 `.git` 状态）。
2. 检查通过后，立即输出 **M1 阶段 Codex 专用 Prompt**，并将本文件状态更新为 `M1_PROMPT_ISSUED`。

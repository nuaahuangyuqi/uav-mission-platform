# `DronePlugin` 开发指南（多旋翼通信与飞控硬件适配器插件）

> **权威接口定义**：`backend/src/ump/interfaces/drone_plugin.py`  
> **参考标准实现**：`plugins/drones/sim_drone_adapter/plugin.py`  
> **强制准入门禁**：`backend/tests/test_drone_adapter_compliance.py`（8 项自动化合规测试）

---

## 1. 插件定位与职责边界

`DronePlugin` 是平台微内核与外部多旋翼（独立仿真器、SITL 飞控仿真、PX4 飞控、大疆 M300/M350 机载电脑）之间的**唯一物理防火墙与坐标系转换网关**。每个 `DronePlugin` 运行时实例对应托管 **1 架具体无人机**（如 `uav_1`）。

### 你应该在这里做什么（In-Scope）
1. **维护单机双向通信链路（`connect` / `disconnect`）**：建立 HTTP/WebSocket/MAVSDK/串口连接，接收遥测并持续写入共享 `WorldStore`，在断开时干净回收一切后台协程与套接字。
2. **收敛一切外部坐标系变换（`GeoTransformer` 边界隔离）**：将飞控的 `WGS-84` 经纬度、`NED` 北东地系或室内动捕 `MocapTransform` 刚体偏置，在适配器内部双向转换为平台统一的**米制右手 `ENU`（`z` 为相对原点离地高度 AGL，`yaw ∈ [-π, π]` 正东为零逆时针为正）**。
3. **执行 5 个必选 L0 原语并履行分布式安全契约**：实现 `execute_skill`（同 `cmd_id` 幂等、实时 `progress_cb` 回调、断流终态对账）、`cancel_skill`（物理刹停确认后才返回 `True`）与 `emergency_stop`（最高优先级覆盖）。

### 严禁越界的红线（Out-of-Scope）
* **【红线 1】严禁导入仿真器模块**：即使是对接仿真器的 `sim_drone_adapter`，也必须是 100% 纯网络客户端（`httpx` + `websockets`），严禁 `import sim_server` 或 `simulators` 下的任何代码。
* **【红线 3】严禁把非 ENU 坐标泄漏给平台**：`get_latest_state()`、`WorldStore.update_telemetry()` 以及 `execute_skill` 返回结果中的坐标，必须已经转换为当前任务 `FrameConfig` 下的米制 `ENU`；下发给飞控前再从 `ENU` 逆变换为外部坐标系。
* **【红线 4】严禁调用 `time.time()`**：心跳时间戳 `last_heartbeat_ts`、指令等待超时、周期对账间隔统一通过注入的 `ClockProvider` 获取，保证倍速仿真与实机 1x 时钟统一（仅底层 socket 连接/HTTP 请求超时使用真实网络秒数）。
* **严禁篡改调度器指令归属**：适配器在调用 `world_store.update_telemetry(state)` 时，只负责上报飞机位姿、电量、状态与能力，`WorldStore` 会自动保留由 `PlanScheduler` 独占维护的 `active_node_id` 与 `active_cmd_id`。

---

## 2. 接口精确契约与平台注入约定

```python
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from pydantic import BaseModel
from ump.core.models import DroneState, FrameConfig

ProgressCallback = Callable[[float], Awaitable[None]]
L0_REQUIRED_SKILLS = ("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")


class DronePlugin(ABC):
    drone_id: str

    @abstractmethod
    def get_config_model(self) -> type[BaseModel]: ...

    @abstractmethod
    async def connect(self, config: BaseModel, frame: FrameConfig) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    def get_capabilities(self) -> tuple[list[str], list[str]]:
        """返回 (原生技能列表, 挂载载荷列表)；原生技能必须包含全部 L0_REQUIRED_SKILLS。"""

    @abstractmethod
    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback
    ) -> dict[str, Any]:
        """异步执行至进入终态后返回结果字典（含 status: SUCCEEDED | FAILED | PREEMPTED 及可选 error）。"""

    @abstractmethod
    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        """同步阻塞语义：确认无人机已物理刹停并进入 HOVERING 或 IDLE 后再返回 True（合规门禁要求 < 500ms）。"""

    @abstractmethod
    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None: ...

    @abstractmethod
    def get_latest_state(self) -> DroneState: ...
```

### 平台遥测与时钟绑定约定（`bind_telemetry`）
为了让 FastAPI 平台（`ump/main.py`）动态实例化适配器并接入全局共享 `WorldStore` 与 `ClockProvider`，所有 `DronePlugin` 实现类应遵守以下构造与绑定约定：
1. 支持无参构造 `__init__(self, *, clock=None, world_store=None)`（供 `PluginRegistry.scan()` 实例化）；
2. 实现方法 `def bind_telemetry(self, *, clock=None, world_store=None) -> None`，保存注入的 `clock` 与 `world_store`，每次收到新遥测帧时调用 `await self._world_store.update_telemetry(state, received_at=now)`；
3. 配置模型建议至少支持 `drone_id: str` 与连接地址字段（如 `base_url`），便于 `POST /api/drones/connect` 统一创建多机实例。

---

## 3. 两种标准接入架构选型（PX4 / 大疆 / 新仿真器）

| 接入模式 | 架构分工 | 适用对象与工程优势 |
| :--- | :--- | :--- |
| **模式 A：跨进程桥接 / 机载代理（强烈推荐）** | 在机载算力盒（如 Manifold / Jetson）或独立本地守护进程运行 C++/Python 代理，内部调用 DJI PSDK / MAVSDK / ROS2，对外暴露标准 **UMP Drone Wire Protocol v1.2**（HTTP + WS）。平台侧直接复用或微调纯网络适配器。 | **大疆 M300/M350 PSDK**、**ROS2 / Gazebo / AirSim 仿真器**、**跨语言 SDK**。将底层 SDK 崩溃风险、C++ 编译依赖与平台微内核 100% 物理隔离。 |
| **模式 B：进程内直连 SDK 插件** | 在 `plugins/drones/<your_adapter>/` 内直接调用异步 Python SDK（若有阻塞调用须放入线程执行器），在插件内部维护最近 200 条 `cmd_id` 终态字典与刹停状态机。 | 轻量纯 Python 异步协议（如异步 MAVLink 封装）且与 Conda `ump` 环境无依赖冲突时。 |

---

## 4. UMP Drone Wire Protocol v1.2 与 L0 安全契约速查

### 4.1 Wire Protocol v1.2 路由规范（模式 A 服务端必须实现）

| 方法与完整路由 | 请求体 / 响应体契约 |
| :--- | :--- |
| `GET /drones` | 返回托管无人机状态列表（含 `drone_id, status, pose, battery_pct, capabilities, payloads`） |
| `POST /drones/{drone_id}/skill/execute` | 请求 `{cmd_id, skill_name, params}`；若 `cmd_id` 已在运行或命中最近 200 条终态缓存，直接幂等返回该记录，严禁重复动作；否则非阻塞启动状态机并返回 `{cmd_id, status, progress, result, error}` |
| `POST /drones/{drone_id}/skill/cancel` | 请求 `{cmd_id}`；**必须将飞机速度清零、切入 `HOVERING`（空中）或 `IDLE`（地面）、将该 `cmd_id` 记为 `PREEMPTED` 后**，同步返回 `200 OK {cancelled: bool, drone_status: "HOVERING" \| "IDLE"}` |
| `GET /drones/{drone_id}/skills/{cmd_id}` | 查询运行中指令或该机最近 200 条终态缓存，返回 `{cmd_id, status, progress, result, error}`（不存在返回 `404`） |
| `POST /drones/{drone_id}/emergency_stop` | 请求 `{mode: "HOVER" \| "RTL"}`；最高优先级立即覆盖当前运行动作 |
| `WS /ws/telemetry` | 按 2–5Hz 推送 `{sim_time, time_scale, drones: [...], skill_events: [...]}`（实机 `time_scale` 固定为 `1.0`） |

### 4.2 五个必选 L0 基础原语语义

| L0 原语 | `params` 规范（平台 ENU） | 强制幂等与安全完成判据 |
| :--- | :--- | :--- |
| `TAKEOFF` | `altitude: float`（m, AGL） | 解锁切自动并起飞；**若已在空中且当前 `z >= altitude - 0.3`，必须直接幂等返回 `SUCCEEDED`**，严禁报错或降高 |
| `GOTO` | `x, y, z`（m, ENU），可选 `yaw, speed` | 飞抵目标点判稳：**水平误差 `< 0.5m`、高度误差 `< 0.3m`**；执行中单调非减回调 `progress_cb(0.0 ~ 1.0)` |
| `HOVER` | 可选 `duration: float`（逻辑秒） | 原地悬停；达到逻辑时长后返回 `SUCCEEDED`；`duration` 为 `None` 时持续悬停直至被取消或接管 |
| `RTL` | 可选 `return_altitude: float`（m, AGL） | 按不低于当前高度与 `return_altitude` 的安全高度返航至起飞点上方并降落归 `IDLE` |
| `LAND` | 无参数 `{}` | 原地垂直降落至地面并上锁归 `IDLE` |

---

## 5. 目录清单示例

```yaml
# plugins/drones/<your_adapter>/plugin.yaml
id: "px4_wire_adapter"
name: "PX4 多旋翼适配器"
version: "1.0.0"
category: "drone"
entry_point: "plugin:Px4WireAdapter"
runtime: "in_process"
supported_modes: ["indoor", "outdoor"]
author: "Lab"
description: "对接 PX4 MAVSDK 桥接服务的标准多旋翼适配器"
```

> **本地连接注意**：在 macOS / 实验室开发机若开启了系统 HTTP 代理，使用 `httpx.AsyncClient` 或 `websockets.connect` 连接局域网机载电脑或本地 `127.0.0.1` 桥接服务时，请显式设置 `trust_env=False` 与 `proxy=None`，防止回环/内网流量被系统代理劫持。

---

## 6. 强制准入门禁：运行 8 项合规测试套件

任何新编写的 `DronePlugin` 在接入平台主干或上真机台架前，必须通过 `backend/tests/test_drone_adapter_compliance.py` 的全部 **8 项自动化门禁**：

```bash
/opt/homebrew/Caskroom/miniforge/base/envs/ump/bin/pytest backend/tests/test_drone_adapter_compliance.py -v
```

### 8 项门禁核查内容与复用方法
1. `test_l0_capabilities`：`get_capabilities()` 完整包含 5 个 `L0_REQUIRED_SKILLS`；
2. `test_connection_is_idempotent_and_releases_resources`：重复 `connect()` / `disconnect()` 幂等，断开后后台任务与连接完全释放；
3. `test_takeoff_at_existing_altitude_returns_immediately`：已在目标高度（`z >= altitude - 0.3`）再次 `TAKEOFF` 直接幂等返回 `SUCCEEDED`；
4. `test_duplicate_cmd_id_reuses_terminal_without_moving`：相同 `cmd_id` 重复下发命中缓存返回一致记录，不触发二次运动；
5. `test_goto_reports_live_progress_and_reaches_target`：`GOTO` 期间实时回调进度，终点水平误差 `< 0.5m`、垂直误差 `< 0.3m`；
6. `test_cancel_returns_after_braking_within_500_ms`：`cancel_skill()` 返回 `True` 时飞机已确实进入 `HOVERING/IDLE` 刹停态，且墙钟耗时 `< 500ms`；
7. `test_lost_telemetry_recovers_terminal_with_command_get`：模拟 WS 遥测断流期间动作完成，适配器通过 `GET /drones/{id}/skills/{cmd_id}` 对账恢复返回，无永久挂死；
8. `test_emergency_hover_discards_stale_receipt_during_next_run`：`emergency_stop("HOVER")` 立即覆盖当前飞行，且滞后的旧 `cmd_id` 回执绝不污染新任务指令归属。

**接入自有适配器测试**：只需替换测试文件中的 `target` fixture，返回组装了你的 `DronePlugin` 实例、配置、时钟、`WorldStore` 及执行端观测探针的 `ComplianceTarget`（严禁在 fixture 中伪造合成成功回执），8 项测试全绿即代表达到 UMP 真机准入标准。

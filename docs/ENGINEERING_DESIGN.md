# 实验室通用无人机宏观任务规划平台 — 开发级工程设计文档（EDD）

> **文档版本：** v1.2（零歧义定稿版）  
> **适用范围：** 无人机宏观任务规划与调度微内核（UAV Mission Platform, UMP）  
> **V1 运行模式：** 独立仿真器 + 通用多旋翼适配器（零硬件强依赖，预留 PX4 / 大疆 / 任意多旋翼标准接入规范）  
> **核心技术栈：** Python 3.11+ / FastAPI / `asyncio` / Pydantic v2 / React + TypeScript  
> **配套文档：** [MVP 开发实施指南](./MVP_GUIDE.md)

---

## 目录

1. [系统定位与边界约束](#1-系统定位与边界约束)
2. [系统总体架构与仓库目录结构](#2-系统总体架构与仓库目录结构)
3. [统一坐标系、单位与时钟基准规范](#3-统一坐标系单位与时钟基准规范)
4. [核心数据模型设计（Pydantic v2 契约）](#4-核心数据模型设计pydantic-v2-契约)
5. [五类标准化插件模式与接入契约](#5-五类标准化插件模式与接入契约)
6. [微内核核心引擎、并发与异常传播机制](#6-微内核核心引擎并发与异常传播机制)
7. [通用多旋翼接入规范与独立仿真器解耦协议](#7-通用多旋翼接入规范与独立仿真器解耦协议)
8. [前后端通信接口规范（REST + WebSocket）](#8-前后端通信接口规范rest--websocket)
9. [双侧安全校验、异常处理与科研复现规范](#9-双侧安全校验异常处理与科研复现规范)

---

## 1. 系统定位与边界约束

本平台面向科研实验室，定位为**全场景、完全解耦、插件驱动的通用多旋翼宏观任务规划与调度微内核（UMP）**。

* **核心闭环：** 选择/配置任务 → 选择规划算法与机群 → 输入侧静态预检 → 初始规划与输出侧二次校验 → 下发宏观技能动作 → 监控执行态势与感知事件 → 触发局部/全局重调度与精确抢占 → 归档实验数据。
* **覆盖的典型任务范式：** 通过抽象正交空间实体（点、廊道、区域、补给站、动态目标）、跨机依赖与循环图结构，原生支撑离散多点巡检、区域覆盖测绘、线性廊道巡检、物流取送投递、持续监控轮换、动态搜索-确认-处置、异构多机强依赖协作以及空中中继/数据收集等 8 大宏观任务场景。
* **严格能力边界（V1 红线）：**
  * **只管宏观，不碰底层：** 平台仅分发可抢占的宏观动作，不涉及高频底层姿态/速度闭环控制（50Hz+）及实时局部避障；飞行稳定与基础避障完全由下层多旋翼飞控或仿真器兜底。
  * **内核零业务/零硬件耦合：** 平台内核不含任何特定行业任务逻辑、规划算法实现、仿真物理引擎或具体机型 SDK 依赖；所有扩展均通过预设的 **5 类标准插件契约** 接入。
  * **仿真器与适配器彻底解耦：** 仿真器作为**独立进程/服务**运行在平台之外，平台内部仅保留轻量级的**仿真器适配器（`SimDroneAdapter`）**，通过标准网络协议（UMP Drone Wire Protocol v1.2）通信，与未来接入真机的通信形态完全一致。
  * **通用多旋翼抽象：** V1 不内置 PX4 或大疆驱动，而是定义一套**通用多旋翼接入接口、L0 必选原语幂等语义与合规测试套件**。未来任何多旋翼只要按规范开发对应的 `DronePlugin` 适配器，即可零侵入接入平台。

---

## 2. 系统总体架构与仓库目录结构

系统采用 **Python 3.11+（FastAPI + `asyncio` + Pydantic v2）微内核 + React/TypeScript Web 控制台 + 独立仿真服务** 架构，零 ROS 强制依赖。

### 2.1 四层解耦架构

| 架构层级 | 核心模块 | 职责边界 |
| :--- | :--- | :--- |
| **L1. 交互与可视化层** | Web GCS（React + TS + `@rjsf/core` + 2D 视口） | 读取各插件 JSON Schema 自动生成参数表单；支持室外地图底图与室内米制网格切换；实时监控机群、执行图状态、执行急停与人工事件注入 |
| **L2. 通用任务微内核层** | ClockProvider、Registry & Dual-Validator、WorldKB、PlanGraph Scheduler、EventBus & Recorder | 管理抽象时钟、插件发现与输入/输出双侧安全校验、维护强类型世界知识库、驱动任务图调度与精确抢占、处理事件防抖与实验归档 |
| **L3. 五类标准化插件层** | `Task` / `Planner` / `Skill` / `Monitor` / `DroneAdapter` | 遵循统一 `plugin.yaml` 与 Python 抽象基类契约，完全隔离业务、算法、技能展开、感知触发与多旋翼通信适配 |
| **L4. 外部独立执行实体层** | **V1：** 独立多旋翼仿真器（`simple_multirotor_sim`）<br>**未来扩展：** PX4、大疆 PSDK Agent、ArduPilot 或自研多旋翼 | 作为独立进程或物理硬件运行，通过网络/链路与 L3 对应的 `DronePlugin` 适配器通信，负责执行宏观技能、上报遥测并兜底底层自稳 |

### 2.2 Monorepo 目录结构规范

```text
uav-mission-platform/
├── docs/
│   ├── ENGINEERING_DESIGN.md            # 本工程设计文档 (v1.2)
│   └── MVP_GUIDE.md                     # MVP 开发实施指南 (v1.2)
├── backend/                             # 平台微内核（完全不含仿真引擎与硬件 SDK）
│   ├── pyproject.toml
│   ├── tests/                           # 单元测试、通用适配器合规测试与端到端闭环测试
│   └── src/ump/
│       ├── main.py                      # FastAPI 入口与生命周期管理
│       ├── core/
│       │   ├── clock.py                 # 统一抽象时钟 ClockProvider (壁钟 / 仿真倍速时钟)
│       │   ├── models/                  # 核心 Pydantic 数据模型（单一契约源）
│       │   │   ├── __init__.py
│       │   │   ├── geo.py               # ENU / WGS-84 / Mocap 坐标模型与转换器
│       │   │   ├── mission.py           # MissionIR 标准任务中间表示
│       │   │   ├── world_kb.py          # WorldKB 与强类型 KBDelta 模型
│       │   │   ├── plan_graph.py        # PlanGraph 与 GraphPatch 执行图模型
│       │   │   └── event.py             # 标准监控与系统事件模型
│       │   ├── registry.py              # 插件自动发现、plugin.yaml 解析、能力协商
│       │   ├── validator.py             # 输入侧静态三检 + 输出侧 PlanGraph/Patch 二次校验
│       │   ├── world_store.py           # 协程安全的 WorldKB 存储、KBDelta 合并与快照
│       │   ├── event_bus.py             # 异步 Pub/Sub 事件总线与防抖策略
│       │   ├── scheduler.py             # PlanGraph 调度器、微步降级、乐观锁与抢占引擎
│       │   └── recorder.py              # 实验全量快照与 JSONL/CSV 日志录制
│       ├── interfaces/                  # 五类插件抽象基类（ABC）
│       │   ├── __init__.py
│       │   ├── task_plugin.py
│       │   ├── planner_plugin.py
│       │   ├── skill_plugin.py
│       │   ├── monitor_plugin.py
│       │   └── drone_plugin.py          # 通用多旋翼适配器统一抽象接口
│       └── api/                         # Web 控制台 REST 与 WebSocket 路由
│           ├── plugins_api.py
│           ├── missions_api.py
│           ├── events_api.py
│           └── ws_stream.py
├── plugins/                             # 所有插件独立子目录（按类别归档，即插即用）
│   ├── tasks/                           # 示例：search_and_inspect/
│   ├── planners/                        # 示例：greedy_event_planner/
│   ├── skills/                          # 示例：patrol_area/, inspect_point/
│   ├── monitors/                        # 示例：virtual_target_and_battery/
│   └── drones/
│       └── sim_drone_adapter/           # V1 仅含仿真器纯通信适配器
├── simulators/                          # 完全独立的外部仿真器（禁止与 backend 互相 import）
│   └── simple_multirotor_sim/
│       ├── pyproject.toml
│       └── src/sim_server/              # 独立进程：运动学步进、倍速时钟、HTTP/WS 协议
├── frontend/                            # React + TypeScript + Vite Web 控制台
└── experiments/                         # 自动生成的实验快照与离线评测日志目录
```

---

## 3. 统一坐标系、单位与时钟基准规范

### 3.1 内核坐标与严格单位约定

* **内部统一坐标系：** 局部右手笛卡尔坐标系 **`ENU`**（`x`: 东/East，`y`: 北/North，`z`: 上/Up）。
* **严格单位与范围：**
  * 位置与距离：米（`m`），所有浮点数禁止 `NaN` 或 `Inf`。
  * 高度基准：`PointENU.z` 严格表示**相对场地原点地面的高度（AGL / Relative Altitude）**，严禁在内核中混用海拔高（AMSL）或椭球高。
  * 偏航角 `yaw`：弧度（`rad`），范围归一化至 $[-\pi, \pi]$，正东为 $0$，逆时针为正。
  * 速度：米每秒（`m/s`），必须大于 $0$。
  * 电量：百分比 `0.0 ~ 100.0`。
* **禁止跨层污染：** `MissionIR`、`WorldKB`、`PlannerPlugin`、`SkillPlugin`、`MonitorPlugin` 中严禁出现经纬度或 NED 坐标，所有坐标转换收敛在 `GeoTransformer` 及 `DronePlugin` 适配器内部。

### 3.2 室内外双模式映射策略

| 场地模式 | `FrameConfig` 配置 | `DronePlugin` 适配器映射规则 | 前端 2D 视口表现 |
| :--- | :--- | :--- | :--- |
| **室外模式 (`outdoor`)** | 指定 `GeoOrigin(lat, lon, alt_amsl)` | 通过 `GeoTransformer` 完成 `ENU ↔ WGS-84(LLA)` 双向转换；若下层飞控使用 NED，则在适配器内完成 `ENU ↔ NED` 转换 | 加载底图（MapLibre GL / Leaflet），界面标绘的经纬度在提交时立即转为局部 `ENU` |
| **室内模式 (`indoor`)** | `GeoOrigin = None`，配置动捕刚体偏置 `MocapTransform` | 动捕/UWB/仿真局部坐标经刚体校正直接映射至内核 `ENU` | 切换为无底图米制 2D 网格（单位：米），原点与场地原点对齐 |

### 3.3 统一抽象时钟规范（`ClockProvider`）

为同时支持**真实物理时间（1x）**与**独立仿真器倍速测试（如 5x / 10x 批量算法对比）**，内核中所有时间相关逻辑（`WorldKB.elapsed_sec`、心跳超时 `3.0s`、事件防抖冷却 `1.0s`、动作超时判据）**严禁直接调用 `time.time()`**，必须统一通过 `ClockProvider` 获取当前逻辑时间：

```python
from abc import ABC, abstractmethod
import time


class ClockProvider(ABC):
    @abstractmethod
    def now(self) -> float:
        """返回当前逻辑时间戳（秒）"""

    @abstractmethod
    def time_scale(self) -> float:
        """返回当前时间倍率（实机为 1.0，仿真可为 1.0 / 5.0 / 10.0）"""


class MonotonicClock(ClockProvider):
    """实机与 1x 仿真默认时钟"""

    def now(self) -> float:
        return time.monotonic()

    def time_scale(self) -> float:
        return 1.0


class SimClock(ClockProvider):
    """倍速仿真时钟：消费独立仿真器通过 WebSocket 推送的 sim_time"""

    def __init__(self, scale: float = 1.0) -> None:
        self._sim_time: float = 0.0
        self._scale: float = scale

    def update(self, sim_time: float, scale: float = 1.0) -> None:
        if sim_time >= self._sim_time:
            self._sim_time = sim_time
        self._scale = scale

    def now(self) -> float:
        return self._sim_time

    def time_scale(self) -> float:
        return self._scale
```

---

## 4. 核心数据模型设计（Pydantic v2 契约）

### 4.1 统一坐标与空间配置（`geo.py`）

```python
import math
from typing import Literal, Optional
from pydantic import BaseModel, Field, field_validator


class PointENU(BaseModel):
    x: float
    y: float
    z: float
    yaw: Optional[float] = None  # rad, [-pi, pi], East=0, CCW positive

    @field_validator("x", "y", "z")
    @classmethod
    def check_finite(cls, v: float) -> float:
        if not math.isfinite(v):
            raise ValueError("坐标值必须为有限浮点数，禁止 NaN/Inf")
        return v

    @field_validator("yaw")
    @classmethod
    def check_yaw(cls, v: Optional[float]) -> Optional[float]:
        if v is not None:
            if not math.isfinite(v):
                raise ValueError("yaw 必须为有限浮点数")
            # 自动归一化至 [-pi, pi]
            v = math.atan2(math.sin(v), math.cos(v))
        return v


class GeoOrigin(BaseModel):
    lat: float
    lon: float
    alt_amsl: float = 0.0


class MocapTransform(BaseModel):
    offset_x: float = 0.0
    offset_y: float = 0.0
    offset_z: float = 0.0
    yaw_offset: float = 0.0


class FrameConfig(BaseModel):
    mode: Literal["indoor", "outdoor"] = "indoor"
    geo_origin: Optional[GeoOrigin] = None
    mocap_transform: Optional[MocapTransform] = None
    geofence_polygon: list[tuple[float, float]] = Field(default_factory=list)
    min_alt: float = 0.5
    max_alt: float = 50.0
```

### 4.2 标准任务中间表示（`mission.py`）

```python
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
from .geo import FrameConfig, PointENU


class SpatialTaskItem(BaseModel):
    item_id: str
    kind: Literal["point", "corridor", "area", "depot", "dynamic_target"]
    geometry: list[PointENU]
    priority: int = Field(default=1, ge=1, le=10)
    required_payloads: list[str] = Field(default_factory=list)
    time_window: Optional[tuple[float, float]] = None
    dependencies: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class MissionIR(BaseModel):
    mission_id: str
    task_plugin_id: str
    frame: FrameConfig
    items: list[SpatialTaskItem]
    assigned_drone_ids: list[str]
    is_continuous: bool = False
    objective_weights: dict[str, float] = Field(
        default_factory=lambda: {"makespan": 1.0, "energy": 0.2}
    )
    custom_params: dict[str, Any] = Field(default_factory=dict)
```

### 4.3 统一世界知识库与强类型增量更新（`world_kb.py`）

为防止多 `MonitorPlugin` 并发写入时相互覆盖或破坏类型，禁止返回无类型 `dict`，统一使用强类型 `KBDelta` 由 `WorldStore` 原子合并：

```python
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field
from .geo import PointENU


class DroneState(BaseModel):
    drone_id: str
    adapter_type: str  # 开放字符串，如 "sim_adapter" / "px4" / "dji_psdk" / "custom_quad"
    status: Literal["OFFLINE", "IDLE", "EXECUTING", "HOVERING", "RTL", "FAULT", "MANUAL"]
    pose: PointENU
    battery_pct: float = Field(ge=0.0, le=100.0)
    remaining_payload_kg: float = 0.0
    capabilities: list[str] = Field(default_factory=list)
    payloads: list[str] = Field(default_factory=list)
    active_node_id: Optional[str] = None
    active_cmd_id: Optional[str] = None
    last_heartbeat_ts: float


class DiscoveredTarget(BaseModel):
    target_id: str
    label: str
    pose: PointENU
    confidence: float = Field(ge=0.0, le=1.0)
    discovered_by: str
    confirmed: bool = False
    timestamp: float
    attributes: dict[str, Any] = Field(default_factory=dict)


class PartialProgress(BaseModel):
    """记录被中途抢占的复合技能（如区域扫描）已完成的子进度，避免重规划从头扫描"""

    item_id: str
    completed_steps: int
    total_steps: int
    completed_waypoints: list[PointENU] = Field(default_factory=list)


class WorldKB(BaseModel):
    timestamp: float
    elapsed_sec: float
    drones: dict[str, DroneState] = Field(default_factory=dict)
    completed_items: set[str] = Field(default_factory=set)
    area_coverage_ratio: dict[str, float] = Field(default_factory=dict)
    area_last_visited_ts: dict[str, float] = Field(default_factory=dict)
    partial_progress: dict[str, PartialProgress] = Field(default_factory=dict)
    targets: dict[str, DiscoveredTarget] = Field(default_factory=dict)
    dynamic_nfz: list[list[tuple[float, float]]] = Field(default_factory=list)
    blackboard: dict[str, Any] = Field(default_factory=dict)


class KBDelta(BaseModel):
    """强类型 WorldKB 增量更新包，由 WorldStore 按字段原子合并"""

    upsert_targets: list[DiscoveredTarget] = Field(default_factory=list)
    mark_items_completed: list[str] = Field(default_factory=list)
    update_coverage: dict[str, float] = Field(default_factory=dict)
    update_last_visited: dict[str, float] = Field(default_factory=dict)
    upsert_partial_progress: dict[str, PartialProgress] = Field(default_factory=dict)
    add_dynamic_nfz: list[list[tuple[float, float]]] = Field(default_factory=list)
    blackboard_patch: dict[str, Any] = Field(default_factory=dict)
```

### 4.4 任务执行图与局部补丁（`plan_graph.py`）

```python
from typing import Any, Literal, Optional
from pydantic import BaseModel, Field

NodeStatus = Literal["PENDING", "READY", "RUNNING", "SUCCEEDED", "FAILED", "PREEMPTED", "SKIPPED"]


class PlanNode(BaseModel):
    node_id: str
    drone_id: Optional[str] = None  # SYNC_BARRIER 节点为 None
    node_type: Literal["SKILL", "SYNC_BARRIER"] = "SKILL"
    skill_name: Optional[str] = None
    skill_params: dict[str, Any] = Field(default_factory=dict)
    item_id: Optional[str] = None  # 关联的 MissionIR 子任务 ID（用于进度回写）
    depends_on: list[str] = Field(default_factory=list)
    loop_target_node_id: Optional[str] = None
    status: NodeStatus = "PENDING"
    progress: float = 0.0  # 0.0 ~ 1.0


class PlanGraph(BaseModel):
    plan_id: str
    version: int = 1
    nodes: dict[str, PlanNode] = Field(default_factory=dict)


class GraphPatch(BaseModel):
    """重规划增量补丁，携带 base_version 实现乐观锁并发控制"""

    base_version: int
    cancel_drone_ids: list[str] = Field(default_factory=list)
    remove_node_ids: list[str] = Field(default_factory=list)
    upsert_nodes: list[PlanNode] = Field(default_factory=list)
```

### 4.5 标准事件模型（`event.py`）

```python
from typing import Any, Literal
from pydantic import BaseModel, Field

EventType = Literal[
    "TARGET_DETECTED",
    "TARGET_CONFIRMED",
    "NEW_TASK_ITEM",
    "LOW_BATTERY",
    "DRONE_OFFLINE",
    "MANUAL_TAKEOVER",
    "NODE_SUCCEEDED",
    "NODE_FAILED",
    "OPERATOR_INJECT",
    "EMERGENCY_STOP",
]


class SystemEvent(BaseModel):
    event_id: str
    event_type: EventType
    source: str
    timestamp: float
    severity: Literal["INFO", "WARN", "CRITICAL"] = "INFO"
    trigger_replan: bool = False
    payload: dict[str, Any] = Field(default_factory=dict)
```

---

## 5. 五类标准化插件模式与接入契约

### 5.1 统一插件元数据清单（`plugin.yaml`）

```yaml
id: "sim_drone_adapter"
name: "独立仿真器多旋翼适配器"
version: "1.2.0"
category: "drone"                         # task | planner | skill | monitor | drone
entry_point: "plugin:SimDroneAdapter"
runtime: "in_process"
supported_modes: ["indoor", "outdoor"]
author: "lab_member"
description: "通过 UMP Drone Wire Protocol v1.2 连接外部独立仿真服务的通用适配器"
```

### 5.2 五类抽象基类契约（`backend/src/ump/interfaces/`）

#### 1. `TaskPlugin`（`task_plugin.py`）
```python
from abc import ABC, abstractmethod
from typing import Any, Type
from pydantic import BaseModel
from ump.core.models.geo import FrameConfig
from ump.core.models.mission import MissionIR
from ump.core.models.world_kb import WorldKB


class TaskPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> Type[BaseModel]: ...

    @abstractmethod
    def compile_mission(
        self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]
    ) -> MissionIR: ...

    @abstractmethod
    def evaluate_goal(
        self, mission: MissionIR, kb: WorldKB
    ) -> tuple[bool, float, dict[str, Any]]: ...
```

#### 2. `PlannerPlugin`（`planner_plugin.py`）
```python
from abc import ABC, abstractmethod
from typing import Optional, Type
from pydantic import BaseModel
from ump.core.models.event import SystemEvent
from ump.core.models.mission import MissionIR
from ump.core.models.plan_graph import GraphPatch, PlanGraph
from ump.core.models.world_kb import WorldKB


class PlannerPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> Type[BaseModel]: ...

    @abstractmethod
    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph: ...

    @abstractmethod
    def replan(
        self,
        mission: MissionIR,
        kb: WorldKB,
        event: SystemEvent,
        active_graph: PlanGraph,
        config: BaseModel,
    ) -> Optional[GraphPatch]: ...
```

#### 3. `SkillPlugin`（`skill_plugin.py`）
```python
from abc import ABC, abstractmethod
from typing import Any, Optional, Type
from pydantic import BaseModel
from ump.core.models.world_kb import DroneState, KBDelta, PartialProgress


class SkillPlugin(ABC):
    skill_name: str

    @abstractmethod
    def get_param_model(self) -> Type[BaseModel]: ...

    def can_native_execute(self, drone_caps: list[str]) -> bool:
        return self.skill_name in drone_caps

    @abstractmethod
    def compile_fallback(
        self,
        params: dict[str, Any],
        drone_state: DroneState,
        resume_from: Optional[PartialProgress] = None,
    ) -> list[dict[str, Any]]:
        """展开为 L0 基础原语微步序列；若传入 resume_from 则跳过已完成子航段"""

    def build_progress_delta(
        self, item_id: Optional[str], completed_steps: int, total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> Optional[KBDelta]:
        """每个微步完成或被中途抢占时，生成强类型 KBDelta 回写已完成覆盖进度"""
        return None
```

#### 4. `MonitorPlugin`（`monitor_plugin.py`）
```python
from abc import ABC, abstractmethod
from typing import Any, Optional, Type
from pydantic import BaseModel
from ump.core.models.event import SystemEvent
from ump.core.models.world_kb import KBDelta, WorldKB


class MonitorPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> Type[BaseModel]: ...

    @abstractmethod
    async def on_world_tick(
        self, kb: WorldKB, config: BaseModel
    ) -> tuple[Optional[KBDelta], list[SystemEvent]]:
        """返回强类型 (KBDelta, 事件列表)，严禁直接修改传入的只读 WorldKB 快照"""

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel
    ) -> tuple[Optional[KBDelta], list[SystemEvent]]:
        return None, []
```

#### 5. `DronePlugin`（`drone_plugin.py` — 通用多旋翼适配器契约）
```python
from abc import ABC, abstractmethod
from collections.abc import Awaitable, Callable
from typing import Any, Literal, Type
from pydantic import BaseModel
from ump.core.models.geo import FrameConfig
from ump.core.models.world_kb import DroneState

ProgressCallback = Callable[[float], Awaitable[None]]


class DronePlugin(ABC):
    drone_id: str

    @abstractmethod
    def get_config_model(self) -> Type[BaseModel]: ...

    @abstractmethod
    async def connect(self, config: BaseModel, frame: FrameConfig) -> None: ...

    @abstractmethod
    async def disconnect(self) -> None: ...

    @abstractmethod
    def get_capabilities(self) -> tuple[list[str], list[str]]:
        """返回 (原生技能列表, 挂载载荷列表)；必须包含全部 L0 必选原语"""

    @abstractmethod
    async def execute_skill(
        self,
        cmd_id: str,
        skill_name: str,
        params: dict[str, Any],
        progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        """异步执行宏观技能；cmd_id 由微内核生成，同 cmd_id 重复下发必须幂等"""

    @abstractmethod
    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        """同步阻塞语义：必须等待无人机物理刹停并进入 HOVERING/IDLE 可接管态后再返回 True"""

    @abstractmethod
    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None: ...

    @abstractmethod
    def get_latest_state(self) -> DroneState: ...
```

---

## 6. 微内核核心引擎、并发与异常传播机制

### 6.1 任务全生命周期状态机
`IDLE` → `PRECHECK` → `PLANNING` → `EXECUTING` ↔ `REPLANNING` → `COMPLETED / ABORTED`。

### 6.2 `PlanGraph` 调度、异常传播与乐观锁规则

1. **同机严格全序约束（反并发死锁）：** `Validator` 在校验 `PlanGraph` 时，强制要求分配给同一 `drone_id` 的所有 `SKILL` 节点必须通过 `depends_on` 形成**严格全序链**（同一时刻一架无人机最多只有 1 个 `READY` 节点）；若算法输出同机无依赖并行节点，直接判为非法图拒绝执行。
2. **上游异常传播规则：**
   * 若节点 A 状态变为 `FAILED`，调度器自动将所有直接或间接依赖 A 且尚未执行的下游节点标记为 `SKIPPED`（防止 `SYNC_BARRIER` 或跨机节点永久死锁），同时向 `EventBus` 发射 `NODE_FAILED`（`trigger_replan=True`）由 `PlannerPlugin` 决定如何补救或重分配。
   * 若节点 A 因 `GraphPatch` 变为 `PREEMPTED`，其下游节点必须由该 `GraphPatch` 的 `remove_node_ids` 或 `upsert_nodes` 显式接管；若补丁遗漏，调度器自动将其下游未执行节点置为 `SKIPPED` 并记录告警日志。
3. **`GraphPatch` 乐观锁并发控制：**
   * `replan()` 在后台线程异步求解期间，主循环继续推进未受影响无人机的状态。
   * 当 `GraphPatch` 返回时，调度器严格比对 `patch.base_version == active_graph.version`。若版本已变更，**直接丢弃该过期补丁**，基于最新 `WorldKB` 与 `PlanGraph` 重新触发一次 `replan()`（单次事件最多重试 2 次，超过则告警并保持当前安全态）。
4. **`SkillPlugin` 隐式微步展开与中途进度留存：**
   * 降级编译出的 L0 原语序列作为调度器内部**隐式微步队列**执行，对外 `PlanGraph` 仍表现为单一 `PlanNode`，其 `progress = completed_steps / total_steps`。
   * 每完成一个微步，或当该节点被 `cancel_skill()` 中途抢占时，调度器立即调用 `skill.build_progress_delta()` 将已完成航段与覆盖比例写入 `WorldKB.partial_progress`，确保重规划算法可从断点续飞而非从头扫描。
5. **`cmd_id` 唯一生成与竞态防线：** `cmd_id` 唯一由微内核调度器单调递增生成（如 `f"{run_id}_{seq:06d}"`）。调度器处理任何回调或终态回报前必须校验 `cmd_id == drone.active_cmd_id`，过期回执一律静默丢弃。

---

## 7. 通用多旋翼接入规范与独立仿真器解耦协议

### 7.1 通用多旋翼 L0 必选原语与幂等契约

任何多旋翼适配器必须实现以下 **5 个 L0 必选基础原语**，并严格遵守幂等与安全语义：

| L0 原语 | 参数规范 | 必须遵守的幂等与安全语义 |
| :--- | :--- | :--- |
| `TAKEOFF` | `altitude: float` (m, AGL) | 适配器内部封装“解锁 + 切自动模式 + 起飞”；**若飞机已在空中且当前 `z >= altitude - 0.3`，必须幂等直接返回 `SUCCEEDED`**，禁止报错 |
| `GOTO` | `x, y, z` (m, ENU), `yaw?`, `speed?` | 飞往目标点并到达判稳（默认水平误差 `< 0.5m`、高度误差 `< 0.3m`） |
| `HOVER` | `duration?: float` (s) | 原地悬停；`duration` 为空时持续悬停直至被新指令抢占 |
| `RTL` | `return_altitude?: float` | 安全返航至起飞点并降落 |
| `LAND` | 无 | 原地垂直降落并上锁 |

### 7.2 外部多旋翼通信协议（UMP Drone Wire Protocol v1.2）

独立仿真器（`simulators/simple_multirotor_sim`）以及未来的真机机载代理服务，均通过此极简协议与平台内的 `DronePlugin` 适配器解耦通信：

```text
┌─────────────────────────────────────┐    UMP Drone Wire Protocol v1.2     ┌────────────────────────────────────────┐
│   平台微内核 (backend / UMP Core)    │  ───────────────────────────────►  │  独立多旋翼仿真器 (standalone process)  │
│  ┌───────────────────────────────┐  │   POST /drones/{id}/skill/execute   │  simulators/simple_multirotor_sim      │
│  │ plugins/drones/               │  │   POST /drones/{id}/skill/cancel    │  • 独立运动学步进循环 (20Hz)            │
│  │   sim_drone_adapter           │  │   GET  /drones/{id}/skills/{cmd_id} │  • 支持 1x / 5x / 10x 倍速仿真时钟      │
│  │ (纯通信适配器，零仿真物理代码) │  │  ◄───────────────────────────────  │  • cmd_id 幂等去重与终态持久化缓存       │
│  └───────────────────────────────┘  │   WS   /ws/telemetry (2~5Hz 推送)    └────────────────────────────────────────┘
└─────────────────────────────────────┘
```

#### 必须遵守的 4 条分布式通信硬契约
1. **指令幂等（`POST /drones/{id}/skill/execute`）：** 请求体含 `{ "cmd_id", "skill_name", "params" }`。若外部服务已收到相同 `cmd_id`，必须幂等返回当前执行态，严禁重复执行。
2. **同步刹停取消（`POST /drones/{id}/skill/cancel`）：** 请求体含 `{ "cmd_id" }`。外部服务必须**真正中止运动并等待无人机进入 `HOVERING` 或 `IDLE` 可安全接管态后**再返回 `200 OK { "cancelled": true, "drone_status": "HOVERING" }`，严禁“收到即返回”。
3. **WS 丢包终态对账（`GET /drones/{id}/skills/{cmd_id}`）：** 外部服务在内存中持久化最近 200 条 `cmd_id` 的最终状态（`RUNNING / SUCCEEDED / FAILED / PREEMPTED`）。`WS /ws/telemetry` 除推送遥测与 `sim_time` 外也推送终态事件；当 WebSocket 断线重连或指令超时时，适配器自动调用 `GET /skills/{cmd_id}` 对账，彻底杜绝丢包导致的调度器永久卡死。
4. **全局急停（`POST /drones/{id}/emergency_stop`）：** 请求体 `{ "mode": "HOVER" | "RTL" }`，拥有最高优先级，立即覆盖当前任何运行中指令。

---

## 8. 前后端通信接口规范（REST + WebSocket）

### 8.1 控制面 REST API

| 方法与路径 | 功能说明 | 核心请求 / 响应载荷 |
| :--- | :--- | :--- |
| `GET /api/plugins` | 获取已注册的 5 类插件清单 | 返回按类别分组的元数据及各插件 `config_json_schema` |
| `GET /api/drones` | 获取已连接无人机及状态 | 返回 `list[DroneState]`（含实时位置、电量与能力标签） |
| `POST /api/missions/validate` | 启动前输入侧静态三检 | 返回是否通过、越界点列表、原生/降级技能映射表 |
| `POST /api/missions/start` | 启动新任务运行实例 | 返回 `{ "run_id": "..." }` |
| `POST /api/missions/{run_id}/stop` | 全局一键急停 | 入参：`{ "mode": "HOVER" \| "RTL" }` |
| `POST /api/missions/{run_id}/inject_event` | 人工注入测试事件 | 入参：`SystemEvent`（如地图右键“模拟发现目标”） |

### 8.2 实时观测 WebSocket（`WS /ws/missions/{run_id}`）

服务端按 2–5Hz 推送统一 JSON 帧：`{ "type": "world_snapshot | plan_graph | event | log", "timestamp": 12.34, "data": {} }`。

---

## 9. 双侧安全校验、异常处理与科研复现规范

### 9.1 输入与输出双侧安全校验（`Validator`）

* **输入侧静态三检（启动前）：** ① `MissionIR` 所有空间实体位于 `geofence_polygon` 与 `[min_alt, max_alt]` 内；② 机群载荷与能力（含降级能力）满足需求；③ 参与无人机均处于 `IDLE` 且电量 `>= 25%`。
* **输出侧二次校验（`plan()` 与 `replan()` 返回后、下发执行前）：**
  1. 校验所有节点参数无 `NaN/Inf`，且所有航点坐标（含 `SkillPlugin` 降级展开后的子航点）严格位于电子围栏与安全高度内；
  2. 校验图中无环路死锁（除显式 `loop_target_node_id` 外），且同一 `drone_id` 下所有节点满足严格全序依赖；
  3. 若输出侧校验不通过，**拒绝应用该图/补丁**，维持在空机群悬停并在前端高亮具体违规节点与原因。

### 9.2 运行时异常兜底与科研复现

* **心跳超时与断链：** 任意适配器超过 `3.0s`（按 `ClockProvider` 逻辑时间计算）无遥测心跳，自动置为 `OFFLINE` 并发射 `DRONE_OFFLINE` 触发重调度。
* **算法异常隔离：** `plan()` / `replan()` 抛异常或超时（默认 `5.0s`）时，内核捕获异常不崩溃，在空机群切入 `HOVER` 并前端弹窗报错。
* **实验全量归档：** 每次运行自动在 `experiments/<YYYYMMDD_HHMMSS>_<run_id>/` 落盘 `config_snapshot.json`、`events.jsonl` 与 `trajectories.csv`（均记录 `ClockProvider` 逻辑时间戳），直接支持多算法横向消融对比与 Pandas 绘图。
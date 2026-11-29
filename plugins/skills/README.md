# `SkillPlugin` 开发指南（宏观复合技能与微步降级插件）

> **权威接口定义**：`backend/src/ump/interfaces/skill_plugin.py`  
> **参考标准实现**：`plugins/skills/patrol_area/plugin.py`、`plugins/skills/inspect_point/plugin.py`

---

## 1. 插件定位与职责边界

在 UMP 中，多旋翼底层硬件/仿真器只需实现 **5 个 L0 必选原语**（`TAKEOFF`, `GOTO`, `HOVER`, `RTL`, `LAND`）。一切更高层的单机战术动作（例如：多边形弓字形覆盖扫描 `PATROL_AREA`、定点悬停详查 `INSPECT_POINT`、圆形环绕拍摄 `ORBIT_TARGET`、沿走廊折线巡航 `FOLLOW_CORRIDOR`）都封装为 **`SkillPlugin`**。

### 你应该在这里做什么（In-Scope）
1. **声明宏观技能名与参数模型（`skill_name` + `get_param_model`）**：供 `PlannerPlugin` 在 `PlanNode(skill_name=..., skill_params=...)` 中引用，并由内核 `Validator` 自动做参数强类型校验。
2. **判断原生支持与否（`can_native_execute`）**：若某型高阶真机机载计算机已原生支持该宏观技能，直接透传单步指令；否则交由内核走通用微步降级。
3. **编译 L0 原语微步序列并支持断点续跑（`compile_fallback`）**：将该宏观技能展开为 `[{"skill_name": "GOTO" | "HOVER" | ..., "params": {...}}, ...]` 列表；若传入 `resume_from: PartialProgress`，精准跳过已完成子步。
4. **回写知识库进度增量（`build_progress_delta`）**：每完成一个微步（或节点被中途刹停抢占时），由调度器调用此方法生成强类型 `KBDelta`，将最新覆盖率、已完成航点或目标确认状态原子写回 `WorldKB`。

### 严禁越界的红线（Out-of-Scope）
* **严禁直接调用 `DronePlugin`、发送网络请求或在内部 `sleep`**：`SkillPlugin` 只负责“把高层指令翻译成 L0 微步字典列表”，真正的异步逐条下发、`cmd_id` 分配、刹停取消与异常捕获完全由内核 `PlanScheduler` 驱动。
* **严禁做跨机协同决策**：`compile_fallback` 只接收当前单架飞机的 `drone_state: DroneState`，不感知其他飞机。
* **严禁调用 `time.time()`**：若需在 `build_progress_delta` 中记录区域最后访问时间（如 `update_last_visited`），必须实现 `bind_clock(self, clock: ClockProvider) -> None` 方法接收平台注入的统一逻辑时钟（见下方示例）。

---

## 2. 接口精确契约

```python
from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel
from ump.core.models import DroneState, KBDelta, PartialProgress


class SkillPlugin(ABC):
    skill_name: str  # 全局唯一大写技能标识，如 "PATROL_AREA"、"ORBIT_POINT"

    @abstractmethod
    def get_param_model(self) -> type[BaseModel]:
        """返回 PlanNode.skill_params 对应的 Pydantic v2 参数模型。"""

    def can_native_execute(self, drone_caps: list[str]) -> bool:
        """默认检查 skill_name 是否在无人机声明的原生 capabilities 中。"""
        return self.skill_name in drone_caps

    @abstractmethod
    def compile_fallback(
        self,
        params: dict[str, Any],
        drone_state: DroneState,
        resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        """
        将宏观参数展开为 L0 原语微步列表：
        每个元素必须包含:
          - "skill_name": "TAKEOFF" | "GOTO" | "HOVER" | "RTL" | "LAND"
          - "params": dict[str, Any]（米制 ENU 坐标，通过 Validator 点级与线段级围栏/禁飞区校验）
        可附加自定义元数据键（如 "target"），供后续 build_progress_delta 读取。
        """

    def build_progress_delta(
        self,
        item_id: str | None,
        completed_steps: int,
        total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        """每完成一步微步或被中途抢占刹停时调用，返回需写回 WorldKB 的增量（无更新返回 None）。"""
        return None
```

---

## 3. 内核微步调度与 `resume_from` 断点续跑原理（必读）

理解内核 `PlanScheduler` 与 `Validator` 如何调用 `SkillPlugin` 能避免 99% 的边界 Bug：

1. **双阶段编译与校验**：
   * **图校验阶段（`Validator.validate_graph`）**：规划器一返回图，内核就会用当前 `drone_state` 和 `kb.partial_progress.get(node.item_id)` 试运行一次 `compile_fallback()`，逐条检查生成的 L0 微步是否全部属于 `L0_REQUIRED_SKILLS`、所有 `GOTO` 点位与**相邻 `GOTO` 之间的水平线段**是否都在围栏内且未穿越禁飞区。若 `compile_fallback` 抛出 `ValueError` 或 `ValidationError`，内核会将其捕获为结构化 `INVALID_SKILL_PARAMS` 拦截该图/补丁。
   * **实际下发阶段（`PlanScheduler._dispatch_ready`）**：轮到该节点真正执行时，内核按当时的最新 `WorldKB` 快照再次调用 `prepare_execution` 编译微步。
2. **断点偏移量（Offset）对齐规则**：
   * 假设完整扫描共生成 `N = 10` 个 `GOTO` 微步；
   * 第一次执行到完成第 `4` 步（正在飞第 `5` 步途中）被新发现目标抢占刹停：内核调用 `build_progress_delta(item_id, completed_steps=4, total_steps=10, ...)` 将 `PartialProgress(completed_steps=4, total_steps=10, completed_waypoints=[p1..p4])` 存入 `WorldKB`；
   * 确认目标后，规划器下发续扫节点（同 `item_id`）：内核传入 `resume_from`（`completed_steps=4, total_steps=10`）。
   * **你的 `compile_fallback` 必须先确定性地算出完整的 `10` 步，校验 `len(steps) == resume_from.total_steps`，然后返回切片 `steps[4:]`（剩余 `6` 步）**！
   * 调度器内部会自动把 `offset = 4` 与历史 `completed_waypoints` 拼回累计进度，使前端看到的节点进度平滑从 `4/10 (40%)` 继续涨到 `10/10 (100%)`！
   * **注意**：正因为要保证 `len(steps) == resume_from.total_steps`，生成扫描航点列表的几何算法应当**只依赖 `params`（如多边形顶点、行距、角度），不要依赖每次变化的 `drone_state.pose` 来改变总步数**！

---

## 4. 时钟绑定约定（`bind_clock`）

如果技能插件需要读取当前平台逻辑时间（例如 `patrol_area` 更新 `KBDelta(update_last_visited={item_id: self._clock.now()})`）：
* 在 `__init__` 中默认初始化 `self._clock: ClockProvider = MonotonicClock()`；
* 提供公开方法 `def bind_clock(self, clock: ClockProvider) -> None: self._clock = clock`；
* 平台后端 `Platform.__init__`（见 `backend/src/ump/main.py`）扫描完所有 `category: "skill"` 插件后，会自动检测并调用 `bind_clock(platform.clock)` 完成共享仿真时钟注入。

---

## 5. 完整最小可运行模板（定点环绕侦察 `ORBIT_POINT`）

新建目录 `plugins/skills/orbit_point/`，放置 `plugin.yaml`（`category: "skill"`, `entry_point: "plugin:OrbitPointSkill"`）与以下 `plugin.py`：

```python
import math
from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ump.core.clock import ClockProvider, MonotonicClock
from ump.core.models import DroneState, KBDelta, PartialProgress, PointENU
from ump.interfaces import SkillPlugin


class OrbitParams(BaseModel):
    model_config = ConfigDict(title="环绕侦察参数", allow_inf_nan=False)

    center: PointENU = Field(title="环绕中心点（米 ENU）")
    radius: float = Field(default=3.0, gt=0, title="环绕半径（米）")
    num_points: int = Field(default=8, ge=4, le=36, title="采样航点数")
    speed: float = Field(default=3.0, gt=0, title="飞行速度（米/秒）")


class OrbitPointSkill(SkillPlugin):
    skill_name = "ORBIT_POINT"

    def __init__(self, *, clock: ClockProvider | None = None) -> None:
        self._clock = clock if clock is not None else MonotonicClock()

    def bind_clock(self, clock: ClockProvider) -> None:
        self._clock = clock

    def get_param_model(self) -> type[BaseModel]:
        return OrbitParams

    def compile_fallback(
        self,
        params: dict[str, Any],
        drone_state: DroneState,
        resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        opts = OrbitParams.model_validate(params)
        steps: list[dict[str, Any]] = []
        for i in range(opts.num_points):
            angle = 2.0 * math.pi * i / opts.num_points
            wx = opts.center.x + opts.radius * math.cos(angle)
            wy = opts.center.y + opts.radius * math.sin(angle)
            # 机头始终朝向圆心
            yaw_to_center = math.atan2(opts.center.y - wy, opts.center.x - wx)
            steps.append({
                "skill_name": "GOTO",
                "params": {
                    "x": wx, "y": wy, "z": opts.center.z,
                    "yaw": yaw_to_center, "speed": opts.speed,
                },
            })

        if resume_from is not None:
            if len(steps) != resume_from.total_steps:
                raise ValueError("续飞环绕航点数与原任务不一致")
            return steps[resume_from.completed_steps:]
        return steps

    def build_progress_delta(
        self,
        item_id: str | None,
        completed_steps: int,
        total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta | None:
        if item_id is None:
            return None
        waypoints = [PointENU.model_validate(cmd["params"]) for cmd in completed_sub_cmds if cmd["skill_name"] == "GOTO"]
        return KBDelta(
            upsert_partial_progress={
                item_id: PartialProgress(
                    item_id=item_id,
                    completed_steps=completed_steps,
                    total_steps=total_steps,
                    completed_waypoints=waypoints,
                )
            },
            update_coverage={item_id: completed_steps / total_steps if total_steps else 1.0},
            update_last_visited={item_id: self._clock.now()} if completed_steps > 0 else {},
            mark_items_completed=[item_id] if completed_steps == total_steps else [],
        )
```

---

## 6. 开发者自检清单（Checklist）

- [ ] 类属性 `skill_name` 非空且不与已有技能及 5 个 `L0_REQUIRED_SKILLS` 重名；
- [ ] `compile_fallback` 返回的每一步 `skill_name` 均属于 `("TAKEOFF", "GOTO", "HOVER", "RTL", "LAND")`；
- [ ] 生成的微步航点及相邻微步连线严格控制在合法区域与高度范围内（遇到凹多边形或障碍物需生成安全绕行过渡点，否则会被内核线段级校验拦截）；
- [ ] `compile_fallback` 总步数仅由 `params` 确定性决定，正确处理了 `resume_from.completed_steps` 切片与 `total_steps` 一致性校验；
- [ ] 若使用了时间戳，已通过 `bind_clock` 接入 `ClockProvider`，零 `time.time()` 调用。

# `MonitorPlugin` 开发指南（态势感知、健康监控与载荷解析插件）

> **权威接口定义**：`backend/src/ump/interfaces/monitor_plugin.py`  
> **参考标准实现**：`plugins/monitors/virtual_target_and_battery/plugin.py`

---

## 1. 插件定位与职责边界

`MonitorPlugin` 是平台的**眼睛与哨兵**。它负责将底层枯燥的位姿/电量遥测或机载传感器原始数据包（如 YOLO 目标检测框、红外热斑坐标、气体浓度读数），转化为全局知识库的结构化状态增量（`KBDelta`）以及驱动重调度的离散系统事件（`SystemEvent`）。

### 你应该在这里做什么（In-Scope）
1. **周期性世界态势巡检（`on_world_tick`）**：随调度器心跳（默认每 `0.2` 逻辑秒）扫描只读 `WorldKB` 快照，例如：
   * 仿真实验中的“虚拟传感器视场探测”（当无人机进入预设隐藏目标半径内时自动发现目标）；
   * 无人机剩余航程/低电量预警（`LOW_BATTERY`）；
   * 多机同空域近距冲突监测、突发动态禁飞区（`add_dynamic_nfz`）生成。
2. **异步载荷数据包解析（`on_payload_packet`）**：当外部视觉/感知链路通过 `scheduler.on_payload_packet(drone_id, packet)` 推入一帧检测结果时，执行目标去重、置信度滤波，并输出 `KBDelta` 与 `TARGET_DETECTED` 事件。

### 严禁越界的红线（Out-of-Scope）
* **严禁原地修改传入的 `kb: WorldKB` 快照**：`WorldKB` 根对象是冻结的，内部字典虽为深拷贝副本，但任何原地赋值都会在函数返回后丢失。一切状态写入**必须且只能**封装在返回的 `KBDelta` 中！
* **严禁做规划决策或直接操纵无人机**：监控器发现电量低或发现新目标，只能发射 `SystemEvent(trigger_replan=True)`，至于派哪架飞机去确认、哪架飞机返航接力，完全由 `PlannerPlugin.replan()` 决定。
* **严禁调用 `time.time()`**：所有事件与目标的 `timestamp` 直接使用传入快照的 `kb.timestamp`（已经是当前精确逻辑时间）。

---

## 2. 接口精确契约与原子提交保证

```python
from abc import ABC, abstractmethod
from typing import Any
from pydantic import BaseModel
from ump.core.models import KBDelta, SystemEvent, WorldKB


class MonitorPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> type[BaseModel]:
        """返回监控器参数模型（如探测半径、置信度阈值、低电阈值），前端在「监控器」下拉框自动渲染表单。"""

    @abstractmethod
    async def on_world_tick(
        self, kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        """每个调度周期调用一次；无变更时返回 (None, [])。"""

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        """收到机载载荷数据包时调用；可选覆写，默认返回 (None, [])。"""
        return None, []
```

### 内核执行顺序铁律：先合并 `KBDelta`，后广播 `SystemEvent`
在 `PlanScheduler._apply_monitor_output(delta, events)` 中，内核严格保证：
1. **第一步**：先调用 `await world_store.apply_delta(delta)` 原子更新知识库；
2. **第二步**：再逐条调用 `await event_bus.publish(event)` 唤醒重规划工作队列。

> **这意味着**：当你在同一次返回中同时给出 `KBDelta(upsert_targets=[new_target])` 和 `SystemEvent(event_type="TARGET_DETECTED", trigger_replan=True, payload={"target_id": new_target.target_id})` 时，随后被唤醒的 `PlannerPlugin.replan()` 拿到的 `kb.targets` 里**一定已经包含这个新目标**，绝对不会出现先后竞态！

---

## 3. 编写高质量监控插件的 3 个关键机制

### 机制 1：边沿触发（Edge-Triggered）防重发风暴
`on_world_tick` 每隔 `0.2` 逻辑秒就会执行一次！如果你的条件写成单纯的水平触发（例如 `if drone.battery_pct < 20.0: emit LOW_BATTERY`），那么无人机在低于 20% 返航期间，每秒都会狂发好几次重复重规划事件！
* **标准做法**：利用 `kb.targets`（检查 `target_id in kb.targets`）或 `kb.blackboard` 带插件前缀的状态位记录边沿跳变：
  ```python
  marker_key = f"my_monitor_id.low_battery.{drone.drone_id}"
  is_low = drone.battery_pct < opts.low_battery_pct
  was_low = kb.blackboard.get(marker_key, False)
  if is_low != was_low:
      blackboard_patch[marker_key] = is_low
      if is_low:
          events.append(...)  # 仅在从正常跌破阈值的那一拍发射一次！
  ```
* **`blackboard` 命名空间规范**：向 `KBDelta.blackboard_patch` 写键时，一律采用 `"<plugin_id>.<key_name>"` 前缀，防止多个监控插件同时挂载时互相覆盖。

### 机制 2：`EventBus` 防抖窗口与细粒度 `dedup_key`
内核 `EventBus` 对非紧急常规事件（如 `TARGET_DETECTED`、`LOW_BATTERY`）设有 **逻辑时间 `1.0s` 的防抖窗口**：
* 防抖键为 `(event.source, event.event_type, event.dedup_key)`；
* **重要避坑**：如果同一架无人机（`source="uav_1"`）在同一帧视觉画面或 1 秒内同时发现了 **两个不同的目标 `t_1` 和 `t_2`**，若不传 `dedup_key`（默认为 `None`）且 `source` 都写成 `"uav_1"`，第二个目标事件会被 1 秒防抖器拦下！
* **正确写法**：发射与具体实体绑定的事件时，显式设置 `dedup_key=target_id`（或将 `source` 设为唯一目标标识），即可做到“同一目标 1 秒内防抖去重、不同目标同一毫秒并发放行”。

### 机制 3：动态禁飞区注入（`add_dynamic_nfz`）
若监控器监测到突发火情扩散、电磁干扰区或临时空域管制：
* 在 `KBDelta(add_dynamic_nfz=[[(x1, y1), (x2, y2), (x3, y3)]])` 中写入新的多边形顶点；
* 同时发射 `SystemEvent(..., trigger_replan=True)`；
* 内核合并后，后续 `Validator` 会立即对该动态禁飞区启用点级与线段级防穿模拦截，倒逼 `PlannerPlugin.replan()` 生成绕行新航线。

---

## 4. 完整最小可运行模板（突发禁飞区与载荷视觉目标解析）

新建目录 `plugins/monitors/payload_vision_monitor/`，放置 `plugin.yaml`（`category: "monitor"`, `entry_point: "plugin:PayloadVisionMonitor"`）与以下 `plugin.py`：

```python
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import DiscoveredTarget, KBDelta, PointENU, SystemEvent, WorldKB
from ump.interfaces import MonitorPlugin


class VisionMonitorConfig(BaseModel):
    model_config = ConfigDict(title="视觉载荷监控参数", allow_inf_nan=False)

    min_confidence: float = Field(
        default=0.75, ge=0.0, le=1.0,
        title="最低检测置信度",
        description="低于该置信度的机载视觉检测框将被过滤忽略。",
    )


class PayloadVisionMonitor(MonitorPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return VisionMonitorConfig

    async def on_world_tick(
        self, kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        return None, []

    async def on_payload_packet(
        self, drone_id: str, packet: dict[str, Any], kb: WorldKB, config: BaseModel
    ) -> tuple[KBDelta | None, list[SystemEvent]]:
        opts = VisionMonitorConfig.model_validate(config.model_dump())
        detections = packet.get("detections", [])
        new_targets: list[DiscoveredTarget] = []
        events: list[SystemEvent] = []

        for det in detections:
            target_id = str(det["target_id"])
            conf = float(det.get("confidence", 0.0))
            if conf < opts.min_confidence or target_id in kb.targets:
                continue
            pose = PointENU.model_validate(det["pose_enu"])
            new_targets.append(
                DiscoveredTarget(
                    target_id=target_id,
                    label=str(det.get("label", "视觉目标")),
                    pose=pose,
                    confidence=conf,
                    discovered_by=drone_id,
                    timestamp=kb.timestamp,
                )
            )
            events.append(
                SystemEvent(
                    event_id=uuid4().hex,
                    event_type="TARGET_DETECTED",
                    source=drone_id,
                    dedup_key=target_id,
                    timestamp=kb.timestamp,
                    trigger_replan=True,
                    payload={"target_id": target_id, "drone_id": drone_id},
                )
            )

        delta = KBDelta(upsert_targets=new_targets) if new_targets else None
        return delta, events
```

---

## 5. 开发者自检清单（Checklist）

- [ ] `on_world_tick` 与 `on_payload_packet` 均声明为 `async def` 协程方法；
- [ ] 周期检查逻辑均通过 `kb.targets` 或 `kb.blackboard["<plugin_id>.*"]` 实现了边沿触发，不会每 `0.2s` 重复刷屏发射同一事件；
- [ ] 同一时刻可能产出多条同类型不同实体事件时，正确填写了 `dedup_key`；
- [ ] 需要触发重规划的事件显式设置了 `trigger_replan=True`（`SystemEvent` 默认为 `False`！）；
- [ ] 时间戳全部取自 `kb.timestamp`，零 `time.time()` 调用、零原地修改 `kb`。

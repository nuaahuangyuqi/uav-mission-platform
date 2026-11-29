# `PlannerPlugin` 开发指南（全局规划与在线重规划插件）

> **权威接口定义**：`backend/src/ump/interfaces/planner_plugin.py`  
> **参考标准实现**：`plugins/planners/greedy_event_planner/plugin.py`

---

## 1. 插件定位与职责边界

`PlannerPlugin` 是科研算法消融对比的**核心大脑**（如贪心分配、CBBA 拍卖算法、MILP 整数规划、VRP/TSP 启发式搜索、强化学习策略网络等均封装于此）。

### 你应该在这里做什么（In-Scope）
1. **初始全局规划（`plan`）**：给定 `MissionIR` 与起飞前 `WorldKB` 快照，完成任务分配、区域剖分与时序编排，输出有向无环执行图 `PlanGraph`。
2. **事件驱动在线重规划（`replan`）**：运行期收到 `TARGET_DETECTED`、`LOW_BATTERY`、`DRONE_OFFLINE`、`NODE_FAILED`、`NEW_TASK_ITEM` 等 `trigger_replan=True` 的事件时，基于当前只读 `WorldKB`（含已完成项与 `partial_progress` 断点进度）和当前 `active_graph` 快照，输出带乐观锁版本号的增量图补丁 `GraphPatch`（无需改动时返回 `None`）。

### 严禁越界的红线（Out-of-Scope）
* **严禁执行网络/硬件 I/O 或直接控制无人机**：`plan()` 与 `replan()` 是**同步函数**（内核自动放入 `asyncio.to_thread()` 后台工作线程执行）。严禁在算法内部发 HTTP 请求、访问 `DronePlugin` 或做 `time.sleep` 等待状态变化。
* **严禁原地篡改传入参数**：`mission`、`kb`、`event`、`active_graph`、`config` 均为快照，请构建全新的 `PlanGraph` 或 `GraphPatch` 返回。
* **严禁把复合扫描微步全部塞成几百个顶层 `PlanNode`**（除非研究细粒度航点级协同）：常规区域扫描应输出单个 `skill_name="PATROL_AREA"` 的宏观 `PlanNode`，把底层弓字形微步展开与逐点进度回写交给 `SkillPlugin`，以保持 `PlanGraph` 拓扑清晰且支持 `PartialProgress` 断点续扫。
* **严禁跨插件 `import`**：不要导入 `plugins/skills/...` 或 `plugins/tasks/...` 中的类；通过标准 `MissionIR.items`、`PlanNode(skill_name=..., skill_params=...)` 和 `WorldKB` 通信。

---

## 2. 接口精确契约与运行机制

```python
from abc import ABC, abstractmethod
from pydantic import BaseModel
from ump.core.models import GraphPatch, MissionIR, PlanGraph, SystemEvent, WorldKB


class PlannerPlugin(ABC):
    @abstractmethod
    def get_config_model(self) -> type[BaseModel]:
        """返回算法超参数配置模型（如搜索束宽、代价权重、安全电量阈值等），前端自动渲染表单。"""

    @abstractmethod
    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        """同步求解初始执行图。所有节点初始状态须为 'PENDING' 或 'READY'（严禁为 'RUNNING'）。"""

    @abstractmethod
    def replan(
        self,
        mission: MissionIR,
        kb: WorldKB,
        event: SystemEvent,
        active_graph: PlanGraph,
        config: BaseModel,
    ) -> GraphPatch | None:
        """
        同步求解增量补丁：
        - 返回 None：表示忽略该事件，维持当前执行图不变；
        - 返回 GraphPatch：声明 base_version=active_graph.version、需刹停接管的无人机、移除节点与新增/更新节点。
        """
```

### 内核线程隔离与乐观锁重试机制
1. **超时保护**：内核默认对单次 `plan()` / `replan()` 施加计算时间上限（默认 `5.0s`，可在 `PlanScheduler` 配置）。若抛异常或超时，内核会捕获隔离。
2. **乐观锁并发（边飞边算）**：当你的 `replan()` 在工作线程计算时，未受影响的无人机仍在主循环推进（完成微步或节点会使 `active_graph.version` 自增）。若你返回的 `patch.base_version != 当前图版本`，内核会自动丢弃该过期补丁，用最新 `WorldKB` 与 `PlanGraph` 快照重新调用你的 `replan()`（单事件最多重算 2 次）。**因此 `replan()` 必须是无副作用的可重入纯函数！**

---

## 3. 编写合法 `PlanGraph` 与 `GraphPatch` 的 5 条铁律（内核输出侧校验门禁）

算法每次返回 `PlanGraph` 或 `GraphPatch` 后，内核 `Validator.validate_graph()` 都会在真正下发给飞机前进行严苛的**输出侧二次安全校验**。违反任意一条都会被拦截拒绝：

### 铁律 1：同机严格全序依赖（反并发死锁）
分配给**同一 `drone_id`** 的所有活动状态（`PENDING | READY | RUNNING`）`SKILL` 节点，必须通过 `depends_on` 形成**严格单链全序关系**（即任意时刻一架无人机最多只能有 1 个可执行后继）。
* 错误示范：给 `uav_1` 同时放两个 `depends_on=["takeoff_1"]` 的并列巡检节点 → 内核报 `UNORDERED_DRONE_NODES`。
* 跨机协同同步：使用 `PlanNode(node_id="sync_1", node_type="SYNC_BARRIER", drone_id=None, skill_name=None, depends_on=["uav1_scan", "uav2_scan"])`，后续节点再依赖 `"sync_1"`（注意后继同机节点仍须能通过祖先链回溯到该机前序节点）。

### 铁律 2：抢占运行中节点必须显式声明 `cancel_drone_ids` 并接管下游
在 `replan()` 中构造 `GraphPatch` 时：
1. `base_version` **必须等于** `active_graph.version`；
2. 若你要打断/替换某架无人机当前 `status == "RUNNING"` 的节点，**必须将该 `drone_id` 加入 `patch.cancel_drone_ids`**（否则报 `RUNNING_NODE_EDIT`）。内核收到后会先校验候选图合法性，通过后再调用适配器 `cancel_skill()` **同步等待飞机物理刹停并回写 `PartialProgress`**，最后才提交补丁下发新节点；
3. 被抢占节点在内核提交补丁时会自动标记为 `PREEMPTED` 保存在图中供前端展示；它原有的未执行后继节点（如原定的后续巡检和 `RTL`）必须放入 `remove_node_ids` 并由 `upsert_nodes` 中的新链条重新串联（若遗漏，内核会自动将孤立后继置为 `SKIPPED`）。
4. `upsert_nodes` 中的所有节点状态必须为 `"PENDING"` 或 `"READY"`，且其 `depends_on` 不能指向不存在或已处于 `FAILED | PREEMPTED | SKIPPED` 的死节点。

### 铁律 3：利用 `WorldKB.partial_progress` 实现无损断点续飞
当某架无人机正在执行 `PATROL_AREA`（设 `node.item_id = "search_area"`）被紧急目标抢占时：
* 内核会在刹停瞬间自动将该区域的已完成步数 `completed_steps` 与航点写入 `kb.partial_progress["search_area"]`；
* 在你的重规划链条中（例如 `[INSPECT_POINT(新目标) → PATROL_AREA(续扫原区域) → RTL]`），只需让续扫节点**保持相同的 `item_id="search_area"` 与相同的扫描几何/行距参数**，调度器下发该节点时会自动把 `kb.partial_progress["search_area"]` 传给 `SkillPlugin.compile_fallback(..., resume_from=...)`，自动跳过已飞过的航段！

### 铁律 4：严格遵守电子围栏、禁飞区（NFZ）与安全高度（点 + 航段级）
* 所有航点及降级展开后的子航点必须满足 `frame.min_alt <= z <= frame.max_alt`（仅 `LAND` / `RTL` 接地终点允许 `z == 0.0`）；
* 所有点位与**相邻 `GOTO` 航点之间的连线线段**都必须完整落在 `frame.geofence_polygon` 内，且不得与静态禁飞区 `frame.no_fly_zones` 或动态禁飞区 `kb.dynamic_nfz` 相交（否则报 `OUTSIDE_GEOFENCE` / `SEGMENT_OUTSIDE_GEOFENCE` / `INSIDE_NO_FLY_ZONE` / `SEGMENT_IN_NO_FLY_ZONE`）。

### 铁律 5：异构机群须匹配单机挂载载荷与可用状态
* 只能向 `mission.assigned_drone_ids` 内的无人机分配节点（否则报 `UNASSIGNED_DRONE`）；
* 若 `mission.items` 中某任务项声明了 `required_payloads=["thermal"]`，分配执行该 `item_id` 的 `drone_id` 其 `kb.drones[drone_id].payloads` 必须包含 `"thermal"`（否则输出侧报 `DRONE_MISSING_PAYLOAD`）；
* 重规划选机时，务必过滤掉 `status in {"OFFLINE", "FAULT", "MANUAL"}` 或低电量的无人机。

---

## 4. 典型重规划事件处理速查表

| `event.event_type` | 关键 `event.payload` / `kb` 数据源 | 推荐 `replan()` 处理范式 |
| :--- | :--- | :--- |
| `TARGET_DETECTED` | `payload["target_id"]`，详情查 `kb.targets[target_id]` | 检查目标存在且 `not target.confirmed` 且图中无活动确认节点；选代价最小健康机，将其加入 `cancel_drone_ids`，构建 `[INSPECT_POINT(target), *原未完成任务, RTL]` |
| `LOW_BATTERY` | `payload["drone_id"]` | 将低电机加入 `cancel_drone_ids`，替换其剩余链为单个 `RTL`；提取其未完成任务项追加到其余健康机的 `RTL` 之前 |
| `DRONE_OFFLINE` | `payload["drone_id"]` | 移除失联机的未完成/失败链（**不要**将失联机放入 `cancel_drone_ids`，因其已不可通信），将其未完成任务项转交给健康机 |
| `NODE_FAILED` | `payload["node_id"]`, `payload["drone_id"]` | 若该机仍在线且健康可重试或改派其他健康机；若因离线导致失败则由离线分支统一接管 |
| `NEW_TASK_ITEM` | `mission.items`（已包含新追加项） | 找到尚未在 `kb.completed_items` 且尚未排入 `active_graph` 的新任务项，插入负载最轻且载荷匹配的健康机执行链尾部（`RTL` 之前） |

---

## 5. 完整最小规划器模板

新建目录 `plugins/planners/round_robin_planner/`，放置 `plugin.yaml`（`category: "planner"`, `entry_point: "plugin:RoundRobinPlanner"`）与以下 `plugin.py`：

```python
from uuid import uuid4
from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import (
    DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, SpatialTaskItem, SystemEvent, WorldKB,
)
from ump.interfaces import PlannerPlugin


class RRPlannerConfig(BaseModel):
    model_config = ConfigDict(title="轮询规划超参数", allow_inf_nan=False)

    takeoff_altitude: float = Field(default=3.5, gt=0, title="默认起飞高度（米）")
    line_spacing: float = Field(default=2.5, gt=0, title="区域扫描行距（米）")
    cruise_speed: float = Field(default=4.0, gt=0, title="巡航速度（米/秒）")
    hover_sec: float = Field(default=1.0, ge=0, title="定点悬停时长（秒）")


class RoundRobinPlanner(PlannerPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return RRPlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        opts = RRPlannerConfig.model_validate(config.model_dump())
        idle_drones = [
            d_id for d_id in mission.assigned_drone_ids
            if d_id in kb.drones and kb.drones[d_id].status == "IDLE"
        ]
        if not idle_drones:
            raise ValueError("没有处于 IDLE 状态的可用无人机")

        buckets: dict[str, list[PlanNode]] = {d_id: [] for d_id in idle_drones}
        for item in mission.items:
            # 选择满足该任务项载荷要求且当前分配节点最少的无人机
            candidates = [
                d_id for d_id in idle_drones
                if set(item.required_payloads).issubset(kb.drones[d_id].payloads)
            ]
            if not candidates:
                raise ValueError(f"无无人机满足任务项 {item.item_id} 的载荷需求 {item.required_payloads}")
            chosen = min(candidates, key=lambda d_id: len(buckets[d_id]))
            buckets[chosen].append(self._make_task_node(item, mission, opts, chosen))

        all_nodes: dict[str, PlanNode] = {}
        for d_id, task_nodes in buckets.items():
            if not task_nodes:
                continue
            for node in self._build_serial_chain(kb.drones[d_id], task_nodes, opts):
                all_nodes[node.node_id] = node
        return PlanGraph(plan_id=uuid4().hex, nodes=all_nodes)

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel
    ) -> GraphPatch | None:
        # 可按事件类型编写增量 GraphPatch；无需调整时返回 None
        return None

    @staticmethod
    def _make_task_node(
        item: SpatialTaskItem, mission: MissionIR, opts: RRPlannerConfig, drone_id: str
    ) -> PlanNode:
        if item.kind == "area":
            return PlanNode(
                node_id=uuid4().hex,
                drone_id=drone_id,
                item_id=item.item_id,
                skill_name="PATROL_AREA",
                skill_params={
                    "polygon": [(p.x, p.y) for p in item.geometry],
                    "altitude": item.geometry[0].z,
                    "line_spacing": opts.line_spacing,
                    "speed": opts.cruise_speed,
                    "geofence_polygon": mission.frame.geofence_polygon,
                },
            )
        if item.kind == "point":
            return PlanNode(
                node_id=uuid4().hex,
                drone_id=drone_id,
                item_id=item.item_id,
                skill_name="INSPECT_POINT",
                skill_params={
                    "point": item.geometry[0].model_dump(),
                    "hover_sec": opts.hover_sec,
                    "speed": opts.cruise_speed,
                },
            )
        raise ValueError(f"暂不支持的任务几何类型: {item.kind}")

    @staticmethod
    def _build_serial_chain(
        drone: DroneState, tasks: list[PlanNode], opts: RRPlannerConfig
    ) -> list[PlanNode]:
        chain: list[PlanNode] = []
        if drone.pose.z == 0:
            chain.append(PlanNode(
                node_id=uuid4().hex, drone_id=drone.drone_id,
                skill_name="TAKEOFF", skill_params={"altitude": opts.takeoff_altitude},
            ))
        chain.extend(tasks)
        chain.append(PlanNode(node_id=uuid4().hex, drone_id=drone.drone_id, skill_name="RTL"))

        prev_ids: list[str] = []
        for node in chain:
            node.depends_on = prev_ids
            prev_ids = [node.node_id]
        return chain
```

---

## 6. 开发者自检清单（Checklist）

- [ ] 同一 `drone_id` 的所有活动节点严格通过 `depends_on` 串成单链，无分叉并行；
- [ ] `replan()` 返回的 `GraphPatch.base_version == active_graph.version`；
- [ ] 修改任何 `RUNNING` 节点时，已将其 `drone_id` 列入 `cancel_drone_ids`（失联 `OFFLINE` 无人机除外）；
- [ ] 被抢占无人机的未完成任务保留了原 `item_id`，且未误删已完成进度；
- [ ] 分配节点前核对了 `drone.payloads` 是否满足 `item.required_payloads`，且航线未穿越围栏外或禁飞区；
- [ ] `plan()` 与 `replan()` 内无全局变量污染、无原地修改 `kb`、无 `time.time()` 调用，单次求解耗时远低于 `5.0s`。

from graphlib import TopologicalSorter
from math import dist
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB
from ump.interfaces import L0_REQUIRED_SKILLS, PlannerPlugin

ACTIVE = {"PENDING", "READY", "RUNNING"}
AVAILABLE = {"IDLE", "EXECUTING", "HOVERING"}
TASK_SKILLS = {"area": "PATROL_AREA", "point": "INSPECT_POINT"}


class PlannerConfig(BaseModel):
    model_config = ConfigDict(title="规划参数", allow_inf_nan=False)

    takeoff_altitude: float = Field(default=3.0, gt=0, title="起飞高度（米）")
    line_spacing: float = Field(default=2.0, gt=0, title="扫描行距（米）", description="相邻扫描线之间的距离。")
    speed: float = Field(default=4.0, gt=0, title="飞行速度（米/秒）")
    hover_sec: float = Field(default=1.0, ge=0, title="巡检悬停时间（秒）")
    min_recovery_battery_pct: float = Field(
        default=25.0, ge=0, le=100, title="接管任务的最低电量（%）", description="重规划时，只选择达到该电量的无人机。"
    )


class GreedyEventPlanner(PlannerPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return PlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        options = PlannerConfig.model_validate(config.model_dump())
        drones = [
            kb.drones[key] for key in mission.assigned_drone_ids
            if key in kb.drones and kb.drones[key].mission_ready
        ]
        if not drones:
            raise ValueError("没有可分配的待命无人机")
        assignments: dict[str, list[PlanNode]] = {drone.drone_id: [] for drone in drones}
        for item in mission.items:
            candidates = [drone for drone in drones if _matches_item(drone, item)]
            if not candidates:
                raise ValueError(f"没有无人机满足任务项 {item.item_id} 的技能和载荷要求")
            drone = min(candidates, key=lambda drone: (
                len(assignments[drone.drone_id]), _distance(drone, item.geometry[0]),
            ))
            assignments[drone.drone_id].append(self._task_node(item, mission, options, drone.drone_id))
        nodes = []
        for drone in drones:
            tasks = assignments[drone.drone_id]
            if tasks:
                nodes.extend(self._chain(
                    drone, tasks, options, continuous=mission.is_continuous, takeoff=not drone.manual_standby,
                ))
        return PlanGraph(plan_id=uuid4().hex, nodes={node.node_id: node for node in nodes})

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        if event.event_type not in {"NEW_TASK_ITEM", "TARGET_DETECTED", "LOW_BATTERY", "DRONE_OFFLINE"}:
            return None
        options = PlannerConfig.model_validate(config.model_dump())
        order = TopologicalSorter({node.node_id: node.depends_on for node in active_graph.nodes.values()})
        ordered = [active_graph.nodes[node_id] for node_id in order.static_order()]
        active_by_drone = {
            drone_id: [node for node in ordered if node.drone_id == drone_id and node.status in ACTIVE]
            for drone_id in mission.assigned_drone_ids
        }
        eligible = {
            drone_id: drone for drone_id in mission.assigned_drone_ids
            if (drone := kb.drones.get(drone_id)) is not None
            and (drone.status in AVAILABLE or drone.status == "RTL" and any(
                node.skill_name == "RTL" and node.status == "RUNNING" for node in active_by_drone[drone_id]
            ))
            and drone.battery_pct >= options.min_recovery_battery_pct
            and not kb.blackboard.get(f"virtual_target_and_battery.low_battery.{drone_id}", False)
        }
        patch = GraphPatch(base_version=active_graph.version)
        if event.event_type == "NEW_TASK_ITEM":
            item_id = event.payload.get("item_id")
            raw_item = event.payload.get("item")
            if not item_id and isinstance(raw_item, dict):
                item_id = raw_item.get("item_id")
            item = next((item for item in mission.items if item.item_id == item_id), None)
            if item is None or _already_planned(item.item_id, ordered, kb):
                return None
            candidates = [drone for drone in eligible.values() if _matches_item(drone, item)]
            if not candidates:
                raise ValueError(f"没有无人机满足任务项 {item.item_id} 的技能和载荷要求")
            drone = min(candidates, key=lambda drone: _distance(drone, item.geometry[0]))
            nodes = active_by_drone[drone.drone_id]
            new_task = self._task_node(item, mission, options, drone.drone_id)
            if item.priority >= 2:
                # 紧急插单只执行一次，随后回到原有巡逻轮次。
                new_task.repeat_in_loop = False
                self._interrupt(patch, drone, nodes, [new_task], kb, options, continuous=mission.is_continuous)
            else:
                self._append(patch, drone, nodes, [new_task], options, continuous=mission.is_continuous)
            return patch

        if event.event_type == "TARGET_DETECTED":
            target_id = event.payload.get("target_id")
            target = kb.targets.get(target_id) if isinstance(target_id, str) else None
            if target is None or target.confirmed:
                return None
            item_id = f"target:{target.target_id}"
            candidates = [
                drone for drone in eligible.values()
                if drone.status in AVAILABLE and _supports(drone, "INSPECT_POINT")
            ]
            if not candidates or _already_planned(item_id, ordered, kb):
                return None
            drone = min(candidates, key=lambda drone: _distance(drone, target.pose))
            # 观测位置保存在知识库，执行参数只传飞行航点和待确认的目标 ID。
            inspection = target.pose.model_copy(update={"z": max(target.pose.z, mission.frame.min_alt)})
            inspect = PlanNode(
                node_id=uuid4().hex, drone_id=drone.drone_id, item_id=item_id, skill_name="INSPECT_POINT",
                skill_params={
                    "point": inspection.model_dump(), "target_id": target.target_id,
                    "hover_sec": options.hover_sec, "speed": options.speed,
                },
                repeat_in_loop=False,
            )
            self._interrupt(
                patch, drone, active_by_drone[drone.drone_id], [inspect], kb, options, continuous=mission.is_continuous,
            )
            return patch

        affected_id = event.payload.get("drone_id", event.source)
        if affected_id not in active_by_drone or affected_id not in kb.drones:
            return None
        low_battery = event.event_type == "LOW_BATTERY"
        affected = active_by_drone[affected_id] if low_battery else [
            node for node in ordered if node.drone_id == affected_id
            and node.status in ACTIVE | {"FAILED", "SKIPPED"}
        ]
        if not affected or low_battery and all(node.skill_name == "RTL" for node in affected):
            return None
        patch.remove_node_ids.extend(node.node_id for node in affected)
        _cancel_running(patch, affected_id, affected)
        if low_battery:
            patch.upsert_nodes.append(_primitive(affected_id, "RTL"))
        eligible.pop(affected_id, None)
        assignments: dict[str, list[PlanNode]] = {drone_id: [] for drone_id in eligible}
        items = {item.item_id: item for item in mission.items}
        for node in _pending_tasks(affected, kb):
            item = items.get(node.item_id)
            candidates = [
                drone for drone in eligible.values()
                if _supports(drone, node.skill_name) and (item is None or _matches_item(drone, item))
            ]
            if candidates:
                survivor = min(candidates, key=lambda drone: (
                    len(active_by_drone[drone.drone_id]) + len(assignments[drone.drone_id])
                ))
                assignments[survivor.drone_id].append(_fresh_task(node, survivor.drone_id))
        for drone_id, tasks in assignments.items():
            if not tasks:
                continue
            drone, nodes = eligible[drone_id], active_by_drone[drone_id]
            if mission.is_continuous and _loop_start(nodes) and not any(task.repeat_in_loop for task in tasks):
                self._interrupt(patch, drone, nodes, tasks, kb, options, continuous=True)
            else:
                self._append(patch, drone, nodes, tasks, options, continuous=mission.is_continuous)
        return patch

    @staticmethod
    def _task_node(
        item: SpatialTaskItem, mission: MissionIR, config: PlannerConfig, drone_id: str,
    ) -> PlanNode:
        native = _native_skill(item)
        params: dict[str, Any]
        if native is not None:
            skill_name = native
            params = {"point": item.geometry[0].model_dump(exclude_none=True)}
            extra = item.metadata.get("skill_params", {})
            if not isinstance(extra, dict):
                raise ValueError(f"任务项 {item.item_id} 的 skill_params 须为参数对象")
            params.update(extra)
        elif item.kind == "area":
            skill_name = TASK_SKILLS["area"]
            params = {
                "polygon": [(point.x, point.y) for point in item.geometry], "altitude": item.geometry[0].z,
                "line_spacing": config.line_spacing, "speed": config.speed,
                "geofence_polygon": mission.frame.geofence_polygon,
            }
        elif item.kind == "point":
            skill_name = TASK_SKILLS["point"]
            params = {
                "point": item.geometry[0].model_dump(), "hover_sec": config.hover_sec, "speed": config.speed,
            }
        else:
            raise ValueError(f"当前规划器不支持 {item.kind}")
        return PlanNode(node_id=uuid4().hex, drone_id=drone_id, item_id=item.item_id,
                        skill_name=skill_name, skill_params=params)

    def _interrupt(
        self, patch: GraphPatch, drone: DroneState, nodes: list[PlanNode], tasks: list[PlanNode], kb: WorldKB,
        options: PlannerConfig, *, continuous: bool,
    ) -> None:
        patch.remove_node_ids.extend(node.node_id for node in nodes)
        _cancel_running(patch, drone.drone_id, nodes)
        resumed = {node.node_id: _fresh_task(node, drone.drone_id) for node in _pending_tasks(nodes, kb)}
        loop_start = _loop_start(nodes)
        if loop_start in resumed:
            loop_start = resumed[loop_start].node_id
        elif any(node.node_id == loop_start for node in nodes):
            loop_start = None
        patch.upsert_nodes.extend(self._chain(
            drone, [*tasks, *resumed.values()], options, continuous=continuous,
            parents=nodes[0].depends_on if nodes else None,
            takeoff=bool(nodes) and (
                nodes[0].skill_name == "TAKEOFF"
                or nodes[0].skill_name == "RTL" and _on_ground(drone)
            ),
            loop_start=loop_start,
        ))

    def _append(
        self, patch: GraphPatch, drone: DroneState, nodes: list[PlanNode], tasks: list[PlanNode],
        options: PlannerConfig, *, continuous: bool,
    ) -> None:
        tail = nodes[-1] if nodes else None
        parents = [tail.node_id] if tail is not None else []
        takeoff = False
        if tail is not None and tail.skill_name == "RTL":
            patch.remove_node_ids.append(tail.node_id)
            _cancel_running(patch, drone.drone_id, [tail])
            parents = tail.depends_on
            takeoff = tail.status == "RUNNING" and _on_ground(drone)
        loop_start = _loop_start(nodes)
        if loop_start is not None and any(task.repeat_in_loop for task in tasks):
            # 搬移回环尾部，当前正在执行的节点可以继续到完成。
            loop_end = next(node for node in nodes if node.loop_target_node_id is not None)
            patch.loop_target_updates[loop_end.node_id] = None
        patch.upsert_nodes.extend(self._chain(
            drone, tasks, options, continuous=continuous, parents=parents, takeoff=takeoff, loop_start=loop_start,
        ))

    @staticmethod
    def _chain(
        drone: DroneState, tasks: list[PlanNode], config: PlannerConfig, *, continuous: bool,
        parents: list[str] | None = None, takeoff: bool = False, loop_start: str | None = None,
    ) -> list[PlanNode]:
        drone_id = drone.drone_id
        chain = []
        if takeoff or (not parents and _on_ground(drone)):
            chain.append(_primitive(drone_id, "TAKEOFF", altitude=config.takeoff_altitude))
        if continuous:
            repeated = [task for task in tasks if task.repeat_in_loop]
            # 转交的单次动作先执行，避免被前面的回环尾节点反复挡住。
            chain.extend(task for task in tasks if not task.repeat_in_loop)
            chain.extend(repeated)
            if repeated:
                repeated[-1].loop_target_node_id = loop_start or repeated[0].node_id
        else:
            chain.extend(tasks)
            chain.append(_primitive(drone_id, "RTL"))
        previous = parents or []
        for node in chain:
            node.depends_on = previous
            previous = [node.node_id]
        return chain


def _native_skill(item: SpatialTaskItem) -> str | None:
    native = item.metadata.get("native_skill")
    return native if isinstance(native, str) and native else None


def _supports(drone: DroneState, skill: str | None) -> bool:
    return skill in drone.capabilities or (
        skill in TASK_SKILLS.values() and set(L0_REQUIRED_SKILLS).issubset(drone.capabilities)
    )


def _matches_item(drone: DroneState, item: SpatialTaskItem) -> bool:
    native = _native_skill(item)
    skill = native or TASK_SKILLS.get(item.kind)
    if skill is None:
        raise ValueError(f"当前规划器不支持 {item.kind}")
    return (
        set(item.required_payloads).issubset(drone.payloads)
        and (native in drone.capabilities if native else _supports(drone, skill))
        and all(_supports(drone, name) for name in item.metadata.get("required_skills", []))
    )


def _distance(drone: DroneState, point: PointENU) -> float:
    return dist((drone.pose.x, drone.pose.y, drone.pose.z), (point.x, point.y, point.z))


def _on_ground(drone: DroneState) -> bool:
    return drone.status == "IDLE" or drone.pose.z == 0


def _already_planned(item_id: str, nodes: list[PlanNode], kb: WorldKB) -> bool:
    return item_id in kb.completed_items or any(node.item_id == item_id and node.status in ACTIVE for node in nodes)


def _primitive(drone_id: str, skill: str, **params: float) -> PlanNode:
    return PlanNode(node_id=uuid4().hex, drone_id=drone_id, skill_name=skill, skill_params=params)


def _fresh_task(node: PlanNode, drone_id: str) -> PlanNode:
    return node.model_copy(deep=True, update={
        "node_id": uuid4().hex, "drone_id": drone_id, "status": "PENDING", "progress": 0.0,
        "loop_target_node_id": None,
    })


def _pending_tasks(nodes: list[PlanNode], kb: WorldKB) -> list[PlanNode]:
    return [node for node in nodes if node.item_id is not None and node.item_id not in kb.completed_items]


def _loop_start(nodes: list[PlanNode]) -> str | None:
    return next((node.loop_target_node_id for node in nodes if node.loop_target_node_id is not None), None)


def _cancel_running(patch: GraphPatch, drone_id: str, nodes: list[PlanNode]) -> None:
    if any(node.status == "RUNNING" for node in nodes):
        patch.cancel_drone_ids.append(drone_id)

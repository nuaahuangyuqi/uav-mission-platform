from math import dist
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.core.models import DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, SpatialTaskItem, SystemEvent, WorldKB
from ump.interfaces import PlannerPlugin

ACTIVE = {"PENDING", "READY", "RUNNING"}
AVAILABLE = {"IDLE", "EXECUTING", "HOVERING"}
TASK_SKILLS = {"PATROL_AREA", "INSPECT_POINT"}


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
        drones = [key for key in mission.assigned_drone_ids if key in kb.drones and kb.drones[key].mission_ready]
        if not drones:
            raise ValueError("没有可分配的待命无人机")
        assignments: dict[str, list[PlanNode]] = {key: [] for key in drones}
        for index, item in enumerate(mission.items):
            drone_id = drones[index % len(drones)]
            assignments[drone_id].append(self._task_node(item, mission, options, drone_id))
        nodes = [
            node for drone_id, tasks in assignments.items() if tasks
            for node in self._chain(kb.drones[drone_id], tasks, options, takeoff=not kb.drones[drone_id].manual_standby)
        ]
        return PlanGraph(plan_id=uuid4().hex, nodes={node.node_id: node for node in nodes})

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        options = PlannerConfig.model_validate(config.model_dump())
        eligible = {
            drone_id: kb.drones[drone_id]
            for drone_id in mission.assigned_drone_ids
            if drone_id in kb.drones and kb.drones[drone_id].status in AVAILABLE
            and kb.drones[drone_id].battery_pct >= options.min_recovery_battery_pct
            and not kb.blackboard.get(f"virtual_target_and_battery.low_battery.{drone_id}", False)
        }
        if event.event_type == "TARGET_DETECTED":
            target_id = event.payload.get("target_id")
            target = kb.targets.get(target_id) if isinstance(target_id, str) else None
            if target is None or target.confirmed or not eligible:
                return None
            item_id = f"target:{target.target_id}"
            if any(node.item_id == item_id and node.status in ACTIVE for node in active_graph.nodes.values()):
                return None
            drone = min(eligible.values(), key=lambda drone: dist(
                (drone.pose.x, drone.pose.y, drone.pose.z), (target.pose.x, target.pose.y, target.pose.z),
            ))
            affected = _replaced_nodes(active_graph, drone.drone_id)
            pending = _pending_tasks(affected, kb)
            # 观测位置保存在知识库，执行参数只传飞行航点和待确认的目标 ID。
            inspection = target.pose.model_copy(update={"z": max(target.pose.z, mission.frame.min_alt)})
            inspect = PlanNode(
                node_id=uuid4().hex, drone_id=drone.drone_id, item_id=item_id, skill_name="INSPECT_POINT",
                skill_params={
                    "point": inspection.model_dump(), "target_id": target.target_id,
                    "hover_sec": options.hover_sec, "speed": options.speed,
                },
            )
            return GraphPatch(
                base_version=active_graph.version, remove_node_ids=[node.node_id for node in affected],
                cancel_drone_ids=[drone.drone_id] if any(node.status == "RUNNING" for node in affected) else [],
                upsert_nodes=self._chain(drone, [inspect, *pending], options),
            )

        if event.event_type not in {"LOW_BATTERY", "DRONE_OFFLINE"}:
            return None
        affected_id = event.payload.get("drone_id", event.source)
        if affected_id not in mission.assigned_drone_ids or affected_id not in kb.drones:
            return None
        low_battery = event.event_type == "LOW_BATTERY"
        affected = _replaced_nodes(active_graph, affected_id, include_failed=not low_battery)
        if not affected or low_battery and all(node.skill_name == "RTL" for node in affected):
            return None
        tasks = _pending_tasks(affected, kb)
        eligible.pop(affected_id, None)
        patch = GraphPatch(
            base_version=active_graph.version,
            remove_node_ids=[node.node_id for node in affected],
        )
        if low_battery:
            if any(node.status == "RUNNING" for node in affected):
                patch.cancel_drone_ids.append(affected_id)
            patch.upsert_nodes.append(_primitive(affected_id, "RTL"))
        if tasks and eligible:
            survivor = min(eligible.values(), key=lambda drone: sum(
                node.drone_id == drone.drone_id and node.status in ACTIVE
                for node in active_graph.nodes.values()
            ))
            survivor_nodes = _replaced_nodes(active_graph, survivor.drone_id)
            # 保留接手机已有的执行链，只在它原本的返航前追加转交任务。
            tail = next((node for node in survivor_nodes if node.skill_name == "RTL"), None)
            if tail is not None and tail.status != "RUNNING":
                patch.remove_node_ids.append(tail.node_id)
                patch.upsert_nodes.extend(self._chain(survivor, tasks, options, parents=tail.depends_on))
            else:
                if tail is not None:
                    patch.remove_node_ids.append(tail.node_id)
                    patch.cancel_drone_ids.append(survivor.drone_id)
                parents = [] if tail is not None else _chain_tail(survivor_nodes)
                patch.upsert_nodes.extend(self._chain(survivor, tasks, options, parents=parents))
        return patch

    @staticmethod
    def _task_node(
        item: SpatialTaskItem, mission: MissionIR, config: PlannerConfig, drone_id: str,
    ) -> PlanNode:
        if item.kind == "area":
            params = {
                "polygon": [(point.x, point.y) for point in item.geometry], "altitude": item.geometry[0].z,
                "line_spacing": config.line_spacing, "speed": config.speed,
                "geofence_polygon": mission.frame.geofence_polygon,
            }
            skill_name = "PATROL_AREA"
        elif item.kind == "point":
            params = {
                "point": item.geometry[0].model_dump(), "hover_sec": config.hover_sec, "speed": config.speed,
            }
            skill_name = "INSPECT_POINT"
        else:
            raise ValueError(f"当前规划器不支持 {item.kind}")
        return PlanNode(node_id=uuid4().hex, drone_id=drone_id, item_id=item.item_id,
                        skill_name=skill_name, skill_params=params)

    @staticmethod
    def _chain(
        drone: DroneState, tasks: list[PlanNode], config: PlannerConfig, *,
        parents: list[str] | None = None, takeoff: bool = False,
    ) -> list[PlanNode]:
        drone_id = drone.drone_id
        chain = []
        if takeoff or (not parents and drone.pose.z == 0):
            chain.append(_primitive(drone_id, "TAKEOFF", altitude=config.takeoff_altitude))
        chain.extend(task.model_copy(deep=True, update={
            "node_id": uuid4().hex, "drone_id": drone_id, "status": "PENDING", "progress": 0.0,
        }) for task in tasks)
        chain.append(_primitive(drone_id, "RTL"))
        previous = parents or []
        for node in chain:
            node.depends_on = previous
            previous = [node.node_id]
        return chain


def _primitive(drone_id: str, skill: str, **params: float) -> PlanNode:
    return PlanNode(node_id=uuid4().hex, drone_id=drone_id, skill_name=skill, skill_params=params)


def _replaced_nodes(graph: PlanGraph, drone_id: str, *, include_failed: bool = False) -> list[PlanNode]:
    statuses = ACTIVE | ({"FAILED", "SKIPPED"} if include_failed else set())
    return [node for node in graph.nodes.values() if node.drone_id == drone_id and node.status in statuses]


def _pending_tasks(nodes: list[PlanNode], kb: WorldKB) -> list[PlanNode]:
    return [
        node for node in nodes if node.skill_name in TASK_SKILLS and node.item_id not in kb.completed_items
    ]


def _chain_tail(nodes: list[PlanNode]) -> list[str]:
    parents = {parent for node in nodes for parent in node.depends_on}
    return [node.node_id for node in nodes if node.node_id not in parents]

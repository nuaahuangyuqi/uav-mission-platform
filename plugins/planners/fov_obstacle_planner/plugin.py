from dataclasses import dataclass
from math import dist
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.algorithms.fov_search import (
    CameraScanConfig, SearchParams, goto_params, obstacle_shapes, search_space, sweep_route, transit_waypoints,
)
from ump.algorithms.routing import XY, FlightSpace, flight_space
from ump.core.models import DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB
from ump.interfaces import PlannerPlugin

ACTIVE = {"PENDING", "READY", "RUNNING"}
AVAILABLE = {"IDLE", "EXECUTING", "HOVERING"}
TASK_SKILLS = {"FOV_SEARCH_AREA", "INSPECT_POINT"}


class PlannerConfig(CameraScanConfig):
    model_config = ConfigDict(title="前倾相机避障规划参数", allow_inf_nan=False)

    takeoff_altitude: float = Field(default=3.0, gt=0, title="起飞高度（米）", description="起飞时的离地高度，也是动态巡检的最低建议高度。")
    speed: float = Field(default=4.0, gt=0, title="飞行速度（米/秒）", description="扫描、巡检和绕障转场的飞行速度。")
    hover_sec: float = Field(default=1.0, ge=0, title="巡检悬停时间（秒）", description="在目标上方悬停观察的逻辑时长。")
    min_recovery_battery_pct: float = Field(
        default=25.0, ge=0, le=100, title="接管任务的最低电量（%）", description="重规划时只使用达到此电量的无人机。",
    )


@dataclass(frozen=True)
class PlanningArea:
    mission: MissionIR
    kb: WorldKB
    options: PlannerConfig
    obstacles: list[dict[str, Any]]
    shapes: list[tuple[list[XY], float | None]]

    @property
    def zones(self) -> list[list[XY]]:
        return [*self.mission.frame.no_fly_zones, *self.kb.dynamic_nfz]

    def space(self, altitude: float) -> FlightSpace:
        return flight_space(
            altitude, self.mission.frame.geofence_polygon, self.shapes, self.zones, self.options.obstacle_clearance_m,
        )

    def inspection_height(self, point: PointENU) -> float:
        xy = (point.x, point.y)
        minimum = max(point.z, self.mission.frame.min_alt)
        maximum = self.mission.frame.max_alt
        # 若目标上方的余量不足，只尝试有可能穿越障碍顶部的高度。
        levels = {minimum, *(height + 0.401 for _, height in self.shapes if height is not None)}
        for height in sorted(levels):
            if minimum <= height <= maximum and self.space(height).allows(xy, xy):
                return height
        raise ValueError(f"巡检点位于禁行区或超出限高：{xy}")


class FovObstaclePlanner(PlannerPlugin):
    def get_config_model(self) -> type[PlannerConfig]:
        return PlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        area = _planning_area(mission, kb, config)
        drones = [kb.drones[key] for key in mission.assigned_drone_ids if key in kb.drones and kb.drones[key].mission_ready]
        assignments: dict[str, list[PlanNode]] = {drone.drone_id: [] for drone in drones}
        for item in mission.items:
            candidates = [drone for drone in drones if set(item.required_payloads) <= set(drone.payloads)]
            if not candidates:
                raise ValueError(f"任务项 {item.item_id} 缺少带相应载荷的待命无人机")
            drone = min(candidates, key=lambda candidate: len(assignments[candidate.drone_id]))
            assignments[drone.drone_id].append(_task_node(item, drone.drone_id, area))
        nodes = [
            node for drone in drones if assignments[drone.drone_id]
            for node in _chain(drone, assignments[drone.drone_id], area, _home(drone))
        ]
        return PlanGraph(plan_id=uuid4().hex, nodes={node.node_id: node for node in nodes})

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        if event.event_type not in {"TARGET_DETECTED", "LOW_BATTERY", "DRONE_OFFLINE"}:
            return None
        area = _planning_area(mission, kb, config)
        eligible = [
            kb.drones[key] for key in mission.assigned_drone_ids if key in kb.drones
            and kb.drones[key].status in AVAILABLE and kb.drones[key].battery_pct >= area.options.min_recovery_battery_pct
        ]
        patch = GraphPatch(base_version=active_graph.version)
        if event.event_type == "TARGET_DETECTED":
            target_id = event.payload.get("target_id")
            target = kb.targets.get(target_id) if isinstance(target_id, str) else None
            if target is None or target.confirmed:
                return None
            item_id = f"target:{target.target_id}"
            if any(node.item_id == item_id and node.status in ACTIVE for node in active_graph.nodes.values()):
                return None
            altitude = max(target.pose.z + 1.0, area.options.takeoff_altitude, mission.frame.min_alt)
            point = target.pose.model_copy(update={"z": altitude})
            for drone in sorted(eligible, key=lambda candidate: dist(
                (candidate.pose.x, candidate.pose.y, candidate.pose.z), (point.x, point.y, point.z),
            )):
                affected = _affected(active_graph, drone.drone_id)
                task = _inspect(drone.drone_id, item_id, point, area.options, target.target_id)
                try:
                    chain = _chain(drone, [task, *_remaining(affected, kb)], area, _home(drone, active_graph))
                except ValueError:
                    # 近机与目标之间可能隔着贯穿围栏的禁行区，继续寻找可达的接手机。
                    continue
                _replace(patch, drone.drone_id, affected, chain)
                return patch
            return None

        source = event.payload.get("drone_id", event.source)
        if source not in mission.assigned_drone_ids or source not in kb.drones:
            return None
        low_battery = event.event_type == "LOW_BATTERY"
        affected = _affected(active_graph, source, include_failed=not low_battery)
        if not affected or low_battery and all(node.item_id is None for node in affected) and not any(
            node.skill_name == "TAKEOFF" for node in affected
        ):
            return None
        drone = kb.drones[source]
        chain = _chain(drone, [], area, _home(drone, active_graph)) if low_battery else []
        _replace(patch, source, affected, chain)
        other_items = {
            node.item_id for node in active_graph.nodes.values() if node.drone_id != source and node.status in ACTIVE
        }
        pending = [task for task in _remaining(affected, kb) if task.item_id not in other_items]
        if not pending:
            return patch
        items = {item.item_id: item for item in mission.items}
        needed = {
            payload for task in pending if (item := items.get(task.item_id)) is not None
            for payload in item.required_payloads
        }
        survivors = [
            (candidate, _affected(active_graph, candidate.drone_id)) for candidate in eligible
            if candidate.drone_id != source and needed <= set(candidate.payloads)
        ]
        for survivor, active in sorted(survivors, key=lambda pair: len(_remaining(pair[1], kb))):
            try:
                chain = _chain(
                    survivor, [*_remaining(active, kb), *pending], area, _home(survivor, active_graph),
                )
            except ValueError:
                continue
            _replace(patch, survivor.drone_id, active, chain)
            break
        return patch


def _planning_area(mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanningArea:
    obstacles = mission.custom_params.get("obstacles", [])
    return PlanningArea(mission, kb, PlannerConfig.model_validate(config.model_dump()), obstacles, obstacle_shapes(obstacles))


def _task_node(item: SpatialTaskItem, drone_id: str, area: PlanningArea) -> PlanNode:
    if item.kind == "point":
        return _inspect(drone_id, item.item_id, item.geometry[0], area.options)
    if item.kind != "area":
        raise ValueError(f"当前规划器不支持 {item.kind}")
    options = SearchParams(
        **area.options.model_dump(include=set(CameraScanConfig.model_fields)),
        polygon=[(point.x, point.y) for point in item.geometry], altitude=item.geometry[0].z,
        speed=area.options.speed, obstacles=area.obstacles,
        geofence_polygon=area.mission.frame.geofence_polygon, no_fly_zones=area.zones,
    )
    return _node(drone_id, "FOV_SEARCH_AREA", options.model_dump(), item.item_id)


def _inspect(
    drone_id: str, item_id: str, point: PointENU, config: PlannerConfig, target_id: str | None = None,
) -> PlanNode:
    return _node(drone_id, "INSPECT_POINT", {
        "point": point.model_dump(), "hover_sec": config.hover_sec, "speed": config.speed, "target_id": target_id,
    }, item_id)


def _chain(
    drone: DroneState, tasks: list[PlanNode], area: PlanningArea, home: XY | None,
) -> list[PlanNode]:
    drone_id = drone.drone_id
    options = area.options
    position = (drone.pose.x, drone.pose.y)
    altitude = drone.pose.z
    nodes: list[PlanNode] = []
    if drone.status == "IDLE" and tasks:
        altitude = max(area.mission.frame.min_alt, options.takeoff_altitude)
        if not area.space(altitude).allows(position, position):
            raise ValueError(f"{drone_id} 的起飞点位于禁行区")
        nodes.append(_node(drone_id, "TAKEOFF", {"altitude": altitude}))

    def approach(destination: XY, height: float) -> None:
        cruise = max(altitude, height)
        route = transit_waypoints(area.space(cruise), position, destination)
        if cruise > altitude and position != destination:
            nodes.append(_node(drone_id, "GOTO", {
                "x": position[0], "y": position[1], "z": cruise, "yaw": route[0].yaw, "speed": options.speed,
            }))
        # 最后一个扫描或巡检微步负责垂直下降和朝向，其余转场保持巡航高度。
        if position != destination:
            nodes.extend(_node(drone_id, "GOTO", goto_params(waypoint, cruise, options.speed)) for waypoint in route)

    for task in tasks:
        params = dict(task.skill_params)
        if task.skill_name == "FOV_SEARCH_AREA":
            search = SearchParams.model_validate(params)
            route = sweep_route(search, search_space(search))
            progress = area.kb.partial_progress.get(task.item_id)
            offset = progress.completed_steps if progress is not None else 0
            if offset >= len(route):
                continue
            params["entry_xy"] = route[0].xy
            approach(route[offset].xy, search.altitude)
            position, altitude = route[-1].xy, search.altitude
        else:
            point = PointENU.model_validate(params["point"])
            height = area.inspection_height(point)
            approach((point.x, point.y), height)
            params["point"] = point.model_copy(update={"z": height}).model_dump()
            position, altitude = (point.x, point.y), height
        nodes.append(_node(drone_id, task.skill_name, params, task.item_id))

    if home is not None and altitude > 0:
        approach(home, altitude)
    nodes.append(_node(drone_id, "RTL"))
    for parent, child in zip(nodes, nodes[1:]):
        child.depends_on = [parent.node_id]
    return nodes


def _home(drone: DroneState, graph: PlanGraph | None = None) -> XY | None:
    if drone.home_pose is not None or drone.status == "IDLE":
        point = drone.home_pose or drone.pose
        return point.x, point.y
    if graph is not None:
        for node in reversed(list(graph.nodes.values())):
            if node.drone_id == drone.drone_id and node.skill_name == "RTL" and node.depends_on:
                previous = graph.nodes[node.depends_on[0]]
                if previous.skill_name == "GOTO" and previous.item_id is None:
                    return previous.skill_params["x"], previous.skill_params["y"]
    return None


def _node(drone_id: str, skill: str, params: dict[str, Any] | None = None, item_id: str | None = None) -> PlanNode:
    return PlanNode(
        node_id=uuid4().hex, drone_id=drone_id, skill_name=skill, skill_params=params or {}, item_id=item_id,
    )


def _affected(graph: PlanGraph, drone_id: str, *, include_failed: bool = False) -> list[PlanNode]:
    statuses = ACTIVE | ({"FAILED", "SKIPPED"} if include_failed else set())
    return [node for node in graph.nodes.values() if node.drone_id == drone_id and node.status in statuses]


def _remaining(nodes: list[PlanNode], kb: WorldKB) -> list[PlanNode]:
    return [node for node in nodes if node.skill_name in TASK_SKILLS and node.item_id not in kb.completed_items]


def _replace(patch: GraphPatch, drone_id: str, affected: list[PlanNode], chain: list[PlanNode]) -> None:
    patch.remove_node_ids.extend(node.node_id for node in affected)
    patch.upsert_nodes.extend(chain)
    if any(node.status == "RUNNING" for node in affected) and chain:
        patch.cancel_drone_ids.append(drone_id)

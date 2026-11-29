from dataclasses import dataclass
from math import hypot
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field

from ump.algorithms.fov_search import (
    CameraScanConfig, SearchParams, goto_params, obstacle_shapes, search_space, sweep_route, transit_waypoints,
)
from ump.algorithms.routing import XY, FlightSpace, flight_space
from ump.core.models import (
    DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB,
)
from ump.interfaces import PlannerPlugin

from .geometry import assign_polygons, drop_hover_altitude, partition_polygon

ACTIVE = {"PENDING", "READY", "RUNNING"}
AVAILABLE = {"IDLE", "EXECUTING", "HOVERING"}
CARGO_PAYLOAD = "cargo_dropper"
DROP_SKILL = "DROP_PAYLOAD"
SEARCH_SKILL = "FOV_SEARCH_AREA"


class CargoDeliveryPlannerConfig(CameraScanConfig):
    model_config = ConfigDict(title="避障搜索与单架次投送参数", allow_inf_nan=False)

    takeoff_altitude: float = Field(
        default=3.2, ge=1.5, title="起飞高度（米）",
        description="起飞离地高度（须不低于 1.5 米以保证吊挂物资安全离地）。",
    )
    speed: float = Field(
        default=4.0, gt=0, title="飞行速度（米/秒）",
        description="视觉搜索、绕障转场与抵近投放区的飞行速度。",
    )
    drop_hover_sec: float = Field(
        default=0.8, ge=0, title="切绳前稳姿悬停时间（秒）",
        description="飞抵投放区上方后等待吊挂物资稳姿并切绳的逻辑时长。",
    )
    min_recovery_battery_pct: float = Field(
        default=25.0, ge=0, le=100, title="接管任务最低电量（%）",
        description="重规划与故障接管时只使用达到该电量的无人机。",
    )


@dataclass(frozen=True)
class _PlanningContext:
    mission: MissionIR
    kb: WorldKB
    options: CargoDeliveryPlannerConfig
    obstacles: list[dict[str, Any]]
    shapes: list[tuple[list[XY], float | None]]

    @property
    def zones(self) -> list[list[XY]]:
        return [*self.mission.frame.no_fly_zones, *self.kb.dynamic_nfz]

    def space(self, altitude: float, clearance: float | None = None) -> FlightSpace:
        margin = self.options.obstacle_clearance_m if clearance is None else clearance
        return flight_space(
            altitude, self.mission.frame.geofence_polygon, self.shapes, self.zones, margin,
        )

    @property
    def drop_altitude(self) -> float:
        return float(self.mission.custom_params.get("drop_altitude", 2.5))

    @property
    def target_label(self) -> str:
        return str(self.mission.custom_params.get("target_label", "drop_zone"))

    @property
    def min_target_confidence(self) -> float:
        return float(self.mission.custom_params.get("min_target_confidence", 0.55))


class CargoSearchDeliveryPlanner(PlannerPlugin):
    def get_config_model(self) -> type[CargoDeliveryPlannerConfig]:
        return CargoDeliveryPlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        ctx = _context(mission, kb, config)
        drones = [
            kb.drones[key] for key in mission.assigned_drone_ids
            if key in kb.drones and kb.drones[key].mission_ready
        ]
        if not drones:
            raise ValueError("没有待命的参与无人机")

        assignments: dict[str, list[PlanNode]] = {drone.drone_id: [] for drone in drones}
        if len(mission.items) == 1 and mission.items[0].kind == "area" and len(drones) >= 2:
            # 单一大搜索区配多机时自动等面积切分并做匈牙利最优指派。
            item = mission.items[0]
            candidates = [drone for drone in drones if set(item.required_payloads) <= set(drone.payloads)]
            if not candidates:
                raise ValueError(f"任务项 {item.item_id} 缺少满足载荷要求的待命无人机")
            vertices = [(point.x, point.y) for point in item.geometry]
            altitude = item.geometry[0].z
            sub_polygons = partition_polygon(vertices, len(candidates))
            if len(sub_polygons) == len(candidates):
                for idx, (drone, poly) in enumerate(assign_polygons(candidates, sub_polygons), 1):
                    assignments[drone.drone_id].append(
                        _search_node(drone.drone_id, f"{item.item_id}__part_{idx}", poly, altitude, ctx)
                    )
            else:
                assignments[candidates[0].drone_id].append(
                    _search_node(candidates[0].drone_id, item.item_id, vertices, altitude, ctx)
                )
        else:
            for item in mission.items:
                candidates = [drone for drone in drones if set(item.required_payloads) <= set(drone.payloads)]
                if not candidates:
                    raise ValueError(f"任务项 {item.item_id} 缺少满足载荷要求的待命无人机")
                drone = min(candidates, key=lambda c: len(assignments[c.drone_id]))
                assignments[drone.drone_id].append(_task_node(item, drone.drone_id, ctx))

        nodes = [
            node for drone in drones if assignments[drone.drone_id]
            for node in _build_chain(drone, assignments[drone.drone_id], ctx, _home(drone))
        ]
        return PlanGraph(plan_id=uuid4().hex, nodes={node.node_id: node for node in nodes})

    def replan(
        self,
        mission: MissionIR,
        kb: WorldKB,
        event: SystemEvent,
        active_graph: PlanGraph,
        config: BaseModel,
    ) -> GraphPatch | None:
        if event.event_type not in {"TARGET_DETECTED", "LOW_BATTERY", "DRONE_OFFLINE"}:
            return None
        ctx = _context(mission, kb, config)
        eligible = [
            kb.drones[key] for key in mission.assigned_drone_ids
            if key in kb.drones
            and kb.drones[key].status in AVAILABLE
            and kb.drones[key].battery_pct >= ctx.options.min_recovery_battery_pct
        ]
        patch = GraphPatch(base_version=active_graph.version)

        if event.event_type == "TARGET_DETECTED":
            return self._replan_delivery(ctx, event, active_graph, eligible, patch)
        return self._replan_fault(ctx, event, active_graph, eligible, patch)

    def _replan_delivery(
        self,
        ctx: _PlanningContext,
        event: SystemEvent,
        active_graph: PlanGraph,
        eligible: list[DroneState],
        patch: GraphPatch,
    ) -> GraphPatch | None:
        target_id = event.payload.get("target_id")
        target = ctx.kb.targets.get(target_id) if isinstance(target_id, str) else None
        if (
            target is None
            or target.confirmed
            or target.label != ctx.target_label
            or target.confidence < ctx.min_target_confidence
        ):
            return None

        drop_item_id = f"drop:{target.target_id}"
        if drop_item_id in ctx.kb.completed_items or any(
            node.item_id == drop_item_id and node.status in (ACTIVE | {"SUCCEEDED"})
            for node in active_graph.nodes.values()
        ):
            return None

        # 单架次约束：排除已安排或已完成过 DROP_PAYLOAD 的无人机。
        busy_or_dropped = {
            node.drone_id for node in active_graph.nodes.values()
            if node.skill_name == DROP_SKILL and node.status in (ACTIVE | {"SUCCEEDED"})
        } | set(ctx.kb.blackboard.get("cargo_drops", {}).keys())

        carriers = [
            drone for drone in eligible
            if drone.drone_id not in busy_or_dropped
            and CARGO_PAYLOAD in drone.payloads
            and DROP_SKILL in drone.capabilities
        ]
        if not carriers:
            return None

        discoverer = event.payload.get("drone_id")
        carriers.sort(key=lambda d: (
            0 if d.drone_id == discoverer else 1,
            hypot(d.pose.x - target.pose.x, d.pose.y - target.pose.y),
        ))

        target_xy = (target.pose.x, target.pose.y)
        try:
            drop_z = drop_hover_altitude(
                target_xy, ctx.drop_altitude, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt,
                ctx.shapes, ctx.space,
            )
        except ValueError:
            return None

        drop_point = PointENU(x=target.pose.x, y=target.pose.y, z=drop_z)
        for drone in carriers:
            affected = _affected(active_graph, drone.drone_id)
            drop_node = _drop_node(drone.drone_id, drop_item_id, drop_point, ctx.options)
            try:
                # 单架次模式：抢占当前搜索并完成投放后直接返航。
                chain = _build_chain(drone, [drop_node], ctx, _home(drone, active_graph))
            except ValueError:
                continue
            _replace(patch, drone.drone_id, affected, chain)
            return patch
        return None

    def _replan_fault(
        self,
        ctx: _PlanningContext,
        event: SystemEvent,
        active_graph: PlanGraph,
        eligible: list[DroneState],
        patch: GraphPatch,
    ) -> GraphPatch | None:
        source = event.payload.get("drone_id", event.source)
        if source not in ctx.mission.assigned_drone_ids or source not in ctx.kb.drones:
            return None
        low_battery = event.event_type == "LOW_BATTERY"
        affected = _affected(active_graph, source, include_failed=not low_battery)
        if not affected or (
            low_battery
            and all(node.item_id is None for node in affected)
            and not any(node.skill_name == "TAKEOFF" for node in affected)
        ):
            return None

        drone = ctx.kb.drones[source]
        chain = _build_chain(drone, [], ctx, _home(drone, active_graph)) if low_battery else []
        _replace(patch, source, affected, chain)

        other_items = {
            node.item_id for node in active_graph.nodes.values()
            if node.drone_id != source and node.status in ACTIVE
        }
        pending = [
            node for node in affected
            if node.skill_name in {SEARCH_SKILL, DROP_SKILL}
            and node.item_id not in ctx.kb.completed_items
            and node.item_id not in other_items
        ]
        if not pending:
            return patch

        needs_drop = any(node.skill_name == DROP_SKILL for node in pending)
        dropped_drones = {
            node.drone_id for node in active_graph.nodes.values()
            if node.skill_name == DROP_SKILL and node.status in (ACTIVE | {"SUCCEEDED"})
        } | set(ctx.kb.blackboard.get("cargo_drops", {}).keys())

        survivors = [
            (cand, _affected(active_graph, cand.drone_id)) for cand in eligible
            if cand.drone_id != source
            and (not needs_drop or (cand.drone_id not in dropped_drones and CARGO_PAYLOAD in cand.payloads))
        ]
        for survivor, active in sorted(survivors, key=lambda pair: len(pair[1])):
            existing = [
                node for node in active
                if node.skill_name in {SEARCH_SKILL, DROP_SKILL} and node.item_id not in ctx.kb.completed_items
            ]
            try:
                chain = _build_chain(survivor, [*existing, *pending], ctx, _home(survivor, active_graph))
            except ValueError:
                continue
            _replace(patch, survivor.drone_id, active, chain)
            break
        return patch


def _context(mission: MissionIR, kb: WorldKB, config: BaseModel) -> _PlanningContext:
    obstacles = mission.custom_params.get("obstacles", [])
    options = CargoDeliveryPlannerConfig.model_validate(config.model_dump())
    return _PlanningContext(mission, kb, options, obstacles, obstacle_shapes(obstacles))


def _task_node(item: SpatialTaskItem, drone_id: str, ctx: _PlanningContext) -> PlanNode:
    if item.kind == "area":
        vertices = [(point.x, point.y) for point in item.geometry]
        return _search_node(drone_id, item.item_id, vertices, item.geometry[0].z, ctx)
    if item.kind == "point":
        point = item.geometry[0]
        drop_z = drop_hover_altitude(
            (point.x, point.y), point.z, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt, ctx.shapes, ctx.space,
        )
        return _drop_node(drone_id, item.item_id, point.model_copy(update={"z": drop_z}), ctx.options)
    raise ValueError(f"当前规划器不支持任务项类型：{item.kind}")


def _search_node(
    drone_id: str, item_id: str, polygon: list[XY], altitude: float, ctx: _PlanningContext,
) -> PlanNode:
    options = SearchParams(
        **ctx.options.model_dump(include=set(CameraScanConfig.model_fields)),
        polygon=polygon,
        altitude=altitude,
        speed=ctx.options.speed,
        obstacles=ctx.obstacles,
        geofence_polygon=ctx.mission.frame.geofence_polygon,
        no_fly_zones=ctx.zones,
    )
    return _node(drone_id, SEARCH_SKILL, options.model_dump(), item_id)


def _drop_node(drone_id: str, item_id: str, point: PointENU, options: CargoDeliveryPlannerConfig) -> PlanNode:
    return _node(
        drone_id,
        DROP_SKILL,
        {
            "point": point.model_dump(exclude_none=True),
            "duration": options.drop_hover_sec,
            "speed": options.speed,
            "payload_name": CARGO_PAYLOAD,
        },
        item_id,
    )


def _safe_transit(ctx: _PlanningContext, start: XY, goal: XY, preferred_alt: float) -> tuple[float, list[Any]]:
    """优先在期望高度绕障转场；若当前位置紧贴障碍缓冲或高度受阻，尝试升高越障或微调余量。"""
    max_alt = ctx.mission.frame.max_alt
    obstacle_tops = sorted({h + 0.5 for _, h in ctx.shapes if h is not None and preferred_alt < h + 0.5 <= max_alt})
    attempts: list[tuple[float, float | None]] = [(preferred_alt, None)]
    attempts.extend((alt, None) for alt in obstacle_tops)
    if ctx.options.obstacle_clearance_m > 0.25:
        attempts.append((preferred_alt, 0.25))
    last_error: ValueError | None = None
    for alt, margin in attempts:
        try:
            return alt, transit_waypoints(ctx.space(alt, margin), start, goal)
        except ValueError as exc:
            last_error = exc
    assert last_error is not None
    raise last_error


def _build_chain(
    drone: DroneState, tasks: list[PlanNode], ctx: _PlanningContext, home: XY | None,
) -> list[PlanNode]:
    drone_id = drone.drone_id
    options = ctx.options
    position = (drone.pose.x, drone.pose.y)
    altitude = drone.pose.z
    nodes: list[PlanNode] = []

    if drone.status == "IDLE" and tasks:
        altitude = max(ctx.mission.frame.min_alt, options.takeoff_altitude, 1.5)
        if not ctx.space(altitude).allows(position, position):
            raise ValueError(f"{drone_id} 的起飞点位于禁行区")
        nodes.append(_node(drone_id, "TAKEOFF", {"altitude": altitude}))

    def approach(destination: XY, target_height: float) -> None:
        nonlocal position, altitude
        if position == destination:
            return
        cruise, route = _safe_transit(ctx, position, destination, max(altitude, target_height))
        if cruise > altitude + 1e-3:
            nodes.append(_node(drone_id, "GOTO", {
                "x": position[0], "y": position[1], "z": cruise, "yaw": route[0].yaw, "speed": options.speed,
            }))
        nodes.extend(_node(drone_id, "GOTO", goto_params(wp, cruise, options.speed)) for wp in route)
        position = destination
        altitude = cruise

    for task in tasks:
        params = dict(task.skill_params)
        if task.skill_name == SEARCH_SKILL:
            search = SearchParams.model_validate(params)
            route = sweep_route(search, search_space(search))
            progress = ctx.kb.partial_progress.get(task.item_id)
            offset = progress.completed_steps if progress is not None else 0
            if offset >= len(route):
                continue
            params["entry_xy"] = route[0].xy
            approach(route[offset].xy, search.altitude)
            position, altitude = route[-1].xy, search.altitude
            nodes.append(_node(drone_id, SEARCH_SKILL, params, task.item_id))
        elif task.skill_name == DROP_SKILL:
            point = PointENU.model_validate(params["point"])
            drop_z = drop_hover_altitude(
                (point.x, point.y), point.z, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt, ctx.shapes, ctx.space,
            )
            # 先在安全巡航高度绕障抵达目标正上方，再由原生 DROP_PAYLOAD 垂直降至投送高度悬停切绳。
            approach((point.x, point.y), drop_z)
            params["point"] = point.model_copy(update={"z": drop_z}).model_dump(exclude_none=True)
            nodes.append(_node(drone_id, DROP_SKILL, params, task.item_id))
            position, altitude = (point.x, point.y), drop_z
        else:
            raise ValueError(f"不支持的任务技能：{task.skill_name}")

    if home is not None and altitude > 0:
        approach(home, max(altitude, options.takeoff_altitude))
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


def _replace(patch: GraphPatch, drone_id: str, affected: list[PlanNode], chain: list[PlanNode]) -> None:
    patch.remove_node_ids.extend(node.node_id for node in affected)
    patch.upsert_nodes.extend(chain)
    if any(node.status == "RUNNING" for node in affected) and chain:
        patch.cancel_drone_ids.append(drone_id)

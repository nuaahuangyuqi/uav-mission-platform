from dataclasses import dataclass
from math import hypot
from typing import Any
from uuid import uuid4

import numpy as np
from pydantic import BaseModel, ConfigDict, Field
from scipy.optimize import linear_sum_assignment

from ump.algorithms.fov_search import (
    CameraScanConfig, SearchParams, Waypoint, efficient_search_route, efficient_transit, goto_params,
    obstacle_shapes, route_length, search_space, sweep_route,
)
from ump.algorithms.routing import XY, FlightSpace, flight_space
from ump.core.models import (
    DroneState, GraphPatch, MissionIR, PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB,
)
from ump.interfaces import PlannerPlugin

from .partition import assign_scouts_to_polygons, partition_net_areas, safe_hover_altitude
from .visibility import (
    RelookViewpoint, find_joint_static_occluded_cells, find_runtime_uncovered_cells, plan_relook_viewpoints,
)

ACTIVE = {"PENDING", "READY", "RUNNING"}
AVAILABLE = {"IDLE", "EXECUTING", "HOVERING"}
CAMERA_PAYLOAD = "rgbd_camera"
CARGO_PAYLOAD = "cargo_dropper"
SEARCH_SKILL = "FOV_SEARCH_AREA"
INSPECT_SKILL = "INSPECT_POINT"
DROP_SKILL = "DROP_PAYLOAD"
TARGET_DEDUP_RADIUS_M = 2.5


class ReconDeliveryPlannerConfig(CameraScanConfig):
    model_config = ConfigDict(title="异构侦察查证与遮挡补看规划参数", allow_inf_nan=False)

    takeoff_altitude: float = Field(
        default=4.0, ge=1.5, title="起飞高度（米）",
        description="无人机起飞离地高度（须不低于 1.5 米）。",
    )
    speed: float = Field(
        default=4.5, gt=0, title="飞行速度（米/秒）",
        description="搜索扫描、绕障转场、查证与投送航段的飞行速度。",
    )
    confirm_hover_sec: float = Field(
        default=1.0, ge=0, title="查证悬停时间（秒）",
        description="搜索机飞抵可疑投放区上方悬停查证确认的逻辑时长。",
    )
    drop_hover_sec: float = Field(
        default=0.8, ge=0, title="投送切绳悬停时间（秒）",
        description="投送机飞抵已确认投放区上方稳姿切绳的逻辑时长。",
    )
    relook_hover_sec: float = Field(
        default=0.8, ge=0, title="盲区补看稳姿时间（秒）",
        description="搜索机飞至反侧无遮挡视点调姿观测遮挡盲区的悬停时长。",
    )
    visibility_grid_step_m: float = Field(
        default=1.5, ge=0.5, le=4.0, title="遮挡规划网格步长（米）",
        description="规划器用于 3D 视线仿真和盲区聚类的地面网格步长。",
    )
    max_static_relook_per_drone: int = Field(
        default=4, ge=0, le=12, title="预规划单机最大补看点数",
        description="初始扫描后针对建筑阴影盲区自动追加的调姿补看视点上限。",
    )
    max_runtime_relook_points: int = Field(
        default=6, ge=1, le=16, title="运行期每轮最大补看点数",
        description="收到 COVERAGE_GAP 后基于真实未覆盖网格生成的调姿补看视点上限。",
    )
    min_recovery_battery_pct: float = Field(
        default=25.0, ge=0, le=100, title="接管任务最低电量（%）",
        description="重规划、查证与故障接管时只调度达到该电量的无人机。",
    )


@dataclass(frozen=True)
class _PlanningContext:
    mission: MissionIR
    kb: WorldKB
    options: ReconDeliveryPlannerConfig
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
    def search_altitude(self) -> float:
        return float(self.mission.custom_params.get("search_altitude", self.options.takeoff_altitude))

    @property
    def confirm_altitude(self) -> float:
        return float(self.mission.custom_params.get("confirm_altitude", 3.2))

    @property
    def drop_altitude(self) -> float:
        return float(self.mission.custom_params.get("drop_altitude", 2.5))

    @property
    def target_label(self) -> str:
        return str(self.mission.custom_params.get("target_label", "drop_zone"))

    @property
    def min_target_confidence(self) -> float:
        return float(self.mission.custom_params.get("min_target_confidence", 0.55))

    @property
    def max_relook_rounds(self) -> int:
        return int(self.mission.custom_params.get("max_relook_rounds", 2))


class ReconConfirmDeliveryPlanner(PlannerPlugin):
    def get_config_model(self) -> type[ReconDeliveryPlannerConfig]:
        return ReconDeliveryPlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        ctx = _context(mission, kb, config)
        ready = [
            kb.drones[key] for key in mission.assigned_drone_ids
            if key in kb.drones and kb.drones[key].mission_ready
        ]
        if not ready:
            raise ValueError("没有待命的参与无人机")

        scouts, carriers = _split_roles(ready)
        area_items = [item for item in mission.items if item.kind == "area"]
        point_items = [item for item in mission.items if item.kind == "point"]
        if area_items and not scouts:
            raise ValueError("缺少搭载相机的搜索无人机")
        if point_items and not carriers:
            raise ValueError("缺少具备投送能力的物资投送无人机")

        assignments: dict[str, list[PlanNode]] = {drone.drone_id: [] for drone in ready}
        precomputed_routes: dict[str, list[Waypoint]] = {}

        def assign_search(scout: DroneState, item_id: str, polygon: list[XY], altitude: float) -> None:
            node, route = _search_node(scout, item_id, polygon, altitude, ctx)
            assignments[scout.drone_id].append(node)
            precomputed_routes[node.node_id] = route

        if len(area_items) == 1 and len(scouts) >= 2:
            # 单一大搜索区按净空面积智能切分给多架搜索机，并做匈牙利最优指派避免交叉。
            item = area_items[0]
            vertices = [(pt.x, pt.y) for pt in item.geometry]
            altitude = item.geometry[0].z
            sub_polys = partition_net_areas(vertices, len(scouts), ctx.shapes, altitude)
            if len(sub_polys) == len(scouts):
                for idx, (scout, poly) in enumerate(assign_scouts_to_polygons(scouts, sub_polys), 1):
                    assign_search(scout, f"{item.item_id}__part_{idx}", poly, altitude)
            else:
                assign_search(scouts[0], item.item_id, vertices, altitude)
        elif area_items:
            if len(area_items) == len(scouts):
                polys = [[(pt.x, pt.y) for pt in item.geometry] for item in area_items]
                poly_to_item = {tuple(polys[i]): area_items[i] for i in range(len(area_items))}
                for scout, poly in assign_scouts_to_polygons(scouts, polys):
                    item = poly_to_item[tuple(poly)]
                    assign_search(scout, item.item_id, poly, item.geometry[0].z)
            else:
                for item in area_items:
                    scout = min(scouts, key=lambda d: len(assignments[d.drone_id]))
                    poly = [(pt.x, pt.y) for pt in item.geometry]
                    assign_search(scout, item.item_id, poly, item.geometry[0].z)

        if point_items:
            # 若存在人工显式指定的投放点，直接按最小距离指派给投送机。
            for item in point_items:
                pt = item.geometry[0]
                carrier = min(
                    carriers,
                    key=lambda d: (len(assignments[d.drone_id]), hypot(d.pose.x - pt.x, d.pose.y - pt.y)),
                )
                drop_z = safe_hover_altitude(
                    (pt.x, pt.y), pt.z, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt, ctx.shapes, ctx.space,
                )
                assignments[carrier.drone_id].append(
                    _drop_node(carrier.drone_id, item.item_id, pt.model_copy(update={"z": drop_z}), ctx.options)
                )

        # 专职投送机在未发现目标前保持外围停机坪待命，只为已分配任务的无人机生成执行链。
        chains = {
            drone.drone_id: _build_chain(
                drone, assignments[drone.drone_id], ctx, _home(drone), precomputed_routes=precomputed_routes,
            )
            for drone in ready if assignments[drone.drone_id]
        }
        if area_items and ctx.options.max_static_relook_per_drone:
            _add_joint_static_relooks(scouts, area_items, assignments, chains, ctx, precomputed_routes)
        return PlanGraph(
            plan_id=uuid4().hex,
            nodes={node.node_id: node for chain in chains.values() for node in chain},
        )

    def replan(
        self,
        mission: MissionIR,
        kb: WorldKB,
        event: SystemEvent,
        active_graph: PlanGraph,
        config: BaseModel,
    ) -> GraphPatch | None:
        is_coverage_gap = event.event_type == "OPERATOR_INJECT" and event.payload.get("kind") == "coverage_gap"
        if event.event_type not in {"TARGET_DETECTED", "LOW_BATTERY", "DRONE_OFFLINE"} and not is_coverage_gap:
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
            return self._replan_recon_confirm_drop(ctx, event, active_graph, eligible, patch)
        if is_coverage_gap:
            return self._replan_coverage_gap(ctx, event, active_graph, eligible, patch)
        return self._replan_fault(ctx, event, active_graph, eligible, patch)

    def _replan_recon_confirm_drop(
        self,
        ctx: _PlanningContext,
        event: SystemEvent,
        active_graph: PlanGraph,
        eligible: list[DroneState],
        patch: GraphPatch,
    ) -> GraphPatch | None:
        scouts, carriers = _split_roles(eligible)
        if not carriers:
            return None

        # 防冲突锁 1：收集所有已投送或已在执行图中的目标 ID 与坐标，严禁对同一目标重复派单。
        scheduled_drop_ids, scheduled_drop_xy = _scheduled_drops(ctx, active_graph)
        # 防冲突锁 2：排除已执行或正在执行单架次投送的投送机。
        busy_carriers = {
            node.drone_id for node in active_graph.nodes.values()
            if node.skill_name == DROP_SKILL and node.status in (ACTIVE | {"SUCCEEDED"})
        } | set(ctx.kb.blackboard.get("cargo_drops", {}).keys())
        free_carriers = [c for c in carriers if c.drone_id not in busy_carriers]
        if not free_carriers:
            return None

        # 收集所有待派单的有效目标（事件指向的目标优先，并顺带检查积压未派单目标做全局最优匹配）。
        raw_targets = [
            target for target in ctx.kb.targets.values()
            if target.label == ctx.target_label
            and target.confidence >= ctx.min_target_confidence
            and target.target_id not in scheduled_drop_ids
            and not any(
                hypot(target.pose.x - sx, target.pose.y - sy) <= TARGET_DEDUP_RADIUS_M
                for sx, sy in scheduled_drop_xy
            )
        ]
        if not raw_targets:
            return None

        event_tid = event.payload.get("target_id")
        raw_targets.sort(key=lambda t: (0 if t.target_id == event_tid else 1, t.timestamp, t.target_id))
        pending_targets = []
        for target in raw_targets:
            if any(
                hypot(target.pose.x - kept.pose.x, target.pose.y - kept.pose.y) <= TARGET_DEDUP_RADIUS_M
                for kept in pending_targets
            ):
                continue
            pending_targets.append(target)

        # 用安全转场的等效航程为投送机和目标做最优指派。
        cost = np.zeros((len(free_carriers), len(pending_targets)), dtype=float)
        for ci, carrier in enumerate(free_carriers):
            for ti, target in enumerate(pending_targets):
                cost[ci, ti] = _transit_cost(
                    ctx, (carrier.pose.x, carrier.pose.y), (target.pose.x, target.pose.y), ctx.drop_altitude,
                )
        row_ind, col_ind = linear_sum_assignment(cost)

        # 记录当前已有跨机依赖指向的查证节点，避免抢占破坏已有等待链。
        active_confirms_by_target: dict[str, PlanNode] = {
            node.item_id[len("confirm:"):]: node
            for node in active_graph.nodes.values()
            if node.item_id and node.item_id.startswith("confirm:") and node.status in ACTIVE
        }
        scouts_with_confirm = {node.drone_id for node in active_confirms_by_target.values()}
        touched_scouts: set[str] = set()
        dispatched_carriers: set[str] = set()
        modified = False

        for ci, ti in zip(row_ind, col_ind):
            carrier = free_carriers[int(ci)]
            if carrier.drone_id in touched_scouts | scouts_with_confirm:
                continue
            target = pending_targets[int(ti)]
            target_xy = (target.pose.x, target.pose.y)
            try:
                drop_z = safe_hover_altitude(
                    target_xy, ctx.drop_altitude, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt,
                    ctx.shapes, ctx.space,
                )
            except ValueError:
                continue

            drop_point = PointENU(x=target_xy[0], y=target_xy[1], z=drop_z)
            drop_node = _drop_node(carrier.drone_id, f"drop:{target.target_id}", drop_point, ctx.options)
            already_confirmed = target.confirmed or f"confirm:{target.target_id}" in ctx.kb.completed_items
            existing_confirm = active_confirms_by_target.get(target.target_id)
            if already_confirmed or existing_confirm is not None:
                confirms = [existing_confirm] if existing_confirm is not None and not already_confirmed else []
                try:
                    carrier_chain = _carrier_delivery_chain(carrier, drop_node, confirms, ctx, active_graph)
                except ValueError:
                    continue
            else:
                discoverer = target.discovered_by or event.payload.get("drone_id")
                available_scouts = [
                    scout for scout in scouts if scout.drone_id != carrier.drone_id
                    and scout.drone_id not in (touched_scouts | busy_carriers | dispatched_carriers)
                ]
                available_scouts.sort(key=lambda s: (
                    s.drone_id in scouts_with_confirm, s.drone_id != discoverer,
                    hypot(s.pose.x - target_xy[0], s.pose.y - target_xy[1]),
                ))
                for scout in available_scouts:
                    confirm_node = _build_confirm_node(scout.drone_id, target.target_id, target_xy, ctx)
                    if confirm_node is None:
                        continue
                    try:
                        carrier_chain = _carrier_delivery_chain(carrier, drop_node, [confirm_node], ctx, active_graph)
                    except ValueError:
                        continue
                    # 两条接入链均可行后才提交，避免投送机无法抵达却抢占搜索。
                    if _splice_scout_confirm(patch, active_graph, scout, confirm_node, ctx):
                        touched_scouts.add(scout.drone_id)
                        scouts_with_confirm.add(scout.drone_id)
                        break
                else:
                    continue
            carrier_affected = _affected(active_graph, carrier.drone_id)
            _replace(patch, carrier.drone_id, carrier_affected, carrier_chain)
            dispatched_carriers.add(carrier.drone_id)
            modified = True

        return patch if modified else None

    def _replan_coverage_gap(
        self,
        ctx: _PlanningContext,
        event: SystemEvent,
        active_graph: PlanGraph,
        eligible: list[DroneState],
        patch: GraphPatch,
    ) -> GraphPatch | None:
        round_no = int(event.payload.get("round", 1))
        if round_no > ctx.max_relook_rounds:
            return None
        scouts, _ = _split_roles(eligible)
        if not scouts:
            return None

        area_id = event.payload.get("area_id")
        area_item = next(
            (item for item in ctx.mission.items if item.kind == "area" and item.item_id == area_id),
            None,
        )
        if area_item is not None:
            vertices = [(pt.x, pt.y) for pt in area_item.geometry]
            altitude = area_item.geometry[0].z
        else:
            raw_poly = ctx.kb.blackboard.get("task_area_polygons", {}).get(area_id)
            if not raw_poly or len(raw_poly) < 3:
                return None
            vertices = [(float(x), float(y)) for x, y in raw_poly]
            altitude = ctx.search_altitude

        covered_cells = ctx.kb.blackboard.get("covered_cells", [])
        cell_size = float(ctx.kb.blackboard.get("coverage_cell_size_m", 0.5))
        uncovered = find_runtime_uncovered_cells(
            vertices, covered_cells, cell_size, ctx.shapes, grid_step_m=ctx.options.visibility_grid_step_m,
        )
        if uncovered.size == 0:
            return None

        viewpoints = plan_relook_viewpoints(
            uncovered,
            altitude,
            ctx.options,
            ctx.shapes,
            ctx.space(altitude),
            grid_step_m=ctx.options.visibility_grid_step_m,
            min_cluster_cells=2,
            max_viewpoints=ctx.options.max_runtime_relook_points,
            max_alt=ctx.mission.frame.max_alt,
            space_at_alt=ctx.space,
        )
        if not viewpoints:
            return None

        # 优先调度没有正在执行跨机查证依赖的搜索机执行盲区补看。
        scouts_with_confirm = {
            node.drone_id for node in active_graph.nodes.values()
            if node.item_id and node.item_id.startswith("confirm:") and node.status in ACTIVE
        }
        pool = [s for s in scouts if s.drone_id not in scouts_with_confirm] or scouts

        grouped: dict[str, list[PlanNode]] = {s.drone_id: [] for s in pool}
        for idx, vp in enumerate(viewpoints, 1):
            chosen = min(
                pool,
                key=lambda s: (
                    len(_active_task_nodes(active_graph, s.drone_id)) + len(grouped[s.drone_id]),
                    hypot(s.pose.x - vp.x, s.pose.y - vp.y),
                ),
            )
            grouped[chosen.drone_id].append(
                _relook_node(chosen.drone_id, f"relook:{area_id}:{round_no}:{idx}", vp, ctx.options)
            )

        modified = False
        for scout in pool:
            new_relooks = grouped[scout.drone_id]
            if not new_relooks:
                continue
            if _append_scout_tasks(patch, active_graph, scout, new_relooks, ctx):
                modified = True
        return patch if modified else None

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

        failed_drone = ctx.kb.drones[source]
        retreat = _build_chain(failed_drone, [], ctx, _home(failed_drone, active_graph)) if low_battery else []
        _replace(patch, source, affected, retreat)

        other_items = {
            node.item_id for node in active_graph.nodes.values()
            if node.drone_id != source and node.status in ACTIVE
        }
        pending = [
            node for node in affected
            if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL, DROP_SKILL}
            and node.item_id not in ctx.kb.completed_items
            and node.item_id not in other_items
        ]
        if not pending:
            return patch

        survivors = [d for d in eligible if d.drone_id != source]
        scouts, carriers = _split_roles(survivors)

        # 分别按角色移交侦察/查证/补看与投送任务，并修复跨机查证依赖指向。
        scout_tasks = [n for n in pending if n.skill_name in {SEARCH_SKILL, INSPECT_SKILL}]
        drop_tasks = [n for n in pending if n.skill_name == DROP_SKILL]

        if scout_tasks and scouts:
            # 选择负载最轻的健康搜索机接管全部未完侦察任务。
            chosen_scout = min(scouts, key=lambda s: len(_active_task_nodes(active_graph, s.drone_id)))
            old_confirm_ids = {
                n.node_id for n in scout_tasks if n.item_id and n.item_id.startswith("confirm:")
            }
            reassigned: list[PlanNode] = []
            confirm_remap: dict[str, str] = {}
            for task in scout_tasks:
                cloned = _node(chosen_scout.drone_id, task.skill_name, dict(task.skill_params), task.item_id)
                if task.node_id in old_confirm_ids:
                    confirm_remap[task.node_id] = cloned.node_id
                reassigned.append(cloned)
            if _append_scout_tasks(patch, active_graph, chosen_scout, reassigned, ctx) and confirm_remap:
                # 若有等待中的投送机依赖了故障侦察机的查证节点，同步改写其 depends_on。
                for node in active_graph.nodes.values():
                    if node.status in {"PENDING", "READY"} and any(dep in confirm_remap for dep in node.depends_on):
                        updated = node.model_copy(
                            deep=True,
                            update={"depends_on": [confirm_remap.get(dep, dep) for dep in node.depends_on]},
                        )
                        patch.upsert_nodes.append(updated)

        if drop_tasks and carriers:
            busy_carriers = {
                node.drone_id for node in active_graph.nodes.values()
                if node.drone_id != source and node.skill_name == DROP_SKILL and node.status in (ACTIVE | {"SUCCEEDED"})
            } | set(ctx.kb.blackboard.get("cargo_drops", {}).keys())
            free_carriers = [c for c in carriers if c.drone_id not in busy_carriers]
            for task, carrier in zip(drop_tasks, free_carriers):
                # 兼容旧图链头上的查证依赖，移交后仍只约束投送动作。
                old_chain_deps = dict.fromkeys(
                    dep for node in affected if node.skill_name != DROP_SKILL or node.node_id == task.node_id
                    for dep in node.depends_on
                    if dep in active_graph.nodes
                    and active_graph.nodes[dep].drone_id != source
                    and active_graph.nodes[dep].status in ACTIVE
                    and (active_graph.nodes[dep].item_id or "").startswith("confirm:")
                )
                cloned = _node(carrier.drone_id, DROP_SKILL, dict(task.skill_params), task.item_id)
                try:
                    chain = _carrier_delivery_chain(
                        carrier, cloned, [active_graph.nodes[dep] for dep in old_chain_deps], ctx, active_graph,
                    )
                except ValueError:
                    continue
                _replace(patch, carrier.drone_id, _affected(active_graph, carrier.drone_id), chain)

        return patch


def _context(mission: MissionIR, kb: WorldKB, config: BaseModel) -> _PlanningContext:
    obstacles = mission.custom_params.get("obstacles", [])
    options = ReconDeliveryPlannerConfig.model_validate(config.model_dump())
    return _PlanningContext(mission, kb, options, obstacles, obstacle_shapes(obstacles))


def _split_roles(drones: list[DroneState]) -> tuple[list[DroneState], list[DroneState]]:
    """完全基于遥测载荷与能力区分搜索机与投送机，严禁硬编码无人机命名。"""
    carriers = [
        d for d in drones if CARGO_PAYLOAD in d.payloads and DROP_SKILL in d.capabilities
    ]
    carrier_ids = {d.drone_id for d in carriers}
    scouts = [
        d for d in drones if CAMERA_PAYLOAD in d.payloads and d.drone_id not in carrier_ids
    ]
    if not scouts:
        scouts = [d for d in drones if CAMERA_PAYLOAD in d.payloads]
    return scouts, carriers


def _add_joint_static_relooks(
    scouts: list[DroneState],
    areas: list[SpatialTaskItem],
    assignments: dict[str, list[PlanNode]],
    chains: dict[str, list[PlanNode]],
    ctx: _PlanningContext,
    precomputed_routes: dict[str, list[Waypoint]],
) -> None:
    routes: dict[str, list[Waypoint]] = {}
    heights: dict[str, list[float]] = {}
    last_scan: dict[str, int] = {}
    for scout in scouts:
        drone_id = scout.drone_id
        chain = chains.get(drone_id, [])
        scan_indices = [index for index, node in enumerate(chain) if node.skill_name == SEARCH_SKILL]
        if not scan_indices:
            continue
        last_scan[drone_id] = scan_indices[-1]
        routes[drone_id], heights[drone_id] = _initial_scan_route(
            scout, chain[:scan_indices[-1] + 1], precomputed_routes,
        )
    if not routes:
        return

    altitude = min(area.geometry[0].z for area in areas)
    occluded = find_joint_static_occluded_cells(
        [[(point.x, point.y) for point in area.geometry] for area in areas],
        list(routes.values()), altitude, ctx.options, ctx.shapes,
        grid_step_m=ctx.options.visibility_grid_step_m, route_altitudes=list(heights.values()),
    )
    viewpoints = plan_relook_viewpoints(
        occluded,
        altitude,
        ctx.options,
        ctx.shapes,
        ctx.space(altitude),
        grid_step_m=ctx.options.visibility_grid_step_m,
        min_cluster_cells=2,
        max_viewpoints=len(scouts) * ctx.options.max_static_relook_per_drone,
        max_alt=ctx.mission.frame.max_alt,
        space_at_alt=ctx.space,
    )
    grouped: dict[str, list[RelookViewpoint]] = {drone_id: [] for drone_id in routes}
    for vp in viewpoints:
        drone_id = min(routes, key=lambda key: (
            len(assignments[key]) + len(grouped[key]),
            hypot(routes[key][-1].xy[0] - vp.x, routes[key][-1].xy[1] - vp.y),
        ))
        grouped[drone_id].append(vp)

    for scout in scouts:
        drone_id = scout.drone_id
        pending = grouped.get(drone_id)
        if not pending:
            continue
        chain = chains[drone_id]
        anchor = chain[last_scan[drone_id]]
        x, y = routes[drone_id][-1].xy
        start = PointENU(x=x, y=y, z=heights[drone_id][-1], yaw=routes[drone_id][-1].yaw)
        tasks: list[PlanNode] = []
        # 分配完成后，各机从自己的扫描终点按最近邻访问补看点。
        while pending:
            index = min(range(len(pending)), key=lambda idx: hypot(pending[idx].x - x, pending[idx].y - y))
            vp = pending.pop(index)
            tasks.append(_relook_node(drone_id, f"relook_init:{anchor.item_id}:{len(tasks) + 1}", vp, ctx.options))
            x, y = vp.x, vp.y
        remaining = [task for task in assignments[drone_id] if task.skill_name == DROP_SKILL]
        airborne = scout.model_copy(update={"status": "HOVERING", "pose": start})
        suffix = _build_chain(airborne, [*tasks, *remaining], ctx, _home(scout))
        suffix[0].depends_on = [anchor.node_id]
        chains[drone_id] = [*chain[:last_scan[drone_id] + 1], *suffix]


def _initial_scan_route(
    scout: DroneState, chain: list[PlanNode], precomputed_routes: dict[str, list[Waypoint]],
) -> tuple[list[Waypoint], list[float]]:
    position = (scout.pose.x, scout.pose.y)
    route = [Waypoint(position, scout.pose.yaw or 0.0)]
    heights = [scout.pose.z]
    for node in chain:
        params = node.skill_params
        if node.skill_name == "TAKEOFF":
            route.append(route[-1])
            heights.append(params["altitude"])
        elif node.skill_name == "GOTO":
            route.append(Waypoint((params["x"], params["y"]), params["yaw"]))
            heights.append(params["z"])
        elif node.skill_name == SEARCH_SKILL:
            sweep = precomputed_routes[node.node_id]
            route.extend(sweep)
            heights.extend([params["altitude"]] * len(sweep))
    return route, heights


def _search_node(
    scout: DroneState, item_id: str, polygon: list[XY], altitude: float, ctx: _PlanningContext,
) -> tuple[PlanNode, list[Waypoint]]:
    options = SearchParams(
        **ctx.options.model_dump(include=set(CameraScanConfig.model_fields)),
        polygon=polygon,
        altitude=altitude,
        speed=ctx.options.speed,
        obstacles=ctx.obstacles,
        geofence_polygon=ctx.mission.frame.geofence_polygon,
        no_fly_zones=ctx.zones,
    )
    options, route = efficient_search_route(options, (scout.pose.x, scout.pose.y), _home(scout))
    return _node(scout.drone_id, SEARCH_SKILL, options.model_dump(), item_id), route


def _relook_node(
    drone_id: str, item_id: str, vp: RelookViewpoint, options: ReconDeliveryPlannerConfig,
) -> PlanNode:
    point = PointENU(x=vp.x, y=vp.y, z=vp.z, yaw=vp.yaw)
    return _node(
        drone_id,
        INSPECT_SKILL,
        {
            "point": point.model_dump(exclude_none=True),
            "hover_sec": options.relook_hover_sec,
            "speed": options.speed,
        },
        item_id,
    )


def _build_confirm_node(
    drone_id: str, target_id: str, target_xy: XY, ctx: _PlanningContext,
) -> PlanNode | None:
    try:
        confirm_z = safe_hover_altitude(
            target_xy, ctx.confirm_altitude, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt,
            ctx.shapes, ctx.space,
        )
    except ValueError:
        return None
    point = PointENU(x=target_xy[0], y=target_xy[1], z=confirm_z)
    return _node(
        drone_id,
        INSPECT_SKILL,
        {
            "point": point.model_dump(exclude_none=True),
            "hover_sec": ctx.options.confirm_hover_sec,
            "speed": ctx.options.speed,
            "target_id": target_id,
        },
        f"confirm:{target_id}",
    )


def _drop_node(drone_id: str, item_id: str, point: PointENU, options: ReconDeliveryPlannerConfig) -> PlanNode:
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


def _carrier_delivery_chain(
    carrier: DroneState, drop: PlanNode, confirmations: list[PlanNode],
    ctx: _PlanningContext, graph: PlanGraph,
) -> list[PlanNode]:
    standby_alt = None
    if confirmations:
        confirm_z = max(float(node.skill_params["point"]["z"]) for node in confirmations)
        drop_z = float(drop.skill_params["point"]["z"])
        standby_alt = min(ctx.mission.frame.max_alt, max(confirm_z + 2.0, ctx.options.takeoff_altitude, drop_z))
        if standby_alt <= confirm_z:
            raise ValueError("场地限高不足以分隔查证与投送待命高度")
    chain = _build_chain(carrier, [drop], ctx, _home(carrier, graph), standby_alt=standby_alt)
    drop_node = next(node for node in chain if node.skill_name == DROP_SKILL)
    # 进场航段可以与查证并行，只有投送指令需要等查证成功。
    drop_node.depends_on.extend(node.node_id for node in confirmations)
    return chain


def _scheduled_drops(ctx: _PlanningContext, active_graph: PlanGraph) -> tuple[set[str], list[XY]]:
    ids: set[str] = set()
    coords: list[XY] = []
    for item_id in ctx.kb.completed_items:
        if item_id.startswith("drop:"):
            ids.add(item_id[len("drop:"):])
    for node in active_graph.nodes.values():
        if node.item_id and node.item_id.startswith("drop:") and node.status in (ACTIVE | {"SUCCEEDED"}):
            ids.add(node.item_id[len("drop:"):])
            pt = node.skill_params.get("point")
            if isinstance(pt, dict) and "x" in pt and "y" in pt:
                coords.append((float(pt["x"]), float(pt["y"])))
    for tid in ids:
        target = ctx.kb.targets.get(tid)
        if target is not None:
            coords.append((target.pose.x, target.pose.y))
    return ids, coords


def _transit_cost(ctx: _PlanningContext, start: XY, goal: XY, alt: float) -> float:
    try:
        cruise, route = _safe_transit(ctx, start, goal, alt)
    except ValueError:
        return hypot(goal[0] - start[0], goal[1] - start[1]) + 1000.0
    return route_length(route, start=start) + 2.5 * (cruise - alt)


def _ordered_active_nodes(graph: PlanGraph, drone_id: str) -> list[PlanNode]:
    active = [n for n in graph.nodes.values() if n.drone_id == drone_id and n.status in ACTIVE]
    by_id = {n.node_id: n for n in active}
    ordered: list[PlanNode] = []
    visited: set[str] = set()

    def visit(node: PlanNode) -> None:
        if node.node_id in visited:
            return
        for dep in node.depends_on:
            if dep in by_id:
                visit(by_id[dep])
        visited.add(node.node_id)
        ordered.append(node)

    for node in active:
        visit(node)
    return ordered


def _active_task_nodes(graph: PlanGraph, drone_id: str) -> list[PlanNode]:
    return [
        node for node in _ordered_active_nodes(graph, drone_id)
        if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL, DROP_SKILL}
    ]


def _splice_scout_confirm(
    patch: GraphPatch,
    active_graph: PlanGraph,
    scout: DroneState,
    confirm_node: PlanNode,
    ctx: _PlanningContext,
) -> bool:
    """将查证节点插入搜索机执行链，同时绝不删除已被其他无人机依赖的现有活跃查证节点。"""
    ordered = _ordered_active_nodes(active_graph, scout.drone_id)
    confirm_indices = [
        i for i, node in enumerate(ordered) if node.item_id and node.item_id.startswith("confirm:")
    ]
    if not confirm_indices:
        remaining = [
            node for node in ordered
            if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL} and node.item_id not in ctx.kb.completed_items
        ]
        try:
            chain = _build_chain(scout, [confirm_node, *remaining], ctx, _home(scout, active_graph))
        except ValueError:
            return False
        _replace(patch, scout.drone_id, ordered, chain)
        return True

    # 若该搜索机已有活跃查证节点，保留至最后一个查证节点不变，仅替换其后的航段。
    anchor = ordered[confirm_indices[-1]]
    tail_affected = ordered[confirm_indices[-1] + 1:]
    remaining = [
        node for node in tail_affected
        if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL} and node.item_id not in ctx.kb.completed_items
    ]
    anchor_pt = PointENU.model_validate(anchor.skill_params["point"])
    virtual_scout = scout.model_copy(deep=True, update={"status": "HOVERING", "pose": anchor_pt})
    try:
        chain = _build_chain(virtual_scout, [confirm_node, *remaining], ctx, _home(scout, active_graph))
    except ValueError:
        return False
    chain[0].depends_on = [anchor.node_id]
    _replace(patch, scout.drone_id, tail_affected, chain)
    return True


def _append_scout_tasks(
    patch: GraphPatch,
    active_graph: PlanGraph,
    scout: DroneState,
    new_tasks: list[PlanNode],
    ctx: _PlanningContext,
) -> bool:
    """把盲区补看或故障接管任务无损接入搜索机队列末尾（RTL 之前）。"""
    ordered = _ordered_active_nodes(active_graph, scout.drone_id)
    confirm_indices = [
        i for i, node in enumerate(ordered) if node.item_id and node.item_id.startswith("confirm:")
    ]
    if not confirm_indices:
        existing = [
            node for node in ordered
            if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL} and node.item_id not in ctx.kb.completed_items
        ]
        try:
            chain = _build_chain(scout, [*existing, *new_tasks], ctx, _home(scout, active_graph))
        except ValueError:
            return False
        _replace(patch, scout.drone_id, ordered, chain)
        return True

    anchor = ordered[confirm_indices[-1]]
    tail_affected = ordered[confirm_indices[-1] + 1:]
    existing = [
        node for node in tail_affected
        if node.skill_name in {SEARCH_SKILL, INSPECT_SKILL} and node.item_id not in ctx.kb.completed_items
    ]
    anchor_pt = PointENU.model_validate(anchor.skill_params["point"])
    virtual_scout = scout.model_copy(deep=True, update={"status": "HOVERING", "pose": anchor_pt})
    try:
        chain = _build_chain(virtual_scout, [*existing, *new_tasks], ctx, _home(scout, active_graph))
    except ValueError:
        return False
    chain[0].depends_on = [anchor.node_id]
    _replace(patch, scout.drone_id, tail_affected, chain)
    return True


def _safe_transit(ctx: _PlanningContext, start: XY, goal: XY, preferred_alt: float) -> tuple[float, list[Waypoint]]:
    return efficient_transit(
        start, goal, preferred_alt, ctx.mission.frame.max_alt,
        ctx.shapes, ctx.options.obstacle_clearance_m, ctx.space,
    )


def _build_chain(
    drone: DroneState, tasks: list[PlanNode], ctx: _PlanningContext, home: XY | None,
    *, standby_alt: float | None = None,
    precomputed_routes: dict[str, list[Waypoint]] | None = None,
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

    def approach(destination: XY, target_height: float, *, descend: bool = False) -> None:
        nonlocal position, altitude
        cruise, route = _safe_transit(ctx, position, destination, max(altitude, target_height))
        if cruise > altitude + 1e-3:
            nodes.append(_node(drone_id, "GOTO", goto_params(Waypoint(position, route[0].yaw), cruise, options.speed)))
        if position != destination:
            nodes.extend(_node(drone_id, "GOTO", goto_params(wp, cruise, options.speed)) for wp in route)
        position = destination
        altitude = cruise
        if descend and cruise > target_height + 1e-3:
            if not ctx.space(target_height).allows(destination, destination):
                raise ValueError(f"扫描起点无法安全下降到 {target_height:g} 米：{destination}")
            # 到达扫描起点正上方后垂直下降，避免首个扫描微步斜穿障碍。
            nodes.append(_node(drone_id, "GOTO", goto_params(route[-1], target_height, options.speed)))
            altitude = target_height

    for task in tasks:
        params = dict(task.skill_params)
        if task.skill_name == SEARCH_SKILL:
            search = SearchParams.model_validate(params)
            route = (
                sweep_route(search, search_space(search))
                if precomputed_routes is None else precomputed_routes[task.node_id]
            )
            progress = ctx.kb.partial_progress.get(task.item_id)
            offset = progress.completed_steps if progress is not None else 0
            if offset >= len(route):
                continue
            params["entry_xy"] = route[0].xy
            approach(route[offset].xy, search.altitude, descend=True)
            position, altitude = route[-1].xy, search.altitude
            # 初始链保留搜索节点 ID，联合视野可直接复用已验证的航线。
            if precomputed_routes is not None:
                nodes.append(task.model_copy(update={"skill_params": params}))
            else:
                nodes.append(_node(drone_id, SEARCH_SKILL, params, task.item_id))
        elif task.skill_name == INSPECT_SKILL:
            point = PointENU.model_validate(params["point"])
            approach((point.x, point.y), point.z)
            # 保留调用方指定的 node_id，确保跨机 depends_on 引用与节点 ID 严格一致。
            nodes.append(PlanNode(
                node_id=task.node_id, drone_id=drone_id, skill_name=INSPECT_SKILL,
                skill_params=params, item_id=task.item_id,
            ))
            position, altitude = (point.x, point.y), point.z
        elif task.skill_name == DROP_SKILL:
            point = PointENU.model_validate(params["point"])
            drop_z = safe_hover_altitude(
                (point.x, point.y), point.z, ctx.mission.frame.min_alt, ctx.mission.frame.max_alt, ctx.shapes, ctx.space,
            )
            approach((point.x, point.y), max(drop_z, standby_alt) if standby_alt is not None else drop_z)
            params["point"] = point.model_copy(update={"z": drop_z}).model_dump(exclude_none=True)
            nodes.append(PlanNode(
                node_id=task.node_id, drone_id=drone_id, skill_name=DROP_SKILL,
                skill_params=params, item_id=task.item_id,
            ))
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

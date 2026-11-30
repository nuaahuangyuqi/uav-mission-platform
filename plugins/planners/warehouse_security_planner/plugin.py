from math import hypot
from uuid import uuid4

from pydantic import BaseModel, ConfigDict, Field
from shapely.geometry import Polygon, box

from ump.core.models import GraphPatch, MissionIR, PlanGraph, PlanNode, SystemEvent, WorldKB
from ump.core.validator import ACTIVE_STATUSES
from ump.interfaces import PlannerPlugin

PATROL_CLEARANCE = 0.75


class WarehousePlannerConfig(BaseModel):
    model_config = ConfigDict(title="分区巡检规划参数", allow_inf_nan=False)

    line_spacing: float = Field(default=2.5, gt=0, title="航带间距（米）")
    transit_offset: float = Field(default=0.8, gt=0, title="进出场高度余量（米）")
    transit_spacing: float = Field(default=0.5, gt=0, title="机间进出场错层（米）")


class WarehouseSecurityPlanner(PlannerPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return WarehousePlannerConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        options = WarehousePlannerConfig.model_validate(config.model_dump())
        drone_ids = list(dict.fromkeys(mission.assigned_drone_ids))
        warehouse = Polygon(mission.custom_params["warehouse_polygon"])
        altitude = float(mission.custom_params["patrol_altitude"])
        speed = float(mission.custom_params["patrol_speed"])
        if any(
            (obstacle.get("height") is None or obstacle["height"] + 0.35 > altitude)
            and warehouse.intersects(Polygon(obstacle["polygon"]))
            for obstacle in mission.custom_params.get("obstacles", [])
        ):
            raise ValueError("巡检高度须比区内障碍物高至少 0.35 米")
        parts = _partition(warehouse, len(drone_ids))
        centers = [part.representative_point() for part in parts]
        assignments = {}
        available = set(range(len(parts)))
        # 优先保留最近的进场配对，使预设机群从各自停机坪直进本列分区。
        distances = sorted(
            (hypot(kb.drones[key].pose.x - center.x, kb.drones[key].pose.y - center.y), index, part_index)
            for index, key in enumerate(drone_ids) for part_index, center in enumerate(centers)
        )
        for _, index, part_index in distances:
            if index not in assignments and part_index in available:
                assignments[index] = part_index
                available.remove(part_index)
        nodes: dict[str, PlanNode] = {}
        item = mission.items[0]
        for index, drone_id in enumerate(drone_ids):
            if set(item.required_payloads) - set(kb.drones[drone_id].payloads):
                raise ValueError(f"{drone_id} 缺少仓库巡检所需载荷")
            height = _transit_height(altitude, index, options)
            if height > mission.frame.max_alt:
                raise ValueError("场地限高不足以安排全机群错层进出场")
            part_index = assignments[index]
            entry = centers[part_index]
            takeoff, arrival, patrol = (f"{drone_id}:{step}" for step in ("takeoff", "entry", "patrol"))
            chain = [
                PlanNode(node_id=takeoff, drone_id=drone_id, skill_name="TAKEOFF",
                         skill_params={"altitude": height}, repeat_in_loop=False),
                PlanNode(node_id=arrival, drone_id=drone_id, skill_name="GOTO", depends_on=[takeoff],
                         skill_params={"x": entry.x, "y": entry.y, "z": height, "speed": speed},
                         repeat_in_loop=False),
                PlanNode(node_id=patrol, drone_id=drone_id, skill_name="PATROL_AREA", depends_on=[arrival],
                         loop_target_node_id=patrol, item_id=f"{item.item_id}__part_{index + 1}", skill_params={
                             "polygon": list(parts[part_index].exterior.coords)[:-1], "altitude": altitude,
                             "speed": speed, "line_spacing": options.line_spacing,
                             "geofence_polygon": mission.frame.geofence_polygon,
                         }),
            ]
            nodes.update((node.node_id, node) for node in chain)
        return PlanGraph(plan_id=uuid4().hex, nodes=nodes)

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        cutoff = event.event_type == "GOAL_ACHIEVED" and kb.elapsed_sec >= mission.custom_params["patrol_duration_sec"]
        if not cutoff and event.event_type != "LOW_BATTERY":
            return None
        options = WarehousePlannerConfig.model_validate(config.model_dump())
        altitude = float(mission.custom_params["patrol_altitude"])
        patch = GraphPatch(base_version=active_graph.version)
        for index, drone_id in enumerate(dict.fromkeys(mission.assigned_drone_ids)):
            if not cutoff and drone_id != event.payload.get("drone_id", event.source):
                continue
            drone = kb.drones[drone_id]
            if drone.status in {"OFFLINE", "FAULT", "MANUAL"}:
                continue
            rtl = f"{drone_id}:rtl"
            if rtl in active_graph.nodes:
                continue
            for node in active_graph.nodes.values():
                if node.drone_id != drone_id:
                    continue
                if node.status in ACTIVE_STATUSES:
                    patch.remove_node_ids.append(node.node_id)
                if node.status == "RUNNING":
                    patch.cancel_drone_ids.append(drone_id)
                # 正在运行的节点会留在图中作为抢占历史，和已完成节点一样要解除回环。
                if node.loop_target_node_id is not None and node.status not in {"PENDING", "READY"}:
                    patch.loop_target_updates[node.node_id] = None
            patch.upsert_nodes.extend([
                PlanNode(node_id=rtl, drone_id=drone_id, skill_name="RTL", repeat_in_loop=False,
                         skill_params={"return_altitude": _transit_height(altitude, index, options)}),
                PlanNode(node_id=f"{drone_id}:land", drone_id=drone_id, skill_name="LAND",
                         depends_on=[rtl], repeat_in_loop=False),
            ])
        return patch if patch.upsert_nodes else None


def _transit_height(altitude: float, index: int, options: WarehousePlannerConfig) -> float:
    return altitude + options.transit_offset + index * options.transit_spacing


def _partition(warehouse: Polygon, count: int) -> list[Polygon]:
    if count < 1:
        raise ValueError("仓库巡检至少需要一架无人机")
    if count == 1:
        parts = [warehouse]
    else:
        south_count = count // 2
        south, north = _split(warehouse, south_count / count, axis=1)
        parts = []
        for band, columns in ((south, south_count), (north, count - south_count)):
            for remaining in range(columns, 1, -1):
                left, band = _split(band, 1 / remaining, axis=0)
                parts.append(left)
            parts.append(band)
    # 扫线走到分区边缘。各区各自内缩，邻机在同一巡检高度也有水平间隔。
    parts = [part.buffer(-PATROL_CLEARANCE, join_style="mitre") for part in parts]
    if any(part.is_empty for part in parts):
        raise ValueError("巡检区域过窄，无法给各机分区保留净空")
    return parts


def _split(area: Polygon, fraction: float, *, axis: int) -> tuple[Polygon, Polygon]:
    min_x, min_y, max_x, max_y = area.bounds
    low, high = area.bounds[axis], area.bounds[axis + 2]
    target = area.area * fraction
    for _ in range(24):
        cut = (low + high) / 2
        lower_box = box(min_x, min_y, cut, max_y) if axis == 0 else box(min_x, min_y, max_x, cut)
        lower = area.intersection(lower_box)
        if lower.area < target:
            low = cut
        else:
            high = cut
    return lower, area.difference(lower_box)

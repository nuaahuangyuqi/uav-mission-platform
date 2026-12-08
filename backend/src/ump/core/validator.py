import math
from collections.abc import Iterable, Iterator, Mapping
from copy import deepcopy
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, computed_field
from shapely.geometry import LineString, Point, Polygon
from shapely.geometry.base import BaseGeometry

from ump.interfaces import L0_REQUIRED_SKILLS, SkillPlugin

from .models import DroneState, FrameConfig, MissionIR, PartialProgress, PlanGraph, PlanNode, PointENU, SpatialTaskItem, WorldKB
from .registry import PluginRegistry

ACTIVE_STATUSES = {"PENDING", "READY", "RUNNING"}
UNAVAILABLE_DRONE_STATES = {"OFFLINE", "FAULT", "MANUAL"}
Capability = Literal["native", "fallback"]
XY = tuple[float, float]


class ValidationIssue(BaseModel):
    code: str
    location: str
    message: str


class ValidationResult(BaseModel):
    issues: list[ValidationIssue] = Field(default_factory=list)
    skill_mapping: dict[str, dict[str, Capability]] = Field(default_factory=dict)

    @computed_field
    @property
    def ok(self) -> bool:
        return not self.issues

    def add(self, code: str, location: str, message: str) -> None:
        self.issues.append(ValidationIssue(code=code, location=location, message=message))


@dataclass
class _FlightArea:
    fence: Polygon | None
    no_fly_zones: list[Polygon]

    def check_geometry(self, geom: BaseGeometry, location: str, result: ValidationResult) -> None:
        if self.fence is not None and not self.fence.covers(geom):
            result.add("OUTSIDE_GEOFENCE", location, "几何范围超出电子围栏")
        if any(zone.intersects(geom) for zone in self.no_fly_zones):
            result.add("INSIDE_NO_FLY_ZONE", location, "几何范围与禁飞区相交")

    def check_segment(self, start: XY, end: XY, location: str, result: ValidationResult) -> None:
        if start == end:
            return
        segment = LineString([start, end])
        if self.fence is not None and not self.fence.covers(segment):
            result.add("SEGMENT_OUTSIDE_GEOFENCE", location, "航段穿出电子围栏")
        if any(zone.intersects(segment) for zone in self.no_fly_zones):
            result.add("SEGMENT_IN_NO_FLY_ZONE", location, "航段与禁飞区相交")


class Validator:
    def __init__(self, registry: PluginRegistry) -> None:
        self._registry = registry

    def validate_mission(
        self, mission: MissionIR, kb: WorldKB, required_skills: Iterable[str] = (), *, in_flight: bool = False,
    ) -> ValidationResult:
        result = ValidationResult()
        static_area = _flight_area(mission.frame, result)
        area = _FlightArea(
            static_area.fence, static_area.no_fly_zones + _no_fly_zones(kb.dynamic_nfz, "kb.dynamic_nfz", result),
        )
        payloads = set()
        skills = set(required_skills)
        item_requirements = []
        for item in mission.items:
            item_skills: set[str] = set()
            _add_required_skills(item.metadata, item.item_id, item_skills, result)
            value = item.metadata.get("native_skill")
            native = value if isinstance(value, str) and value else None
            if native:
                item_skills.add(native)
            item_requirements.append((item, item_skills, native))
            skills.update(item_skills)
            payloads.update(item.required_payloads)
            _check_task_geometry(item, mission.frame, area, result)
        _add_required_skills(mission.custom_params, "custom_params", skills, result)

        available_payloads = set()
        if not mission.assigned_drone_ids:
            result.add("NO_ASSIGNED_DRONES", "assigned_drone_ids", "至少分配一架无人机")
        for drone_id in mission.assigned_drone_ids:
            drone = kb.drones.get(drone_id)
            if not in_flight and (drone is None or not drone.mission_ready):
                result.add("DRONE_NOT_IDLE", drone_id, "无人机须在线且待命，已悬停的无人机可手动恢复待命")
            if drone is None or (drone.status in UNAVAILABLE_DRONE_STATES if in_flight else drone.status == "OFFLINE"):
                continue
            if not in_flight and (not math.isfinite(drone.battery_pct) or drone.battery_pct < 25.0):
                result.add("LOW_BATTERY", drone_id, "起飞电量须达到 25%")
            if not in_flight:
                pose = drone.pose
                if all(math.isfinite(value) for value in (pose.x, pose.y, pose.z)):
                    static_area.check_geometry(Point(pose.x, pose.y), f"{drone_id}.pose", result)
                else:
                    result.add("NON_FINITE", f"{drone_id}.pose", "无人机位置含 NaN/Inf")
            available_payloads.update(drone.payloads)
            result.skill_mapping[drone_id] = {
                name: capability
                for name in sorted(skills)
                if (capability := self._capability(name, drone)) is not None
            }

        if in_flight and not result.skill_mapping:
            result.add("NO_AVAILABLE_DRONES", "assigned_drone_ids", "当前机群无可执行任务的无人机")
        for payload in sorted(payloads - available_payloads):
            result.add("MISSING_PAYLOAD", payload, "机群没有挂载所需载荷")
        available_skills = set().union(*result.skill_mapping.values())
        for skill in sorted(skills - available_skills):
            result.add("MISSING_SKILL", skill, "机群无原生或可降级技能")
        # 机群分别具备载荷和技能仍可能无法执行同一个任务项。
        for item, item_skills, native in item_requirements:
            required_payloads = set(item.required_payloads)
            if not required_payloads and not item_skills:
                continue
            if required_payloads - available_payloads or item_skills - available_skills:
                continue
            if not any(
                required_payloads.issubset(kb.drones[drone_id].payloads)
                and item_skills.issubset(mapping)
                and (native is None or mapping.get(native) == "native")
                for drone_id, mapping in result.skill_mapping.items()
            ):
                result.add("NO_MATCHING_DRONE", item.item_id, "没有同一架无人机满足任务项的载荷与技能要求")
        return result

    def validate_operating_limits(
        self, mission: MissionIR, drone: DroneState, limits: FrameConfig,
    ) -> list[ValidationIssue]:
        result = ValidationResult()
        area = _flight_area(limits, result)
        for item in mission.items:
            _check_task_geometry(item, limits, area, result)
        area.check_geometry(Point(drone.pose.x, drone.pose.y), f"{drone.drone_id}.pose", result)
        codes = {
            "OUTSIDE_GEOFENCE": "OUTSIDE_OPERATING_GEOFENCE",
            "ALTITUDE_OUT_OF_RANGE": "OPERATING_ALTITUDE_OUT_OF_RANGE",
            "INVALID_GEOFENCE": "INVALID_OPERATING_GEOFENCE",
        }
        return [issue.model_copy(update={
            "code": codes[issue.code],
            "message": f"{drone.drone_id} 执行端场地：{issue.message}",
        }) for issue in result.issues if issue.code in codes]

    def validate_graph(
        self, graph: PlanGraph, frame: FrameConfig, kb: WorldKB, *, mission: MissionIR | None = None,
    ) -> ValidationResult:
        result = ValidationResult()
        static_area = _flight_area(frame, result)
        area = _FlightArea(
            static_area.fence, static_area.no_fly_zones + _no_fly_zones(kb.dynamic_nfz, "kb.dynamic_nfz", result),
        )
        # 历史节点保留静态校验，新增的动态禁飞区约束尚未完成的航线。
        items_by_id = {item.item_id: item for item in mission.items} if mission is not None else {}
        waypoints: dict[str, list[XY]] = {}
        for node_id, node in graph.nodes.items():
            if node_id != node.node_id:
                result.add("NODE_ID_MISMATCH", node_id, "节点字典键须与 node_id 一致")
            missing = sorted(set(node.depends_on) - graph.nodes.keys())
            if missing:
                result.add("MISSING_DEPENDENCY", node_id, f"依赖节点不存在：{missing}")
            if node.status == "RUNNING" and any(
                graph.nodes[parent].status != "SUCCEEDED" for parent in node.depends_on if parent in graph.nodes
            ):
                result.add("RUNNING_NODE_DEPENDENCY", node_id, "运行中节点的前置依赖必须已完成")
            node_area = area if node.status in ACTIVE_STATUSES else static_area
            if node.node_type == "SYNC_BARRIER":
                if node.drone_id is not None or node.skill_name is not None:
                    result.add("INVALID_BARRIER", node_id, "同步屏障无需无人机或技能")
                _check_params(node.skill_params, frame, node_area, node_id, result)
                continue

            drone = kb.drones.get(node.drone_id) if node.drone_id is not None else None
            needs_dispatch = node.status in {"PENDING", "READY"}
            if needs_dispatch and (drone is None or node.skill_name is None):
                result.add("INVALID_SKILL_NODE", node_id, "技能节点必须关联已登记无人机与技能")
            points = _check_skill_params(node.skill_name, node.skill_params, frame, node_area, node_id, result)
            if node.status in ACTIVE_STATUSES:
                waypoints[node_id] = points
            if (
                needs_dispatch and drone is not None and node.item_id is not None
                and (item := items_by_id.get(node.item_id)) is not None
            ):
                missing_payloads = sorted(set(item.required_payloads) - set(drone.payloads))
                if missing_payloads:
                    result.add("DRONE_MISSING_PAYLOAD", node_id, f"{drone.drone_id} 缺少载荷：{missing_payloads}")
            if node.status in ACTIVE_STATUSES and drone is not None and node.skill_name is not None:
                skill, _, steps_points = self._prepare(node, frame, area, drone, _resume_from(node, kb), result)
                if skill is not None:
                    waypoints[node_id] = steps_points

        self._validate_order(graph, area, waypoints, result)
        return result

    def prepare_execution(
        self, node: PlanNode, frame: FrameConfig, kb: WorldKB
    ) -> tuple[ValidationResult, SkillPlugin | None, list[dict[str, Any]]]:
        result = ValidationResult()
        area = _flight_area(frame, result, kb)
        _check_skill_params(node.skill_name, node.skill_params, frame, area, node.node_id, result)
        drone = kb.drones.get(node.drone_id) if node.drone_id is not None else None
        if drone is None or node.skill_name is None:
            result.add("INVALID_SKILL_NODE", node.node_id, "技能节点必须关联已登记无人机与技能")
            return result, None, []
        skill, steps, _ = self._prepare(node, frame, area, drone, _resume_from(node, kb), result)
        return result, skill, steps

    def validate_manual_command(self, node: PlanNode, frame: FrameConfig, kb: WorldKB) -> ValidationResult:
        result, _, _ = self.prepare_execution(node, frame, kb)
        if result.ok and node.skill_name == "GOTO":
            drone = kb.drones[node.drone_id]
            target = PointENU.model_validate(node.skill_params)
            _flight_area(frame, result, kb).check_segment(
                (drone.pose.x, drone.pose.y), (target.x, target.y), node.node_id, result,
            )
        return result

    @staticmethod
    def validate_manual_velocity(start: PointENU, end: PointENU, frame: FrameConfig) -> ValidationResult:
        result = ValidationResult()
        area = _flight_area(frame, result)
        if end.z > frame.max_alt and end.z > start.z:
            result.add("ALTITUDE_OUT_OF_RANGE", "rc", "遥控方向超出场地限高")
        if (start.x, start.y) != (end.x, end.y):
            area.check_segment((start.x, start.y), (end.x, end.y), "rc", result)
        else:
            area.check_geometry(Point(end.x, end.y), "rc", result)
        return result

    def _capability(self, name: str, drone: DroneState) -> Capability | None:
        skill = self._registry.get_skill(name)
        native = skill.can_native_execute(list(drone.capabilities)) if skill else name in drone.capabilities
        if name in L0_REQUIRED_SKILLS:
            return "native" if name in drone.capabilities else None
        if native:
            return "native"
        if skill is not None and set(L0_REQUIRED_SKILLS).issubset(drone.capabilities):
            return "fallback"
        return None

    def _prepare(
        self, node: PlanNode, frame: FrameConfig, area: _FlightArea, drone: DroneState,
        resume_from: PartialProgress | None, result: ValidationResult,
    ) -> tuple[SkillPlugin | None, list[dict[str, Any]], list[XY]]:
        name = node.skill_name
        assert name is not None
        mode = self._capability(name, drone)
        if mode is None:
            result.add("UNSUPPORTED_SKILL", node.node_id, f"{drone.drone_id} 无法执行 {name}")
            return None, [], []

        result.skill_mapping.setdefault(drone.drone_id, {})[name] = mode
        skill = self._registry.get_skill(name)
        params = deepcopy(node.skill_params)
        try:
            if skill is not None:
                skill.get_param_model().model_validate(params)
            if mode == "native":
                return None, [{"skill_name": name, "params": params}], []
            assert skill is not None
            steps = skill.compile_fallback(params, drone.model_copy(deep=True), resume_from)
        except (TypeError, ValueError) as exc:
            result.add("INVALID_SKILL_PARAMS", node.node_id, str(exc))
            return None, [], []

        if not isinstance(steps, list):
            result.add("INVALID_FALLBACK_STEP", node.node_id, "降级技能须返回微步列表")
            return skill, [], []
        waypoints: list[XY] = []
        previous: XY | None = None
        for index, step in enumerate(steps):
            location = f"{node.node_id}.steps[{index}]"
            if (
                not isinstance(step, dict)
                or step.get("skill_name") not in L0_REQUIRED_SKILLS
                or not isinstance(step.get("params"), dict)
            ):
                result.add("INVALID_FALLBACK_STEP", location, "微步须包含 L0 skill_name 和 params")
                previous = None
                continue
            points = _check_skill_params(step["skill_name"], step["params"], frame, area, location, result)
            if step["skill_name"] == "GOTO" and points and previous is not None:
                area.check_segment(previous, points[0], location, result)
            previous = points[0] if step["skill_name"] == "GOTO" and points else None
            waypoints.extend(points)
        return skill, deepcopy(steps), waypoints

    @staticmethod
    def _validate_order(
        graph: PlanGraph, area: _FlightArea, waypoints: dict[str, list[XY]], result: ValidationResult,
    ) -> None:
        dependencies = {
            node_id: [parent for parent in node.depends_on if parent in graph.nodes]
            for node_id, node in graph.nodes.items()
        }
        try:
            ordered = list(TopologicalSorter(dependencies).static_order())
        except CycleError as exc:
            result.add("DEPENDENCY_CYCLE", "nodes", f"depends_on 存在有向环：{exc.args[1]}")
            return

        ancestors: dict[str, set[str]] = {}
        last_by_drone: dict[str, str] = {}
        for node_id in ordered:
            parents = dependencies[node_id]
            ancestors[node_id] = set(parents).union(*(ancestors[parent] for parent in parents))
            node = graph.nodes[node_id]
            if node.loop_target_node_id is not None:
                target = graph.nodes.get(node.loop_target_node_id)
                if (
                    node.node_type != "SKILL" or node.drone_id is None or target is None
                    or target.node_type != "SKILL" or target.drone_id != node.drone_id
                    or not node.repeat_in_loop or not target.repeat_in_loop
                    or target.node_id != node_id and target.node_id not in ancestors[node_id]
                ):
                    result.add("INVALID_LOOP_TARGET", node_id, "循环目标须为自身或同机的前置技能节点")
                elif waypoints.get(node_id) and waypoints.get(target.node_id):
                    area.check_segment(waypoints[node_id][-1], waypoints[target.node_id][0], node_id, result)
            if node.node_type != "SKILL" or node.drone_id is None or node.status not in ACTIVE_STATUSES:
                continue
            # 拓扑序中每个同机节点只需可回溯到前一个，同机全序由传递性保证。
            previous = last_by_drone.get(node.drone_id)
            if previous is not None:
                if previous not in ancestors[node_id]:
                    result.add("UNORDERED_DRONE_NODES", node_id, f"同机节点 {previous} 与 {node_id} 无依赖顺序")
                elif waypoints[previous] and waypoints[node_id]:
                    area.check_segment(waypoints[previous][-1], waypoints[node_id][0], node_id, result)
            last_by_drone[node.drone_id] = node_id


def _add_required_skills(
    metadata: Mapping[str, Any], location: str, skills: set[str], result: ValidationResult
) -> None:
    names = metadata.get("required_skills", [])
    if not isinstance(names, (list, tuple)) or not all(isinstance(name, str) for name in names):
        result.add("INVALID_REQUIRED_SKILLS", location, "required_skills 须为技能名列表")
        return
    skills.update(names)


def _resume_from(node: PlanNode, kb: WorldKB) -> PartialProgress | None:
    progress = kb.partial_progress.get(node.item_id) if node.item_id is not None else None
    return progress.model_copy(deep=True) if progress is not None else None


def _finite_vertices(vertices: list[XY]) -> bool:
    return all(math.isfinite(value) for vertex in vertices for value in vertex)


def _polygon(vertices: list[XY]) -> Polygon | None:
    if len(vertices) < 3 or not _finite_vertices(vertices):
        return None
    polygon = Polygon(vertices)
    return polygon if polygon.is_valid and not polygon.is_empty else None


def _corridor(vertices: list[XY]) -> LineString | None:
    if len(set(vertices)) < 2:
        return None
    line = LineString(vertices)
    return line if line.is_valid else None


def _no_fly_zones(zones: list[list[XY]], location: str, result: ValidationResult) -> list[Polygon]:
    polygons = []
    for index, vertices in enumerate(zones):
        polygon = _polygon(vertices)
        if polygon is None:
            result.add("INVALID_NO_FLY_ZONE", f"{location}[{index}]", "禁飞区须为含有限顶点的有效多边形")
        else:
            polygons.append(polygon)
    return polygons


def _flight_area(frame: FrameConfig, result: ValidationResult, kb: WorldKB | None = None) -> _FlightArea:
    zones = _no_fly_zones(frame.no_fly_zones, "frame.no_fly_zones", result)
    if kb is not None:
        zones.extend(_no_fly_zones(kb.dynamic_nfz, "kb.dynamic_nfz", result))
    return _FlightArea(_geofence(frame, result), zones)


def _geofence(frame: FrameConfig, result: ValidationResult) -> Polygon | None:
    if not frame.geofence_polygon:
        return None
    fence = _polygon(frame.geofence_polygon)
    if fence is None:
        result.add("INVALID_GEOFENCE", "frame.geofence_polygon", "围栏须为含有限顶点的有效多边形")
    return fence


def _check_task_geometry(
    item: SpatialTaskItem, frame: FrameConfig, area: _FlightArea, result: ValidationResult,
) -> None:
    if not item.geometry:
        result.add("INVALID_ITEM_GEOMETRY", item.item_id, "任务项至少需要一个航点")
        return
    for index, point in enumerate(item.geometry):
        _check_point(point, frame, area, f"{item.item_id}.geometry[{index}]", result)
    if item.kind not in {"area", "corridor"}:
        return
    vertices = [(point.x, point.y) for point in item.geometry]
    if not _finite_vertices(vertices):
        return
    geom = _polygon(vertices) if item.kind == "area" else _corridor(vertices)
    if geom is None:
        result.add("INVALID_ITEM_GEOMETRY", item.item_id, "区域或走廊几何退化或无效")
    else:
        area.check_geometry(geom, item.item_id, result)


def _check_point(
    point: PointENU, frame: FrameConfig, area: _FlightArea, location: str,
    result: ValidationResult, *, allow_ground: bool = False,
) -> None:
    values = (point.x, point.y, point.z, point.yaw if point.yaw is not None else 0.0)
    if not all(math.isfinite(value) for value in values):
        result.add("NON_FINITE", location, "航点含 NaN/Inf")
        return
    if not frame.min_alt <= point.z <= frame.max_alt and not (allow_ground and point.z == 0.0):
        result.add("ALTITUDE_OUT_OF_RANGE", location, f"高度 {point.z} 超出安全范围")
    area.check_geometry(Point(point.x, point.y), location, result)


def _check_skill_params(
    skill_name: str | None, params: dict[str, Any], frame: FrameConfig, area: _FlightArea,
    location: str, result: ValidationResult,
) -> list[XY]:
    waypoints = _check_params(params, frame, area, location, result, allow_ground=skill_name in {"LAND", "RTL"})
    if skill_name == "GOTO" and not {"x", "y", "z"} <= params.keys():
        result.add("MISSING_WAYPOINT", location, "GOTO 需要 x、y、z")
    if skill_name == "TAKEOFF" and "altitude" not in params:
        result.add("MISSING_ALTITUDE", location, "TAKEOFF 需要 altitude")
    if "speed" in params:
        speed = params["speed"]
        if not isinstance(speed, (int, float)) or isinstance(speed, bool) or not math.isfinite(speed) or speed <= 0:
            result.add("INVALID_SPEED", f"{location}.speed", "速度须为正有限数")
    return waypoints


def _check_params(
    params: Any, frame: FrameConfig, area: _FlightArea, location: str,
    result: ValidationResult, *, allow_ground: bool = False,
) -> list[XY]:
    waypoints: list[XY] = []
    for path, value in _walk_params(params, location):
        if isinstance(value, float) and not math.isfinite(value):
            result.add("NON_FINITE", path, "参数含 NaN/Inf")
        elif isinstance(value, PointENU) or isinstance(value, Mapping) and {"x", "y", "z"} <= value.keys():
            try:
                point = value if isinstance(value, PointENU) else PointENU.model_validate(value)
            except ValidationError:
                result.add("INVALID_WAYPOINT", path, "航点须包含有限的 ENU 坐标")
            else:
                _check_point(point, frame, area, path, result, allow_ground=allow_ground)
                if math.isfinite(point.x) and math.isfinite(point.y):
                    waypoints.append((point.x, point.y))
        if isinstance(value, Mapping):
            for name in ("altitude", "return_altitude", "cruise_altitude", "target_altitude"):
                if name not in value or (name == "return_altitude" and value[name] is None):
                    continue
                try:
                    altitude = float(value[name])
                except (TypeError, ValueError, OverflowError):
                    result.add("INVALID_ALTITUDE", f"{path}.{name}", "高度须为有限数")
                else:
                    ground_termination = allow_ground and name in {"altitude", "target_altitude"} and altitude == 0.0
                    if not frame.min_alt <= altitude <= frame.max_alt and not ground_termination:
                        result.add("ALTITUDE_OUT_OF_RANGE", f"{path}.{name}", "目标或巡航高度超出安全范围")
    return waypoints


def _walk_params(value: Any, path: str) -> Iterator[tuple[str, Any]]:
    if isinstance(value, BaseModel) and not isinstance(value, PointENU):
        value = value.model_dump()
    yield path, value
    if isinstance(value, Mapping):
        for key, child in value.items():
            yield from _walk_params(child, f"{path}.{key}")
    elif isinstance(value, (list, tuple, set, frozenset)):
        for index, child in enumerate(value):
            yield from _walk_params(child, f"{path}[{index}]")

"""前倾相机投影和可复现的 ENU 扫描路线。"""

from collections.abc import Callable
from itertools import pairwise, product
from math import atan2, ceil, cos, dist, radians, sin, tan
from typing import Any, Literal, NamedTuple, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
from shapely import prepare
from shapely.affinity import affine_transform
from shapely.geometry import LineString

from .routing import FlightSpace, XY, flight_space, polygon_for


class CameraScanConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    camera_hfov_deg: float = Field(default=60.0, gt=0, lt=180, title="水平视场角（°）", description="相机左右方向的完整视角。")
    camera_vfov_deg: float = Field(default=46.8, gt=0, lt=180, title="竖直视场角（°）", description="相机上下方向的完整视角。")
    camera_pitch_deg: float = Field(default=45.0, gt=0, lt=90, title="相机下倾角（°）", description="相机光轴从水平向地面倾斜的角度。")
    overlap_ratio: float = Field(default=0.2, ge=0, lt=1, title="航带重叠比例", description="相邻航带按近边幅宽保留的重叠比例。")
    obstacle_clearance_m: float = Field(default=0.8, ge=0, title="障碍物余量（米）", description="在障碍物与禁飞区边界外额外保留的水平距离。")

    @model_validator(mode="after")
    def validate_pitch(self) -> Self:
        fov_geometry(1.0, self.camera_hfov_deg, self.camera_vfov_deg, self.camera_pitch_deg, self.overlap_ratio)
        return self


class SearchParams(CameraScanConfig):
    polygon: list[XY] = Field(min_length=3, title="搜索区域", description="任务 ENU 中的搜索区外环。")
    altitude: float = Field(gt=0, title="搜索高度（米）", description="扫描航线的固定离地高度。")
    speed: float = Field(gt=0, title="搜索速度（米/秒）", description="扫描和扫描段之间的转场速度。")
    obstacles: list[dict[str, Any]] = Field(default_factory=list, title="障碍物", description="地图中的障碍物轮廓与高度。")
    geofence_polygon: list[XY] = Field(default_factory=list, title="围栏", description="允许飞行的 ENU 区域。")
    no_fly_zones: list[list[XY]] = Field(default_factory=list, title="禁飞区", description="所有飞行高度均需绕过的 ENU 多边形。")
    entry_xy: XY | None = Field(default=None, title="扫描接入点", description="规划器已安排转场时，用此点固定扫描断点的步数。")
    swath_mode: Literal["near", "center"] = "near"
    trim_end_distance: float = Field(default=0.0, ge=0.0)
    sweep_axis: Literal["x", "y"] = "x"
    reverse_rows: bool = False
    reverse_first_row: bool = False


class FovGeometry(NamedTuple):
    d_near: float
    d_center: float
    d_far: float
    swath_width: float
    line_spacing: float


class Waypoint(NamedTuple):
    xy: XY
    yaw: float


class Obstacle(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    polygon: list[XY] = Field(min_length=3)
    height: float | None = None


def obstacle_shapes(obstacles: list[dict[str, Any]]) -> list[tuple[list[XY], float | None]]:
    return [(obstacle.polygon, obstacle.height) for obstacle in map(Obstacle.model_validate, obstacles)]


def fov_geometry(
    altitude: float, hfov_deg: float, vfov_deg: float, pitch_deg: float, overlap_ratio: float,
    *, swath_mode: Literal["near", "center"] = "near",
) -> FovGeometry:
    pitch, half_v = radians(pitch_deg), radians(vfov_deg / 2)
    if not half_v < pitch < radians(90) - half_v:
        raise ValueError("扫描相机的四条角射线须与前方地面相交")
    h, v = tan(radians(hfov_deg / 2)), tan(half_v)
    # 光轴为 (cos(p), 0, -sin(p))，上下边添加或减去 v 倍相机上方向。
    near_scale = altitude / (sin(pitch) + v * cos(pitch))
    far_scale = altitude / (sin(pitch) - v * cos(pitch))
    near = near_scale * (cos(pitch) - v * sin(pitch))
    far = far_scale * (cos(pitch) + v * sin(pitch))
    width = 2 * (near_scale if swath_mode == "near" else altitude / sin(pitch)) * h
    return FovGeometry(near, altitude / tan(pitch), far, width, width * (1 - overlap_ratio))


def _sweep_legs(options: SearchParams, space: FlightSpace) -> list[tuple[XY, XY]]:
    view = fov_geometry(
        options.altitude, options.camera_hfov_deg, options.camera_vfov_deg, options.camera_pitch_deg, options.overlap_ratio,
        swath_mode=options.swath_mode,
    )
    along_y = options.sweep_axis == "y"
    polygon = polygon_for(options.polygon)
    sweep_space = space
    if along_y:
        # 交换轴后复用水平航带的裁剪与回退，转场仍在 ENU 中计算。
        swap_axes = (0, 1, 1, 0, 0, 0)
        polygon = affine_transform(polygon, swap_axes)
        sweep_space = FlightSpace(
            affine_transform(space.fence, swap_axes) if space.fence is not None else None,
            affine_transform(space.blocked, swap_axes),
        )
        if sweep_space.fence is not None:
            prepare(sweep_space.fence)
        if not sweep_space.blocked.is_empty:
            prepare(sweep_space.blocked)
    effective = sweep_space.clip_sweep(polygon)
    left, bottom, right, top = polygon.bounds
    rows = max(1, ceil((top - bottom) / view.line_spacing))
    first_y = (bottom + top - (rows - 1) * view.line_spacing) / 2
    legs: list[tuple[XY, XY]] = []
    for row in range(rows):
        row_index = rows - 1 - row if options.reverse_rows else row
        y = first_y + row_index * view.line_spacing
        clipped = effective.intersection(LineString(((left, y), (right, y))))
        segments = (clipped,) if isinstance(clipped, LineString) else getattr(clipped, "geoms", ())
        spans = sorted(
            (line.bounds[0], line.bounds[2]) for line in segments if isinstance(line, LineString) and line.length > 1e-6
        )
        direction = -1.0 if (row + options.reverse_first_row) % 2 else 1.0
        ordered = spans if direction > 0 else [(end, start) for start, end in reversed(spans)]
        for x, end_x in ordered:
            start = sweep_space.backoff((x, y), direction, view.d_near)
            trim = min(options.trim_end_distance, max(0.0, abs(end_x - x) - 0.5))
            end = (end_x - direction * trim, y)
            if along_y:
                start, end = (start[1], start[0]), (end[1], end[0])
            if not space.allows(start, end):
                raise ValueError("扫描线段穿过禁行区或超出围栏")
            legs.append((start, end))
    if not legs:
        raise ValueError("搜索区内没有可飞行的扫描线段")
    return legs


def sweep_route(options: SearchParams, space: FlightSpace) -> list[Waypoint]:
    route: list[Waypoint] = []
    for start, end in _sweep_legs(options, space):
        yaw = atan2(end[1] - start[1], end[0] - start[0])
        if route:
            route.extend(transit_waypoints(space, route[-1].xy, start)[:-1])
        route.extend((Waypoint(start, yaw), Waypoint(end, yaw)))
    return route


def choose_best_sweep_options(base: SearchParams, entry_xy: XY, exit_xy: XY | None = None) -> SearchParams:
    return _choose_sweep(base, entry_xy, exit_xy)[0]


def _choose_sweep(
    base: SearchParams, entry_xy: XY, exit_xy: XY | None,
) -> tuple[SearchParams, list[Waypoint]]:
    space = search_space(base)
    candidates: list[tuple[float, SearchParams]] = []
    for axis, reverse_rows, reverse_first_row in product(("x", "y"), (False, True), (False, True)):
        options = base.model_copy(update={
            "sweep_axis": axis, "reverse_rows": reverse_rows, "reverse_first_row": reverse_first_row,
        })
        try:
            legs = _sweep_legs(options, space)
        except ValueError:
            continue
        cost = dist(entry_xy, legs[0][0]) + sum(dist(start, end) for start, end in legs)
        cost += sum(
            dist(end, start) * (1.0 if space.allows(end, start) else 1.35)
            for (_, end), (start, _) in pairwise(legs)
        )
        if exit_xy is not None:
            cost += dist(legs[-1][1], exit_xy)
        candidates.append((cost, options))
    # 先用几何代价排序，只对当前最优候选做完整转场验证。
    for _, options in sorted(candidates, key=lambda candidate: candidate[0]):
        try:
            return options, sweep_route(options, space)
        except ValueError:
            continue
    raise ValueError("两个扫描轴的八种起扫顺序均找不到可飞行的航线")


def efficient_search_options(base: SearchParams, entry_xy: XY, exit_xy: XY | None = None) -> SearchParams:
    return efficient_search_route(base, entry_xy, exit_xy)[0]


def efficient_search_route(
    base: SearchParams, entry_xy: XY, exit_xy: XY | None = None,
) -> tuple[SearchParams, list[Waypoint]]:
    view = fov_geometry(
        base.altitude, base.camera_hfov_deg, base.camera_vfov_deg, base.camera_pitch_deg, base.overlap_ratio,
        swath_mode="center",
    )
    options = base.model_copy(update={
        "swath_mode": "center", "trim_end_distance": min(view.d_center, 0.55 * view.d_far),
    })
    return _choose_sweep(options, entry_xy, exit_xy)


def route_length(route: list[Waypoint], *, start: XY | None = None) -> float:
    ingress = dist(start, route[0].xy) if start is not None and route else 0.0
    return ingress + sum(dist(a.xy, b.xy) for a, b in pairwise(route))


def transit_waypoints(space: FlightSpace, start: XY, end: XY) -> list[Waypoint]:
    route = []
    for point in space.route(start, end):
        route.append(Waypoint(point, atan2(point[1] - start[1], point[0] - start[0])))
        start = point
    return route


def efficient_transit(
    start: XY,
    goal: XY,
    preferred_alt: float,
    max_alt: float,
    obstacles: list[tuple[list[XY], float | None]],
    clearance: float,
    space_at: Callable[[float, float | None], FlightSpace],
) -> tuple[float, list[Waypoint]]:
    space = space_at(preferred_alt, None)
    direct = [Waypoint(goal, atan2(goal[1] - start[1], goal[0] - start[0]))]
    if space.allows(start, goal):
        return preferred_alt, direct
    try:
        detour = transit_waypoints(space, start, goal)
    except ValueError:
        detour = []
    detour_len = route_length(detour, start=start) if detour else float("inf")

    # 检查高障碍顶部和限高，再用等效水平航程估算爬升、下降的时间代价。
    heights = {max_alt}
    for _, height in obstacles:
        if height is not None:
            heights.update((height + 0.5, height + 1.0))
    candidates = sorted(alt for alt in heights if preferred_alt < alt <= max_alt)
    for alt in candidates:
        if dist(start, goal) + 2.5 * (alt - preferred_alt) >= detour_len:
            break
        if space_at(alt, None).allows(start, goal):
            return alt, direct
    if detour:
        return preferred_alt, detour

    # 保留原有能力，高处仍需绕开禁飞区时也可规划转场。
    for alt in candidates:
        try:
            return alt, transit_waypoints(space_at(alt, None), start, goal)
        except ValueError:
            continue
    if clearance > 0.25:
        return preferred_alt, transit_waypoints(space_at(preferred_alt, 0.25), start, goal)
    raise ValueError(f"找不到可通行的转场航线：{start} → {goal}")


def search_space(options: SearchParams) -> FlightSpace:
    return flight_space(
        options.altitude, options.geofence_polygon, obstacle_shapes(options.obstacles),
        options.no_fly_zones, options.obstacle_clearance_m,
    )


def goto_params(waypoint: Waypoint, altitude: float, speed: float) -> dict[str, float]:
    return {"x": waypoint.xy[0], "y": waypoint.xy[1], "z": altitude, "yaw": waypoint.yaw, "speed": speed}

"""前倾相机投影和可复现的 ENU 扫描路线。"""

from math import atan2, ceil, cos, radians, sin, tan
from typing import Any, NamedTuple, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator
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
    width = 2 * near_scale * h
    return FovGeometry(near, altitude / tan(pitch), far, width, width * (1 - overlap_ratio))


def sweep_route(options: SearchParams, space: FlightSpace) -> list[Waypoint]:
    view = fov_geometry(
        options.altitude, options.camera_hfov_deg, options.camera_vfov_deg, options.camera_pitch_deg, options.overlap_ratio,
    )
    polygon = polygon_for(options.polygon)
    effective = space.clip_sweep(polygon)
    left, bottom, right, top = polygon.bounds
    rows = max(1, ceil((top - bottom) / view.line_spacing))
    first_y = (bottom + top - (rows - 1) * view.line_spacing) / 2
    route: list[Waypoint] = []
    for row in range(rows):
        y = first_y + row * view.line_spacing
        clipped = effective.intersection(LineString(((left, y), (right, y))))
        segments = (clipped,) if isinstance(clipped, LineString) else getattr(clipped, "geoms", ())
        spans = sorted(
            (line.bounds[0], line.bounds[2]) for line in segments if isinstance(line, LineString) and line.length > 1e-6
        )
        direction = 1.0 if row % 2 == 0 else -1.0
        ordered = spans if direction > 0 else [(end, start) for start, end in reversed(spans)]
        for x, end_x in ordered:
            start = space.backoff((x, y), direction, view.d_near)
            end = (end_x, y)
            yaw = atan2(end[1] - start[1], end[0] - start[0])
            if route:
                route.extend(transit_waypoints(space, route[-1].xy, start)[:-1])
            route.extend((Waypoint(start, yaw), Waypoint(end, yaw)))
    if not route:
        raise ValueError("搜索区内没有可飞行的扫描线段")
    return route


def transit_waypoints(space: FlightSpace, start: XY, end: XY) -> list[Waypoint]:
    route = []
    for point in space.route(start, end):
        route.append(Waypoint(point, atan2(point[1] - start[1], point[0] - start[0])))
        start = point
    return route


def search_space(options: SearchParams) -> FlightSpace:
    return flight_space(
        options.altitude, options.geofence_polygon, obstacle_shapes(options.obstacles),
        options.no_fly_zones, options.obstacle_clearance_m,
    )


def goto_params(waypoint: Waypoint, altitude: float, speed: float) -> dict[str, float]:
    return {"x": waypoint.xy[0], "y": waypoint.xy[1], "z": altitude, "yaw": waypoint.yaw, "speed": speed}

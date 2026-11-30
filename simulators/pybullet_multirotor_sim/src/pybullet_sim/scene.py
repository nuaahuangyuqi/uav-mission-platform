from math import atan2, hypot
from pathlib import Path
from typing import Any, Literal, Self

import pybullet as p
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from shapely import constrained_delaunay_triangles
from shapely.geometry import Point, Polygon
from shapely.geometry.base import BaseGeometry

XY = tuple[float, float]
XYZ = tuple[float, float, float]
GROUND_COLOR = (0.46, 0.5, 0.47, 1)
WALL_COLOR = (0.51, 0.55, 0.62, 1)
DEFAULT_HALF_EXTENT = 24.0


class SceneModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


def validate_polygon(vertices: list[XY]) -> list[XY]:
    if len(vertices) < 3 or not Polygon(vertices).is_valid:
        raise ValueError("多边形须有至少三个顶点、面积非零且边界不自交")
    return vertices


class SceneFrame(SceneModel):
    mode: Literal["indoor"] = "indoor"
    geofence_polygon: list[XY]
    min_alt: float = Field(default=0.5, ge=0)
    max_alt: float = Field(default=20.0, gt=0)

    _validate_polygon = field_validator("geofence_polygon")(validate_polygon)


class Obstacle(SceneModel):
    obstacle_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    polygon: list[XY]
    height: float = Field(gt=0)
    color: tuple[float, float, float, float] | None = None

    _validate_polygon = field_validator("polygon")(validate_polygon)

    @field_validator("color")
    @classmethod
    def validate_color(cls, value: tuple[float, float, float, float] | None) -> tuple[float, float, float, float] | None:
        if value is not None and not all(0 <= channel <= 1 for channel in value):
            raise ValueError("障碍物颜色的 RGBA 通道须在 0 到 1 之间")
        return value


class DropZone(SceneModel):
    zone_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    polygon: list[XY]

    _validate_polygon = field_validator("polygon")(validate_polygon)


class RedBall(SceneModel):
    x: float
    y: float
    radius: float = Field(default=0.3, gt=0)


class PersonConfig(SceneModel):
    polygon: list[XY]
    friendly_count: int = Field(default=3, ge=0)
    intruder_count: int = Field(default=3, ge=0)
    person_seed: int = 42
    friendly_speed: float = Field(default=0.7, ge=0)
    intruder_speed: float = Field(default=0.7, ge=0)

    _validate_polygon = field_validator("polygon")(validate_polygon)


class Scene(SceneModel):
    map_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    crs: Literal["ENU"] = "ENU"
    frame: SceneFrame
    obstacles: list[Obstacle] = Field(default_factory=list)
    targets: list[RedBall] = Field(default_factory=list)
    drop_zones: list[DropZone] = Field(default_factory=list)
    persons: PersonConfig | None = None

    @model_validator(mode="after")
    def validate_geometry(self) -> Self:
        if self.frame.min_alt > self.frame.max_alt:
            raise ValueError("min_alt 须小于或等于 max_alt")
        fence = Polygon(self.frame.geofence_polygon)
        if len({item.obstacle_id for item in self.obstacles}) != len(self.obstacles):
            raise ValueError("障碍物 ID 须唯一")
        obstacles = [Polygon(item.polygon) for item in self.obstacles]
        if any(not fence.covers(polygon) for polygon in obstacles):
            raise ValueError("障碍物须位于围栏内")
        if self.persons is not None and not fence.covers(Polygon(self.persons.polygon)):
            raise ValueError("人员漫游区须位于围栏内")
        for item in self.targets:
            footprint = Point(item.x, item.y).buffer(item.radius)
            if not fence.covers(footprint) or any(shape.intersects(footprint) for shape in obstacles):
                raise ValueError("红球须位于围栏内且不与障碍物相交")
        if len({zone.zone_id for zone in self.drop_zones}) != len(self.drop_zones):
            raise ValueError("投放区 ID 须唯一")
        for zone in self.drop_zones:
            footprint = Polygon(zone.polygon)
            if not fence.covers(footprint) or any(shape.intersects(footprint) for shape in obstacles):
                raise ValueError("投放区须位于围栏内且不与障碍物相交")
        return self

    def export_map(self) -> dict[str, Any]:
        return self.model_dump(
            mode="json", include={"map_id", "name", "crs", "frame", "obstacles"}, exclude_none=True,
        )


def load_scene(path: Path | None) -> Scene:
    if path is not None:
        return Scene.model_validate_json(path.read_text(encoding="utf-8"))
    edge = DEFAULT_HALF_EXTENT
    return Scene(
        map_id="pybullet_lab",
        name="PyBullet 室内实验场",
        frame=SceneFrame(geofence_polygon=[(-edge, -edge), (edge, -edge), (edge, edge), (-edge, edge)]),
        obstacles=[
            Obstacle(obstacle_id="north_wall", name="北侧挡墙",
                     polygon=[(3, 4), (7, 4), (7, 4.5), (3, 4.5)], height=3.0),
            Obstacle(obstacle_id="west_block", name="西侧长方体",
                     polygon=[(-8, 2), (-4, 2), (-4, 4), (-8, 4)], height=2.4),
            Obstacle(obstacle_id="south_column", name="西南立柱",
                     polygon=[(-7, -7), (-5, -7), (-5, -5), (-7, -5)], height=4.0),
        ],
        targets=[RedBall(x=5, y=-1), RedBall(x=5, y=5.6), RedBall(x=-4.6, y=-4.6)],
    )


def build_scene(scene: Scene, client: int) -> int:
    fence = Polygon(scene.frame.geofence_polygon)
    left, bottom, right, top = fence.bounds
    ground = _box(
        client, ((left + right) / 2, (bottom + top) / 2, -0.1),
        ((right - left) / 2 + 2, (top - bottom) / 2 + 2, 0.1), GROUND_COLOR,
    )
    ring = list(fence.exterior.coords)
    for (x, y), (end_x, end_y) in zip(ring, ring[1:]):
        dx, dy = end_x - x, end_y - y
        if dx or dy:
            _box(client, (x + dx / 2, y + dy / 2, 0.125), (hypot(dx, dy) / 2, 0.04, 0.125),
                 (0.3, 0.43, 0.47, 1), yaw=atan2(dy, dx), collision=False)
    for obstacle in scene.obstacles:
        _build_obstacle(client, obstacle)
    for zone in scene.drop_zones:
        _build_drop_zone(client, Polygon(zone.polygon))
    for target in scene.targets:
        visual = p.createVisualShape(p.GEOM_SPHERE, radius=target.radius, rgbaColor=(1, 0, 0, 1),
                                     physicsClientId=client)
        p.createMultiBody(baseVisualShapeIndex=visual, basePosition=(target.x, target.y, target.radius),
                          physicsClientId=client)
    return ground


def _build_drop_zone(client: int, polygon: Polygon) -> None:
    def paint(shape: BaseGeometry, z: float, color: tuple[float, float, float, float]) -> None:
        vertices: list[XYZ] = []
        for face in constrained_delaunay_triangles(shape).geoms:
            ring = face.exterior
            points = list(ring.coords)[:3]
            if not ring.is_ccw:
                points.reverse()
            vertices.extend((x, y, z) for x, y in points)
        if not vertices:
            return
        visual = p.createVisualShape(
            p.GEOM_MESH, vertices=vertices, indices=list(range(len(vertices))), rgbaColor=color,
            physicsClientId=client,
        )
        p.createMultiBody(baseVisualShapeIndex=visual, physicsClientId=client)

    # 三层网格紧贴地面，任意轮廓的投放区都只有视觉体。
    paint(polygon, 0.006, (0.91, 0.91, 0.89, 1))
    paint(polygon.buffer(-0.08, join_style="mitre"), 0.008, (0.18, 0.20, 0.22, 1))
    center = polygon.centroid
    if not polygon.covers(center):
        center = polygon.representative_point()
    paint(polygon.intersection(center.buffer(0.7, cap_style="square")), 0.012, (0.98, 0.78, 0.06, 1))


def _box(
    client: int, center: XYZ, size: XYZ, color: tuple[float, float, float, float],
    *, yaw: float = 0.0, collision: bool = True,
) -> int:
    shape = p.createCollisionShape(p.GEOM_BOX, halfExtents=size, physicsClientId=client) if collision else -1
    visual = p.createVisualShape(p.GEOM_BOX, halfExtents=size, rgbaColor=color, physicsClientId=client)
    return p.createMultiBody(
        baseCollisionShapeIndex=shape, baseVisualShapeIndex=visual, basePosition=center,
        baseOrientation=p.getQuaternionFromEuler((0, 0, yaw)), physicsClientId=client,
    )


def _build_obstacle(client: int, obstacle: Obstacle) -> None:
    polygon = Polygon(obstacle.polygon).normalize()
    height = obstacle.height
    vertices: list[XYZ] = []
    indices: list[int] = []

    def triangle(a: XYZ, b: XYZ, c: XYZ) -> None:
        indices.extend(range(len(vertices), len(vertices) + 3))
        vertices.extend((a, b, c))

    # 对凹多边形也沿轮廓剖分顶面，碰撞体和相机看到的表面使用同一个网格。
    for face in constrained_delaunay_triangles(polygon).geoms:
        a, b, c = list(face.exterior.coords)[:3]
        if not face.exterior.is_ccw:
            b, c = c, b
        triangle((*a, height), (*b, height), (*c, height))
        triangle((*a, 0), (*c, 0), (*b, 0))
    ring = list(polygon.exterior.coords)
    for a, b in zip(ring, ring[1:]):
        triangle((*a, 0), (*a, height), (*b, height))
        triangle((*a, 0), (*b, height), (*b, 0))
    shape = p.createCollisionShape(
        p.GEOM_MESH, vertices=vertices, indices=indices, flags=p.GEOM_FORCE_CONCAVE_TRIMESH,
        physicsClientId=client,
    )
    visual = p.createVisualShape(
        p.GEOM_MESH, vertices=vertices, indices=indices, rgbaColor=obstacle.color or WALL_COLOR,
        physicsClientId=client,
    )
    p.createMultiBody(baseCollisionShapeIndex=shape, baseVisualShapeIndex=visual, physicsClientId=client)

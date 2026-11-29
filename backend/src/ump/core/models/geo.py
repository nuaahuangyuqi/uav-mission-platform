import json
import math
from hashlib import sha256
from typing import Annotated, Any, Literal, Self

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from pyproj import Transformer
from pyproj.enums import TransformDirection
from pyproj.exceptions import ProjError
from shapely.geometry import Polygon

# 保留非法禁飞区坐标供 Validator 返回按禁飞区定位的结构化错误。
NoFlyZone = list[tuple[Annotated[float, Field(allow_inf_nan=True)], Annotated[float, Field(allow_inf_nan=True)]]]


class PointENU(BaseModel):
    """米制 ENU 坐标，z 为相对场地原点的高度。"""

    model_config = ConfigDict(title="局部坐标", allow_inf_nan=False)

    x: float = Field(title="东向坐标（米）")
    y: float = Field(title="北向坐标（米）")
    z: float = Field(title="离地高度（米）")
    yaw: float | None = Field(default=None, title="航向（弧度）", description="正东为零，逆时针为正。可留空。")

    @field_validator("yaw")
    @classmethod
    def normalize_yaw(cls, yaw: float | None) -> float | None:
        if yaw is None:
            return None
        return math.atan2(math.sin(yaw), math.cos(yaw))


class GeoOrigin(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    lat: float = Field(ge=-90, le=90)
    lon: float = Field(ge=-180, le=180)
    alt_amsl: float = 0.0


class FleetTransform(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    offset_x: float = 0.0
    offset_y: float = 0.0
    offset_z: float = 0.0
    yaw_offset: float = 0.0


MocapTransform = FleetTransform


class FrameConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    mode: Literal["indoor", "outdoor"] = "indoor"
    geo_origin: GeoOrigin | None = None
    mocap_transform: MocapTransform | None = None
    fleet_transform: FleetTransform | None = None
    geofence_polygon: list[tuple[float, float]] = Field(default_factory=list)
    no_fly_zones: list[NoFlyZone] = Field(default_factory=list)
    min_alt: float = 0.5
    max_alt: float = 50.0

    @model_validator(mode="after")
    def validate_frame(self) -> Self:
        if self.mode == "outdoor" and self.geo_origin is None:
            raise ValueError("室外坐标系要求 geo_origin")
        if self.min_alt > self.max_alt:
            raise ValueError("min_alt 必须小于或等于 max_alt")
        if self.fleet_transform is not None and self.mocap_transform is not None:
            if self.fleet_transform != self.mocap_transform:
                raise ValueError("fleet_transform 与 mocap_transform 必须一致")
        transform = self.fleet_transform or self.mocap_transform
        self.fleet_transform = self.mocap_transform = transform
        return self


class GeoTransformer:
    def __init__(self, frame: FrameConfig) -> None:
        self._fleet = (frame.fleet_transform or frame.mocap_transform or FleetTransform()).model_copy()
        self._wgs84: Transformer | None = None
        if frame.geo_origin is not None:
            origin = frame.geo_origin
            self._wgs84 = Transformer.from_pipeline(
                "+proj=pipeline "
                "+step +proj=unitconvert +xy_in=deg +xy_out=rad "
                "+step +proj=cart +ellps=WGS84 "
                f"+step +proj=topocentric +ellps=WGS84 +lat_0={origin.lat} "
                f"+lon_0={origin.lon} +h_0={origin.alt_amsl}"
            )

    def _outdoor_transformer(self) -> Transformer:
        if self._wgs84 is None:
            raise ValueError("WGS-84 转换要求 geo_origin")
        return self._wgs84

    def lla_to_enu(self, lat: float, lon: float, altitude: float) -> PointENU:
        x, y, z = self._outdoor_transformer().transform(lon, lat, altitude, errcheck=True)
        return PointENU(x=x, y=y, z=z)

    def enu_to_lla(self, point: PointENU) -> tuple[float, float, float]:
        lon, lat, altitude = self._outdoor_transformer().transform(
            point.x, point.y, point.z, direction=TransformDirection.INVERSE, errcheck=True
        )
        return lat, lon, altitude

    def project_enu(self, point: PointENU, target: Self) -> PointENU:
        """将 ENU 点投影到另一个大地原点下的 ENU。"""
        converted = target.lla_to_enu(*self.enu_to_lla(point))
        if point.yaw is not None:
            # 航向向量也要投影到目标 ENU 后再取偏航角。
            tip = PointENU(x=point.x + math.cos(point.yaw), y=point.y + math.sin(point.yaw), z=point.z)
            tip = target.lla_to_enu(*self.enu_to_lla(tip))
            converted.yaw = math.atan2(tip.y - converted.y, tip.x - converted.x)
        return converted

    def fleet_to_enu(self, point: PointENU) -> PointENU:
        transform = self._fleet
        c, s = math.cos(transform.yaw_offset), math.sin(transform.yaw_offset)
        return PointENU(
            x=c * point.x - s * point.y + transform.offset_x,
            y=s * point.x + c * point.y + transform.offset_y,
            z=point.z + transform.offset_z,
            yaw=None if point.yaw is None else point.yaw + transform.yaw_offset,
        )

    def enu_to_fleet(self, point: PointENU) -> PointENU:
        transform = self._fleet
        c, s = math.cos(transform.yaw_offset), math.sin(transform.yaw_offset)
        x, y = point.x - transform.offset_x, point.y - transform.offset_y
        # 逆变换先减去平移，再乘以旋转矩阵的转置。
        return PointENU(
            x=c * x + s * y,
            y=-s * x + c * y,
            z=point.z - transform.offset_z,
            yaw=None if point.yaw is None else point.yaw - transform.yaw_offset,
        )

    def mocap_to_enu(self, point: PointENU) -> PointENU:
        return self.fleet_to_enu(point)

    def enu_to_mocap(self, point: PointENU) -> PointENU:
        return self.enu_to_fleet(point)


def _map_polygon(vertices: NoFlyZone) -> Polygon:
    if len(vertices) >= 3 and all(math.isfinite(value) for pair in vertices for value in pair):
        polygon = Polygon(vertices)
        if polygon.is_valid and not polygon.is_empty:
            return polygon
    raise ValueError("地图多边形须包含至少三个有限顶点且几何有效")


class MapObstacle(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    obstacle_id: str = Field(min_length=1)
    name: str = ""
    polygon: NoFlyZone
    height: float | None = Field(default=None, gt=0)


class ExternalMap(BaseModel):
    map_id: str = Field(min_length=1)
    name: str = Field(min_length=1)
    description: str = ""
    frame: FrameConfig
    obstacles: list[MapObstacle] = Field(default_factory=list)

    @model_validator(mode="after")
    def validate_polygons(self) -> Self:
        zones = []
        polygons = []
        if self.frame.geofence_polygon:
            _map_polygon(self.frame.geofence_polygon)
        for obstacle in self.obstacles:
            _map_polygon(obstacle.polygon)
        for zone in self.frame.no_fly_zones:
            polygon = _map_polygon(zone)
            if not any(polygon.equals(existing) for existing in polygons):
                zones.append(zone)
                polygons.append(polygon)
        self.frame = self.frame.model_copy(deep=True, update={"no_fly_zones": zones})
        return self


def parse_external_map(
    data: dict[str, Any], *, map_id: str | None = None, name: str | None = None,
) -> ExternalMap:
    geojson = data.get("type") == "FeatureCollection"
    properties = data.get("properties", {}) if geojson else {}
    if not isinstance(properties, dict):
        raise ValueError("地图 properties 须为对象")
    metadata = properties | data
    identity = map_id or metadata.get("map_id")
    if identity is None:
        identity = sha256(json.dumps(data, sort_keys=True).encode()).hexdigest()[:16]
    frame_data = metadata.get("frame", {})
    if not isinstance(frame_data, dict):
        raise ValueError("地图 frame 须为对象")
    frame = {key: metadata[key] for key in FrameConfig.model_fields if key in metadata} | frame_data
    obstacles = metadata.get("obstacles", [])
    if not isinstance(obstacles, list) or not all(isinstance(obstacle, dict) for obstacle in obstacles):
        raise ValueError("地图 obstacles 须为对象列表")
    if geojson:
        frame, obstacles = _read_geojson(data, frame, obstacles)

    crs = metadata.get("crs", frame.get("crs", "WGS84" if geojson else "ENU"))
    if isinstance(crs, dict):
        properties = crs.get("properties")
        crs = properties.get("name") if isinstance(properties, dict) else None
    if not isinstance(crs, str):
        raise ValueError("地图 crs 须为 ENU 或 WGS84")
    crs = crs.upper()
    if crs in {"WGS84", "WGS-84", "EPSG:4326", "URN:OGC:DEF:CRS:OGC:1.3:CRS84",
               "URN:OGC:DEF:CRS:EPSG::4326"}:
        frame, obstacles = _project_map(frame, obstacles)
    elif crs != "ENU":
        raise ValueError("地图 crs 须为 ENU 或 WGS84")
    return ExternalMap.model_validate({
        "map_id": identity, "name": name or metadata.get("name") or identity,
        "description": metadata.get("description", ""), "frame": frame, "obstacles": obstacles,
    })


def _read_geojson(
    data: dict[str, Any], frame: dict[str, Any], obstacles: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    features = data.get("features")
    if not isinstance(features, list):
        raise ValueError("GeoJSON features 须为列表")
    obstacles = list(obstacles)
    for index, feature in enumerate(features):
        if not isinstance(feature, dict):
            raise ValueError("GeoJSON Feature 须为对象")
        geometry = feature.get("geometry")
        if not isinstance(geometry, dict) or geometry.get("type") != "Polygon":
            continue
        rings = geometry.get("coordinates")
        if not isinstance(rings, list) or len(rings) != 1:
            raise ValueError("GeoJSON Polygon 须包含一个无内环的外边界")
        properties = feature.get("properties") or {}
        if not isinstance(properties, dict):
            raise ValueError("GeoJSON Feature properties 须为对象")
        if properties.get("role") in ("geofence", "fence", "boundary"):
            if frame.get("geofence_polygon"):
                raise ValueError("一个地图只能定义一个电子围栏")
            frame["geofence_polygon"] = rings[0]
        else:
            obstacle_id = properties.get("obstacle_id", feature.get("id", f"obstacle-{index + 1}"))
            obstacles.append({
                "obstacle_id": str(obstacle_id), "name": properties.get("name", ""),
                "polygon": rings[0], "height": properties.get("height"),
            })
    return frame, obstacles


def _project_map(
    frame: dict[str, Any], obstacles: list[dict[str, Any]],
) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    fence = frame.get("geofence_polygon", [])
    zones = frame.get("no_fly_zones", [])
    if not isinstance(zones, list):
        raise ValueError("地图 no_fly_zones 须为列表")
    origin = frame.get("geo_origin")
    if origin is None:
        reference = next((ring for ring in [fence, *zones, *(obj.get("polygon") for obj in obstacles)] if ring), None)
        if not isinstance(reference, (list, tuple)) or not reference:
            raise ValueError("WGS84 地图须提供 geo_origin 或多边形坐标")
        lon, lat = _lon_lat(reference[0])
        origin = {"lon": lon, "lat": lat}
    projection = FrameConfig(mode="outdoor", geo_origin=origin)
    transformer = GeoTransformer(projection)

    def project(ring: Any) -> NoFlyZone:
        if not isinstance(ring, (list, tuple)):
            raise ValueError("地图多边形须为坐标列表")
        vertices = []
        assert projection.geo_origin is not None
        for vertex in ring:
            lon, lat = _lon_lat(vertex)
            try:
                point = transformer.lla_to_enu(lat, lon, projection.geo_origin.alt_amsl)
            except ProjError as exc:
                raise ValueError("WGS84 地图坐标无法转换为 ENU") from exc
            vertices.append((point.x, point.y))
        return vertices

    return frame | {
        "mode": "outdoor", "geo_origin": origin, "geofence_polygon": project(fence),
        "no_fly_zones": [project(zone) for zone in zones],
    }, [obstacle | {"polygon": project(obstacle.get("polygon"))} for obstacle in obstacles]


def _lon_lat(vertex: Any) -> tuple[float, float]:
    if not isinstance(vertex, (list, tuple)) or len(vertex) < 2:
        raise ValueError("WGS84 坐标须包含 [lon, lat]")
    lon, lat = vertex[:2]
    if not isinstance(lon, (int, float)) or not isinstance(lat, (int, float)):
        raise ValueError("WGS84 经纬度须为数值")
    if not -180 <= lon <= 180 or not -90 <= lat <= 90:
        raise ValueError("WGS84 经纬度超出范围")
    return lon, lat

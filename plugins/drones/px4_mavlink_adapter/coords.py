from math import atan2, cos, pi, sin

from ump.core.models import FrameConfig, GeoTransformer, PointENU
from ump.core.models.geo import GeoOrigin


def ned_to_enu(north: float, east: float, down: float, yaw: float | None = None) -> PointENU:
    return PointENU(x=east, y=north, z=-down, yaw=None if yaw is None else pi / 2 - yaw)


def enu_to_ned(point: PointENU) -> tuple[float, float, float, float | None]:
    angle = None if point.yaw is None else pi / 2 - point.yaw
    return point.y, point.x, -point.z, None if angle is None else atan2(sin(angle), cos(angle))


def outdoor_transform(origin: GeoOrigin) -> GeoTransformer:
    return GeoTransformer(FrameConfig(mode="outdoor", geo_origin=origin))


def origin_from_home(home: GeoOrigin, local_home: PointENU) -> GeoOrigin:
    # HOME_POSITION 可偏离估计器原点。用报文自带的本地偏移反推原点。
    offset = PointENU(x=-local_home.x, y=-local_home.y, z=-local_home.z)
    lat, lon, alt = outdoor_transform(home).enu_to_lla(offset)
    return GeoOrigin(lat=lat, lon=lon, alt_amsl=alt)


class FrameMapping:
    def __init__(self, frame: FrameConfig, wire_origin: GeoOrigin | None) -> None:
        self.task = GeoTransformer(frame)
        self.outdoor = frame.mode == "outdoor"
        self.wire = outdoor_transform(wire_origin) if self.outdoor and wire_origin is not None else None

    @property
    def ready(self) -> bool:
        return not self.outdoor or self.wire is not None

    def to_task(self, point: PointENU, ground_z_offset: float | None = None) -> PointENU:
        if not self.outdoor:
            projected = self.task.fleet_to_enu(point)
        elif self.wire is None:
            raise ValueError("室外坐标换算等待飞控大地原点")
        else:
            projected = self.wire.project_enu(point, self.task)
        if ground_z_offset is not None:
            projected.z = point.z - ground_z_offset
        return projected

    def to_local(self, point: PointENU, ground_z_offset: float | None = None) -> PointENU:
        if not self.outdoor:
            local = self.task.enu_to_fleet(point)
            if ground_z_offset is not None:
                local.z = point.z + ground_z_offset
            return local
        if self.wire is None:
            raise ValueError("室外坐标换算等待飞控大地原点")
        local = self.task.project_enu(point, self.wire)
        if ground_z_offset is not None:
            # 不同大地原点的 Up 轴有夹角。沿任务竖线求与飞控目标高度平面的交点，保持任务 x/y。
            above = self.task.project_enu(PointENU(x=point.x, y=point.y, z=point.z + 1), self.wire)
            raw_z = point.z + ground_z_offset
            dz = above.z - local.z
            if abs(dz) < 1e-8:
                raise ValueError("任务与飞控的高度轴正交，无法换算 AGL")
            scale = (raw_z - local.z) / dz
            local.x += scale * (above.x - local.x)
            local.y += scale * (above.y - local.y)
            local.z = raw_z
        return local

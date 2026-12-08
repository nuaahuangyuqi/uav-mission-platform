from math import isfinite
from typing import NamedTuple

from pymavlink.dialects.v20 import common as mav

from ump.core.models import PointENU
from ump.core.models.geo import GeoOrigin

from .coords import ned_to_enu, origin_from_home

PX4_AUTO = 4
PX4_OFFBOARD = 6
PX4_AUTO_LOITER = (PX4_AUTO, 3)
PX4_AUTO_RTL = (PX4_AUTO, 5)
PX4_AUTO_LAND = (PX4_AUTO, 6)
PX4_MANUAL_MODES = {1, 2, 3, 5, 7, 8, 12}
WARNING_MAX_AGE = 2.0

STREAM_HZ = {
    mav.MAVLINK_MSG_ID_LOCAL_POSITION_NED: 15,
    mav.MAVLINK_MSG_ID_ATTITUDE: 15,
    mav.MAVLINK_MSG_ID_GLOBAL_POSITION_INT: 5,
    mav.MAVLINK_MSG_ID_EXTENDED_SYS_STATE: 5,
    mav.MAVLINK_MSG_ID_SYS_STATUS: 2,
    mav.MAVLINK_MSG_ID_HOME_POSITION: 1,
    mav.MAVLINK_MSG_ID_GPS_GLOBAL_ORIGIN: 1,
}


class CommandAck(NamedTuple):
    result: int
    received_at: float


class Telemetry:
    def __init__(self) -> None:
        self.mode = (0, 0)
        self.armed = False
        self.landed = mav.MAV_LANDED_STATE_UNDEFINED
        self.local: PointENU | None = None
        self.local_at = float("-inf")
        self.velocity: PointENU | None = None
        self.position_seq = 0
        self.yaw_ned: float | None = None
        self.attitude_at = float("-inf")
        self.battery_pct = 0.0
        self.home_local: PointENU | None = None
        self.home_geo: GeoOrigin | None = None
        self.home_origin: GeoOrigin | None = None
        self.gps_origin: GeoOrigin | None = None
        self.first_global: GeoOrigin | None = None
        self.global_position: GeoOrigin | None = None
        self.ground_z_offset: float | None = None
        self.command_acks: dict[int, CommandAck] = {}
        self.warning_text = ""
        self.warning_at = float("-inf")
        self._warning_chunks: dict[int, tuple[int, bytes, float]] = {}

    @property
    def parked(self) -> bool:
        return self.on_ground and not self.armed

    def _read_warning(self, message: mav.MAVLink_message, now: float) -> None:
        if message.severity > mav.MAV_SEVERITY_WARNING:
            return
        self._warning_chunks = {key: part for key, part in self._warning_chunks.items()
                                if now - part[2] <= WARNING_MAX_AGE}
        # MAVLink 2 每包仅容纳 50 字节，同一 id 的连续分片拼齐后再解码原文。
        chunk = message._text_raw.split(b"\x00", 1)[0]
        data = chunk
        if message.id:
            previous = self._warning_chunks.pop(message.id, None)
            if message.chunk_seq:
                if previous is None or previous[0] != message.chunk_seq:
                    return
                data = previous[1] + chunk
            if len(chunk) == 50:
                self._warning_chunks[message.id] = (message.chunk_seq + 1, data, now)
                return
        if data:
            self.warning_text, self.warning_at = data.decode("utf-8", errors="replace"), now

    @property
    def on_ground(self) -> bool:
        return self.landed == mav.MAV_LANDED_STATE_ON_GROUND

    @property
    def airborne(self) -> bool:
        if self.landed != mav.MAV_LANDED_STATE_UNDEFINED:
            return not self.on_ground
        home_z = self.home_local.z if self.home_local is not None else 0.0
        return self.armed and self.local is not None and self.local.z - home_z > 0.3

    @property
    def stopped(self) -> bool:
        velocity = self.velocity
        return velocity is not None and velocity.x ** 2 + velocity.y ** 2 < 0.35 ** 2 and abs(velocity.z) < 0.2

    @property
    def local_pose(self) -> PointENU | None:
        if self.local is None or self.yaw_ned is None:
            return None
        return ned_to_enu(self.local.y, self.local.x, -self.local.z, self.yaw_ned)

    def update(self, kind: str, message: mav.MAVLink_message, received_at: float) -> None:
        if kind == "HEARTBEAT":
            self.armed = bool(message.base_mode & mav.MAV_MODE_FLAG_SAFETY_ARMED)
            self.mode = (message.custom_mode >> 16 & 0xFF, message.custom_mode >> 24 & 0xFF)
        elif kind == "LOCAL_POSITION_NED":
            local = ned_to_enu(message.x, message.y, message.z)
            velocity = ned_to_enu(message.vx, message.vy, message.vz)
            self.local, self.velocity = local, velocity
            self.position_seq += 1
            self.local_at = received_at
            if self.home_local is None and self.parked:
                self.home_local = self.local
        elif kind == "ATTITUDE":
            if not isfinite(message.yaw):
                raise ValueError("航向须为有限数")
            self.yaw_ned = message.yaw
            self.attitude_at = received_at
        elif kind == "EXTENDED_SYS_STATE":
            self.landed = message.landed_state
        elif kind == "SYS_STATUS":
            if 0 <= message.battery_remaining <= 100:
                self.battery_pct = message.battery_remaining
        elif kind == "HOME_POSITION":
            home = GeoOrigin(lat=message.latitude / 1e7, lon=message.longitude / 1e7,
                             alt_amsl=message.altitude / 1000)
            local_home = ned_to_enu(message.x, message.y, message.z)
            if home != self.home_geo or local_home != self.home_local:
                self.home_origin = origin_from_home(home, local_home)
            self.home_geo, self.home_local = home, local_home
        elif kind == "GPS_GLOBAL_ORIGIN":
            self.gps_origin = GeoOrigin(lat=message.latitude / 1e7, lon=message.longitude / 1e7,
                                        alt_amsl=message.altitude / 1000)
        elif kind == "GLOBAL_POSITION_INT":
            self.global_position = GeoOrigin(lat=message.lat / 1e7, lon=message.lon / 1e7,
                                             alt_amsl=message.alt / 1000)
            if self.first_global is None and not self.armed:
                self.first_global = self.global_position
        elif kind == "COMMAND_ACK":
            self.command_acks[message.command] = CommandAck(message.result, received_at)
        elif kind == "STATUSTEXT":
            self._read_warning(message, received_at)

        # 落地、上锁和本地位置来自独立报文，任意到达顺序均可校准，空中保留最后一次地面样本。
        if kind in {"LOCAL_POSITION_NED", "EXTENDED_SYS_STATE", "HEARTBEAT"} and self.parked and self.local is not None:
            if received_at - self.local_at < 0.75:
                self.ground_z_offset = self.local.z

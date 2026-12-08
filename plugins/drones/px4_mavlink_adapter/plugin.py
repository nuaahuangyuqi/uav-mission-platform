import asyncio
import logging
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from math import dist, hypot, isfinite, nan, remainder, tau
from typing import Any, Literal

from pydantic import BaseModel
from pymavlink.dialects.v20 import common as mav

from ump.core.clock import ClockProvider, MonotonicClock, SimClock
from ump.core.models import DroneState, FrameConfig, PointENU
from ump.core.models.geo import GeoOrigin
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS, DiscoveredDrone, DronePlugin, ProgressCallback

from .config import Px4MavlinkConfig
from .coords import FrameMapping, ned_to_enu
from .discovery import discover_px4
from .mavlink_io import MavlinkIO
from .ssh_tunnel import ssh_askpass_env
from .telemetry import (
    PX4_AUTO_LAND, PX4_AUTO_LOITER, PX4_AUTO_RTL, PX4_MANUAL_MODES, PX4_OFFBOARD, STREAM_HZ, WARNING_MAX_AGE, Telemetry,
)

logger = logging.getLogger(__name__)
Terminal = Literal["SUCCEEDED", "FAILED", "PREEMPTED"]
MANUAL_ERROR = "遥控器人工接管(MANUAL)"
HEARTBEAT_LIMIT = 3.0
POSITION_LIMIT = 0.75
OFFBOARD_WARMUP = 1.15  # PX4 要求设定点持续超过 1 个实际秒。
BRAKE_LIMIT = 0.48
RC_DEADMAN_SEC = 0.6


@dataclass
class Command:
    cmd_id: str
    skill: str
    progress: float = 0.0
    terminal: dict[str, Any] | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)


def _number(params: dict[str, Any], key: str, default: float | None = None) -> float:
    value = float(params[key]) if key in params else default
    if value is None or not isfinite(value):
        raise ValueError(f"{key} 须为有限数")
    return value


class Px4MavlinkAdapter(DronePlugin):
    drone_id = "uav_1"
    supports_single_commands = True
    supports_manual_control = True

    def __init__(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self._warned_sim_clock = False
        self.bind_telemetry(clock=clock, world_store=world_store)
        self._lifecycle = asyncio.Lock()
        self._config = Px4MavlinkConfig()
        self._link: MavlinkIO | None = None
        self._reader: asyncio.Task[None] | None = None
        self._action: asyncio.Task[None] | None = None
        self._terminal: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._reset_connection()

    def bind_telemetry(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self._clock = clock if clock is not None else MonotonicClock()
        self._world_store = world_store
        if isinstance(clock, SimClock) and not self._warned_sim_clock:
            logger.warning("PX4 真机或 1x SITL 应使用 MonotonicClock（UMP_CLOCK_MODE=realtime）")
            self._warned_sim_clock = True

    def get_config_model(self) -> type[BaseModel]:
        return Px4MavlinkConfig

    @classmethod
    async def discover(cls, *, timeout_sec: float = 2.5) -> list[DiscoveredDrone]:
        return await discover_px4(timeout_sec)

    def get_capabilities(self) -> tuple[list[str], list[str]]:
        return list(L0_REQUIRED_SKILLS), list(self._config.payloads)

    def _reset_connection(self) -> None:
        self._telemetry = Telemetry()
        self._target: tuple[int, int] | None = None
        self._setup_streams = False
        self._fault: OSError | None = None
        self._ready = asyncio.Event()
        self._connected = False
        self._heartbeat_at = float("-inf")
        self._last_heartbeat_ts = 0.0
        self._manual = False
        self._active: Command | None = None
        self._setpoint: PointENU | None = None
        self._rc_velocity: tuple[float, float, float, float] | None = None
        self._rc_updated_at = float("-inf")
        self._stream_since: float | None = None
        self._native_pending = False
        self._brake: object | None = None
        self._wire_origin: GeoOrigin | None = None
        self._latest: DroneState | None = None
        self._ground_anchor: PointENU | None = None

    async def connect(self, config: BaseModel, frame: FrameConfig) -> None:
        password = config.ssh_password.get_secret_value() if isinstance(config, Px4MavlinkConfig) else ""
        options = Px4MavlinkConfig.model_validate(config.model_dump())
        async with self._lifecycle:
            if self._connected and self._fault is None:
                if options == self._config and frame == self._frame:
                    return
                raise ValueError("变更 PX4 连接配置前须 disconnect()")
            await self._disconnect()
            self._reset_connection()
            if options != self._config:
                self._terminal.clear()
            self._config = options
            self.drone_id = options.drone_id
            self._wire_origin = options.wire_geo_origin
            self._frame = frame.model_copy(deep=True)
            self._mapping = FrameMapping(self._frame, self._wire_origin)
            self._loop = asyncio.get_running_loop()
            self._period = 1.0 / options.offboard_hz
            try:
                async with asyncio.timeout(options.connect_timeout_sec), ssh_askpass_env(password) as ssh_env:
                    transport_options = {"ssh_env": ssh_env} if ssh_env is not None else {}
                    self._link = await MavlinkIO.open(
                        options.connection_url, self._receive, self._link_lost, **transport_options,
                    )
                    self._reader = asyncio.create_task(self._control_loop())
                    await self._ready.wait()
                    if self._fault is not None:
                        raise self._fault
                self._connected = True
            except TimeoutError as exc:
                raise TimeoutError("连接 PX4 超时：未收到选定飞控的心跳、位姿或室外原点") from exc
            finally:
                if not self._connected:
                    await self._disconnect()

    async def disconnect(self) -> None:
        async with self._lifecycle:
            await self._disconnect()

    async def _disconnect(self) -> None:
        self._connected, self._latest = False, None
        self._brake = None
        self._clear_setpoint()
        self._preempt("PX4 已断开", "FAILED")
        link, self._link = self._link, None
        if link is not None:
            link.close()
        for task in (self._reader, self._action):
            if task is not None:
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task
        self._reader = self._action = None
        if link is not None:
            await link.wait_closed()

    def state_in_frame(self, frame: FrameConfig) -> DroneState | None:
        if self._latest is None:
            return None
        mapping = self._mapping if frame == self._frame else FrameMapping(frame, self._wire_origin)
        return self._state(mapping)

    async def update_frame(self, frame: FrameConfig) -> DroneState | None:
        if self._latest is None:
            return None
        mapping = FrameMapping(frame, self._wire_origin)
        state = self._state(mapping)
        if state is None:
            return None
        self._frame, self._mapping = frame.model_copy(deep=True), mapping
        await self._publish()
        return state

    def get_latest_state(self) -> DroneState:
        state = self._state(self._mapping) if self._latest is not None else None
        if state is None:
            raise RuntimeError("PX4 适配器尚无遥测")
        return state

    def _live_local(self, mapping: FrameMapping) -> PointENU | None:
        telemetry = self._telemetry
        local = telemetry.local_pose
        if local is None and mapping.wire is not None and telemetry.global_position is not None:
            fix = telemetry.global_position
            local = mapping.wire.lla_to_enu(fix.lat, fix.lon, fix.alt_amsl)
            yaw = ned_to_enu(0, 0, 0, telemetry.yaw_ned).yaw
            local = local.model_copy(update={"yaw": yaw})
        return local

    def _display_pose(self, mapping: FrameMapping, local: PointENU) -> PointENU:
        telemetry = self._telemetry
        if not telemetry.parked:
            return mapping.to_task(local, telemetry.ground_z_offset)
        anchor = self._ground_anchor
        if anchor is not None:
            yaw_stable = anchor.yaw == local.yaw or (
                anchor.yaw is not None and local.yaw is not None and abs(remainder(local.yaw - anchor.yaw, tau)) < 0.05
            )
            if hypot(local.x - anchor.x, local.y - anchor.y) < 0.25 and yaw_stable:
                local = anchor
        # 锚点存飞控本地坐标，预检用其他任务坐标系读快照时仍可重投影。
        self._ground_anchor = local
        pose = mapping.to_task(local)
        pose.z = 0.0
        return pose

    def _state(self, mapping: FrameMapping) -> DroneState | None:
        telemetry = self._telemetry
        if self._target is None or not mapping.ready:
            return None
        local = self._live_local(mapping)
        if local is None:
            return None
        home = telemetry.home_local
        if mapping.outdoor and telemetry.home_geo is not None:
            geo = telemetry.home_geo
            home_pose = mapping.task.lla_to_enu(geo.lat, geo.lon, geo.alt_amsl)
        else:
            home_pose = mapping.to_task(home) if home is not None else None
        if home_pose is not None:
            if telemetry.parked:
                home_pose.z = 0.0
            elif home is not None and telemetry.ground_z_offset is not None:
                home_pose.z = home.z - telemetry.ground_z_offset
        capabilities, payloads = self.get_capabilities()
        return DroneState(
            drone_id=self.drone_id, adapter_type="px4_mavlink_adapter",
            status=self._status(), pose=self._display_pose(mapping, local), home_pose=home_pose,
            battery_pct=telemetry.battery_pct, capabilities=capabilities, payloads=payloads,
            active_cmd_id=self._active.cmd_id if self._active is not None else None,
            last_heartbeat_ts=self._last_heartbeat_ts,
        )

    def _status(self) -> Literal["OFFLINE", "IDLE", "EXECUTING", "HOVERING", "RTL", "FAULT", "MANUAL"]:
        telemetry = self._telemetry
        if not self._has_heartbeat():
            return "OFFLINE"
        if self._manual:
            return "MANUAL"
        if self._active is not None:
            return "RTL" if telemetry.mode == PX4_AUTO_RTL else "EXECUTING"
        if not telemetry.armed and not telemetry.airborne:
            return "IDLE"
        if telemetry.mode == PX4_AUTO_RTL:
            return "RTL"
        if telemetry.stopped and (telemetry.mode == PX4_AUTO_LOITER or (
            self._holding_offboard() and self._rc_velocity is None
        )):
            return "HOVERING"
        return "EXECUTING"

    def _holding_offboard(self) -> bool:
        return self._telemetry.mode[0] == PX4_OFFBOARD and (self._setpoint is not None or self._rc_velocity is not None)

    def manual_control_block_reason(self) -> str | None:
        telemetry = self._telemetry
        if isinstance(self._clock, SimClock):
            return "PX4 摇杆需要使用实时钟（realtime）"
        if self._manual:
            return MANUAL_ERROR
        if not self._connected or not self._fresh_local() or self._loop.time() - telemetry.attitude_at >= POSITION_LIMIT:
            return "PX4 摇杆需要实时的心跳、本地位姿与航向"
        if not telemetry.armed or not telemetry.airborne:
            return "请先执行起飞，等待 PX4 确认已离地"
        if self._native_pending or self._brake is not None or (
            self._active is not None and self._active.skill not in {"GOTO", "HOVER"}
        ):
            return "PX4 正在起飞、降落、返航或刹停"
        if not self._holding_offboard():
            return "摇杆需要 UMP 已接管的 Offboard，请先通过 UMP 起飞或悬停"
        return None

    async def set_manual_control(
        self, forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> bool:
        velocity = forward_mps, right_mps, up_mps, yaw_rate_rps
        if not all(isfinite(value) for value in velocity):
            raise ValueError("PX4 摇杆量须为有限数")
        if not any(velocity):
            self._hold_after_rc()
            return True
        if self.manual_control_block_reason() is not None or self._active is not None:
            return False
        self._setpoint = None
        self._rc_velocity = velocity
        self._rc_updated_at = self._clock.now()
        return True

    def _hold_after_rc(self) -> None:
        if self._rc_velocity is None:
            return
        # 松杆与断流都锁定最新位置。若遥测已过期，则停发设定点并交给 PX4 丢链保护。
        local = self._telemetry.local_pose if self.manual_control_block_reason() is None else None
        self._clear_setpoint()
        self._setpoint = local

    def _has_heartbeat(self) -> bool:
        # 平台判据走逻辑时钟。实际链路也有 3 秒上限，避免暂停的 SimClock 掩盖断流。
        return (self._target is not None and self._fault is None
                and self._clock.now() - self._last_heartbeat_ts < HEARTBEAT_LIMIT
                and self._loop.time() - self._heartbeat_at < HEARTBEAT_LIMIT)

    def _fresh_local(self) -> bool:
        return self._has_heartbeat() and self._loop.time() - self._telemetry.local_at < POSITION_LIMIT

    async def _publish(self) -> None:
        state = self._state(self._mapping)
        if state is not None:
            self._latest = state
            if self._world_store is not None:
                await self._world_store.update_telemetry(state, received_at=self._last_heartbeat_ts)
            if state.status != "OFFLINE":
                self._ready.set()

    def _receive(self, message: mav.MAVLink_message) -> bool:
        kind = message.get_type()
        source = (message.get_srcSystem(), message.get_srcComponent())
        now = self._loop.time()
        if self._target is None:
            if kind != "HEARTBEAT" or message.autopilot != mav.MAV_AUTOPILOT_PX4:
                return False
            if self._config.target_system is not None and source[0] != self._config.target_system:
                return False
            self._target, self._setup_streams = source, True
        if source != self._target:
            return False
        if kind == "COMMAND_ACK" and self._link is not None:
            sender = self._link.mav
            if message.target_system not in (0, sender.srcSystem) or message.target_component not in (0, sender.srcComponent):
                return False
        previous_mode = self._telemetry.mode
        try:
            received_at = self._clock.now() if kind in {"COMMAND_ACK", "STATUSTEXT"} else now
            self._telemetry.update(kind, message, received_at)
        except ValueError as exc:
            logger.warning("PX4 %s 遥测无效：%s", kind, exc)
            return False
        if not self._telemetry.parked:
            self._ground_anchor = None
        if kind == "HEARTBEAT":
            self._heartbeat_at, self._last_heartbeat_ts = now, self._clock.now()
            self._on_mode(previous_mode)
        if kind in {"HOME_POSITION", "GPS_GLOBAL_ORIGIN", "GLOBAL_POSITION_INT"}:
            self._sync_origin()
        return kind == "HEARTBEAT"

    def _sync_origin(self) -> None:
        telemetry = self._telemetry
        origin = self._config.wire_geo_origin or telemetry.gps_origin or telemetry.home_origin or telemetry.first_global
        # 飞行期间锁住已有原点，避免新到的 HOME 报文把下一个航点横移。
        if origin == self._wire_origin or (self._wire_origin is not None and (telemetry.armed or self._active)):
            return
        self._wire_origin = origin
        self._mapping = FrameMapping(self._frame, origin)

    def _on_mode(self, previous: tuple[int, int]) -> None:
        telemetry = self._telemetry
        if telemetry.mode[0] != PX4_OFFBOARD:
            self._native_pending = False
        manual_mode = telemetry.mode[0] in PX4_MANUAL_MODES
        entering_manual = manual_mode and (telemetry.armed or (self._setpoint is not None and previous != telemetry.mode))
        if entering_manual:
            self._manual = True
            self._clear_setpoint()
            self._brake = None
            self._preempt(MANUAL_ERROR)
        elif self._manual and not telemetry.armed and telemetry.on_ground:
            self._manual = False
        elif previous[0] == PX4_OFFBOARD and telemetry.mode[0] != PX4_OFFBOARD and (
            self._setpoint is not None or self._rc_velocity is not None
        ):
            # 飞控自主离开 Offboard 时停止跟踪。LAND、RTL 和显式切 Loiter 会先清空设定点。
            self._clear_setpoint()
            self._preempt("飞控已退出 Offboard", "FAILED")
        elif not telemetry.armed and telemetry.on_ground and self._active is None and self._brake is None:
            self._clear_setpoint()

    def _link_lost(self, error: OSError) -> None:
        self._fault = error
        self._clear_setpoint()
        self._brake = None
        if self._link is not None:
            self._link.close()
        self._preempt(str(error), "FAILED")
        self._ready.set()
        logger.warning("PX4 MAVLink 链路中断：%s", error)

    async def _control_loop(self) -> None:
        assert self._link is not None
        next_heartbeat = 0.0
        try:
            while self._fault is None:
                now = self._loop.time()
                if now >= next_heartbeat:
                    self._link.heartbeat()
                    next_heartbeat = now + 1.0
                if self._setup_streams:
                    self._setup_streams = False
                    for message, hz in STREAM_HZ.items():
                        if message in {mav.MAVLINK_MSG_ID_LOCAL_POSITION_NED, mav.MAVLINK_MSG_ID_ATTITUDE}:
                            hz = self._config.offboard_hz
                        self._send(mav.MAV_CMD_SET_MESSAGE_INTERVAL, message, round(1e6 / hz))
                    self._send(mav.MAV_CMD_REQUEST_MESSAGE, mav.MAVLINK_MSG_ID_HOME_POSITION)
                    self._send(mav.MAV_CMD_REQUEST_MESSAGE, mav.MAVLINK_MSG_ID_GPS_GLOBAL_ORIGIN)
                if self._target is not None and not self._has_heartbeat():
                    self._clear_setpoint()
                    self._preempt("PX4 心跳超时", "FAILED")
                self._send_setpoint()
                await self._publish()
                await asyncio.sleep(self._period)
        except OSError as exc:
            self._link_lost(exc)

    def _send(self, command: int, *params: float) -> None:
        if self._link is None or self._target is None:
            raise OSError("PX4 尚未建立 MAVLink 链路")
        self._link.command(self._target, command, *params)

    def _send_setpoint(self) -> None:
        if self._rc_velocity is not None:
            if self.manual_control_block_reason() is not None:
                self._clear_setpoint()
                return
            if self._clock.now() - self._rc_updated_at < RC_DEADMAN_SEC:
                assert self._link is not None and self._target is not None and self._telemetry.yaw_ned is not None
                self._link.velocity(self._target, self._telemetry.yaw_ned, *self._rc_velocity)
                return
            self._hold_after_rc()
        if self._setpoint is None or self._manual or not self._fresh_local():
            self._stream_since = None
            return
        assert self._link is not None and self._target is not None
        self._link.position(self._target, self._setpoint)
        if self._stream_since is None:
            self._stream_since = self._loop.time()

    def _clear_setpoint(self) -> None:
        self._setpoint = self._stream_since = None
        self._rc_velocity = None

    def _remember(self, cmd_id: str, status: Terminal, progress: float,
                  result: dict[str, Any], error: str | None = None) -> dict[str, Any]:
        record = {"cmd_id": cmd_id, "status": status, "progress": progress, "result": result, "error": error}
        self._terminal[cmd_id] = record
        if len(self._terminal) > 200:
            self._terminal.popitem(last=False)
        return record

    def _finish(self, command: Command, status: Terminal, error: str | None = None) -> None:
        if self._active is not command:
            return
        state = self._state(self._mapping)
        result = {"pose": state.pose.model_dump()} if state is not None else {}
        progress = 1.0 if status == "SUCCEEDED" else command.progress
        command.terminal = self._remember(command.cmd_id, status, progress, result, error)
        self._active = None
        command.changed.set()

    def _preempt(self, reason: str, status: Terminal = "PREEMPTED") -> None:
        if self._active is not None:
            self._finish(self._active, status, reason)
        if self._action is not None and self._action is not asyncio.current_task():
            self._action.cancel()

    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        if cmd_id in self._terminal:
            return deepcopy(self._terminal[cmd_id])
        command = self._active
        if command is None or command.cmd_id != cmd_id:
            error = self._start_error(skill_name)
            if error is not None:
                return deepcopy(self._remember(cmd_id, "FAILED", 0.0, {}, error))
            command = self._active = Command(cmd_id, skill_name)
            self._action = asyncio.create_task(self._run(command, params.copy()))
        # 回调单独等待，慢回调不阻塞设定点流。重复调用共享同一个终态。
        reported = -1.0
        while command.terminal is None:
            command.changed.clear()
            if command.progress > reported:
                reported = command.progress
                await progress_cb(reported)
                continue
            await command.changed.wait()
        terminal = command.terminal
        if terminal["status"] == "SUCCEEDED" and reported < 1.0:
            await progress_cb(1.0)
        return deepcopy(terminal)

    def _start_error(self, skill: str) -> str | None:
        if not self._connected or not self._has_heartbeat():
            return "PX4 尚未连接或心跳超时"
        if self._manual:
            return MANUAL_ERROR
        if self._active is not None or self._brake is not None or self._rc_velocity is not None:
            return "PX4 正在执行或刹停"
        if skill not in L0_REQUIRED_SKILLS:
            return f"PX4 不支持动作 {skill}"
        return None

    async def _run(self, command: Command, params: dict[str, Any]) -> None:
        finite = command.skill != "HOVER" or params.get("duration") is not None
        timeout = self._config.command_timeout_sec / self._clock.time_scale() if finite else None
        try:
            async with asyncio.timeout(timeout):
                await self._perform(command, params)
            self._finish(command, "SUCCEEDED")
        except TimeoutError:
            self._hold_on_failure()
            self._finish(command, "FAILED", f"{command.skill} 等待飞控状态超时")
        except (ValueError, TypeError, KeyError, RuntimeError) as exc:
            self._hold_on_failure()
            self._finish(command, "FAILED", str(exc))
        except OSError as exc:
            self._link_lost(exc)

    def _hold_on_failure(self) -> None:
        if self._fresh_local() and self._telemetry.armed and self._holding_offboard():
            self._setpoint = self._telemetry.local_pose
        else:
            self._clear_setpoint()

    async def _perform(self, command: Command, params: dict[str, Any]) -> None:
        telemetry = self._telemetry
        skill = command.skill
        if skill == "HOVER":
            duration = _number(params, "duration") if params.get("duration") is not None else None
            if duration is not None and duration < 0:
                raise ValueError("悬停时长须为非负数")
            if telemetry.airborne:
                await self._enter_offboard()
            if duration is None:
                await asyncio.Future()
            else:
                await self._clock.sleep(duration)
                if telemetry.airborne:
                    await self._until(self._fresh_local)
            return
        if skill in {"RTL", "LAND"}:
            if not telemetry.armed and telemetry.on_ground:
                return
            if skill == "RTL" and params.get("return_altitude") is not None:
                altitude = _number(params, "return_altitude")
                pose = self._live_task_pose()
                if altitude > pose.z:
                    goal = self._mapping.to_local(pose.model_copy(update={"z": altitude}), telemetry.ground_z_offset)
                    await self._enter_offboard()
                    await self._move(command, goal, self._config.default_speed, report=False)
            self._native_action(skill)
            await self._until(lambda: self._has_heartbeat() and telemetry.on_ground and not telemetry.armed)
            return

        pose = self._live_task_pose()
        if skill == "TAKEOFF":
            altitude = _number(params, "altitude")
            if telemetry.airborne and pose.z >= altitude - 0.3:
                return
            if altitude <= pose.z:
                raise ValueError("起飞目标须高于当前高度")
        else:
            if not telemetry.airborne:
                raise ValueError("GOTO 要求无人机已在空中")
            goal = self._mapping.to_local(PointENU(
                x=_number(params, "x"), y=_number(params, "y"), z=_number(params, "z"),
                yaw=_number(params, "yaw") if params.get("yaw") is not None else pose.yaw,
            ), telemetry.ground_z_offset)
        speed = _number(params, "speed", self._config.default_speed)
        if not 0.1 < speed <= 20.0:
            raise ValueError("速度须大于 0.1 且不超过 20 米每秒")
        await self._enter_offboard()
        if skill == "TAKEOFF" and not telemetry.armed:
            if not telemetry.on_ground:
                raise ValueError("等待飞控确认在地面后才能解锁")
            async with asyncio.timeout(5.0):
                await self._send_and_confirm(mav.MAV_CMD_COMPONENT_ARM_DISARM, "解锁", lambda: telemetry.armed, 1)
        if skill == "TAKEOFF":
            # 预流和等解锁期间地面零偏还可能更新。以解锁后的基准和实时水平位置生成最终目标。
            pose = self._live_task_pose()
            goal = self._mapping.to_local(pose.model_copy(update={"z": altitude}), telemetry.ground_z_offset)
        await self._move(command, goal, speed)

    def _live_task_pose(self) -> PointENU:
        local = self._live_local(self._mapping)
        if local is None:
            raise RuntimeError("PX4 尚无本地位姿")
        return self._mapping.to_task(local, self._telemetry.ground_z_offset)

    async def _send_and_confirm(self, command: int, label: str, confirmed: Callable[[], bool], *params: float) -> None:
        telemetry = self._telemetry
        previous = telemetry.command_acks.get(command)
        self._send(command, *params)
        while True:
            # ACK 没有平台 cmd_id。只消费发送后收到的同命令新回执，成功仍需心跳确认。
            ack = telemetry.command_acks.get(command)
            if ack is not None and ack is not previous and ack.result not in (mav.MAV_RESULT_ACCEPTED, mav.MAV_RESULT_IN_PROGRESS):
                entry = mav.enums["MAV_RESULT"].get(ack.result)
                code = entry.name.removeprefix("MAV_RESULT_") if entry else str(ack.result)
                reason = f"PX4 拒绝{label}({code})"
                if self._clock.now() - telemetry.warning_at <= WARNING_MAX_AGE:
                    reason += f"：{telemetry.warning_text}"
                raise RuntimeError(reason)
            if confirmed() and self._has_heartbeat():
                return
            await asyncio.sleep(min(0.02, self._period))

    async def _until(self, predicate: Callable[[], bool]) -> None:
        while not predicate():
            await asyncio.sleep(min(0.02, self._period))

    async def _enter_offboard(self) -> None:
        if not self._fresh_local() or self._telemetry.local_pose is None:
            raise RuntimeError("Offboard 控制需要新鲜的 PX4 本地位姿与航向")
        if self._native_pending:
            raise RuntimeError("等待飞控确认离开 Offboard 后才能重新进入")
        self._setpoint = self._telemetry.local_pose
        if self._telemetry.mode[0] == PX4_OFFBOARD:
            return
        async with asyncio.timeout(5.0):
            await self._until(lambda: self._stream_since is not None
                              and self._loop.time() - self._stream_since >= OFFBOARD_WARMUP)
            await self._send_and_confirm(mav.MAV_CMD_DO_SET_MODE, "切换 Offboard",
                                         lambda: self._telemetry.mode[0] == PX4_OFFBOARD,
                                         mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, PX4_OFFBOARD)

    async def _move(self, command: Command, goal: PointENU, speed: float, *, report: bool = True) -> None:
        desired = (goal.x, goal.y, goal.z)
        assert self._setpoint is not None
        total = dist((self._setpoint.x, self._setpoint.y, self._setpoint.z), desired)
        if total == 0:
            # 原地 GOTO 也可能包含新的航向。
            self._setpoint = goal
            self._send_setpoint()
        while True:
            position, setpoint = self._telemetry.local, self._setpoint
            if self._fresh_local() and position is not None and setpoint is not None:
                position_error = dist((position.x, position.y, position.z), desired)
                if report and total > 0:
                    value = min(0.99, 1 - position_error / total)
                    if value - command.progress >= 0.001:
                        command.progress = value
                        command.changed.set()
                target_error = dist((setpoint.x, setpoint.y, setpoint.z), desired)
                if target_error == 0 and hypot(position.x - goal.x, position.y - goal.y) < 0.5:
                    if abs(position.z - goal.z) < 0.3 and self._telemetry.stopped and self._telemetry.airborne:
                        return
                lead = dist((setpoint.x, setpoint.y, setpoint.z), (position.x, position.y, position.z))
                if target_error > 0 and lead <= max(0.25, speed * 0.35):
                    ratio = speed * self._period / target_error
                    self._setpoint = goal if ratio >= 1 else PointENU(
                        x=setpoint.x + (goal.x - setpoint.x) * ratio,
                        y=setpoint.y + (goal.y - setpoint.y) * ratio,
                        z=setpoint.z + (goal.z - setpoint.z) * ratio,
                        yaw=goal.yaw,
                    )
            await asyncio.sleep(self._period)

    def _native_action(self, skill: str) -> None:
        self._clear_setpoint()
        if skill == "RTL":
            self._send(mav.MAV_CMD_NAV_RETURN_TO_LAUNCH)
        else:
            # NaN 经纬度及航向表示在当前位置按当前航向降落。
            self._send(mav.MAV_CMD_NAV_LAND, 0, 0, 0, nan, nan, nan, nan)
        self._native_pending = self._telemetry.mode[0] == PX4_OFFBOARD

    def _brake_now(self) -> None:
        telemetry = self._telemetry
        self._clear_setpoint()
        if (not self._native_pending and telemetry.mode[0] == PX4_OFFBOARD
                and self._fresh_local() and telemetry.local_pose is not None):
            self._setpoint = telemetry.local_pose
            self._send_setpoint()
        else:
            if telemetry.airborne or (telemetry.armed and not telemetry.on_ground):
                self._send(mav.MAV_CMD_DO_SET_MODE, mav.MAV_MODE_FLAG_CUSTOM_MODE_ENABLED, *PX4_AUTO_LOITER)
        if telemetry.armed and telemetry.on_ground and self._fresh_local() and telemetry.stopped:
            self._send(mav.MAV_CMD_COMPONENT_ARM_DISARM, 0)

    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        if self._active is None or self._active.cmd_id != cmd_id or self._manual:
            return False
        before = self._telemetry.position_seq
        brake = self._brake = object()
        self._preempt("指令已取消")
        try:
            self._brake_now()
            async with asyncio.timeout(min(BRAKE_LIMIT, timeout_sec / self._clock.time_scale())):
                await self._until(lambda: self._brake is not brake or (
                    self._fresh_local() and self._telemetry.position_seq > before and self._telemetry.stopped
                    and self._status() in {"HOVERING", "IDLE"}
                ))
            if self._brake is not brake:
                return False
            await self._publish()
            return self._brake is brake
        except TimeoutError:
            return False
        except OSError as exc:
            self._link_lost(exc)
            return False
        finally:
            if self._brake is brake:
                self._brake = None

    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        if mode not in {"HOVER", "RTL"}:
            raise ValueError(f"不支持的 PX4 急停模式：{mode}")
        if self._manual:
            return
        if not self._connected or not self._has_heartbeat():
            raise OSError("PX4 心跳不可用，无法下发急停")
        self._brake = None
        self._preempt(f"急停接管：{mode}")
        try:
            if mode == "RTL" and (self._telemetry.armed or self._telemetry.airborne):
                self._native_action(mode)
            else:
                self._brake_now()
        except OSError as exc:
            self._link_lost(exc)
            raise
        await self._publish()

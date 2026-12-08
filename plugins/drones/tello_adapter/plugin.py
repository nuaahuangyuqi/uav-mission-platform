import asyncio
import logging
import math
import os
import socket
from collections import OrderedDict
from collections.abc import Callable
from contextlib import suppress
from copy import deepcopy
from dataclasses import dataclass, field
from threading import Lock
from typing import Any, Literal
from uuid import uuid4

from pydantic import BaseModel

from ump.core.clock import ClockProvider, MonotonicClock
from ump.core.models import DroneState, FrameConfig, GeoTransformer, PointENU
from ump.core.validator import Validator
from ump.core.world_store import HEARTBEAT_TIMEOUT, WorldStore
from ump.interfaces import DiscoveredDrone, DronePlugin, L0_REQUIRED_SKILLS, ProgressCallback

from .config import COMMAND_PORT, DEFAULT_HOST, STATE_PORT, TelloConfig
from .tello_io import Telemetry, TelloIO, TelloReplyError, listen_udp, receive_udp, tello_wifi_interface
from .video import TelloVideo, find_ffmpeg

logger = logging.getLogger(__name__)
# 暂存接入与发现也占用单机通道，防止 command 探针重置现有 SDK 会话。
_wifi_slot = Lock()
GROUND_HEIGHT_M = 0.15
NATIVE_TAKEOFF_M = 0.8
POSITION_TOLERANCE_M = 0.20
BRAKE_TIMEOUT_SEC = 3.0
RC_TIMEOUT_SEC = 0.6
MAX_MOTION_REPLY_SEC = 13.0
SDK_SOURCE_PORT = 8889
KEEPALIVE_TIMEOUT_SEC = 2.0
KEEPALIVE_FAILURE_LIMIT = 3
LINK_RETRY_SEC = 2.0
VIDEO_RETRY_SEC = 2.0
VIDEO_RETRY_LIMIT = 3


@dataclass
class Command:
    cmd_id: str
    skill: str
    progress: float = 0.0
    terminal: dict[str, Any] | None = None
    changed: asyncio.Event = field(default_factory=asyncio.Event)


class TelloDroneAdapter(DronePlugin):
    drone_id = "tello_1"
    supports_single_commands = True
    supports_manual_control = True
    supports_priority_land = True
    default_manual_takeoff_altitude_m = NATIVE_TAKEOFF_M
    uses_task_flight_limits = True

    def __init__(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self.bind_telemetry(clock=clock, world_store=world_store)
        self._lifecycle = asyncio.Lock()
        self._stop_lock = asyncio.Lock()
        self._terminal: OrderedDict[str, dict[str, Any]] = OrderedDict()
        self._config = TelloConfig()
        self._owns_wifi = False
        self._io: TelloIO | None = None
        self._state_socket: socket.socket | None = None
        self._reader: asyncio.Task[None] | None = None
        self._keeper: asyncio.Task[None] | None = None
        self._action: asyncio.Task[None] | None = None
        self._brake_task: asyncio.Task[None] | None = None
        self._landing_pending: Command | None = None
        self._active: Command | None = None
        self._video: TelloVideo | None = None
        self._ffmpeg: str | None = None
        self._video_retry_at: float | None = None
        self._video_retries = 0
        self._stream_requested = False
        self._connected = False
        self._reset_telemetry()

    def bind_telemetry(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self._clock = clock if clock is not None else MonotonicClock()
        self._world_store = world_store

    def get_config_model(self) -> type[BaseModel]:
        return TelloConfig

    @classmethod
    async def discover(cls, *, timeout_sec: float = 2.5) -> list[DiscoveredDrone]:
        if not _wifi_slot.acquire(blocking=False):
            return []
        host = os.environ.get("UMP_TELLO_DISCOVER_HOST", DEFAULT_HOST)
        clock = MonotonicClock()
        try:
            # 独占状态端口也保护同一台电脑上其他使用标准状态端口的进程。
            with listen_udp(STATE_PORT):
                async with asyncio.timeout(timeout_sec / clock.time_scale()):
                    link = await cls._open_link(host, COMMAND_PORT, clock)
                    try:
                        await link.request("command", timeout_sec)
                    finally:
                        link.close()
        except (OSError, TimeoutError):
            return []
        finally:
            _wifi_slot.release()
        return [DiscoveredDrone(
            plugin_id="tello_adapter", suggested_drone_id="tello_1", endpoint=f"udp://{host}:{COMMAND_PORT}",
            config={"host": host, "enable_video": True}, summary="DJI Tello (Wi-Fi AP)",
        )]

    @staticmethod
    async def _open_link(host: str, port: int, clock: ClockProvider) -> TelloIO:
        addresses = await asyncio.get_running_loop().getaddrinfo(
            host, port, family=socket.AF_INET, type=socket.SOCK_DGRAM,
        )
        address = addresses[0][4]
        endpoint = address[0], address[1]
        interface = await tello_wifi_interface(endpoint[0])
        # 扫描和连接都复用官方单机示例的本地控制端口，避免换源端口后飞控回执发到旧端口。
        source_port = SDK_SOURCE_PORT if endpoint == (DEFAULT_HOST, COMMAND_PORT) else 0
        return TelloIO(endpoint, clock, interface=interface, source_port=source_port)

    def _reset_telemetry(self) -> None:
        self._ready = asyncio.Event()
        self._sample: Telemetry | None = None
        self._heartbeat = 0.0
        self._sequence = self._still_samples = self._ground_samples = 0
        self._airborne_still_samples = 0
        self._yaw_zero = 0.0
        self._airborne = self._braking = self._fault = False
        self._manual_at: float | None = None

    async def connect(self, config: BaseModel, frame: FrameConfig) -> None:
        options = TelloConfig.model_validate(config.model_dump())
        async with self._lifecycle:
            if self._connected:
                if options == self._config and frame == self._frame:
                    return
                raise ValueError("变更 Tello 连接配置前请先断开")
            self._set_frame(frame)
            if not _wifi_slot.acquire(blocking=False):
                raise OSError("本机已有 Tello 在接入、飞行或扫描，请先释放该连接")
            self._owns_wifi = True
            self._reset_telemetry()
            if options != self._config:
                self._terminal.clear()
            self._config, self.drone_id = options, options.drone_id
            self._pose = self._home = PointENU(x=options.home_x_m, y=options.home_y_m, z=0, yaw=options.home_yaw_rad)
            waiting_for = f"SDK 握手回执（{options.host}:{options.command_port}）"
            try:
                async with asyncio.timeout(options.connect_timeout_sec / self._clock.time_scale()):
                    self._state_socket = listen_udp(options.state_port)
                    self._io = await self._open_link(options.host, options.command_port, self._clock)
                    host = self._io.endpoint[0]
                    self._reader = asyncio.create_task(self._read_states(self._state_socket, host))
                    await self._io.request("command", options.connect_timeout_sec)
                    waiting_for = f"首帧有效遥测（本机 UDP {options.state_port}）"
                    await self._ready.wait()
                if self._airborne:
                    raise ValueError("请让 Tello 落地后接入，以便校准室内起飞点")
                if options.enable_video:
                    self._ffmpeg = find_ffmpeg()
                    if self._ffmpeg is None:
                        logger.warning("未找到 ffmpeg，Tello 图传不可用，飞行控制仍可使用")
                    else:
                        await self._start_video(self._ffmpeg, min(2.0, options.connect_timeout_sec))
                self._connected = True
                self._keeper = asyncio.create_task(self._maintain_link())
                await self._publish()
            except TimeoutError as exc:
                raise OSError(f"连接 Tello 超时：未收到{waiting_for}") from exc
            finally:
                if not self._connected:
                    await self._disconnect()

    async def disconnect(self) -> None:
        async with self._lifecycle, self._stop_lock:
            await self._disconnect()

    async def _disconnect(self) -> None:
        self._connected = False
        try:
            await self._cancel_task(self._action)
            if self._active is not None:
                self._finish(self._active, "FAILED", "Tello 已断开")
            await self._cancel_task(self._keeper)
            await self._cancel_task(self._reader)
            if self._io is not None:
                with suppress(OSError):
                    self._io.send_rc(0, 0, 0, 0)
                if self._stream_requested:
                    with suppress(OSError, TimeoutError):
                        await self._io.request("streamoff", 1.0)
        finally:
            try:
                if self._io is not None:
                    self._io.close()
                if self._state_socket is not None:
                    self._state_socket.close()
                if self._video is not None:
                    await self._video.close()
            finally:
                self._io = self._state_socket = self._video = None
                self._action = self._keeper = self._reader = None
                self._ffmpeg = self._video_retry_at = None
                self._video_retries = 0
                self._stream_requested = False
                self._reset_telemetry()
                if self._owns_wifi:
                    _wifi_slot.release()
                    self._owns_wifi = False

    @staticmethod
    async def _cancel_task(task: asyncio.Task[None] | None) -> None:
        if task is not None:
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task

    async def _read_states(self, sock: socket.socket, host: str) -> None:
        try:
            while True:
                data, address = await receive_udp(sock, 2048)
                if address[0] == host and (sample := Telemetry.parse(data)) is not None:
                    self._integrate(sample)
                    self._ready.set()
                    if self._connected:
                        await self._publish()
        except OSError as exc:
            logger.warning("Tello 状态通道中断：%s", exc)

    def _integrate(self, sample: Telemetry) -> None:
        now = self._clock.now()
        if self._sample is None:
            self._yaw_zero = sample.yaw
        yaw = self._config.home_yaw_rad - math.radians(sample.yaw - self._yaw_zero)
        dt = min(0.25, max(0.0, now - self._heartbeat)) if self._sample is not None else 0.0
        self._sample, self._heartbeat = sample, now
        self._sequence += 1
        self._still_samples = self._still_samples + 1 if sample.stopped else 0
        near_ground = max(sample.altitude, sample.height or 0.0) <= GROUND_HEIGHT_M
        self._airborne_still_samples = (
            self._airborne_still_samples + 1 if not near_ground and sample.stopped else 0
        )
        self._ground_samples = self._ground_samples + 1 if near_ground else 0
        if not near_ground:
            self._airborne = True
        elif self._ground_samples >= 3:
            self._airborne = False
            self._manual_at = None

        x, y = self._pose.x, self._pose.y
        # SDK 机体系 x 向前、y 向左。SDK 正偏航为顺时针，ENU 正偏航为逆时针。
        if self._airborne and self._ground_samples == 0:
            forward, left = sample.forward or 0.0, sample.left or 0.0
            x += (forward * math.cos(yaw) - left * math.sin(yaw)) * dt
            y += (forward * math.sin(yaw) + left * math.cos(yaw)) * dt
        self._pose = PointENU(x=x, y=y, z=sample.altitude if self._airborne else 0.0, yaw=yaw)

    def _set_frame(self, frame: FrameConfig) -> None:
        if frame.mode != "indoor":
            raise ValueError("Tello 光流定位只支持室内场地")
        self._frame = frame.model_copy(deep=True)
        self._transform = GeoTransformer(self._frame)

    def state_in_frame(self, frame: FrameConfig) -> DroneState | None:
        if not self._connected or frame.mode != "indoor":
            return None
        return self._state(GeoTransformer(frame))

    async def update_frame(self, frame: FrameConfig) -> DroneState | None:
        if not self._connected:
            return None
        self._set_frame(frame)
        await self._publish()
        return self.get_latest_state()

    def _fresh(self) -> bool:
        return self._sample is not None and self._clock.now() - self._heartbeat <= HEARTBEAT_TIMEOUT

    def _state(self, mapping: GeoTransformer) -> DroneState:
        assert self._sample is not None
        status: Literal["OFFLINE", "IDLE", "EXECUTING", "HOVERING", "RTL", "FAULT", "MANUAL"]
        if not self._fresh():
            status = "OFFLINE"
        elif self._fault:
            status = "FAULT"
        elif self._braking:
            status = "EXECUTING"
        elif self._active is not None:
            status = "RTL" if self._active.skill == "RTL" else "EXECUTING"
        elif self._manual_at is not None:
            status = "MANUAL"
        else:
            status = "HOVERING" if self._airborne else "IDLE"
        skills, payloads = self.get_capabilities()
        return DroneState(
            drone_id=self.drone_id, adapter_type="tello_adapter", status=status,
            pose=mapping.fleet_to_enu(self._pose), home_pose=mapping.fleet_to_enu(self._home),
            battery_pct=self._sample.battery, capabilities=skills, payloads=payloads,
            active_cmd_id=self._active.cmd_id if self._active is not None else None, last_heartbeat_ts=self._heartbeat,
        )

    def get_latest_state(self) -> DroneState:
        if not self._connected or self._sample is None:
            raise RuntimeError("Tello 尚未连接")
        return self._state(self._transform)

    async def _publish(self) -> None:
        if self._connected and self._world_store is not None:
            await self._world_store.update_telemetry(self.get_latest_state(), received_at=self._heartbeat)

    def _link(self) -> TelloIO:
        if self._io is None:
            raise OSError("Tello 控制通道尚未连接")
        return self._io

    async def _maintain_link(self) -> None:
        missed_replies = 0
        retry_at = 0.0
        while True:
            await self._clock.sleep(min(0.1, self._config.keepalive_interval_sec))
            link = self._link()
            try:
                if self._manual_at is not None and (
                    not self._fresh() or self._clock.now() - self._manual_at >= RC_TIMEOUT_SEC
                ):
                    link.send_rc(0, 0, 0, 0)
                    self._manual_at = None
                    await self._publish()
            except OSError as exc:
                self._fault = True
                self._manual_at = None
                logger.warning("Tello 遥控归零失败：%s", exc)
                await self._publish()

            if (not self._fresh() or self._landing_pending or self._braking or self._manual_at is not None
                    or (self._active is not None and self._active.skill != "HOVER")):
                continue
            now = self._clock.now()
            idle_for = 0.0 if self._fault else self._config.keepalive_interval_sec
            if now >= retry_at and now - link.last_sent >= idle_for:
                try:
                    if await link.request("battery?", KEEPALIVE_TIMEOUT_SEC, idle_for=idle_for):
                        missed_replies = 0
                        if self._fault:
                            self._fault = False
                            await self._publish()
                except TelloReplyError as exc:
                    missed_replies = 0
                    logger.warning("Tello 保活收到拒绝回执：%s", exc)
                except (OSError, TimeoutError) as exc:
                    missed_replies += 1
                    logger.warning("Tello 保活连续 %d 次无响应：%s", missed_replies, str(exc) or "电量查询超时")
                    if missed_replies >= KEEPALIVE_FAILURE_LIMIT and not self._fault:
                        self._fault = True
                        await self._publish()
                if self._fault:
                    retry_at = self._clock.now() + LINK_RETRY_SEC
            if self._fresh() and not self._fault:
                await self._recover_video()

    def get_capabilities(self) -> tuple[list[str], list[str]]:
        return list(L0_REQUIRED_SKILLS), ["rgb_camera"] if self._video_ready() else []

    def _video_ready(self) -> bool:
        if self._connected:
            return self._video is not None and self._video.running and self._stream_requested
        return self._config.enable_video and find_ffmpeg() is not None

    async def _start_video(self, ffmpeg: str, timeout_sec: float) -> None:
        link = self._link()
        video = TelloVideo(link.endpoint[0], self._config.video_port, self._clock)
        try:
            await video.start(ffmpeg)
            self._stream_requested = True
            await link.request("streamon", timeout_sec)
        except (OSError, TimeoutError) as exc:
            logger.warning("Tello 图传启动失败：%s", exc)
        else:
            self._video = video
        finally:
            if self._video is None:
                await video.close()

    async def _recover_video(self) -> None:
        if (self._ffmpeg is None or self._video_retries >= VIDEO_RETRY_LIMIT
                or (self._video is not None and self._video.running)):
            self._video_retry_at = None
            return
        now = self._clock.now()
        if self._video_retry_at is None:
            self._video_retry_at = now + VIDEO_RETRY_SEC
            return
        if now < self._video_retry_at:
            return
        # 只在控制通道空闲时重启。优先降落和刹停可以取消保活任务，抢回控制通道。
        if self._manual_at is not None or self._landing_pending or self._braking or (
            self._active is not None and self._active.skill != "HOVER"
        ):
            return
        self._video_retries += 1
        self._video_retry_at = now + VIDEO_RETRY_SEC
        if self._video is not None:
            await self._video.close()
            self._video = None
        logger.warning("Tello 图传解码器中断，重启 %d/%d", self._video_retries, VIDEO_RETRY_LIMIT)
        await self._start_video(self._ffmpeg, 0.8)

    async def fetch_camera_frame(self, kind: Literal["rgb", "depth"]) -> tuple[bytes, str] | None:
        if kind == "rgb" and self._video_ready() and self._video is not None and self._video.latest is not None:
            return self._video.latest, "image/jpeg"
        return None

    async def fetch_camera_info(self) -> dict[str, Any] | None:
        if not self._connected or not self._video_ready() or self._video is None:
            return None
        timestamp = self._video.latest_at
        return {
            "width": 960, "height": 720, "hfov_deg": 70.2, "vfov_deg": 55.6, "pitch_deg": 0.0,
            "diagonal_fov_deg": 82.6, "timestamp": timestamp if timestamp is not None else self._clock.now(),
        }

    def manual_control_block_reason(self) -> str | None:
        if not self._connected or not self._fresh() or self._fault:
            return "Tello 遥测不可用或刹停未确认"
        if not self._airborne:
            return "Tello 处于地面待命状态，请先起飞后再推杆"
        if self._landing_pending or self._braking or (
            self._active is not None and self._active.skill not in {"GOTO", "HOVER"}
        ):
            return "Tello 正在起降、返航或刹停，请等待动作结束"
        return None

    async def set_manual_control(
        self, forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> bool:
        values = (right_mps, forward_mps, up_mps, yaw_rate_rps)
        if not self._connected or not all(math.isfinite(value) for value in values):
            return False
        moving = any(values)
        if moving and (self.manual_control_block_reason() or self._active is not None):
            return False
        if not moving and self._active is not None:
            return True
        # 线速度用 1 m/s 对应满杆，偏航 2 rad/s 对应满杆。正偏航直接映射为右转。
        lr, fb, ud, yaw = (round(max(-100, min(100, value * scale)))
                           for value, scale in zip(values, (100, 100, 100, 50), strict=True))
        self._link().send_rc(lr, fb, ud, yaw)
        self._manual_at = self._clock.now() if any((lr, fb, ud, yaw)) else None
        await self._publish()
        return True

    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        if cmd_id in self._terminal:
            return deepcopy(self._terminal[cmd_id])
        command = self._active
        if command is None or command.cmd_id != cmd_id:
            command = Command(cmd_id, skill_name)
            if skill_name == "LAND":
                command = await self._start_landing(command)
            else:
                if error := self._start_error(skill_name):
                    return deepcopy(self._finish(command, "FAILED", error))
                self._launch(command, params.copy())
        # 由独立任务持有原语。调用方取消等待或重复传入 ID 都不会重复发送动作。
        reported = -1.0
        while command.terminal is None:
            command.changed.clear()
            if command.progress > reported:
                reported = command.progress
                await progress_cb(reported)
            else:
                await command.changed.wait()
        terminal = command.terminal
        if terminal["status"] == "SUCCEEDED" and reported < 1.0:
            await progress_cb(1.0)
        return deepcopy(terminal)

    async def _start_landing(self, command: Command) -> Command:
        if self._landing_pending:
            if self._landing_pending.cmd_id == command.cmd_id:
                return self._landing_pending
            self._finish(command, "FAILED", "已有立即降落请求")
            return command
        self._landing_pending = command
        try:
            # 悬停急停可能占着锁等待回执。先中断它的等待，再接管控制。
            if self._brake_task is not None:
                self._brake_task.cancel()
            async with self._stop_lock:
                previous = self._active
                if previous is not None and previous.cmd_id == command.cmd_id:
                    return previous
                if not self._connected or (previous is not None and previous.skill == "LAND"):
                    self._finish(command, "FAILED", "Tello 尚未连接或已有降落指令")
                    return command
                await self._cancel_task(self._action)
                if previous is not None:
                    self._finish(previous, "PREEMPTED", "Tello 降落接管")
                self._launch(command, {})
                return command
        finally:
            self._landing_pending = None

    def _start_error(self, skill_name: str) -> str | None:
        if not self._connected or not self._fresh() or self._fault:
            return "Tello 遥测不可用或刹停未确认"
        if self._active is not None or self._braking or self._manual_at is not None or self._landing_pending:
            return "Tello 已有动作、刹停或遥控正在进行"
        if skill_name not in L0_REQUIRED_SKILLS:
            return f"Tello 不支持动作 {skill_name}"
        return None

    def _launch(self, command: Command, params: dict[str, Any]) -> None:
        self._active = command
        self._action = asyncio.create_task(self._run(command, params), name=command.cmd_id)

    @staticmethod
    def _progress(command: Command, value: float) -> None:
        command.progress = min(0.99, max(command.progress, value))
        command.changed.set()

    def _finish(self, command: Command, status: str, error: str | None = None) -> dict[str, Any]:
        record = {
            "cmd_id": command.cmd_id, "status": status, "result": {}, "error": error,
            "progress": 1.0 if status == "SUCCEEDED" else command.progress,
        }
        self._terminal[command.cmd_id] = command.terminal = record
        if len(self._terminal) > 200:
            self._terminal.popitem(last=False)
        if self._active is command:
            self._active = None
        command.changed.set()
        return record

    async def _run(self, command: Command, params: dict[str, Any]) -> None:
        try:
            await self._perform(command, params)
        except (TimeoutError, OSError) as exc:
            error = str(exc) or f"Tello {command.skill} 等待回执或遥测超时"
            # 长动作的回执超时后，只有停稳确认才能重新开放控制。
            if command.skill == "LAND":
                # 降落可能正在进行，这时不能再发 stop 打断。
                self._fault = True
            else:
                try:
                    await self._brake(BRAKE_TIMEOUT_SEC)
                except (OSError, TimeoutError) as brake_error:
                    self._fault = True
                    error += f"。刹停未确认：{str(brake_error) or '等待遥测超时'}"
            self._finish(command, "FAILED", error)
        except (TypeError, ValueError, KeyError) as exc:
            self._finish(command, "FAILED", str(exc))
        else:
            self._finish(command, "SUCCEEDED")
        await self._publish()

    async def _perform(self, command: Command, params: dict[str, Any]) -> None:
        skill = command.skill
        if skill == "TAKEOFF":
            await self._takeoff(command, self._number(params["altitude"], "起飞高度"))
        elif skill == "GOTO":
            if not self._airborne:
                raise ValueError("请先起飞再执行航点")
            target = self._transform.enu_to_fleet(PointENU.model_validate(params))
            speed = self._number(params.get("speed", self._config.default_speed_mps), "航速")
            if speed <= 0:
                raise ValueError("Tello 航速须为正数")
            await self._fly_to(command, target, max(0.1, min(speed, 1.0)))
            if target.yaw is not None:
                await self._turn_to(target.yaw)
        elif skill == "HOVER":
            duration = params.get("duration")
            if duration is None:
                while self._fresh():
                    await self._clock.sleep(0.25)
            else:
                duration = self._number(duration, "悬停时长")
                if duration < 0:
                    raise ValueError("悬停时长须为非负数")
                await self._clock.sleep(duration)
                if self._fresh():
                    return
            raise OSError("Tello 悬停时遥测已断开")
        elif skill == "LAND":
            await self._land(priority=True)
        else:
            await self._return_home(command, params.get("return_altitude"))

    @staticmethod
    def _number(value: Any, title: str) -> float:
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise ValueError(f"{title}须为有限数")
        return float(value)

    async def _send(self, message: str) -> None:
        # 预留时间处理超时、刹停或发保活，避免碰到固件 15 秒无指令降落。
        await self._link().request(message, min(self._config.command_timeout_sec, MAX_MOTION_REPLY_SEC))

    async def _wait_until(self, predicate: Callable[[], bool], timeout_sec: float) -> None:
        async with asyncio.timeout(timeout_sec / self._clock.time_scale()):
            while True:
                if not self._fresh():
                    raise OSError("Tello 遥测已断开")
                if predicate():
                    return
                await self._clock.sleep(0.04)

    async def _wait_stopped(self, after: int, timeout_sec: float = 2.0) -> None:
        await self._wait_until(lambda: self._sequence >= after + 2 and self._still_samples >= 2, timeout_sec)

    async def _takeoff(self, command: Command, altitude: float) -> None:
        pose = self._transform.fleet_to_enu(self._pose)
        if altitude <= 0 or altitude > self._frame.max_alt:
            raise ValueError("Tello 起飞高度超出场地限高")
        if self._airborne and pose.z >= altitude - 0.3:
            return
        target = self._transform.enu_to_fleet(PointENU(x=pose.x, y=pose.y, z=altitude))
        if not self._airborne:
            if self._transform.fleet_to_enu(PointENU(x=0, y=0, z=NATIVE_TAKEOFF_M)).z > self._frame.max_alt:
                raise ValueError("场地限高低于 Tello 原生起飞高度")
            self._check_route(self._pose, target)
            await self._native_takeoff(target.z, require_ack=altitude > 1.0)
        self._progress(command, 0.4)
        if altitude > 1.0 and target.z - self._pose.z > POSITION_TOLERANCE_M:
            await self._fly_to(command, PointENU(x=self._pose.x, y=self._pose.y, z=target.z),
                               self._config.default_speed_mps, start_progress=0.4)

    async def _native_takeoff(self, target_z: float, *, require_ack: bool) -> None:
        self._airborne_still_samples = 0
        minimum_height = max(GROUND_HEIGHT_M + 0.1, min(target_z, NATIVE_TAKEOFF_M) - 0.3)
        budget = min(self._config.command_timeout_sec, MAX_MOTION_REPLY_SEC)
        reply = asyncio.create_task(self._send("takeoff"))
        settled = asyncio.create_task(self._wait_until(
            lambda: self._pose.z >= minimum_height and self._airborne_still_samples >= 3, budget,
        ))
        try:
            done, _ = await asyncio.wait({reply, settled}, return_when=asyncio.FIRST_COMPLETED)
            if require_ack or reply in done:
                await reply
            # 低空原生起飞以新鲜、连续的离地停稳遥测为准，避免迟到的 ACK 锁住摇杆。
            await settled
        finally:
            for task in (reply, settled):
                if not task.done():
                    task.cancel()
            await asyncio.gather(reply, settled, return_exceptions=True)

    def _check_route(self, start: PointENU, target: PointENU) -> None:
        origin, destination = self._transform.fleet_to_enu(start), self._transform.fleet_to_enu(target)
        validation = Validator.validate_manual_velocity(origin, destination, self._frame)
        if not validation.ok:
            raise ValueError(validation.issues[0].message)

    def _displacement(self, target: PointENU) -> tuple[float, float, float]:
        yaw = self._pose.yaw or 0.0
        dx, dy = target.x - self._pose.x, target.y - self._pose.y
        c, s = math.cos(yaw), math.sin(yaw)
        return c * dx + s * dy, -s * dx + c * dy, target.z - self._pose.z

    async def _fly_to(self, command: Command, target: PointENU, speed: float, *, start_progress: float = 0.0) -> None:
        if target.z <= GROUND_HEIGHT_M or self._transform.fleet_to_enu(target).z > self._frame.max_alt:
            raise ValueError("Tello 目标高度超出可飞范围")
        self._check_route(self._pose, target)
        distance = math.dist((self._pose.x, self._pose.y, self._pose.z), (target.x, target.y, target.z))
        remaining = distance
        while True:
            delta = self._displacement(target)
            if max(map(abs, delta)) <= POSITION_TOLERANCE_M + 1e-6:
                return
            if not self._fresh() or not self._airborne:
                raise OSError("Tello 航点执行时已落地或失去遥测")
            # SDK 每轴不超过 5 m。低速也限制单段耗时，给飞控保活留出余量。
            ratio = min(1.0, 5.0 / max(map(abs, delta)), speed * 10.0 / remaining)
            x, y, z = (round(value * ratio * 100) for value in delta)
            if max(abs(x), abs(y), abs(z)) <= 20:
                return
            await self._send(f"go {x} {y} {z} {round(speed * 100)}")
            await self._wait_stopped(self._sequence)
            delta = self._displacement(target)
            next_remaining = math.hypot(*delta)
            if max(map(abs, delta)) > POSITION_TOLERANCE_M + 1e-6 and remaining - next_remaining < 0.05:
                raise OSError("Tello 光流位置未向目标收敛，已中止航点")
            remaining = next_remaining
            self._progress(command, start_progress + (1 - start_progress) * (1 - remaining / distance))
            self._check_route(self._pose, target)

    async def _turn_to(self, yaw: float) -> None:
        delta = yaw - (self._pose.yaw or 0.0)
        degrees = round(math.degrees(math.atan2(math.sin(delta), math.cos(delta))))
        if abs(degrees) >= 3:
            await self._send(f"{'ccw' if degrees > 0 else 'cw'} {abs(degrees)}")
            await self._wait_until(lambda: abs(math.remainder(yaw - (self._pose.yaw or 0.0), math.tau)) < 0.12, 2.0)

    async def _land(self, *, priority: bool = False) -> None:
        if not self._airborne and not priority:
            return
        before = self._sequence

        def landed() -> bool:
            return self._sequence >= before + 3 and not self._airborne and self._ground_samples >= 3

        if not priority:
            await self._send("land")
            await self._wait_until(landed, 3.0)
            return

        self._manual_at = None
        await self._cancel_task(self._keeper)
        try:
            link = self._link()
            before = self._sequence
            deadline = self._clock.now() + min(3.0, self._config.command_timeout_sec)
            reply_error: OSError | None = None
            while (remaining := deadline - self._clock.now()) > 0:
                try:
                    await link.request("land", min(1.0, remaining), priority=True)
                except (TelloReplyError, TimeoutError) as exc:
                    reply_error = exc
                    if not self._fresh() or not self._airborne:
                        break
                    # 部分固件在起飞尚未结束时拒绝第一条降落。只在新鲜遥测仍显示离地时重试。
                    await self._clock.sleep(0.25)
                else:
                    reply_error = None
                    break
            try:
                async with asyncio.timeout(3.0 / self._clock.time_scale()):
                    while not (self._fresh() and landed()):
                        await self._clock.sleep(0.04)
            except TimeoutError as exc:
                detail = str(reply_error or exc) or "未收到落地遥测"
                raise OSError(f"Tello 降落未确认：{detail}") from exc
            if isinstance(reply_error, TimeoutError):
                # 落地已由遥测确认，再单独核验控制链路，避免一次 land 丢包锁住下一次起飞。
                try:
                    await link.request("battery?", 1.0)
                except (OSError, TimeoutError) as exc:
                    self._fault = True
                    logger.warning("Tello 已落地，控制链路复核未通过：%s", str(exc) or "电量查询超时")
                    return
            self._fault = False
        finally:
            if self._connected and (self._keeper is None or self._keeper.done()):
                self._keeper = asyncio.create_task(self._maintain_link())

    async def _return_home(self, command: Command, requested: Any) -> None:
        if not self._airborne:
            return
        requested = 1.0 if requested is None else self._number(requested, "返航高度")
        current = self._transform.fleet_to_enu(self._pose)
        altitude = min(self._frame.max_alt, max(current.z, self._frame.min_alt, requested))
        home = self._transform.fleet_to_enu(self._home)
        climb = self._transform.enu_to_fleet(PointENU(x=current.x, y=current.y, z=altitude))
        target = self._transform.enu_to_fleet(PointENU(x=home.x, y=home.y, z=altitude))
        self._check_route(climb, target)
        speed = self._config.default_speed_mps
        await self._fly_to(command, climb, speed)
        self._progress(command, 0.3)
        await self._fly_to(command, target, speed, start_progress=0.3)
        await self._land()

    async def _brake(self, timeout_sec: float) -> None:
        if self._landing_pending or (self._active is not None and self._active.skill == "LAND"):
            raise OSError("立即降落已接管")
        task = self._brake_task = asyncio.create_task(self._confirm_brake(timeout_sec))
        try:
            await task
        except asyncio.CancelledError as exc:
            caller = asyncio.current_task()
            if self._landing_pending and caller is not None and not caller.cancelling():
                raise OSError("立即降落已接管") from exc
            raise
        finally:
            if self._brake_task is task:
                self._brake_task = None

    async def _confirm_brake(self, timeout_sec: float) -> None:
        link = self._link()
        self._braking = True
        self._manual_at = None
        try:
            async with asyncio.timeout(timeout_sec / self._clock.time_scale()):
                # 先回中，再取消可能正在等待回执的保活。stop 用新鲜遥测确认刹停。
                link.send_rc(0, 0, 0, 0)
                await self._cancel_task(self._keeper)
                try:
                    await link.request("stop", timeout_sec)
                except TelloReplyError:
                    if self._airborne:
                        raise
                await self._wait_stopped(self._sequence, timeout_sec)
        finally:
            self._braking = False
            if self._connected and (self._keeper is None or self._keeper.done()):
                self._keeper = asyncio.create_task(self._maintain_link())

    async def _interrupt(self, timeout_sec: float) -> None:
        command = self._active
        if self._landing_pending or (command is not None and command.skill == "LAND"):
            raise OSError("立即降落已接管")
        try:
            await self._cancel_task(self._action)
            await self._brake(timeout_sec)
        except (OSError, TimeoutError, asyncio.CancelledError) as exc:
            if self._landing_pending:
                if command is not None:
                    self._finish(command, "PREEMPTED", "Tello 降落接管")
            else:
                self._fault = True
                if command is not None:
                    self._finish(command, "FAILED", f"Tello 刹停未确认：{str(exc) or '等待遥测超时'}")
            raise
        else:
            self._fault = False
            if command is not None:
                self._finish(command, "PREEMPTED", "Tello 动作已刹停")
        finally:
            await self._publish()

    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        async with self._stop_lock:
            command = self._active
            if command is None or command.cmd_id != cmd_id or self._landing_pending:
                return False
            if command.skill == "HOVER" and self._fresh():
                # HOVER 只是在协程里等待，机身仍由飞控悬停，无在途移动指令要刹停。
                await self._cancel_task(self._action)
                self._finish(command, "PREEMPTED", "Tello 悬停等待已取消")
                await self._publish()
                return True
            try:
                await self._interrupt(timeout_sec)
            except (OSError, TimeoutError):
                return False
            return True

    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        if mode not in {"HOVER", "RTL"}:
            raise ValueError("Tello 急停模式须为 HOVER 或 RTL")
        async with self._stop_lock:
            if not self._connected:
                raise OSError("Tello 未连接，无法下发急停")
            await self._interrupt(BRAKE_TIMEOUT_SEC)
            if mode == "HOVER" or not self._airborne:
                return
            command = Command(f"tello_rtl_{uuid4().hex}", "RTL")
            self._launch(command, {})
            action = self._action
        assert action is not None
        # 返航途中可被下一次悬停急停抢占。
        try:
            await asyncio.shield(action)
        except asyncio.CancelledError:
            caller = asyncio.current_task()
            if not action.cancelled() or (caller is not None and caller.cancelling()):
                raise
        if command.terminal is not None and command.terminal["status"] == "FAILED":
            raise OSError(command.terminal["error"])

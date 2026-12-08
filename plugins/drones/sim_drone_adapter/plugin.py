import asyncio
import json
import logging
from collections import defaultdict
from contextlib import suppress
from time import perf_counter
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError
from websockets.asyncio.client import connect as connect_ws
from websockets.exceptions import WebSocketException

from ump.core.clock import ClockProvider, SimClock
from ump.core.models import DroneState, FrameConfig, GeoOrigin, GeoTransformer, PointENU
from ump.core.world_store import WorldStore
from ump.interfaces import DronePlugin, ProgressCallback
from ump.interfaces.drone_plugin import PayloadCallback

logger = logging.getLogger(__name__)
Signal = float | dict[str, Any] | None


def _error_summary(exc: Exception) -> str:
    if isinstance(exc, httpx.HTTPStatusError):
        return f"HTTP {exc.response.status_code}: {exc}"
    return f"{type(exc).__name__}: {exc}"


class SimDroneConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    base_url: AnyHttpUrl = Field(
        default="http://127.0.0.1:9200", validate_default=True,
        title="执行端地址", description="提供无人机状态与指令接口的 HTTP 服务。留空沿用平台连接设置。",
    )
    drone_id: str = Field(default="uav_1", min_length=1, title="无人机 ID", description="执行端上报的机号。")
    request_timeout_sec: float = Field(
        default=2.0, gt=0, title="请求超时（秒）", description="单次网络请求和等待首帧遥测的时限。",
    )
    reconnect_delay_sec: float = Field(
        default=0.2, gt=0, title="遥测重连间隔（秒）", description="遥测断开后再次连接前的等待时间。",
    )
    reconcile_interval_sec: float = Field(
        default=2.0, gt=0, title="指令对账间隔（秒）", description="遥测缺少指令更新时查询执行端状态的间隔。",
    )
    command_timeout_sec: float = Field(
        default=120.0, gt=0, title="指令超时（秒）", description="有限时长指令的最长等待时间。",
    )
    wire_geo_origin: GeoOrigin | None = Field(
        default=None, title="执行端大地原点", description="使用不同室外 ENU 原点时，用于换算执行端与任务坐标。",
    )


class SimDroneAdapter(DronePlugin):
    drone_id = "uav_1"
    supports_single_commands = True
    supports_manual_control = True

    def __init__(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self.bind_telemetry(clock=clock, world_store=world_store)
        self._http: httpx.AsyncClient | None = None
        self._reader: asyncio.Task[None] | None = None
        self._latest: DroneState | None = None
        self._raw_state: dict[str, Any] | None = None
        self._payload_handler: PayloadCallback | None = None
        self._signals: dict[str, set[asyncio.Queue[Signal]]] = defaultdict(set)
        self._manual_launch: dict[str, asyncio.Event] = {}

    def bind_telemetry(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self._clock = clock if clock is not None else SimClock(extrapolate=True)
        self._world_store = world_store

    def bind_payload_handler(self, handler: PayloadCallback) -> None:
        self._payload_handler = handler

    def get_config_model(self) -> type[BaseModel]:
        return SimDroneConfig

    async def connect(self, config: BaseModel, frame: FrameConfig) -> None:
        options = SimDroneConfig.model_validate(config.model_dump())
        if self._http is not None:
            if options == self._config and frame == self._frame:
                return
            raise RuntimeError("变更适配器配置前须 disconnect()")
        self._config = options
        self.drone_id = options.drone_id
        self._set_frame(frame)

        url = str(options.base_url).rstrip("/")
        self._ws_url = ("wss" if url.startswith("https:") else "ws") + url[url.index(":"):] + "/ws/telemetry"
        self._http = httpx.AsyncClient(base_url=url, timeout=options.request_timeout_sec, trust_env=False)
        ready = asyncio.Event()
        try:
            response = await self._http.get("/drones")
            response.raise_for_status()
            if not any(state["drone_id"] == self.drone_id for state in json.loads(response.content)):
                raise ValueError(f"执行端未找到无人机 {self.drone_id}")
            self._reader = asyncio.create_task(self._read_telemetry(ready))
            await asyncio.wait_for(ready.wait(), options.request_timeout_sec)
        except (httpx.HTTPError, ValueError, TimeoutError, asyncio.CancelledError):
            await self.disconnect()
            raise

    async def disconnect(self) -> None:
        if self._reader is not None:
            self._reader.cancel()
            with suppress(asyncio.CancelledError):
                await self._reader
            self._reader = None
        if self._http is not None:
            await self._http.aclose()
            self._http = None
        self._latest = None
        self._raw_state = None
        for cmd_id in list(self._signals):
            self._notify(cmd_id, {"cmd_id": cmd_id, "status": "FAILED", "error": "适配器已断开"})

    def _set_frame(self, frame: FrameConfig) -> None:
        self._frame = frame.model_copy(deep=True)
        self._frame_transform, self._wire_transform = self._frame_converters(frame)

    def _frame_converters(self, frame: FrameConfig) -> tuple[GeoTransformer, GeoTransformer | None]:
        origin = self._config.wire_geo_origin
        wire = (
            GeoTransformer(FrameConfig(mode="outdoor", geo_origin=origin))
            if origin is not None and frame.mode == "outdoor" else None
        )
        return GeoTransformer(frame), wire

    def state_in_frame(self, frame: FrameConfig) -> DroneState | None:
        if self._raw_state is None or self._latest is None:
            return None
        target, wire = self._frame_converters(frame)
        return self._latest.model_copy(deep=True, update=self._state_positions(self._raw_state, target, wire))

    def _state_positions(
        self, state: dict[str, Any], target: GeoTransformer, wire: GeoTransformer | None,
    ) -> dict[str, PointENU | None]:
        home = state.get("home_pose")
        return {
            "pose": self._from_wire(PointENU.model_validate(state["pose"]), target, wire),
            "home_pose": self._from_wire(PointENU.model_validate(home), target, wire) if home is not None else None,
        }

    async def operating_limits(self, frame: FrameConfig) -> FrameConfig | None:
        try:
            # 运动学仿真器没有外部场地边界，继续沿用任务自身的围栏。
            world_map = await self.fetch_world_map()
            if world_map is None:
                return None
            limits = FrameConfig.model_validate(world_map["frame"])
        except (OSError, ValueError, KeyError) as exc:
            raise OSError(f"读取执行端场地边界失败：{exc}") from exc

        target, wire = self._frame_converters(frame)
        fence = [
            self._from_wire(PointENU(x=x, y=y, z=0), target, wire) for x, y in limits.geofence_polygon
        ]
        return limits.model_copy(update={
            "geofence_polygon": [(point.x, point.y) for point in fence],
            "no_fly_zones": [],
            "min_alt": self._from_wire(PointENU(x=0, y=0, z=limits.min_alt), target, wire).z,
            "max_alt": self._from_wire(PointENU(x=0, y=0, z=limits.max_alt), target, wire).z,
        })

    async def _optional_get(self, path: str) -> httpx.Response | None:
        try:
            response = await self._client().get(path)
            return None if response.status_code == 404 else response.raise_for_status()
        except httpx.HTTPError as exc:
            raise OSError(f"读取仿真器接口 {path} 失败：{exc}") from exc

    async def _optional_object(self, path: str) -> dict[str, Any] | None:
        response = await self._optional_get(path)
        if response is None:
            return None
        result = json.loads(response.content)
        if not isinstance(result, dict):
            raise ValueError(f"仿真器接口 {path} 须返回 JSON 对象")
        return result

    async def fetch_camera_frame(self, kind: Literal["rgb", "depth"]) -> tuple[bytes, str] | None:
        response = await self._optional_get(f"{self._drone_path}/camera/{kind}")
        if response is None:
            return None
        return response.content, response.headers.get("content-type", "image/jpeg")

    async def fetch_camera_info(self) -> dict[str, Any] | None:
        return await self._optional_object(f"{self._drone_path}/camera/info")

    async def fetch_world_map(self) -> dict[str, Any] | None:
        return await self._optional_object("/world/export_map")

    async def update_frame(self, frame: FrameConfig) -> DroneState | None:
        if self._raw_state is None or self._latest is None:
            return None
        self._set_frame(frame)
        self._latest = self._latest.model_copy(update=self._state_positions(
            self._raw_state, self._frame_transform, self._wire_transform,
        ))
        if self._world_store is not None:
            await self._world_store.update_telemetry(self._latest, received_at=self._latest.last_heartbeat_ts)
        return self.get_latest_state()

    def get_latest_state(self) -> DroneState:
        if self._latest is None:
            raise RuntimeError("适配器尚无遥测")
        return self._latest.model_copy(deep=True)

    def get_capabilities(self) -> tuple[list[str], list[str]]:
        if self._latest is None:
            return [], []
        return list(self._latest.capabilities), list(self._latest.payloads)

    @property
    def _drone_path(self) -> str:
        return f"/drones/{quote(self.drone_id, safe='')}"

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            raise OSError("适配器未连接")
        return self._http

    async def _read_telemetry(self, ready: asyncio.Event) -> None:
        disconnected_at: float | None = None
        while True:
            try:
                async with connect_ws(self._ws_url, open_timeout=self._config.request_timeout_sec, proxy=None) as socket:
                    first_frame = True
                    async for message in socket:
                        frame = json.loads(message)
                        if isinstance(self._clock, SimClock):
                            self._clock.update(frame["sim_time"], frame["time_scale"])
                        state = next((item for item in frame["drones"] if item["drone_id"] == self.drone_id), None)
                        if state is None:
                            continue
                        await self._update_state(state)
                        if first_frame:
                            if disconnected_at is not None:
                                logger.info("遥测已重连 drone_id=%s outage_ms=%.1f", self.drone_id,
                                            (perf_counter() - disconnected_at) * 1000)
                                disconnected_at = None
                            # 连接之间发生的终态由 GET 对账，避免依赖 WS 重放。
                            for cmd_id in self._signals:
                                self._notify(cmd_id, None)
                            first_frame = False
                            ready.set()
                        if state.get("active_cmd_id") is not None:
                            self._notify(state["active_cmd_id"], state["cmd_progress"])
                        for event in frame["skill_events"]:
                            if event["drone_id"] == self.drone_id:
                                self._notify(event["cmd_id"], event)
                        if self._payload_handler is not None:
                            for entry in frame.get("payload_packets", ()):
                                if entry["drone_id"] == self.drone_id:
                                    await self._forward_payload(entry["packet"])
                        # WS 有积压帧时 recv 不一定挂起，逐帧让出执行机会给指令 I/O。
                        await asyncio.sleep(0)
                    detail = f"close_code={socket.close_code}"
            except (OSError, WebSocketException, TimeoutError) as exc:
                detail = _error_summary(exc)
            if disconnected_at is None:
                disconnected_at = perf_counter()
                logger.warning("遥测断开，准备重连 drone_id=%s error=%s", self.drone_id, detail)
            await asyncio.sleep(self._config.reconnect_delay_sec)

    async def _forward_payload(self, packet: dict[str, Any]) -> None:
        packet_type = packet.get("type")
        if packet_type in {"vision_detection", "cargo_dropped"}:
            names = ("pose", "drop_pose") if packet_type == "cargo_dropped" else ("pose",)
            try:
                poses = {name: PointENU.model_validate(packet.get(name)) for name in names}
            except ValidationError as exc:
                logger.warning("%s %s 坐标无效：%s", self.drone_id, packet_type, exc)
                return
            packet = {**packet, **{
                name: self._convert_point(pose, to_wire=False).model_dump(exclude_none=True)
                for name, pose in poses.items()
            }}
        elif packet_type == "camera_coverage":
            try:
                fields = {}
                for name, vertices in (("footprint", packet.get("footprint", [])),
                                       ("ground_points", packet["ground_points"])):
                    points = [
                        self._convert_point(PointENU(x=x, y=y, z=0.0), to_wire=False)
                        for x, y in vertices
                    ]
                    fields[name] = [[point.x, point.y] for point in points]
            except (KeyError, TypeError, ValueError) as exc:
                logger.warning("%s 相机覆盖包坐标无效：%s", self.drone_id, exc)
                return
            packet = {**packet, **fields}
        if self._payload_handler is not None:
            await self._payload_handler(self.drone_id, packet)

    def _notify(self, cmd_id: str, signal: Signal) -> None:
        for queue in self._signals.get(cmd_id, ()):
            queue.put_nowait(signal)

    async def _update_state(self, state: dict[str, Any]) -> None:
        self._raw_state = state
        positions = self._state_positions(state, self._frame_transform, self._wire_transform)
        now = self._clock.now()
        self._latest = DroneState.model_validate({
            **state, **positions, "last_heartbeat_ts": now,
            "adapter_type": "sim_drone_adapter",
        })
        if self._world_store is not None:
            await self._world_store.update_telemetry(self._latest, received_at=now)

    def _convert_point(self, point: PointENU, *, to_wire: bool) -> PointENU:
        frame, wire = self._frame_transform, self._wire_transform
        # 下发先解除地图对齐再换大地基准，遥测按相反顺序转换。
        if not to_wire:
            return self._from_wire(point, frame, wire)
        point = frame.enu_to_fleet(point)
        return frame.project_enu(point, wire) if wire is not None else point

    def _from_wire(
        self, point: PointENU, frame: GeoTransformer, wire: GeoTransformer | None,
    ) -> PointENU:
        if wire is not None:
            point = wire.project_enu(point, frame)
        return frame.fleet_to_enu(point)

    def _command_params(self, skill: str, params: dict[str, Any]) -> dict[str, Any]:
        # 保留旧 L0 输入的 Pydantic 校验和数值字符串兼容性。
        if skill == "GOTO" and not {"x", "y", "z"} <= params.keys():
            PointENU.model_validate(params)
        altitude_key = {"TAKEOFF": "altitude", "RTL": "return_altitude"}.get(skill)
        if altitude_key is not None and (altitude := params.get(altitude_key)) is not None:
            params = {**params, altitude_key: PointENU(x=0, y=0, z=altitude).z}
        return self._convert_fields(params, to_wire=True)

    def _convert_fields(self, fields: dict[str, Any], *, to_wire: bool) -> dict[str, Any]:
        converted = {}
        for name, value in fields.items():
            if name in {"polygon", "geofence_polygon", "vertices"} and isinstance(value, (list, tuple)) and all(
                isinstance(pair, (list, tuple)) and len(pair) == 2
                and all(isinstance(axis, (int, float)) and not isinstance(axis, bool) for axis in pair)
                for pair in value
            ):
                points = (self._convert_point(PointENU(x=x, y=y, z=0), to_wire=to_wire) for x, y in value)
                converted[name] = [[point.x, point.y] for point in points]
            elif name in {"altitude", "return_altitude", "cruise_altitude", "target_altitude"} and (
                isinstance(value, (int, float)) and not isinstance(value, bool)
            ):
                pose = self.get_latest_state().pose
                if not to_wire:
                    pose = self._convert_point(pose, to_wire=True)
                converted[name] = self._convert_point(
                    PointENU(x=pose.x, y=pose.y, z=value), to_wire=to_wire,
                ).z
            else:
                converted[name] = self._convert_nested(value, to_wire=to_wire)
        if {"x", "y", "z"} <= fields.keys():
            point = self._convert_point(PointENU.model_validate(fields), to_wire=to_wire)
            converted.update(point.model_dump(exclude_none=to_wire))
        return converted

    def _convert_nested(self, value: Any, *, to_wire: bool) -> Any:
        if isinstance(value, PointENU):
            return self._convert_point(value, to_wire=to_wire).model_dump(exclude_none=to_wire)
        if isinstance(value, dict):
            return self._convert_fields(value, to_wire=to_wire)
        if isinstance(value, (list, tuple)):
            return type(value)(self._convert_nested(child, to_wire=to_wire) for child in value)
        return value

    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        signals: asyncio.Queue[Signal] = asyncio.Queue()
        self._signals[cmd_id].add(signals)
        launch = asyncio.Event() if cmd_id.startswith("manual_") else None
        if launch is not None:
            self._manual_launch[cmd_id] = launch
        try:
            path = f"{self._drone_path}/skill/execute"
            payload = {"cmd_id": cmd_id, "skill_name": skill_name, "params": self._command_params(skill_name, params)}
            started = perf_counter()
            try:
                try:
                    response = await self._client().post(path, json=payload)
                except httpx.ConnectTimeout:
                    # 新建连接超时只重试一次。同一 cmd_id 由执行端去重。
                    logger.warning("指令建连超时，重试一次 drone_id=%s cmd_id=%s skill_name=%s elapsed_ms=%.1f",
                                   self.drone_id, cmd_id, skill_name, (perf_counter() - started) * 1000)
                    response = await self._client().post(path, json=payload)
                response.raise_for_status()
                record = json.loads(response.content)
            except httpx.HTTPError as exc:
                # POST 可能已被处理，按原 cmd_id 查证后才判断结果。
                latency_ms = (perf_counter() - started) * 1000
                cause = _error_summary(exc)
                reconcile_error = None
                try:
                    record = await self._reconcile(cmd_id)
                    outcome = "404" if record is None else record["status"]
                except (httpx.HTTPError, OSError) as lookup_exc:
                    record = None
                    reconcile_error = str(lookup_exc) if isinstance(lookup_exc, OSError) else _error_summary(lookup_exc)
                    outcome = reconcile_error
                logger.warning("指令启动请求失败 drone_id=%s cmd_id=%s skill_name=%s post_ms=%.1f error=%s reconcile=%s",
                               self.drone_id, cmd_id, skill_name, latency_ms, cause, outcome)
                if record is None:
                    lookup = f"对账异常 {reconcile_error}" if reconcile_error is not None else "对账返回 404"
                    raise OSError(f"指令 {cmd_id} 启动状态未知（POST 异常 {cause}；{lookup}）") from exc
            else:
                logger.info("指令启动回执 drone_id=%s cmd_id=%s skill_name=%s http_status=%s status=%s post_ms=%.1f",
                            self.drone_id, cmd_id, skill_name, response.status_code, record["status"],
                            (perf_counter() - started) * 1000)
            if launch is not None:
                launch.set()
            if record["status"] == "RUNNING":
                indefinite = skill_name == "HOVER" and params.get("duration") is None
                record = await self._wait_for_terminal(cmd_id, signals, progress_cb, indefinite=indefinite)
            # drone_id 用于 WS 分发，HTTP 和 WS 返回同一份指令记录。
            record = {key: value for key, value in record.items() if key != "drone_id"}
            if "result" in record:
                record["result"] = self._convert_fields(record["result"], to_wire=False)
            if record["status"] == "SUCCEEDED":
                await progress_cb(1.0)
            return record
        finally:
            if launch is not None:
                launch.set()
            self._manual_launch.pop(cmd_id, None)
            self._signals[cmd_id].discard(signals)
            if not self._signals[cmd_id]:
                del self._signals[cmd_id]

    async def _reconcile(self, cmd_id: str) -> dict[str, Any] | None:
        started = perf_counter()
        try:
            response = await self._client().get(f"{self._drone_path}/skills/{quote(cmd_id, safe='')}")
            if response.status_code != 404:
                response.raise_for_status()
        except httpx.HTTPStatusError as exc:
            logger.warning("指令对账失败 drone_id=%s cmd_id=%s latency_ms=%.1f error=%s", self.drone_id, cmd_id,
                           (perf_counter() - started) * 1000, _error_summary(exc))
            raise OSError(f"指令对账失败：{_error_summary(exc)}") from exc
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("指令对账失败 drone_id=%s cmd_id=%s latency_ms=%.1f error=%s", self.drone_id, cmd_id,
                           (perf_counter() - started) * 1000, _error_summary(exc))
            raise
        latency_ms = (perf_counter() - started) * 1000
        if response.status_code == 404:
            logger.warning("指令对账无记录 drone_id=%s cmd_id=%s http_status=404 latency_ms=%.1f",
                           self.drone_id, cmd_id, latency_ms)
            return None
        record = json.loads(response.content)
        log = logger.debug if record["status"] == "RUNNING" else logger.info
        log("指令对账 drone_id=%s cmd_id=%s http_status=%s status=%s latency_ms=%.1f", self.drone_id, cmd_id,
            response.status_code, record["status"], latency_ms)
        return record

    async def _wait_for_terminal(
        self, cmd_id: str, signals: asyncio.Queue[Signal], progress_cb: ProgressCallback, *, indefinite: bool,
    ) -> dict[str, Any]:
        start = self._clock.now()
        last_progress = 0.0
        interval = self._config.reconcile_interval_sec
        next_query = start + interval
        while True:
            now = self._clock.now()
            remaining = float("inf") if indefinite else self._config.command_timeout_sec - (now - start)
            if now >= next_query or remaining <= 0:
                signal = None
            else:
                try:
                    # 遥测到达恰逢调度器撤销指令时，取消须直接传到当前协程。
                    async with asyncio.timeout(min(next_query - now, remaining) / self._clock.time_scale()):
                        signal = await signals.get()
                except TimeoutError:
                    signal = None
            if signal is None:
                try:
                    record = await self._reconcile(cmd_id)
                except httpx.TransportError as exc:
                    if remaining <= 0:
                        raise OSError(f"等待指令 {cmd_id} 终态超时：{_error_summary(exc)}") from exc
                    next_query = self._clock.now() + interval
                    continue
                if record is None:
                    raise OSError(f"仿真器找不到已启动的指令 {cmd_id}")
                next_query = self._clock.now() + interval
                if record["status"] != "RUNNING":
                    return record
                if remaining <= 0:
                    if await self.cancel_skill(cmd_id):
                        try:
                            terminal = await self._reconcile(cmd_id)
                        except httpx.TransportError as exc:
                            raise OSError(f"取消后无法查证指令 {cmd_id}") from exc
                        if terminal is not None and terminal["status"] == "SUCCEEDED":
                            return terminal
                    raise OSError(f"等待指令 {cmd_id} 终态超时")
                signal = record["progress"]
            if isinstance(signal, dict):
                return signal
            if signal > last_progress:
                last_progress = signal
                await progress_cb(signal)

    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        started = perf_counter()
        try:
            if (launch := self._manual_launch.get(cmd_id)) is not None:
                # 先拿到启动回执，避免取消请求先于启动请求抵达执行端。
                await asyncio.wait_for(launch.wait(), timeout_sec)
            response = await self._client().post(
                f"{self._drone_path}/skill/cancel", json={"cmd_id": cmd_id}, timeout=timeout_sec,
            )
            response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("取消指令失败 drone_id=%s cmd_id=%s latency_ms=%.1f error=%s", self.drone_id, cmd_id,
                           (perf_counter() - started) * 1000, _error_summary(exc))
            return False
        record = json.loads(response.content)
        confirmed = record["cancelled"] and record["drone_status"] in {"HOVERING", "IDLE"}
        log = logger.info if confirmed else logger.warning
        log("取消指令回执 drone_id=%s cmd_id=%s http_status=%s confirmed=%s drone_status=%s latency_ms=%.1f",
            self.drone_id, cmd_id, response.status_code, confirmed, record["drone_status"],
            (perf_counter() - started) * 1000)
        if confirmed and self._latest is not None and self._latest.active_cmd_id == cmd_id:
            # HTTP 回执已确认刹停，调用者无需再等待下一帧遥测。
            self._latest = self._latest.model_copy(update={
                "status": record["drone_status"], "active_cmd_id": None,
            })
        return confirmed

    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        started = perf_counter()
        cmd_id = self._latest.active_cmd_id if self._latest is not None else None
        try:
            body: dict[str, Any] = {"mode": mode}
            if pending := [key for key, launch in self._manual_launch.items() if not launch.is_set()]:
                body["pending_cmd_ids"] = pending
            response = await self._client().post(f"{self._drone_path}/emergency_stop", json=body)
            response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            cause = _error_summary(exc)
            logger.warning("急停请求失败 drone_id=%s cmd_id=%s mode=%s latency_ms=%.1f error=%s",
                           self.drone_id, cmd_id, mode, (perf_counter() - started) * 1000, cause)
            raise OSError(f"{self.drone_id} 急停请求失败：{cause}") from exc
        logger.info("急停回执 drone_id=%s cmd_id=%s mode=%s http_status=%s latency_ms=%.1f", self.drone_id,
                    cmd_id, mode, response.status_code, (perf_counter() - started) * 1000)

    async def set_manual_control(
        self, forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> bool:
        try:
            response = await self._client().post(
                f"{self._drone_path}/manual_control", timeout=0.2,
                json={"forward_mps": forward_mps, "right_mps": right_mps,
                      "up_mps": up_mps, "yaw_rate_rps": yaw_rate_rps},
            )
            if response.status_code == 404:
                return False
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise OSError("仿真遥控请求失败") from exc
        return True

import asyncio
import json
import logging
from collections import defaultdict
from contextlib import suppress
from typing import Any, Literal
from urllib.parse import quote

import httpx
from pydantic import AnyHttpUrl, BaseModel, ConfigDict, Field, ValidationError, field_validator
from websockets.asyncio.client import connect as connect_ws
from websockets.exceptions import WebSocketException

from ump.core.clock import ClockProvider, SimClock
from ump.core.models import DroneState, FrameConfig, GeoOrigin, GeoTransformer, PointENU
from ump.core.world_store import WorldStore
from ump.interfaces import DronePlugin, L0_REQUIRED_SKILLS, ProgressCallback
from ump.interfaces.drone_plugin import PayloadCallback

logger = logging.getLogger(__name__)
Signal = float | dict[str, Any] | None


class SimDroneConfig(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False)

    base_url: AnyHttpUrl = Field(default="http://127.0.0.1:9200", validate_default=True)
    drone_id: str = Field(default="uav_1", min_length=1)
    request_timeout_sec: float = Field(default=2.0, gt=0)
    reconnect_delay_sec: float = Field(default=0.2, gt=0)
    reconcile_interval_sec: float = Field(default=2.0, gt=0)
    command_timeout_sec: float = Field(default=120.0, gt=0)
    wire_geo_origin: GeoOrigin | None = None
    initial_pose: PointENU | None = None
    payloads: list[str] | None = None

    @field_validator("initial_pose")
    @classmethod
    def require_ground(cls, pose: PointENU | None) -> PointENU | None:
        if pose is not None and pose.z != 0.0:
            raise ValueError("仿真初始起飞点 z 须为 0")
        return pose


class SimDroneAdapter(DronePlugin):
    drone_id = "uav_1"

    def __init__(self, *, clock: ClockProvider | None = None, world_store: WorldStore | None = None) -> None:
        self.bind_telemetry(clock=clock, world_store=world_store)
        self._http: httpx.AsyncClient | None = None
        self._reader: asyncio.Task[None] | None = None
        self._latest: DroneState | None = None
        self._raw_state: dict[str, Any] | None = None
        self._payload_handler: PayloadCallback | None = None
        self._signals: dict[str, set[asyncio.Queue[Signal]]] = defaultdict(set)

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
            setup = options.model_dump(mode="json", include={"initial_pose", "payloads"}, exclude_none=True)
            if "initial_pose" not in setup:
                response = await self._http.get("/drones")
                response.raise_for_status()
                current = next((state for state in json.loads(response.content)
                                if state["drone_id"] == self.drone_id), None)
            else:
                current = None
            if current is None or "payloads" in setup and setup["payloads"] != current.get("payloads"):
                response = await self._http.post(f"{self._drone_path}/configure", json=setup)
                response.raise_for_status()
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
            return list(L0_REQUIRED_SKILLS), []
        return list(self._latest.capabilities), list(self._latest.payloads)

    @property
    def _drone_path(self) -> str:
        return f"/drones/{quote(self.drone_id, safe='')}"

    def _client(self) -> httpx.AsyncClient:
        if self._http is None:
            raise OSError("适配器未连接")
        return self._http

    async def _read_telemetry(self, ready: asyncio.Event) -> None:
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
            except (OSError, WebSocketException, TimeoutError) as exc:
                logger.debug("%s 遥测断开，准备重连：%s", self.drone_id, exc)
            await asyncio.sleep(self._config.reconnect_delay_sec)

    async def _forward_payload(self, packet: dict[str, Any]) -> None:
        if packet.get("type") == "vision_detection":
            try:
                pose = PointENU.model_validate(packet.get("pose"))
            except ValidationError as exc:
                logger.warning("%s 视觉检测坐标无效：%s", self.drone_id, exc)
                return
            packet = {**packet, "pose": self._convert_point(pose, to_wire=False).model_dump(exclude_none=True)}
        elif packet.get("type") == "camera_coverage":
            try:
                fields = {}
                for name in ("footprint", "ground_points"):
                    points = [
                        self._convert_point(PointENU(x=x, y=y, z=0.0), to_wire=False)
                        for x, y in packet[name]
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
            "capabilities": state.get("capabilities", list(L0_REQUIRED_SKILLS)),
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

    async def _query(self, cmd_id: str) -> dict[str, Any] | None:
        response = await self._client().get(f"{self._drone_path}/skills/{quote(cmd_id, safe='')}")
        if response.status_code == 404:
            return None
        response.raise_for_status()
        return json.loads(response.content)

    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        signals: asyncio.Queue[Signal] = asyncio.Queue()
        self._signals[cmd_id].add(signals)
        try:
            wire_params = self._command_params(skill_name, params)
            try:
                response = await self._client().post(f"{self._drone_path}/skill/execute", json={
                    "cmd_id": cmd_id, "skill_name": skill_name, "params": wire_params,
                })
                response.raise_for_status()
                record = json.loads(response.content)
            except httpx.TransportError as exc:
                # POST 可能已被处理，按原 cmd_id 查证后才判断结果。
                try:
                    record = await self._reconcile(cmd_id)
                except httpx.TransportError as reconcile_error:
                    raise OSError(f"指令 {cmd_id} 启动状态未知") from reconcile_error
                if record is None:
                    raise OSError(f"指令 {cmd_id} 启动状态未知") from exc
            except httpx.HTTPStatusError as exc:
                raise OSError(f"下发指令 {cmd_id} 失败：{exc.response.status_code}") from exc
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
            self._signals[cmd_id].discard(signals)
            if not self._signals[cmd_id]:
                del self._signals[cmd_id]

    async def _reconcile(self, cmd_id: str) -> dict[str, Any] | None:
        try:
            return await self._query(cmd_id)
        except httpx.HTTPStatusError as exc:
            raise OSError(f"指令对账失败：{exc.response.status_code}") from exc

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
                    logger.debug("对账暂不可用：%s", exc)
                    if remaining <= 0:
                        raise OSError(f"等待指令 {cmd_id} 终态超时") from exc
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
        try:
            response = await self._client().post(
                f"{self._drone_path}/skill/cancel", json={"cmd_id": cmd_id}, timeout=timeout_sec,
            )
            response.raise_for_status()
        except (httpx.HTTPError, OSError) as exc:
            logger.warning("%s 无法确认取消 %s：%s", self.drone_id, cmd_id, exc)
            return False
        record = json.loads(response.content)
        confirmed = record["cancelled"] and record["drone_status"] in {"HOVERING", "IDLE"}
        if confirmed and self._latest is not None and self._latest.active_cmd_id == cmd_id:
            # HTTP 回执已确认刹停，调用者无需再等待下一帧遥测。
            self._latest = self._latest.model_copy(update={
                "status": record["drone_status"], "active_cmd_id": None,
            })
        return confirmed

    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        try:
            response = await self._client().post(f"{self._drone_path}/emergency_stop", json={"mode": mode})
            response.raise_for_status()
        except httpx.HTTPError as exc:
            raise OSError(f"{self.drone_id} 急停请求失败") from exc

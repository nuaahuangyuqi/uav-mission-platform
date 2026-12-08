import asyncio
import json
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from pathlib import Path
from typing import Any, Literal

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from starlette.datastructures import Headers
from starlette.types import ASGIApp, Receive, Scope, Send

from ump.api import events_api, missions_api, plugins_api, ws_stream
from ump.core.clock import ClockProvider, MonotonicClock, SimClock
from ump.core.config import load_system_config
from ump.core.event_bus import EventBus
from ump.core.fleet import Fleet, FleetConflict
from ump.core.logging_setup import configure_logging
from ump.core.manual_control import ManualControl
from ump.core.models import ExternalMap, FleetTransform, FrameConfig, WorldKB, parse_external_map
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginRegistry
from ump.core.scheduler import TERMINAL_STATES, SchedulerState
from ump.core.storage import DroneConnection, PlatformStorage, RunSummary
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import DronePlugin

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]
MAX_RETAINED_RUNS = 50


class Platform:
    def __init__(self) -> None:
        self.config, self.config_path = load_system_config(root=ROOT)
        settings = self.config.platform
        configure_logging(settings.log_level)
        self.clock_mode = settings.clock_mode
        self.clock: ClockProvider = SimClock(extrapolate=True) if self.clock_mode == "sim" else MonotonicClock()
        self.world = WorldStore(self.clock, heartbeat_timeout=self.config.world.heartbeat_timeout_sec)
        self.bus = EventBus(self.clock, debounce_seconds=self.config.world.event_debounce_sec)
        self.registry = PluginRegistry()
        self.registry.scan(
            settings.plugins_dir if settings.plugins_dir is not None else ROOT / "plugins",
            strict=False, http_timeout_resolver=self.config.resolve_http_planner_timeout,
        )
        self.validator = Validator(self.registry)
        self.experiments_dir = (
            Path(settings.experiments_dir) if settings.experiments_dir is not None else ROOT / "experiments"
        )
        self.stop_wait_timeout_sec = self.config.scheduler.stop_wait_timeout_sec
        self.recorder = self.new_recorder()
        self.drones: dict[str, DronePlugin] = {}
        self.connections: dict[str, DroneConnection] = {}
        self.runs: dict[str, missions_api.MissionRun] = {}
        self.active_run_id: str | None = None
        self.frame = FrameConfig()
        self.maps: dict[str, ExternalMap] = {}
        self.active_map_id: str | None = None
        db_path = settings.db_path if settings.db_path is not None else self.experiments_dir / "platform_state.db"
        self.storage = PlatformStorage(db_path)
        self.connections = self.storage.load_connections()
        self.fleet = Fleet(self)
        self.manual = ManualControl(self)
        for external_map, active, transform in self.storage.load_maps():
            self.maps[external_map.map_id] = external_map
            if active:
                self.frame = self._map_frame(external_map, transform)
                self.active_map_id = external_map.map_id
        self._load_maps()
        self._connected_frame = self.frame
        self.lock = asyncio.Lock()
        for entry in self.registry.by_category("skill"):
            bind_clock = getattr(entry.plugin, "bind_clock", None)
            if callable(bind_clock):
                bind_clock(self.clock)

    @property
    def running(self) -> bool:
        return self.active_run_id is not None and not self.runs[self.active_run_id].task.done()

    def new_recorder(self) -> ExperimentRecorder:
        return ExperimentRecorder(self.clock, self.experiments_dir)

    async def check_heartbeats(self) -> None:
        if self.running and self.active_run_id is not None:
            # 有活动指令时由调度器同时处理离线事件和节点状态，避免抢走离线通知。
            await self.runs[self.active_run_id].scheduler._check_heartbeats()
        else:
            for event in await self.world.check_heartbeats():
                await self.bus.publish(event)

    async def on_payload_packet(self, drone_id: str, packet: dict[str, Any]) -> None:
        if self.active_run_id is None or drone_id not in self.drones:
            return
        run = self.runs[self.active_run_id]
        if not run.task.done() and drone_id in run.mission.assigned_drone_ids:
            await run.scheduler.on_payload_packet(drone_id, packet)

    async def connect_drones(
        self, drone_ids: list[str] | None = None, *,
        plugin_id: str | None = None, frame: FrameConfig | None = None,
        drones: list[plugins_api.DroneConnectSpec] | None = None, replace: bool = False,
        config: dict[str, Any] | None = None, auto_authenticate: bool = False, auto_activate: bool | None = None,
    ) -> None:
        if drones is not None and drone_ids is not None:
            raise ValueError("drones 与 drone_ids 只能选一个")
        if drones is None:
            ids = self.default_drone_ids() if drone_ids is None else list(dict.fromkeys(drone_ids))
            drones = [plugins_api.DroneConnectSpec(drone_id=drone_id) for drone_id in ids]
        if len({spec.drone_id for spec in drones}) != len(drones):
            raise ValueError("连接请求包含重复的无人机 ID")
        if not drones and not replace:
            raise ValueError("必须指定至少一架无人机")

        default_url = self.config.platform.sim_base_url
        default_plugin = plugin_id or self.config.platform.sim_plugin_id
        requested: dict[str, DroneConnection] = {}
        for spec in drones:
            previous = self.connections.get(spec.drone_id)
            selected = spec.plugin_id or plugin_id or (previous.plugin_id if previous else default_plugin)
            options = dict(previous.config) if previous is not None and previous.plugin_id == selected else {}
            options.update(config or {})
            options.update(spec.config)
            options["drone_id"] = spec.drone_id
            entry = self.registry.get(selected)
            if not isinstance(entry.plugin, DronePlugin):
                raise ValueError(f"{selected} 不是无人机插件")
            if "base_url" in entry.plugin.get_config_model().model_fields:
                options.setdefault("base_url", default_url)
            requested[spec.drone_id] = DroneConnection(selected, options)
        connections = requested if replace else self.connections | requested
        frame_changed = frame is not None and frame != self.frame
        if self.running or (frame_changed and self.manual.busy):
            raise FleetConflict("任务或单机控制运行中，暂不可修改机群或坐标系")
        self.fleet.require_stationary(set(requested) | (self.connections.keys() - connections.keys()))
        legacy = auto_activate is None and self.fleet.secret is None
        authenticate = legacy or auto_authenticate or auto_activate is True
        activate = legacy or auto_activate is True
        if authenticate and self.fleet.secret is not None:
            raise FleetConflict("启用密钥认证时，请通过集群认证接口完成核验")
        await self._replace_connections(
            connections, frame or self.frame, self.world, force=set(requested),
            authenticate=set(requested) if authenticate else None, activate=activate,
        )
        self.storage.save_connections(
            {key: self.connections[key] for key in requested}, replace=replace, clear_active_map=frame_changed,
        )
        if frame is not None and frame_changed:
            self.frame = frame.model_copy(deep=True)
            self.active_map_id = None

    async def auto_connect_drones(self) -> None:
        if not self.connections:
            await self.connect_drones()
            return
        for drone_id in self.connections:
            try:
                await self._replace_connections(self.connections, self.frame, self.world, force={drone_id})
            except (OSError, KeyError, ValueError, RuntimeError) as exc:
                logger.warning("无人机 %s 自动重连失败：%s", drone_id, exc)

    def default_drone_ids(self) -> list[str]:
        return list(dict.fromkeys(self.config.platform.default_drones))

    def _load_maps(self) -> None:
        directory = self.config.platform.maps_dir
        if not directory or not Path(directory).is_dir():
            return
        persisted_ids = set(self.maps)
        for path in sorted(Path(directory).iterdir()):
            if not path.is_file() or path.suffix.lower() not in {".json", ".geojson"}:
                continue
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
                if not isinstance(data, dict):
                    raise ValueError("地图 JSON 须为对象")
                properties = data.get("properties")
                if "map_id" not in data and not (isinstance(properties, dict) and properties.get("map_id")):
                    data["map_id"] = path.stem
                external_map = parse_external_map(data)
                if external_map.map_id not in persisted_ids:
                    self.maps[external_map.map_id] = external_map
            except (OSError, ValueError) as exc:
                logger.warning("地图 %s 导入失败：%s", path, exc)

    def import_map(
        self, data: dict[str, Any], *, map_id: str | None = None, name: str | None = None,
    ) -> ExternalMap:
        external_map = parse_external_map(data, map_id=map_id, name=name)
        if external_map.map_id == self.active_map_id:
            raise ValueError("活动地图正在使用，请用新的 map_id 导入")
        self.storage.save_map(external_map, data)
        self.maps[external_map.map_id] = external_map
        return external_map

    async def activate_map(self, map_id: str, fleet_transform: FleetTransform | None = None) -> ExternalMap:
        return await self._activate_map(self.maps[map_id], fleet_transform)

    async def activate_imported_map(self, external_map: ExternalMap, data: dict[str, Any]) -> ExternalMap:
        if external_map.map_id == self.active_map_id:
            raise ValueError("活动地图正在使用，请用新的 map_id 导入")
        return await self._activate_map(external_map, None, data=data)

    @staticmethod
    def _map_frame(external_map: ExternalMap, transform: FleetTransform | None) -> FrameConfig:
        frame = external_map.frame.model_copy(deep=True)
        if transform is not None:
            frame.fleet_transform = frame.mocap_transform = transform
        return frame

    async def _activate_map(
        self, external_map: ExternalMap, transform: FleetTransform | None, *, data: dict[str, Any] | None = None,
    ) -> ExternalMap:
        if self.manual.busy:
            raise FleetConflict("单机控制运行中，暂不可切换场地")
        frame = self._map_frame(external_map, transform)
        await self._replace_connections(self.connections, frame, self.world, force=set())
        self.storage.activate_map(external_map, frame.fleet_transform, data=data)
        self.maps[external_map.map_id] = external_map
        self.frame = frame
        self.active_map_id = external_map.map_id
        return external_map.model_copy(update={"frame": self.frame})

    async def world_in_frame(self, frame: FrameConfig) -> WorldKB:
        kb = await self.world.snapshot()
        if self._adapter_frame(frame) == self._adapter_frame(self._connected_frame):
            return kb
        adapter_frame = self._adapter_frame(frame)
        for drone_id, adapter in self.drones.items():
            if (previous := kb.drones.get(drone_id)) is None:
                continue
            updated = adapter.state_in_frame(adapter_frame)
            if updated is not None:
                kb.drones[drone_id] = previous.model_copy(update={"pose": updated.pose, "home_pose": updated.home_pose})
        return kb

    async def prepare_run(self, frame: FrameConfig) -> None:
        kb = await self.world.snapshot()
        world = WorldStore(
            self.clock, WorldKB(timestamp=kb.timestamp, elapsed_sec=0, drones=kb.drones),
            heartbeat_timeout=self.config.world.heartbeat_timeout_sec,
        )
        await self._replace_connections(self.connections, frame, world, force=set())

    @staticmethod
    def _adapter_frame(frame: FrameConfig, adapter: DronePlugin | None = None) -> FrameConfig:
        if adapter is not None and adapter.uses_task_flight_limits:
            return frame
        return frame.model_copy(update={"geofence_polygon": [], "no_fly_zones": [], "min_alt": 0.5, "max_alt": 50.0})

    def _bind_adapter(self, adapter: DronePlugin, world: WorldStore | None) -> None:
        bind = getattr(adapter, "bind_telemetry", None)
        if not callable(bind):
            raise ValueError("机群遥测插件须支持 bind_telemetry")
        bind(clock=self.clock, world_store=world)

    async def _replace_connections(
        self, connections: dict[str, DroneConnection], frame: FrameConfig, world: WorldStore,
        *, force: set[str], authenticate: set[str] | None = None, activate: bool = False,
    ) -> None:
        previous_frame = self._connected_frame
        connections = dict(connections)
        current = self.fleet.adapters
        pending: dict[str, DronePlugin] = {}
        aligned: list[DronePlugin] = []
        try:
            if frame != previous_frame:
                for drone_id in (connections.keys() & current.keys()) - force:
                    adapter = current[drone_id]
                    adapter_frame = self._adapter_frame(frame, adapter)
                    if adapter_frame == self._adapter_frame(previous_frame, adapter):
                        continue
                    if await adapter.update_frame(adapter_frame) is None:
                        force.add(drone_id)
                    else:
                        aligned.append(adapter)
            # 先验证所有规格，再在暂存区连接。整批成功后才切换平台机群。
            configurations = {}
            for drone_id, connection in connections.items():
                if drone_id not in force:
                    continue
                entry = self.registry.get(connection.plugin_id)
                if not isinstance(entry.plugin, DronePlugin):
                    raise ValueError(f"{connection.plugin_id} 不是无人机插件")
                adapter = type(entry.plugin)()
                configurations[drone_id] = adapter, adapter.get_config_model().model_validate(connection.config)

            for drone_id, (adapter, config) in configurations.items():
                pending[drone_id] = adapter
                self._bind_adapter(adapter, None)
                await adapter.connect(config, self._adapter_frame(frame, adapter))
                connection = connections[drone_id]
                saved = {
                    key: value for key, value in connection.config.items()
                    if key not in type(config).model_fields or not type(config).model_fields[key].exclude
                }
                # 连接时使用 Schema 声明的临时字段，写入机群档案前移除。
                connections[drone_id] = replace(connection, config=saved)
                if authenticate is not None and drone_id in authenticate:
                    if not self.fleet.verify(adapter):
                        raise OSError(f"{drone_id} 未通过适配器握手或能力自检")
                    entry = self.fleet.authenticate_connection(
                        connections[drone_id], method="auto_handshake", note=None, authenticated=True,
                    )
                    entry.activated = activate
                    connections[drone_id] = entry
        except (httpx.HTTPError, TimeoutError, OSError) as exc:
            await self._disconnect(pending)
            for adapter in aligned:
                await adapter.update_frame(self._adapter_frame(previous_frame, adapter))
            raise OSError(f"连接机群失败：{exc!s}") from exc
        except (ValueError, KeyError, RuntimeError, asyncio.CancelledError):
            await self._disconnect(pending)
            for adapter in aligned:
                await adapter.update_frame(self._adapter_frame(previous_frame, adapter))
            raise

        removed = current.keys() - connections.keys()
        await self._disconnect({key: current[key] for key in removed | pending.keys() if key in current})
        await world.remove_drones(removed | pending.keys())
        adapters = {key: adapter for key, adapter in (current | pending).items() if key in connections}
        active = {key: adapter for key, adapter in adapters.items() if connections[key].activated}
        transferred = adapters if world is not self.world else pending
        for drone_id, adapter in transferred.items():
            if drone_id in active:
                if drone_id in pending:
                    await world.admit_drone(adapter.get_latest_state())
                self._bind_adapter(adapter, world)
            else:
                self._bind_adapter(adapter, None)
            adapter.bind_payload_handler(self.on_payload_packet)
        for drone_id, adapter in active.items():
            if adapter in aligned:
                state = adapter.get_latest_state()
                await world.update_telemetry(state, received_at=state.last_heartbeat_ts)
        self.fleet.adapters = adapters
        self.drones = active
        self.connections = connections
        self.world = world
        self._connected_frame = frame

    @staticmethod
    async def _disconnect(drones: dict[str, DronePlugin]) -> None:
        await asyncio.gather(*(adapter.disconnect() for adapter in drones.values()))

    def report_completion(self, run_id: str, task: asyncio.Task[SchedulerState]) -> None:
        error = None if task.cancelled() else task.exception()
        if error is not None:
            logger.error("任务后台执行出错", exc_info=error)
        run = self.runs[run_id]
        state, reason = run.scheduler.state, run.scheduler.failure_reason
        if state not in TERMINAL_STATES:
            state, reason = "ABORTED", reason or (str(error) if error is not None else "调度中止")
        self.storage.save_run(RunSummary(
            run_id, state, run.mission.assigned_drone_ids, reason, run.started_at, self.clock.now(),
        ))
        finished = [key for key, entry in self.runs.items() if entry.task.done()]
        # 先落盘再淘汰，已经打开的 WS 仍持有自己的运行对象。
        for key in finished[:max(0, len(finished) - MAX_RETAINED_RUNS)]:
            del self.runs[key]
            if key == self.active_run_id:
                self.active_run_id = None

    async def close(self) -> None:
        try:
            if self.running and self.active_run_id is not None:
                run = self.runs[self.active_run_id]
                await run.scheduler.stop("HOVER", source="shutdown")
                done, _ = await asyncio.wait([run.task], timeout=self.stop_wait_timeout_sec)
                if not done:
                    run.task.cancel()
                    await asyncio.wait([run.task])
        finally:
            try:
                await self.manual.close()
            finally:
                try:
                    await self._disconnect(self.fleet.adapters)
                finally:
                    self.storage.close()


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    platform = Platform()
    app.state.platform = platform
    try:
        if platform.config.platform.auto_connect_sim:
            try:
                await platform.auto_connect_drones()
            except (OSError, KeyError, ValueError, RuntimeError) as exc:
                logger.warning("仿真机群自动连接失败，可稍后重新连接：%s", exc)
        yield
    finally:
        await platform.close()


class _PlatformCors:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or "origin" not in Headers(scope=scope):
            await self.app(scope, receive, send)
            return
        # CORS 与组件共用启动时加载的配置，避免模块导入时提前读取环境变量。
        cors = CORSMiddleware(
            self.app, allow_origins=scope["app"].state.platform.config.platform.cors_origins,
            allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
        )
        await cors(scope, receive, send)


app = FastAPI(title="UMP", version="1.2.0", lifespan=lifespan)
app.add_middleware(_PlatformCors)
for router in (plugins_api.router, missions_api.router, events_api.router, ws_stream.router):
    app.include_router(router)

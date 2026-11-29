import asyncio
import json
import logging
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from ump.api import events_api, missions_api, plugins_api, ws_stream
from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import ExternalMap, FleetTransform, FrameConfig, WorldKB, parse_external_map
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginRegistry
from ump.core.scheduler import SchedulerState
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import DronePlugin

logger = logging.getLogger(__name__)
ROOT = Path(__file__).resolve().parents[3]


def env_csv(key: str, default: str) -> list[str]:
    return list(dict.fromkeys(part.strip() for part in os.getenv(key, default).split(",") if part.strip()))


@dataclass
class _DroneConnection:
    plugin_id: str
    config: dict[str, Any]


class Platform:
    def __init__(self) -> None:
        self.clock = SimClock(extrapolate=True)
        self.world = WorldStore(self.clock)
        self.bus = EventBus(self.clock)
        self.registry = PluginRegistry()
        self.registry.scan(os.getenv("UMP_PLUGINS_DIR", str(ROOT / "plugins")))
        self.validator = Validator(self.registry)
        self.experiments_dir = Path(os.getenv("UMP_EXPERIMENTS_DIR", str(ROOT / "experiments")))
        self.recorder = self.new_recorder()
        self.drones: dict[str, DronePlugin] = {}
        self.connections: dict[str, _DroneConnection] = {}
        self.runs: dict[str, missions_api.MissionRun] = {}
        self.active_run_id: str | None = None
        self.frame = FrameConfig()
        self._connected_frame = self.frame
        self.maps: dict[str, ExternalMap] = {}
        self.active_map_id: str | None = None
        self._load_maps()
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
        if self.active_run_id is None:
            return
        run = self.runs[self.active_run_id]
        if not run.task.done() and drone_id in run.mission.assigned_drone_ids:
            await run.scheduler.on_payload_packet(drone_id, packet)

    async def connect_drones(
        self, drone_ids: list[str] | None = None, *, base_url: str | None = None,
        plugin_id: str | None = None, frame: FrameConfig | None = None,
        drones: list[plugins_api.DroneConnectSpec] | None = None, replace: bool = False,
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

        default_url = base_url or os.getenv("UMP_SIM_BASE_URL", "http://127.0.0.1:9200")
        default_plugin = plugin_id or os.getenv("UMP_SIM_PLUGIN_ID", "sim_drone_adapter")
        requested: dict[str, _DroneConnection] = {}
        for spec in drones:
            previous = self.connections.get(spec.drone_id)
            selected = spec.plugin_id or plugin_id or (previous.plugin_id if previous else default_plugin)
            config = dict(previous.config) if previous is not None and previous.plugin_id == selected else {}
            config.update(spec.config)
            config["drone_id"] = spec.drone_id
            config["base_url"] = spec.base_url or base_url or config.get("base_url") or default_url
            if spec.initial_pose is not None:
                config["initial_pose"] = spec.initial_pose
            if spec.payloads is not None:
                config["payloads"] = spec.payloads
            requested[spec.drone_id] = _DroneConnection(selected, config)
        connections = requested if replace else self.connections | requested
        previous_frame = self.frame
        await self._replace_connections(connections, frame or self.frame, self.world, force=set(requested))
        if frame is not None and frame != previous_frame:
            self.frame = frame.model_copy(deep=True)
            self.active_map_id = None

    @staticmethod
    def default_drone_ids() -> list[str]:
        return env_csv("UMP_DEFAULT_DRONES", "uav_1,uav_2")

    def _load_maps(self) -> None:
        directory = os.getenv("UMP_MAPS_DIR")
        if not directory or not Path(directory).is_dir():
            return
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
                self.import_map(data)
            except (OSError, ValueError) as exc:
                logger.warning("地图 %s 导入失败：%s", path, exc)

    def import_map(
        self, data: dict[str, Any], *, map_id: str | None = None, name: str | None = None,
    ) -> ExternalMap:
        external_map = parse_external_map(data, map_id=map_id, name=name)
        if external_map.map_id == self.active_map_id:
            raise ValueError("活动地图正在使用，请用新的 map_id 导入")
        self.maps[external_map.map_id] = external_map
        return external_map

    async def activate_map(self, map_id: str, fleet_transform: FleetTransform | None = None) -> ExternalMap:
        external_map = self.maps[map_id]
        frame = external_map.frame
        if fleet_transform is not None:
            frame = frame.model_copy(update={"fleet_transform": fleet_transform, "mocap_transform": fleet_transform})
        await self._replace_connections(self.connections, frame, self.world, force=set())
        self.frame = frame.model_copy(deep=True)
        self.active_map_id = map_id
        return external_map.model_copy(update={"frame": self.frame})

    async def world_in_frame(self, frame: FrameConfig) -> WorldKB:
        kb = await self.world.snapshot()
        if self._adapter_frame(frame) == self._connected_frame:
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
        world = WorldStore(self.clock, WorldKB(timestamp=kb.timestamp, elapsed_sec=0, drones=kb.drones))
        await self._replace_connections(self.connections, frame, world, force=set())

    @staticmethod
    def _adapter_frame(frame: FrameConfig) -> FrameConfig:
        return frame.model_copy(update={"geofence_polygon": [], "no_fly_zones": [], "min_alt": 0.5, "max_alt": 50.0})

    def _bind_adapter(self, adapter: DronePlugin, world: WorldStore) -> None:
        bind = getattr(adapter, "bind_telemetry", None)
        if not callable(bind):
            raise ValueError("机群遥测插件须支持 bind_telemetry")
        bind(clock=self.clock, world_store=world)

    async def _replace_connections(
        self, connections: dict[str, _DroneConnection], frame: FrameConfig, world: WorldStore,
        *, force: set[str],
    ) -> None:
        adapter_frame = self._adapter_frame(frame)
        previous_frame = self._connected_frame
        staging = WorldStore(self.clock)
        pending: dict[str, DronePlugin] = {}
        aligned: list[DronePlugin] = []
        try:
            if adapter_frame != previous_frame:
                for drone_id in connections.keys() - force:
                    adapter = self.drones[drone_id]
                    if await adapter.update_frame(adapter_frame) is None:
                        force.add(drone_id)
                    else:
                        aligned.append(adapter)
            # 先验证所有规格，再打开连接，避免无效的后续规格触发部分归位。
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
                self._bind_adapter(adapter, staging)
                await adapter.connect(config, adapter_frame)
        except (httpx.HTTPError, TimeoutError, OSError) as exc:
            await self._disconnect(pending)
            for adapter in aligned:
                await adapter.update_frame(previous_frame)
            raise OSError(f"连接仿真机群失败：{exc!s}") from exc
        except (ValueError, KeyError, RuntimeError, asyncio.CancelledError):
            await self._disconnect(pending)
            for adapter in aligned:
                await adapter.update_frame(previous_frame)
            raise

        removed = self.drones.keys() - connections.keys()
        await self._disconnect({key: self.drones[key] for key in removed | pending.keys() if key in self.drones})
        await world.remove_drones(removed | pending.keys())
        self.drones = {key: pending[key] if key in pending else self.drones[key] for key in connections}
        transferred = self.drones if world is not self.world else pending
        for drone_id, adapter in transferred.items():
            self._bind_adapter(adapter, world)
            adapter.bind_payload_handler(self.on_payload_packet)
            if drone_id in pending or adapter in aligned:
                state = adapter.get_latest_state()
                await world.update_telemetry(state, received_at=state.last_heartbeat_ts)
        # 起飞点只在显式配置时下发，地图重对齐和隐式重连沿用仿真器中的 home。
        self.connections = {
            key: _DroneConnection(connection.plugin_id, {
                name: value for name, value in connection.config.items() if name != "initial_pose"
            }) for key, connection in connections.items()
        }
        self.world = world
        self._connected_frame = adapter_frame

    @staticmethod
    async def _disconnect(drones: dict[str, DronePlugin]) -> None:
        await asyncio.gather(*(adapter.disconnect() for adapter in drones.values()))

    @staticmethod
    def report_completion(task: asyncio.Task[SchedulerState]) -> None:
        if not task.cancelled() and (error := task.exception()) is not None:
            logger.error("任务后台执行出错", exc_info=error)

    async def close(self) -> None:
        try:
            if self.running and self.active_run_id is not None:
                run = self.runs[self.active_run_id]
                await run.scheduler.stop("HOVER")
                done, _ = await asyncio.wait([run.task], timeout=6.0)
                if not done:
                    run.task.cancel()
                    await asyncio.wait([run.task])
        finally:
            await self._disconnect(self.drones)


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    platform = Platform()
    app.state.platform = platform
    try:
        if os.getenv("UMP_AUTO_CONNECT_SIM", "1").strip().lower() not in {"0", "false", "no", "off"}:
            try:
                await platform.connect_drones()
            except (OSError, KeyError, ValueError) as exc:
                logger.warning("仿真机群自动连接失败，可稍后重新连接：%s", exc)
        yield
    finally:
        await platform.close()


app = FastAPI(title="UMP", version="1.2.0", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=env_csv("UMP_CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173"),
    allow_methods=["GET", "POST"], allow_headers=["Content-Type"],
)
for router in (plugins_api.router, missions_api.router, events_api.router, ws_stream.router):
    app.include_router(router)

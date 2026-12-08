import asyncio
import logging
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field, SecretStr

from ump.core.config import SystemConfig
from ump.core.fleet import FleetConflict, FleetDroneEntry
from ump.core.manual_control import ControlError, ControlFrame, SingleCommandHistory, SingleCommandRecord, StopMode
from ump.core.models import DroneState, ExternalMap, FleetTransform, FrameConfig, parse_external_map
from ump.core.registry import PLUGIN_TYPES
from ump.interfaces import DiscoveredDrone, DronePlugin

if TYPE_CHECKING:
    from ump.main import Platform

router = APIRouter(prefix="/api")
logger = logging.getLogger(__name__)


class DroneConnectSpec(BaseModel):
    drone_id: str = Field(min_length=1)
    plugin_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class ConnectRequest(BaseModel):
    drone_ids: list[str] | None = Field(default=None, min_length=1)
    plugin_id: str | None = None
    frame: FrameConfig | None = None
    drones: list[DroneConnectSpec] | None = None
    replace: bool = False
    config: dict[str, Any] = Field(default_factory=dict)
    activate: bool | None = None
    auto_activate: bool | None = None
    auto_authenticate: bool = False
    auth_status: Literal["PENDING"] | None = None


class FleetSelection(BaseModel):
    drone_ids: list[str] = Field(min_length=1)


class DiscoverRequest(BaseModel):
    timeout_sec: float = Field(default=2.5, ge=0.5, le=10.0)
    plugin_ids: list[str] | None = None


class FleetActivation(FleetSelection):
    activated: bool


class FleetAuthentication(FleetSelection):
    action: Literal["approve", "reject", "revoke"]
    method: str = Field(default="auto_handshake", min_length=1, max_length=64)
    credential: SecretStr | None = None
    note: str | None = Field(default=None, max_length=512)


class SingleCommandRequest(BaseModel):
    skill_name: str = Field(min_length=1)
    params: dict[str, Any] = Field(default_factory=dict)


class EmergencyStopRequest(BaseModel):
    mode: StopMode


class ActivateMapRequest(BaseModel):
    fleet_transform: FleetTransform | None = None


class ImportSimMapRequest(BaseModel):
    map_id: str | None = Field(default=None, min_length=1)
    name: str | None = Field(default=None, min_length=1)
    activate: bool = True


class DroneRecoveryRequest(BaseModel):
    action: Literal["standby", "RTL"]


class SystemConfigResponse(BaseModel):
    config_path: str | None
    config: SystemConfig


@router.get("/config")
async def get_system_config(request: Request) -> SystemConfigResponse:
    platform = request.app.state.platform
    path = platform.config_path
    return SystemConfigResponse(config_path=str(path) if path is not None else None, config=platform.config)


@router.get("/plugins")
async def list_plugins(
    request: Request, task_id: str | None = None, mode: Literal["indoor", "outdoor"] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    registry = request.app.state.platform.registry
    planners = registry.planners_for_task(task_id, mode=mode) if task_id is not None else None
    return {
        category: [
            {**entry.manifest.model_dump(exclude={"endpoint", "timeout_sec"}),
             "config_json_schema": entry.config_json_schema}
            for entry in (planners if category == "planner" and planners is not None else registry.by_category(category))
            if mode is None or not entry.manifest.supported_modes or mode in entry.manifest.supported_modes
        ]
        for category in PLUGIN_TYPES
    }


@router.get("/healthz")
async def healthz(request: Request) -> dict[str, Any]:
    platform = request.app.state.platform
    async with platform.lock:
        await platform.check_heartbeats()
        drones = (await platform.world.snapshot()).drones
        registry = platform.registry
        return {
            "status": "degraded" if registry.load_errors else "ok",
            "clock_mode": platform.clock_mode,
            "online_drones": sum(drone.status != "OFFLINE" for drone in drones.values()),
            "total_drones": len(drones),
            "active_run_id": platform.active_run_id if platform.running else None,
            "loaded_plugins": sum(len(registry.by_category(category)) for category in PLUGIN_TYPES),
            "plugin_errors": [asdict(error) for error in registry.load_errors],
        }


@router.get("/drones")
async def list_drones(request: Request) -> list[DroneState]:
    platform = request.app.state.platform
    async with platform.lock:
        await platform.check_heartbeats()
        return list((await platform.world.snapshot()).drones.values())


@router.post("/drones/connect")
async def connect_drones(request: Request, body: ConnectRequest = ConnectRequest()) -> list[DroneState]:
    platform = request.app.state.platform
    async with platform.lock:
        await _connect(platform, body, legacy=True)
        await platform.check_heartbeats()
        return list((await platform.world.snapshot()).drones.values())


async def _connect(platform: "Platform", body: ConnectRequest, *, legacy: bool) -> None:
    if body.activate is not None and body.auto_activate is not None and body.activate != body.auto_activate:
        raise HTTPException(422, "activate 与 auto_activate 的取值须一致")
    activate = body.activate if body.activate is not None else body.auto_activate
    if body.auth_status == "PENDING" and (activate or body.auto_authenticate):
        raise HTTPException(422, "待认证接入不能同时开启自动认证或激活")
    if activate is None and (not legacy or body.auth_status == "PENDING"):
        activate = False
    try:
        await platform.connect_drones(
            body.drone_ids, plugin_id=body.plugin_id, frame=body.frame, drones=body.drones,
            replace=body.replace, config=body.config, auto_activate=activate, auto_authenticate=body.auto_authenticate,
        )
    except FleetConflict as exc:
        raise HTTPException(409, str(exc)) from exc
    except (KeyError, ValueError) as exc:
        raise HTTPException(422, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/fleet")
async def list_fleet(request: Request) -> list[FleetDroneEntry]:
    platform = request.app.state.platform
    async with platform.lock:
        await platform.check_heartbeats()
        return await platform.fleet.entries()


@router.post("/fleet/connect")
async def connect_fleet(request: Request, body: ConnectRequest = ConnectRequest()) -> list[FleetDroneEntry]:
    platform = request.app.state.platform
    async with platform.lock:
        await _connect(platform, body, legacy=False)
        return await platform.fleet.entries()


@router.post("/fleet/discover")
async def discover_fleet(request: Request, body: DiscoverRequest = DiscoverRequest()) -> list[DiscoveredDrone]:
    registry = request.app.state.platform.registry
    registrations = [
        entry for entry in registry.by_category("drone")
        if body.plugin_ids is None or entry.manifest.id in body.plugin_ids
    ]
    results = await asyncio.gather(*(
        type(entry.plugin).discover(timeout_sec=body.timeout_sec) for entry in registrations
    ), return_exceptions=True)
    discovered: dict[tuple[str, str], DiscoveredDrone] = {}
    for entry, result in zip(registrations, results, strict=True):
        manifest = entry.manifest
        if isinstance(result, BaseException):
            logger.warning("无人机适配器 %s 发现失败：%s", manifest.id, result)
            continue
        for drone in result:
            discovered.setdefault(
                (manifest.id, drone.endpoint),
                drone.model_copy(update={"plugin_id": manifest.id, "plugin_name": manifest.name}),
            )
    return list(discovered.values())


@router.post("/fleet/disconnect")
async def disconnect_fleet(request: Request, body: FleetSelection) -> list[FleetDroneEntry]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return await platform.fleet.disconnect(body.drone_ids)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except FleetConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc


@router.post("/fleet/authenticate")
async def authenticate_fleet(request: Request, body: FleetAuthentication) -> list[FleetDroneEntry]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return await platform.fleet.register_auth(
                body.drone_ids, action=body.action, method=body.method,
                credential=body.credential.get_secret_value() if body.credential is not None else None, note=body.note,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except FleetConflict as exc:
            raise HTTPException(409, str(exc)) from exc


@router.post("/fleet/activate")
async def activate_fleet(request: Request, body: FleetActivation) -> list[FleetDroneEntry]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return await platform.fleet.activate(body.drone_ids, body.activated)
        except KeyError as exc:
            raise HTTPException(404, str(exc)) from exc
        except FleetConflict as exc:
            raise HTTPException(409, str(exc)) from exc


@router.post("/drones/{drone_id}/commands", status_code=202)
async def start_command(request: Request, drone_id: str, body: SingleCommandRequest) -> SingleCommandRecord:
    platform = request.app.state.platform
    try:
        if body.skill_name == "LAND" and platform.manual.supports_priority_land(drone_id):
            return await platform.manual.land_now(drone_id)
        async with platform.lock:
            return await platform.manual.start(drone_id, body.skill_name, body.params)
    except ControlError as exc:
        raise HTTPException(exc.status, str(exc)) from exc
    except OSError as exc:
        raise HTTPException(503, str(exc)) from exc


@router.get("/drones/{drone_id}/commands")
async def commands(request: Request, drone_id: str) -> SingleCommandHistory:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return platform.manual.history(drone_id)
        except ControlError as exc:
            raise HTTPException(exc.status, str(exc)) from exc


@router.post("/drones/{drone_id}/commands/cancel")
async def cancel_command(request: Request, drone_id: str) -> dict[str, bool]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return {"cancelled": await platform.manual.cancel(drone_id)}
        except ControlError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc


@router.post("/drones/{drone_id}/emergency_stop")
async def emergency_stop(request: Request, drone_id: str, body: EmergencyStopRequest) -> dict[str, bool]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            await platform.manual.emergency_stop(drone_id, body.mode)
        except ControlError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc
    return {"accepted": True}


@router.post("/drones/{drone_id}/manual_control")
async def manual_control(request: Request, drone_id: str, body: ControlFrame) -> dict[str, bool]:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            await platform.manual.apply_frame(drone_id, body)
        except ControlError as exc:
            raise HTTPException(exc.status, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc
    return {"accepted": True}


@router.post("/drones/{drone_id}/recover")
async def recover_drone(request: Request, drone_id: str, body: DroneRecoveryRequest) -> dict[str, str]:
    platform = request.app.state.platform
    async with platform.lock:
        if platform.running:
            raise HTTPException(409, "任务运行中，请通过任务控制区操作")
        if platform.manual.is_busy(drone_id):
            raise HTTPException(409, "该无人机正在接受单机控制")
        adapter = platform.drones.get(drone_id)
        if adapter is None:
            raise HTTPException(404, "无人机未接入")
        await platform.check_heartbeats()
        drone = (await platform.world.snapshot()).drones.get(drone_id)
        if drone is None or drone.status in {"OFFLINE", "FAULT", "MANUAL"}:
            raise HTTPException(409, "无人机当前不可接管")

        if body.action == "standby":
            latest = adapter.get_latest_state()
            if latest.status not in {"IDLE", "HOVERING"} or latest.active_cmd_id is not None:
                raise HTTPException(409, "无人机须已停稳且无活动指令")
            try:
                await platform.world.set_manual_standby(drone_id, True)
            except ValueError as exc:
                raise HTTPException(409, str(exc)) from exc
        else:
            try:
                await adapter.emergency_stop("RTL")
            except OSError as exc:
                raise HTTPException(503, str(exc)) from exc
            await platform.world.set_manual_standby(drone_id, False)
        return {"drone_id": drone_id, "action": body.action}


def _camera_adapter(request: Request, drone_id: str) -> DronePlugin:
    adapter = request.app.state.platform.drones.get(drone_id)
    if adapter is None:
        raise HTTPException(404, "无人机未接入")
    return adapter


@router.get("/drones/{drone_id}/camera/info")
async def camera_info(request: Request, drone_id: str) -> dict[str, Any]:
    adapter = _camera_adapter(request, drone_id)
    try:
        info = await adapter.fetch_camera_info()
    except (OSError, ValueError) as exc:
        raise HTTPException(503, str(exc)) from exc
    if info is None:
        raise HTTPException(404, "当前无人机未提供机载相机信息")
    return info


@router.get("/drones/{drone_id}/camera/{kind}", response_class=Response)
async def camera_frame(request: Request, drone_id: str, kind: Literal["rgb", "depth"]) -> Response:
    adapter = _camera_adapter(request, drone_id)
    try:
        frame = await adapter.fetch_camera_frame(kind)
    except OSError as exc:
        raise HTTPException(503, str(exc)) from exc
    if frame is None:
        raise HTTPException(404, "当前无人机未提供机载相机画面")
    content, media_type = frame
    return Response(content=content, media_type=media_type, headers={"Cache-Control": "no-store"})


@router.get("/maps")
async def list_maps(request: Request) -> list[ExternalMap]:
    return list(request.app.state.platform.maps.values())


@router.get("/maps/active")
async def active_map(request: Request) -> ExternalMap | None:
    platform = request.app.state.platform
    active = platform.maps.get(platform.active_map_id)
    return active.model_copy(update={"frame": platform.frame}) if active is not None else None


@router.post("/maps/import")
async def import_map(
    request: Request, body: dict[str, Any], map_id: str | None = None, name: str | None = None,
) -> ExternalMap:
    platform = request.app.state.platform
    async with platform.lock:
        try:
            return platform.import_map(body, map_id=map_id, name=name)
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc


@router.post("/maps/import_from_sim")
async def import_map_from_sim(request: Request, body: ImportSimMapRequest | None = None) -> ExternalMap:
    options = body or ImportSimMapRequest()
    platform = request.app.state.platform
    async with platform.lock:
        if options.activate and platform.running:
            raise HTTPException(409, "任务运行中，暂不可切换地图")
        failure = None
        for adapter in platform.drones.values():
            try:
                data = await adapter.fetch_world_map()
            except (OSError, ValueError) as exc:
                failure = str(exc)
                continue
            if data is None:
                continue
            try:
                candidate = parse_external_map(data, map_id=options.map_id, name=options.name)
                if candidate.map_id == platform.active_map_id:
                    if candidate != platform.maps.get(candidate.map_id):
                        raise ValueError("活动地图正在使用，请用新的 map_id 导入")
                    return candidate.model_copy(update={"frame": platform.frame}) if options.activate else candidate
                if not options.activate:
                    return platform.import_map(data, map_id=options.map_id, name=options.name)
            except ValueError as exc:
                failure = str(exc)
                continue
            try:
                return await platform.activate_imported_map(candidate, data)
            except FleetConflict as exc:
                raise HTTPException(409, str(exc)) from exc
            except (KeyError, OSError, ValueError) as exc:
                raise HTTPException(400, str(exc)) from exc
        if failure is not None:
            raise HTTPException(400, failure)
        raise HTTPException(404, "已接入的无人机未提供仿真地图")


@router.post("/maps/{map_id}/activate")
async def activate_map(
    request: Request, map_id: str, body: ActivateMapRequest = ActivateMapRequest(),
) -> ExternalMap:
    platform = request.app.state.platform
    async with platform.lock:
        if platform.running:
            raise HTTPException(409, "任务运行中，暂不可切换地图")
        if map_id not in platform.maps:
            raise HTTPException(404, "地图不存在")
        try:
            return await platform.activate_map(map_id, body.fleet_transform)
        except FleetConflict as exc:
            raise HTTPException(409, str(exc)) from exc
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc

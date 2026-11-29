from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, Response
from pydantic import BaseModel, Field

from ump.core.models import DroneState, ExternalMap, FleetTransform, FrameConfig, PointENU, parse_external_map
from ump.core.registry import PLUGIN_TYPES
from ump.interfaces import DronePlugin

router = APIRouter(prefix="/api")


class DroneConnectSpec(BaseModel):
    drone_id: str = Field(min_length=1)
    initial_pose: PointENU | None = None
    payloads: list[str] | None = None
    base_url: str | None = None
    plugin_id: str | None = None
    config: dict[str, Any] = Field(default_factory=dict)


class ConnectRequest(BaseModel):
    drone_ids: list[str] | None = Field(default=None, min_length=1)
    base_url: str | None = None
    plugin_id: str | None = None
    frame: FrameConfig | None = None
    drones: list[DroneConnectSpec] | None = None
    replace: bool = False


class ActivateMapRequest(BaseModel):
    fleet_transform: FleetTransform | None = None


class ImportSimMapRequest(BaseModel):
    map_id: str | None = Field(default=None, min_length=1)
    name: str | None = Field(default=None, min_length=1)
    activate: bool = True


class DroneRecoveryRequest(BaseModel):
    action: Literal["standby", "RTL"]


@router.get("/plugins")
async def list_plugins(
    request: Request, task_id: str | None = None, mode: Literal["indoor", "outdoor"] | None = None,
) -> dict[str, list[dict[str, Any]]]:
    registry = request.app.state.platform.registry
    planners = registry.planners_for_task(task_id, mode=mode) if task_id is not None else None
    return {
        category: [
            {**entry.manifest.model_dump(), "config_json_schema": entry.config_json_schema}
            for entry in (planners if category == "planner" and planners is not None else registry.by_category(category))
            if mode is None or not entry.manifest.supported_modes or mode in entry.manifest.supported_modes
        ]
        for category in PLUGIN_TYPES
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
        if platform.running:
            raise HTTPException(409, "任务运行中，机群连接暂不可修改")
        try:
            await platform.connect_drones(
                body.drone_ids, base_url=body.base_url, plugin_id=body.plugin_id, frame=body.frame,
                drones=body.drones, replace=body.replace,
            )
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc
        await platform.check_heartbeats()
        return list((await platform.world.snapshot()).drones.values())


@router.post("/drones/{drone_id}/recover")
async def recover_drone(request: Request, drone_id: str, body: DroneRecoveryRequest) -> dict[str, str]:
    platform = request.app.state.platform
    async with platform.lock:
        if platform.running:
            raise HTTPException(409, "任务运行中，请通过任务控制区操作")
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
                previous = platform.maps.get(candidate.map_id)
                if candidate.map_id == platform.active_map_id and candidate == previous:
                    return candidate.model_copy(update={"frame": platform.frame}) if options.activate else candidate
                imported = platform.import_map(data, map_id=options.map_id, name=options.name)
            except ValueError as exc:
                failure = str(exc)
                continue
            if not options.activate:
                return imported
            try:
                return await platform.activate_map(imported.map_id)
            except (KeyError, OSError, ValueError) as exc:
                if previous is None:
                    del platform.maps[imported.map_id]
                else:
                    platform.maps[imported.map_id] = previous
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
        except (KeyError, ValueError) as exc:
            raise HTTPException(422, str(exc)) from exc
        except OSError as exc:
            raise HTTPException(503, str(exc)) from exc

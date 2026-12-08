import asyncio
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from time import monotonic
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, WebSocket
from pydantic import BaseModel, Field
from starlette.websockets import WebSocketDisconnect

from .flight import Command, Drone, DroneConfiguration, Fleet, FleetDroneConfiguration, ManualControl, Position

PHYSICS_PERIOD = 1 / 20
TELEMETRY_PERIOD = 1 / 5
logger = logging.getLogger(__name__)


class CommandId(BaseModel):
    cmd_id: str = Field(min_length=1)


class ExecuteRequest(CommandId):
    skill_name: str
    params: dict[str, Any]


class EmergencyRequest(BaseModel):
    mode: Literal["HOVER", "RTL"]
    pending_cmd_ids: list[str] = Field(default_factory=list)


class FleetConfiguration(BaseModel):
    drones: list[FleetDroneConfiguration]
    replace: bool = False


async def advance_fleet(fleet: Fleet) -> None:
    previous = monotonic()
    try:
        while True:
            await asyncio.sleep(PHYSICS_PERIOD)
            current = monotonic()
            fleet.step((current - previous) * fleet.time_scale)
            previous = current
    except Exception:
        logger.error("运动学步进异常 sim_time=%.3f", fleet.sim_time, exc_info=True)
        raise


def create_app(
    positions: dict[str, Position], time_scale: float, *,
    geofence_bounds: tuple[float, float, float, float] | None = None, max_altitude: float | None = None,
) -> FastAPI:
    fleet = Fleet(positions, time_scale, geofence_bounds=geofence_bounds, max_altitude=max_altitude)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        ticker = asyncio.create_task(advance_fleet(fleet))
        try:
            yield
        finally:
            ticker.cancel()
            with suppress(asyncio.CancelledError):
                await ticker

    app = FastAPI(title="Simple Multirotor Simulator", version="1.2.0", lifespan=lifespan)

    def require_drone(drone_id: str) -> Drone:
        drone = fleet.drones.get(drone_id)
        if drone is None:
            logger.warning("未知无人机 drone_id=%s sim_time=%.3f http_status=404", drone_id, fleet.sim_time)
            raise HTTPException(404, f"未知无人机 {drone_id}")
        return drone

    @app.get("/drones")
    async def list_drones() -> list[dict[str, Any]]:
        return fleet.states()

    @app.post("/drones/{drone_id}/configure")
    async def configure_drone(drone_id: str, request: DroneConfiguration) -> dict[str, Any]:
        return fleet.configure_drone(drone_id, request)

    @app.post("/drones/configure")
    async def configure_fleet(request: FleetConfiguration) -> list[dict[str, Any]]:
        try:
            return fleet.configure_fleet(request.drones, replace=request.replace)
        except ValueError as exc:
            logger.warning("机群配置拒绝 drone_ids=%s sim_time=%.3f http_status=422 error=%s",
                           [drone.drone_id for drone in request.drones], fleet.sim_time, exc)
            raise HTTPException(422, str(exc)) from exc

    @app.post("/drones/{drone_id}/skill/execute")
    async def execute(drone_id: str, request: ExecuteRequest) -> Command:
        command = fleet.execute(require_drone(drone_id), request.cmd_id, request.skill_name, request.params)
        if command.status == "FAILED":
            logger.warning("指令拒绝 drone_id=%s cmd_id=%s skill_name=%s sim_time=%.3f status=%s error=%s",
                           drone_id, request.cmd_id, request.skill_name, fleet.sim_time, command.status, command.error)
        return command

    @app.post("/drones/{drone_id}/skill/cancel")
    async def cancel(drone_id: str, request: CommandId) -> dict[str, Any]:
        drone = require_drone(drone_id)
        cancelled = fleet.cancel(drone, request.cmd_id)
        if not cancelled:
            status = 409 if drone.motion is not None else 200
            logger.warning("取消未确认 drone_id=%s cmd_id=%s sim_time=%.3f http_status=%s",
                           drone_id, request.cmd_id, fleet.sim_time, status)
            if status == 409:
                raise HTTPException(409, "取消请求与当前运行指令不符")
        return {"cancelled": cancelled, "drone_status": drone.resting_status}

    @app.get("/drones/{drone_id}/skills/{cmd_id}")
    async def query(drone_id: str, cmd_id: str) -> Command:
        command = fleet.query(require_drone(drone_id), cmd_id)
        if command is None:
            raise HTTPException(404, f"未知指令 {cmd_id}")
        return command

    @app.post("/drones/{drone_id}/manual_control")
    async def manual_control(drone_id: str, request: ManualControl) -> dict[str, bool]:
        require_drone(drone_id)
        fleet.set_manual_control(drone_id, request)
        return {"accepted": True}

    @app.post("/drones/{drone_id}/emergency_stop")
    async def stop(drone_id: str, request: EmergencyRequest) -> dict[str, bool]:
        fleet.emergency_stop(require_drone(drone_id), request.mode, pending_cmd_ids=request.pending_cmd_ids)
        return {"accepted": True}

    @app.websocket("/ws/telemetry")
    async def telemetry(websocket: WebSocket) -> None:
        await websocket.accept()
        cursor = fleet.event_index
        try:
            while True:
                # 每个连接保留自己的游标，终态广播不会被第一个订阅者消费掉。
                frame = {
                    "sim_time": fleet.sim_time,
                    "time_scale": fleet.time_scale,
                    "drones": fleet.states(),
                    "skill_events": [event for index, event in fleet.events if index > cursor],
                }
                cursor = fleet.event_index
                await websocket.send_json(frame)
                await asyncio.sleep(TELEMETRY_PERIOD)
        except (WebSocketDisconnect, OSError):
            return

    return app

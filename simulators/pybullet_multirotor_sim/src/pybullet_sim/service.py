import asyncio
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from functools import partial
from queue import Empty, SimpleQueue
from threading import Lock
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response, WebSocket
from starlette.websockets import WebSocketDisconnect

from .camera import Camera, CameraFrame
from .flight import CONTROL_HZ, BusyDrone, Fleet
from .wire import CACHE_LIMIT, CommandId, DroneConfiguration, EmergencyRequest, ExecuteRequest, FleetConfiguration

TELEMETRY_PERIOD = 1 / 5


@dataclass(frozen=True)
class Snapshot:
    tick: int
    sim_time: float
    drones: list[dict[str, Any]]
    skill_events: tuple[tuple[int, dict[str, Any]], ...]
    payload_packets: tuple[tuple[int, dict[str, Any]], ...]
    coverage_packets: tuple[dict[str, Any], ...] = ()


class Simulation:
    def __init__(self, fleet: Fleet, camera: Camera, *, camera_hz: float) -> None:
        self.fleet = fleet
        self.camera = camera
        self.camera_hz = camera_hz
        self._next_camera_tick = 1.0
        self._requests: SimpleQueue[tuple[Callable[[], Any], Future[Any]]] = SimpleQueue()
        self._lock = Lock()
        self._snapshot = Snapshot(0, 0.0, fleet.states(), (), ())
        self._images: dict[str, CameraFrame] = {}
        self._packets: deque[tuple[int, dict[str, Any]]] = deque(maxlen=CACHE_LIMIT)
        self._coverage: dict[str, dict[str, Any]] = {}

    async def call(self, operation: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        future: Future[Any] = Future()
        self._requests.put((partial(operation, *args, **kwargs), future))
        try:
            return await asyncio.wrap_future(future)
        except BusyDrone as exc:
            raise HTTPException(409, str(exc)) from exc
        except KeyError as exc:
            raise HTTPException(404, exc.args[0]) from exc
        except ValueError as exc:
            raise HTTPException(422, str(exc)) from exc

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def image(self, drone_id: str) -> CameraFrame:
        with self._lock:
            drone = next((state for state in self._snapshot.drones if state["drone_id"] == drone_id), None)
            if drone is None or "rgbd_camera" not in drone["payloads"]:
                raise HTTPException(404, "该无人机没有 RGB-D 相机")
            if drone_id not in self._images:
                raise HTTPException(503, "相机正在采集首帧")
            return self._images[drone_id]

    def step(self) -> None:
        # 接收 HTTP 操作的线程只提交请求，刚体操作及刹停回执均在物理线程完成。
        for _ in range(32):
            try:
                operation, future = self._requests.get_nowait()
            except Empty:
                break
            if future.set_running_or_notify_cancel():
                try:
                    future.set_result(operation())
                except (KeyError, ValueError) as exc:
                    future.set_exception(exc)
        self.fleet.step()
        fleet = self.fleet
        attached = {key: drone for key, drone in fleet.drones.items() if "rgbd_camera" in drone.payloads}
        images = {
            key: frame for key, frame in self._images.items()
            if key in attached and frame.timestamp > attached[key].configured_tick / CONTROL_HZ
        }
        for key in self._coverage.keys() - images.keys():
            del self._coverage[key]
        client = fleet.client
        if not attached or len(images) < len(attached):
            self._next_camera_tick = min(self._next_camera_tick, fleet.tick)
        if attached and client is not None and fleet.tick >= self._next_camera_tick:
            # 全机共享采集时隙，优先没有首帧或最久未更新的相机。
            drone = attached[min(attached, key=lambda key: images[key].timestamp if key in images else -1.0)]
            position = tuple(map(float, drone.observation[:3]))
            frame, packets = self.camera.capture(client, position, drone.yaw, fleet.sim_time)
            images[drone.drone_id] = frame
            for packet in packets:
                entry = {"drone_id": drone.drone_id, "packet": packet}
                if packet["type"] == "camera_coverage":
                    self._coverage[drone.drone_id] = entry
                else:
                    self._packets.append((fleet.tick, entry))
            interval = max(1.0, CONTROL_HZ / self.camera_hz / len(attached))
            self._next_camera_tick = max(fleet.tick + 1, self._next_camera_tick + interval)
        snapshot = Snapshot(
            fleet.tick, fleet.sim_time, fleet.states(), tuple(fleet.events), tuple(self._packets),
            tuple(self._coverage.values()),
        )
        with self._lock:
            self._images = images
            self._snapshot = snapshot


def create_app(sim: Simulation, exported_map: dict[str, Any]) -> FastAPI:
    app = FastAPI(title="PyBullet Multirotor Simulator", version="1.2.0")
    fleet = sim.fleet

    @app.get("/drones")
    async def drones() -> list[dict[str, Any]]:
        return await sim.call(fleet.states)

    @app.post("/drones/{drone_id}/configure")
    async def configure_drone(drone_id: str, request: DroneConfiguration) -> dict[str, Any]:
        return await sim.call(fleet.configure_drone, drone_id, request)

    @app.post("/drones/configure")
    async def configure_fleet(request: FleetConfiguration) -> list[dict[str, Any]]:
        return await sim.call(fleet.configure_fleet, request.drones, replace=request.replace)

    @app.post("/drones/{drone_id}/skill/execute")
    async def execute(drone_id: str, request: ExecuteRequest) -> dict[str, Any]:
        return await sim.call(fleet.execute, drone_id, request.cmd_id, request.skill_name, request.params)

    @app.post("/drones/{drone_id}/skill/cancel")
    async def cancel(drone_id: str, request: CommandId) -> dict[str, Any]:
        return await sim.call(fleet.cancel, drone_id, request.cmd_id)

    @app.get("/drones/{drone_id}/skills/{cmd_id}")
    async def query(drone_id: str, cmd_id: str) -> dict[str, Any]:
        return await sim.call(fleet.query, drone_id, cmd_id)

    @app.post("/drones/{drone_id}/emergency_stop")
    async def stop(drone_id: str, request: EmergencyRequest) -> dict[str, bool]:
        return await sim.call(fleet.emergency_stop, drone_id, request.mode)

    @app.get("/world/export_map")
    async def export_map() -> dict[str, Any]:
        return exported_map

    @app.get("/drones/{drone_id}/camera/info")
    async def camera_info(drone_id: str) -> dict[str, int | float]:
        return sim.camera.info(sim.image(drone_id).timestamp)

    @app.get("/drones/{drone_id}/camera/{kind}")
    async def camera_image(drone_id: str, kind: Literal["rgb", "depth"]) -> Response:
        image = sim.image(drone_id)
        return Response(image.rgb_jpeg if kind == "rgb" else image.depth_jpeg, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Sim-Time": str(image.timestamp)})

    @app.websocket("/ws/telemetry")
    async def telemetry(websocket: WebSocket) -> None:
        await websocket.accept()
        current = sim.snapshot()
        skill_cursor = current.skill_events[-1][0] if current.skill_events else 0
        packet_cursor = current.tick
        try:
            while True:
                frame = sim.snapshot()
                await websocket.send_json({
                    "sim_time": frame.sim_time,
                    "time_scale": 1.0,
                    "drones": frame.drones,
                    "skill_events": [event for index, event in frame.skill_events if index > skill_cursor],
                    "payload_packets": [
                        *frame.coverage_packets, *(packet for tick, packet in frame.payload_packets if tick > packet_cursor),
                    ],
                })
                if frame.skill_events:
                    skill_cursor = frame.skill_events[-1][0]
                packet_cursor = frame.tick
                await asyncio.sleep(TELEMETRY_PERIOD)
        except (OSError, WebSocketDisconnect):
            return

    return app

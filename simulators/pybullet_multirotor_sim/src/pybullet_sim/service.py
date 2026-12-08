import asyncio
import logging
from collections import deque
from collections.abc import Callable
from concurrent.futures import Future
from dataclasses import dataclass
from functools import partial
from math import dist
from queue import Empty, SimpleQueue
from threading import Lock
from time import perf_counter
from typing import Any, Literal

from fastapi import FastAPI, HTTPException, Response, WebSocket
from starlette.websockets import WebSocketDisconnect

from .camera import Camera, CameraFrame
from .flight import CONTROL_HZ, BusyDrone, Drone, Fleet, angle
from .scene import XYZ
from .wire import CACHE_LIMIT, CommandId, DroneConfiguration, EmergencyRequest, ExecuteRequest, FleetConfiguration, ManualControl

TELEMETRY_PERIOD = 1 / 5
DEFAULT_PREVIEW_HZ = 10.0
SLOW_CALL_SECONDS = 0.5
logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class Snapshot:
    tick: int
    sim_time: float
    drones: list[dict[str, Any]]
    skill_events: tuple[tuple[int, dict[str, Any]], ...]
    payload_packets: tuple[tuple[int, dict[str, Any]], ...]
    coverage_packets: tuple[tuple[int, dict[str, Any]], ...] = ()


class Simulation:
    def __init__(self, fleet: Fleet, camera: Camera, *, camera_hz: float, preview_hz: float = DEFAULT_PREVIEW_HZ) -> None:
        self.fleet = fleet
        self.camera = camera
        self.camera_hz = camera_hz
        self.preview_hz = preview_hz
        self._next_camera_tick = 1.0
        self._next_preview_tick = 1.0
        self._requests: SimpleQueue[tuple[Callable[[], Any], Future[Any]]] = SimpleQueue()
        self._lock = Lock()
        self._snapshot = Snapshot(0, 0.0, fleet.states(), (), ())
        self._images: dict[str, CameraFrame] = {}
        self._observation_poses: dict[str, tuple[int, XYZ, float]] = {}
        self._preview_requests: set[str] = set()
        self._packets: deque[tuple[int, dict[str, Any]]] = deque(maxlen=CACHE_LIMIT)
        self._coverage: dict[str, tuple[int, dict[str, Any]]] = {}

    async def call(
        self, operation: Callable[..., Any], *args: Any, log_context: str | None = None, **kwargs: Any,
    ) -> Any:
        started = perf_counter()
        future: Future[Any] = Future()
        self._requests.put((partial(operation, *args, **kwargs), future))
        try:
            result = await asyncio.wrap_future(future)
        except (BusyDrone, KeyError, ValueError) as exc:
            status = 409 if isinstance(exc, BusyDrone) else 404 if isinstance(exc, KeyError) else 422
            detail = exc.args[0] if isinstance(exc, KeyError) else str(exc)
            if log_context is not None:
                logger.warning("HTTP %s %s sim_time=%.3f http_status=%s status=REJECTED latency_ms=%.1f error=%s",
                               operation.__name__, log_context, self.snapshot().sim_time, status,
                               (perf_counter() - started) * 1000, detail, exc_info=True)
            raise HTTPException(status, detail) from exc
        except Exception:
            logger.error("HTTP %s %s sim_time=%.3f http_status=500 status=FAILED latency_ms=%.1f",
                         operation.__name__, log_context or "", self.snapshot().sim_time,
                         (perf_counter() - started) * 1000, exc_info=True)
            raise
        finally:
            elapsed = perf_counter() - started
            if elapsed > SLOW_CALL_SECONDS:
                logger.warning("物理线程调用超时阈值 operation=%s %s latency_ms=%.1f",
                               operation.__name__, log_context or "", elapsed * 1000)
        if log_context is not None:
            fields = result if isinstance(result, dict) else {}
            status = fields.get("status", fields.get("drone_status", "OK"))
            error = fields.get("error")
            if fields.get("cancelled") is False:
                error = "未取消该指令"
            log = logger.warning if error or status == "FAILED" else logger.info
            log("HTTP %s %s sim_time=%.3f http_status=200 status=%s latency_ms=%.1f error=%s", operation.__name__,
                log_context, self.snapshot().sim_time, status, elapsed * 1000, error)
        return result

    def snapshot(self) -> Snapshot:
        with self._lock:
            return self._snapshot

    def image(self, drone_id: str, *, refresh: bool = False) -> CameraFrame:
        with self._lock:
            drone = next((state for state in self._snapshot.drones if state["drone_id"] == drone_id), None)
            if drone is None or "rgbd_camera" not in drone["payloads"]:
                raise HTTPException(404, "该无人机没有 RGB-D 相机")
            if drone_id not in self._images:
                raise HTTPException(503, "相机正在采集首帧")
            if refresh:
                self._preview_requests.add(drone_id)
            return self._images[drone_id]

    def _needs_observations(self, drone: Drone) -> bool:
        if not self.fleet.gui:
            return True
        if drone.motion is not None:
            return drone.motion.skill != "RTL"
        if drone.resting_status != "IDLE":
            return True
        last = self._observation_poses.get(drone.drone_id)
        return last is not None and (dist(last[1], drone.position) > 0.03 or abs(angle(drone.yaw - last[2])) > 0.04)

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
                except Exception as exc:
                    # HTTP 等待者也能收到异常，物理主循环仍按原行为退出。
                    future.set_exception(exc)
                    raise
        fleet = self.fleet
        self._packets.extend((fleet.tick, packet) for packet in fleet.step())
        attached = {key: drone for key, drone in fleet.drones.items() if "rgbd_camera" in drone.payloads}
        images = {
            key: frame for key, frame in self._images.items()
            if key in attached and frame.timestamp > attached[key].configured_tick / CONTROL_HZ
        }
        for key in self._observation_poses.keys() - images.keys():
            del self._observation_poses[key]
        observing = {key for key, drone in attached.items() if self._needs_observations(drone)}
        for key in self._coverage.keys() - (images.keys() & observing):
            del self._coverage[key]
        missing = attached.keys() - images.keys()
        if not observing:
            self._next_camera_tick = fleet.tick
        due = observing if fleet.tick >= self._next_camera_tick else set()
        # 后台观测优先，预览只占空余时隙。两种请求同机时共享本次渲染。
        with self._lock:
            self._preview_requests.intersection_update(attached)
            key = None
            if missing:
                key = next(key for key in attached if key in missing)
            elif due:
                key = min((key for key in attached if key in due), key=lambda key: self._observation_poses[key][0])
            elif self._preview_requests and fleet.tick >= self._next_preview_tick:
                key = min(self._preview_requests, key=lambda key: images[key].timestamp)
                self._next_preview_tick = fleet.tick + CONTROL_HZ / self.preview_hz
            if key is not None:
                self._preview_requests.discard(key)
        client = fleet.client
        if key is not None and client is not None:
            drone = attached[key]
            observe = key in observing and (key in missing or key in due)
            position = tuple(map(float, drone.observation[:3]))
            frame, packets = self.camera.capture(client, position, drone.yaw, fleet.sim_time, observe=observe)
            images[key] = frame
            if key in missing or observe:
                self._observation_poses[key] = (fleet.tick, drone.position, drone.yaw)
            if observe:
                interval = max(1.0, CONTROL_HZ / self.camera_hz / len(observing))
                self._next_camera_tick = max(fleet.tick + 1, self._next_camera_tick + interval)
            for packet in packets:
                entry = {"drone_id": drone.drone_id, "packet": packet}
                if packet["type"] == "camera_coverage":
                    self._coverage[drone.drone_id] = (fleet.tick, entry)
                else:
                    self._packets.append((fleet.tick, entry))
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
        return await sim.call(fleet.configure_drone, drone_id, request,
                              log_context=f"drone_id={drone_id} cmd_id=- skill_name=-")

    @app.post("/drones/configure")
    async def configure_fleet(request: FleetConfiguration) -> list[dict[str, Any]]:
        ids = [drone.drone_id for drone in request.drones]
        return await sim.call(fleet.configure_fleet, request.drones, replace=request.replace,
                              log_context=f"drone_id={ids} cmd_id=- skill_name=- replace={request.replace}")

    @app.post("/drones/{drone_id}/skill/execute")
    async def execute(drone_id: str, request: ExecuteRequest) -> dict[str, Any]:
        return await sim.call(
            fleet.execute, drone_id, request.cmd_id, request.skill_name, request.params,
            log_context=f"drone_id={drone_id} cmd_id={request.cmd_id} skill_name={request.skill_name}",
        )

    @app.post("/drones/{drone_id}/skill/cancel")
    async def cancel(drone_id: str, request: CommandId) -> dict[str, Any]:
        return await sim.call(fleet.cancel, drone_id, request.cmd_id,
                              log_context=f"drone_id={drone_id} cmd_id={request.cmd_id} skill_name=-")

    @app.get("/drones/{drone_id}/skills/{cmd_id}")
    async def query(drone_id: str, cmd_id: str) -> dict[str, Any]:
        return await sim.call(fleet.query, drone_id, cmd_id)

    @app.post("/drones/{drone_id}/manual_control")
    async def manual_control(drone_id: str, request: ManualControl) -> dict[str, bool]:
        await sim.call(fleet.set_manual_control, drone_id, request)
        return {"accepted": True}

    @app.post("/drones/{drone_id}/emergency_stop")
    async def stop(drone_id: str, request: EmergencyRequest) -> dict[str, bool]:
        drone = next((state for state in sim.snapshot().drones if state["drone_id"] == drone_id), {})
        cmd_id = drone.get("active_cmd_id") or "-"
        return await sim.call(fleet.emergency_stop, drone_id, request.mode,
                              pending_cmd_ids=request.pending_cmd_ids,
                              log_context=f"drone_id={drone_id} cmd_id={cmd_id} skill_name={request.mode}")

    @app.get("/world/export_map")
    async def export_map() -> dict[str, Any]:
        return exported_map

    @app.get("/drones/{drone_id}/camera/info")
    async def camera_info(drone_id: str) -> dict[str, int | float]:
        return sim.camera.info(sim.image(drone_id).timestamp)

    @app.get("/drones/{drone_id}/camera/{kind}")
    async def camera_image(drone_id: str, kind: Literal["rgb", "depth"]) -> Response:
        image = sim.image(drone_id, refresh=True)
        return Response(image.rgb_jpeg if kind == "rgb" else image.depth_jpeg, media_type="image/jpeg",
                        headers={"Cache-Control": "no-store", "X-Sim-Time": str(image.timestamp)})

    @app.websocket("/ws/telemetry")
    async def telemetry(websocket: WebSocket) -> None:
        await websocket.accept()
        current = sim.snapshot()
        skill_cursor = current.skill_events[-1][0] if current.skill_events else 0
        packet_cursor = current.tick
        coverage_cursor = -1
        try:
            while True:
                frame = sim.snapshot()
                await websocket.send_json({
                    "sim_time": frame.sim_time,
                    "time_scale": 1.0,
                    "drones": frame.drones,
                    "skill_events": [event for index, event in frame.skill_events if index > skill_cursor],
                    "payload_packets": [
                        *(packet for tick, packet in frame.coverage_packets if tick > coverage_cursor),
                        *(packet for tick, packet in frame.payload_packets if tick > packet_cursor),
                    ],
                })
                if frame.skill_events:
                    skill_cursor = frame.skill_events[-1][0]
                packet_cursor = frame.tick
                # 新连接收到最新覆盖；后续只发有新观测的无人机。
                coverage_cursor = frame.tick
                await asyncio.sleep(TELEMETRY_PERIOD)
        except (OSError, WebSocketDisconnect):
            return

    return app

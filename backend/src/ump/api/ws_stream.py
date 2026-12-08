import asyncio
from contextlib import suppress
from typing import Any
from uuid import uuid4

from fastapi import APIRouter, WebSocket, WebSocketDisconnect
from pydantic import ValidationError

from ump.core.manual_control import ControlError, ControlFrame
from ump.core.models import PlanGraph, PointENU, WorldKB

from .missions_api import MissionRun

router = APIRouter()
SNAPSHOT_INTERVAL = 0.25


def _waypoints(run: MissionRun, graph: PlanGraph, world: WorldKB) -> dict[str, list[dict[str, Any]]]:
    routes = {}
    for node_id, node in graph.nodes.items():
        if node.node_type != "SKILL" or node.status not in {"PENDING", "READY", "RUNNING"}:
            continue
        result, _, steps = run.scheduler.validator.prepare_execution(node, run.mission.frame, world)
        if result.ok:
            routes[node_id] = [
                PointENU.model_validate(step["params"]).model_dump(mode="json")
                for step in steps if step["skill_name"] == "GOTO"
            ]
    return routes


@router.websocket("/ws/missions/{run_id}")
async def mission_stream(socket: WebSocket, run_id: str) -> None:
    platform = socket.app.state.platform
    run = platform.runs.get(run_id)
    if run is None:
        await socket.close(code=4404)
        return
    await socket.accept()

    async def send(kind: str, data: dict[str, Any]) -> None:
        await socket.send_json({"type": kind, "timestamp": platform.clock.now(), "data": data})

    graph_revision: tuple[int | None, int] | None = None
    log_key = None
    scheduler = run.scheduler
    with platform.bus.subscribe() as events:
        disconnect = asyncio.create_task(socket.receive())
        get_event = asyncio.create_task(events.get())
        try:
            while True:
                world = await scheduler.world_store.snapshot()
                # 已结束的运行持有旧 WorldStore，当前机群权限仍适用于该流。
                world = world.model_copy(update={
                    "drones": {key: value for key, value in world.drones.items() if key in platform.drones},
                })
                await send("world_snapshot", world.model_dump(mode="json"))
                revision = scheduler.graph_stream_revision
                if revision != graph_revision and (graph := scheduler.active_graph) is not None:
                    graph_revision = revision
                    await send("plan_graph", graph.model_dump(mode="json") | {"waypoints": _waypoints(run, graph, world)})
                current_key = (scheduler.state, scheduler.failure_reason, run.task.done())
                if current_key != log_key:
                    log_key = current_key
                    state, reason, finished = current_key
                    validation = scheduler.last_validation
                    await send("log", {
                        "state": state, "failure_reason": reason, "finished": finished,
                        "validation": validation.model_dump(mode="json") if validation else None,
                    })

                deadline = asyncio.get_running_loop().time() + SNAPSHOT_INTERVAL
                while (remaining := deadline - asyncio.get_running_loop().time()) > 0:
                    done, _ = await asyncio.wait((disconnect, get_event), timeout=remaining,
                                                 return_when=asyncio.FIRST_COMPLETED)
                    if not done:
                        break
                    if disconnect in done:
                        if disconnect.result()["type"] == "websocket.disconnect":
                            return
                        disconnect = asyncio.create_task(socket.receive())
                    if get_event in done:
                        event = get_event.result()
                        if platform.active_run_id == run_id:
                            await send("event", event.model_dump(mode="json"))
                        get_event = asyncio.create_task(events.get())
        except (WebSocketDisconnect, OSError):
            return
        finally:
            for task in (disconnect, get_event):
                task.cancel()
                with suppress(asyncio.CancelledError):
                    await task


@router.websocket("/ws/drones/{drone_id}/control")
async def drone_control_stream(socket: WebSocket, drone_id: str) -> None:
    platform = socket.app.state.platform
    origin = socket.headers.get("origin")
    host = socket.headers.get("host")
    if origin and origin not in {
        f"http://{host}", f"https://{host}", *platform.config.platform.cors_origins,
    }:
        await socket.close(code=4403)
        return
    owner = uuid4().hex
    async with platform.lock:
        try:
            platform.manual.claim(drone_id, owner)
        except ControlError as exc:
            if exc.status == 403:
                # 同源连接需完成握手，浏览器才能收到权限拒绝的关闭码。
                await socket.accept()
            await socket.close(code=4000 + exc.status, reason=str(exc)[:40])
            return
    await socket.accept()
    incoming = asyncio.create_task(socket.receive_json())
    loop = asyncio.get_running_loop()
    next_snapshot = loop.time()
    try:
        while True:
            done, _ = await asyncio.wait({incoming}, timeout=max(0, next_snapshot - loop.time()))
            if incoming in done:
                message = incoming.result()
                incoming = asyncio.create_task(socket.receive_json())
                if not isinstance(message, dict):
                    await socket.close(code=4400, reason="Invalid frame")
                    return
                kind = message.pop("type", None)
                if kind == "ping":
                    async with platform.lock:
                        session = platform.manual.sessions.get(drone_id)
                        now = platform.clock.now()
                        if session is not None and session.owner == owner and now < session.updated_at + session.release_after:
                            session.updated_at = now
                    await socket.send_json({"type": "pong"})
                elif kind == "rc":
                    try:
                        frame = ControlFrame.model_validate(message)
                        async with platform.lock:
                            await platform.manual.apply_frame(drone_id, frame, owner=owner)
                    except (ControlError, OSError, ValidationError) as exc:
                        status = exc.status if isinstance(exc, ControlError) else 503 if isinstance(exc, OSError) else 422
                        await socket.send_json({"type": "error", "status": status, "detail": str(exc)})
                else:
                    await socket.close(code=4400, reason="Invalid frame type")
                    return
            if loop.time() >= next_snapshot:
                session = platform.manual.sessions.get(drone_id)
                if session is None or session.owner != owner:
                    await socket.close(code=4409, reason="Control released")
                    return
                state = (await platform.world.snapshot()).drones.get(drone_id)
                command = platform.manual.active.get(drone_id)
                await socket.send_json({
                    "type": "snapshot", "timestamp": platform.clock.now(),
                    "telemetry": state.model_dump(mode="json") if state is not None else None,
                    "command": command.model_dump(mode="json") if command is not None else None,
                })
                next_snapshot = loop.time() + 0.08
    except (WebSocketDisconnect, OSError, ValueError):
        return
    finally:
        incoming.cancel()
        with suppress(asyncio.CancelledError, WebSocketDisconnect, ValueError):
            await incoming
        async with platform.lock:
            try:
                await platform.manual.release(drone_id, owner=owner)
            except (ControlError, OSError):
                await socket.app.state.platform.check_heartbeats()

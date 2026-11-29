import asyncio
from contextlib import suppress
from typing import Any

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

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

    version: int | None = None
    log_key = None
    routes: dict[str, list[dict[str, Any]]] = {}
    with platform.bus.subscribe() as events:
        disconnect = asyncio.create_task(socket.receive())
        get_event = asyncio.create_task(events.get())
        try:
            while True:
                world = await run.scheduler.world_store.snapshot()
                state = run.status(run_id)
                graph = state.active_graph
                await send("world_snapshot", world.model_dump(mode="json"))
                if graph is not None:
                    if graph.version != version:
                        routes = _waypoints(run, graph, world)
                        version = graph.version
                    await send("plan_graph", graph.model_dump(mode="json") | {"waypoints": routes})
                current_key = (state.state, state.failure_reason, run.task.done())
                if current_key != log_key:
                    log_key = current_key
                    await send("log", {
                        "state": state.state, "failure_reason": state.failure_reason, "finished": run.task.done(),
                        "validation": state.validation.model_dump(mode="json") if state.validation else None,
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

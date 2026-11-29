import asyncio
import csv
import json
import os
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import BaseModel

from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import FrameConfig, MissionIR, PlanGraph, PlanNode, SystemEvent, WorldKB
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginRegistry
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import HEARTBEAT_TIMEOUT, WorldStore
from ump.interfaces import PlannerPlugin

ROOT = Path(__file__).resolve().parents[2]


@asynccontextmanager
async def simulator(
    time_scale: float, directory: Path, *, options: tuple[str, ...] = (),
) -> AsyncIterator[tuple[str, subprocess.Popen[bytes]]]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    log_path = directory / "sim.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "sim_server", "--port", str(port), "--time-scale", str(time_scale),
             "--initial-positions", '{"uav_2":[8,0,0]}', *options],
            cwd=directory, stdout=log, stderr=subprocess.STDOUT,
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        try:
            async with httpx.AsyncClient(base_url=url, timeout=0.2, trust_env=False) as client:
                for _ in range(80):
                    try:
                        if (await client.get("/drones")).is_success:
                            break
                    except httpx.TransportError:
                        if process.poll() is not None:
                            pytest.fail(log_path.read_text())
                    await asyncio.sleep(0.05)
                else:
                    pytest.fail(f"独立仿真器未就绪\n{log_path.read_text()}")
            yield url, process
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    await asyncio.to_thread(process.wait, 2)
                except subprocess.TimeoutExpired:
                    process.kill()
            await asyncio.to_thread(process.wait, 2)


def registry_for(clock: SimClock) -> PluginRegistry:
    registry = PluginRegistry()
    builtins = {entry.manifest.id for entry in registry.scan(ROOT / "plugins")}
    assert {"sim_drone_adapter", "virtual_target_and_battery", "greedy_event_planner",
            "inspect_point", "patrol_area", "search_and_inspect"} <= builtins
    registry.get_skill("PATROL_AREA").bind_clock(clock)
    return registry


async def connect_drone(
    stack: AsyncExitStack, registry: PluginRegistry, url: str, drone_id: str,
    clock: SimClock, world: WorldStore, frame: FrameConfig,
) -> Any:
    prototype = registry.get("sim_drone_adapter").plugin
    adapter = type(prototype)(clock=clock, world_store=world)
    config = prototype.get_config_model()(base_url=url, drone_id=drone_id)
    await adapter.connect(config, frame)
    stack.push_async_callback(adapter.disconnect)
    return adapter


@pytest.mark.asyncio
@pytest.mark.parametrize("scale", [1.0, 5.0])
async def test_two_drones_discover_preempt_and_resume(tmp_path: Path, scale: float) -> None:
    async with simulator(scale, tmp_path) as (url, _), AsyncExitStack() as stack:
        clock = SimClock(scale, extrapolate=True)
        world = WorldStore(clock)
        bus = EventBus(clock)
        registry = registry_for(clock)
        frame = FrameConfig(geofence_polygon=[(-1, -1), (10, -1), (10, 3), (-1, 3)])
        drones = {
            key: await connect_drone(stack, registry, url, key, clock, world, frame)
            for key in ("uav_1", "uav_2")
        }
        wire: dict[str, list[tuple[str, dict[str, Any], dict[str, Any]]]] = {key: [] for key in drones}

        def capture_for(drone_id: str) -> Any:
            async def capture(response: httpx.Response) -> None:
                request = response.request
                if request.method == "POST":
                    response_body = json.loads(await response.aread())
                    wire[drone_id].append((request.url.path, json.loads(request.content), response_body))

            return capture

        for key, drone in drones.items():
            drone._http.event_hooks["response"].append(capture_for(key))

        task = registry.get("search_and_inspect").plugin
        mission = task.compile_mission(
            task.get_config_model()(
                search_polygon=[(0, 0), (4, 0), (4, 2), (0, 2)], search_altitude=1.0,
                inspection_points=[{"x": 8, "y": 1, "z": 1}],
            ), frame, list(drones),
        )
        planner = registry.get("greedy_event_planner").plugin
        config = planner.get_config_model()(takeoff_altitude=1.0, line_spacing=1.0, speed=2.0, hover_sec=0.25)
        monitor = registry.get("virtual_target_and_battery").plugin
        monitor_config = monitor.get_config_model()(
            targets=[{"target_id": "found", "point": {"x": 2, "y": 0.5, "z": 1}}],
            detection_radius=1.15,
        )
        recorder = ExperimentRecorder(clock, tmp_path / "experiments")
        scheduler = PlanScheduler(
            clock, world, bus, Validator(registry), drones, recorder=recorder,
            monitors=((monitor, monitor_config),), tick_interval=0.05,
        )
        async with asyncio.timeout(14):
            assert await scheduler.run(mission, planner, config) == "COMPLETED", scheduler.failure_reason

        kb = await world.snapshot()
        assert task.evaluate_goal(mission, kb)[:2] == (True, 1.0)
        assert kb.targets["found"].confirmed
        progress = kb.partial_progress["search_area"]
        assert progress.completed_steps == progress.total_steps == 4
        assert kb.area_coverage_ratio["search_area"] == 1
        assert kb.area_last_visited_ts["search_area"] > 0
        assert clock.time_scale() == scale

        first_drone_requests = wire["uav_1"]
        cancel_indexes = [
            index for index, (path, _, reply) in enumerate(first_drone_requests)
            if path.endswith("/cancel") and reply == {"cancelled": True, "drone_status": "HOVERING"}
        ]
        assert len(cancel_indexes) == 1
        cancel_index = cancel_indexes[0]
        assert first_drone_requests[cancel_index][1]["cmd_id"] == first_drone_requests[cancel_index - 1][1]["cmd_id"]
        gotos = [
            (command["params"]["x"], command["params"]["y"]) for path, command, _ in first_drone_requests
            if path.endswith("/execute") and command["skill_name"] == "GOTO"
        ]
        assert gotos == [(0, 0.5), (4, 0.5), (2, 0.5), (4, 0.5), (4, 1.5), (0, 1.5)]
        assert [command["skill_name"] for _, command, _ in wire["uav_2"]] == ["TAKEOFF", "GOTO", "HOVER", "RTL"]

        folder = recorder.directory
        assert folder is not None and folder.parent == tmp_path / "experiments"
        assert json.loads((folder / "config_snapshot.json").read_text())["config"]["mission"]["mission_id"] == mission.mission_id
        events = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
        assert sum(event["event_type"] == "TARGET_DETECTED" for event in events) == 1
        with (folder / "trajectories.csv").open(newline="") as file:
            rows = list(csv.DictReader(file))
        assert {row["drone_id"] for row in rows} == set(drones)
        assert max(float(row["z"]) for row in rows) == pytest.approx(1.0)


class WireTestConfig(BaseModel):
    pass


class WireTestPlanner(PlannerPlugin):
    def __init__(self, first: PlanNode, next_node: PlanNode | None = None) -> None:
        self.nodes = {node.node_id: node for node in (first, next_node) if node is not None}
        self.events: list[SystemEvent] = []

    def get_config_model(self) -> type[BaseModel]:
        return WireTestConfig

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        return PlanGraph(plan_id="wire-test", nodes=self.nodes)

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> None:
        self.events.append(event)
        return None


def single_drone_mission(frame: FrameConfig) -> MissionIR:
    return MissionIR(
        mission_id="wire-test", task_plugin_id="search_and_inspect",
        frame=frame, items=[], assigned_drone_ids=["uav_1"],
    )


@pytest.mark.asyncio
async def test_lost_ws_terminal_is_reconciled_on_reconnect(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    async with simulator(1.0, tmp_path) as (url, _), AsyncExitStack() as stack:
        clock = SimClock(extrapolate=True)
        world = WorldStore(clock)
        registry = registry_for(clock)
        frame = FrameConfig()
        adapter = await connect_drone(stack, registry, url, "uav_1", clock, world, frame)
        original_connect = adapter._read_telemetry.__globals__["connect_ws"]
        released = asyncio.Event()
        disconnected = asyncio.Event()
        sockets = []

        @asynccontextmanager
        async def controlled_socket(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            if sockets:
                disconnected.set()
                await released.wait()
            async with original_connect(*args, **kwargs) as connection:
                sockets.append(connection)
                yield connection

        await adapter.disconnect()
        monkeypatch.setitem(adapter._read_telemetry.__globals__, "connect_ws", controlled_socket)
        options = adapter.get_config_model()(base_url=url, reconcile_interval_sec=2.5)
        await adapter.connect(options, frame)

        started: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        checks = []

        async def capture(response: httpx.Response) -> None:
            request = response.request
            if request.url.path.endswith("/skill/execute"):
                body = json.loads(request.content)
                if body["skill_name"] == "HOVER":
                    started.set_result(body["cmd_id"])
            elif "/skills/" in request.url.path:
                checks.append(json.loads(await response.aread()))

        adapter._http.event_hooks["response"].append(capture)
        first = PlanNode(
            node_id="wait", drone_id="uav_1", skill_name="HOVER", skill_params={"duration": 0.45}
        )
        next_node = PlanNode(node_id="land", drone_id="uav_1", skill_name="LAND", depends_on=["wait"])
        scheduler = PlanScheduler(
            clock, world, EventBus(clock), Validator(registry), {"uav_1": adapter},
            recorder=ExperimentRecorder(clock, tmp_path),
        )
        async with asyncio.timeout(5), asyncio.TaskGroup() as group:
            run = group.create_task(scheduler.run(
                single_drone_mission(frame), WireTestPlanner(first, next_node), WireTestConfig()
            ))
            cmd_id = await started
            await sockets[0].close()
            await disconnected.wait()
            await asyncio.sleep(0.8)
            async with httpx.AsyncClient(base_url=url, trust_env=False) as client:
                terminal = await client.get(f"/drones/uav_1/skills/{cmd_id}")
                assert json.loads(terminal.content)["status"] == "SUCCEEDED"
            assert not run.done() and not checks
            released.set()
            assert await run == "COMPLETED"
        assert len(sockets) == 2
        assert any(record["cmd_id"] == cmd_id and record["status"] == "SUCCEEDED" for record in checks)
        assert scheduler.active_graph.nodes["land"].status == "SUCCEEDED"


@pytest.mark.asyncio
async def test_killed_simulator_triggers_offline_replan(tmp_path: Path) -> None:
    async with simulator(5.0, tmp_path) as (url, process), AsyncExitStack() as stack:
        clock = SimClock(5.0, extrapolate=True)
        world = WorldStore(clock)
        bus = EventBus(clock)
        registry = registry_for(clock)
        frame = FrameConfig()
        adapter = await connect_drone(stack, registry, url, "uav_1", clock, world, frame)
        started = asyncio.Event()

        async def capture(response: httpx.Response) -> None:
            if response.request.url.path.endswith("/skill/execute"):
                started.set()

        adapter._http.event_hooks["response"].append(capture)
        scheduler = PlanScheduler(
            clock, world, bus, Validator(registry), {"uav_1": adapter},
            recorder=ExperimentRecorder(clock, tmp_path), tick_interval=0.05,
        )
        planner = WireTestPlanner(PlanNode(node_id="wait", drone_id="uav_1", skill_name="HOVER"))
        with bus.subscribe() as events:
            async with asyncio.timeout(4), asyncio.TaskGroup() as group:
                run = group.create_task(scheduler.run(single_drone_mission(frame), planner, WireTestConfig()))
                await started.wait()
                # 留出一个心跳轮询周期，使实测强杀到离线的间隔落在 3 秒内。
                while clock.now() - (await world.snapshot()).drones["uav_1"].last_heartbeat_ts < 0.2:
                    await clock.sleep(0.05)
                killed_at = clock.now()
                process.kill()
                await asyncio.to_thread(process.wait, 2)
                event = await events.get()
                assert await run == "ABORTED"
        assert event.event_type == "DRONE_OFFLINE"
        state = (await world.snapshot()).drones["uav_1"]
        assert 0 < event.timestamp - killed_at <= HEARTBEAT_TIMEOUT
        assert HEARTBEAT_TIMEOUT < event.timestamp - state.last_heartbeat_ts <= HEARTBEAT_TIMEOUT + 0.2
        assert state.status == "OFFLINE"
        assert any(seen.event_type == "DRONE_OFFLINE" for seen in planner.events)

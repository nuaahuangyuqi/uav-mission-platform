import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager, suppress
from dataclasses import dataclass
from math import hypot
from pathlib import Path
from typing import Any, Literal

import httpx
import pytest
import pytest_asyncio
from pydantic import BaseModel

from test_e2e_decoupled_sim import ROOT, simulator
from ump.core.clock import ClockProvider, SimClock
from ump.core.event_bus import EventBus
from ump.core.models import FrameConfig, GraphPatch, MissionIR, PlanGraph, PlanNode, SystemEvent, WorldKB
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginRegistry
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS, DronePlugin, PlannerPlugin, ProgressCallback

pytestmark = pytest.mark.asyncio
Record = dict[str, Any]
TIMEOUT = 6.0


@dataclass
class Resources:
    identity: tuple[object, ...]
    closed: Callable[[], bool]


@dataclass
class ComplianceTarget:
    adapter: DronePlugin
    config: BaseModel
    frame: FrameConfig
    clock: ClockProvider
    world: WorldStore
    resources: Callable[[], Resources]
    wire_state: Callable[[], Awaitable[Record]]
    command_record: Callable[[str], Awaitable[Record]]
    telemetry_outage: Callable[[], AbstractAsyncContextManager[None]]
    responses: list[tuple[str, str, Record]]


@pytest_asyncio.fixture
async def target(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> AsyncIterator[ComplianceTarget]:
    async with simulator(5.0, tmp_path) as (url, _):
        clock = SimClock(5.0, extrapolate=True)
        world = WorldStore(clock)
        registry = PluginRegistry()
        registry.scan(ROOT / "plugins")
        adapter = type(registry.get("sim_drone_adapter").plugin)(clock=clock, world_store=world)
        config = adapter.get_config_model()(base_url=url, reconcile_interval_sec=6.0)
        frame = FrameConfig()
        sockets = []
        responses: list[tuple[str, str, Record]] = []
        reconnect_allowed = asyncio.Event()
        reconnect_allowed.set()
        reconnect_waiting = asyncio.Event()
        namespace = adapter._read_telemetry.__globals__
        original_connect = namespace["connect_ws"]

        @asynccontextmanager
        async def watch_socket(*args: Any, **kwargs: Any) -> AsyncIterator[Any]:
            if not reconnect_allowed.is_set():
                reconnect_waiting.set()
                await reconnect_allowed.wait()
            async with original_connect(*args, **kwargs) as socket:
                sockets.append(socket)
                yield socket

        monkeypatch.setitem(namespace, "connect_ws", watch_socket)

        async def capture(response: httpx.Response) -> None:
            if response.is_success:
                responses.append((response.request.method, response.request.url.path, json.loads(await response.aread())))

        def resources() -> Resources:
            reader, client, socket = adapter._reader, adapter._http, sockets[-1]
            assert reader is not None and client is not None
            return Resources((reader, client, socket), lambda: (
                reader.done() and client.is_closed and socket.close_code is not None
                and adapter._reader is None and adapter._http is None and not adapter._signals
            ))

        @asynccontextmanager
        async def telemetry_outage() -> AsyncIterator[None]:
            reconnect_waiting.clear()
            reconnect_allowed.clear()
            try:
                await sockets[-1].close()
                await asyncio.wait_for(reconnect_waiting.wait(), TIMEOUT)
                yield
            finally:
                reconnect_allowed.set()

        async with httpx.AsyncClient(base_url=url, trust_env=False, timeout=2) as probe:
            async def read(path: str) -> Any:
                reply = await probe.get(path)
                reply.raise_for_status()
                return json.loads(reply.content)

            async def wire_state() -> Record:
                return next(state for state in await read("/drones") if state["drone_id"] == adapter.drone_id)

            async def command_record(cmd_id: str) -> Record:
                return await read(f"/drones/{adapter.drone_id}/skills/{cmd_id}")

            await adapter.connect(config, frame)
            adapter._http.event_hooks["response"].append(capture)
            try:
                yield ComplianceTarget(
                    adapter, config, frame, clock, world, resources, wire_state, command_record,
                    telemetry_outage, responses,
                )
            finally:
                await adapter.disconnect()


async def ignore_progress(progress: float) -> None:
    return None


async def execute(
    target: ComplianceTarget, cmd_id: str, name: str, params: Record,
    progress: ProgressCallback = ignore_progress,
) -> Record:
    return await asyncio.wait_for(target.adapter.execute_skill(cmd_id, name, params, progress), TIMEOUT)


async def takeoff(target: ComplianceTarget) -> None:
    result = await execute(target, "initial-takeoff", "TAKEOFF", {"altitude": 2})
    assert result["status"] == "SUCCEEDED"


async def cancel_task(task: asyncio.Task[Any]) -> None:
    if not task.done():
        task.cancel()
    with suppress(asyncio.CancelledError):
        await task


async def wait_until(predicate: Callable[[], bool]) -> None:
    async with asyncio.timeout(TIMEOUT):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_l0_capabilities(target: ComplianceTarget) -> None:
    skills, payloads = target.adapter.get_capabilities()
    assert set(L0_REQUIRED_SKILLS) <= set(skills)
    assert isinstance(payloads, list)


async def test_connection_is_idempotent_and_releases_resources(target: ComplianceTarget) -> None:
    resources = target.resources()
    await target.adapter.connect(target.config, target.frame)
    assert target.resources().identity == resources.identity
    drone_id = target.adapter.get_latest_state().drone_id
    assert drone_id == target.adapter.drone_id
    await target.adapter.disconnect()
    await target.adapter.disconnect()
    assert resources.closed(), "遥测任务、WebSocket、HTTP 客户端或指令等待队列仍未释放"


async def test_takeoff_at_existing_altitude_returns_immediately(target: ComplianceTarget) -> None:
    await takeoff(target)
    before = target.adapter.get_latest_state().pose.z
    assert before > 0 and before >= 2 - 0.3
    result = await execute(target, "repeat-takeoff", "TAKEOFF", {"altitude": 2})
    started = next(record for method, path, record in target.responses if (
        method == "POST" and path.endswith("/skill/execute") and record["cmd_id"] == "repeat-takeoff"
    ))
    assert started["status"] == result["status"] == "SUCCEEDED"
    assert target.adapter.get_latest_state().pose.z == pytest.approx(before)
    assert (await target.wire_state())["pose"]["z"] == pytest.approx(before)


async def test_duplicate_cmd_id_reuses_terminal_without_moving(target: ComplianceTarget) -> None:
    await takeoff(target)
    params = {"x": 2, "y": 0, "z": 2, "speed": 2}
    command = await execute(target, "cached-goto", "GOTO", params)
    moved = await execute(target, "leave-cached-pose", "GOTO", params | {"x": 4})
    assert command["status"] == moved["status"] == "SUCCEEDED"
    before = await target.wire_state()
    duplicate = await execute(target, "cached-goto", "GOTO", params)
    assert duplicate == command
    after = await target.wire_state()
    assert after["pose"] == before["pose"] and after["active_cmd_id"] is None
    assert after["pose"]["x"] == pytest.approx(4)


async def test_goto_reports_live_progress_and_reaches_target(target: ComplianceTarget) -> None:
    await takeoff(target)
    updates = []

    async def progress(value: float) -> None:
        updates.append(value)

    result = await execute(target, "goto", "GOTO", {"x": 4, "y": 2, "z": 2.5, "speed": 2}, progress)
    assert result["status"] == "SUCCEEDED"
    assert any(0 < value < 1 for value in updates) and updates[-1] == 1
    assert all(0 <= value <= 1 for value in updates) and updates == sorted(updates)
    pose = target.adapter.get_latest_state().pose
    assert hypot(pose.x - 4, pose.y - 2) < 0.5
    assert abs(pose.z - 2.5) < 0.3


async def test_cancel_returns_after_braking_within_500_ms(target: ComplianceTarget) -> None:
    await takeoff(target)
    cmd_id = "cancel-goto"
    move = asyncio.create_task(execute(target, cmd_id, "GOTO", {"x": 12, "y": 0, "z": 2, "speed": 2}))
    try:
        await wait_until(lambda: target.adapter.get_latest_state().active_cmd_id == cmd_id)
        assert target.adapter.get_latest_state().status == "EXECUTING"
        loop = asyncio.get_running_loop()
        started = loop.time()
        confirmed = await target.adapter.cancel_skill(cmd_id)
        elapsed = loop.time() - started
        local = target.adapter.get_latest_state()
        assert confirmed and elapsed < 0.5, f"刹停确认耗时 {elapsed * 1000:.1f} ms"
        assert local.status in {"HOVERING", "IDLE"} and local.active_cmd_id is None
        state = await target.wire_state()
        assert state["status"] in {"HOVERING", "IDLE"} and state["active_cmd_id"] is None
        assert (await move)["status"] == "PREEMPTED"
        assert (await target.wire_state())["pose"] == state["pose"]
    finally:
        await cancel_task(move)


async def test_lost_telemetry_recovers_terminal_with_command_get(target: ComplianceTarget) -> None:
    await takeoff(target)
    cmd_id = "lost-terminal"
    command_path = f"/drones/{target.adapter.drone_id}/skills/{cmd_id}"
    action = asyncio.create_task(execute(target, cmd_id, "HOVER", {"duration": 2.5}))
    try:
        await wait_until(lambda: target.adapter.get_latest_state().active_cmd_id == cmd_id)
        async with target.telemetry_outage():
            assert (await target.command_record(cmd_id))["status"] == "RUNNING"
            async with asyncio.timeout(TIMEOUT):
                while (await target.command_record(cmd_id))["status"] == "RUNNING":
                    await asyncio.sleep(0.03)
            assert (await target.command_record(cmd_id))["status"] == "SUCCEEDED"
            assert not action.done(), "终态已在断流期间被消费"
        result = await action
        assert result["status"] == "SUCCEEDED" and result["cmd_id"] == cmd_id
        assert any(method == "GET" and path == command_path and record["status"] == "SUCCEEDED"
                   for method, path, record in target.responses)
    finally:
        await cancel_task(action)


class FlightOptions(BaseModel):
    pass


class TakeoffThenGoto(PlannerPlugin):
    def __init__(self, drone_id: str, node_id: str, x: float) -> None:
        self.takeoff = PlanNode(
            node_id="takeoff", drone_id=drone_id, skill_name="TAKEOFF", skill_params={"altitude": 2},
        )
        self.goto = PlanNode(
            node_id=node_id, drone_id=drone_id, skill_name="GOTO",
            skill_params={"x": x, "y": 0, "z": 2, "speed": 2}, depends_on=[self.takeoff.node_id],
        )

    def get_config_model(self) -> type[BaseModel]:
        return FlightOptions

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        return PlanGraph(plan_id=self.goto.node_id, nodes={
            self.takeoff.node_id: self.takeoff, self.goto.node_id: self.goto,
        })

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        return None


async def test_emergency_hover_discards_stale_receipt_during_next_run(
    target: ComplianceTarget, tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    drone_id = target.adapter.drone_id
    old_cmd, new_cmd = "old_000002", "new_000002"
    replay = asyncio.Event()
    delayed = asyncio.Event()
    original_execute = target.adapter.execute_skill
    old_receipt: Record = {}

    async def delay_old_receipt(
        cmd_id: str, skill: str, params: Record, progress: ProgressCallback,
    ) -> Record:
        if cmd_id != old_cmd:
            return await original_execute(cmd_id, skill, params, progress)
        try:
            return await original_execute(cmd_id, skill, params, progress)
        except asyncio.CancelledError:
            # 模拟取消后迟到的回调和终态。终态仍从真实仿真器缓存取回。
            delayed.set()
            await replay.wait()
            await progress(1.0)
            old_receipt.update(await original_execute(cmd_id, skill, params, ignore_progress))
            return old_receipt

    stopped = asyncio.Event()
    original_stop = target.adapter.emergency_stop

    async def observe_stop(mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        assert mode == "HOVER"
        await original_stop(mode)
        state = await target.wire_state()
        assert state["status"] == "HOVERING" and state["active_cmd_id"] is None
        stopped.set()

    frame = target.frame.model_copy(update={"geofence_polygon": [(-1, -1), (20, -1), (20, 1), (-1, 1)]})
    mission = MissionIR(
        mission_id="compliance", task_plugin_id="compliance", frame=frame, items=[], assigned_drone_ids=[drone_id],
    )

    bus = EventBus(target.clock)

    def scheduler() -> PlanScheduler:
        return PlanScheduler(
            target.clock, target.world, bus, Validator(PluginRegistry()), {drone_id: target.adapter},
            recorder=ExperimentRecorder(target.clock, tmp_path / "experiments"),
        )

    monkeypatch.setattr(target.adapter, "execute_skill", delay_old_receipt)
    monkeypatch.setattr(target.adapter, "emergency_stop", observe_stop)
    old = scheduler()
    old_run = asyncio.create_task(old.run(mission, TakeoffThenGoto(drone_id, "old-goto", 15), FlightOptions(), run_id="old"))
    followup = None
    try:
        async with asyncio.timeout(TIMEOUT):
            await wait_until(lambda: target.adapter.get_latest_state().active_cmd_id == old_cmd)
            assert target.adapter.get_latest_state().status == "EXECUTING"
            await old.stop("HOVER")
            await delayed.wait()
            # 急停完成时断言真实状态，旧指令协程仍故意挂起。
            await stopped.wait()
            await wait_until(lambda: target.adapter.get_latest_state().status == "HOVERING")
            assert (await target.command_record(old_cmd))["status"] == "PREEMPTED"
            assert old.active_graph.nodes["old-goto"].status == "PREEMPTED"
            assert not await target.world.is_active_command(drone_id, old_cmd)

            # 旧任务中止后直接接管悬停飞机，在新指令运行时释放旧回执。
            next_move_started = asyncio.Event()

            async def new_progress(progress: float) -> None:
                next_move_started.set()

            followup = asyncio.create_task(execute(
                target, new_cmd, "GOTO", {"x": 9, "y": 0, "z": 2, "speed": 2}, new_progress,
            ))
            await target.world.set_command(drone_id, "new-goto", new_cmd)
            await next_move_started.wait()
            assert not followup.done() and target.adapter.get_latest_state().active_cmd_id == new_cmd
            replay.set()
            assert await old_run == "ABORTED"
            assert old_receipt["cmd_id"] == old_cmd and old_receipt["status"] == "PREEMPTED"
            old_node = old.active_graph.nodes["old-goto"]
            assert old_node.status == "PREEMPTED" and old_node.progress < 1
            current = (await target.world.snapshot()).drones[drone_id]
            assert (current.active_node_id, current.active_cmd_id) == ("new-goto", new_cmd)
            assert target.adapter.get_latest_state().active_cmd_id == new_cmd
            assert (await followup)["status"] == "SUCCEEDED"
            assert (await target.wire_state())["pose"]["x"] == pytest.approx(9)
    finally:
        replay.set()
        if followup is not None:
            await cancel_task(followup)
        await cancel_task(old_run)

import asyncio
import csv
import json
from collections.abc import Callable
from pathlib import Path
from threading import Event
from typing import Any, Literal

import pytest
from pydantic import BaseModel

import ump.core.scheduler as scheduler_module
from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import (
    DroneState, FrameConfig, GraphPatch, KBDelta, MissionIR, PartialProgress,
    PlanGraph, PlanNode, PointENU, SystemEvent, WorldKB,
)
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginManifest, PluginRegistry
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS, DronePlugin, PlannerPlugin, ProgressCallback, SkillPlugin


class Config(BaseModel):
    pass


class FakeDrone(DronePlugin):
    def __init__(self, drone_id: str, *, airborne: bool = False) -> None:
        self.drone_id = drone_id
        self.state = DroneState(
            drone_id=drone_id, adapter_type="fake", status="IDLE",
            pose=PointENU(x=0, y=0, z=1 if airborne else 0),
            battery_pct=95, capabilities=list(L0_REQUIRED_SKILLS), last_heartbeat_ts=0,
        )
        self.calls: asyncio.Queue[tuple[str, str, dict[str, Any]]] = asyncio.Queue()
        self.replies: dict[str, asyncio.Future[dict[str, Any]]] = {}
        self.callbacks: dict[str, ProgressCallback] = {}
        self.cancel_entered = asyncio.Event()
        self.allow_cancel = asyncio.Event()
        self.stops: list[str] = []

    def get_config_model(self) -> type[BaseModel]:
        return Config

    async def connect(self, config: BaseModel, frame: FrameConfig) -> None:
        return None

    async def disconnect(self) -> None:
        return None

    def get_capabilities(self) -> tuple[list[str], list[str]]:
        return self.state.capabilities, self.state.payloads

    def get_latest_state(self) -> DroneState:
        return self.state

    async def execute_skill(
        self, cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
    ) -> dict[str, Any]:
        self.replies[cmd_id] = asyncio.get_running_loop().create_future()
        self.callbacks[cmd_id] = progress_cb
        self.calls.put_nowait((cmd_id, skill_name, params))
        return await self.replies[cmd_id]

    async def cancel_skill(self, cmd_id: str, timeout_sec: float = 3.0) -> bool:
        self.cancel_entered.set()
        await self.callbacks[cmd_id](0.9)
        await self.allow_cancel.wait()
        self.finish(cmd_id, "PREEMPTED")
        return True

    async def emergency_stop(self, mode: Literal["HOVER", "RTL"] = "HOVER") -> None:
        self.stops.append(mode)

    def finish(self, cmd_id: str, status: str = "SUCCEEDED") -> None:
        self.replies[cmd_id].set_result({"status": status})


class FakePlanner(PlannerPlugin):
    def __init__(
        self, graph: PlanGraph, revise: Callable[[PlanGraph], GraphPatch | None] | None = None,
    ) -> None:
        self.graph = graph
        self.revise = revise
        self.events: list[SystemEvent] = []

    def get_config_model(self) -> type[BaseModel]:
        return Config

    def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
        return self.graph

    def replan(
        self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
    ) -> GraphPatch | None:
        self.events.append(event)
        return self.revise(active_graph) if self.revise is not None else None


class ScanSkill(SkillPlugin):
    skill_name = "SCAN"

    def __init__(self) -> None:
        self.saved: list[int] = []

    def get_param_model(self) -> type[BaseModel]:
        return Config

    def compile_fallback(
        self, params: dict[str, Any], drone_state: DroneState, resume_from: PartialProgress | None = None,
    ) -> list[dict[str, Any]]:
        steps = [
            {"skill_name": "GOTO", "params": {"x": x, "y": 1, "z": 2}}
            for x in params.get("xs", [1, 2, 3])
        ]
        return steps[resume_from.completed_steps if resume_from is not None else 0:]

    def build_progress_delta(
        self, item_id: str | None, completed_steps: int, total_steps: int,
        completed_sub_cmds: list[dict[str, Any]],
    ) -> KBDelta:
        assert item_id is not None
        self.saved.append(completed_steps)
        return KBDelta(upsert_partial_progress={item_id: PartialProgress(
            item_id=item_id, completed_steps=completed_steps, total_steps=total_steps,
            completed_waypoints=[PointENU.model_validate(step["params"]) for step in completed_sub_cmds],
        )})


def setup(
    root: Path, *drones: FakeDrone, registry: PluginRegistry | None = None,
) -> tuple[PlanScheduler, MissionIR, SimClock]:
    clock = SimClock(scale=5)
    scheduler = PlanScheduler(
        clock, WorldStore(clock), EventBus(clock), Validator(registry or PluginRegistry()),
        {drone.drone_id: drone for drone in drones}, recorder=ExperimentRecorder(clock, root),
    )
    mission = MissionIR(
        mission_id="mission", task_plugin_id="task", assigned_drone_ids=[drone.drone_id for drone in drones],
        frame=FrameConfig(geofence_polygon=[(0, 0), (10, 0), (10, 10), (0, 10)]), items=[],
    )
    return scheduler, mission, clock


def node(node_id: str, drone_id: str = "a", depends_on: tuple[str, ...] = ()) -> PlanNode:
    return PlanNode(node_id=node_id, drone_id=drone_id, skill_name="HOVER", depends_on=list(depends_on))


def graph(*nodes: PlanNode) -> PlanGraph:
    return PlanGraph(plan_id="p", nodes={node.node_id: node for node in nodes})


async def trigger(scheduler: PlanScheduler, clock: SimClock) -> None:
    await scheduler.event_bus.publish(SystemEvent(
        event_id="inject", event_type="OPERATOR_INJECT", source="test",
        timestamp=clock.now(), trigger_replan=True,
    ))


@pytest.mark.asyncio
async def test_stale_patch_recomputes_while_other_drone_advances(tmp_path: Path) -> None:
    a, b = FakeDrone("a"), FakeDrone("b")
    scheduler, mission, clock = setup(tmp_path, a, b)
    solving = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    versions = []

    def replan(active: PlanGraph) -> GraphPatch:
        versions.append(active.version)
        if len(versions) == 1:
            loop.call_soon_threadsafe(solving.set)
            assert release.wait(1)
            return GraphPatch(base_version=active.version, upsert_nodes=[node("stale", "b", ("b",))])
        return GraphPatch(base_version=active.version, upsert_nodes=[node("fresh", "b", ("b",))])

    planner = FakePlanner(graph(node("a"), node("b", "b")), replan)
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="stale"))
        a_cmd, _, _ = await a.calls.get()
        b_cmd, _, _ = await b.calls.get()
        with scheduler.event_bus.subscribe() as events:
            await trigger(scheduler, clock)
            await solving.wait()
            assert scheduler.state == "REPLANNING"
            b.finish(b_cmd)
            while (await events.get()).event_type != "NODE_SUCCEEDED":
                pass
            release.set()
        fresh_cmd, _, _ = await b.calls.get()
        assert len(versions) == 2 and versions[1] > versions[0]
        assert "stale" not in scheduler.active_graph.nodes
        b.finish(fresh_cmd)
        a.finish(a_cmd)
        assert await run == "COMPLETED"


@pytest.mark.asyncio
@pytest.mark.parametrize("touches_scan", [False, True])
async def test_microstep_only_invalidates_patches_that_touch_its_work(
    tmp_path: Path, touches_scan: bool,
) -> None:
    a, b = FakeDrone("a"), FakeDrone("b")
    registry = PluginRegistry()
    registry.register(PluginManifest(id="scan", category="skill"), ScanSkill())
    scheduler, mission, clock = setup(tmp_path, a, b, registry=registry)
    scan = PlanNode(node_id="scan", drone_id="a", skill_name="SCAN", item_id="area")
    solving = asyncio.Event()
    release = Event()
    loop = asyncio.get_running_loop()
    attempts = 0

    def replan(active: PlanGraph) -> GraphPatch:
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            loop.call_soon_threadsafe(solving.set)
            assert release.wait(1)
        next_nodes = [node("new-work", "b")]
        if touches_scan:
            next_nodes.append(node("after-scan", "a", ("scan",)))
        return GraphPatch(base_version=active.version, upsert_nodes=next_nodes)

    planner = FakePlanner(graph(scan), replan)
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="scan-patch"))
        first, _, _ = await a.calls.get()
        await trigger(scheduler, clock)
        await solving.wait()
        revision = scheduler.graph_stream_revision
        a.finish(first)
        second, _, _ = await a.calls.get()
        assert scheduler.graph_version == revision[0]
        assert scheduler.graph_stream_revision != revision
        release.set()

        assigned, _, _ = await b.calls.get()
        assert attempts == (2 if touches_scan else 1)
        b.finish(assigned)
        a.finish(second)
        third, _, _ = await a.calls.get()
        a.finish(third)
        if touches_scan:
            final, _, _ = await a.calls.get()
            a.finish(final)
        assert await run == "COMPLETED"


@pytest.mark.asyncio
async def test_repeated_stale_patch_publishes_rejection_and_keeps_plan(tmp_path: Path) -> None:
    a = FakeDrone("a")
    scheduler, mission, clock = setup(tmp_path, a)
    planner = FakePlanner(graph(node("original")), lambda _: GraphPatch(base_version=0))
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="stale-rejected"))
        original, _, _ = await a.calls.get()
        with scheduler.event_bus.subscribe() as events:
            await trigger(scheduler, clock)
            while (event := await events.get()).event_type != "PATCH_REJECTED":
                pass
        assert event.payload["event_id"] == "inject"
        assert len(planner.events) == 3
        a.finish(original)
        assert await run == "COMPLETED"


@pytest.mark.asyncio
async def test_failure_skips_barrier_descendants_and_records(tmp_path: Path) -> None:
    a, b = FakeDrone("a"), FakeDrone("b")
    scheduler, mission, clock = setup(tmp_path, a, b)
    barrier = PlanNode(node_id="barrier", node_type="SYNC_BARRIER", depends_on=["up", "other"])
    planner = FakePlanner(graph(node("down", "b", ("barrier",)), barrier, node("up"), node("other", "b")))
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="cascade"))
        bad, _, _ = await a.calls.get()
        good, _, _ = await b.calls.get()
        a.finish(bad, "FAILED")
        b.finish(good)
        assert await run == "ABORTED"
    assert scheduler.failure_reason == "a 的 HOVER 失败：FAILED"
    nodes = scheduler.active_graph.nodes
    assert [nodes[name].status for name in ("up", "barrier", "down", "other")] == [
        "FAILED", "SKIPPED", "SKIPPED", "SUCCEEDED",
    ]
    assert len(planner.events) == 1
    assert planner.events[0].event_type == "NODE_FAILED" and planner.events[0].trigger_replan
    folder = scheduler.recorder.directory
    assert json.loads((folder / "config_snapshot.json").read_text())["run_id"] == "cascade"
    records = [json.loads(line) for line in (folder / "events.jsonl").read_text().splitlines()]
    assert any(event["event_type"] == "NODE_FAILED" and event["timestamp"] == clock.now() for event in records)
    with (folder / "trajectories.csv").open(newline="") as file:
        assert {row["drone_id"] for row in csv.DictReader(file)} == {"a", "b"}


@pytest.mark.asyncio
async def test_preemption_saves_progress_and_resumes_after_braking(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    registry = PluginRegistry()
    skill = ScanSkill()
    registry.register(PluginManifest(id="scan", category="skill"), skill)
    scheduler, mission, clock = setup(tmp_path, drone, registry=registry)
    scan = PlanNode(node_id="scan", drone_id="a", skill_name="SCAN", item_id="area")
    resume = scan.model_copy(update={"node_id": "resume"})
    planner = FakePlanner(
        graph(scan, node("forgotten", depends_on=("scan",))),
        lambda active: GraphPatch(base_version=active.version, cancel_drone_ids=["a"], upsert_nodes=[resume]),
    )
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="resume"))
        first, _, params = await drone.calls.get()
        assert params["x"] == 1
        drone.finish(first)
        old, _, params = await drone.calls.get()
        assert params["x"] == 2
        await trigger(scheduler, clock)
        await drone.cancel_entered.wait()
        assert drone.calls.empty()
        drone.allow_cancel.set()
        new, _, params = await drone.calls.get()
        assert params["x"] == 2
        snapshot = await scheduler.world_store.snapshot()
        assert snapshot.partial_progress["area"].completed_steps == 1
        assert snapshot.drones["a"].active_cmd_id == "resume_000003"
        assert scheduler.active_graph.nodes["scan"].status == "PREEMPTED"
        assert scheduler.active_graph.nodes["forgotten"].status == "SKIPPED"
        await drone.callbacks[old](float("nan"))
        assert scheduler.active_graph.nodes["resume"].progress == pytest.approx(1 / 3)
        drone.finish(new)
        last, _, params = await drone.calls.get()
        assert params["x"] == 3
        drone.finish(last)
        assert await run == "COMPLETED"
    assert skill.saved == [1, 1, 2, 3]
    assert len((await scheduler.world_store.snapshot()).partial_progress["area"].completed_waypoints) == 3


@pytest.mark.asyncio
async def test_patch_rejects_out_of_bounds_fallback_before_cancelling(tmp_path: Path) -> None:
    drone = FakeDrone("a", airborne=True)
    registry = PluginRegistry()
    registry.register(PluginManifest(id="scan", category="skill"), ScanSkill())
    scheduler, mission, clock = setup(tmp_path, drone, registry=registry)
    bad = PlanNode(node_id="bad", drone_id="a", skill_name="SCAN", skill_params={"xs": [12]})
    planner = FakePlanner(graph(node("a")), lambda active: GraphPatch(
        base_version=active.version, cancel_drone_ids=["a"], upsert_nodes=[bad],
    ))
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config()))
        await drone.calls.get()
        await trigger(scheduler, clock)
        assert await run == "ABORTED"
    assert not drone.cancel_entered.is_set()
    assert "bad" not in scheduler.active_graph.nodes
    assert [issue.code for issue in scheduler.last_validation.issues] == ["OUTSIDE_GEOFENCE"]
    assert drone.stops == ["HOVER"]


@pytest.mark.asyncio
async def test_heartbeat_offline_reaches_replanner(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    scheduler, mission, clock = setup(tmp_path, drone)
    planner = FakePlanner(graph(node("a")))
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config()))
        await drone.calls.get()
        clock.update(3.01, scale=5)
        assert await run == "ABORTED"
    assert (await scheduler.world_store.snapshot()).drones["a"].status == "OFFLINE"
    assert [event.event_type for event in planner.events] == ["DRONE_OFFLINE", "NODE_FAILED"]


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["exception", "timeout"])
async def test_algorithm_failure_hovers_airborne_drones(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str,
) -> None:
    a, b = FakeDrone("a", airborne=True), FakeDrone("b")
    scheduler, mission, _ = setup(tmp_path, a, b)
    started = Event()
    unblock = Event()

    class BrokenPlanner(FakePlanner):
        def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
            if failure == "exception":
                raise ValueError("broken planner")
            started.set()
            unblock.wait(1)
            return self.graph

    if failure == "timeout":
        monkeypatch.setattr(scheduler_module, "ALGORITHM_TIMEOUT", 0.02)
    try:
        async with asyncio.timeout(2):
            assert await scheduler.run(mission, BrokenPlanner(graph(node("a"))), Config()) == "ABORTED"
        if failure == "timeout":
            assert started.is_set()
    finally:
        unblock.set()
    assert a.stops == ["HOVER"]
    assert b.stops == []

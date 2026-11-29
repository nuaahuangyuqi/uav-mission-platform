import asyncio
import json
from pathlib import Path
from typing import Any

import pytest
from pydantic import BaseModel

from test_scheduler import Config, FakeDrone, FakePlanner, ScanSkill, graph, node
from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import (
    DiscoveredTarget, FrameConfig, GraphPatch, KBDelta, MissionIR, PartialProgress,
    PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB,
)
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginManifest, PluginRegistry
from ump.core.scheduler import PlanScheduler
from ump.core.validator import ValidationResult, Validator
from ump.core.world_store import WorldStore
from ump.interfaces import TaskPlugin


def point(x: float, y: float, z: float = 2) -> PointENU:
    return PointENU(x=x, y=y, z=z)


def item(item_id: str, x: float, y: float) -> SpatialTaskItem:
    return SpatialTaskItem(item_id=item_id, kind="point", geometry=[point(x, y)])


def codes(result: ValidationResult) -> set[str]:
    return {issue.code for issue in result.issues}


def setup(
    root: Path, drone: FakeDrone, *, registry: PluginRegistry | None = None, **options: Any,
) -> tuple[PlanScheduler, MissionIR, SimClock]:
    clock = SimClock(scale=5)
    scheduler = PlanScheduler(
        clock, WorldStore(clock), EventBus(clock), Validator(registry or PluginRegistry()),
        {drone.drone_id: drone}, recorder=ExperimentRecorder(clock, root), **options,
    )
    mission = MissionIR(
        mission_id="hardening", task_plugin_id="task", assigned_drone_ids=[drone.drone_id], items=[],
        frame=FrameConfig(geofence_polygon=[(0, 0), (10, 0), (10, 10), (0, 10)]),
    )
    return scheduler, mission, clock


def test_geometry_segments_and_single_drone_payload() -> None:
    registry = PluginRegistry()
    registry.register(PluginManifest(id="scan", category="skill"), ScanSkill())
    validator = Validator(registry)
    frame = FrameConfig(
        geofence_polygon=[(0, 0), (10, 0), (10, 10), (7, 10), (7, 4), (3, 4), (3, 10), (0, 10)],
        no_fly_zones=[[(1, 4), (2, 4), (2, 6), (1, 6)], [(0, 0), (1, 1)]],
    )
    a, b = FakeDrone("a").state, FakeDrone("b").state.model_copy(update={"payloads": ["camera"]})
    dynamic = [(4, 0.5), (5, 0.5), (5, 1.5), (4, 1.5)]
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones={"a": a, "b": b}, dynamic_nfz=[dynamic])
    mission = MissionIR(
        mission_id="geometry", task_plugin_id="task", frame=frame, assigned_drone_ids=["a", "b"],
        items=[
            item("static-boundary", 1, 5), item("dynamic-point", 4.5, 1),
            SpatialTaskItem(item_id="corridor", kind="corridor", geometry=[point(2.5, 8), point(8, 8)]),
            SpatialTaskItem(
                item_id="area", kind="area",
                geometry=[point(3.5, 0.2), point(6, 0.2), point(6, 2), point(3.5, 2)],
                required_payloads=["camera"],
            ),
        ],
    )
    issues = validator.validate_mission(mission, kb).issues
    assert {(i.code, i.location) for i in issues} == {
        ("INVALID_NO_FLY_ZONE", "frame.no_fly_zones[1]"),
        ("INSIDE_NO_FLY_ZONE", "static-boundary.geometry[0]"),
        ("INSIDE_NO_FLY_ZONE", "dynamic-point.geometry[0]"),
        ("OUTSIDE_GEOFENCE", "corridor"),
        ("INSIDE_NO_FLY_ZONE", "area"),
    }
    frame.no_fly_zones.pop()
    start = node("start").model_copy(update={"skill_name": "GOTO", "skill_params": point(2.5, 8).model_dump()})
    end = node("end", depends_on=("start",)).model_copy(update={
        "skill_name": "GOTO", "skill_params": point(8, 8).model_dump(), "item_id": "area",
    })
    scan = PlanNode(node_id="scan", drone_id="b", skill_name="SCAN", skill_params={"xs": [3, 6]})
    assert codes(validator.validate_graph(graph(end, scan, start), frame, kb, mission=mission)) == {
        "SEGMENT_OUTSIDE_GEOFENCE", "SEGMENT_IN_NO_FLY_ZONE", "DRONE_MISSING_PAYLOAD",
    }
    assert codes(validator.prepare_execution(scan, frame, kb)[0]) == {"SEGMENT_IN_NO_FLY_ZONE"}
    assert codes(validator.prepare_execution(scan, frame, kb.model_copy(update={
        "dynamic_nfz": [[(0, 0), (float("inf"), 1), (0, 2)]],
    }))[0]) == {"INVALID_NO_FLY_ZONE"}
    cross_drone = scan.model_copy(update={"depends_on": ["start"], "loop_target_node_id": "start", "skill_params": {}})
    assert codes(validator.validate_graph(graph(start, cross_drone), FrameConfig(), kb)) == {"INVALID_LOOP_TARGET"}


@pytest.mark.asyncio
@pytest.mark.parametrize("algorithm_raises", [False, True])
async def test_reject_policy_keeps_running_command(tmp_path: Path, algorithm_raises: bool) -> None:
    drone = FakeDrone("a", airborne=True)
    scheduler, mission, clock = setup(tmp_path, drone, replan_failure_policy="reject")

    def revise(active: PlanGraph) -> GraphPatch:
        if algorithm_raises:
            raise ValueError("bad algorithm")
        bad = node("bad").model_copy(update={"skill_name": "GOTO", "skill_params": {"x": 11, "y": 1, "z": 2}})
        return GraphPatch(base_version=active.version, cancel_drone_ids=["a"], upsert_nodes=[bad])

    with scheduler.event_bus.subscribe() as events:
        async with asyncio.timeout(2):
            run = asyncio.create_task(scheduler.run(mission, FakePlanner(graph(node("original")), revise), Config()))
            cmd, _, _ = await drone.calls.get()
            await scheduler.event_bus.publish(SystemEvent(
                event_id="bad-patch", event_type="OPERATOR_INJECT", source="test", timestamp=clock.now(), trigger_replan=True,
            ))
            warning = await events.get()
            if warning.event_type == "OPERATOR_INJECT":
                warning = await events.get()
            assert warning.event_type == "PATCH_REJECTED" and warning.severity == "WARN"
            assert warning.payload["event_id"] == "bad-patch"
            if algorithm_raises:
                assert "bad algorithm" in warning.payload["reason"]
            else:
                assert warning.payload["issues"][0]["code"] == "OUTSIDE_GEOFENCE"
            assert scheduler.active_graph.nodes["original"].status == "RUNNING"
            assert not drone.cancel_entered.is_set()
            drone.finish(cmd)
            assert await run == "COMPLETED"

    folder = scheduler.recorder.directory
    rows = [json.loads(line) for line in (folder / "plans.jsonl").read_text().splitlines()]
    assert [row["outcome"] for row in rows] == ["APPLIED", "FAILED" if algorithm_raises else "REJECTED"]
    assert rows[1]["event_id"] == "bad-patch"
    assert json.loads((folder / "metrics.json").read_text())["patch_rejected_count"] == 1
    assert drone.stops == []


class GoalTask(TaskPlugin):
    def get_config_model(self) -> type[BaseModel]:
        return Config

    def compile_mission(self, config: BaseModel, frame: FrameConfig, drone_ids: list[str]) -> MissionIR:
        return MissionIR(mission_id="goal", task_plugin_id="goal", frame=frame, assigned_drone_ids=drone_ids, items=[])

    def evaluate_goal(self, mission: MissionIR, kb: WorldKB) -> tuple[bool, float, dict[str, Any]]:
        achieved = "goal" in kb.completed_items
        return achieved, float(achieved), {"checked": True}


@pytest.mark.asyncio
@pytest.mark.parametrize("achieved", [False, True])
async def test_goal_checks_kb_and_final_state(tmp_path: Path, achieved: bool) -> None:
    drone = FakeDrone("a", airborne=True)
    scheduler, mission, _ = setup(tmp_path, drone, task_plugin=GoalTask())
    planner = FakePlanner(graph(node("first"), node("last", depends_on=("first",))))
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config()))
        first, _, _ = await drone.calls.get()
        if achieved:
            await scheduler.world_store.apply_delta(KBDelta(mark_items_completed=["goal"]))
        drone.finish(first)
        last, _, _ = await drone.calls.get()
        drone.finish(last)
        assert await run == ("COMPLETED" if achieved else "ABORTED")
    records = [json.loads(line) for line in (scheduler.recorder.directory / "events.jsonl").read_text().splitlines()]
    goal_events = [record["payload"] for record in records if record["event_type"] == "GOAL_ACHIEVED"]
    assert goal_events == ([{"progress": 1.0, "details": {"checked": True}}] if achieved else [])
    if not achieved:
        assert scheduler.failure_reason == "任务结束但未达成目标判据"
        assert drone.stops == ["HOVER"]


@pytest.mark.asyncio
async def test_loop_restarts_fallback_and_clears_progress(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    registry = PluginRegistry()
    registry.register(PluginManifest(id="scan", category="skill"), ScanSkill())
    scheduler, mission, _ = setup(tmp_path, drone, registry=registry, task_plugin=GoalTask())
    mission.is_continuous = True
    first = PlanNode(node_id="scan", drone_id="a", item_id="area", skill_name="SCAN", skill_params={"xs": [1]})
    barrier = PlanNode(node_id="barrier", node_type="SYNC_BARRIER", depends_on=["scan"])
    last = node("end", depends_on=("barrier",)).model_copy(update={"loop_target_node_id": "scan"})
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, FakePlanner(graph(last, barrier, first)), Config()))
        for _ in range(2):
            cmd, name, _ = await drone.calls.get()
            assert name == "GOTO"
            kb = await scheduler.world_store.snapshot()
            assert "area" not in kb.completed_items and "area" not in kb.partial_progress
            drone.finish(cmd)
            cmd, name, _ = await drone.calls.get()
            assert name == "HOVER"
            await scheduler.world_store.apply_delta(KBDelta(mark_items_completed=["area"]))
            assert (await scheduler.world_store.snapshot()).partial_progress["area"] == PartialProgress(
                item_id="area", completed_steps=1, total_steps=1, completed_waypoints=[point(1, 1)],
            )
            drone.finish(cmd)
        assert (await drone.calls.get())[1] == "GOTO"
        await scheduler.stop()
        assert await run == "ABORTED"
    assert drone.stops == ["HOVER"]


@pytest.mark.asyncio
async def test_new_item_upsert_and_replan(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    drone.state.payloads = ["camera"]
    scheduler, mission, clock = setup(tmp_path, drone)
    mission.items = [item("survey", 1, 1)]

    class Planner(FakePlanner):
        def replan(
            self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
        ) -> GraphPatch:
            self.events.append(event)
            assert [entry.item_id for entry in mission.items] == ["survey"]
            assert mission.items[0].geometry == [point(4, 4)]
            task = node("added", depends_on=("original",)).model_copy(update={
                "item_id": "survey", "skill_name": "GOTO", "skill_params": mission.items[0].geometry[0].model_dump(),
            })
            return GraphPatch(base_version=active_graph.version, upsert_nodes=[task])

    planner = Planner(graph(node("original")))
    with scheduler.event_bus.subscribe() as events:
        async with asyncio.timeout(2):
            run = asyncio.create_task(scheduler.run(mission, planner, Config()))
            first, _, _ = await drone.calls.get()
            await scheduler.world_store.update_telemetry(drone.state.model_copy(update={"status": "EXECUTING"}))
            for event_id, task in [
                ("invalid", item("blocked", 12, 4)),
                ("valid", item("survey", 4, 4).model_copy(update={
                    "required_payloads": ["camera"], "metadata": {"required_skills": ["GOTO"]},
                })),
            ]:
                await scheduler.event_bus.publish(SystemEvent(
                    event_id=event_id, event_type="NEW_TASK_ITEM", source="test", timestamp=clock.now(),
                    payload={"item": task.model_dump()}, dedup_key=task.item_id,
                ))
            while (event := await events.get()).event_type != "PATCH_REJECTED":
                pass
            assert event.payload["event_id"] == "invalid"
            drone.finish(first)
            added, name, params = await drone.calls.get()
            assert name == "GOTO" and params["x"] == 4
            drone.finish(added)
            assert await run == "COMPLETED"
    assert all(event.event_id == "valid" and event.trigger_replan for event in planner.events)
    assert planner.events and mission.items[0].geometry == [point(1, 1)]


@pytest.mark.asyncio
async def test_remove_keeps_preempted_node_in_headless_run(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    scheduler, mission, clock = setup(tmp_path, drone)
    planner = FakePlanner(graph(node("old"), node("child", depends_on=("old",))), lambda active: GraphPatch(
        base_version=active.version, cancel_drone_ids=["a"], remove_node_ids=["old"], upsert_nodes=[node("next")],
    ))
    drone.allow_cancel.set()
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config()))
        await drone.calls.get()
        await scheduler.event_bus.publish(SystemEvent(
            event_id="replace", event_type="OPERATOR_INJECT", source="test", timestamp=clock.now(), trigger_replan=True,
        ))
        cmd, _, _ = await drone.calls.get()
        drone.finish(cmd)
        assert await run == "COMPLETED"
    assert scheduler.active_graph.nodes["old"].status == "PREEMPTED"
    assert scheduler.active_graph.nodes["child"].status == "SKIPPED"


@pytest.mark.asyncio
async def test_event_dedup_and_metrics(tmp_path: Path) -> None:
    clock = SimClock(scale=5)
    bus = EventBus(clock)
    recorder = ExperimentRecorder(clock, tmp_path)
    folder = recorder.start("metrics", {})
    a, b = FakeDrone("a").state, FakeDrone("b").state
    a.pose, b.pose = point(0, 0, 1), point(4, 0, 1)
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones={"a": a, "b": b})
    recorder.record_trajectories(kb)
    with bus.subscribe() as events:
        for target_id, expected in [("t1", True), ("t2", True), ("t1", False)]:
            assert await bus.publish(SystemEvent(
                event_id=target_id, event_type="TARGET_DETECTED", source="a", dedup_key=target_id,
                timestamp=clock.now(), payload={"target_id": target_id},
            )) == expected
        assert events.qsize() == 2
        while not events.empty():
            recorder.record_event(events.get_nowait())
    recorder.record_plan("plan", "APPLIED", 10, 1, graph=graph(node("original")))
    clock.update(2, 5)
    a.pose, b.pose = point(3, 0, 5), point(4, 0, 5)
    a.battery_pct, b.battery_pct = 92, 93
    target = DiscoveredTarget(
        target_id="t1", label="test", pose=point(1, 1), confidence=1,
        discovered_by="a", timestamp=0, confirmed=True,
    )
    kb = kb.model_copy(update={"timestamp": 2, "elapsed_sec": 2, "targets": {"t1": target}})
    recorder.record_trajectories(kb)
    recorder.record_plan("replan", "APPLIED", 20, 2, event_id="t1", patch=GraphPatch(base_version=1))
    clock.update(3, 5)
    recorder.finalize("COMPLETED", None, kb)
    metrics = json.loads((folder / "metrics.json").read_text())
    assert metrics == {
        "run_id": "metrics", "final_state": "COMPLETED", "failure_reason": None, "makespan_sec": 3,
        "distance_by_drone_m": {"a": 5, "b": 4}, "total_distance_m": 9, "distance_std_m": 0.5,
        "battery_consumed_by_drone_pct": {"a": 3, "b": 2},
        "targets_discovered": 2, "targets_confirmed": 1, "avg_target_confirm_latency_sec": 2,
        "replan_count": 1, "patch_applied_count": 1, "patch_rejected_count": 0, "avg_solve_time_ms": 15,
        "min_inter_drone_distance_m": 1,
    }
    plans = [json.loads(line) for line in (folder / "plans.jsonl").read_text().splitlines()]
    assert plans[0]["graph"]["nodes"]["original"]["status"] == "PENDING"
    assert plans[1]["patch"]["base_version"] == 1 and plans[1]["version"] == 2 and plans[1]["timestamp"] == 2

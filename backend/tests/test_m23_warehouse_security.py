import asyncio
import json
from itertools import combinations
from pathlib import Path
from time import perf_counter

import pytest
import yaml
from shapely.geometry import Polygon

from test_e2e_decoupled_sim import ROOT, registry_for
from test_scheduler import FakeDrone
from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import FrameConfig, PointENU, SystemEvent, WorldKB
from ump.core.recorder import ExperimentRecorder
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import WorldStore

SCENES = ROOT / "simulators" / "pybullet_multirotor_sim" / "scenes"


def test_ten_drone_plan_and_cutoff_patch() -> None:
    scene = json.loads((SCENES / "warehouse_security_80x80.json").read_text())
    setup = json.loads((SCENES / "warehouse_security_10uav_80x80.preset.json").read_text())["setup"]
    launch = yaml.safe_load((ROOT / "launch.yaml").read_text())["simulator"]["pybullet"]["presets"]["warehouse_security_10uav"]
    homes = launch["initial_positions"]
    registry = registry_for(SimClock())
    task = registry.get(setup["task_plugin_id"]).plugin
    planner = registry.get(setup["planner_plugin_id"]).plugin
    config = planner.get_config_model().model_validate(setup["planner_config"])
    frame = FrameConfig.model_validate(scene["frame"])
    mission = task.compile_task(task.get_config_model().model_validate(setup["task_config"]), frame, setup["drone_ids"])
    mission.custom_params["obstacles"] = scene["obstacles"]
    drones = {
        key: FakeDrone(key).state.model_copy(update={
            "payloads": launch["drone_payloads"][key], "pose": PointENU(x=pose[0], y=pose[1], z=pose[2]),
        }) for key, pose in homes.items()
    }
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones=drones)
    validator = Validator(registry)
    precheck = validator.validate_mission(mission, kb)
    assert precheck.ok, precheck.issues
    started = perf_counter()
    plan = planner.plan(mission, kb, config)
    assert perf_counter() - started < 1.0
    checks = validator.validate_graph(plan, frame, kb, mission=mission)
    assert checks.ok, checks.issues
    patrols = [node for node in plan.nodes.values() if node.skill_name == "PATROL_AREA"]
    assert len(patrols) == 10 and len(plan.nodes) == 30
    areas = [Polygon(node.skill_params["polygon"]) for node in patrols]
    assert all(a.distance(b) >= 1.49 for a, b in combinations(areas, 2))
    assert all(node.loop_target_node_id == node.node_id for node in patrols)
    assert all(node.skill_params["altitude"] == 4.2 for node in patrols)
    assert len({node.skill_params["altitude"] for node in plan.nodes.values() if node.skill_name == "TAKEOFF"}) == 10

    patrol = patrols[0]
    patrol.status = "RUNNING"
    plan.nodes[patrol.depends_on[0]].status = "SUCCEEDED"
    plan.nodes[plan.nodes[patrol.depends_on[0]].depends_on[0]].status = "SUCCEEDED"
    event = SystemEvent(event_id="goal", event_type="GOAL_ACHIEVED", source="scheduler", timestamp=180)
    assert planner.replan(mission, kb, event, plan, config) is None
    patch = planner.replan(mission, kb.model_copy(update={"elapsed_sec": 180}), event, plan, config)
    assert patch is not None
    assert patch.cancel_drone_ids == [patrol.drone_id]
    assert patch.loop_target_updates == {patrol.node_id: None}
    assert len(patch.upsert_nodes) == 20


@pytest.mark.asyncio
async def test_visual_annotations_and_timed_patrol_completes(tmp_path: Path) -> None:
    clock = SimClock(scale=5)
    registry = registry_for(clock)
    task = registry.get("warehouse_security_patrol").plugin
    planner = registry.get("warehouse_security_planner").plugin
    monitor = registry.get("warehouse_security_monitor").plugin
    drone = FakeDrone("guard")
    drone.state.payloads = ["rgbd_camera"]
    drone.allow_cancel.set()
    frame = FrameConfig(geofence_polygon=[(-70, -70), (70, -70), (70, 70), (-70, 70)])
    mission = task.compile_task(task.get_config_model()(patrol_duration_sec=2.0), frame, [drone.drone_id])
    config = planner.get_config_model()(line_spacing=100)
    world = WorldStore(clock)
    bus = EventBus(clock)
    scheduler = PlanScheduler(clock, world, bus, Validator(registry), {drone.drone_id: drone},
                              recorder=ExperimentRecorder(clock, tmp_path), task_plugin=task,
                              monitors=((monitor, monitor.get_config_model()()),))

    async def observe(label: str, x: float, stamp: float) -> None:
        await scheduler.on_payload_packet(drone.drone_id, {
            "type": "vision_detection", "label": label, "pose": {"x": x, "y": 0, "z": .45},
            "frame_timestamp": stamp, "confidence": .95,
        })

    async with asyncio.timeout(4):
        run = asyncio.create_task(scheduler.run(mission, planner, config))
        for expected in ("TAKEOFF", "GOTO", "GOTO", "GOTO"):
            cmd, skill, _ = await drone.calls.get()
            assert skill == expected
            drone.finish(cmd)
        _, skill, _ = await drone.calls.get()
        assert skill == "GOTO"  # 已进入同一巡区的第二轮。
        await observe("blue_ball", 0, 0)
        await observe("red_ball", 5, 0)
        await observe("red_ball", 5.7, 0)
        await observe("red_ball", 41, 0)
        first = await world.snapshot()
        assert len(first.targets) == 3
        assert {target.attributes["marker_color"] for target in first.targets.values()} == {"#3b9eff", "#ff4d4f"}
        assert all(not target.requires_inspection for target in first.targets.values())
        clock.update(.8, 5)
        await observe("blue_ball", .7, .8)
        await observe("red_ball", 4.7, .8)
        after = await world.snapshot()
        assert set(first.targets) == set(after.targets)
        assert sorted(target.pose.x for target in after.targets.values()) == [.7, 4.7, 5.7]
        assert scheduler.active_graph.nodes["guard:patrol"].status == "RUNNING"

        clock.update(2, 5)
        for expected in ("RTL", "LAND"):
            cmd, skill, _ = await drone.calls.get()
            assert skill == expected
            drone.finish(cmd)
        assert drone.cancel_entered.is_set()
        assert await run == "COMPLETED"
    plan = scheduler.active_graph
    assert plan.nodes["guard:patrol"].status == "PREEMPTED"
    assert plan.nodes["guard:patrol"].loop_target_node_id is None
    assert plan.nodes["guard:land"].status == "SUCCEEDED"
    records = [json.loads(line) for line in (scheduler.recorder.directory / "events.jsonl").read_text().splitlines()]
    assert [row["event_type"] for row in records if row["trigger_replan"]] == ["GOAL_ACHIEVED"]

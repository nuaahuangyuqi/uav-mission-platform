import asyncio
from contextlib import AsyncExitStack
from math import pi
from pathlib import Path
from typing import Any

import httpx
import pytest

from test_e2e_decoupled_sim import connect_drone, registry_for, simulator
from test_scheduler import FakeDrone, setup
from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import DiscoveredTarget, FleetTransform, FrameConfig, KBDelta, PointENU, SpatialTaskItem, SystemEvent
from ump.core.recorder import ExperimentRecorder
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import ProgressCallback


def point(x: float, y: float, z: float = 1) -> PointENU:
    return PointENU(x=x, y=y, z=z)


def delivery(point_: PointENU, **params: Any) -> SpatialTaskItem:
    return SpatialTaskItem(
        item_id="cargo", kind="point", geometry=[point_], priority=2, required_payloads=["cargo_dropper"],
        metadata={"native_skill": "DROP_PAYLOAD", "skill_params": params},
    )


def inspection(item_id: str, x: float, y: float) -> SpatialTaskItem:
    return SpatialTaskItem(item_id=item_id, kind="point", geometry=[point(x, y)])


async def inject(scheduler: PlanScheduler, item: SpatialTaskItem, *, wrapped: bool = True) -> None:
    payload = item.model_dump()
    await scheduler.event_bus.publish(SystemEvent(
        event_id=item.item_id, event_type="NEW_TASK_ITEM", source="test", timestamp=scheduler.clock.now(),
        payload={"item": payload} if wrapped else payload, dedup_key=item.item_id,
    ))


async def take_command(drone: FakeDrone, skill: str, **params: Any) -> str:
    command, name, actual = await drone.calls.get()
    assert name == skill
    assert {key: actual[key] for key in params} == params
    return command


async def finish_inspection(drone: FakeDrone, x: float, y: float) -> None:
    drone.finish(await take_command(drone, "GOTO", x=x, y=y))
    drone.finish(await take_command(drone, "HOVER"))


@pytest.mark.asyncio
async def test_native_drop_matches_payload_and_round_trips_task_coordinates(tmp_path: Path) -> None:
    limits = ("--geofence-bounds", "-10", "-10", "10", "10", "--max-altitude", "10")
    async with simulator(5, tmp_path, options=limits) as (url, _), AsyncExitStack() as stack:
        wire = await stack.enter_async_context(httpx.AsyncClient(base_url=url, trust_env=False))
        configured = await wire.post("/drones/uav_2/configure", json={"payloads": ["cargo_dropper"]})
        assert "DROP_PAYLOAD" in configured.json()["capabilities"]
        for drone_id, x, z in [("uav_1", 1, 1), ("uav_2", 11, 1), ("uav_2", 1, 11)]:
            response = await wire.post(f"/drones/{drone_id}/skill/execute", json={
                "cmd_id": f"rejected-{x}-{z}", "skill_name": "DROP_PAYLOAD",
                "params": {"point": {"x": x, "y": 0, "z": z}},
            })
            assert response.json()["status"] == "FAILED"
        clock = SimClock(5, extrapolate=True)
        world = WorldStore(clock)
        registry = registry_for(clock)
        frame = FrameConfig(fleet_transform=FleetTransform(
            offset_x=5, offset_y=-3, offset_z=0.4, yaw_offset=pi / 2,
        ))
        drones = {
            drone_id: await connect_drone(stack, registry, url, drone_id, clock, world, frame)
            for drone_id in ("uav_1", "uav_2")
        }
        cargo = drones["uav_2"]
        expected = PointENU(x=3, y=3, z=2.1, yaw=pi / 2 - 0.3).model_dump()
        nested = cargo._command_params("CUSTOM", {
            "legs": [{"point": {**expected, "label": "parcel"}, "target_altitude": 2.1, "duration": 2}],
            "vertices": [[5, -3], [4, -2]], "other": [5, -3], "item_id": "cargo",
        })
        assert nested["legs"][0]["point"]["label"] == "parcel"
        assert [nested["legs"][0]["point"][axis] for axis in ("x", "y", "z", "yaw")] == pytest.approx(
            [6, 2, 1.7, -0.3],
        )
        assert nested["legs"][0]["target_altitude"] == pytest.approx(1.7)
        assert nested["legs"][0]["duration"] == 2
        assert nested["vertices"] == [pytest.approx([0, 0]), pytest.approx([1, 1])]
        assert nested["other"] == [5, -3] and nested["item_id"] == "cargo"

        task = registry.get("search_and_inspect").plugin
        search = SpatialTaskItem(
            item_id="area", kind="area", required_payloads=["camera"],
            geometry=[point(x, y, 1.4) for x, y in [(4, -3), (5, -3), (5, -1), (4, -1)]],
        )
        mission = task.compile_task(task.get_config_model()(), frame, list(drones), [
            search, delivery(point(3.5, 3, 2.1), point=expected, duration=0.5, payload_name="medical-kit"),
        ])
        validator = Validator(registry)
        world_before = await world.snapshot()
        assert validator.validate_mission(mission, world_before).ok
        # 单独有载荷且另一架单独有技能，仍无法执行该任务项。
        split = world_before.model_copy(update={"drones": {
            "uav_1": world_before.drones["uav_1"].model_copy(update={"payloads": ["camera", "cargo_dropper"]}),
            "uav_2": world_before.drones["uav_2"].model_copy(update={"payloads": []}),
        }})
        assert ("NO_MATCHING_DRONE", "cargo") in {
            (issue.code, issue.location) for issue in validator.validate_mission(mission, split).issues
        }

        planner = registry.get("greedy_event_planner").plugin
        options = planner.get_config_model()(takeoff_altitude=1.4)
        assert {
            node.item_id: node.drone_id for node in planner.plan(mission, world_before, options).nodes.values()
            if node.item_id is not None
        } == {"area": "uav_1", "cargo": "uav_2"}

        execute = cargo.execute_skill
        drops = []

        async def capture(
            cmd_id: str, skill_name: str, params: dict[str, Any], progress_cb: ProgressCallback,
        ) -> dict[str, Any]:
            record = await execute(cmd_id, skill_name, params, progress_cb)
            if skill_name == "DROP_PAYLOAD":
                drops.append(record)
            return record

        cargo.execute_skill = capture
        scheduler = PlanScheduler(
            clock, world, EventBus(clock), validator, drones, task_plugin=task,
            recorder=ExperimentRecorder(clock, tmp_path / "runs"),
        )
        async with asyncio.timeout(8):
            assert await scheduler.run(mission, planner, options) == "COMPLETED", scheduler.failure_reason
        assert (await world.snapshot()).completed_items == {"area", "cargo"}
        assert len(drops) == 1
        result = drops[0]["result"]
        assert result["dropped"] is True and result["payload_name"] == "medical-kit"
        assert result["drop_pose"] == pytest.approx(expected)
        raw = await wire.get(f"/drones/uav_2/skills/{drops[0]['cmd_id']}")
        assert raw.json()["result"]["drop_pose"] == pytest.approx({"x": 6, "y": 2, "z": 1.7, "yaw": -0.3})


@pytest.mark.asyncio
async def test_new_items_append_preempt_and_resume_before_rtl(tmp_path: Path) -> None:
    cargo, camera = FakeDrone("cargo"), FakeDrone("camera")
    cargo.state.payloads = ["cargo_dropper"]
    cargo.state.capabilities.append("DROP_PAYLOAD")
    camera.state.payloads = ["camera"]
    camera.state.pose = point(9, 0, 0)
    registry = registry_for(SimClock(5))
    scheduler, base, clock = setup(tmp_path, cargo, camera, registry=registry)
    registry.get_skill("PATROL_AREA").bind_clock(clock)
    task = registry.get("search_and_inspect").plugin
    planner = registry.get("greedy_event_planner").plugin
    mission = task.compile_mission(task.get_config_model()(
        search_polygon=[(0, 0), (4, 0), (4, 2), (0, 2)], search_altitude=1,
    ), base.frame, base.assigned_drone_ids)
    options = planner.get_config_model()(takeoff_altitude=1, line_spacing=1)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        run = group.create_task(scheduler.run(mission, planner, options))
        cargo.finish(await take_command(cargo, "TAKEOFF"))
        cargo.state.status = "EXECUTING"
        cargo.state.pose = point(0, 0)
        await scheduler.world_store.update_telemetry(cargo.state)
        cargo.finish(await take_command(cargo, "GOTO", x=0, y=0.5))
        await take_command(cargo, "GOTO", x=4, y=0.5)
        await inject(scheduler, inspection("ordinary", 2, 1), wrapped=False)
        while not any(node.item_id == "ordinary" for node in scheduler.active_graph.nodes.values()):
            await asyncio.sleep(0.001)
        assert not cargo.cancel_entered.is_set()
        await inject(scheduler, delivery(point(8, 2), duration=0))
        await cargo.cancel_entered.wait()
        assert cargo.calls.empty() and camera.calls.empty()
        assert (await scheduler.world_store.snapshot()).partial_progress["search_area"].completed_steps == 1
        cargo.allow_cancel.set()
        cargo.finish(await take_command(cargo, "DROP_PAYLOAD", point={"x": 8.0, "y": 2.0, "z": 1.0}))
        for x, y in [(4, 0.5), (4, 1.5), (0, 1.5)]:
            cargo.finish(await take_command(cargo, "GOTO", x=x, y=y))
        await finish_inspection(cargo, 2, 1)
        await take_command(cargo, "RTL")
        cargo.state.status = "RTL"
        await scheduler.world_store.update_telemetry(cargo.state)
        await inject(scheduler, inspection("return-insert", 1, 1))
        await finish_inspection(cargo, 1, 1)
        cargo.finish(await take_command(cargo, "RTL"))
        assert await run == "COMPLETED", scheduler.failure_reason

    graph = scheduler.active_graph
    assert {node.skill_name for node in graph.nodes.values() if node.status == "PREEMPTED"} == {"PATROL_AREA", "RTL"}
    kb = await scheduler.world_store.snapshot()
    assert kb.completed_items == {"search_area", "cargo", "ordinary", "return-insert"}
    assert kb.partial_progress["search_area"].completed_steps == 4


@pytest.mark.asyncio
async def test_continuous_patrol_extends_running_tail_and_repeats_after_detection(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    registry = registry_for(SimClock(5))
    scheduler, base, clock = setup(tmp_path, drone, registry=registry)
    task = registry.get("search_and_inspect").plugin
    planner = registry.get("greedy_event_planner").plugin
    mission = task.compile_task(task.get_config_model()(continuous=True), base.frame, ["a"], [inspection("route", 2, 2)])
    assert mission.is_continuous
    options = planner.get_config_model()(takeoff_altitude=1)
    async with asyncio.timeout(5), asyncio.TaskGroup() as group:
        run = group.create_task(scheduler.run(mission, planner, options))
        drone.finish(await take_command(drone, "TAKEOFF"))
        first = await take_command(drone, "GOTO", x=2, y=2)
        route = next(node for node in scheduler.active_graph.nodes.values() if node.item_id == "route")
        assert route.loop_target_node_id == route.node_id
        await inject(scheduler, inspection("added", 3, 2))
        while not any(node.item_id == "added" for node in scheduler.active_graph.nodes.values()):
            await asyncio.sleep(0.001)
        graph = scheduler.active_graph
        assert graph.nodes[route.node_id].loop_target_node_id is None and not drone.cancel_entered.is_set()
        assert next(node for node in graph.nodes.values() if node.item_id == "added").loop_target_node_id == route.node_id
        drone.finish(first)
        drone.finish(await take_command(drone, "HOVER"))
        await take_command(drone, "GOTO", x=3, y=2)
        await scheduler.world_store.apply_delta(KBDelta(upsert_targets=[DiscoveredTarget(
            target_id="found", label="marker", pose=point(1, 3), confidence=1,
            discovered_by="a", timestamp=clock.now(),
        )]))
        await scheduler.event_bus.publish(SystemEvent(
            event_id="found", event_type="TARGET_DETECTED", source="test", timestamp=clock.now(),
            trigger_replan=True, payload={"target_id": "found"},
        ))
        await drone.cancel_entered.wait()
        drone.allow_cancel.set()
        await finish_inspection(drone, 1, 3)
        await finish_inspection(drone, 3, 2)
        for _ in range(2):
            await finish_inspection(drone, 2, 2)
            await finish_inspection(drone, 3, 2)
        assert (await scheduler.world_store.snapshot()).targets["found"].confirmed
        assert all(node.skill_name != "RTL" for node in scheduler.active_graph.nodes.values())
        await scheduler.event_bus.publish(SystemEvent(
            event_id="low", event_type="LOW_BATTERY", source="a", timestamp=clock.now(),
            trigger_replan=True, payload={"drone_id": "a"},
        ))
        # 回环末节点可能刚完成，接管前允许派发本轮首步再将其取消。
        while True:
            command, skill, _ = await drone.calls.get()
            if skill == "RTL":
                drone.finish(command)
                break
            assert skill == "GOTO"
        assert await run == "COMPLETED", scheduler.failure_reason

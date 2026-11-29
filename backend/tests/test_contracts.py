import math
from pathlib import Path

import pytest
from pydantic import ValidationError

from ump.core.clock import SimClock
from ump.core.event_bus import EventBus
from ump.core.models import (
    DroneState, FrameConfig, GeoOrigin, GeoTransformer, KBDelta, MissionIR, MocapTransform,
    PlanGraph, PlanNode, PointENU, SpatialTaskItem, SystemEvent, WorldKB,
)
from ump.core.registry import PluginRegistry
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS


def test_outdoor_and_mocap_round_trips() -> None:
    outdoor = GeoTransformer(FrameConfig(
        mode="outdoor", geo_origin=GeoOrigin(lat=31.2, lon=121.5, alt_amsl=8)
    ))
    point = PointENU(x=1260, y=-550, z=45)
    result = outdoor.lla_to_enu(*outdoor.enu_to_lla(point))
    assert math.dist((point.x, point.y, point.z), (result.x, result.y, result.z)) < 0.01

    indoor = GeoTransformer(FrameConfig(mocap_transform=MocapTransform(
        offset_x=2, offset_y=-5, offset_z=3, yaw_offset=0.8
    )))
    point = PointENU(x=4, y=6, z=1, yaw=math.pi * 3.5)
    assert point.yaw == pytest.approx(-math.pi / 2)
    assert indoor.enu_to_mocap(indoor.mocap_to_enu(point)).model_dump() == pytest.approx(point.model_dump())
    with pytest.raises(ValidationError):
        PointENU(x=float("nan"), y=0, z=1)
    with pytest.raises(ValidationError):
        PointENU(x=0, y=0, z=1, yaw=float("inf"))


def test_registry_scans_isolated_plugin_modules(tmp_path: Path) -> None:
    for name in ("A", "B"):
        directory = tmp_path / name
        directory.mkdir()
        (directory / "plugin.yaml").write_text(
            f"id: {name}\ncategory: skill\nentry_point: 'plugin:TestSkill'\n", encoding="utf-8"
        )
        (directory / "settings.py").write_text(
            "from pydantic import BaseModel\nclass Settings(BaseModel):\n    spacing: float = 2\n",
            encoding="utf-8",
        )
        (directory / "plugin.py").write_text(
            "from ump.interfaces import SkillPlugin\n"
            "from .settings import Settings\n"
            "class TestSkill(SkillPlugin):\n"
            f"    skill_name = {name!r}\n"
            "    def get_param_model(self): return Settings\n"
            "    def compile_fallback(self, params, drone_state, resume_from=None): return []\n",
            encoding="utf-8",
        )
    registry = PluginRegistry()
    assert len(registry.scan(tmp_path)) == 2
    assert registry.get("A").config_json_schema["properties"]["spacing"]["default"] == 2
    assert [entry.manifest.id for entry in registry.by_category("skill")] == ["A", "B"]
    assert registry.get_skill("B").skill_name == "B"
    assert type(registry.get_skill("A")) is not type(registry.get_skill("B"))


def test_validator_mission_and_plan() -> None:
    validator = Validator(PluginRegistry())
    frame = FrameConfig(geofence_polygon=[(0, 0), (10, 0), (10, 10), (0, 10)])
    drone = DroneState(
        drone_id="a", adapter_type="fake", status="IDLE", pose=PointENU(x=0, y=0, z=0),
        battery_pct=24.9, capabilities=list(L0_REQUIRED_SKILLS), last_heartbeat_ts=0,
    )
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones={"a": drone})
    mission = MissionIR(
        mission_id="mission", task_plugin_id="task", frame=frame, assigned_drone_ids=["a"],
        items=[SpatialTaskItem(
            item_id="point", kind="point", geometry=[
                PointENU(x=10, y=5, z=2), PointENU(x=11, y=0, z=2),
                PointENU.model_construct(x=float("nan"), y=0, z=2),
            ],
            required_payloads=["camera"], metadata={"required_skills": ["GOTO", "SCAN"]},
        )],
    )
    precheck = validator.validate_mission(mission, kb)
    assert not precheck.ok
    assert {issue.code for issue in precheck.issues} == {
        "OUTSIDE_GEOFENCE", "NON_FINITE", "LOW_BATTERY", "MISSING_PAYLOAD", "MISSING_SKILL",
    }
    assert precheck.skill_mapping == {"a": {"GOTO": "native"}}

    a = PlanNode(node_id="a", drone_id="a", skill_name="GOTO", skill_params={"x": 11, "y": 1, "z": 2})
    b = PlanNode(node_id="b", drone_id="a", skill_name="HOVER", skill_params={"nested": [float("nan")]})
    graph = PlanGraph(plan_id="p", nodes={"a": a, "b": b})
    result = validator.validate_graph(graph, frame, kb)
    assert {issue.code for issue in result.issues} == {"OUTSIDE_GEOFENCE", "NON_FINITE", "UNORDERED_DRONE_NODES"}
    a.skill_params["x"] = 10
    b.depends_on = ["a"]
    b.skill_name = "RTL"
    b.skill_params = {"target": {"x": 0, "y": 0, "z": 0}, "return_altitude": 3}
    b.loop_target_node_id = "a"
    assert validator.validate_graph(graph, frame, kb).ok
    b.skill_params["return_altitude"] = 0
    a.depends_on = ["b"]
    assert {issue.code for issue in validator.validate_graph(graph, frame, kb).issues} == {
        "ALTITUDE_OUT_OF_RANGE", "DEPENDENCY_CYCLE",
    }


@pytest.mark.asyncio
async def test_world_delta_heartbeat_and_event_debounce() -> None:
    clock = SimClock(scale=5)
    store = WorldStore(clock)
    bus = EventBus(clock)
    await store.update_telemetry(DroneState(
        drone_id="a", adapter_type="fake", status="IDLE", pose=PointENU(x=0, y=0, z=0),
        battery_pct=90, last_heartbeat_ts=0,
    ))
    await store.apply_delta(KBDelta(mark_items_completed=["one"], blackboard_patch={"a": [1]}))
    await store.apply_delta(KBDelta(mark_items_completed=["two"], blackboard_patch={"b": [2]}))
    snapshot = await store.snapshot()
    snapshot.blackboard["a"].append(3)
    snapshot.drones["a"].pose.x = 100
    state = await store.snapshot()
    assert state.blackboard == {"a": [1], "b": [2]}
    assert state.completed_items == {"one", "two"}
    assert state.drones["a"].pose.x == 0

    with bus.subscribe() as queue:
        target = SystemEvent(event_id="t", event_type="TARGET_DETECTED", source="a", timestamp=clock.now())
        assert await bus.publish(target)
        clock.update(0.99, scale=5)
        assert not await bus.publish(target)
        clock.update(1.0, scale=5)
        assert await bus.publish(target)
        clock.update(3.0, scale=5)
        assert await store.check_heartbeats() == []
        clock.update(3.01, scale=5)
        events = await store.check_heartbeats()
        assert len(events) == 1
        assert events[0].event_type == "DRONE_OFFLINE" and events[0].trigger_replan
        assert (await store.snapshot()).drones["a"].status == "OFFLINE"
        assert await bus.publish(events[0]) and await bus.publish(events[0])
        assert queue.qsize() == 4
        assert await store.check_heartbeats() == []

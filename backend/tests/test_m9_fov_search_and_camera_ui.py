import asyncio
import json
from importlib.util import find_spec
from itertools import pairwise
from math import ceil, cos, pi, radians, tan
from pathlib import Path

import httpx
import pytest
from shapely.geometry import LineString, Point, Polygon
from websockets.asyncio.client import connect

from test_m8_pybullet import bullet
from ump.algorithms.fov_search import fov_geometry
from ump.core.clock import SimClock
from ump.core.models import DiscoveredTarget, DroneState, FrameConfig, MissionIR, PointENU, SpatialTaskItem, SystemEvent, WorldKB
from ump.core.plan_updates import patch_candidate
from ump.core.registry import PluginRegistry
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.interfaces import L0_REQUIRED_SKILLS, PlannerPlugin
from ump.main import app

ROOT = Path(__file__).resolve().parents[2]


def _drone(drone_id: str, x: float, y: float, z: float = 0) -> DroneState:
    return DroneState(
        drone_id=drone_id, adapter_type="test", status="EXECUTING" if z else "IDLE",
        pose=PointENU(x=x, y=y, z=z), home_pose=PointENU(x=x, y=y, z=0),
        battery_pct=90, capabilities=list(L0_REQUIRED_SKILLS), payloads=["rgbd_camera"], last_heartbeat_ts=0,
    )


def _registry() -> PluginRegistry:
    registry = PluginRegistry()
    registry.scan(ROOT / "plugins")
    return registry


def test_fov_geometry_and_safe_resume() -> None:
    for height in (1.5, 3.0, 6.0):
        geometry = fov_geometry(height, 60, 46.8, 45, 0.2)
        near = height / tan(radians(45 + 46.8 / 2))
        width = 2 * tan(radians(30)) * (near * cos(pi / 4) + height * cos(pi / 4))
        assert (geometry.d_near, geometry.d_center, geometry.swath_width, geometry.line_spacing) == pytest.approx(
            (near, height, width, width * 0.8),
        )

    skill = _registry().get_skill("FOV_SEARCH_AREA")
    assert skill is not None
    fence = [(-3, -4), (13, -4), (13, 8), (-3, 8)]
    wall = [(4.4, -0.5), (5.6, -0.5), (5.6, 3), (4.4, 3)]
    restricted = [(7.5, 2.85), (8.5, 2.85), (8.5, 3.85), (7.5, 3.85)]
    some_low_building = [(1, 0.2), (2, 0.2), (2, 1.2), (1, 1.2)]
    params = {
        "polygon": [(0, 0), (10, 0), (10, 4), (0, 4)], "altitude": 3, "speed": 4,
        "geofence_polygon": fence, "no_fly_zones": [restricted],
        "obstacles": [{"polygon": wall, "height": 3.0}, {"polygon": some_low_building, "height": 2.0}],
    }
    drone = _drone("one", -2, 0)
    steps = skill.compile_fallback(params, drone)
    assert all(step["skill_name"] == "GOTO" and -pi <= step["params"]["yaw"] <= pi for step in steps)
    points = [(step["params"]["x"], step["params"]["y"]) for step in steps]
    assert any(x == pytest.approx(-fov_geometry(3, 60, 46.8, 45, 0.2).d_near) and y > 0 for x, y in points)
    fence_polygon = Polygon(fence)
    buffered = [Polygon(shape).buffer(0.8) for shape in (wall, restricted)]
    legs = [LineString([start, end]) for start, end in pairwise(points) if start != end]
    assert all(fence_polygon.covers(leg) and all(leg.disjoint(zone) for zone in buffered) for leg in legs)
    assert any(leg.crosses(Polygon(some_low_building)) for leg in legs)
    assert len({y for _, y in points}) > 3  # 两条扫描线、初位以及 A* 绕障点
    delta = skill.build_progress_delta("scan", 3, len(steps), steps[:3])
    assert delta is not None
    progress = delta.upsert_partial_progress["scan"]
    shifted = drone.model_copy(update={"pose": PointENU(x=0, y=-2, z=3)})
    assert skill.compile_fallback(params, shifted, progress) == steps[3:]


def test_fov_planner_inspection_and_handoff() -> None:
    registry = _registry()
    planner = registry.get("fov_obstacle_planner").plugin
    assert isinstance(planner, PlannerPlugin)
    options = planner.get_config_model()()
    skill = registry.get_skill("FOV_SEARCH_AREA")
    assert skill is not None
    wall = [(1, -0.4), (2, -0.4), (2, 1.4), (1, 1.4)]
    frame = FrameConfig(geofence_polygon=[(-6, -5), (9, -5), (9, 6), (-6, 6)])
    area = SpatialTaskItem(item_id="scan", kind="area", geometry=[
        PointENU(x=x, y=y, z=3) for x, y in [(-1, 0), (5, 0), (5, 2), (-1, 2)]
    ])
    mission = MissionIR(
        mission_id="scan", task_plugin_id="search_and_inspect", frame=frame, items=[area],
        assigned_drone_ids=["one", "two"], custom_params={"obstacles": [{"polygon": wall, "height": 4}]},
    )
    first, second = _drone("one", -3, 1), _drone("two", 5, 3)
    base = WorldKB(timestamp=0, elapsed_sec=0, drones={"one": first, "two": second})
    plan = planner.plan(mission, base, options)
    assert next(iter(plan.nodes.values())).skill_name == "TAKEOFF"
    search = next(node for node in plan.nodes.values() if node.skill_name == "FOV_SEARCH_AREA")
    steps = skill.compile_fallback(search.skill_params, first)
    delta = skill.build_progress_delta("scan", 2, len(steps), steps[:2])
    assert delta is not None
    progress = delta.upsert_partial_progress["scan"]
    for node in plan.nodes.values():
        if node is search:
            node.status = "RUNNING"
            break
        node.status = "SUCCEEDED"
    airborne = first.model_copy(update={"status": "EXECUTING", "pose": progress.completed_waypoints[-1]})
    target = DiscoveredTarget(
        target_id="red", label="red_ball", pose=PointENU(x=1.5, y=0.4, z=1.0),
        confidence=1, discovered_by="one", timestamp=0,
    )
    world = base.model_copy(update={
        "drones": {"one": airborne, "two": second}, "targets": {"red": target}, "partial_progress": {"scan": progress},
    })
    inspection = planner.replan(mission, world, SystemEvent(
        event_id="target", event_type="TARGET_DETECTED", source="red", timestamp=0, payload={"target_id": "red"},
    ), plan, options)
    assert inspection is not None and inspection.cancel_drone_ids == ["one"]
    inspect = next(node for node in inspection.upsert_nodes if node.skill_name == "INSPECT_POINT")
    assert inspect.skill_params["point"]["z"] > 4.4
    candidate, _ = patch_candidate(plan, inspection, [search.node_id])
    assert Validator(registry).validate_graph(candidate, frame, world, mission=mission).ok
    resumed = next(node for node in inspection.upsert_nodes if node.skill_name == "FOV_SEARCH_AREA")
    assert skill.compile_fallback(resumed.skill_params, airborne, progress) == steps[2:]

    for event_type in ("LOW_BATTERY", "DRONE_OFFLINE"):
        offline = event_type == "DRONE_OFFLINE"
        search.status = "FAILED" if offline else "RUNNING"
        status = "OFFLINE" if offline else "EXECUTING"
        handoff_world = world.model_copy(update={
            "drones": {"one": airborne.model_copy(update={"status": status, "battery_pct": 10}), "two": second},
        })
        handoff = planner.replan(mission, handoff_world, SystemEvent(
            event_id=event_type, event_type=event_type, source="one", timestamp=0,
        ), plan, options)
        assert handoff is not None
        resumed = next(node for node in handoff.upsert_nodes if node.skill_name == "FOV_SEARCH_AREA")
        assert resumed.drone_id == "two"
        assert skill.compile_fallback(resumed.skill_params, second, progress) == steps[2:]
        assert handoff.cancel_drone_ids == ([] if offline else ["one"])
        assert any(node.drone_id == "one" and node.skill_name == "RTL" for node in handoff.upsert_nodes) is not offline
        candidate, _ = patch_candidate(plan, handoff, [] if offline else [search.node_id])
        assert Validator(registry).validate_graph(candidate, frame, handoff_world, mission=mission).ok


@pytest.mark.asyncio
async def test_coverage_accumulates_visible_cells_and_uses_searchable_area() -> None:
    monitor = _registry().get("virtual_target_and_battery").plugin
    options = monitor.get_config_model()()
    board = {
        "task_area_polygons": {"scan": [[0, 0], [5, 0], [5, 1], [0, 1]]},
        "task_area_revision": "first",
        "map_obstacles": [
            {"polygon": [[2, 0], [3, 0], [3, 1], [2, 1]], "height": 3},
            {"polygon": [[1, 0], [1.25, 0], [1.25, 1], [1, 1]], "height": 0.2},
        ],
    }
    world = WorldStore(SimClock(), WorldKB(
        timestamp=0, elapsed_sec=0, drones={"one": _drone("one", 0, 0.5, 3)}, blackboard=board,
    ))

    async def report(xs: list[float], footprint: list[list[float]]) -> WorldKB:
        snapshot = await world.snapshot()
        delta, events = await monitor.on_payload_packet("one", {
            "type": "camera_coverage", "cell_size_m": 1, "footprint": footprint,
            "ground_points": [[x, 0.5] for x in xs],
        }, snapshot, options)
        assert delta is not None and not events
        await world.apply_delta(delta)
        return await world.snapshot()

    clipped = [[0, 0], [2, 0], [2, 0.5], [1.5, 1], [0, 1]]
    first = await report([0.5, 2.5, 3.5], clipped)
    assert first.blackboard["camera_footprints"]["one"] == clipped
    assert first.blackboard["covered_cells"] == [[0.5, 0.5]]
    assert first.blackboard["visual_coverage_ratio"]["scan"] == pytest.approx(1 / 3.75)

    second = await report([1.5, 3.5], [])
    assert second.blackboard["camera_footprints"]["one"] == []
    assert second.blackboard["covered_cells"] == [[0.5, 0.5], [1.5, 0.5]]
    assert second.blackboard["visual_coverage_ratio"]["scan"] == pytest.approx(1.75 / 3.75)

    await world.update_telemetry(_drone("one", 5, 0.5, 3))
    third = await report([3.5, 4.5], [])
    assert third.blackboard["covered_cells"] == [[0.5, 0.5], [1.5, 0.5], [3.5, 0.5], [4.5, 0.5]]
    assert third.blackboard["visual_coverage_ratio"]["scan"] == 1


@pytest.mark.asyncio
@pytest.mark.skipif(find_spec("pybullet_sim") is None, reason="需要单独安装 PyBullet 仿真器")
async def test_pybullet_map_camera_coverage_and_fov_mission(
    bullet: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    wire_drone = "/drones/uav_1"
    (await bullet.post(wire_drone + "/configure", json={
        "initial_pose": {"x": 5, "y": 1.8, "yaw": pi / 2},
    })).raise_for_status()
    (await bullet.post("/drones/uav_2/configure", json={"payloads": []})).raise_for_status()
    (await bullet.post(wire_drone + "/skill/execute", json={
        "cmd_id": "occluded-view", "skill_name": "TAKEOFF", "params": {"altitude": 3},
    })).raise_for_status()
    async with asyncio.timeout(6):
        while True:
            status = (await bullet.get(wire_drone + "/skills/occluded-view")).raise_for_status().json()["status"]
            if status != "RUNNING":
                assert status == "SUCCEEDED"
                break
            await asyncio.sleep(0.05)
        url = str(bullet.base_url.copy_with(scheme="ws", path="/ws/telemetry"))
        async with connect(url, proxy=None) as ws:
            while True:
                frame = json.loads(await ws.recv())
                coverage = [entry["packet"] for entry in frame["payload_packets"]
                            if entry["drone_id"] == "uav_1" and entry["packet"]["type"] == "camera_coverage"]
                if coverage:
                    break
    (packet,) = coverage
    assert packet["cell_size_m"] == 0.5
    footprint = Polygon(packet["footprint"])
    assert footprint.is_valid and footprint.covers(Point(5, 3.5))
    assert not footprint.covers(Point(5, 5.75))
    assert any(4.5 < x < 5.5 and y < 4 for x, y in packet["ground_points"])
    assert not any(4.5 < x < 5.5 and 4.5 < y < 7 for x, y in packet["ground_points"])

    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    monkeypatch.setenv("UMP_SIM_BASE_URL", str(bullet.base_url))
    monkeypatch.setenv("UMP_DEFAULT_DRONES", "uav_1,uav_2")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.delenv("UMP_MAPS_DIR", raising=False)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        clone = (await platform.post("/api/maps/import_from_sim", json={
            "map_id": "copy", "name": "副本", "activate": False,
        })).raise_for_status().json()
        assert clone["map_id"] == "copy" and clone["name"] == "副本"
        assert (await platform.get("/api/maps/active")).json() is None
        imported = (await platform.post("/api/maps/import_from_sim")).raise_for_status().json()
        assert (await platform.get("/api/maps/active")).json() == imported
        assert (await platform.post("/api/maps/import_from_sim")).raise_for_status().json() == imported

        for kind in ("rgb", "depth"):
            image = (await platform.get(f"/api/drones/uav_1/camera/{kind}")).raise_for_status()
            assert image.headers["content-type"] == "image/jpeg" and image.content.startswith(b"\xff\xd8")
        info = (await platform.get("/api/drones/uav_1/camera/info")).raise_for_status().json()
        assert (info["cx"], info["cy"], info["pitch_deg"]) == (80, 60, 45)
        assert info["fx"] == info["fy"] > 0 and info["timestamp"] > 0
        assert (await platform.get("/api/drones/uav_2/camera/rgb")).status_code == 404
        assert (await platform.get("/api/drones/uav_1/camera/thermal")).status_code == 422
        (await platform.post("/api/drones/uav_1/recover", json={"action": "standby"})).raise_for_status()

        body = {
            "drone_ids": ["uav_1"], "task_plugin_id": "search_and_inspect",
            "task_config": {"search_polygon": [[0.5, -1.1], [8.5, -1.1], [8.5, 5.1], [0.5, 5.1]]},
            "planner_plugin_id": "fov_obstacle_planner",
            "planner_config": {"overlap_ratio": 0.12, "speed": 4.0},
        }
        precheck = (await platform.post("/api/missions/validate", json=body)).raise_for_status().json()
        assert precheck["ok"] and precheck["mission"]["custom_params"]["obstacles"] == imported["obstacles"]
        response = await platform.post("/api/missions/start", json=body)
        assert response.status_code == 202, response.text
        run = app.state.platform.runs[response.json()["run_id"]]
        assert await asyncio.wait_for(run.task, 65) == "COMPLETED", (run.scheduler.failure_reason, run.scheduler.last_validation)
        assert run.mission.custom_params["obstacles"] == imported["obstacles"]
        graph = run.scheduler.active_graph
        assert graph and any(node.skill_name == "FOV_SEARCH_AREA" and node.status == "SUCCEEDED" for node in graph.nodes.values())
        world = await run.scheduler.world_store.snapshot()
        assert any(target.label == "red_ball" for target in world.targets.values())
        assert world.blackboard["map_obstacles"] == imported["obstacles"]
        footprint = world.blackboard["camera_footprints"]["uav_1"]
        assert not footprint or Polygon(footprint).is_valid
        assert world.blackboard["covered_cells"] and world.blackboard["coverage_cell_size_m"] == 0.5
        assert 0 < world.blackboard["visual_coverage_ratio"]["search_area"] <= 1
        scan = world.partial_progress["search_area"]
        width = fov_geometry(3, 60, 46.8, 45, 0.12).line_spacing
        assert scan.completed_steps > 2 * ceil(6.2 / width)
        wall = Polygon(next(obstacle["polygon"] for obstacle in imported["obstacles"]
                            if obstacle["obstacle_id"] == "north_wall")).buffer(0.8)
        xy = [(point.x, point.y) for point in scan.completed_waypoints]
        assert all(LineString((start, end)).disjoint(wall) for start, end in pairwise(xy) if start != end)

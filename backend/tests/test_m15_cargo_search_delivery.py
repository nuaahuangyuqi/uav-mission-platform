import asyncio
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack
from math import pi
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from shapely.geometry import Point, Polygon
from websockets.asyncio.client import connect

from test_e2e_decoupled_sim import ROOT, connect_drone, registry_for
from ump.core.clock import SimClock
from ump.core.models import DroneState, FleetTransform, FrameConfig, PointENU, WorldKB
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.main import app

SCENE = ROOT / "simulators/pybullet_multirotor_sim/scenes/cargo_search_delivery_40x40.json"
SEARCH_PRESET = SCENE.with_name("cargo_search_40x40.preset.json")


@pytest.mark.asyncio
@pytest.mark.parametrize("monitor_ids", [
    ("virtual_target_and_battery",),
    ("cargo_delivery_monitor",),
    ("cargo_delivery_monitor", "virtual_target_and_battery"),
])
async def test_drop_zone_observations_from_different_views_share_one_marker(monitor_ids: tuple[str, ...]) -> None:
    clock = SimClock()
    registry = registry_for(clock)
    drones = {
        drone_id: DroneState(
            drone_id=drone_id, adapter_type="sim_drone_adapter", status="EXECUTING",
            pose=PointENU(x=0, y=0, z=6), battery_pct=100, last_heartbeat_ts=0,
        )
        for drone_id in ("uav_1", "uav_2")
    }
    world = WorldStore(clock, WorldKB(timestamp=0, elapsed_sec=0, drones=drones))
    monitors = []
    for monitor_id in monitor_ids:
        plugin = registry.get(monitor_id).plugin
        config = {"enable_rgbd": True} if monitor_id == "virtual_target_and_battery" else {}
        monitors.append((plugin, plugin.get_config_model()(vision_merge_radius=0.75, **config)))

    async def observe(drone_id: str, label: str, x: float, y: float) -> list[str]:
        packet = {
            "type": "vision_detection", "label": label, "pose": {"x": x, "y": y, "z": 0.02},
            "confidence": 0.9, "pixel_area": 80,
        }
        ids = []
        for monitor, options in monitors:
            delta, events = await monitor.on_payload_packet(drone_id, packet, await world.snapshot(), options)
            if delta is not None:
                await world.apply_delta(delta)
            ids.extend(event.payload["target_id"] for event in events)
        return ids

    # 回放原日志里被重复标成四个目标的东侧观测，交替用两架机上报。
    detected = await observe("uav_1", "drop_zone", 12.915, 11.611)
    assert len(detected) == 1
    assert not await observe("uav_2", "drop_zone", 13.662, 11.360)
    assert not await observe("uav_1", "drop_zone", 12.340, 12.390)
    assert not await observe("uav_2", "drop_zone", 13.369, 12.562)
    detected += await observe("uav_2", "drop_zone", -12.868, 11.965)
    assert len(detected) == 2
    assert set((await world.snapshot()).targets) == set(detected)

    if "virtual_target_and_battery" in monitor_ids:
        assert len(await observe("uav_1", "red_ball", 0.0, 0.0)) == 1
        assert len(await observe("uav_2", "red_ball", 0.8, 0.0)) == 1


def test_central_search_preset_can_approach_edges_from_outside() -> None:
    scene = json.loads(SCENE.read_text(encoding="utf-8"))
    setup = json.loads(SEARCH_PRESET.read_text(encoding="utf-8"))["setup"]
    registry = registry_for(SimClock())
    frame = FrameConfig.model_validate(scene["frame"])
    task = registry.get(setup["task_plugin_id"]).plugin
    planner = registry.get(setup["planner_plugin_id"]).plugin
    mission = task.compile_task(task.get_config_model()(**setup["task_config"]), frame, setup["drone_ids"])
    mission.custom_params["obstacles"] = scene["obstacles"]
    (drone_id,) = mission.assigned_drone_ids
    home = PointENU(x=0, y=-16, z=0)
    drone = DroneState(
        drone_id=drone_id, adapter_type="test", status="IDLE", pose=home, home_pose=home,
        battery_pct=100, capabilities=["TAKEOFF", "GOTO", "HOVER", "RTL", "LAND"],
        payloads=["rgbd_camera"], last_heartbeat_ts=0,
    )
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones={drone_id: drone})
    graph = planner.plan(mission, kb, planner.get_config_model()(**setup["planner_config"]))
    (search,) = (node for node in graph.nodes.values() if node.skill_name == "FOV_SEARCH_AREA")
    fence = Polygon(search.skill_params["geofence_polygon"])
    task_area = Polygon(search.skill_params["polygon"])
    assert fence.bounds == (-40, -40, 40, 40)
    assert task_area.bounds == (-20, -20, 20, 20)
    skill = registry.get_skill("FOV_SEARCH_AREA")
    route = skill.compile_fallback(search.skill_params, drone)
    points = [Point(step["params"]["x"], step["params"]["y"]) for step in route]
    assert min(point.x for point in points) < -20 and max(point.x for point in points) > 20
    assert all(fence.covers(point) for point in points)
    assert Validator(registry).validate_graph(graph, frame, kb, mission=mission).ok


@pytest_asyncio.fixture
async def cargo_sim(tmp_path: Path, request: pytest.FixtureRequest) -> AsyncIterator[httpx.AsyncClient]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    log_path = tmp_path / "pybullet.log"
    ids, payloads = getattr(request, "param", ("uav_1", {}))
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "pybullet_sim", "--scene", str(SCENE), "--port", str(port),
             "--drones", ids, "--drone-payloads", json.dumps(payloads)],
            cwd=tmp_path, stdout=log, stderr=subprocess.STDOUT,
        )
        try:
            async with httpx.AsyncClient(base_url=f"http://127.0.0.1:{port}", timeout=2, trust_env=False) as client:
                for _ in range(100):
                    try:
                        if (await client.get("/drones")).is_success:
                            break
                    except httpx.TransportError:
                        if process.poll() is not None:
                            pytest.fail(log_path.read_text())
                    await asyncio.sleep(0.05)
                else:
                    pytest.fail(log_path.read_text())
                yield client
        finally:
            if process.poll() is None:
                process.terminate()
                try:
                    await asyncio.to_thread(process.wait, 4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    await asyncio.to_thread(process.wait, 2)


@pytest.mark.asyncio
@pytest.mark.parametrize("cargo_sim", [("uav_1,uav_2", {"uav_1": ["rgbd_camera", "cargo_dropper"]})], indirect=True)
async def test_platform_discovers_startup_payloads_read_only(
    cargo_sim: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    def states(rows: list[dict[str, Any]]) -> dict[str, tuple[list[str], bool]]:
        return {row["drone_id"]: (row["payloads"], "DROP_PAYLOAD" in row["capabilities"]) for row in rows}

    expected = {"uav_1": (["rgbd_camera", "cargo_dropper"], True), "uav_2": (["rgbd_camera"], False)}
    wire = (await cargo_sim.get("/drones")).raise_for_status().json()
    assert states(wire) == expected
    telemetry_url = str(cargo_sim.base_url.copy_with(scheme="ws", path="/ws/telemetry"))
    async with connect(telemetry_url, proxy=None) as ws:
        first = json.loads(await asyncio.wait_for(ws.recv(), timeout=2))
        assert states(first["drones"]) == expected

    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_PLUGINS_DIR", str(ROOT / "plugins"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_DB_PATH", str(tmp_path / "state.db"))
    monkeypatch.delenv("UMP_MAPS_DIR", raising=False)
    wire_requests: list[tuple[str, str]] = []
    send = httpx.AsyncClient.send

    async def track_wire(client: httpx.AsyncClient, request: httpx.Request, **kwargs: Any) -> httpx.Response:
        if request.url.netloc == cargo_sim.base_url.netloc:
            wire_requests.append((request.method, request.url.path))
        return await send(client, request, **kwargs)

    monkeypatch.setattr(httpx.AsyncClient, "send", track_wire)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        connection = {"base_url": str(cargo_sim.base_url)}
        response = await platform.post("/api/drones/connect", json={"drones": [
            # 旧档案里的配置键会被适配器忽略，执行端能力和起飞点以遥测为准。
            {"drone_id": "uav_1", "config": connection | {"payloads": [], "initial_pose": {"x": 30, "y": 0, "z": 0}}},
            {"drone_id": "uav_2", "config": connection},
        ]})
        response.raise_for_status()
        missing = await platform.post("/api/drones/connect", json={
            "drones": [{"drone_id": "missing", "config": connection}], "replace": True,
        })
        assert missing.status_code == 422
        assert missing.json() == {"detail": "执行端未找到无人机 missing"}
        connected = (await platform.get("/api/drones")).raise_for_status().json()
        assert states(connected) == expected
        assert [row["home_pose"] for row in connected] == [row["home_pose"] for row in wire]

    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        assert states((await platform.get("/api/drones")).raise_for_status().json()) == expected
    assert wire_requests == [("GET", "/drones")] * 5


@pytest.mark.asyncio
async def test_manual_simulator_drop_and_visual_observations_over_wire(cargo_sim: httpx.AsyncClient) -> None:
    clock = SimClock(1.0)
    world = WorldStore(clock)
    registry = registry_for(clock)
    entry = registry.get("cargo_delivery_monitor")
    monitor = entry.plugin
    options = monitor.get_config_model()(replan_on_detection=False)
    fields = entry.config_json_schema["properties"]
    assert set(fields) == {
        "target_label", "min_vision_confidence", "vision_merge_radius",
        "replan_on_detection", "low_battery_pct", "drone_ids",
    }
    assert all(field["title"] and field["description"] for field in fields.values())
    assert monitor.default_payload_config(frozenset({"rgbd_camera", "cargo_dropper"})) is None
    coverage = registry.get("virtual_target_and_battery").plugin
    coverage_options = coverage.get_config_model()()

    drone_id = "uav_1"
    scene_map = (await cargo_sim.get("/world/export_map")).raise_for_status().json()
    assert set(scene_map) == {"map_id", "name", "crs", "frame", "obstacles"}
    configured = (await cargo_sim.post("/drones/configure", json={"drones": [{
        "drone_id": drone_id, "payloads": ["rgbd_camera", "cargo_dropper"],
        "initial_pose": {"x": 13, "y": 8.5, "yaw": pi / 2},
    }]})).raise_for_status().json()
    assert "DROP_PAYLOAD" in configured[0]["capabilities"]
    frame = FrameConfig.model_validate({**scene_map["frame"], "fleet_transform": FleetTransform(offset_x=0.5)})
    seen = asyncio.Event()
    landed = asyncio.Event()
    detection_events = []
    landings = []

    async def on_packet(drone: str, packet: dict[str, Any]) -> None:
        snapshot = await world.snapshot()
        delta, events = await monitor.on_payload_packet(drone, packet, snapshot, options)
        if delta is not None:
            await world.apply_delta(delta)
        if packet["type"] == "camera_coverage":
            delta, _ = await coverage.on_payload_packet(drone, packet, snapshot, coverage_options)
            if delta is not None:
                await world.apply_delta(delta)
        detection_events.extend(events)
        if events:
            seen.set()
        if packet["type"] == "cargo_dropped":
            landings.append(packet)
            landed.set()

    async def progress(_: float) -> None:
        pass

    async with AsyncExitStack() as stack, asyncio.timeout(25):
        adapter = await connect_drone(stack, registry, str(cargo_sim.base_url), drone_id, clock, world, frame)
        adapter.bind_payload_handler(on_packet)
        assert (await adapter.execute_skill("takeoff", "TAKEOFF", {"altitude": 3.2}, progress))["status"] == "SUCCEEDED"
        await seen.wait()
        snapshot = await world.snapshot()
        (pad,) = snapshot.targets.values()
        assert pad.pose.x == pytest.approx(13.5, abs=0.15)
        assert not detection_events[0].trigger_replan and not pad.confirmed
        assert snapshot.blackboard["covered_cells"]

        # 操作员预先给定坐标，观测只用于核对地图显示。
        record = await adapter.execute_skill("operator-drop", "DROP_PAYLOAD", {
            "point": {"x": 13.5, "y": 12, "z": 2.5}, "duration": 0.4,
        }, progress)
        assert record["status"] == "SUCCEEDED", record
        await landed.wait()
        assert (await adapter.execute_skill("return-home", "RTL", {}, progress))["status"] == "SUCCEEDED"
        # HTTP 对账可能比 WebSocket 的首次地面状态早到。
        async with asyncio.timeout(2):
            while (await world.snapshot()).drones[drone_id].status != "IDLE":
                await asyncio.sleep(0.05)

    assert len(landings) == len(detection_events) == 1
    (packet,) = landings
    result = record["result"]
    assert result["in_drop_zone"] and result["zone_id"] == "east_court_pad"
    assert result["landing_pose"]["x"] == pytest.approx(13.5, abs=0.18)
    assert packet["pose"] == result["landing_pose"] and packet["drop_pose"] == result["drop_pose"]
    snapshot = await world.snapshot()
    assert snapshot.targets[pad.target_id].confirmed
    assert snapshot.blackboard["cargo_drops"][drone_id]["landing_pose"] == result["landing_pose"]
    assert snapshot.drones[drone_id].status == "IDLE"


@pytest.mark.asyncio
@pytest.mark.parametrize("cargo_sim", [("uav_1,uav_2", {})], indirect=True)
async def test_platform_dispatches_explicit_drop_payload_to_both_simulated_drones(
    cargo_sim: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    setup = json.loads(SCENE.with_name("cargo_drop_dual_operator.preset.json").read_text(encoding="utf-8"))["setup"]
    (await cargo_sim.post("/drones/configure", json={"replace": True, "drones": [
        {"drone_id": name, "initial_pose": {"x": 0, "y": y}, "payloads": ["rgbd_camera", "cargo_dropper"]}
        for name, y in zip(setup["drone_ids"], (-16, 22), strict=True)
    ]})).raise_for_status()

    monkeypatch.setenv("UMP_SIM_BASE_URL", str(cargo_sim.base_url))
    monkeypatch.setenv("UMP_DEFAULT_DRONES", ",".join(setup["drone_ids"]))
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_DB_PATH", ":memory:")
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        (await platform.post("/api/maps/import_from_sim")).raise_for_status()
        response = await platform.post("/api/missions/start", json=setup)
        assert response.status_code == 202, response.text
        run = app.state.platform.runs[response.json()["run_id"]]
        assert await asyncio.wait_for(run.task, 35) == "COMPLETED", run.scheduler.failure_reason
        graph = run.scheduler.active_graph
        for name in setup["drone_ids"]:
            nodes = [node for node in graph.nodes.values() if node.drone_id == name]
            assert [node.skill_name for node in nodes] == ["TAKEOFF", "DROP_PAYLOAD", "RTL"]
            assert all(node.status == "SUCCEEDED" for node in nodes)
        snapshot = await run.scheduler.world_store.snapshot()
        landings = snapshot.blackboard["cargo_drops"]
        assert set(landings) == set(setup["drone_ids"])
        for name, y in zip(setup["drone_ids"], (-14, 20), strict=True):
            assert landings[name]["landing_pose"]["y"] == pytest.approx(y, abs=0.25)
            assert landings[name]["landing_pose"]["z"] == pytest.approx(0.075, abs=0.02)


def test_cargo_search_delivery_plugins_partition_and_single_sortie_replan() -> None:
    scene = json.loads(SCENE.read_text(encoding="utf-8"))
    registry = registry_for(SimClock())
    task_entry = registry.get("cargo_search_delivery")
    planner_entry = registry.get("cargo_search_delivery_planner")
    assert all(field["title"] for field in task_entry.config_json_schema["properties"].values())
    assert all(field["title"] for field in planner_entry.config_json_schema["properties"].values())
    assert any(p.manifest.id == "cargo_search_delivery_planner" for p in registry.planners_for_task("cargo_search_delivery"))

    frame = FrameConfig.model_validate(scene["frame"])
    task_cfg = task_entry.plugin.get_config_model()(
        search_polygon=[(-20, -20), (20, -20), (20, 20), (-20, 20)],
        search_altitude=3.5,
        drop_altitude=2.5,
    )
    mission = task_entry.plugin.compile_task(task_cfg, frame, ["uav_1", "uav_2"])
    mission.custom_params["obstacles"] = scene["obstacles"]
    drones = {
        "uav_1": DroneState(
            drone_id="uav_1", adapter_type="test", status="IDLE", pose=PointENU(x=-10, y=-16, z=0),
            home_pose=PointENU(x=-10, y=-16, z=0), battery_pct=100,
            capabilities=["TAKEOFF", "GOTO", "HOVER", "RTL", "LAND", "DROP_PAYLOAD"],
            payloads=["rgbd_camera", "cargo_dropper"], last_heartbeat_ts=0,
        ),
        "uav_2": DroneState(
            drone_id="uav_2", adapter_type="test", status="IDLE", pose=PointENU(x=10, y=-16, z=0),
            home_pose=PointENU(x=10, y=-16, z=0), battery_pct=100,
            capabilities=["TAKEOFF", "GOTO", "HOVER", "RTL", "LAND", "DROP_PAYLOAD"],
            payloads=["rgbd_camera", "cargo_dropper"], last_heartbeat_ts=0,
        ),
    }
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones=drones)
    planner_cfg = planner_entry.plugin.get_config_model()(takeoff_altitude=3.5, speed=4.0, drop_hover_sec=0.5)
    graph = planner_entry.plugin.plan(mission, kb, planner_cfg)
    search_nodes = [node for node in graph.nodes.values() if node.skill_name == "FOV_SEARCH_AREA"]
    assert len(search_nodes) == 2
    assert {node.drone_id for node in search_nodes} == {"uav_1", "uav_2"}
    assert Validator(registry).validate_graph(graph, frame, kb, mission=mission).ok

    # 模拟 uav_2 飞行中视觉发现东院投放区 -> 抢占并插入避障转场 + DROP_PAYLOAD + RTL。
    from ump.core.models import DiscoveredTarget, SystemEvent

    target = DiscoveredTarget(
        target_id="dz-east", label="drop_zone", pose=PointENU(x=13.0, y=12.0, z=0.02),
        confidence=0.92, discovered_by="uav_2", timestamp=12.0,
    )
    in_flight = kb.model_copy(deep=True, update={
        "drones": {
            **drones,
            "uav_2": drones["uav_2"].model_copy(update={"status": "EXECUTING", "pose": PointENU(x=13.0, y=8.5, z=3.5)}),
        },
        "targets": {target.target_id: target},
    })
    for node in graph.nodes.values():
        if node.drone_id == "uav_2" and node.skill_name == "FOV_SEARCH_AREA":
            node.status = "RUNNING"
        elif node.drone_id == "uav_2" and node.skill_name == "TAKEOFF":
            node.status = "SUCCEEDED"
    event = SystemEvent(
        event_id="ev-1", event_type="TARGET_DETECTED", source=target.target_id, timestamp=12.0,
        trigger_replan=True, payload={"target_id": target.target_id, "drone_id": "uav_2", "label": "drop_zone"},
    )
    patch = planner_entry.plugin.replan(mission, in_flight, event, graph, planner_cfg)
    assert patch is not None
    assert patch.cancel_drone_ids == ["uav_2"]
    drop_nodes = [node for node in patch.upsert_nodes if node.skill_name == "DROP_PAYLOAD"]
    assert len(drop_nodes) == 1
    assert drop_nodes[0].drone_id == "uav_2"
    assert drop_nodes[0].item_id == "drop:dz-east"
    assert [node.skill_name for node in patch.upsert_nodes][-2:] == ["DROP_PAYLOAD", "RTL"] or (
        patch.upsert_nodes[-1].skill_name == "RTL" and any(n.skill_name == "DROP_PAYLOAD" for n in patch.upsert_nodes)
    )

    # 单架次验证：若同一无人机已完成一次投放，再发现新投放区时不得重复指派给 uav_2，而是派给未投放的 uav_1。
    for node in patch.upsert_nodes:
        graph.nodes[node.node_id] = node
    target2 = DiscoveredTarget(
        target_id="dz-west", label="drop_zone", pose=PointENU(x=-13.0, y=12.0, z=0.02),
        confidence=0.91, discovered_by="uav_2", timestamp=20.0,
    )
    in_flight2 = in_flight.model_copy(deep=True, update={"targets": {target.target_id: target, target2.target_id: target2}})
    event2 = SystemEvent(
        event_id="ev-2", event_type="TARGET_DETECTED", source=target2.target_id, timestamp=20.0,
        trigger_replan=True, payload={"target_id": target2.target_id, "drone_id": "uav_2", "label": "drop_zone"},
    )
    patch2 = planner_entry.plugin.replan(mission, in_flight2, event2, graph, planner_cfg)
    assert patch2 is not None
    drop_nodes2 = [node for node in patch2.upsert_nodes if node.skill_name == "DROP_PAYLOAD"]
    assert len(drop_nodes2) == 1 and drop_nodes2[0].drone_id == "uav_1"


@pytest.mark.asyncio
async def test_auto_visual_search_and_single_sortie_drop_e2e(
    cargo_sim: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    # uav_1 在东侧院落附近起飞并搜索东院片区：视觉发现隐藏投放区后自动抢占、绕障飞抵、切绳落地并返航。
    (await cargo_sim.post("/drones/configure", json={"replace": True, "drones": [{
        "drone_id": "uav_1",
        "initial_pose": {"x": 13.0, "y": 8.5, "yaw": pi / 2},
        "payloads": ["rgbd_camera", "cargo_dropper"],
    }]})).raise_for_status()

    monkeypatch.setenv("UMP_SIM_BASE_URL", str(cargo_sim.base_url))
    monkeypatch.setenv("UMP_DEFAULT_DRONES", "uav_1")
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_DB_PATH", ":memory:")

    setup = {
        "drone_ids": ["uav_1"],
        "task_plugin_id": "cargo_search_delivery",
        "task_config": {
            "search_polygon": [[9.0, 9.0], [17.0, 9.0], [17.0, 16.0], [9.0, 16.0]],
            "search_altitude": 3.5,
            "drop_altitude": 2.5,
            "target_label": "drop_zone",
            "min_target_confidence": 0.55,
            "required_payloads": ["rgbd_camera", "cargo_dropper"],
        },
        "planner_plugin_id": "cargo_search_delivery_planner",
        "planner_config": {"takeoff_altitude": 3.5, "speed": 4.0, "drop_hover_sec": 0.4},
        "monitors": [
            {"plugin_id": "cargo_delivery_monitor", "config": {"replan_on_detection": True}},
            {"plugin_id": "virtual_target_and_battery", "config": {"enable_rgbd": False, "low_battery_pct": 0}},
        ],
        "items": [],
    }
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        (await platform.post("/api/maps/import_from_sim")).raise_for_status()
        response = await platform.post("/api/missions/start", json=setup)
        assert response.status_code == 202, response.text
        run = app.state.platform.runs[response.json()["run_id"]]
        assert await asyncio.wait_for(run.task, 45) == "COMPLETED", run.scheduler.failure_reason

        graph = run.scheduler.active_graph
        assert graph is not None
        drop_nodes = [node for node in graph.nodes.values() if node.skill_name == "DROP_PAYLOAD"]
        assert len(drop_nodes) == 1
        assert drop_nodes[0].status == "SUCCEEDED"
        assert any(node.skill_name == "RTL" and node.status == "SUCCEEDED" for node in graph.nodes.values())

        snapshot = await run.scheduler.world_store.snapshot()
        assert snapshot.targets, "应已通过视觉发现隐藏投放区"
        assert all(target.confirmed for target in snapshot.targets.values())
        drop_record = snapshot.blackboard["cargo_drops"]["uav_1"]
        assert drop_record["in_drop_zone"] is True
        assert drop_record["zone_id"] == "east_court_pad"
        assert drop_record["landing_pose"]["z"] == pytest.approx(0.075, abs=0.03)

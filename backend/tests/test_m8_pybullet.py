import asyncio
import json
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from importlib.util import find_spec
from math import hypot, pi
from pathlib import Path
from typing import Any

import httpx
import pytest
import pytest_asyncio
from websockets.asyncio.client import connect

from ump.main import app

pytestmark = [
    pytest.mark.asyncio,
    pytest.mark.skipif(find_spec("pybullet_sim") is None, reason="需要单独安装 PyBullet 仿真器"),
]


@pytest_asyncio.fixture
async def bullet(tmp_path: Path) -> AsyncIterator[httpx.AsyncClient]:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    log_path = tmp_path / "pybullet.log"
    with log_path.open("wb") as log:
        process = subprocess.Popen(
            [sys.executable, "-m", "pybullet_sim", "--port", str(port)],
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


async def test_pybullet_wire_camera_and_occlusion(bullet: httpx.AsyncClient) -> None:
    drone = "/drones/uav_1"

    async def post(path: str, body: dict[str, Any]) -> Any:
        response = await bullet.post(path, json=body)
        assert response.is_success, response.text
        return response.json()

    async def execute(cmd_id: str, skill: str, **params: float) -> dict[str, Any]:
        return await post(f"{drone}/skill/execute", {"cmd_id": cmd_id, "skill_name": skill, "params": params})

    async def terminal(cmd_id: str) -> dict[str, Any]:
        async with asyncio.timeout(6):
            while True:
                response = await bullet.get(f"{drone}/skills/{cmd_id}")
                status = response.raise_for_status().json()
                if status["status"] != "RUNNING":
                    return status
                await asyncio.sleep(0.05)

    async def fresh_packets() -> list[dict[str, Any]]:
        url = str(bullet.base_url.copy_with(scheme="ws", path="/ws/telemetry"))
        async with connect(url, proxy=None) as ws:
            initial = json.loads(await ws.recv())
            packets = []
            async with asyncio.timeout(2):
                while True:
                    frame = json.loads(await ws.recv())
                    assert frame["time_scale"] == 1.0
                    packets.extend(entry["packet"] for entry in frame["payload_packets"]
                                   if entry["drone_id"] == "uav_1" and entry["packet"]["type"] == "vision_detection")
                    if frame["sim_time"] - initial["sim_time"] > 0.45:
                        return packets

    specs = await post("/drones/configure", {"replace": True, "drones": [
        {"drone_id": "uav_1", "initial_pose": {"x": 5, "y": 1.8, "yaw": pi / 2}},
    ]})
    assert [entry["drone_id"] for entry in specs] == ["uav_1"]
    assert "rgbd_camera" in specs[0]["payloads"]
    assert (await execute("takeoff", "TAKEOFF", altitude=3))["status"] == "RUNNING"
    assert (await terminal("takeoff"))["status"] == "SUCCEEDED"
    assert (await execute("already-airborne", "TAKEOFF", altitude=3))["status"] == "SUCCEEDED"
    assert await fresh_packets() == []

    await execute("collision", "GOTO", x=5, y=6, z=2)
    assert (await terminal("collision"))["error"] == "碰撞"
    await execute("hold", "HOVER", duration=4)
    assert await post(f"{drone}/skill/cancel", {"cmd_id": "hold"}) == {
        "cancelled": True, "drone_status": "HOVERING",
    }
    assert (await execute("hold", "LAND"))["status"] == "PREEMPTED"
    await execute("land", "LAND")
    assert (await terminal("land"))["result"]["pose"]["z"] == 0

    await post(f"{drone}/configure", {"initial_pose": {"x": 5, "y": 8.5, "yaw": -pi / 2}})
    await execute("north", "TAKEOFF", altitude=3)
    assert (await terminal("north"))["status"] == "SUCCEEDED"
    packets = await fresh_packets()
    assert packets and all(packet["label"] == "red_ball" and packet["pixel_area"] > 12 for packet in packets)
    point = packets[0]["pose"]
    assert hypot(point["x"] - 5, point["y"] - 5.6) < 0.35
    assert 0 < point["z"] < 0.65
    for channel in ("rgb", "depth"):
        response = await bullet.get(f"{drone}/camera/{channel}")
        assert response.headers["content-type"] == "image/jpeg"
        assert response.content.startswith(b"\xff\xd8")
    info = (await bullet.get(f"{drone}/camera/info")).json()
    assert (info["width"], info["height"], info["hfov_deg"], info["pitch_deg"]) == (160, 120, 60, 45)
    await execute("hold-north", "HOVER", duration=4)
    assert await post(f"{drone}/emergency_stop", {"mode": "RTL"}) == {"accepted": True}
    assert (await terminal("hold-north"))["status"] == "PREEMPTED"
    state = (await bullet.get("/drones")).json()[0]
    assert state["status"] == "RTL"
    assert (await terminal(state["active_cmd_id"]))["result"]["pose"]["z"] == 0


@pytest.mark.parametrize("visual_inspection", [False, True], ids=["automatic-map-marker", "inspection"])
async def test_pybullet_map_and_real_detection(
    bullet: httpx.AsyncClient, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, visual_inspection: bool,
) -> None:
    world = (await bullet.get("/world/export_map")).raise_for_status().json()
    assert set(world) == {"map_id", "name", "crs", "frame", "obstacles"}
    assert world["crs"] == "ENU"
    assert len(world["obstacles"]) == 3
    assert world["frame"]["geofence_polygon"] == [[-24, -24], [24, -24], [24, 24], [-24, 24]]
    scene = tmp_path / "private-scene.json"
    scene.write_text(json.dumps(world | {"targets": [{"x": 5, "y": -1}]}), encoding="utf-8")
    path = tmp_path / "map.json"
    await asyncio.to_thread(
        subprocess.run, [sys.executable, "-m", "pybullet_sim", "--scene", str(scene), "--export-map", str(path)],
        cwd=tmp_path, check=True, capture_output=True, timeout=5,
    )
    assert json.loads(path.read_text()) == world
    (await bullet.post("/drones/uav_1/configure", json={
        "initial_pose": {"x": 0, "y": -2.8, "yaw": pi / 2},
    })).raise_for_status()

    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    monkeypatch.setenv("UMP_SIM_BASE_URL", str(bullet.base_url))
    monkeypatch.setenv("UMP_DEFAULT_DRONES", "uav_1,uav_2")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.delenv("UMP_MAPS_DIR", raising=False)
    async with app.router.lifespan_context(app), httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://ump.test",
    ) as platform:
        imported = (await platform.post("/api/maps/import", json=world)).raise_for_status().json()
        assert imported["frame"]["no_fly_zones"] == []
        assert imported["obstacles"] == world["obstacles"]
        (await platform.post(f"/api/maps/{world['map_id']}/activate")).raise_for_status()
        body = {
            "drone_ids": ["uav_1"],
            "task_plugin_id": "search_and_inspect",
            "task_config": {"search_polygon": [[0, -2], [6, -2], [6, 0.9], [0, 0.9]]},
            "planner_plugin_id": "greedy_event_planner",
            "planner_config": {"line_spacing": 1.8, "speed": 2.8, "hover_sec": 0.25},
        }
        if visual_inspection:
            body["monitors"] = [{"plugin_id": "virtual_target_and_battery", "config": {"enable_rgbd": True}}]
            body["task_config"]["required_payloads"] = ["rgbd_camera"]
        else:
            oversized_frame = {
                **imported["frame"], "geofence_polygon": [[-36, -36], [36, -36], [36, 36], [-36, 36]],
            }
            oversized = {
                **body,
                "frame": oversized_frame,
                "task_config": {"search_polygon": [[0, -29], [6, -29], [6, 0.9], [0, 0.9]]},
            }
            blocked = await platform.post("/api/missions/start", json=oversized)
            assert blocked.status_code == 422
            assert any(issue["code"] == "OUTSIDE_OPERATING_GEOFENCE" and issue["location"] == "search_area"
                       for issue in blocked.json()["detail"]["issues"])
            shifted = {
                **oversized,
                "frame": {**oversized_frame, "fleet_transform": {"offset_y": -6}},
            }
            assert (await platform.post("/api/missions/validate", json=shifted)).raise_for_status().json()["ok"]
        response = await platform.post("/api/missions/start", json=body)
        assert response.status_code == 202, response.text
        run = app.state.platform.runs[response.json()["run_id"]]
        # 真实飞控在每段末尾减速判稳，并以实际触地作为返航终点。
        completed = await asyncio.wait_for(run.task, timeout=45)
        assert completed == "COMPLETED", (run.scheduler.failure_reason, run.scheduler.last_validation)
        kb = await run.scheduler.world_store.snapshot()
        (target,) = kb.targets.values()
        assert target.label == "red_ball" and target.discovered_by == "uav_1"
        assert target.requires_inspection == target.confirmed == visual_inspection
        assert hypot(target.pose.x - 5, target.pose.y + 1) < 0.35
        assert kb.area_coverage_ratio["search_area"] == 1
        graph = run.scheduler.active_graph
        preempted = any(node.skill_name == "PATROL_AREA" and node.status == "PREEMPTED" for node in graph.nodes.values())
        assert preempted == visual_inspection

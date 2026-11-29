from pathlib import Path
from queue import Empty, Queue
from threading import Thread
from typing import Any

import pytest
from starlette.websockets import WebSocketDisconnect
from fastapi.testclient import TestClient

from test_e2e_decoupled_sim import ROOT, simulator
from ump.main import app


def mission_body() -> dict[str, Any]:
    return {
        "frame": {"geofence_polygon": [[-1, -2], [12, -2], [12, 7], [-1, 7]]},
        "drone_ids": ["uav_1", "uav_2"],
        "task_plugin_id": "search_and_inspect",
        "task_config": {
            "search_polygon": [[0, 0], [7, 0], [7, 5], [0, 5]], "search_altitude": 1,
            "inspection_points": [{"x": 9, "y": 4, "z": 1}],
        },
        "planner_plugin_id": "greedy_event_planner",
        "planner_config": {"takeoff_altitude": 1, "line_spacing": 1, "speed": 1, "hover_sec": 2},
        "monitors": [],
    }


@pytest.fixture(scope="module")
def live_sim(tmp_path_factory: pytest.TempPathFactory) -> Any:
    import asyncio

    urls: Queue[Any] = Queue()
    directory = tmp_path_factory.mktemp("sim-api")

    async def serve() -> None:
        async with simulator(5.0, directory) as (url, _):
            loop = asyncio.get_running_loop()
            stopped = asyncio.Event()
            urls.put((url, lambda: loop.call_soon_threadsafe(stopped.set)))
            await stopped.wait()

    def run() -> None:
        try:
            asyncio.run(serve())
        except (OSError, RuntimeError, pytest.fail.Exception) as exc:
            urls.put(exc)

    thread = Thread(target=run, daemon=True)
    thread.start()
    result = urls.get(timeout=8)
    if isinstance(result, BaseException):
        raise result
    url, stop = result
    try:
        yield url
    finally:
        stop()
        thread.join(timeout=5)
        assert not thread.is_alive()


@pytest.fixture
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_PLUGINS_DIR", str(ROOT / "plugins"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_DEFAULT_DRONES", "uav_1,uav_2")
    monkeypatch.setenv("UMP_SIM_PLUGIN_ID", "sim_drone_adapter")


def test_plugin_schema_discovery(
    settings: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    directory = tmp_path / "custom_planner"
    directory.mkdir()
    (directory / "plugin.yaml").write_text(
        'id: custom_planner\nname: Custom Planner\ncategory: planner\nentry_point: "plugin:CustomPlanner"\n',
        encoding="utf-8",
    )
    (directory / "plugin.py").write_text(
        """
from typing import Literal
from pydantic import BaseModel
from ump.core.models import PlanGraph
from ump.interfaces import PlannerPlugin

class Options(BaseModel):
    beam_width: int = 4
    strategy: Literal["shortest", "balanced"] = "balanced"

class CustomPlanner(PlannerPlugin):
    def get_config_model(self):
        return Options

    def plan(self, mission, kb, config):
        return PlanGraph(plan_id="custom")

    def replan(self, mission, kb, event, active_graph, config):
        return None
""",
        encoding="utf-8",
    )
    monkeypatch.setenv("UMP_PLUGINS_DIR", str(tmp_path))
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    with TestClient(app) as client:
        response = client.get("/api/plugins")
        assert response.status_code == 200
        manifest, = response.json()["planner"]
        assert manifest["id"] == "custom_planner"
        properties = manifest["config_json_schema"]["properties"]
        assert properties["beam_width"]["default"] == 4
        assert properties["strategy"]["enum"] == ["shortest", "balanced"]


def test_precheck_blocks_outside_and_reports_skill_mapping(
    settings: None, monkeypatch: pytest.MonkeyPatch, live_sim: str,
) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_SIM_BASE_URL", live_sim)
    with TestClient(app) as client:
        assert client.get("/api/drones").json() == []
        connected = client.post("/api/drones/connect", json={})
        assert connected.status_code == 200
        assert len(connected.json()) == 2

        invalid = mission_body()
        invalid["task_config"]["search_polygon"][2] = [16, 5]
        check = client.post("/api/missions/validate", json=invalid)
        assert check.status_code == 200 and not check.json()["ok"]
        assert "OUTSIDE_GEOFENCE" in {issue["code"] for issue in check.json()["issues"]}
        assert client.post("/api/missions/start", json=invalid).status_code == 422

        valid = client.post("/api/missions/validate", json=mission_body())
        assert valid.status_code == 200 and valid.json()["ok"]
        assert valid.json()["mission"]["assigned_drone_ids"] == ["uav_1", "uav_2"]
        assert valid.json()["skill_mapping"]["uav_1"]["PATROL_AREA"] == "fallback"


def receive_until(socket: Any, predicate: Any, timeout: float = 6) -> dict[str, Any]:
    result: Queue[Any] = Queue()

    def read() -> None:
        try:
            while True:
                frame = socket.receive_json()
                if predicate(frame):
                    result.put(frame)
                    return
        except (AssertionError, RuntimeError, ValueError, WebSocketDisconnect) as exc:
            result.put(exc)

    Thread(target=read, daemon=True).start()
    try:
        frame = result.get(timeout=timeout)
    except Empty:
        pytest.fail("等待目标 WebSocket 帧超时")
    if isinstance(frame, BaseException):
        raise frame
    assert set(frame) == {"type", "timestamp", "data"}
    return frame


def test_rest_websocket_injection_preemption_and_stop(
    settings: None, monkeypatch: pytest.MonkeyPatch, live_sim: str,
) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    monkeypatch.setenv("UMP_SIM_BASE_URL", live_sim)
    with TestClient(app) as client:
        fleet = client.get("/api/drones").json()
        assert {drone["drone_id"]: drone["status"] for drone in fleet} == {"uav_1": "IDLE", "uav_2": "IDLE"}
        start = client.post("/api/missions/start", json=mission_body())
        assert start.status_code == 202, start.text
        run_id = start.json()["run_id"]
        assert client.post("/api/missions/start", json=mission_body()).status_code == 409
        assert client.post("/api/drones/uav_1/recover", json={"action": "standby"}).status_code == 409
        with client.websocket_connect(f"/ws/missions/{run_id}") as ws:
            receive_until(ws, lambda frame: frame["type"] == "world_snapshot")
            before = receive_until(ws, lambda frame: frame["type"] == "plan_graph" and any(
                node["skill_name"] == "PATROL_AREA" and node["status"] == "RUNNING"
                for node in frame["data"]["nodes"].values()
            ))
            survey, = [node for node in before["data"]["nodes"].values() if node["skill_name"] == "PATROL_AREA"]
            assert survey["drone_id"] == "uav_1"
            response = client.post(f"/api/missions/{run_id}/inject_event", json={
                "event_type": "TARGET_DETECTED", "timestamp": 0,
                "payload": {"target_id": "manual-1", "point": {"x": 0.2, "y": 0.5, "z": 1}},
            })
            assert response.status_code == 202, response.text
            assert response.json()["event"]["timestamp"] > 0
            seen = set()

            def replanned(frame: dict[str, Any]) -> bool:
                if frame["type"] == "event" and frame["data"]["event_type"] == "TARGET_DETECTED":
                    seen.add("event")
                if frame["type"] == "world_snapshot" and "manual-1" in frame["data"]["targets"]:
                    assert frame["data"]["targets"]["manual-1"]["confirmed"] is False or "world" in seen
                    seen.add("world")
                if frame["type"] == "plan_graph":
                    nodes = frame["data"]["nodes"]
                    if nodes[survey["node_id"]]["status"] == "PREEMPTED" and any(
                        node["item_id"] == "target:manual-1" and node["skill_name"] == "INSPECT_POINT"
                        and node["drone_id"] == "uav_1" for node in nodes.values()
                    ):
                        seen.add("graph")
                return seen == {"event", "world", "graph"}

            receive_until(ws, replanned)
            assert client.post(f"/api/missions/{run_id}/stop", json={"mode": "HOVER"}).status_code == 202
            stopped = receive_until(ws, lambda frame: frame["type"] == "log" and frame["data"]["finished"])
            assert stopped["data"]["state"] == "ABORTED"
            receive_until(ws, lambda frame: frame["type"] == "world_snapshot" and all(
                drone["status"] in {"IDLE", "HOVERING"} for drone in frame["data"]["drones"].values()
            ))
        info = client.get(f"/api/missions/{run_id}").json()
        assert info["state"] == "ABORTED" and "急停" in info["failure_reason"]
        assert {drone["status"] for drone in client.get("/api/drones").json()} <= {"IDLE", "HOVERING"}

        before = next(drone for drone in client.get("/api/drones").json() if drone["drone_id"] == "uav_1")
        assert before["status"] == "HOVERING"
        client.post("/api/drones/uav_1/recover", json={"action": "standby"}).raise_for_status()
        after = next(drone for drone in client.get("/api/drones").json() if drone["drone_id"] == "uav_1")
        assert after["status"] == "HOVERING" and after["pose"] == before["pose"] and after["manual_standby"]
        next_mission = {**mission_body(), "drone_ids": ["uav_1"]}
        followup = client.post("/api/missions/start", json=next_mission).raise_for_status().json()["run_id"]
        with client.websocket_connect(f"/ws/missions/{followup}") as ws:
            frame = receive_until(ws, lambda message: message["type"] == "plan_graph" and any(
                node["skill_name"] == "PATROL_AREA" and node["status"] == "RUNNING"
                for node in message["data"]["nodes"].values()
            ))
            assert not any(
                node["drone_id"] == "uav_1" and node["skill_name"] == "TAKEOFF"
                for node in frame["data"]["nodes"].values()
            )
            client.post(f"/api/missions/{followup}/stop", json={"mode": "HOVER"}).raise_for_status()
            receive_until(ws, lambda message: message["type"] == "log" and message["data"]["finished"])
            client.post("/api/drones/uav_1/recover", json={"action": "RTL"}).raise_for_status()
            landed = receive_until(ws, lambda message: message["type"] == "world_snapshot"
                                   and message["data"]["drones"]["uav_1"]["status"] == "IDLE")
            drone = landed["data"]["drones"]["uav_1"]
            assert drone["pose"]["z"] == 0 and not drone["manual_standby"]

import asyncio
import json
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from shutil import copytree, ignore_patterns
from threading import Thread
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi.testclient import TestClient

import ump.main as platform_module
from test_scheduler import FakeDrone, graph, node, setup, trigger
from ump.api import ws_stream
from ump.api.missions_api import MissionRun
from ump.core.clock import MonotonicClock
from ump.core.models import GraphPatch
from ump.core.registry import PluginRegistry
from ump.main import Platform, app

DRONE_PLUGIN = """
from pydantic import BaseModel, ConfigDict

from test_scheduler import FakeDrone
from ump.core.models import PointENU

class Options(BaseModel):
    model_config = ConfigDict(extra="forbid")
    drone_id: str
    channel: int
    initial_pose: PointENU | None = None

class LocalDrone(FakeDrone):
    def __init__(self):
        super().__init__("local")

    def get_config_model(self):
        return Options

    def bind_telemetry(self, *, clock, world_store):
        self.clock = clock

    async def connect(self, config, frame):
        self.options, self.frame = config, frame
        self.drone_id = config.drone_id
        self.state = self.state.model_copy(update={
            "drone_id": self.drone_id, "last_heartbeat_ts": self.clock.now(),
        })

    async def execute_skill(self, cmd_id, skill_name, params, progress_cb):
        return {"status": "SUCCEEDED"}
"""


@pytest.fixture(autouse=True)
def settings(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_DB_PATH", ":memory:")
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_PLUGINS_DIR", str(tmp_path / "plugins"))
    monkeypatch.setenv("UMP_CLOCK_MODE", "sim")
    monkeypatch.delenv("UMP_MAPS_DIR", raising=False)


def manifest(root: Path, plugin_id: str, content: str) -> Path:
    path = root / plugin_id / "plugin.yaml"
    path.parent.mkdir(parents=True)
    path.write_text(f"id: {plugin_id}\n{content}", encoding="utf-8")
    return path


def add_local_drone(root: Path) -> None:
    path = manifest(root, "local_drone", "category: drone\nentry_point: plugin:LocalDrone\n")
    path.with_name("plugin.py").write_text(DRONE_PLUGIN, encoding="utf-8")


def connect_local(client: TestClient) -> None:
    client.post("/api/drones/connect", json={"replace": True, "drones": [{
        "drone_id": "local", "plugin_id": "local_drone", "config": {"channel": 7},
        "initial_pose": {"x": 1, "y": 1, "z": 0},
    }]}).raise_for_status()


def test_sqlite_restores_map_fleet_and_evicted_runs(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.delenv("UMP_DB_PATH")
    monkeypatch.setattr(platform_module, "MAX_RETAINED_RUNS", 1)
    plugin_root = tmp_path / "plugins"
    copytree(platform_module.ROOT / "plugins", plugin_root, ignore=ignore_patterns("__pycache__"))
    add_local_drone(plugin_root)
    map_dir = tmp_path / "maps"
    map_dir.mkdir()
    (map_dir / "field.json").write_text('{"name": "静态版本"}', encoding="utf-8")
    (map_dir / "static.json").write_text('{"name": "静态地图"}', encoding="utf-8")
    monkeypatch.setenv("UMP_MAPS_DIR", str(map_dir))
    transform = {"offset_x": 2, "offset_y": 1, "offset_z": 0, "yaw_offset": 0.2}
    mission = {
        "drone_ids": ["local"], "task_plugin_id": "search_and_inspect",
        "planner_plugin_id": "greedy_event_planner",
        "items": [{"item_id": "p", "kind": "point", "geometry": [{"x": 2, "y": 1, "z": 2}]}],
    }

    with TestClient(app) as client:
        connect_local(client)
        client.post("/api/maps/import?map_id=field&name=REST", json={"map_id": "source"}).raise_for_status()
        client.post("/api/maps/field/activate", json={"fleet_transform": transform}).raise_for_status()
        ids = []
        for _ in range(2):
            run_id = client.post("/api/missions/start", json=mission).raise_for_status().json()["run_id"]
            ids.append(run_id)
            assert client.portal.call(asyncio.wait_for, app.state.platform.runs[run_id].task, 2) == "COMPLETED"
            assert client.get(f"/api/missions/{run_id}").json()["state"] == "COMPLETED"
        assert list(app.state.platform.runs) == ids[1:]
        history = client.get(f"/api/missions/{ids[0]}").raise_for_status().json()
        assert history == {
            "run_id": ids[0], "state": "COMPLETED", "failure_reason": None,
            "active_graph": None, "validation": None,
        }

    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "1")
    with TestClient(app) as client:
        active = client.get("/api/maps/active").json()
        assert active["map_id"] == "field" and active["name"] == "REST"
        assert active["frame"]["fleet_transform"] == active["frame"]["mocap_transform"] == transform
        assert {entry["map_id"] for entry in client.get("/api/maps").json()} == {"field", "static"}
        adapter = app.state.platform.drones["local"]
        assert adapter.options.channel == 7 and adapter.options.initial_pose is None
        assert adapter.frame.fleet_transform.model_dump() == transform
        for run_id in ids:
            assert client.get(f"/api/missions/{run_id}").json() == history | {"run_id": run_id}
        assert client.get("/api/missions/missing").status_code == 404
    assert (tmp_path / "experiments" / "platform_state.db").is_file()


def test_bad_plugin_isolated_and_reported(tmp_path: Path) -> None:
    root = tmp_path / "plugins"
    broken = manifest(root, "broken", "category: skill\nruntime: http\n")
    add_local_drone(root)
    with pytest.raises(ValueError, match="仅 planner"):
        PluginRegistry().scan(root)

    with TestClient(app) as client:
        plugins = client.get("/api/plugins").json()
        local, = plugins["drone"]
        assert local["id"] == "local_drone"
        assert "endpoint" not in local and "timeout_sec" not in local
        connect_local(client)
        health = client.get("/api/healthz").raise_for_status().json()
        assert health == {
            "status": "degraded", "clock_mode": "sim", "online_drones": 1, "total_drones": 1,
            "active_run_id": None, "loaded_plugins": 1,
            "plugin_errors": [{
                "path": str(broken.resolve()), "plugin_id": "broken",
                "error": "ValueError: 仅 planner 类别支持 HTTP 运行时",
            }],
        }


@pytest.fixture
def remote_planner() -> Iterator[tuple[str, dict[str, Any], dict[str, dict[str, Any]]]]:
    schema = {"type": "object", "properties": {"width": {"type": "integer", "default": 3}}}
    requests: dict[str, dict[str, Any]] = {}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            assert self.path == "/schema"
            self.reply(schema)

        def do_POST(self) -> None:
            payload = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            requests[self.path] = payload
            if self.path == "/plan":
                self.reply(graph(node("first")).model_dump(mode="json"))
            else:
                assert self.path == "/replan"
                self.reply(GraphPatch(
                    base_version=payload["active_graph"]["version"],
                    upsert_nodes=[node("next", depends_on=("first",))],
                ).model_dump(mode="json"))

        def reply(self, data: dict[str, Any]) -> None:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(data).encode())

    with ThreadingHTTPServer(("127.0.0.1", 0), Handler) as server:
        thread = Thread(target=server.serve_forever, kwargs={"poll_interval": 0.02}, daemon=True)
        thread.start()
        try:
            yield f"http://127.0.0.1:{server.server_port}", schema, requests
        finally:
            server.shutdown()
            thread.join()


@pytest.mark.asyncio
async def test_http_planner_runs_initial_plan_and_replan(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
    remote_planner: tuple[str, dict[str, Any], dict[str, dict[str, Any]]],
) -> None:
    url, schema, requests = remote_planner
    monkeypatch.setenv("HTTP_PROXY", "http://127.0.0.1:1")
    monkeypatch.setenv("NO_PROXY", "")
    manifest(tmp_path / "plugins", "remote", f"category: planner\nruntime: http\nendpoint: {url}\n")
    with TestClient(app) as client:
        remote, = client.get("/api/plugins").json()["planner"]
        assert remote["runtime"] == "http" and remote["config_json_schema"] == schema
        registry = app.state.platform.registry
        planner = registry.get("remote").plugin

    drone = FakeDrone("a")
    scheduler, mission, clock = setup(tmp_path, drone, registry=registry)
    config = planner.get_config_model().model_validate({"width": 8})
    async with asyncio.timeout(3):
        run = asyncio.create_task(scheduler.run(mission, planner, config, run_id="remote"))
        first, _, _ = await drone.calls.get()
        await trigger(scheduler, clock)
        while "next" not in scheduler.active_graph.nodes:
            await asyncio.sleep(0.001)
        drone.finish(first)
        second, _, _ = await drone.calls.get()
        drone.finish(second)
        assert await run == "COMPLETED"
    assert requests["/plan"]["mission"] == mission.model_dump(mode="json")
    assert requests["/plan"]["kb"]["drones"]["a"]["status"] == "IDLE"
    assert requests["/plan"]["config"] == requests["/replan"]["config"] == {"width": 8}
    assert requests["/replan"]["event"]["event_type"] == "OPERATOR_INJECT"
    assert scheduler.active_graph.nodes["next"].status == "SUCCEEDED"


def test_realtime_drone_does_not_require_a_base_url(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_CLOCK_MODE", "realtime")
    add_local_drone(tmp_path / "plugins")
    with TestClient(app) as client:
        connect_local(client)
        health = client.get("/api/healthz").json()
        assert health["status"] == "ok" and health["clock_mode"] == "realtime"
        platform = app.state.platform
        assert isinstance(platform.clock, MonotonicClock)
        assert platform.connections["local"].config == {"drone_id": "local", "channel": 7}

    monkeypatch.setenv("UMP_CLOCK_MODE", "invalid")
    with pytest.raises(ValueError, match="UMP_CLOCK_MODE"):
        Platform()


@pytest.mark.asyncio
async def test_websocket_sends_graph_only_when_version_changes(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path,
) -> None:
    monkeypatch.setattr(ws_stream, "SNAPSHOT_INTERVAL", 0.001)
    scheduler, mission, clock = setup(tmp_path, FakeDrone("a"))
    scheduler._set_graph(graph())
    task = asyncio.create_task(asyncio.sleep(0, result="COMPLETED"))
    await task
    run = MissionRun(scheduler, mission, task, clock.now())
    disconnect = asyncio.Event()
    frames = []

    class Socket:
        app = SimpleNamespace(state=SimpleNamespace(platform=SimpleNamespace(
            runs={"run": run}, clock=clock, bus=scheduler.event_bus, active_run_id="run",
        )))

        async def accept(self) -> None:
            pass

        async def receive(self) -> dict[str, str]:
            await disconnect.wait()
            return {"type": "websocket.disconnect"}

        async def send_json(self, frame: dict[str, Any]) -> None:
            frames.append(frame)
            if frame["type"] == "world_snapshot" and len(frames) == 5:
                scheduler._set_graph(graph().model_copy(update={"version": 2}))
            if frame["type"] == "plan_graph" and frame["data"]["version"] == 2:
                disconnect.set()

    async with asyncio.timeout(1):
        await ws_stream.mission_stream(Socket(), "run")
    assert [frame["type"] for frame in frames] == [
        "world_snapshot", "plan_graph", "log", "world_snapshot", "world_snapshot", "plan_graph",
    ]
    assert [frame["data"]["version"] for frame in frames if frame["type"] == "plan_graph"] == [1, 2]

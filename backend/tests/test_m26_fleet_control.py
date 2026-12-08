import asyncio
import sqlite3
from math import cos, sin
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel

from test_e2e_decoupled_sim import simulator
from test_scheduler import FakeDrone
from ump.core.clock import ClockProvider
from ump.core.models import FrameConfig
from ump.core.registry import PluginManifest
from ump.core.storage import PlatformStorage
from ump.core.world_store import WorldStore
from ump.main import app


class SimulatedDrone(FakeDrone):
    supports_manual_control = True

    def __init__(self) -> None:
        super().__init__("demo")
        self.frames: list[tuple[float, ...]] = []
        self.allow_cancel.set()

    def bind_telemetry(self, *, clock: ClockProvider, world_store: WorldStore | None) -> None:
        self.clock = clock
        self.world = world_store

    async def connect(self, config: BaseModel, frame: FrameConfig) -> None:
        self.state = self.state.model_copy(update={"last_heartbeat_ts": self.clock.now()})

    async def set_manual_control(
        self, forward_mps: float, right_mps: float, up_mps: float, yaw_rate_rps: float,
    ) -> bool:
        self.frames.append((forward_mps, right_mps, up_mps, yaw_rate_rps))
        return True


def test_m26_migrates_existing_fleet_without_implicit_activation(tmp_path: Path) -> None:
    path = tmp_path / "old.db"
    with sqlite3.connect(path) as db:
        db.execute("CREATE TABLE drone_connections (drone_id TEXT PRIMARY KEY, plugin_id TEXT, config_json TEXT)")
        db.execute("INSERT INTO drone_connections VALUES ('demo', 'm26_sim', '{}')")
    for _ in range(2):
        storage = PlatformStorage(path)
        connection = storage.load_connections()["demo"]
        assert connection.auth_status == "PENDING" and not connection.activated
        storage.close()


def test_m26_fleet_isolation_and_manual_control(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_DB_PATH", str(tmp_path / "platform.db"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    monkeypatch.setenv("UMP_FLEET_AUTH_SECRET", "test-secret")
    ids = {"drone_ids": ["demo"]}
    mission = ids | {
        "task_plugin_id": "search_and_inspect", "planner_plugin_id": "greedy_event_planner",
        "items": [{"item_id": "p", "kind": "point", "geometry": [{"x": 0, "y": 1, "z": 2}]}],
    }
    with TestClient(app) as client:
        platform = app.state.platform
        platform.registry.register(PluginManifest(id="m26_sim", category="drone"), SimulatedDrone())
        entry, = client.post("/api/fleet/connect", json=ids | {"plugin_id": "m26_sim"}).raise_for_status().json()
        adapter = platform.fleet.adapters["demo"]
        assert entry["display_status"] == "CONNECTED_INACTIVE" and entry["telemetry"] is None
        assert adapter.world is None and client.get("/api/drones").json() == []
        assert client.post("/api/missions/start", json=mission).status_code == 422
        assert client.post("/api/fleet/activate", json=ids | {"activated": True}).status_code == 409
        path = "/api/drones/demo"
        assert client.post(path + "/commands", json={"skill_name": "HOVER"}).status_code == 403
        auth = ids | {"action": "approve", "method": "token"}
        denied, = client.post("/api/fleet/authenticate", json=auth | {"credential": "wrong"}).json()
        assert denied["auth_status"] == "REJECTED" and denied["telemetry"] is None
        approved, = client.post("/api/fleet/authenticate", json=auth | {
            "credential": "test-secret", "note": "test-secret",
        }).raise_for_status().json()
        assert approved["auth_status"] == "AUTHENTICATED" and approved["telemetry"] is None
        assert "test-secret" not in str(approved)
        active, = client.post("/api/fleet/activate", json=ids | {"activated": True}).raise_for_status().json()
        assert active["telemetry"]["drone_id"] == "demo" and adapter.world is platform.world
        assert client.post(path + "/commands", json={
            "skill_name": "GOTO", "params": {"x": 0, "y": 0, "z": 100},
        }).status_code == 422
        for skill in ("HOVER", "LAND"):
            assert client.post(path + "/commands", json={"skill_name": skill}).status_code == 202
        assert client.post("/api/missions/start", json=mission).status_code == 409
        assert client.post("/api/fleet/disconnect", json=ids).status_code == 409
        assert client.post(path + "/commands/cancel").json()["cancelled"]
        assert [cmd["status"] for cmd in client.get(path + "/commands").json()["commands"]] == ["PREEMPTED"] * 2
        with client.websocket_connect("/ws/drones/demo/control") as socket:
            assert socket.receive_json()["telemetry"]["drone_id"] == "demo"
            assert client.post(path + "/commands", json={
                "skill_name": "GOTO", "params": {"x": 2, "y": 0, "z": 2},
            }).status_code == 202
            socket.send_json({"type": "rc"})
            assert client.get(path + "/commands").json()["active"]["skill_name"] == "GOTO"
            socket.send_json({"type": "rc", "up_mps": 0.6})
            socket.send_json({"type": "ping"})
            while socket.receive_json()["type"] != "pong":
                continue
            assert adapter.frames[-1] == (0, 0, 0.6, 0)
            assert client.get(path + "/commands").json()["commands"][0]["status"] == "PREEMPTED"
            assert client.post("/api/missions/start", json=mission).status_code == 409
        assert adapter.frames[-1] == (0, 0, 0, 0)
        assert client.post(path + "/manual_control", json={"up_mps": 0.6}).status_code == 200

        async def expire() -> None:
            platform.clock.update(platform.clock.now() + 0.7)
            async with asyncio.timeout(1):
                while platform.manual.sessions:
                    await asyncio.sleep(0.01)

        client.portal.call(expire)
        assert adapter.frames[-1] == (0, 0, 0, 0)
        inactive, = client.post("/api/fleet/activate", json=ids | {"activated": False}).raise_for_status().json()
        assert inactive["telemetry"] is None and adapter.world is None
        client.portal.call(platform.world.update_telemetry, adapter.state)
        assert client.get("/api/drones").json() == []
        assert client.get("/api/fleet").json()[0]["telemetry"] is None
    with TestClient(app) as client:
        saved, = client.get("/api/fleet").json()
        assert saved["auth_status"] == "AUTHENTICATED" and saved["connection_status"] == "DISCONNECTED"
        assert saved["telemetry"] is None
        assert client.post("/api/fleet/disconnect", json=ids).json() == []


@pytest.mark.asyncio
async def test_m26_manual_control_through_5x_simulator(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_DB_PATH", ":memory:")
    monkeypatch.setenv("UMP_CLOCK_MODE", "sim")
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "runs"))
    monkeypatch.delenv("UMP_FLEET_AUTH_SECRET", raising=False)
    async with simulator(5.0, tmp_path) as (url, _), app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://ump") as client,
            httpx.AsyncClient(base_url=url, trust_env=False) as wire,
            asyncio.timeout(8),
        ):
            fleet = {"drone_ids": ["uav_1", "uav_2"]}
            selected = {"drone_ids": ["uav_1"]}
            path = "/api/drones/uav_1"
            remote = "/drones/uav_1"

            async def post(route: str, body: dict[str, Any]) -> Any:
                return (await client.post(route, json=body)).raise_for_status().json()

            async def state() -> dict[str, Any]:
                result = (await wire.get("/drones")).raise_for_status().json()
                return next(drone for drone in result if drone["drone_id"] == "uav_1")

            async def observing_hover() -> dict[str, float]:
                while (observed := await state())["status"] != "HOVERING":
                    await asyncio.sleep(0.02)
                return observed["pose"]

            async def move(channels: dict[str, float]) -> None:
                for _ in range(4):
                    await post(path + "/manual_control", channels)
                    await asyncio.sleep(0.035)

            await post("/api/fleet/connect", fleet | {"plugin_id": "sim_drone_adapter", "config": {"base_url": url}})
            await post("/api/fleet/authenticate", selected | {"action": "approve"})
            entries = await post("/api/fleet/activate", selected | {"activated": True})
            inactive = next(entry for entry in entries if entry["drone_id"] == "uav_2")
            assert inactive["display_status"] == "CONNECTED_INACTIVE" and inactive["telemetry"] is None
            assert [drone["drone_id"] for drone in (await client.get("/api/drones")).json()] == ["uav_1"]
            await post(path + "/commands", {"skill_name": "TAKEOFF", "params": {"altitude": 2.0}})
            while (await client.get(path + "/commands")).json()["active"] is not None:
                await asyncio.sleep(0.02)
            assert (await state())["pose"]["z"] == pytest.approx(2.0, abs=0.3)
            goto = await post(path + "/commands", {"skill_name": "GOTO", "params": {"x": 12, "y": 0, "z": 2}})
            while (await state())["active_cmd_id"] != goto["cmd_id"]:
                await asyncio.sleep(0.02)
            assert (await wire.get(remote + "/skills/" + goto["cmd_id"])).json()["status"] == "RUNNING"
            await move({"yaw_rate_rps": 1.0})
            assert (await client.get(path + "/commands")).json()["commands"][0]["status"] == "PREEMPTED"
            start = await observing_hover()
            assert start["yaw"] < -0.2
            await move({"forward_mps": 0.9, "right_mps": 0.4})
            while (await state())["status"] != "MANUAL":
                await asyncio.sleep(0.01)
            end = await observing_hover()
            psi = start["yaw"]
            vx, vy = 0.9 * cos(psi) + 0.4 * sin(psi), 0.9 * sin(psi) - 0.4 * cos(psi)
            dx, dy = end["x"] - start["x"], end["y"] - start["y"]
            assert dx * vx + dy * vy > 0.2
            assert dx * vy - dy * vx == pytest.approx(0.0, abs=0.025)
            assert end["z"] == pytest.approx(start["z"])
            await asyncio.sleep(0.16)
            assert (await state())["pose"] == end

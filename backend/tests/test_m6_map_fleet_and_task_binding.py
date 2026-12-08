import math
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi.testclient import TestClient

from test_api_m3 import live_sim, settings
from test_scheduler import FakePlanner, graph
from ump.core.models import DiscoveredTarget, FrameConfig, MissionIR, PointENU, WorldKB, parse_external_map
from ump.core.registry import PluginManifest
from ump.interfaces import TaskPlugin
from ump.main import app


@pytest.fixture
def client(settings: None, monkeypatch: pytest.MonkeyPatch) -> Any:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.delenv("UMP_MAPS_DIR", raising=False)
    with TestClient(app) as test_client:
        yield test_client


def mission(drone_id: str = "m6-a") -> dict[str, Any]:
    return {
        "drone_ids": [drone_id], "task_plugin_id": "search_and_inspect",
        "planner_plugin_id": "greedy_event_planner", "task_config": {"search_altitude": 2},
        "items": [{"item_id": "p1", "kind": "point", "geometry": [{"x": 2, "y": 2, "z": 2}]}],
    }


def test_planner_task_binding(client: TestClient) -> None:
    platform = app.state.platform
    platform.registry.register(PluginManifest(
        id="other_planner", category="planner", supported_tasks=["another_task"], supported_modes=["indoor"],
    ), FakePlanner(graph()))

    def planners(params: dict[str, str]) -> set[str]:
        response = client.get("/api/plugins", params=params)
        assert response.status_code == 200
        return {entry["id"] for entry in response.json()["planner"]}

    search_planners = {"greedy_event_planner", "fov_obstacle_planner"}
    assert planners({}) == search_planners | {
        "cargo_search_delivery_planner", "recon_confirm_delivery_planner", "other_planner",
    }
    assert planners({"task_id": "search_and_inspect"}) == search_planners
    assert planners({"task_id": "another_task", "mode": "outdoor"}) == set()
    assert planners({"task_id": "another_task", "mode": "indoor"}) == {"other_planner"}
    response = client.post("/api/missions/start", json=mission() | {"planner_plugin_id": "other_planner"})
    assert response.status_code == 422
    assert [issue["code"] for issue in response.json()["detail"]["issues"]] == ["INCOMPATIBLE_PLANNER_TASK"]


def test_geojson_map_and_external_mission(client: TestClient, live_sim: str) -> None:
    def feature(role: str, ring: list[list[float]]) -> dict[str, Any]:
        return {
            "type": "Feature", "properties": {"role": role, "name": role},
            "geometry": {"type": "Polygon", "coordinates": [ring + [ring[0]]]},
        }

    data = {
        "type": "FeatureCollection", "crs": "WGS84", "map_id": "park",
        "frame": {"geo_origin": {"lon": 113, "lat": 23}},
        "features": [
            feature("fence", [[112.9999, 22.9999], [113.0002, 22.9999], [113.0002, 23.0002], [112.9999, 23.0002]]),
            feature("building", [[113.00004, 23.00003], [113.00008, 23.00003],
                                 [113.00008, 23.00007], [113.00004, 23.00007]]),
        ],
    }
    assert client.get("/api/maps/active").json() is None
    imported = client.post("/api/maps/import", json=data)
    assert imported.status_code == 200, imported.text
    park = imported.json()
    assert park["frame"]["mode"] == "outdoor"
    assert park["frame"]["no_fly_zones"] == []
    assert park["frame"]["geofence_polygon"][2][0] == pytest.approx(20.5, abs=0.2)
    assert len(parse_external_map(park).obstacles) == 1
    assert [entry["map_id"] for entry in client.get("/api/maps").json()] == ["park"]
    assert client.post("/api/maps/park/activate").status_code == 200
    assert client.get("/api/maps/active").json() == park
    with httpx.Client(base_url=live_sim, trust_env=False) as wire:
        wire.post("/drones/m6-map/configure", json={"payloads": ["camera"]}).raise_for_status()
    connected = client.post("/api/drones/connect", json={
        "drones": [{"drone_id": "m6-map", "config": {"base_url": live_sim}}],
    })
    assert connected.status_code == 200, connected.text
    assert connected.json()[0]["payloads"] == ["camera"]
    body = mission("m6-map")
    body["task_config"] |= {"required_payloads": ["camera"], "min_target_confidence": 0.8}
    validated = client.post("/api/missions/validate", json=body).json()
    assert validated["ok"], validated
    assert validated["mission"]["items"][0]["metadata"]["required_skills"] == ["INSPECT_POINT"]
    assert validated["mission"]["items"][0]["required_payloads"] == ["camera"]
    platform = app.state.platform
    task = platform.registry.get("search_and_inspect").plugin
    assert isinstance(task, TaskPlugin)
    compiled = MissionIR.model_validate(validated["mission"])
    faint = DiscoveredTarget(
        target_id="faint", label="target", pose=PointENU(x=1, y=1, z=2),
        confidence=0.5, discovered_by="m6-map", timestamp=0,
    )
    kb = WorldKB(timestamp=0, elapsed_sec=0, completed_items={"p1"}, targets={"faint": faint})
    assert task.evaluate_goal(compiled, kb)[:2] == (True, 1.0)

    body["items"][0].update(kind="corridor", geometry=[{"x": 2, "y": 5, "z": 2}, {"x": 10, "y": 5, "z": 2}])
    crossing = client.post("/api/missions/validate", json=body).json()
    assert crossing["ok"], crossing
    body["frame"] = {**park["frame"], "no_fly_zones": [park["obstacles"][0]["polygon"]]}
    blocked = client.post("/api/missions/validate", json=body).json()
    assert {(issue["code"], issue["location"]) for issue in blocked["issues"]} == {("INSIDE_NO_FLY_ZONE", "p1")}


def test_discover_and_shrink_fleet(client: TestClient, live_sim: str) -> None:
    fleet = [{
        "drone_id": f"m6-{i}", "initial_pose": {"x": i, "y": -i, "z": 0, "yaw": i * 0.4},
        "payloads": payloads,
    } for i, payloads in enumerate([["camera"], ["thermal"], []], 1)]
    with httpx.Client(base_url=live_sim, trust_env=False) as wire:
        wire.post("/drones/configure", json={"drones": fleet}).raise_for_status()
    result = client.post("/api/drones/connect", json={
        "drones": [{"drone_id": spec["drone_id"], "config": {"base_url": live_sim}} for spec in fleet],
    })
    assert result.status_code == 200, result.text
    states = result.json()
    for spec, state in zip(fleet, states, strict=True):
        assert state["drone_id"] == spec["drone_id"]
        assert state["pose"] == pytest.approx(spec["initial_pose"])
        assert state["payloads"] == spec["payloads"]
        assert state["status"] == "IDLE"
    result = client.post("/api/drones/connect", json={
        "drones": [{"drone_id": spec["drone_id"]} for spec in fleet[1:]], "replace": True,
    })
    assert result.status_code == 200 and result.json()[0]["pose"] == pytest.approx(fleet[1]["initial_pose"])
    assert [state["drone_id"] for state in client.get("/api/drones").json()] == ["m6-2", "m6-3"]

    with httpx.Client(base_url=live_sim, trust_env=False) as wire:
        assert "m6-1" in {state["drone_id"] for state in wire.get("/drones").raise_for_status().json()}
        started = wire.post("/drones/m6-2/skill/execute", json={
            "cmd_id": "before-configure", "skill_name": "HOVER", "params": {},
        })
        assert started.json()["status"] == "RUNNING"
        invalid = wire.post("/drones/configure", json={"drones": [
            {"drone_id": "m6-2"}, {"drone_id": "bad", "initial_pose": {"x": 0, "y": 0, "z": 1}},
        ]})
        assert invalid.status_code == 422
        assert wire.get("/drones/m6-2/skills/before-configure").json()["status"] == "RUNNING"
        configured = wire.post("/drones/configure", json={"drones": [{"drone_id": "m6-2", "battery_pct": 83}]})
        assert configured.status_code == 200
        terminal = wire.get("/drones/m6-2/skills/before-configure")
        assert terminal.json()["status"] == "PREEMPTED"
        assert next(state for state in configured.json() if state["drone_id"] == "m6-2")["battery_pct"] == 83


def test_outdoor_alignment_preview_goto_and_rtl(
    settings: None, monkeypatch: pytest.MonkeyPatch, tmp_path: Path, live_sim: str,
) -> None:
    monkeypatch.setenv("UMP_AUTO_CONNECT_SIM", "0")
    monkeypatch.setenv("UMP_MAPS_DIR", str(tmp_path))
    (tmp_path / "field.json").write_text('''{
        "name": "field",
        "frame": {"mode": "outdoor", "geo_origin": {"lat": 23, "lon": 113},
                  "geofence_polygon": [[0,0],[12,0],[12,12],[0,12]]}
    }''')
    with httpx.Client(base_url=live_sim, trust_env=False) as wire:
        wire.post("/drones/m6-align/configure", json={
            "initial_pose": {"x": 1, "y": 2, "z": 0, "yaw": 0.2},
        }).raise_for_status()
    with TestClient(app) as client:
        assert client.get("/api/maps").json()[0]["map_id"] == "field"
        assert client.post("/api/drones/connect", json={
            "drones": [{
                "drone_id": "m6-align",
                "config": {"base_url": live_sim, "wire_geo_origin": {"lat": 23, "lon": 113.00001}},
            }],
        }).status_code == 200
        platform = app.state.platform
        adapter = platform.drones["m6-align"]
        offset = {"offset_x": 8, "offset_y": 2, "offset_z": 0.5, "yaw_offset": math.pi / 2}
        activated = client.post("/api/maps/field/activate", json={"fleet_transform": offset})
        assert activated.status_code == 200, activated.text
        assert platform.drones["m6-align"] is adapter
        initial = client.get("/api/drones").json()[0]["pose"]
        assert initial == pytest.approx({"x": 6, "y": 4.025, "z": 0.5, "yaw": 0.2 + math.pi / 2}, abs=0.002)

        frame = activated.json()["frame"]
        misaligned = frame | {"fleet_transform": offset | {"offset_x": 30}, "mocap_transform": None}
        body = mission("m6-align") | {"frame": misaligned}
        blocked = client.post("/api/missions/start", json=body)
        assert blocked.status_code == 422
        assert {(issue["code"], issue["location"]) for issue in blocked.json()["detail"]["issues"]} == {
            ("OUTSIDE_GEOFENCE", "m6-align.pose"),
        }
        assert client.get("/api/maps/active").json() == activated.json()
        assert client.get("/api/drones").json()[0]["pose"] == pytest.approx(initial)

        async def progress(_: float) -> None:
            pass

        assert client.portal is not None
        target = {"x": 7, "y": 6, "z": 2, "yaw": -0.7}
        move = client.portal.call(adapter.execute_skill, "m6-goto", "GOTO", target, progress)
        assert move["status"] == "SUCCEEDED"
        assert move["result"]["pose"] == pytest.approx(target, abs=1e-6)
        home = client.portal.call(adapter.execute_skill, "m6-rtl", "RTL", {}, progress)
        assert home["status"] == "SUCCEEDED"
        assert home["result"]["pose"] == pytest.approx(initial, abs=1e-6)
        with pytest.raises(ValueError):
            FrameConfig.model_validate(frame | {"mocap_transform": {"offset_x": -1}})

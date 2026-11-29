import asyncio
import json
from pathlib import Path
from threading import Event
from time import sleep
from typing import Any

import pytest
from fastapi.testclient import TestClient
from pydantic import BaseModel
from test_m11_engineering_hardening import manifest, remote_planner
from test_scheduler import Config, FakeDrone, FakePlanner, graph, node, trigger

from ump.core.clock import SimClock
from ump.core.config import load_system_config
from ump.core.event_bus import EventBus
from ump.core.models import FrameConfig, GraphPatch, MissionIR, PlanGraph, SystemEvent, WorldKB
from ump.core.recorder import ExperimentRecorder
from ump.core.registry import PluginRegistry
from ump.core.scheduler import PlanScheduler
from ump.core.validator import Validator
from ump.core.world_store import WorldStore
from ump.main import app


def test_load_config_and_timeout_precedence(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("UMP_CONFIG_PATH", raising=False)
    monkeypatch.setenv("UMP_PLAN_TIMEOUT_SEC", "25")
    monkeypatch.setenv("UMP_DEFAULT_DRONES", " uav_3, uav_4,uav_3, ")
    default_path = tmp_path / "ump.yaml"
    default_path.write_text("""
scheduler:
  plan_timeout_sec: 20
  planner_timeouts:
    remote: {plan_timeout_sec: 60, replan_timeout_sec: 15}
    partial: {replan_timeout_sec: 9}
    fixed_http: {plan_timeout_sec: 50, http_timeout_sec: 12}
plugins:
  http_planner_default_timeout_sec: 7
world:
  event_debounce_sec: 0
""", encoding="utf-8")
    config, path = load_system_config(root=tmp_path)
    assert path == default_path
    assert config.platform.default_drones == ["uav_3", "uav_4"]
    assert config.world.event_debounce_sec == 0
    assert config.resolve_planner_timeouts("unknown") == (25, 5)
    assert config.resolve_planner_timeouts("remote") == (60, 15)
    assert config.resolve_http_planner_timeout("remote", 5) == 60
    assert config.resolve_http_planner_timeout("partial", 5) == 25
    assert config.resolve_http_planner_timeout("fixed_http", 5) == 12
    assert config.resolve_http_planner_timeout("unknown", 5) == 7

    alternate = tmp_path / "alternate.yaml"
    alternate.write_text("scheduler: {replan_timeout_sec: 8}", encoding="utf-8")
    monkeypatch.setenv("UMP_CONFIG_PATH", str(alternate))
    config, path = load_system_config(root=tmp_path)
    assert path == alternate
    assert config.resolve_planner_timeouts("remote") == (25, 8)
    assert config.resolve_http_planner_timeout("remote", 4) == 4
    assert load_system_config(default_path, root=tmp_path)[1] == default_path

    alternate.write_text("scheduler: {unexpected: 1}", encoding="utf-8")
    with pytest.raises(ValueError, match="unexpected"):
        load_system_config(root=tmp_path)
    alternate.write_text("scheduler: [", encoding="utf-8")
    with pytest.raises(ValueError, match="alternate.yaml"):
        load_system_config(root=tmp_path)
    monkeypatch.setenv("UMP_CONFIG_PATH", str(tmp_path / "missing.yaml"))
    with pytest.raises(FileNotFoundError, match="missing.yaml"):
        load_system_config(root=tmp_path)


@pytest.mark.asyncio
async def test_plan_budget_can_exceed_replan_budget_without_aborting(tmp_path: Path) -> None:
    clock = SimClock(scale=5)
    drone = FakeDrone("a")
    scheduler = PlanScheduler(
        clock, WorldStore(clock), EventBus(clock), Validator(PluginRegistry()), {"a": drone},
        recorder=ExperimentRecorder(clock, tmp_path),
        plan_timeout=0.5, replan_timeout=0.05, replan_failure_policy="reject",
    )
    mission = MissionIR(mission_id="m22", task_plugin_id="task", assigned_drone_ids=["a"], frame=FrameConfig(), items=[])
    release = Event()

    class SlowPlanner(FakePlanner):
        def plan(self, mission: MissionIR, kb: WorldKB, config: BaseModel) -> PlanGraph:
            sleep(0.15)
            return self.graph

        def replan(
            self, mission: MissionIR, kb: WorldKB, event: SystemEvent, active_graph: PlanGraph, config: BaseModel,
        ) -> GraphPatch:
            release.wait(1)
            return GraphPatch(base_version=active_graph.version, cancel_drone_ids=["a"], remove_node_ids=["first"])

    with scheduler.event_bus.subscribe() as events:
        run = asyncio.create_task(scheduler.run(mission, SlowPlanner(graph(node("first"))), Config(), run_id="m22"))
        try:
            async with asyncio.timeout(2):
                command, _, _ = await drone.calls.get()
                await trigger(scheduler, clock)
                while (event := await events.get()).event_type != "PATCH_REJECTED":
                    continue
                assert event.payload["reason"] == "TimeoutError"
                assert scheduler.state == "EXECUTING"
                assert not drone.cancel_entered.is_set()
                drone.finish(command)
                assert await run == "COMPLETED"
        finally:
            release.set()
            if not run.done():
                run.cancel()
                await asyncio.gather(run, return_exceptions=True)
    directory = scheduler.recorder.directory
    assert directory is not None
    archived = json.loads((directory / "config_snapshot.json").read_text(encoding="utf-8"))["config"]
    assert (archived["plan_timeout_sec"], archived["replan_timeout_sec"]) == (0.5, 0.05)


def test_platform_config_endpoint_wires_effective_settings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
    remote_planner: tuple[str, dict[str, Any], dict[str, dict[str, Any]]],
) -> None:
    url, _, _ = remote_planner
    path = tmp_path / "ump.yaml"
    path.write_text("""
platform:
  auto_connect_sim: false
  db_path: ":memory:"
  cors_origins: [http://ump.example]
scheduler:
  plan_timeout_sec: 22
  stop_wait_timeout_sec: 4
  planner_timeouts:
    remote: {replan_timeout_sec: 9}
world:
  event_debounce_sec: 0
  heartbeat_timeout_sec: 4
""", encoding="utf-8")
    monkeypatch.setenv("UMP_CONFIG_PATH", str(path))
    monkeypatch.setenv("UMP_PLUGINS_DIR", str(tmp_path / "plugins"))
    monkeypatch.setenv("UMP_EXPERIMENTS_DIR", str(tmp_path / "experiments"))
    monkeypatch.setenv("UMP_PLAN_TIMEOUT_SEC", "26")
    manifest(tmp_path / "plugins", "remote", f"category: planner\nruntime: http\nendpoint: {url}\n")
    with TestClient(app) as client:
        response = client.get("/api/config", headers={"Origin": "http://ump.example"}).raise_for_status()
        payload = response.json()
        assert payload["config_path"] == str(path)
        assert payload["config"]["scheduler"]["plan_timeout_sec"] == 26
        assert payload["config"]["world"] == {"event_debounce_sec": 0, "heartbeat_timeout_sec": 4}
        assert response.headers["access-control-allow-origin"] == "http://ump.example"
        platform = app.state.platform
        assert platform.stop_wait_timeout_sec == 4
        assert platform.registry.get("remote").plugin.timeout_sec == 26

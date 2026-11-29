import asyncio
import json
import logging
import subprocess
import sys
from pathlib import Path

import httpx
import pytest

from test_e2e_decoupled_sim import ROOT
from test_scheduler import Config, FakeDrone, FakePlanner, graph, node, setup
from ump.core.registry import PluginRegistry


@pytest.mark.asyncio
async def test_scheduler_records_commands_and_closes_runtime_log(tmp_path: Path) -> None:
    drone = FakeDrone("a")
    scheduler, mission, clock = setup(tmp_path, drone)
    planner = FakePlanner(graph(node("hold")))
    root = logging.getLogger()
    previous = list(root.handlers)
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="m18"))
        cmd_id, skill, params = await drone.calls.get()
        folder = scheduler.recorder.directory
        assert folder is not None
        (handler,) = [handler for handler in root.handlers if handler not in previous
                      and isinstance(handler, logging.FileHandler)]
        assert handler.baseFilename == str(folder / "runtime.log") and handler.stream is not None
        drone.finish(cmd_id)
        assert await run == "COMPLETED"

    assert root.handlers == previous and handler.stream is None
    runtime = (folder / "runtime.log").read_text()
    assert "run_id=m18" in runtime and "state=COMPLETED" in runtime
    records = [json.loads(line) for line in (folder / "commands.jsonl").read_text().splitlines()]
    assert [record["phase"] for record in records] == ["dispatch", "succeeded"]
    for record in records:
        assert (record["cmd_id"], record["skill_name"], record["params"]) == (cmd_id, skill, params)
        assert (record["drone_id"], record["node_id"], record["timestamp"]) == ("a", "hold", clock.now())
        assert record["latency_ms"] >= 0


@pytest.mark.asyncio
async def test_adapter_preserves_post_timeout_when_reconcile_returns_404(caplog: pytest.LogCaptureFixture) -> None:
    registry = PluginRegistry()
    registry.scan(ROOT / "plugins" / "drones" / "sim_drone_adapter")
    adapter = registry.get("sim_drone_adapter").plugin
    requests = []

    def simulate(request: httpx.Request) -> httpx.Response:
        requests.append((request.method, request.url.path))
        if request.method == "POST":
            raise httpx.ReadTimeout("mock POST timeout", request=request)
        return httpx.Response(404)

    async def progress(_value: float) -> None:
        pytest.fail("启动状态未知时不应上报进度")

    async with httpx.AsyncClient(base_url="http://simulator", transport=httpx.MockTransport(simulate)) as client:
        adapter._http = client
        with pytest.raises(OSError, match="ReadTimeout.*mock POST timeout.*404") as outcome:
            await adapter.execute_skill("m18_000001", "HOVER", {}, progress)

    assert isinstance(outcome.value.__cause__, httpx.ReadTimeout)
    assert requests == [("POST", "/drones/uav_1/skill/execute"), ("GET", "/drones/uav_1/skills/m18_000001")]
    assert "skill_name=HOVER" in caplog.text and "reconcile=404" in caplog.text


@pytest.mark.asyncio
@pytest.mark.parametrize("recover", [True, False])
async def test_adapter_retries_connect_timeout_once_with_same_command(recover: bool) -> None:
    registry = PluginRegistry()
    registry.scan(ROOT / "plugins" / "drones" / "sim_drone_adapter")
    adapter = registry.get("sim_drone_adapter").plugin
    posts = []
    queries = []
    progresses = []
    cmd_id = "retry_000001"

    def simulate(request: httpx.Request) -> httpx.Response:
        if request.method == "POST":
            posts.append(json.loads(request.content))
            if len(posts) == 1 or not recover:
                raise httpx.ConnectTimeout("mock connect timeout", request=request)
            return httpx.Response(200, json={"cmd_id": cmd_id, "status": "SUCCEEDED", "result": {}})
        queries.append(request.url.path)
        return httpx.Response(404)

    async def progress(value: float) -> None:
        progresses.append(value)

    async with httpx.AsyncClient(base_url="http://simulator", transport=httpx.MockTransport(simulate)) as client:
        adapter._http = client
        if recover:
            assert (await adapter.execute_skill(cmd_id, "HOVER", {}, progress))["status"] == "SUCCEEDED"
        else:
            with pytest.raises(OSError, match="ConnectTimeout.*404"):
                await adapter.execute_skill(cmd_id, "HOVER", {}, progress)

    assert posts == [{"cmd_id": cmd_id, "skill_name": "HOVER", "params": {}}] * 2
    assert queries == ([] if recover else [f"/drones/uav_1/skills/{cmd_id}"])
    assert progresses == ([1.0] if recover else [])


@pytest.mark.asyncio
async def test_shutdown_records_only_acknowledged_stops_as_preempted(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch,
) -> None:
    a, b = FakeDrone("a", airborne=True), FakeDrone("b", airborne=True)
    scheduler, mission, _ = setup(tmp_path, a, b)
    planner = FakePlanner(graph(node("hold-a"), node("hold-b", "b")))

    async def unreachable(_mode: str) -> None:
        raise OSError("仿真器已断开")

    monkeypatch.setattr(a, "emergency_stop", unreachable)
    async with asyncio.timeout(2):
        run = asyncio.create_task(scheduler.run(mission, planner, Config(), run_id="shutdown"))
        await asyncio.gather(a.calls.get(), b.calls.get())
        await scheduler.stop(source="shutdown")
        assert await run == "ABORTED"

    assert b.stops == ["HOVER"]
    assert scheduler.failure_reason == "平台服务关闭"
    assert scheduler.recorder.directory is not None
    (event,) = [json.loads(line) for line in (scheduler.recorder.directory / "events.jsonl").read_text().splitlines()]
    assert event["event_type"] == "EMERGENCY_STOP" and event["payload"]["requested_by"] == "shutdown"
    records = [json.loads(line) for line in (scheduler.recorder.directory / "commands.jsonl").read_text().splitlines()]
    assert [record["status"] for record in records if record["drone_id"] == "a"] == [
        "DISPATCHED", "EMERGENCY_HOVER_REQUESTED", "EMERGENCY_HOVER_UNCONFIRMED",
    ]
    assert [record["status"] for record in records if record["drone_id"] == "b"] == [
        "DISPATCHED", "EMERGENCY_HOVER_REQUESTED", "PREEMPTED",
    ]


def test_diagnose_matches_failed_command_and_prints_summary(tmp_path: Path) -> None:
    run = tmp_path / "20261130_120000_m18"
    session = tmp_path / "session"
    run.mkdir()
    session.mkdir()
    cmd_id = "m18_000001"
    (run / "metrics.json").write_text(json.dumps({
        "run_id": "m18", "final_state": "ABORTED", "failure_reason": "network down", "makespan_sec": 2.5,
    }))
    (run / "config_snapshot.json").write_text(json.dumps({"config": {
        "task_plugin_id": "test_task", "planner_plugin_id": "test_planner",
        "monitors": [{"plugin_id": "test_monitor"}], "drone_ids": ["uav_1"],
    }}))
    (run / "events.jsonl").write_text('{"event_type":"NODE_FAILED"}\n')
    (run / "commands.jsonl").write_text(json.dumps({"cmd_id": cmd_id, "phase": "failed", "error": "ReadTimeout"}) + "\n")
    (run / "runtime.log").write_text(
        "2026-11-30 12:00:00.001 | ERROR   | ump | command failed\n"
        "Traceback (most recent call last):\nOSError: timeout\n"
    )
    simulator = session / "simulator.log"
    simulator.write_text(f"before\ncmd_id={cmd_id}\nafter\nINFO: hidden\nend of context\noutside context\nWARNING: slow\n")
    result = subprocess.run(
        [sys.executable, str(ROOT / "scripts/diagnose_run.py"), str(run), "--session", str(session)],
        check=True, capture_output=True, text=True, timeout=5,
    )
    for expected in ("final_state=ABORTED", "planner_plugin_id=test_planner", "test_monitor", "NODE_FAILED",
                     "ReadTimeout", "Traceback", "before", "end of context", "WARNING: slow", str(simulator)):
        assert expected in result.stdout
    assert "outside context" not in result.stdout

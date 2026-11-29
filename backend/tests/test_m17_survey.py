import json
import shlex
import subprocess
import sys
from pathlib import Path

from shapely.geometry import Polygon, box
from shapely.ops import unary_union

from test_e2e_decoupled_sim import ROOT, registry_for
from ump.api.missions_api import MissionRequest
from ump.core.clock import SimClock
from ump.core.models import DroneState, FrameConfig, PointENU, WorldKB
from ump.core.validator import Validator
from ump.interfaces import L0_REQUIRED_SKILLS


def test_six_drone_survey_preset_builds_four_coverage_routes() -> None:
    result = subprocess.run(
        [sys.executable, "scripts/launch.py", "--preset", "survey_6uav", "--dry-run", "--only", "simulator"],
        cwd=ROOT, check=True, capture_output=True, text=True, timeout=10,
    )
    (command,) = (line.partition("CMD: ")[2] for line in result.stdout.splitlines() if "CMD: " in line)
    args = shlex.split(command)
    scene_path = Path(args[args.index("--scene") + 1])
    scene = json.loads(scene_path.read_text(encoding="utf-8"))
    positions = json.loads(args[args.index("--initial-positions") + 1])
    payloads = json.loads(args[args.index("--drone-payloads") + 1])
    frame = FrameConfig.model_validate(scene["frame"])
    setup = json.loads(scene_path.with_name("survey_6uav_64x64.preset.json").read_text(encoding="utf-8"))["setup"]
    request = MissionRequest.model_validate({**setup, "frame": frame})
    assert request.drone_ids == args[args.index("--drones") + 1].split(",")
    assert set(request.drone_ids) == positions.keys() == payloads.keys()
    assert unary_union([Polygon([(p.x, p.y) for p in item.geometry]) for item in request.items]).equals(
        box(-32, -32, 32, 32),
    )

    drones = {}
    for drone_id, (x, y, z) in positions.items():
        home = PointENU(x=x, y=y, z=z)
        drones[drone_id] = DroneState(
            drone_id=drone_id, adapter_type="test", status="IDLE", pose=home, home_pose=home,
            battery_pct=100, capabilities=list(L0_REQUIRED_SKILLS), payloads=payloads[drone_id], last_heartbeat_ts=0,
        )
    kb = WorldKB(timestamp=0, elapsed_sec=0, drones=drones)
    registry = registry_for(SimClock())
    task = registry.get(request.task_plugin_id).plugin
    planner = registry.get(request.planner_plugin_id).plugin
    task_config = task.get_config_model().model_validate(request.task_config)
    mission = task.compile_task(task_config, frame, request.drone_ids, request.items)
    mission.custom_params["obstacles"] = scene["obstacles"]
    validator = Validator(registry)
    precheck = validator.validate_mission(mission, kb)
    assert precheck.ok, precheck.issues
    graph = planner.plan(mission, kb, planner.get_config_model().model_validate(request.planner_config))
    checks = validator.validate_graph(graph, frame, kb, mission=mission)
    assert checks.ok, checks.issues
    assert {node.drone_id for node in graph.nodes.values()} == {"scout_1", "scout_2", "scout_3", "scout_4"}
    searches = [node for node in graph.nodes.values() if node.skill_name == "FOV_SEARCH_AREA"]
    assert len(searches) == 4
    assert {node.item_id for node in searches} == {item.item_id for item in request.items}

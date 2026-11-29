import importlib
import json
import sys
import time
from itertools import pairwise
from pathlib import Path

import numpy as np
import pytest

from ump.algorithms.fov_search import CameraScanConfig, SearchParams, Waypoint, route_length, search_space, sweep_route
from ump.algorithms.routing import flight_space
from ump.core.models import (
    DiscoveredTarget, DroneState, FrameConfig, PointENU, SystemEvent, WorldKB,
)
from ump.core.plan_updates import patch_candidate
from ump.core.registry import PluginRegistry
from ump.core.validator import Validator

REPO_ROOT = Path(__file__).resolve().parents[2]
PLUGINS_DIR = REPO_ROOT / "plugins"
SCENE_PATH = REPO_ROOT / "simulators" / "pybullet_multirotor_sim" / "scenes" / "recon_delivery_64x64.json"
PRESET_PATH = REPO_ROOT / "simulators" / "pybullet_multirotor_sim" / "scenes" / "recon_delivery_6uav_64x64.preset.json"
L0 = ["TAKEOFF", "GOTO", "HOVER", "LAND", "RTL"]


def _load_scene_data() -> dict:
    return json.loads(SCENE_PATH.read_text(encoding="utf-8"))


def _make_fleet_kb() -> WorldKB:
    scouts = [
        ("scout_1", -20.0, -40.0),
        ("scout_2", 20.0, -40.0),
        ("scout_3", -40.0, 20.0),
        ("scout_4", 40.0, 20.0),
    ]
    carriers = [
        ("carrier_1", -4.0, -40.0),
        ("carrier_2", 4.0, -40.0),
    ]
    drones: dict[str, DroneState] = {}
    for drone_id, x, y in scouts:
        drones[drone_id] = DroneState(
            drone_id=drone_id,
            adapter_type="sim_drone_adapter",
            status="IDLE",
            pose=PointENU(x=x, y=y, z=0.0, yaw=0.0),
            home_pose=PointENU(x=x, y=y, z=0.0, yaw=0.0),
            battery_pct=98.0,
            payloads=["rgbd_camera"],
            capabilities=list(L0),
            last_heartbeat_ts=1.0,
        )
    for drone_id, x, y in carriers:
        drones[drone_id] = DroneState(
            drone_id=drone_id,
            adapter_type="sim_drone_adapter",
            status="IDLE",
            pose=PointENU(x=x, y=y, z=0.0, yaw=0.0),
            home_pose=PointENU(x=x, y=y, z=0.0, yaw=0.0),
            battery_pct=98.0,
            payloads=["cargo_dropper"],
            capabilities=[*L0, "DROP_PAYLOAD"],
            last_heartbeat_ts=1.0,
        )
    return WorldKB(timestamp=1.0, elapsed_sec=0.0, drones=drones)


def _setup_mission():
    registry = PluginRegistry()
    registry.scan(PLUGINS_DIR, strict=True)
    validator = Validator(registry)

    scene = _load_scene_data()
    preset = json.loads(PRESET_PATH.read_text(encoding="utf-8"))["setup"]
    frame = FrameConfig.model_validate({"mode": "indoor", **scene["frame"]})
    kb = _make_fleet_kb()

    task_reg = registry.get("recon_confirm_delivery")
    planner_reg = registry.get("recon_confirm_delivery_planner")
    task_cfg = task_reg.plugin.get_config_model().model_validate(preset["task_config"])
    planner_cfg = planner_reg.plugin.get_config_model().model_validate(preset["planner_config"])
    mission = task_reg.plugin.compile_task(task_cfg, frame, preset["drone_ids"])
    mission = mission.model_copy(
        deep=True,
        update={"custom_params": {**mission.custom_params, "obstacles": scene["obstacles"]}},
    )
    return registry, validator, task_reg.plugin, planner_reg.plugin, planner_cfg, mission, kb, scene


def test_m17_heterogeneous_plan_validation_and_static_relooks() -> None:
    _, validator, _, planner, planner_cfg, mission, kb, _ = _setup_mission()

    mission_check = validator.validate_mission(mission, kb)
    assert mission_check.ok, mission_check.issues

    t0 = time.perf_counter()
    graph = planner.plan(mission, kb, planner_cfg)
    elapsed = time.perf_counter() - t0
    assert elapsed < 4.0

    graph_check = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert graph_check.ok, graph_check.issues

    # 按几何代价选线后，四机联合视野在该预设只需补看一次。
    search_nodes = [n for n in graph.nodes.values() if n.skill_name == "FOV_SEARCH_AREA"]
    relook_nodes = [n for n in graph.nodes.values() if n.item_id and n.item_id.startswith("relook_init:")]
    assert {n.drone_id for n in search_nodes} == {"scout_1", "scout_2", "scout_3", "scout_4"}
    assert len(relook_nodes) == 1
    assert not any(n.drone_id in {"carrier_1", "carrier_2"} for n in graph.nodes.values())


def test_m21_l1_shortens_four_scout_scan_by_at_least_30_percent() -> None:
    registry, validator, _, planner, planner_cfg, mission, kb, _ = _setup_mission()
    graph = planner.plan(mission, kb, planner_cfg.model_copy(update={"max_static_relook_per_drone": 0}))
    check = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert check.ok, check.issues

    scans = [node for node in graph.nodes.values() if node.skill_name == "FOV_SEARCH_AREA"]
    assert len(scans) == 4
    old_m = new_m = 0.0
    skill = registry.get_skill("FOV_SEARCH_AREA")
    for node in scans:
        options = SearchParams.model_validate(node.skill_params)
        assert options.swath_mode == "center" and options.trim_end_distance > 0
        old = options.model_copy(update={
            "swath_mode": "near", "trim_end_distance": 0.0, "sweep_axis": "x",
            "reverse_rows": False, "reverse_first_row": False,
        })
        space = search_space(options)
        route = sweep_route(options, space)
        assert all(space.allows(a.xy, b.xy) for a, b in pairwise(route))
        entry = graph.nodes[node.depends_on[0]].skill_params
        assert (entry["x"], entry["y"], entry["z"]) == (*route[0].xy, options.altitude)
        steps = skill.compile_fallback(node.skill_params, kb.drones[node.drone_id])
        progress = skill.build_progress_delta(node.item_id, 3, len(steps), steps[:3]).upsert_partial_progress[node.item_id]
        assert skill.compile_fallback(node.skill_params, kb.drones[node.drone_id], progress) == steps[3:]
        old_m += route_length(sweep_route(old, space))
        new_m += route_length(route)
    assert new_m <= 0.7 * old_m, f"{old_m=:.1f}, {new_m=:.1f}"


def test_m17_occlusion_detection_and_nbv_relook_viewpoint() -> None:
    planner_dir = str(PLUGINS_DIR / "planners" / "recon_confirm_delivery_planner")
    if planner_dir not in sys.path:
        sys.path.insert(0, planner_dir)
    visibility = importlib.import_module("visibility")

    # 构造一堵 6.5m 高的南墙，航线仅从南侧向东飞过，墙北侧必然落入 3D 遮挡阴影区。
    wall = [(-6.0, 0.0), (6.0, 0.0), (6.0, 1.0), (-6.0, 1.0)]
    obstacles = [(wall, 6.5)]
    polygon = [(-8.0, -8.0), (8.0, -8.0), (8.0, 8.0), (-8.0, 8.0)]
    geofence = [(-16.0, -16.0), (16.0, -16.0), (16.0, 16.0), (-16.0, 16.0)]
    camera = CameraScanConfig()
    route = [Waypoint((-8.0, -4.0), 0.0), Waypoint((8.0, -4.0), 0.0)]

    occluded = visibility.find_static_occluded_cells(polygon, route, 3.5, camera, obstacles, grid_step_m=1.5)
    assert occluded.size > 0
    assert np.any(occluded[:, 1] > 1.5)
    north_route = [Waypoint((-8.0, 3.0), 0.0), Waypoint((8.0, 3.0), 0.0)]
    joint = visibility.find_joint_static_occluded_cells(
        [polygon, polygon], [route, north_route], 3.5, camera, obstacles, grid_step_m=1.5,
    )
    assert set(map(tuple, joint)) < set(map(tuple, occluded))
    assert len(joint) == len(set(map(tuple, joint)))

    space = flight_space(3.5, geofence, obstacles, [], 0.8)
    viewpoints = visibility.plan_relook_viewpoints(
        occluded, 3.5, camera, obstacles, space, grid_step_m=1.5, min_cluster_cells=2, max_viewpoints=3,
    )
    assert len(viewpoints) >= 1
    prisms = visibility._build_prisms(obstacles)
    best = viewpoints[0]
    seen = visibility.visible_indices_from_pose(occluded, (best.x, best.y, best.z), best.yaw, camera, prisms)
    assert seen.size > 0
    assert space.allows((best.x, best.y), (best.x, best.y))


def test_m17_cross_drone_confirm_delivery_dag_and_anti_conflict() -> None:
    _, validator, _, planner, planner_cfg, mission, kb, _ = _setup_mission()
    graph = planner.plan(mission, kb, planner_cfg)

    # 模拟 4 架搜索机正在空中执行搜索，2 架投送机待命。
    for node in graph.nodes.values():
        if node.drone_id in {"scout_1", "scout_2", "scout_3", "scout_4"} and node.skill_name == "TAKEOFF":
            node.status = "SUCCEEDED"
    for scout_id, (x, y) in (("scout_1", (-18.0, -16.0)), ("scout_2", (18.0, -16.0)),
                             ("scout_3", (-20.0, 24.0)), ("scout_4", (15.0, 10.0))):
        kb.drones[scout_id] = kb.drones[scout_id].model_copy(
            update={"status": "EXECUTING", "pose": PointENU(x=x, y=y, z=4.0, yaw=0.0)},
        )

    # 1) 发现西北院落投放区 -> 搜索机插入查证，西侧更近的 carrier_1 跨机依赖查证完成。
    t1 = DiscoveredTarget(
        target_id="t_nw", label="drop_zone", pose=PointENU(x=-21.6, y=18.9, z=0.0),
        confidence=0.92, discovered_by="scout_3", timestamp=10.0, requires_inspection=False,
    )
    kb.targets[t1.target_id] = t1
    e1 = SystemEvent(
        event_id="ev1", event_type="TARGET_DETECTED", source=t1.target_id, timestamp=10.0,
        trigger_replan=True, payload={"target_id": t1.target_id, "drone_id": "scout_3", "label": "drop_zone"},
    )
    patch1 = planner.replan(mission, kb, e1, graph, planner_cfg)
    assert patch1 is not None
    graph, _ = patch_candidate(graph, patch1, [])
    check1 = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert check1.ok, check1.issues

    confirm1 = next(n for n in graph.nodes.values() if n.item_id == "confirm:t_nw")
    drop1 = next(n for n in graph.nodes.values() if n.item_id == "drop:t_nw")
    assert confirm1.drone_id in {"scout_1", "scout_2", "scout_3", "scout_4"}
    assert drop1.drone_id == "carrier_1"
    carrier1_takeoff = next(n for n in graph.nodes.values() if n.drone_id == "carrier_1" and n.skill_name == "TAKEOFF")
    assert not carrier1_takeoff.depends_on
    assert confirm1.node_id in drop1.depends_on
    standby1 = next(graph.nodes[dep] for dep in drop1.depends_on if dep != confirm1.node_id)
    assert standby1.skill_name == "GOTO"
    assert (standby1.skill_params["x"], standby1.skill_params["y"]) == (t1.pose.x, t1.pose.y)
    assert standby1.skill_params["z"] >= confirm1.skill_params["point"]["z"] + 2.0

    # 投送机故障时，备用机也可立即起飞，沿用原查证屏障。
    carrier_fault = kb.model_copy(deep=True)
    carrier_fault.drones["carrier_1"].status = "OFFLINE"
    carrier_event = SystemEvent(
        event_id="ev_carrier_off", event_type="DRONE_OFFLINE", source="carrier_1", timestamp=10.5,
        severity="CRITICAL", trigger_replan=True, payload={"drone_id": "carrier_1"},
    )
    carrier_patch = planner.replan(mission, carrier_fault, carrier_event, graph, planner_cfg)
    assert carrier_patch is not None
    replacement, _ = patch_candidate(graph, carrier_patch, [])
    replacement_check = validator.validate_graph(replacement, mission.frame, carrier_fault, mission=mission)
    assert replacement_check.ok, replacement_check.issues
    replacement_drop = next(node for node in replacement.nodes.values() if node.item_id == "drop:t_nw")
    assert replacement_drop.drone_id == "carrier_2"
    assert confirm1.node_id in replacement_drop.depends_on
    assert not next(
        node for node in replacement.nodes.values() if node.drone_id == "carrier_2" and node.skill_name == "TAKEOFF"
    ).depends_on

    # 2) 同一投放区 1.2m 内的重复检测 -> 防冲突锁直接忽略，不派第二架投送机。
    t1_dup = DiscoveredTarget(
        target_id="t_nw_dup", label="drop_zone", pose=PointENU(x=-21.0, y=19.4, z=0.0),
        confidence=0.90, discovered_by="scout_3", timestamp=11.0, requires_inspection=False,
    )
    kb.targets[t1_dup.target_id] = t1_dup
    e1_dup = SystemEvent(
        event_id="ev1_dup", event_type="TARGET_DETECTED", source=t1_dup.target_id, timestamp=11.0,
        trigger_replan=True, payload={"target_id": t1_dup.target_id, "drone_id": "scout_3", "label": "drop_zone"},
    )
    assert planner.replan(mission, kb, e1_dup, graph, planner_cfg) is None

    # 3) 发现东北厂房南侧第二个投放区 -> 自动派给空闲的 carrier_2，零冲突且跨机依赖独立查证。
    t2 = DiscoveredTarget(
        target_id="t_ne", label="drop_zone", pose=PointENU(x=13.0, y=12.0, z=0.0),
        confidence=0.91, discovered_by="scout_4", timestamp=12.0, requires_inspection=False,
    )
    kb.targets[t2.target_id] = t2
    e2 = SystemEvent(
        event_id="ev2", event_type="TARGET_DETECTED", source=t2.target_id, timestamp=12.0,
        trigger_replan=True, payload={"target_id": t2.target_id, "drone_id": "scout_4", "label": "drop_zone"},
    )
    patch2 = planner.replan(mission, kb, e2, graph, planner_cfg)
    assert patch2 is not None
    graph, _ = patch_candidate(graph, patch2, [])
    check2 = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert check2.ok, check2.issues

    confirm2 = next(n for n in graph.nodes.values() if n.item_id == "confirm:t_ne")
    drop2 = next(n for n in graph.nodes.values() if n.item_id == "drop:t_ne")
    assert drop2.drone_id == "carrier_2"
    carrier2_takeoff = next(n for n in graph.nodes.values() if n.drone_id == "carrier_2" and n.skill_name == "TAKEOFF")
    assert not carrier2_takeoff.depends_on
    assert confirm2.node_id in drop2.depends_on

    # 4) 两架投送机均已占用时，第三个目标不会冲突抢占。
    t3 = DiscoveredTarget(
        target_id="t_extra", label="drop_zone", pose=PointENU(x=0.0, y=-15.0, z=0.0),
        confidence=0.95, discovered_by="scout_1", timestamp=13.0, requires_inspection=False,
    )
    kb.targets[t3.target_id] = t3
    e3 = SystemEvent(
        event_id="ev3", event_type="TARGET_DETECTED", source=t3.target_id, timestamp=13.0,
        trigger_replan=True, payload={"target_id": t3.target_id, "drone_id": "scout_1", "label": "drop_zone"},
    )
    assert planner.replan(mission, kb, e3, graph, planner_cfg) is None

    # 5) 持有 confirm:t_nw 的搜索机离线 -> 健康搜索机接管查证，carrier_1 的 depends_on 同步修复。
    kb.drones[confirm1.drone_id] = kb.drones[confirm1.drone_id].model_copy(update={"status": "OFFLINE"})
    e_off = SystemEvent(
        event_id="ev_off", event_type="DRONE_OFFLINE", source=confirm1.drone_id, timestamp=14.0,
        severity="CRITICAL", trigger_replan=True, payload={"drone_id": confirm1.drone_id},
    )
    patch_fault = planner.replan(mission, kb, e_off, graph, planner_cfg)
    assert patch_fault is not None
    graph, _ = patch_candidate(graph, patch_fault, [])
    check_fault = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert check_fault.ok, check_fault.issues
    reassigned_confirm = next(
        n for n in graph.nodes.values() if n.item_id == "confirm:t_nw" and n.status in {"PENDING", "READY"}
    )
    assert reassigned_confirm.drone_id != confirm1.drone_id
    updated_drop = graph.nodes[drop1.node_id]
    assert reassigned_confirm.node_id in updated_drop.depends_on
    assert confirm1.node_id not in updated_drop.depends_on


@pytest.mark.asyncio
async def test_m17_runtime_coverage_gap_trigger_and_relook_plan() -> None:
    registry, validator, _, planner, planner_cfg, mission, kb, _ = _setup_mission()
    graph = planner.plan(mission, kb, planner_cfg)
    for scout_id in ("scout_1", "scout_2", "scout_3", "scout_4"):
        kb.drones[scout_id] = kb.drones[scout_id].model_copy(
            update={"status": "HOVERING", "pose": PointENU(x=kb.drones[scout_id].pose.x, y=kb.drones[scout_id].pose.y, z=4.0)},
        )

    # 模拟搜索区完成但实际 covered_cells 留下大块未覆盖盲区。
    kb.completed_items.add("search_area__part_1")
    kb.blackboard["task_area_polygons"] = {"search_area": [[-32, -32], [32, -32], [32, 32], [-32, 32]]}
    kb.blackboard["visual_coverage_ratio"] = {"search_area": 0.62}
    kb.blackboard["coverage_cell_size_m"] = 0.5
    kb.blackboard["covered_cells"] = [[0.25, -20.25], [0.75, -20.25]]

    monitor_reg = registry.get("coverage_gap_monitor")
    mon_cfg = monitor_reg.plugin.get_config_model().model_validate({
        "coverage_gap_threshold": 0.94, "max_coverage_gap_rounds": 2,
    })
    delta, events = await monitor_reg.plugin.on_world_tick(kb, mon_cfg)
    assert delta is None and events == []
    kb.completed_items.update(f"search_area__part_{part}" for part in range(2, 5))
    delta, events = await monitor_reg.plugin.on_world_tick(kb, mon_cfg)
    assert len(events) == 1
    assert events[0].event_type == "OPERATOR_INJECT"
    assert events[0].payload["kind"] == "coverage_gap"
    assert events[0].payload["round"] == 1
    assert delta is not None

    # 应用边沿标记后再次 tick 不应重复刷屏。
    kb.blackboard.update(delta.blackboard_patch)
    _, events_again = await monitor_reg.plugin.on_world_tick(kb, mon_cfg)
    assert events_again == []

    # 规划器响应 COVERAGE_GAP，结合真实未覆盖网格生成调姿补看节点并通过图校验。
    patch = planner.replan(mission, kb, events[0], graph, planner_cfg)
    assert patch is not None
    graph, _ = patch_candidate(graph, patch, [])
    check = validator.validate_graph(graph, mission.frame, kb, mission=mission)
    assert check.ok, check.issues
    runtime_relooks = [n for n in graph.nodes.values() if n.item_id and n.item_id.startswith("relook:search_area:1:")]
    assert len(runtime_relooks) >= 1

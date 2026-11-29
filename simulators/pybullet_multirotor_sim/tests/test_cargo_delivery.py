from math import dist, pi
from pathlib import Path
from typing import Any

import pybullet as p
import pytest
from pydantic import ValidationError
from shapely.geometry import Polygon, box

from pybullet_sim.camera import Camera
from pybullet_sim.cargo import BOX_HALF_EXTENTS, ROPE_SEGMENTS
from pybullet_sim.flight import CONTROL_HZ, Fleet
from pybullet_sim.gui import GuiControls
from pybullet_sim.scene import Scene, build_scene, load_scene
from pybullet_sim.wire import FleetDroneConfiguration, GroundPose

SCENE_PATH = Path(__file__).resolve().parents[1] / "scenes" / "cargo_search_delivery_40x40.json"


def test_startup_creates_cargo_and_rope_only_for_equipped_drone() -> None:
    fleet = Fleet(load_scene(None), ["uav_1", "uav_2"], drone_payloads={"uav_1": ["cargo_dropper"]})
    try:
        cargo = fleet.drones["uav_1"].cargo
        assert cargo is not None and cargo.body >= 0 and len(cargo.rope) == ROPE_SEGMENTS
        assert fleet.drones["uav_2"].cargo is None
        assert fleet.drones["uav_2"].payloads == ["rgbd_camera"]
    finally:
        fleet.close()


@pytest.mark.parametrize(("payloads", "error"), [
    ({"missing": []}, "未知无人机 ID"),
    ({"uav_1": [42]}, "须为字符串列表"),
])
def test_startup_rejects_invalid_payloads(payloads: dict[str, Any], error: str) -> None:
    with pytest.raises(ValueError, match=error):
        Fleet(load_scene(None), ["uav_1"], drone_payloads=payloads)


def test_private_pads_are_visible_only_in_line_of_sight() -> None:
    scene = load_scene(SCENE_PATH)
    assert Polygon(scene.frame.geofence_polygon).bounds == (-40, -40, 40, 40)
    assert (scene.frame.min_alt, scene.frame.max_alt) == (0.5, 20.0)
    assert 9 <= len(scene.obstacles) <= 10
    assert len(scene.drop_zones) == 2
    obstacles = [Polygon(obstacle.polygon) for obstacle in scene.obstacles]
    task_area = box(-20, -20, 20, 20)
    assert all(task_area.covers(obstacle) for obstacle in obstacles)
    assert all(2.2 <= obstacle.height <= 6 for obstacle in scene.obstacles)
    assert all(not shape.intersects(box(-5, -18, 5, -14)) for shape in obstacles)
    assert obstacles[2].distance(obstacles[3]) >= 4.5
    for zone in scene.drop_zones:
        polygon = Polygon(zone.polygon)
        assert task_area.covers(polygon)
        assert polygon.area == pytest.approx(2.8**2)
        assert min(polygon.distance(obstacle) for obstacle in obstacles) >= 3.0
    assert set(scene.export_map()) == {"map_id", "name", "crs", "frame", "obstacles"}
    with pytest.raises(ValidationError, match="投放区须位于围栏内且不与障碍物相交"):
        invalid = scene.model_dump()
        invalid["drop_zones"][0]["polygon"] = scene.obstacles[0].polygon
        Scene.model_validate(invalid)

    client = p.connect(p.DIRECT)
    camera = Camera(45)

    def detections(x: float, y: float) -> list[dict[str, Any]]:
        _, packets = camera.capture(client, (x, y, 3.2), pi / 2, 0.0)
        return [packet for packet in packets if packet.get("label") == "drop_zone"]

    try:
        build_scene(scene, client)
        for x, occluded_y in [(-13, 3), (13, 1.5)]:
            (hit,) = detections(x, 8.5)
            assert hit["pixel_area"] >= 18
            assert hit["pose"] == pytest.approx({"x": x, "y": 12, "z": 0.012}, abs=0.15)
            assert detections(x, occluded_y) == []
    finally:
        p.disconnect(client)


def test_cargo_falls_to_ground_once_and_reconfiguration_reattaches(monkeypatch: pytest.MonkeyPatch) -> None:
    fleet = Fleet(load_scene(SCENE_PATH), ["uav_1"])
    client = fleet.client
    assert client is not None
    baseline_bodies = p.getNumBodies(physicsClientId=client)
    spec = FleetDroneConfiguration(
        drone_id="uav_1", initial_pose=GroundPose(x=-13, y=8.5, yaw=pi / 2),
        payloads=["rgbd_camera", "cargo_dropper"],
    )
    packets = []

    def terminal(cmd_id: str) -> dict[str, Any]:
        progress = 0.0
        for _ in range(10 * CONTROL_HZ):
            packets.extend(fleet.step())
            record = fleet.query(spec.drone_id, cmd_id)
            assert record["progress"] >= progress
            progress = record["progress"]
            if record["status"] != "RUNNING":
                assert record["status"] == "SUCCEEDED", record
                return record["result"]
        pytest.fail(f"{cmd_id} 未进入终态")

    def finish(cmd_id: str, skill: str, params: dict[str, Any]) -> dict[str, Any]:
        assert fleet.execute(spec.drone_id, cmd_id, skill, params)["status"] == "RUNNING"
        return terminal(cmd_id)

    try:
        fleet.configure_fleet([spec])
        cargo = fleet.drones[spec.drone_id].cargo
        assert cargo is not None and len(cargo.rope) == ROPE_SEGMENTS
        assert cargo.position[2] == BOX_HALF_EXTENTS[2]
        with pytest.raises(ValueError, match="悬停后卸货"):
            fleet.unload_at_hover(spec.drone_id)
        finish("takeoff", "TAKEOFF", {"altitude": 3.2})
        assert cargo.position[2] > 2.5 and cargo.drop_pose is None

        params = {"point": {"x": -13, "y": 12, "z": 2.5}, "duration": 0.4}
        finish("hover-over-pad", "GOTO", params["point"])
        monkeypatch.setattr(p, "getKeyboardEvents", lambda **_: {ord("u"): p.KEY_WAS_TRIGGERED})
        GuiControls().step(fleet)
        motion = fleet.drones[spec.drone_id].motion
        assert motion is not None and motion.skill == "DROP_PAYLOAD"
        result = terminal(motion.command.cmd_id)
        assert cargo.rope == []
        assert cargo.settled_for >= 0.24
        assert p.getDynamicsInfo(cargo.body, -1, physicsClientId=client)[0] == pytest.approx(0.15)
        assert p.getContactPoints(bodyA=cargo.body, bodyB=fleet.ground, physicsClientId=client)
        velocity, _ = p.getBaseVelocity(cargo.body, physicsClientId=client)
        assert dist(velocity, (0, 0, 0)) < 0.06
        assert result["in_drop_zone"] and result["zone_id"] == "west_court_pad"
        assert result["landing_pose"] == pytest.approx({"x": -13, "y": 12, "z": 0.075, "yaw": pi / 2}, abs=0.18)
        assert result["drop_pose"]["z"] > 2.3
        assert packets == [{"drone_id": spec.drone_id, "packet": {
            "type": "cargo_dropped", "pose": result["landing_pose"], "drop_pose": result["drop_pose"],
            "in_drop_zone": True, "zone_id": "west_court_pad",
        }}]
        assert fleet.execute(spec.drone_id, "second-drop", "DROP_PAYLOAD", params)["status"] == "FAILED"
        assert p.getNumBodies(physicsClientId=client) == baseline_bodies + 1

        fleet.configure_fleet([spec], replace=True)
        replacement = fleet.drones[spec.drone_id].cargo
        assert replacement is not None and replacement is not cargo
        assert len(replacement.rope) == ROPE_SEGMENTS and replacement.drop_pose is None
        assert p.getNumBodies(physicsClientId=client) == baseline_bodies + 1 + ROPE_SEGMENTS
    finally:
        fleet.close()


def test_two_drones_keep_cargo_after_returning_without_a_drop_command() -> None:
    fleet = Fleet(load_scene(SCENE_PATH), ["uav_1", "uav_2"])
    homes = {"uav_1": -16, "uav_2": 22}
    packets = []

    def finish_each(skill: str, params: dict[str, Any]) -> list[dict[str, Any]]:
        for drone_id in homes:
            assert fleet.execute(drone_id, skill, skill, params)["status"] == "RUNNING"
        for _ in range(10 * CONTROL_HZ):
            packets.extend(fleet.step())
            results = [fleet.query(drone_id, skill) for drone_id in homes]
            if all(result["status"] != "RUNNING" for result in results):
                assert all(result["status"] == "SUCCEEDED" for result in results), results
                return [result["result"] for result in results]
        pytest.fail(f"{skill} 未进入终态")

    try:
        fleet.configure_fleet([
            FleetDroneConfiguration(drone_id=drone_id, initial_pose=GroundPose(x=0, y=y), payloads=["cargo_dropper"])
            for drone_id, y in homes.items()
        ])
        finish_each("TAKEOFF", {"altitude": 2})
        assert not packets
        results = finish_each("RTL", {})
        assert not packets
        assert all(result["pose"]["z"] == 0 for result in results)
        assert all(drone.cargo is not None and drone.cargo.drop_pose is None for drone in fleet.drones.values())
    finally:
        fleet.close()
